"""Unit tests for Packet 9.4 — Import Planning (D-98, INV-01, INV-02, INV-03, INV-07)."""

from __future__ import annotations

from pathlib import Path

import pytest

from unsql.domain.contracts import (
    ConnectionCapabilities,
    ConnectionContext,
    SchemaSnapshot,
    TableColumn,
    TableMetadata,
)
from unsql.domain.errors import ErrorCode, PolicyError, ValidationError
from unsql.engines.sqlite import SqliteEngineAdapter
from unsql.io.import_planner import (
    ExistingTableMode,
    ImportPlanBundle,
    build_import_plan,
)
from unsql.io.inspector import inspect_tabular_file
from unsql.io.paths import compute_file_sha256
from unsql.io.schema_proposal import apply_schema_overrides, propose_table_schema
from unsql.policy.broker import ApprovalBroker, InjectableApprovalBroker
from unsql.policy.evaluator import PolicyRule
from unsql.runtime.gateway import ExecutionGateway


def _empty_snapshot() -> SchemaSnapshot:
    return SchemaSnapshot(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        capture_time="2026-11-07T12:00:00Z",
        schema_fingerprint="a" * 64,
        tables=[],
        views=[],
        triggers=[],
        routines=[],
    )


def _snapshot_with_table(table_name: str, columns: list[tuple[str, str, bool]]) -> SchemaSnapshot:
    return SchemaSnapshot(
        connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        capture_time="2026-11-07T12:00:00Z",
        schema_fingerprint="b" * 64,
        tables=[
            TableMetadata(
                name=table_name,
                columns=[
                    TableColumn(name=n, data_type=dt, nullable=null, sensitive=False)
                    for n, dt, null in columns
                ],
                constraints=[],
                indexes=[],
                object_fingerprint="c" * 64,
                row_level_security=False,
            )
        ],
        views=[],
        triggers=[],
        routines=[],
    )


class TestImportPlanner:
    """Tests for DDL + parameterized batch generation, existing table modes, and SHA-256 binding."""

    def test_build_import_plan_batches_rows_and_binds_source_sha256(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "orders.csv"
        rows = ["order_id,customer,total"] + [f"{i},Cust_{i},{i * 10.5:.2f}" for i in range(1, 12)]
        csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")

        report = inspect_tabular_file(csv_path)
        proposal = apply_schema_overrides(propose_table_schema(report, engine="sqlite"))
        sha = compute_file_sha256(csv_path)

        bundle = build_import_plan(
            report=report,
            proposal=proposal,
            schema_snapshot=_empty_snapshot(),
            source_file_sha256=sha,
            batch_size=5,
        )

        assert isinstance(bundle, ImportPlanBundle)
        assert bundle.source_file_sha256 == sha
        assert bundle.rows_read == 11
        assert bundle.rows_planned == 11
        assert len(bundle.rejected_rows) == 0

        # 1 CREATE TABLE step + 3 INSERT batch steps (5 + 5 + 1 rows) = 4 steps
        assert len(bundle.plan.steps) == 4
        assert bundle.plan.steps[0].category == "structural"
        assert "CREATE TABLE" in bundle.proposals[0].sql

        for idx in (1, 2, 3):
            assert bundle.plan.steps[idx].category == "bounded_write"
            assert bundle.proposals[idx].sql.startswith('INSERT INTO "orders"')
            assert bundle.proposals[idx].parameters["_source_file_sha256"] == sha

        # Verify changing source_file_sha256 alters action_fingerprint on every step (D-98)
        bundle_alt = build_import_plan(
            report=report,
            proposal=proposal,
            schema_snapshot=_empty_snapshot(),
            source_file_sha256="f" * 64,
            batch_size=5,
        )
        for a1, a2 in zip(bundle.analyzed_statements, bundle_alt.analyzed_statements, strict=True):
            assert a1.action_fingerprint != a2.action_fingerprint

    def test_existing_table_modes_fail_append_and_replace(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "users.csv"
        csv_path.write_text("id,name\n1,Alice\n2,Bob\n", encoding="utf-8")
        report = inspect_tabular_file(csv_path)
        proposal = apply_schema_overrides(propose_table_schema(report, engine="sqlite"))
        sha = compute_file_sha256(csv_path)

        existing_snap = _snapshot_with_table(
            "users",
            [("id", "INTEGER", False), ("name", "TEXT", False)],
        )

        # 1. Default `fail` rejects when table exists (D-98)
        with pytest.raises(ValidationError) as exc_fail:
            build_import_plan(
                report=report,
                proposal=proposal,
                schema_snapshot=existing_snap,
                source_file_sha256=sha,
                on_existing=ExistingTableMode.FAIL,
            )
        assert "already exists" in exc_fail.value.message.lower()

        # 2. `append` with compatible schema generates only INSERT batches (no CREATE TABLE)
        bundle_append = build_import_plan(
            report=report,
            proposal=proposal,
            schema_snapshot=existing_snap,
            source_file_sha256=sha,
            on_existing=ExistingTableMode.APPEND,
        )
        assert len(bundle_append.plan.steps) == 1
        assert bundle_append.plan.steps[0].category == "bounded_write"
        assert bundle_append.proposals[0].sql.startswith('INSERT INTO "users"')

        # 3. `append` with incompatible schema (missing column) fails closed
        incompatible_snap = _snapshot_with_table("users", [("id", "INTEGER", False)])
        with pytest.raises(ValidationError) as exc_incompat:
            build_import_plan(
                report=report,
                proposal=proposal,
                schema_snapshot=incompatible_snap,
                source_file_sha256=sha,
                on_existing=ExistingTableMode.APPEND,
            )
        assert "compatible" in exc_incompat.value.message.lower()

        # 4. `replace` adds destructive_structural DROP TABLE step before CREATE + INSERT (D-98)
        bundle_replace = build_import_plan(
            report=report,
            proposal=proposal,
            schema_snapshot=existing_snap,
            source_file_sha256=sha,
            on_existing=ExistingTableMode.REPLACE,
        )
        assert len(bundle_replace.plan.steps) == 3
        assert bundle_replace.plan.steps[0].category == "destructive_structural"
        assert bundle_replace.proposals[0].sql == 'DROP TABLE "users";'
        assert bundle_replace.plan.steps[1].category == "structural"
        assert bundle_replace.plan.steps[2].category == "bounded_write"

    def test_import_steps_cannot_bypass_execution_gateway_policy(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "sensitive_import.csv"
        csv_path.write_text("id,val\n1,secret\n", encoding="utf-8")
        report = inspect_tabular_file(csv_path)
        proposal = apply_schema_overrides(propose_table_schema(report, engine="sqlite"))
        sha = compute_file_sha256(csv_path)

        db_path = tmp_path / "test_policy.db"
        ctx = ConnectionContext(
            connection_id="con_01ARZ3NDEKTSV4RRFFQ69G5FAV",
            engine="sqlite",
            server_version="3.45.0",
            database_name=str(db_path),
            schema_name="main",
            role_name="default",
            read_only=False,
            policy_set_id="pol_default",
            capabilities=ConnectionCapabilities(
                transactional_ddl=True,
                savepoints=True,
                cancellation=True,
                preview_rollback_safe=True,
                write_observation=True,
            ),
            secret_references={},
        )
        adapter = SqliteEngineAdapter(ctx)
        adapter.connect()
        try:
            bundle = build_import_plan(
                report=report,
                proposal=proposal,
                schema_snapshot=adapter.introspect(),
                source_file_sha256=sha,
            )

            # Read-only gateway blocks import DDL/DML
            ro_gateway = ExecutionGateway(adapter, mode="read-only")
            with pytest.raises(PolicyError) as exc_ro:
                ro_gateway.execute(
                    bundle.proposals[0].sql,
                    bundle.proposals[0].parameters,
                    step_id=bundle.proposals[0].step_id,
                )
            assert exc_ro.value.error_code == ErrorCode.POLICY_DENIED

            # Custom deny rule on target table blocks import DDL/DML even in build mode
            deny_rule = PolicyRule(
                id="deny_sensitive_import",
                effect="deny",
                level=3,
                object="sensitive_import",
                reason="Import into sensitive_import is forbidden by policy",
            )
            approver = InjectableApprovalBroker(default_decision=True)
            deny_gateway = ExecutionGateway(
                adapter,
                mode="ask-on-mutation",
                policy_rules=[deny_rule],
                approval_broker=ApprovalBroker(provider=approver),
            )
            with pytest.raises(PolicyError) as exc_deny:
                deny_gateway.execute(
                    bundle.proposals[0].sql,
                    bundle.proposals[0].parameters,
                    step_id=bundle.proposals[0].step_id,
                )
            assert exc_deny.value.error_code == ErrorCode.POLICY_DENIED
        finally:
            adapter.disconnect()
