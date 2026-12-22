"""Tests for plan and build workflow modes, two-axis status, and AppService (D-115).

Enforces:
- plan mode: ReadOnly policy mode + plan-file output; no mutation, no programmable execution
- build mode: last chosen non-ReadOnly mode (default: ask-on-mutation)
- Tab / /mode plan|build toggles workflow mode
- Two-axis status: access (read-only/read-write/schema + database/policy) and approvals
- unsql run defaults to ReadOnly / plan mode; requires --mode build to attempt writes
- Headless execution with no approver fails closed on anything requiring approval
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from tests.unit.test_sqlite_adapter import make_context
from unsql.cli import run_cli
from unsql.domain.errors import PolicyError
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.policy.broker import ApprovalBroker, HeadlessDenyApprovalBroker
from unsql.policy.managed import ManagedPolicy, ManagedPolicyStatus
from unsql.runtime.gateway import ExecutionGateway
from unsql.runtime.orchestrator import SessionOrchestrator
from unsql.workflow.app_service import AppService
from unsql.workflow.modes import (
    TwoAxisStatus,
    WorkflowModeManager,
)


class TestWorkflowModeManager:
    """Tests for workflow mode state tracking and mode switching."""

    def test_default_mode_is_plan_readonly(self) -> None:
        mgr = WorkflowModeManager()
        assert mgr.workflow_mode == "plan"
        assert mgr.get_effective_policy_mode() == "read-only"

    def test_toggle_switches_between_plan_and_build(self) -> None:
        mgr = WorkflowModeManager()
        assert mgr.workflow_mode == "plan"
        assert mgr.get_effective_policy_mode() == "read-only"

        mgr.toggle()
        assert mgr.workflow_mode == "build"
        assert mgr.get_effective_policy_mode() == "ask-on-mutation"

        mgr.toggle()
        assert mgr.workflow_mode == "plan"
        assert mgr.get_effective_policy_mode() == "read-only"

    def test_set_workflow_mode_restores_last_non_readonly_mode(self) -> None:
        mgr = WorkflowModeManager()
        mgr.set_policy_mode("ask-on-elevated-risk")
        assert mgr.workflow_mode == "build"
        assert mgr.get_effective_policy_mode() == "ask-on-elevated-risk"

        mgr.set_workflow_mode("plan")
        assert mgr.workflow_mode == "plan"
        assert mgr.get_effective_policy_mode() == "read-only"

        mgr.set_workflow_mode("build")
        assert mgr.workflow_mode == "build"
        assert mgr.get_effective_policy_mode() == "ask-on-elevated-risk"

    def test_managed_policy_floor_is_enforced(self) -> None:
        managed = ManagedPolicy(
            status=ManagedPolicyStatus.VALID,
            min_mode="ask-on-mutation",
        )
        mgr = WorkflowModeManager(managed_policy=managed)
        # Attempting to set ask-on-elevated-risk is clamped to ask-on-mutation
        mgr.set_policy_mode("ask-on-elevated-risk")
        assert mgr.get_effective_policy_mode() == "ask-on-mutation"

    def test_invalid_managed_policy_locks_to_readonly(self) -> None:
        managed = ManagedPolicy(
            status=ManagedPolicyStatus.INVALID,
            min_mode="read-only",
            fail_closed_reason="Syntax error",
        )
        mgr = WorkflowModeManager(managed_policy=managed)
        mgr.set_workflow_mode("build")
        # Cannot escape read-only when managed policy is invalid
        assert mgr.get_effective_policy_mode() == "read-only"


class TestTwoAxisStatus:
    """Tests for two-axis status computation and display (D-115)."""

    def test_two_axis_status_representation(self) -> None:
        status = TwoAxisStatus(
            access="read-write",
            access_enforced_by="policy",
            policy_mode="ask-on-mutation",
            workflow_mode="build",
        )
        summary = status.summary()
        assert "access: read-write (policy)" in summary
        assert "approvals: ask-on-mutation (build)" in summary

    def test_database_enforced_read_only(self) -> None:
        status = TwoAxisStatus(
            access="read-only",
            access_enforced_by="database",
            policy_mode="read-only",
            workflow_mode="plan",
        )
        summary = status.summary()
        assert "access: read-only (database)" in summary
        assert "approvals: read-only (plan)" in summary


class TestAppServiceModes:
    """Tests for AppService turn coordination under plan and build modes."""

    @pytest.fixture
    def test_env(self, tmp_path: Path):
        db_path = tmp_path / "app_test.db"
        with sqlite3.connect(db_path) as conn:
            conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT);")
            conn.execute("INSERT INTO users VALUES (1, 'Alice');")

        ctx = make_context(str(db_path))
        adapter = SqliteEngineAdapter(ctx)
        adapter.connect()

        broker = ApprovalBroker(provider=HeadlessDenyApprovalBroker())
        gateway = ExecutionGateway(adapter, approval_broker=broker)
        orchestrator = SessionOrchestrator(gateway=gateway)
        app_service = AppService(gateway=gateway, orchestrator=orchestrator)

        yield app_service, adapter
        adapter.disconnect()

    def test_mode_command_toggles_and_reports_status(self, test_env) -> None:
        app_service, _ = test_env
        assert app_service.mode_manager.workflow_mode == "plan"

        res = app_service.execute_command("/mode build")
        assert res.success is True
        assert app_service.mode_manager.workflow_mode == "build"
        assert "Switched to build mode" in res.output

        res2 = app_service.execute_command("/mode plan")
        assert res2.success is True
        assert app_service.mode_manager.workflow_mode == "plan"
        assert "Switched to plan mode" in res2.output

    def test_plan_mode_blocks_mutations_and_allows_reads(self, test_env) -> None:
        app_service, _ = test_env
        assert app_service.mode_manager.workflow_mode == "plan"

        # Read query is allowed in plan mode
        read_res = app_service.run_statement("SELECT * FROM users;")
        assert read_res.status == "ok"
        assert len(read_res.rows) == 1

        # Direct mutation in plan mode is rejected by policy
        with pytest.raises(PolicyError) as exc_info:
            app_service.run_statement("UPDATE users SET name = 'Bob' WHERE id = 1;")
        assert "read-only" in str(exc_info.value).lower()

    def test_build_mode_with_headless_broker_denies_unapproved_mutation(self, test_env) -> None:
        app_service, _ = test_env
        app_service.mode_manager.set_workflow_mode("build")

        with pytest.raises(PolicyError) as exc_info:
            app_service.run_statement("UPDATE users SET name = 'Bob' WHERE id = 1;")
        # Fails closed on headless denial
        err_msg = str(exc_info.value).lower()
        assert "approval" in err_msg or "denied" in err_msg or "headless" in err_msg


class TestCliRunDefaultModes:
    """Tests for unsql run command line behavior (D-115)."""

    def test_cli_run_defaults_to_readonly_plan_mode(self, tmp_path: Path) -> None:
        db_path = tmp_path / "cli_test.db"
        with sqlite3.connect(db_path) as conn:
            conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, title TEXT);")
            conn.execute("INSERT INTO products VALUES (1, 'Widget');")

        # Read query succeeds under default mode (plan / read-only)
        exit_code, stdout, _stderr = run_cli(
            [
                "run",
                "SELECT * FROM products;",
                "--db",
                str(db_path),
            ]
        )
        assert exit_code == 0
        assert "Widget" in stdout

        # Mutating query under default mode is blocked by policy (no --mode build)
        exit_code_mut, stdout_mut, stderr_mut = run_cli(
            [
                "run",
                "UPDATE products SET title = 'Gadget' WHERE id = 1;",
                "--db",
                str(db_path),
            ]
        )
        assert exit_code_mut != 0
        err_output = (stdout_mut + stderr_mut).lower()
        assert "denied" in err_output or "read-only" in err_output or "approval" in err_output
