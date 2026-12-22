"""Interactive approval broker, confirmation validation, and TrustedSession lifecycle.

Enforces PROMPT.md §8, D-82, INV-06, and INV-07.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

from unsql.domain.contracts import AnalyzedStatement, PolicyDecision, RiskClass
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.domain.ids import ApprovalID


@dataclass(frozen=True)
class ApprovalRequest:
    """Approval request presented to user with binding properties (PROMPT.md §8.3, D-82)."""

    approval_id: str
    step_id: str
    statement_fingerprint: str
    parameter_digest: str
    action_fingerprint: str
    connection_id: str
    schema_fingerprint: str
    risk_class: RiskClass
    required_approval_type: Literal["none", "simple", "typed_confirmation"]
    target_resources: list[str]
    display_sql: str
    masked_parameters: dict[str, Any]
    purpose: str
    created_at: float
    expires_at: float
    expected_confirmation_token: str | None = None
    target_row_count: int | None = None


@dataclass(frozen=True)
class ApprovalResponse:
    """Explicit human response to an ApprovalRequest."""

    approved: bool
    approval_id: str = "app_default"
    typed_token: str | None = None
    rejection_reason: str | None = None
    reason: str | None = None

    @property
    def typed_confirmation(self) -> str | None:
        return self.typed_token


@dataclass(frozen=True)
class ApprovalRecord:
    """Cryptographically bound, time-limited approval record."""

    approval_id: str
    step_id: str
    statement_fingerprint: str
    parameter_digest: str
    action_fingerprint: str
    connection_id: str
    schema_fingerprint: str
    created_at: float
    expires_at: float
    approved: bool
    typed_token_verified: bool


@runtime_checkable
class ApprovalBrokerProtocol(Protocol):
    """Protocol for interactive human approval brokers (ROADMAP 3.7, D-82)."""

    def request_approval(self, request: ApprovalRequest) -> ApprovalResponse:
        """Synchronously request operator approval."""
        ...

    async def request_approval_async(self, request: ApprovalRequest) -> ApprovalResponse:
        """Asynchronously request operator approval."""
        ...


class HeadlessDenyApprovalBroker:
    """Headless approval broker that always defaults to deny (ROADMAP 3.7, INV-06, INV-07).

    When running without an interactive terminal or operator session, any action
    requiring human approval must fail closed immediately.
    """

    def request_approval(self, request: ApprovalRequest) -> ApprovalResponse:
        return ApprovalResponse(
            approved=False,
            approval_id=request.approval_id,
            rejection_reason=(
                "Headless mode: interactive approval required but no operator session "
                "available (default deny)"
            ),
        )

    async def request_approval_async(self, request: ApprovalRequest) -> ApprovalResponse:
        return self.request_approval(request)


class InjectableApprovalBroker:
    """Configurable approval broker for testing, scripted execution, and UI callbacks."""

    def __init__(
        self,
        *,
        default_decision: bool = False,
        responses: dict[str, ApprovalResponse] | None = None,
        callback: Callable[[ApprovalRequest], ApprovalResponse] | None = None,
        async_callback: Callable[[ApprovalRequest], Awaitable[ApprovalResponse]] | None = None,
    ) -> None:
        self.default_decision = default_decision
        self.responses = dict(responses) if responses else {}
        self.callback = callback
        self.async_callback = async_callback
        self.recorded_requests: list[ApprovalRequest] = []

    def request_approval(self, request: ApprovalRequest) -> ApprovalResponse:
        self.recorded_requests.append(request)
        if request.approval_id in self.responses:
            return self.responses[request.approval_id]
        if request.statement_fingerprint in self.responses:
            return self.responses[request.statement_fingerprint]
        if self.callback is not None:
            return self.callback(request)
        token = request.expected_confirmation_token if self.default_decision else None
        return ApprovalResponse(
            approved=self.default_decision,
            approval_id=request.approval_id,
            typed_token=token,
            rejection_reason=None if self.default_decision else "Rejected by default decision",
        )

    async def request_approval_async(self, request: ApprovalRequest) -> ApprovalResponse:
        self.recorded_requests.append(request)
        if request.approval_id in self.responses:
            return self.responses[request.approval_id]
        if request.statement_fingerprint in self.responses:
            return self.responses[request.statement_fingerprint]
        if self.async_callback is not None:
            return await self.async_callback(request)
        if self.callback is not None:
            return self.callback(request)
        token = request.expected_confirmation_token if self.default_decision else None
        return ApprovalResponse(
            approved=self.default_decision,
            approval_id=request.approval_id,
            typed_token=token,
            rejection_reason=None if self.default_decision else "Rejected by default decision",
        )


InMemoryApprovalBroker = InjectableApprovalBroker


@dataclass
class _TrustedGrant:
    statement_fingerprint: str
    risk_class: RiskClass
    granted_at: float
    expires_at: float
    remaining_uses: int


class TrustedSessionManager:
    """In-memory TrustedSession lifecycle manager (D-82, INV-07)."""

    def __init__(self, default_duration_seconds: float = 900.0, default_uses: int = 20) -> None:
        self.default_duration_seconds = default_duration_seconds
        self.default_uses = default_uses
        self._grants: dict[str, _TrustedGrant] = {}

    def start(self, duration_seconds: float = 900.0) -> None:
        """Start or configure trusted session parameters."""
        self.default_duration_seconds = duration_seconds

    def grant(
        self,
        fingerprint: str,
        risk_class: RiskClass,
        *,
        duration_seconds: float | None = None,
        max_uses: int | None = None,
        now: float | None = None,
    ) -> bool:
        """Grant temporary in-memory trust for a statement fingerprint.

        Enforces INV-07: Never covers destructive_structural, privileged, or unknown.
        """
        if risk_class in ("destructive_structural", "privileged", "unknown"):
            raise PolicyError(
                message=f"Risk class '{risk_class}' cannot be covered by TrustedSession (INV-07)",
                error_code=ErrorCode.POLICY_DENIED,
            )

        current_time = now if now is not None else time.time()
        dur = duration_seconds or self.default_duration_seconds
        uses = max_uses or self.default_uses

        self._grants[fingerprint] = _TrustedGrant(
            statement_fingerprint=fingerprint,
            risk_class=risk_class,
            granted_at=current_time,
            expires_at=current_time + dur,
            remaining_uses=uses,
        )
        return True

    def check_and_consume(
        self,
        fingerprint: str,
        risk_class: RiskClass,
        *,
        now: float | None = None,
    ) -> bool:
        """Check if active grant exists, consuming one use if valid."""
        if risk_class in ("destructive_structural", "privileged", "unknown"):
            return False

        grant = self._grants.get(fingerprint)
        if grant is None:
            return False

        current_time = now if now is not None else time.time()
        if current_time > grant.expires_at or grant.remaining_uses <= 0:
            self._grants.pop(fingerprint, None)
            return False

        grant.remaining_uses -= 1
        return True

    def clear(self) -> None:
        """Wipe all active in-memory grants."""
        self._grants.clear()


class ApprovalBroker:
    """Manages approval lifecycles, typed confirmation, and binding validation (D-82)."""

    def __init__(
        self,
        trusted_manager: TrustedSessionManager | None = None,
        provider: ApprovalBrokerProtocol | None = None,
    ) -> None:
        self.trusted_session = trusted_manager or TrustedSessionManager()
        self.provider: ApprovalBrokerProtocol = provider or HeadlessDenyApprovalBroker()
        self._active_records: dict[str, ApprovalRecord] = {}

    @staticmethod
    def _compute_expected_token(
        risk_class: RiskClass,
        targets: list[str],
        parsed_kind: str,
    ) -> str | None:
        """Compute exact expected confirmation text for typed_confirmation (D-82, D-123)."""
        if risk_class == "destructive_structural":
            # Exact target object name (e.g. "users")
            return targets[0] if targets else None
        if risk_class == "privileged":
            # Statement kind in capital letters (e.g. "PRAGMA", "ATTACH")
            return parsed_kind.upper()
        if risk_class in ("programmable_execution", "programmable_definition"):
            # Target object name or EXECUTE UNOBSERVED per D-123
            return targets[0] if targets else "EXECUTE UNOBSERVED"
        return None

    def create_request(  # noqa: PLR0913
        self,
        analyzed: AnalyzedStatement,
        decision: PolicyDecision,
        connection_id: str,
        schema_fingerprint: str,
        raw_sql: str,
        *,
        parameters: dict[str, Any] | None = None,
        purpose: str = "",
        target_row_count: int | None = None,
        now: float | None = None,
    ) -> ApprovalRequest:
        """Create a new time-limited ApprovalRequest."""
        current_time = now if now is not None else time.time()

        # D-82: Expiry is 120s for destructive/privileged, 300s for normal
        duration = 120.0 if analyzed.risk_class in (
            "destructive_structural", "privileged",
            "programmable_definition", "programmable_execution",
        ) else 300.0
        expires_at = current_time + duration

        targets = analyzed.write_resources or analyzed.read_resources or []
        expected_token = (
            self._compute_expected_token(analyzed.risk_class, targets, analyzed.parsed_kind)
            if decision.required_approval_type == "typed_confirmation"
            else None
        )

        app_id = ApprovalID.generate().value

        masked_params: dict[str, Any] = {}
        for k, v in (parameters or {}).items():
            low = k.lower()
            if any(term in low for term in ("key", "secret", "password", "token")):
                masked_params[k] = "******"
            else:
                masked_params[k] = v

        return ApprovalRequest(
            approval_id=app_id,
            step_id=analyzed.step_id,
            statement_fingerprint=analyzed.statement_fingerprint,
            parameter_digest=analyzed.parameter_digest,
            action_fingerprint=analyzed.action_fingerprint,
            connection_id=connection_id,
            schema_fingerprint=schema_fingerprint,
            risk_class=analyzed.risk_class,
            required_approval_type=decision.required_approval_type,
            target_resources=targets,
            display_sql=raw_sql,
            masked_parameters=masked_params,
            purpose=purpose,
            created_at=current_time,
            expires_at=expires_at,
            expected_confirmation_token=expected_token,
            target_row_count=target_row_count,
        )

    def request_approval(
        self,
        request: ApprovalRequest,
        *,
        now: float | None = None,
    ) -> ApprovalRecord:
        """Synchronously request approval from provider and record result."""
        response = self.provider.request_approval(request)
        return self.submit_response(request, response, now=now)

    async def request_approval_async(
        self,
        request: ApprovalRequest,
        *,
        now: float | None = None,
    ) -> ApprovalRecord:
        """Asynchronously request approval from provider and record result."""
        response = await self.provider.request_approval_async(request)
        return self.submit_response(request, response, now=now)

    def submit_response(
        self,
        request: ApprovalRequest,
        response: ApprovalResponse,
        *,
        now: float | None = None,
    ) -> ApprovalRecord:
        """Process an explicit approval response, deterministically verifying typed tokens."""
        current_time = now if now is not None else time.time()

        if response.approval_id != request.approval_id:
            raise PolicyError(
                message=(
                    f"Approval response ID '{response.approval_id}' does not match "
                    f"request ID '{request.approval_id}'"
                ),
                error_code=ErrorCode.POLICY_FINGERPRINT_MISMATCH,
                details={
                    "expected_approval_id": request.approval_id,
                    "provided_approval_id": response.approval_id,
                },
            )

        if current_time > request.expires_at:
            raise PolicyError(
                message=f"Approval request '{request.approval_id}' has expired",
                error_code=ErrorCode.POLICY_APPROVAL_EXPIRED,
                details={"approval_id": request.approval_id, "expired_at": request.expires_at},
            )

        if not response.approved:
            rec = ApprovalRecord(
                approval_id=request.approval_id,
                step_id=request.step_id,
                statement_fingerprint=request.statement_fingerprint,
                parameter_digest=request.parameter_digest,
                action_fingerprint=request.action_fingerprint,
                connection_id=request.connection_id,
                schema_fingerprint=request.schema_fingerprint,
                created_at=request.created_at,
                expires_at=request.expires_at,
                approved=False,
                typed_token_verified=False,
            )
            self._active_records[rec.approval_id] = rec
            return rec

        typed_verified = False
        if request.required_approval_type == "typed_confirmation":
            expected = request.expected_confirmation_token
            # Deterministic string equality check (D-82)
            if expected is None or response.typed_token != expected:
                raise PolicyError(
                    message=(
                        f"Typed confirmation mismatch for {request.risk_class}. "
                        f"Expected exact text '{expected}'"
                    ),
                    error_code=ErrorCode.POLICY_DENIED,
                    details={
                        "expected": expected,
                        "received": response.typed_token,
                        "approval_id": request.approval_id,
                    },
                )
            typed_verified = True

        rec = ApprovalRecord(
            approval_id=request.approval_id,
            step_id=request.step_id,
            statement_fingerprint=request.statement_fingerprint,
            parameter_digest=request.parameter_digest,
            action_fingerprint=request.action_fingerprint,
            connection_id=request.connection_id,
            schema_fingerprint=request.schema_fingerprint,
            created_at=request.created_at,
            expires_at=request.expires_at,
            approved=True,
            typed_token_verified=typed_verified,
        )
        self._active_records[rec.approval_id] = rec
        return rec

    def verify_approval(
        self,
        approval_id: str,
        *,
        action_fingerprint: str,
        connection_id: str,
        schema_fingerprint: str,
        now: float | None = None,
    ) -> bool:
        """Verify that an approved record is valid, unexpired, and matches all bindings."""
        rec = self._active_records.get(approval_id)
        if rec is None or not rec.approved:
            return False

        current_time = now if now is not None else time.time()
        if current_time > rec.expires_at:
            return False

        # Any material change invalidates the approval (PROMPT.md §8.3)
        if rec.action_fingerprint != action_fingerprint:
            return False
        if rec.connection_id != connection_id:
            return False
        return rec.schema_fingerprint == schema_fingerprint
