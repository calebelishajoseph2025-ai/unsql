"""Application service facade for TUI, CLI, and MCP callers (D-115, D-144).

Unifies turn orchestration, workflow modes (plan vs build), two-axis status,
and policy-gated execution across all UNSQL frontends without duplicating business logic.
"""

from __future__ import annotations

import contextlib
import re
import shlex
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from unsql.config.loader import get_default_user_data_dir
from unsql.domain.contracts import Actor, Plan, TurnResult
from unsql.domain.errors import ConfigurationError
from unsql.policy.managed import load_managed_policy
from unsql.providers.adapters import resolve_provider_for_model
from unsql.runtime.cancellation import CancellationToken
from unsql.runtime.commands import CommandResult, validate_explain_query
from unsql.runtime.gateway import ExecutionGateway, ExecutionGatewayResponse
from unsql.runtime.grounding import GroundingManager
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.runtime.resume import ResumeCoordinator
from unsql.workflow.modes import (
    TwoAxisStatus,
    WorkflowModeManager,
)
from unsql.workflow.plan_files import (
    load_plan_from_file,
    render_plan_markdown,
    verify_plan_fingerprint,
    write_plan_files,
)
from unsql.workflow.reports import generate_and_save_turn_report
from unsql.workflow.sessions import (
    SessionSummary,
    format_sessions_table,
    get_session_transcript,
    list_audit_sessions,
)
from unsql.workflow.unsql_md import init_unsql_md

if TYPE_CHECKING:
    from unsql.engines.base import EngineAdapter


class AppService:
    """Core application facade serving TUI, headless CLI, and MCP transports."""

    def __init__(  # noqa: PLR0913
        self,
        gateway: ExecutionGateway,
        orchestrator: SessionOrchestrator | None = None,
        *,
        mode_manager: WorkflowModeManager | None = None,
        actor: Actor | None = None,
        user_data_dir: Path | str | None = None,
        exporter_fn: Any | None = None,
    ) -> None:
        self.gateway = gateway
        self.orchestrator = orchestrator or SessionOrchestrator(
            gateway=gateway,
            actor=actor,
        )
        self.exporter_fn = exporter_fn
        self.managed_policy = (
            getattr(gateway, "managed_policy", None)
            or (mode_manager.managed_policy if mode_manager else None)
            or load_managed_policy()
        )
        self.mode_manager = mode_manager or WorkflowModeManager(
            initial_mode="plan",
            initial_policy_mode=gateway.mode,
            managed_policy=self.managed_policy,
        )
        self.actor = actor or getattr(
            self.orchestrator, "actor", Actor(kind="system", id="system_unsql")
        )
        self.user_data_dir = (
            Path(user_data_dir) if user_data_dir is not None else get_default_user_data_dir()
        )
        provider = getattr(self.orchestrator, "default_provider", None)
        self.model_name: str = getattr(provider, "model_name", "unconfigured")
        self.connection_profiles: dict[str, Callable[[], EngineAdapter]] = {}
        self.database_connected = True
        self.last_turn: TurnResult | None = None

    def get_model(self) -> str:
        """Return the active AI model name."""
        return self.model_name

    def set_model(self, model_name: str) -> bool:
        """Switch active AI model while preserving connection, schema, history, policy and plans."""
        resolved = resolve_provider_for_model(model_name)
        if resolved is None:
            return False
        self.orchestrator.default_provider = resolved
        self.model_name = resolved.model_name
        return True

    def get_connection_info(self, *, include_tables: bool = True) -> dict[str, Any]:
        """Return safe, credential-free connection details for UI presentation."""
        if not self.database_connected:
            return {
                "engine": "",
                "database": "(none)",
                "connection_id": "",
                "read_only": True,
                "version": "",
                "user": "",
                "tables": [],
            }
        adapter = self.gateway.adapter
        ctx = getattr(adapter, "context", None)
        engine_name = getattr(ctx, "engine", type(adapter).__name__)
        raw_db = getattr(
            ctx,
            "database_name",
            getattr(ctx, "database", getattr(ctx, "file_path", "database")),
        )
        raw_str = str(raw_db) if raw_db else "database"
        if "@" in raw_str:
            db_str = raw_str.split("/")[-1] if "/" in raw_str else raw_str.split("@")[-1]
        elif raw_str:
            db_str = Path(raw_str).name
        else:
            db_str = "database"
        conn_id = getattr(self.gateway, "connection_id", "con_default")

        tables = []
        if include_tables:
            with contextlib.suppress(Exception):
                snapshot = adapter.introspect()
                tables = sorted(t.name for t in snapshot.tables)

        connection = getattr(adapter, "raw_connection", None)
        version = getattr(connection, "version", None) if engine_name == "oracle" else None
        return {
            "engine": engine_name,
            "database": db_str,
            "connection_id": conn_id,
            "read_only": bool(getattr(ctx, "read_only", False)),
            "version": str(version or getattr(ctx, "server_version", "")),
            "user": str(getattr(ctx, "role_name", "")),
            "tables": tables,
        }

    def activate_profile(self, alias: str) -> CommandResult:
        """Resolve a configured alias by connecting before changing the active target."""
        active = self.get_connection_info(include_tables=False)
        factory = self.connection_profiles.get(alias)
        if factory is None:
            same = alias in {active["connection_id"], active["database"]}
            return CommandResult(
                success=same,
                output=f"Already connected to {active['database']}."
                if same
                else f"Profile {alias!r} is unavailable. "
                "Use /connections to review configured profiles.",
                command_name="/use",
            )
        try:
            candidate = factory()
        except Exception as exc:
            safe_message = (
                getattr(exc, "message", "") if isinstance(exc, ConfigurationError) else ""
            )
            return CommandResult(
                success=False,
                output=safe_message
                or "Could not authenticate to that profile. Check its local credential reference.",
                command_name="/use",
            )
        self.gateway.activate_adapter(candidate)
        self.database_connected = True
        self.orchestrator.grounding_manager = GroundingManager()
        self.orchestrator.command_handler.paging.close()
        self.last_turn = None
        return CommandResult(
            success=True, output=f"Connected to profile {alias}.", command_name="/use"
        )

    def get_status(self) -> TwoAxisStatus:
        """Compute live two-axis status line facts (D-115)."""
        read_only_conn = not self.database_connected or self.gateway.context.read_only
        return self.mode_manager.compute_two_axis_status(
            read_only_connection=read_only_conn,
        )

    def execute_command(self, command_line: str) -> CommandResult:
        """Execute a slash or dot command through deterministic handlers."""
        clean = command_line.strip()
        if not clean:
            return CommandResult(success=True, output="", command_name="")

        try:
            parts = shlex.split(clean)
        except ValueError:
            parts = clean.split()

        if not parts:
            return CommandResult(success=True, output="", command_name="")

        cmd = parts[0].lower()
        args = parts[1:]

        handlers = {
            "/mode": self._handle_mode_command,
            "/plan": self._handle_plan_command,
            "/report": self._handle_report_command,
            "/sessions": self._handle_sessions_command,
            "/session": self._handle_sessions_command,
            "/init": self._handle_init_command,
            "/model": self._handle_model_command,
            "/conn": self._handle_conn_command,
            "/connection": self._handle_conn_command,
            "/connections": self._handle_connections_command,
            "/use": self._handle_use_command,
            "/disconnect": self._handle_disconnect_command,
            "/audit": self._handle_audit_command,
            "/undo": self._handle_undo_command,
            "/resume": self._handle_resume_command,
        }
        if not self.database_connected and cmd not in {
            "/disconnect",
            "/connections",
            "/use",
            "/help",
            ".help",
            "/mode",
            "/model",
            "/plan",
            "/report",
            "/audit",
            "/sessions",
            "/session",
            "/init",
            "/resume",
        }:
            return CommandResult(
                success=False,
                output="Connect to a profile before using the database.",
                command_name=cmd,
            )
        if cmd in handlers:
            return handlers[cmd](args)
        if cmd in {"/export", "/to_csv", "/to-csv"}:
            return self._handle_export_command(clean[len(cmd) :].lstrip())

        # Delegate to orchestrator command handler
        return self.orchestrator.command_handler.handle(
            command_line,
            adapter=self.gateway.adapter,
            grounding=None,
        )

    def _handle_connections_command(self, _args: list[str]) -> CommandResult:
        current = self.get_connection_info(include_tables=False)
        aliases = (
            "\n".join(sorted(self.connection_profiles)) or "No additional profiles configured."
        )
        return CommandResult(
            success=True,
            output=(
                f"Active: {current['engine']} / {current['database']} / {current['user']}\n\n"
                f"{aliases}"
            ),
            command_name="/connections",
        )

    def _handle_use_command(self, args: list[str]) -> CommandResult:
        if len(args) == 1:
            return self.activate_profile(args[0])
        return CommandResult(success=False, output="Usage: /use <profile>", command_name="/use")

    def _handle_disconnect_command(self, _args: list[str]) -> CommandResult:
        if self.database_connected:
            self.gateway.adapter.disconnect()
            self.database_connected = False
            self.orchestrator.command_handler.paging.close()
            self.last_turn = None
        return CommandResult(
            success=True, output="Database disconnected.", command_name="/disconnect"
        )

    def _handle_audit_command(self, _args: list[str]) -> CommandResult:
        try:
            transcript = self.get_session_transcript(self.gateway.session_id)
        except FileNotFoundError:
            return CommandResult(
                success=False,
                output="No audit events exist for this session yet.",
                command_name="/audit",
            )
        return CommandResult(success=True, output=transcript, command_name="/audit")

    def _handle_undo_command(self, _args: list[str]) -> CommandResult:
        # Only a durable, revalidated reversal may enter the gateway as a new plan.
        return CommandResult(
            success=False,
            output="No verified reversal is available for this session. No changes were made.",
            command_name="/undo",
        )

    def _handle_resume_command(self, _args: list[str]) -> CommandResult:
        """Inspect and resume a partially executed plan without manual re-runs (D-93)."""
        if getattr(self.orchestrator, "_last_plan", None) is None and hasattr(self.orchestrator, "restore_last_workflow"):
            self.orchestrator.restore_last_workflow()
        last_plan = getattr(self.orchestrator, "_last_plan", None)
        last_turn = getattr(self.orchestrator, "_last_turn_result", None) or self.last_turn
        if not last_plan or not last_turn:
            return CommandResult(
                success=False,
                output="No uncompleted plan in current session to resume.",
                command_name="/resume",
            )
        if last_turn.outcome == "Success":
            return CommandResult(
                success=True,
                output="Prior plan already completed successfully.",
                command_name="/resume",
            )
        try:
            resume_coord = getattr(self.orchestrator, "resume_coordinator", None) or ResumeCoordinator()
            resume_res = resume_coord.build_resume_plan(
                last_plan,
                last_turn,
                self.gateway.adapter,
            )
            if not resume_res.resumed_plan or not resume_res.resumed_plan.steps:
                return CommandResult(
                    success=True,
                    output="All steps of prior plan are already satisfied in the database.",
                    command_name="/resume",
                )
            turn_res = self.orchestrator.execute_plan(
                resume_res.resumed_plan,
                provider=self.orchestrator.default_provider,
                mode=self.mode_manager.get_effective_policy_mode(),
            )
            self.last_turn = turn_res
            return CommandResult(
                success=(turn_res.outcome == "Success"),
                output=turn_res.summary,
                command_name="/resume",
            )
        except Exception as exc:
            return CommandResult(
                success=False,
                output=f"Failed to resume plan: {exc}",
                command_name="/resume",
            )

    def _handle_mode_command(self, args: list[str]) -> CommandResult:
        if not args:
            status = self.get_status()
            return CommandResult(
                success=True,
                output=f"Current status: {status.summary()}",
                command_name="/mode",
            )
        target_mode = args[0].lower()
        if target_mode in ("plan", "build"):
            self.mode_manager.set_workflow_mode(target_mode)  # type: ignore[arg-type]
            status = self.get_status()
            return CommandResult(
                success=True,
                output=f"Switched to {target_mode} mode ({status.summary()})",
                command_name="/mode",
            )
        if target_mode in ("read-only", "ask-on-mutation", "ask-on-elevated-risk"):
            self.mode_manager.set_policy_mode(target_mode)  # type: ignore[arg-type]
            status = self.get_status()
            return CommandResult(
                success=True,
                output=f"Policy mode set to {target_mode} ({status.summary()})",
                command_name="/mode",
            )
        return CommandResult(
            success=False,
            output=(
                f"Unknown mode '{target_mode}'. Usage: /mode [plan | build | "
                "read-only | ask-on-mutation | ask-on-elevated-risk]"
            ),
            command_name="/mode",
        )

    def _handle_plan_command(self, args: list[str]) -> CommandResult:
        if not args:
            if self.last_turn and self.last_turn.plan_id:
                steps = "\n".join(
                    f"  {index}. {step.get('status', 'unknown')}"
                    for index, step in enumerate(self.last_turn.step_results, 1)
                )
                return CommandResult(
                    success=True,
                    output=(
                        f"Plan {self.last_turn.plan_id}\n{self.last_turn.summary}\n\nSteps\n{steps}"
                    ),
                    command_name="/plan",
                )
            return CommandResult(
                success=True,
                output="Plan commands: /plan show <plan_id> | /plan list",
                command_name="/plan",
            )
        subcmd = args[0].lower()
        if subcmd == "show":
            return self._handle_plan_show(args[1:])
        if subcmd == "list":
            return self._handle_plan_list()
        return CommandResult(
            success=False,
            output=f"Unknown plan subcommand '{subcmd}'. Usage: /plan show <id> | /plan list",
            command_name="/plan",
        )

    def _handle_plan_show(self, args: list[str]) -> CommandResult:
        if not args:
            return CommandResult(
                success=False,
                output="Usage: /plan show <plan_id>",
                command_name="/plan",
            )
        try:
            plan = self.load_plan(args[0])
            return CommandResult(
                success=True,
                output=render_plan_markdown(plan),
                command_name="/plan",
            )
        except FileNotFoundError:
            return CommandResult(
                success=False,
                output=f"Plan '{args[0]}' not found.",
                command_name="/plan",
            )

    def _handle_plan_list(self) -> CommandResult:
        plans_dir = get_default_user_data_dir() / "plans"
        if not plans_dir.exists():
            return CommandResult(
                success=True,
                output="No plans found.",
                command_name="/plan",
            )
        plan_files = sorted(plans_dir.glob("*.json"))
        if not plan_files:
            return CommandResult(
                success=True,
                output="No plans found.",
                command_name="/plan",
            )
        listing = "\n".join(f"- {p.stem}" for p in plan_files)
        return CommandResult(
            success=True,
            output=f"Stored plans:\n{listing}",
            command_name="/plan",
        )

    def run_statement(
        self,
        raw_sql: str,
        parameters: dict[str, Any] | None = None,
        *,
        purpose: str = "",
        actor: Actor | None = None,
    ) -> ExecutionGatewayResponse:
        """Execute a single SQL statement respecting the active workflow mode."""
        effective_mode = self.mode_manager.get_effective_policy_mode()
        return self.gateway.execute(
            raw_sql,
            parameters=parameters,
            purpose=purpose,
            mode=effective_mode,
            actor=actor or self.actor,
        )

    def inspect_schema(self, table_name: str | None = None) -> dict[str, Any]:
        """Introspect database schema and format structure for grounding (D-144)."""
        adapter = self.gateway.adapter
        snapshot = adapter.introspect()
        tables_data: list[dict[str, Any]] = []
        for tbl in snapshot.tables:
            if table_name and tbl.name.lower() != table_name.lower():
                continue
            pk_cols: list[str] = []
            fk_list: list[dict[str, Any]] = []
            for c in tbl.constraints:
                if c.type == "primary_key":
                    pk_cols.extend(c.columns)
                elif c.type == "foreign_key":
                    fk_list.append(
                        {
                            "columns": c.columns,
                            "target_table": c.referenced_table,
                            "target_columns": c.referenced_columns,
                            "on_delete": c.on_delete,
                            "on_update": c.on_update,
                        }
                    )
            cols_data = [
                {
                    "name": col.name,
                    "data_type": col.data_type,
                    "nullable": col.nullable,
                    "is_primary_key": col.name in pk_cols,
                    "default_value": col.default_value,
                }
                for col in tbl.columns
            ]
            tables_data.append(
                {
                    "name": tbl.name,
                    "columns": cols_data,
                    "primary_keys": pk_cols,
                    "foreign_keys": fk_list,
                }
            )
        ctx = getattr(adapter, "context", None)
        return {
            "engine": getattr(adapter, "engine_name", type(adapter).__name__),
            "database": getattr(ctx, "database_name", getattr(ctx, "database", "database")),
            "schema_fingerprint": snapshot.schema_fingerprint,
            "tables": tables_data,
        }

    def explain_query(
        self,
        sql: str,
        parameters: dict[str, Any] | None = None,
        *,
        actor: Actor | None = None,
    ) -> str:
        """Fetch query execution plan without executing mutations (D-95, INV-09)."""
        sql_upper = sql.upper()
        if "EXPLAIN" in sql_upper and "ANALYZE" in sql_upper:
            raise ValueError(
                "EXPLAIN ANALYZE is forbidden for preflight queries as it executes mutations (D-95)"
            )
        adapter = self.gateway.adapter
        grounding = self.orchestrator.grounding_manager.capture(adapter)
        validate_explain_query(sql, grounding.schema_snapshot, adapter.context.engine)
        if hasattr(adapter, "explain"):
            plan = adapter.explain(sql, parameters)
            if isinstance(plan, list):
                lines = []
                for row in plan:
                    if isinstance(row, dict):
                        lines.append(" | ".join(f"{k}: {v}" for k, v in row.items()))
                    else:
                        lines.append(str(row))
                return "\n".join(lines)
            return str(plan)
        gw_resp = self.gateway.execute(
            f"EXPLAIN {sql}",
            parameters=parameters,
            actor=actor or self.actor,
        )
        if gw_resp.rows:
            return "\n".join(str(r) for r in gw_resp.rows)
        return gw_resp.error_message or "No estimated plan was returned."

    def plan_query(self, prompt: str) -> dict[str, Any]:
        """Analyze statement and generate execution plan without executing writes (D-144)."""
        grounding = self.orchestrator.grounding_manager.capture(
            self.gateway.adapter,
        )
        dialect = getattr(self.gateway.adapter, "engine_name", "sqlite")
        clean_upper = prompt.strip().upper()
        sql_verbs = ("SELECT", "INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER", "MERGE")
        if clean_upper.startswith(sql_verbs):
            plan = self.orchestrator.planner.propose_plan_from_sql(
                prompt,
                grounding,
                dialect=dialect,
            )
        elif self.orchestrator.default_provider:
            plan = self.orchestrator.planner.propose_plan(
                prompt,
                grounding,
                provider=self.orchestrator.default_provider,
            )
        else:
            plan = self.orchestrator.planner.propose_plan_from_sql(
                prompt,
                grounding,
                dialect=dialect,
            )
        return {
            "plan_id": plan.plan_id,
            "schema_fingerprint": plan.schema_fingerprint,
            "assumptions": plan.assumptions,
            "steps": [
                {
                    "step_id": s.step_id,
                    "purpose": s.purpose,
                    "category": s.category,
                    "targets": [{"name": t.name, "kind": t.kind} for t in s.targets],
                    "preconditions": s.preconditions,
                    "postconditions": [
                        {"type": p.type, "parameters": p.parameters} for p in s.postconditions
                    ],
                    "declared_write_set": s.declared_write_set,
                }
                for s in plan.steps
            ],
        }

    def execute_turn(
        self,
        user_prompt: str,
        *,
        cancellation_token: CancellationToken | None = None,
        turn_id: str | None = None,
    ) -> TurnResult:
        """Execute a full conversational turn through the orchestrator under active mode."""
        effective_mode = self.mode_manager.get_effective_policy_mode()
        turn = self.orchestrator.execute_turn(
            user_prompt,
            mode=effective_mode,
            cancellation_token=cancellation_token,
            turn_id=turn_id,
        )
        self.last_turn = turn
        return turn

    def save_plan(
        self,
        plan: Plan,
        data_dir: Path | str | None = None,
    ) -> tuple[Path, Path]:
        """Save a plan to deterministic .md and .json files (D-137)."""
        return write_plan_files(plan, data_dir=data_dir)

    def load_plan(
        self,
        path_or_id: str | Path,
        data_dir: Path | str | None = None,
    ) -> Plan:
        """Load a plan from a .json file path or plan ID (D-137)."""
        return load_plan_from_file(path_or_id, data_dir=data_dir)

    def verify_plan_fingerprint(
        self,
        plan: Plan,
        current_fingerprint: str,
    ) -> tuple[bool, str | None]:
        """Verify that a plan's schema fingerprint matches the live database schema (D-137)."""
        return verify_plan_fingerprint(plan, current_fingerprint)

    def _handle_report_command(self, args: list[str]) -> CommandResult:
        if not args:
            if self.last_turn and self.gateway.audit_writer is not None:
                path = self.generate_turn_report(
                    self.last_turn.turn_id,
                    self.gateway.session_id,
                    data_dir=self.user_data_dir,
                )
                return CommandResult(
                    success=True,
                    output=path.read_text(encoding="utf-8"),
                    command_name="/report",
                )
            return CommandResult(
                success=False,
                output="Usage: /report <turn_id | path_to_report.md>",
                command_name="/report",
            )
        target = args[0]
        target_path = Path(target)
        if target_path.exists() and target_path.is_file():
            content = target_path.read_text(encoding="utf-8")
            return CommandResult(success=True, output=content, command_name="/report")

        reports_dir = get_default_user_data_dir() / "reports"
        candidate = reports_dir / f"{target}.md"
        if candidate.exists():
            content = candidate.read_text(encoding="utf-8")
            return CommandResult(success=True, output=content, command_name="/report")

        return CommandResult(
            success=False,
            output=f"Report not found for '{target}'.",
            command_name="/report",
        )

    def generate_turn_report(
        self,
        turn_id: str,
        session_id: str,
        data_dir: Path | str | None = None,
    ) -> Path:
        """Generate and save turn report markdown from audit events (D-138)."""
        return generate_and_save_turn_report(
            turn_id=turn_id,
            session_id=session_id,
            data_dir=data_dir,
        )

    def _handle_sessions_command(self, args: list[str]) -> CommandResult:
        if not args or args[0].lower() == "list":
            sessions = self.list_sessions()
            table = format_sessions_table(sessions)
            return CommandResult(success=True, output=table, command_name="/sessions")

        subcmd = args[0].lower()
        if subcmd == "show":
            if len(args) <= 1:
                return CommandResult(
                    success=False,
                    output="Usage: /sessions show <session_id>",
                    command_name="/sessions",
                )
            try:
                transcript = self.get_session_transcript(args[1])
                return CommandResult(success=True, output=transcript, command_name="/sessions")
            except FileNotFoundError:
                return CommandResult(
                    success=False,
                    output=f"Session '{args[1]}' not found in audit logs.",
                    command_name="/sessions",
                )

        return CommandResult(
            success=False,
            output=f"Unknown sessions subcommand '{subcmd}'. Usage: /sessions [list | show <id>]",
            command_name="/sessions",
        )

    def _handle_init_command(self, args: list[str]) -> CommandResult:
        overwrite = False
        target_dir = Path.cwd()
        if args:
            first = args[0].lower()
            if first in {"overwrite", "force"}:
                overwrite = True
            else:
                target_dir = Path(args[0])
                if len(args) > 1 and args[1].lower() in {"overwrite", "force"}:
                    overwrite = True

        target_file = target_dir / "UNSQL.md"
        if target_file.exists() and not overwrite:
            return CommandResult(
                success=False,
                output=(
                    "UNSQL.md already exists in current directory. "
                    "Use '/init overwrite' to replace it."
                ),
                command_name="/init",
            )

        try:
            snapshot = self.gateway.adapter.introspect()
            path, _ = init_unsql_md(
                working_dir=target_dir,
                snapshot=snapshot,
                overwrite=overwrite,
            )
            return CommandResult(
                success=True,
                output=f"Initialized UNSQL.md at '{path}' and recorded hash trust.",
                command_name="/init",
            )
        except Exception as exc:
            return CommandResult(
                success=False,
                output=f"Failed to initialize UNSQL.md: {exc}",
                command_name="/init",
            )

    def _handle_model_command(self, args: list[str]) -> CommandResult:
        if not args:
            return CommandResult(
                success=True,
                output=f"Active model: {self.get_model()}",
                command_name="/model",
            )
        new_model = args[0]
        if not self.set_model(new_model):
            return CommandResult(
                success=False,
                output=f"Model {new_model!r} has no configured provider credentials.",
                command_name="/model",
            )
        return CommandResult(
            success=True,
            output=f"Switched model to {new_model} (connection and state preserved)",
            command_name="/model",
        )

    def _handle_conn_command(self, args: list[str]) -> CommandResult:
        info = self.get_connection_info()
        tbls = ", ".join(info["tables"]) if info["tables"] else "(none)"
        lines = [
            f"Engine:      {info['engine']}",
            f"Database:    {info['database']}",
            f"Connection:  {info['connection_id']}",
            f"Read-Only:   {'Yes' if info['read_only'] else 'No'}",
            f"Tables ({len(info['tables'])}): {tbls}",
        ]
        return CommandResult(
            success=True,
            output="\n".join(lines),
            command_name="/connection",
        )

    def _handle_export_command(self, command_args: str) -> CommandResult:
        """Handle /export and /to_csv commands with safe result streaming (D-42, D-99)."""
        if not command_args:
            return CommandResult(
                success=True,
                output=(
                    "Usage: /export [output_file.csv] <SELECT query>\n"
                    "Note: In the TUI, typing /export opens the interactive export query popup."
                ),
                command_name="/export",
            )

        # Decode the optional path without tokenizing or rewriting the SQL text.
        path_token = re.match(r"""(?:"[^"]+"|'[^']+'|[^\s]+)(?:\s+|$)""", command_args)
        filename = path_token[0].strip().strip("\"'") if path_token else ""
        out_filename, sql = "export.csv", command_args
        if path_token and filename.lower().endswith((".csv", ".json")):
            out_filename, sql = filename, command_args[path_token.end() :]

        if not sql:
            return CommandResult(
                success=False,
                output="A SELECT query is required to export (D-99).",
                command_name="/export",
            )

        if self.exporter_fn is not None:
            try:
                report = self.exporter_fn(
                    gateway=self.gateway,
                    sql=sql,
                    output_path=out_filename,
                    export_format="json" if out_filename.lower().endswith(".json") else "csv",
                    actor=self.actor,
                    user_data_dir=self.user_data_dir,
                )
                rows_count = getattr(report, "rows_exported", 0)
                neutralized = getattr(report, "neutralized_cells_count", 0)
                redacted = getattr(report, "redacted_columns", [])
                sha256 = getattr(report, "file_sha256", "")
                out_path = getattr(report, "output_path", out_filename)
                fmt_str = "JSON" if out_filename.lower().endswith(".json") else "CSV"
                return CommandResult(
                    success=True,
                    output=(
                        f"✓ Exported {rows_count:,} rows to {out_path}\n"
                        f"  • Format: {fmt_str}\n"
                        f"  • Neutralized formula cells: {neutralized}\n"
                        f"  • Redacted columns: {', '.join(redacted) or 'none'}\n"
                        f"  • SHA-256: {sha256[:16]}..."
                    ),
                    command_name="/export",
                )
            except Exception as err:
                return CommandResult(
                    success=False,
                    output=f"Export failed: {err}",
                    command_name="/export",
                )

        return CommandResult(
            success=True,
            output=f"✓ Export requested for query: {sql} -> {out_filename}",
            command_name="/export",
        )

    def list_sessions(
        self,
        data_dir: Path | str | None = None,
    ) -> list[SessionSummary]:
        """List past audit sessions (D-139)."""
        target_dir = data_dir if data_dir is not None else self.user_data_dir
        return list_audit_sessions(data_dir=target_dir)

    def get_session_transcript(
        self,
        session_id: str,
        data_dir: Path | str | None = None,
    ) -> str:
        """Replay past session transcript read-only from audit log (D-139, D-93)."""
        target_dir = data_dir if data_dir is not None else self.user_data_dir
        return get_session_transcript(session_id, data_dir=target_dir)
