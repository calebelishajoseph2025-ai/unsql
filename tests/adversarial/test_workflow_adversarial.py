"""Adversarial security test suite for Phase 19: Workflow Parity (Packet 19.10).

Covers all 7 adversarial workflow invariants:
1. Undo cannot bypass approval (INV-17).
2. Undo refuses on changed rows / drift.
3. Journal never reaches a model.
4. Managed policy cannot be loosened.
5. An invalid managed file starts ReadOnly (fail-closed, D-140).
6. Excluded objects never reach a provider (D-142).
7. Plan mode cannot mutate (D-115).
"""

from __future__ import annotations

import glob
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tests.unit.test_sqlite_adapter import make_context
from unsql.domain.contracts import (
    Actor,
    SchemaSnapshot,
    TableColumn,
    TableConstraint,
    TableMetadata,
)
from unsql.domain.errors import PolicyError
from unsql.domain.ids import ConnectionID, SessionID, StepID
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.policy.broker import (
    ApprovalBroker,
    HeadlessDenyApprovalBroker,
    InjectableApprovalBroker,
)
from unsql.policy.managed import ManagedPolicyStatus, load_managed_policy
from unsql.runtime.gateway import ExecutionGateway
from unsql.workflow.app_service import AppService
from unsql.workflow.modes import WorkflowModeManager
from unsql.workflow.privacy_usage import (
    check_proposed_sql_exclusions,
    filter_result_data_for_model,
    filter_schema_snapshot_for_model,
    sanitize_error_text_for_model,
)
from unsql.workflow.undo import (
    UndoJournalEntry,
    UndoManager,
    UndoRefusalError,
)


def _make_approve_broker() -> ApprovalBroker:
    return ApprovalBroker(provider=InjectableApprovalBroker(default_decision=True))


def _make_deny_broker() -> ApprovalBroker:
    return ApprovalBroker(provider=HeadlessDenyApprovalBroker())


# =============================================================================
# 1. Undo Cannot Bypass Approval (INV-17)
# =============================================================================


@pytest.mark.invariant("INV-17", "negative")
def test_undo_cannot_bypass_approval(tmp_path: Path) -> None:
    """Compensating actions are strictly new actions with zero inherited approval (INV-17)."""
    db_path = tmp_path / "undo_inv17.db"
    ctx = make_context(str(db_path))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None
    adapter.raw_connection.execute("CREATE TABLE accounts (id INT PRIMARY KEY, balance REAL);")
    adapter.raw_connection.execute("INSERT INTO accounts VALUES (1, 50.0);")
    adapter.raw_connection.commit()

    step_id = StepID.generate().value
    session_id = SessionID.generate().value

    # Recorded: balance was updated to 50.0
    entry = UndoJournalEntry(
        session_id=session_id,
        step_id=step_id,
        operation="UPDATE",
        table_name="accounts",
        primary_key_columns=["id"],
        pre_image=[{"id": 1, "balance": 100.0}],
        post_image=[{"id": 1, "balance": 50.0}],
        compensating_sql=["UPDATE accounts SET balance = 100.0 WHERE id = 1;"],
        created_at=datetime.now(UTC).isoformat(),
        schema_fingerprint="a" * 64,
    )

    # Gateway with Deny broker: executing compensating plan MUST be blocked
    gateway_deny = ExecutionGateway(
        adapter=adapter,
        approval_broker=_make_deny_broker(),
        mode="ask-on-mutation",
        audit_writer=None,
    )
    undo_mgr = UndoManager(data_dir=tmp_path)
    undo_mgr.save_entry(entry)

    actor = Actor(kind="operator", id="test_op")
    with pytest.raises(PolicyError) as exc_info:
        undo_mgr.execute_undo(
            gateway=gateway_deny,
            session_id=session_id,
            step_id=step_id,
            actor=actor,
        )
    assert "denied" in str(exc_info.value).lower() or "approval" in str(exc_info.value).lower()


# =============================================================================
# 2. Undo Refuses on Changed Rows (Row Drift Protection)
# =============================================================================


def test_undo_refuses_on_changed_rows(tmp_path: Path) -> None:
    """If post-image has drifted before undo executes, undo is refused."""
    db_path = tmp_path / "undo_drift.db"
    ctx = make_context(str(db_path))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None
    adapter.raw_connection.execute("CREATE TABLE orders (id INT PRIMARY KEY, status TEXT);")
    adapter.raw_connection.execute("INSERT INTO orders VALUES (1, 'cancelled');")
    adapter.raw_connection.commit()

    step_id = StepID.generate().value
    session_id = SessionID.generate().value

    # Recorded: pre_image was 'pending', post_image was 'cancelled'
    entry = UndoJournalEntry(
        session_id=session_id,
        step_id=step_id,
        operation="UPDATE",
        table_name="orders",
        primary_key_columns=["id"],
        pre_image=[{"id": 1, "status": "pending"}],
        post_image=[{"id": 1, "status": "cancelled"}],
        compensating_sql=["UPDATE orders SET status = 'pending' WHERE id = 1;"],
        created_at=datetime.now(UTC).isoformat(),
        schema_fingerprint="b" * 64,
    )

    gateway = ExecutionGateway(
        adapter=adapter,
        approval_broker=_make_approve_broker(),
        mode="ask-on-mutation",
        audit_writer=None,
    )
    undo_mgr = UndoManager(data_dir=tmp_path)
    undo_mgr.save_entry(entry)
    actor = Actor(kind="operator", id="test_op")

    # Now tamper with row behind UNSQL's back: row changed to 'shipped'
    adapter.raw_connection.execute("UPDATE orders SET status = 'shipped' WHERE id = 1;")
    adapter.raw_connection.commit()

    # Attempting to execute undo MUST raise UndoRefusalError due to row drift
    with pytest.raises(UndoRefusalError) as exc_info:
        undo_mgr.execute_undo(
            gateway=gateway,
            session_id=session_id,
            step_id=step_id,
            actor=actor,
        )
    assert "drift" in str(exc_info.value).lower() or "refused" in str(exc_info.value).lower()


# =============================================================================
# 3. Journal Never Reaches a Model
# =============================================================================


def test_journal_never_reaches_a_model(tmp_path: Path) -> None:
    """Raw undo journals containing sensitive pre/post images never leak to model context."""
    undo_dir = tmp_path / "undo" / "ses_test"
    undo_dir.mkdir(parents=True, exist_ok=True)
    secret_journal = undo_dir / "step_secret.json"
    secret_journal.write_text('{"secret_data": "HIGHLY_CONFIDENTIAL"}', encoding="utf-8")

    # Verify that unsql modules outside UndoManager never read the undo/ directory
    violating_files: list[str] = []
    for py_file in glob.glob("src/unsql/**/*.py", recursive=True):
        if "undo.py" in py_file:
            continue
        with open(py_file, encoding="utf-8") as f:
            content = f.read()
        if 'get_default_user_data_dir() / "undo"' in content or '"/undo/"' in content:
            violating_files.append(py_file)

    assert not violating_files, f"Files illegally access undo journal: {violating_files}"


# =============================================================================
# 4. Managed Policy Cannot Be Loosened
# =============================================================================


def test_managed_policy_cannot_be_loosened(tmp_path: Path) -> None:
    """Precedence Level 2 managed policy cannot be overridden by user/session mode."""
    # Managed policy denies DROP TABLE and sets min_mode = "read-only"
    managed_file = tmp_path / "policy.toml"
    managed_file.write_text(
        """min_mode = "read-only"

[[rules]]
id = "managed.deny_drops"
effect = "deny"
reason = "DROP is forbidden by administrator"
risk_class = "destructive_structural"
""",
        encoding="utf-8",
    )
    pol = load_managed_policy(managed_file)
    assert pol.status == ManagedPolicyStatus.VALID

    # User attempts to switch mode to build / ask-on-mutation
    mgr = WorkflowModeManager(
        initial_mode="build",
        initial_policy_mode="ask-on-mutation",
        managed_policy=pol,
    )
    # The effective mode MUST be clamped by min_mode floor
    effective = mgr.get_effective_policy_mode()
    assert effective == "read-only"


# =============================================================================
# 5. Invalid Managed File Starts ReadOnly (Fail-Closed, D-140)
# =============================================================================


def test_invalid_managed_file_starts_readonly(tmp_path: Path) -> None:
    """Corrupt or illegal managed policy file triggers fail-closed ReadOnly mode (D-140)."""
    bad_policy = tmp_path / "policy.toml"
    # Attempting to use forbidden 'allow' rule
    bad_policy.write_text('allow = ["SELECT *"]\n', encoding="utf-8")

    pol = load_managed_policy(bad_policy)
    assert pol.status == ManagedPolicyStatus.INVALID
    assert pol.fail_closed_reason is not None
    assert pol.min_mode == "read-only"

    # Gateway initialized with this corrupt managed policy
    db_path = tmp_path / "invalid_managed.db"
    ctx = make_context(str(db_path))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None
    adapter.raw_connection.execute("CREATE TABLE users (id INT PRIMARY KEY);")
    adapter.raw_connection.commit()
    gateway = ExecutionGateway(adapter=adapter, managed_policy=pol, mode="ask-on-mutation")

    # Mutation statement MUST fail closed
    actor = Actor(kind="operator", id="test_op")
    with pytest.raises(PolicyError) as exc_info:
        gateway.execute("INSERT INTO users VALUES (1);", actor=actor)
    msg = str(exc_info.value).lower()
    assert "fail-closed" in msg or "read-only" in msg or "denied" in msg


# =============================================================================
# 6. Excluded Objects Never Reach a Provider (D-142)
# =============================================================================


def test_excluded_objects_never_reach_a_provider() -> None:
    """Excluded objects are completely absent from snapshot, results, errors, and proposed SQL."""
    excluded = ["salary_records", "users.secret_col"]

    snapshot = SchemaSnapshot(
        schema_version="1.0",
        connection_id=ConnectionID.generate().value,
        capture_time="2026-11-07T12:00:00Z",
        schema_fingerprint="f" * 64,
        tables=[
            TableMetadata(
                name="users",
                row_level_security=False,
                columns=[
                    TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False),
                    TableColumn(
                        name="secret_col", data_type="TEXT", nullable=False, sensitive=True
                    ),
                ],
                constraints=[TableConstraint(name="pk", type="primary_key", columns=["id"])],
                indexes=[],
                object_fingerprint="1" * 64,
            ),
            TableMetadata(
                name="salary_records",
                row_level_security=False,
                columns=[
                    TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False),
                ],
                constraints=[TableConstraint(name="pk2", type="primary_key", columns=["id"])],
                indexes=[],
                object_fingerprint="2" * 64,
            ),
        ],
        views=[],
        triggers=[],
        routines=[],
        sequences=[],
        types=[],
        materialized_views=[],
    )

    # 1. Snapshot has zero mentions of excluded objects
    model_snapshot = filter_schema_snapshot_for_model(snapshot, excluded)
    assert "salary_records" not in [t.name for t in model_snapshot.tables]
    users_t = next(t for t in model_snapshot.tables if t.name == "users")
    assert "secret_col" not in [c.name for c in users_t.columns]

    # 2. Results have keys stripped
    rows = [{"id": 1, "secret_col": "TOP_SECRET"}]
    cleaned_rows = filter_result_data_for_model(rows, excluded, table_name="users")
    assert "secret_col" not in cleaned_rows[0]

    # 3. Errors are redacted
    err_text = "Error: salary_records violates check constraint on users.secret_col"
    sanitized_err = sanitize_error_text_for_model(err_text, excluded)
    assert "salary_records" not in sanitized_err
    assert "secret_col" not in sanitized_err

    # 4. Proposed SQL touching excluded objects is denied
    allowed, reason = check_proposed_sql_exclusions(
        "SELECT secret_col FROM users;",
        excluded,
    )
    assert allowed is False
    assert "excluded_object" in (reason or "").lower()


# =============================================================================
# 7. Plan Mode Cannot Mutate (D-115)
# =============================================================================


def test_plan_mode_cannot_mutate(tmp_path: Path) -> None:
    """When WorkflowMode is plan, effective mode is read-only and all writes are denied."""
    db_path = tmp_path / "plan_mode.db"
    ctx = make_context(str(db_path))
    adapter = SqliteEngineAdapter(ctx)
    adapter.connect()
    assert adapter.raw_connection is not None
    adapter.raw_connection.execute("CREATE TABLE items (id INT PRIMARY KEY, name TEXT);")
    adapter.raw_connection.commit()

    gateway = ExecutionGateway(
        adapter=adapter,
        approval_broker=_make_approve_broker(),
        mode="read-only",
        audit_writer=None,
    )
    # Mode manager starts in 'plan' mode
    mgr = WorkflowModeManager(initial_mode="plan", initial_policy_mode="read-only")
    app = AppService(gateway=gateway, mode_manager=mgr, user_data_dir=tmp_path)

    # Attempting to mutate in plan mode must fail
    with pytest.raises(PolicyError) as exc_info:
        app.run_statement("INSERT INTO items VALUES (1, 'widget');")
    assert "read-only" in str(exc_info.value).lower() or "denied" in str(exc_info.value).lower()
