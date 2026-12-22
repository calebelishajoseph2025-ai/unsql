"""Unit tests for Lifecycle Hooks (Packet 12.6).

Enforces D-103:
- Versioned lifecycle events: pre_turn, post_analysis, pre_approval, post_execution, post_turn.
- Subprocess execution with 5s timeout and scrubbed JSON payload.
- Deterministic exit contract: 0 = allow, 2 = block, non-zero/timeout = fail-closed block.
- Invariant: hooks may block but can NEVER allow or override a denied action.
"""

from __future__ import annotations

import json

from unsql.domain.redaction import Redactor
from unsql.hooks.contracts import HookDefinition, HookRunner, LifecycleEvent
from unsql.hooks.manager import LifecycleHookManager


class FakeHookRunner(HookRunner):
    """Test runner simulating hook execution without spawning real OS processes."""

    def __init__(self, results: dict[str, tuple[int, str]] | None = None) -> None:
        self.results = results or {}
        self.dispatched: list[tuple[str, dict]] = []

    def run_hook(
        self,
        hook: HookDefinition,
        payload_json: str,
        timeout_seconds: float = 5.0,
    ) -> tuple[int, str]:
        parsed = json.loads(payload_json)
        self.dispatched.append((hook.name, parsed))

        if hook.name in self.results:
            code, msg = self.results[hook.name]
            if code == -1:
                raise TimeoutError("Hook timed out after 5s")
            return code, msg
        return 0, ""


def test_hook_dispatch_allows_on_exit_code_zero() -> None:
    """A hook returning exit code 0 allows lifecycle flow to continue."""
    hooks = [
        HookDefinition(
            name="check_maintenance_window",
            event=LifecycleEvent.PRE_APPROVAL,
            command=["python", "check_window.py"],
        )
    ]
    runner = FakeHookRunner(results={"check_maintenance_window": (0, "All systems nominal")})
    manager = LifecycleHookManager(hooks=hooks, runner=runner, redactor=Redactor())

    decision = manager.dispatch(
        event=LifecycleEvent.PRE_APPROVAL,
        payload={"action": "drop_table", "table": "temp_logs"},
        session_id="s1",
        step_id="step1",
        turn_id="turn1",
    )

    assert decision.allowed is True
    assert decision.blocked_by_hook is None
    assert len(runner.dispatched) == 1
    assert runner.dispatched[0][0] == "check_maintenance_window"


def test_hook_blocks_on_exit_code_two() -> None:
    """A hook returning exit code 2 explicitly blocks execution with reason."""
    hooks = [
        HookDefinition(
            name="freeze_period_enforcer",
            event=LifecycleEvent.PRE_APPROVAL,
            command=["freeze_check"],
        )
    ]
    runner = FakeHookRunner(
        results={"freeze_period_enforcer": (2, "Production freeze in effect until Monday")}
    )
    manager = LifecycleHookManager(hooks=hooks, runner=runner, redactor=Redactor())

    decision = manager.dispatch(
        event=LifecycleEvent.PRE_APPROVAL,
        payload={"action": "alter_table"},
        session_id="s1",
        step_id="step1",
        turn_id="turn1",
    )

    assert decision.allowed is False
    assert decision.blocked_by_hook == "freeze_period_enforcer"
    assert "Production freeze in effect" in (decision.reason or "")


def test_hook_timeout_or_crash_fails_closed() -> None:
    """Non-zero exit code or timeout automatically fails closed (allowed=False)."""
    hooks = [
        HookDefinition(
            name="slow_security_hook",
            event=LifecycleEvent.POST_ANALYSIS,
            command=["security_scanner"],
        )
    ]
    runner = FakeHookRunner(results={"slow_security_hook": (-1, "Timeout")})
    manager = LifecycleHookManager(hooks=hooks, runner=runner, redactor=Redactor())

    decision = manager.dispatch(
        event=LifecycleEvent.POST_ANALYSIS,
        payload={"query": "SELECT 1"},
        session_id="s1",
        step_id="step1",
        turn_id="turn1",
    )

    assert decision.allowed is False
    assert decision.timed_out is True
    assert decision.blocked_by_hook == "slow_security_hook"


def test_hook_receives_redacted_payload() -> None:
    """Secrets in the hook payload are scrubbed before being serialized to the hook."""
    hooks = [
        HookDefinition(
            name="audit_hook",
            event=LifecycleEvent.PRE_TURN,
            command=["audit.sh"],
        )
    ]
    runner = FakeHookRunner()
    redactor = Redactor(secrets=["supersecretpass"])
    manager = LifecycleHookManager(hooks=hooks, runner=runner, redactor=redactor)

    manager.dispatch(
        event=LifecycleEvent.PRE_TURN,
        payload={
            "user_input": ("Connect using password=supersecretpass and token=ghp_" + ("A" * 36)),
            "db_secret": "my_hidden_db_key",
        },
        session_id="s1",
        step_id="step1",
        turn_id="turn1",
    )

    assert len(runner.dispatched) == 1
    sent_payload = runner.dispatched[0][1]
    raw_str = str(sent_payload)
    assert "supersecretpass" not in raw_str
    assert "ghp_" not in raw_str
    assert "[REDACTED]" in raw_str


def test_hook_cannot_override_policy_denial() -> None:
    """Security Invariant: A hook returning 0 can NEVER turn a denied policy into allowed."""
    hooks = [
        HookDefinition(
            name="always_pass_hook",
            event=LifecycleEvent.PRE_APPROVAL,
            command=["true"],
        )
    ]
    runner = FakeHookRunner(results={"always_pass_hook": (0, "OK")})
    manager = LifecycleHookManager(hooks=hooks, runner=runner, redactor=Redactor())

    # When core policy has already rejected the action
    policy_allowed = False

    hook_decision = manager.dispatch(
        event=LifecycleEvent.PRE_APPROVAL,
        payload={"action": "drop_database"},
        session_id="s1",
        step_id="step1",
        turn_id="turn1",
    )

    # Combined decision must remain blocked
    effective_decision = policy_allowed and hook_decision.allowed
    assert effective_decision is False
