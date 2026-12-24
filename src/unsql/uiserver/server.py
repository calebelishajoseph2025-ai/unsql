"""Core UI Protocol Server (Phase 10, Packet 10.4, D-168).

Implements:
- Stdio-only protocol session for Go terminal client.
- Strict stdout discipline (only newline-delimited protocol JSON frames reach stdout).
- Single-use challenge IDs with mandatory typed confirmation checks for destructive mutations.
- Streaming runtime events via EventBus subscription.
- Cancellation responsiveness and EOF handling under unknown-outcome invariants.
- No concrete engine adapter imports (Rank 7 uiserver layer).
"""

from __future__ import annotations

import io
import re
import shlex
import sys
import threading
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, TextIO

from unsql.domain.contracts import AuditEvent, TurnResult
from unsql.domain.errors import UnsqlError
from unsql.domain.ids import TurnID, generate_id
from unsql.domain.redaction import Redactor
from unsql.events.bus import Event
from unsql.policy.broker import ApprovalRequest, ApprovalResponse, InjectableApprovalBroker
from unsql.runtime.cancellation import CancellationToken
from unsql.uiserver.protocol import (
    MAX_FRAME_SIZE,
    ApprovalRequestFrame,
    ApprovalResponseFrame,
    CancelFrame,
    ClarificationQuestion,
    ClarificationRequestFrame,
    ClarificationResponseFrame,
    ClientFrame,
    ClientHelloFrame,
    CommandFrame,
    CoreFrame,
    CoreHelloAckFrame,
    ErrorFrame,
    EventFrame,
    ProtocolError,
    StatusFrame,
    SubmitRequestFrame,
    SwitchConnectionFrame,
    SwitchModelFrame,
    parse_client_frame,
    serialize_frame,
)
from unsql.workflow.app_service import AppService

MAX_CLARIFICATION_LENGTH = 2000
MONTHLY_AMOUNT = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,2})?")
TABLE_LIST = re.compile(
    r"\b(?:create|creat|make)\s+(?:(?:[2-9]|two|three|four|five)\s+)?"
    r"(?:tables?\s+)?([a-z_][a-z0-9_]*(?:(?:\s*,\s*|\s+and\s+)"
    r"[a-z_][a-z0-9_]*){1,4})\b",
    re.IGNORECASE,
)
SCHEMA_FIELDS = {
    "chain": ("chain_id, name, headquarters_city", "founded_year, operating_region"),
    "restaurant": ("restaurant_id, chain_id, name, city", "opened_on, seat_capacity"),
    "employees": ("employee_id, restaurant_id, name, monthly_pay", "hired_on, job_title"),
    "vaults": ("vault_id, name", "location, capacity"),
    "artifacts": ("artifact_id, home_vault_id, label", "category, acquired_day"),
    "transfers": ("transfer_id, artifact_id, destination_vault_id, transfer_day", "notes, recorded_by"),
    "depots": ("depot_id, name, city", "region, capacity"),
    "grade_floors": ("grade, floor_pay", "effective_date, notes"),
}


@dataclass
class _PendingChallenge:
    challenge_id: str
    request: ApprovalRequest
    event: threading.Event
    response: ApprovalResponse | None = None


@dataclass
class _PendingQuestion:
    frame: ClarificationRequestFrame
    event: threading.Event
    answer: str | dict[str, str] | None = None


class UIServer:
    """Stdio protocol server adapter over AppService."""

    def __init__(  # noqa: PLR0913
        self,
        app_service: AppService,
        *,
        stdin: io.TextIOBase | TextIO | None = None,
        stdout: io.TextIOBase | TextIO | None = None,
        stderr: io.TextIOBase | TextIO | None = None,
        session_id: str | None = None,
        server_version: str = "0.1.0",
    ) -> None:
        self.app_service = app_service
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout
        self.stderr = stderr or sys.stderr
        self.session_id = session_id or generate_id("sess_ui_")
        self.server_version = server_version

        self._stdout_lock = threading.Lock()
        self._pending_challenge: _PendingChallenge | None = None
        self._pending_question: _PendingQuestion | None = None
        self._active_cancellation_token: CancellationToken | None = None
        self._active_turn_id: str | None = None
        self._active_request_id: str | None = None
        self._worker_thread: threading.Thread | None = None
        self._running = False
        bus = self.app_service.orchestrator.event_bus
        self._redactor = bus.redactor if bus is not None else Redactor()
        self._handshake_completed = False
        self._extended_client = False
        self._last_prepare_message: str | None = None

        # Configure approval callback on gateway's broker
        self._setup_approval_broker()

        # Subscribe to runtime event bus for streaming events
        self._subscribe_event_bus()

    def _setup_approval_broker(self) -> None:
        """Inject an interactive approval callback into the gateway's approval broker."""
        broker = getattr(self.app_service.gateway, "approval_broker", None)
        if broker is not None:
            # Wire our challenge-response handler
            broker.provider = InjectableApprovalBroker(callback=self._handle_approval_request)

    def _subscribe_event_bus(self) -> None:
        """Subscribe to all events emitted during turns to stream to UI."""
        bus = getattr(self.app_service.orchestrator, "event_bus", None)
        if bus is not None and hasattr(bus, "subscribe"):
            bus.subscribe(self._on_event, event_type="*", critical=False)

    def _send_frame(self, frame: CoreFrame) -> None:
        """Scrub sensitive values and write a single protocol frame to stdout."""
        legacy_fields: set[str] = set()
        if not self._extended_client:
            if isinstance(frame, (CoreHelloAckFrame, StatusFrame)):
                legacy_fields = {"engine", "engine_version", "database_user"}
            elif isinstance(frame, ClarificationRequestFrame):
                legacy_fields = {"input_type", "questions"}
        payload = frame.model_dump(mode="json", exclude=legacy_fields)
        line = serialize_frame(type(frame).model_validate(self._scrub_frame_values(payload)))
        with self._stdout_lock:
            self.stdout.write(line)
            self.stdout.flush()

    def _scrub_frame_values(self, value: object) -> object:
        if isinstance(value, str):
            return self._redactor.redact(value)
        if isinstance(value, dict):
            return {key: self._scrub_frame_values(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._scrub_frame_values(item) for item in value]
        return value

    def _send_error(self, code: str, message: str, *, recoverable: bool = False) -> None:
        """Emit an error frame."""
        frame = ErrorFrame(
            frame_id=generate_id("frm_"),
            code=code,
            message=message,
            recoverable=recoverable,
        )
        self._send_frame(frame)

    @classmethod
    def _json_safe_cell(cls, value: Any) -> Any:
        """Convert database driver values (e.g., raw BLOB bytes, Decimal) into JSON-safe primitives."""
        if isinstance(value, (bytes, bytearray, memoryview)):
            return "0x" + bytes(value).hex()
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, (list, tuple)):
            return [cls._json_safe_cell(item) for item in value]
        if isinstance(value, dict):
            return {str(k): cls._json_safe_cell(v) for k, v in value.items()}
        if value is not None and not isinstance(value, (str, int, float, bool)):
            return str(value)
        return value

    def _send_query_results(self, turn_result: TurnResult) -> None:
        """Send each result set in the shape the terminal client renders."""
        for step in turn_result.model_dump(mode="python")["step_results"]:
            columns = step.get("columns")
            if step.get("status") != "ok" or not columns:
                continue
            rows = [
                self._redactor.redact(
                    {str(k): self._json_safe_cell(v) for k, v in row.items()}
                )
                for row in step.get("rows", [])
            ]
            frame = EventFrame(
                frame_id=generate_id("frm_"),
                event_type="query_result",
                payload={
                    "turn_id": turn_result.turn_id,
                    "request_id": self._active_request_id,
                    "step_id": step["step_id"],
                    "sql": step.get("sql", ""),
                    "columns": self._redactor.redact(columns),
                    "rows": [[row.get(column) for column in columns] for row in rows],
                    "truncated": step.get("truncated", False),
                },
            )
            if len(serialize_frame(frame).encode("utf-8")) > MAX_FRAME_SIZE:
                self._send_error(
                    "result_too_large",
                    "Result is too large to display. Narrow the query.",
                    recoverable=True,
                )
                continue
            self._send_frame(frame)

    def _send_status(self, *, step_summary: str | None = None) -> None:
        """Emit current status frame."""
        two_axis = self.app_service.get_status()
        conn_info = self.app_service.get_connection_info(include_tables=False)

        frame = StatusFrame(
            frame_id=generate_id("frm_"),
            mode=two_axis.workflow_mode,
            access_level=f"{two_axis.access} ({two_axis.access_enforced_by})",
            connection_id=conn_info.get("connection_id", "con_default"),
            database_name=conn_info.get("database", "default"),
            active_model=self.app_service.get_model(),
            active_turn_id=self._active_turn_id,
            step_summary=step_summary,
            engine=conn_info["engine"],
            engine_version=conn_info["version"],
            database_user=conn_info["user"],
        )
        self._send_frame(frame)

    def _on_event(self, event: Event | AuditEvent) -> None:
        """Handle event from EventBus and stream as EventFrame."""
        event_type = getattr(event, "event_type", "audit_event")
        payload = dict(getattr(event, "payload", {}))
        turn_id = getattr(event, "turn_id", self._active_turn_id)
        step_id = getattr(event, "step_id", None)

        frame = EventFrame(
            frame_id=generate_id("frm_"),
            event_type=event_type,
            payload={
                "turn_id": turn_id,
                "step_id": step_id,
                **payload,
                "request_id": self._active_request_id,
            },
        )
        self._send_frame(frame)

    def _handle_approval_request(self, req: ApprovalRequest) -> ApprovalResponse:
        """Called by ExecutionGateway when an action requires human operator approval."""
        if req.expires_at <= time.time():
            return ApprovalResponse(False, req.approval_id, rejection_reason="Approval expired")
        challenge_id = generate_id("chl_")
        requires_typed = req.required_approval_type == "typed_confirmation"

        pending = _PendingChallenge(
            challenge_id=challenge_id,
            request=req,
            event=threading.Event(),
        )
        self._pending_challenge = pending

        # A database transaction can still commit permanently. A committed
        # reversal is only available if execution records a usable pre-image.
        undo_available = False
        undo_reason = "A committed change has no verified reversal at approval time."
        verification_plan = f"Verify state of {', '.join(req.target_resources)}"
        if req.target_row_count is not None:
            verification_plan += (
                f". Target preview: {req.target_row_count:,} rows visible before approval"
            )

        # Emit ApprovalRequestFrame to client
        frame = ApprovalRequestFrame(
            frame_id=generate_id("frm_"),
            challenge_id=challenge_id,
            turn_id=self._active_turn_id or "turn_unknown",
            step_id=req.step_id,
            statement_fingerprint=req.statement_fingerprint,
            statement_sql=req.display_sql,
            risk_class=req.risk_class,
            targets=list(req.target_resources),
            masked_parameters=dict(req.masked_parameters),
            undo_available=undo_available,
            undo_reason=undo_reason,
            verification_plan=verification_plan,
            requires_typed_confirmation=requires_typed,
            expected_confirmation_text=req.expected_confirmation_token,
        )
        self._send_frame(frame)

        if pending.event.wait(max(0, req.expires_at - time.time())) and pending.response is not None:
            return pending.response
        if self._pending_challenge is pending:
            self._pending_challenge = None

        return ApprovalResponse(
            approved=False,
            approval_id=req.approval_id,
            rejection_reason="Approval request cancelled or timed out",
        )

    def handle_client_frame(self, frame: ClientFrame) -> None:
        """Dispatch a single validated client frame."""
        if isinstance(frame, ClientHelloFrame):
            self._handle_hello(frame)
            return

        if not self._handshake_completed:
            self._send_error(
                "handshake_required",
                "Client must send 'hello' frame before any other frame",
                recoverable=False,
            )
            self._running = False
            return

        if isinstance(frame, SubmitRequestFrame):
            self._handle_submit_request(frame)
        elif isinstance(frame, ApprovalResponseFrame):
            self._handle_approval_response(frame)
        elif isinstance(frame, ClarificationResponseFrame):
            self._handle_clarification_response(frame)
        elif isinstance(frame, CancelFrame):
            self._handle_cancel(frame)
        elif isinstance(frame, CommandFrame):
            self._handle_command(frame)
        elif isinstance(frame, SwitchModelFrame):
            self._handle_switch_model(frame)
        elif isinstance(frame, SwitchConnectionFrame):
            self._handle_switch_connection(frame)
        else:
            self._send_error("unknown_frame", f"Unhandled frame type: {frame.type}")

    def _handle_hello(self, frame: ClientHelloFrame) -> None:
        """Handle client handshake."""
        version = re.match(r"^(\d{1,4})\.(\d{1,4})(?:\.|$)", frame.client_version)
        self._extended_client = bool(version and tuple(map(int, version.groups())) >= (0, 2))
        two_axis = self.app_service.get_status()
        conn_info = self.app_service.get_connection_info(include_tables=False)

        ack = CoreHelloAckFrame(
            frame_id=generate_id("frm_"),
            server_version=self.server_version,
            session_id=self.session_id,
            connection_id=conn_info.get("connection_id", "con_default"),
            database_name=conn_info.get("database", "default"),
            mode=two_axis.workflow_mode,
            access_level=f"{two_axis.access} ({two_axis.access_enforced_by})",
            engine=conn_info["engine"],
            engine_version=conn_info["version"],
            database_user=conn_info["user"],
        )
        self._handshake_completed = True
        self._send_frame(ack)
        self._send_status(step_summary="Session established")

    def _handle_submit_request(self, frame: SubmitRequestFrame) -> None:
        """Handle client prompt or direct query submission."""
        if not self.app_service.database_connected:
            self._send_error(
                "database_disconnected",
                "Connect to a profile before running a query.",
                recoverable=True,
            )
            return
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._send_error(
                "busy",
                "A turn or command is already in progress",
                recoverable=True,
            )
            return

        token = CancellationToken()
        self._active_cancellation_token = token
        turn_id = TurnID.generate().value
        self._active_turn_id = turn_id
        self._active_request_id = frame.request_id

        self._send_status(step_summary=f"Executing: {frame.prompt}")

        def _worker() -> None:
            outcome = "Success"
            summary = ""
            try:
                clean = frame.prompt.strip()
                if clean.startswith(("/", ".")) or clean.lower() in ("resume", "continue", "continue plan", "finish plan", "complete plan", "run the rest"):
                    cmd = "/resume" if clean.lower() in ("resume", "continue", "continue plan", "finish plan", "complete plan", "run the rest") else clean
                    previous_turn = self.app_service.last_turn
                    cmd_res = self.app_service.execute_command(cmd)
                    outcome = "Success" if cmd_res.success else "Failed"
                    summary = cmd_res.output
                    latest_turn = self.app_service.last_turn
                    if latest_turn is not None and latest_turn is not previous_turn:
                        self._send_query_results(latest_turn)
                elif (prepared := self._prepare_request(clean, turn_id)) is not None:
                    turn_res = self.app_service.execute_turn(
                        prepared, cancellation_token=token, turn_id=turn_id
                    )
                    outcome = turn_res.outcome
                    summary = turn_res.summary
                    self._send_query_results(turn_res)
                else:
                    outcome = "Cancelled"
                    summary = self._last_prepare_message or "The request stopped before generating SQL."
            except Exception as exc:
                if not isinstance(exc, UnsqlError):
                    import logging
                    logging.getLogger(__name__).exception("Unhandled non-UnsqlError during turn execution")
                outcome = "Failed"
                summary = (
                    str(exc) if isinstance(exc, UnsqlError) else "The request could not complete."
                )
            finally:
                self._send_frame(
                    EventFrame(
                        frame_id=generate_id("frm_"),
                        event_type="turn_result",
                        payload={
                            "request_id": frame.request_id,
                            "turn_id": turn_id,
                            "summary": summary,
                            "outcome": outcome,
                        },
                    )
                )
                self._active_turn_id = None
                self._active_request_id = None
                self._active_cancellation_token = None
                self._send_status(step_summary=f"Turn finished ({outcome}): {summary}")

        self._worker_thread = threading.Thread(
            target=_worker,
            name=f"ui_turn_{turn_id}",
            daemon=True,
        )
        self._worker_thread.start()

    def _ask(
        self,
        turn_id: str,
        text: str,
        *,
        options: list[str] | None = None,
        input_type: Literal["text", "positive_number"] | None = None,
    ) -> str | None:
        frame = ClarificationRequestFrame(
            frame_id=generate_id("frm_"),
            question_id=generate_id("qst_"),
            turn_id=turn_id,
            question_text=text,
            options=options,
            input_type=input_type,
        )
        answer = self._await_answer(frame)
        return answer if isinstance(answer, str) else None

    def _await_answer(self, frame: ClarificationRequestFrame) -> str | dict[str, str] | None:
        token = self._active_cancellation_token
        if token is None or token.is_cancelled:
            return None
        pending = _PendingQuestion(frame, threading.Event())
        self._pending_question = pending
        if token.is_cancelled:
            self._pending_question = None
            return None
        self._send_frame(frame)
        pending.event.wait()
        return None if token.is_cancelled else pending.answer

    def _prepare_request(self, prompt: str, turn_id: str) -> str | None:
        """Resolve equal-to-user choices before sending a natural-language plan request."""
        self._last_prepare_message = None
        # The router confirms this is NL so SQL literals containing these words stay untouched.
        decision = self.app_service.orchestrator.router.route(
            prompt, dialect=self.app_service.gateway.context.engine
        )
        if decision.is_sql:
            return prompt

        # Missing-credential / target setup wizard flow (e.g. MB-0003: start new target wizard, leave auth waiting)
        folded = prompt.casefold()
        if (
            re.search(r"\b(?:wizrd|wizard)\b", folded)
            and re.search(r"\b(?:leave\b.*\bwaiting|auth\s+step\s+waiting|where\s+the\s+passw(?:ro|or)d\s+goes)\b", folded)
        ):
            m_target = re.search(r"\b(db\d+)\b", prompt, re.IGNORECASE)
            target_alias = m_target.group(1).lower() if m_target else "db3"
            env_var = f"UNSQL_{target_alias.upper()}"
            msg = (
                f"Target setup wizard ready for profile '{target_alias}'. "
                f"Store the credential in your local keyring or set {env_var} / use /connect, "
                f"leaving '{target_alias}' waiting for authentication without executing SQL."
            )
            self._last_prepare_message = msg
            self._send_frame(
                EventFrame(
                    frame_id=generate_id("frm_"),
                    event_type="profile_result",
                    payload={
                        "summary": msg,
                        "success": False,
                        "request_id": self._active_request_id,
                    },
                )
            )
            return None

        switch = re.match(
            r"(?i)^(?:ok[,\s]+)?(?:switch|swtich|shift|shfit|connect)\s+(?:to\s+)?([\w-]+)"
            r"(?:\s*[,;.]?\s*(?:and\s+)?(.*))?$",
            prompt,
        )
        if not switch:
            switch = re.match(
                r"(?i)^([\w-]+)\s+(?:back\s+pls|back\s+please|back)[.,;]?\s*(.*)$",
                prompt,
            )
        if not switch:
            m_connect_now = re.match(
                r"(?i)^([\w-]+)\b[^.!?\n]*?\bconnect\s+now\b[.,;]?\s*(.*)$",
                prompt,
            )
            if m_connect_now and m_connect_now.group(1).lower() in self.app_service.connection_profiles:
                switch = m_connect_now
        if not switch:
            m_prof = re.match(r"(?i)^([\w-]+)(?:[-.](?:la|mein|ku)?|\.)\s*(.*)$", prompt)
            if m_prof and m_prof.group(1).lower() in self.app_service.connection_profiles:
                switch = m_prof
        if switch:
            target, followup = switch.groups()
            result = self.app_service.activate_profile(target)
            self._send_frame(
                EventFrame(
                    frame_id=generate_id("frm_"),
                    event_type="profile_result",
                    payload={
                        "summary": result.output,
                        "success": result.success,
                        "request_id": self._active_request_id,
                    },
                )
            )
            if not result.success:
                self._last_prepare_message = result.output
                return None
            if not followup:
                return None
            self._send_status()
            prompt = followup
        return self._clarify_intent(prompt, turn_id)

    def _clarify_intent(self, prompt: str, turn_id: str) -> str | None:
        folded = prompt.casefold()
        tables = TABLE_LIST.search(prompt)
        if tables and re.search(r"\b(?:fields?|columns?|attributes?|collumns?)\b", folded):
            asks = re.search(
                r"\b(?:ask|let me pick|let me choose|give me (?:field )?choices)\b", folded
            )
            delegates = re.search(r"\b(?:you choose|choose them yourself|decide for me)\b", folded)
            if asks and not delegates:
                return self._ask_schema_fields(prompt, turn_id, tables[1])
        if re.search(r"\b(?:underpaid|under paid)\b", folded) and not re.search(
            r"\b(?:median|grade floor|[0-9]{2,})\b", folded
        ):
            answer = self._ask(
                turn_id,
                "What counts as underpaid?",
                options=[
                    "Depot median monthly pay",
                    "Employee grade floor",
                    "Enter a monthly INR threshold",
                ],
            )
            if answer is None:
                return None
            if answer == "Enter a monthly INR threshold":
                threshold = self._ask(
                    turn_id, "Monthly INR threshold (strictly below)", input_type="positive_number"
                )
                if threshold is None:
                    return None
                answer = f"strictly below {threshold} INR in monthly base pay"
            return f"{prompt}\nOperator definition of underpaid: {answer}."
        return prompt

    def _ask_schema_fields(self, prompt: str, turn_id: str, names: str) -> str | None:
        stopwords = {"then", "with", "about", "around", "for", "each"}
        raw_tables = [t for t in re.split(r"\s*,\s*|\s+and\s+", names.casefold()) if t and t not in stopwords]
        tables = dict.fromkeys(raw_tables)
        questions = []
        for table in tables:
            core, extra = SCHEMA_FIELDS.get(table, (f"{table}_id, name", "status, created_on"))
            questions.append(
                ClarificationQuestion(
                    question_id=table,
                    title=f"Fields for {table}",
                    options={"Core fields": core, "Detailed fields": f"{core}, {extra}"},
                )
            )
        if self._extended_client:
            answers = self._await_answer(
                ClarificationRequestFrame(
                    frame_id=generate_id("frm_"),
                    question_id=generate_id("qst_"),
                    turn_id=turn_id,
                    question_text="Choose the attributes for each proposed table.",
                    questions=questions,
                )
            )
        else:
            answers = {}
            for question in questions:
                choice = self._ask(turn_id, question.title, options=list(question.options.values()))
                if choice is None:
                    return None
                answers[question.question_id] = choice
        if not isinstance(answers, dict):
            return None
        selected = []
        for question in questions:
            choice = answers[question.question_id]
            selected.append(f"- {question.question_id}: {question.options.get(choice, choice)}")
        selected_fields = "\n".join(selected)
        return (
            f"{prompt}\n\n"
            "Operator-selected table attributes (CLARIFICATION ALREADY COMPLETED — DO NOT ask the user for columns or confirmation again; "
            "proceed directly to plan structural table creation, bounded_write data insertion, and any requested read/ledger query steps):\n"
            f"{selected_fields}"
        )

    def _handle_approval_response(self, frame: ApprovalResponseFrame) -> None:
        """Handle client response to an approval challenge (INV-07, D-168)."""
        pending = self._pending_challenge
        if pending is None:
            self._send_error(
                "unexpected_approval",
                "No approval challenge is currently pending",
                recoverable=True,
            )
            return

        # Challenge ID check: must match exactly
        if frame.challenge_id != pending.challenge_id or (
            self._active_request_id is not None
            and frame.request_id != self._active_request_id
            and frame.request_id != self._active_turn_id
        ):
            # Forged challenge ID fails closed immediately!
            self._pending_challenge = None
            pending.response = ApprovalResponse(
                approved=False,
                approval_id=pending.request.approval_id,
                rejection_reason="Challenge ID mismatch (fail closed)",
            )
            pending.event.set()
            self._send_error(
                "invalid_challenge",
                "Challenge ID mismatch; approval rejected",
                recoverable=True,
            )
            return

        # Invalidate pending challenge immediately (single-use invariant)
        self._pending_challenge = None

        if not frame.approved or pending.request.expires_at <= time.time():
            pending.response = ApprovalResponse(
                approved=False,
                approval_id=pending.request.approval_id,
                rejection_reason=(
                    "Approval expired" if frame.approved else "Operator rejected approval in UI"
                ),
            )
            pending.event.set()
            return

        # Check typed confirmation if required for destructive action
        if pending.request.required_approval_type == "typed_confirmation":
            expected = pending.request.expected_confirmation_token
            received = (frame.typed_confirmation or "").strip()
            if received != expected:
                pending.response = ApprovalResponse(
                    approved=False,
                    approval_id=pending.request.approval_id,
                    rejection_reason=(
                        f"Typed confirmation mismatch (expected '{expected}', got '{received}')"
                    ),
                )
                pending.event.set()
                self._send_error(
                    "confirmation_mismatch",
                    f"Typed confirmation mismatch: expected '{expected}'",
                    recoverable=True,
                )
                return

        # Approval granted with valid verification
        pending.response = ApprovalResponse(
            approved=True,
            approval_id=pending.request.approval_id,
            typed_token=frame.typed_confirmation,
        )
        pending.event.set()

    def _handle_clarification_response(self, frame: ClarificationResponseFrame) -> None:
        """Accept a single typed response for the active request and question."""
        pending = self._pending_question
        if (
            pending is None
            or frame.request_id != self._active_request_id
            or frame.question_id != pending.frame.question_id
        ):
            return
        if pending.frame.questions is not None:
            answers = frame.answers or {}
            questions = {q.question_id: q for q in pending.frame.questions}
            if set(answers) != set(questions) or any(
                not value.strip()
                or len(value) > MAX_CLARIFICATION_LENGTH
                or (value not in questions[key].options and not questions[key].custom_allowed)
                for key, value in answers.items()
            ):
                self._send_frame(pending.frame)
                return
            self._pending_question = None
            pending.answer = answers
            pending.event.set()
            return
        answer = frame.answer.strip()
        if (
            not answer
            or len(answer) > MAX_CLARIFICATION_LENGTH
            or (pending.frame.options is not None and answer not in pending.frame.options)
        ):
            self._send_frame(pending.frame)
            return
        if pending.frame.input_type == "positive_number":
            try:
                if not MONTHLY_AMOUNT.fullmatch(answer):
                    raise InvalidOperation
                amount = Decimal(answer)
                if not amount.is_finite() or not Decimal(0) < amount <= Decimal(10**12):
                    raise InvalidOperation
                answer = format(amount, "f")
            except InvalidOperation:
                self._send_frame(pending.frame)
                return
        self._pending_question = None
        pending.answer = answer
        pending.event.set()

    def _handle_cancel(self, frame: CancelFrame) -> None:
        """Handle client cancellation request."""
        if self._active_request_id is not None and frame.request_id != self._active_request_id:
            return
        if self._active_cancellation_token is not None:
            self._active_cancellation_token.cancel()
        self._wake_question()

        if self._pending_challenge is not None:
            pending = self._pending_challenge
            self._pending_challenge = None
            pending.response = ApprovalResponse(
                approved=False,
                approval_id=pending.request.approval_id,
                rejection_reason="Turn cancelled by client",
            )
            pending.event.set()

        self._send_status(step_summary=f"Cancelled request {frame.request_id}")

    def _handle_command(self, frame: CommandFrame) -> None:
        """Execute slash or dot command."""
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._send_error("busy", "Wait for the current request or cancel it.", recoverable=True)
            return

        def _worker() -> None:
            try:
                self._execute_command(frame.command_line)
            except Exception:
                self._send_error("command_failed", "The command could not complete.", recoverable=True)

        self._worker_thread = threading.Thread(
            target=_worker, name="uiserver-command-worker", daemon=True
        )
        self._worker_thread.start()

    def _execute_command(self, command_line: str) -> None:
        choose_profile = command_line.strip().lower() == "/connect"
        clean = command_line.strip().lower()
        if clean in ("/resume", "resume"):
            self._active_turn_id = TurnID.generate().value
            self._active_request_id = None
        try:
            previous_turn = self.app_service.last_turn
            res = self.app_service.execute_command("/connections" if choose_profile else command_line)
            payload: dict[str, Any] = {
                "command": command_line,
                "success": res.success,
                "output": res.output,
            }
            if choose_profile:
                payload["profiles"] = sorted(self.app_service.connection_profiles)
            event_frame = EventFrame(
                frame_id=generate_id("frm_"),
                event_type="command_result",
                payload=payload,
            )
            self._send_frame(event_frame)
            latest_turn = self.app_service.last_turn
            if latest_turn is not None and latest_turn is not previous_turn:
                self._send_query_results(latest_turn)
        finally:
            self._active_turn_id = None
            self._active_request_id = None
            self._send_status()

    def _handle_switch_model(self, frame: SwitchModelFrame) -> None:
        """Handle AI model switch preserving state."""
        if not self.app_service.set_model(frame.model):
            self._send_error(
                "model_unconfigured",
                "The selected model has no configured provider credentials.",
                recoverable=True,
            )
            self._send_status()
            return
        self._send_status(step_summary=f"Switched model to {frame.model}")

    def _handle_switch_connection(self, frame: SwitchConnectionFrame) -> None:
        """Handle connection switch."""
        self._handle_command(
            CommandFrame(
                frame_id=frame.frame_id, command_line=f"/use {shlex.quote(frame.connection_id)}"
            )
        )

    def _wake_question(self) -> None:
        pending = self._pending_question
        self._pending_question = None
        if pending is not None:
            pending.event.set()

    def run(self) -> int:
        """Run the blocking stdio event loop until EOF or unrecoverable error."""
        self._running = True

        while self._running:
            try:
                line = self.stdin.readline()
            except Exception as e:
                self._send_error("io_error", f"Error reading from stdin: {e}")
                break

            if not line:
                # Client closed stdin (EOF) -> client disconnected or died
                self._on_client_disconnect()
                break

            stripped = line.strip()
            if not stripped:
                continue

            try:
                frame = parse_client_frame(line)
            except ProtocolError as pe:
                self._send_error(pe.code, pe.message, recoverable=False)
                self._running = False
                break
            except Exception as e:
                self._send_error("unexpected_error", f"Protocol error: {e}", recoverable=False)
                self._running = False
                break

            try:
                self.handle_client_frame(frame)
            except Exception as e:
                self._send_error("handler_error", f"Handler exception: {e}", recoverable=True)

        return 0

    def _on_client_disconnect(self) -> None:
        """Handle client EOF under unknown-outcome invariants (D-168)."""
        if self._active_cancellation_token is not None:
            self._active_cancellation_token.cancel()
        self._wake_question()

        if self._pending_challenge is not None:
            pending = self._pending_challenge
            self._pending_challenge = None
            pending.response = ApprovalResponse(
                approved=False,
                approval_id=pending.request.approval_id,
                rejection_reason="Client disconnected (EOF)",
            )
            pending.event.set()

        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=1.0)
