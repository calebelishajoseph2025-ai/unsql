"""Lifecycle Hook Manager (Packet 12.6, D-103).

Dispatches versioned lifecycle events to external subprocess hooks.
Enforces 5s timeout, payload secret redaction, and deterministic fail-closed exit contracts.
"""

from __future__ import annotations

import json
import subprocess
from typing import Any

from unsql.domain.redaction import Redactor, RedactorProtocol
from unsql.events.audit import AuditEvent
from unsql.events.bus import EventBus
from unsql.hooks.contracts import HookDecision, HookDefinition, HookRunner, LifecycleEvent

_EXIT_ALLOW = 0
_EXIT_BLOCK = 2


class SubprocessHookRunner(HookRunner):
    """Executes external hook processes with strict timeout and I/O isolation."""

    def run_hook(
        self,
        hook: HookDefinition,
        payload_json: str,
        timeout_seconds: float = 5.0,
    ) -> tuple[int, str]:
        try:
            proc = subprocess.Popen(  # noqa: S603
                hook.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            stdout, stderr = proc.communicate(
                input=payload_json,
                timeout=timeout_seconds,
            )
            output = stderr.strip() if stderr else stdout.strip()
            return proc.returncode, output
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            raise TimeoutError(f"Hook '{hook.name}' timed out after {timeout_seconds}s") from exc
        except Exception as exc:
            return -1, str(exc)


class LifecycleHookManager:
    """Coordinates lifecycle hook execution and aggregates policy decisions."""

    def __init__(
        self,
        hooks: list[HookDefinition] | None = None,
        runner: HookRunner | None = None,
        redactor: RedactorProtocol | None = None,
        event_bus: EventBus | None = None,
    ) -> None:
        self.hooks = list(hooks or [])
        self.runner = runner or SubprocessHookRunner()
        self.redactor = redactor or Redactor()
        self.event_bus = event_bus

    def register_hook(self, hook: HookDefinition) -> None:
        """Register an additional lifecycle hook."""
        self.hooks.append(hook)

    def dispatch(
        self,
        event: LifecycleEvent,
        payload: dict[str, Any],
        session_id: str,
        step_id: str,
        turn_id: str,
    ) -> HookDecision:
        """Dispatch lifecycle event to all subscribed hooks under strict fail-closed contract."""
        active_hooks = [h for h in self.hooks if h.enabled and h.event == event]
        if not active_hooks:
            return HookDecision(allowed=True)

        # Ensure all sensitive credentials/tokens in payload are scrubbed (D-87, D-103)
        redacted_payload = self.redactor.redact(payload)
        envelope = {
            "event": event.value,
            "session_id": session_id,
            "step_id": step_id,
            "turn_id": turn_id,
            "data": redacted_payload,
        }
        envelope_json = json.dumps(envelope)

        for hook in active_hooks:
            try:
                exit_code, msg = self.runner.run_hook(
                    hook=hook,
                    payload_json=envelope_json,
                    timeout_seconds=hook.timeout_seconds,
                )
            except TimeoutError as exc:
                self._record_audit_error(hook.name, event.value, str(exc), step_id, turn_id)
                return HookDecision(
                    allowed=False,
                    blocked_by_hook=hook.name,
                    reason=f"Hook timed out: {exc}",
                    exit_code=-1,
                    timed_out=True,
                )
            except Exception as exc:
                self._record_audit_error(hook.name, event.value, str(exc), step_id, turn_id)
                return HookDecision(
                    allowed=False,
                    blocked_by_hook=hook.name,
                    reason=f"Hook crashed: {exc}",
                    exit_code=-1,
                )

            # Contract evaluation: 0 = allow, 2 = block, others = fail-closed block
            if exit_code == _EXIT_ALLOW:
                continue

            if exit_code == _EXIT_BLOCK:
                reason = msg if msg else f"Explicit block by hook '{hook.name}'"
                return HookDecision(
                    allowed=False,
                    blocked_by_hook=hook.name,
                    reason=reason,
                    exit_code=_EXIT_BLOCK,
                )

            # Any other non-zero code is an abnormal termination -> fail closed
            return HookDecision(
                allowed=False,
                blocked_by_hook=hook.name,
                reason=f"Hook exited abnormally with code {exit_code}: {msg}",
                exit_code=exit_code,
            )

        return HookDecision(allowed=True)

    def _record_audit_error(
        self, hook_name: str, event_name: str, error_msg: str, step_id: str, turn_id: str
    ) -> None:
        if self.event_bus is None:
            return

        self.event_bus.publish(
            AuditEvent(
                event_type="hook.error",
                payload={"hook": hook_name, "lifecycle_event": event_name, "error": error_msg},
                step_id=step_id,
                turn_id=turn_id,
            )
        )
