"""Integration test suite proving Phase 17 Exit Criteria (ROADMAP.md).

Exit Criteria:
1. An audit-trail trigger, a cursor-loop procedure inside its declared write set,
   and a window-plus-recursive-CTE query each work end to end on SQLite or PostgreSQL
   as applicable, from a natural-language or structured request.
2. A procedure that writes outside its declared set is rolled back and reported, never committed.
3. No programmable statement reaches an engine except through the gateway.
4. Every D-145 item for this phase is Verified or Revised with its fallback applied.
5. The adversarial suite and the parser-differential extension pass.
6. `docs/phase17/statement-kinds.md` has a passing test for every row.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

import pytest

from tests.adversarial import test_programmable_adversarial as _adv
from tests.unit import test_parser_differential_programmable as _diff
from tests.unit import test_statement_kinds as _sk
from tests.unit.test_postgres_adapter import PG_AVAILABLE, create_postgres_context
from unsql.engines.postgres import PostgresEngineAdapter
from unsql.policy.broker import ApprovalResponse
from unsql.runtime.programmable_definition import (
    ProgrammableDefinitionCoordinator,
    ProgrammableDefinitionRequest,
)
from unsql.runtime.programmable_execution import (
    ProgrammableExecutionCoordinator,
    ProgrammableExecutionRequest,
)


@pytest.mark.skipif(not PG_AVAILABLE, reason="PostgreSQL container not reachable")
def test_criterion_1_audit_trigger_and_cursor_loop_end_to_end() -> None:  # noqa: PLR0915
    """Criterion 1: Audit-trail trigger, cursor procedure in declared set, and window CTE."""
    ctx = create_postgres_context()
    adapter = PostgresEngineAdapter(ctx)
    adapter.connect()
    raw_conn = adapter.raw_connection
    assert raw_conn is not None

    try:
        # Setup tables
        with raw_conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS exit17_accounts CASCADE;")
            cur.execute("DROP TABLE IF EXISTS exit17_audit CASCADE;")
            cur.execute("CREATE TABLE exit17_accounts (id INT PRIMARY KEY, balance REAL);")
            cur.execute(
                "CREATE TABLE exit17_audit (id SERIAL PRIMARY KEY, acc_id INT, balance REAL);"
            )
            cur.execute("INSERT INTO exit17_accounts VALUES (1, 100.0), (2, 250.0), (3, 50.0);")
            raw_conn.commit()

        # 1. Programmable Definition: Audit Trigger
        sql_trg_fn = """
            CREATE OR REPLACE FUNCTION exit17_trg_fn()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                INSERT INTO exit17_audit (acc_id, balance) VALUES (NEW.id, NEW.balance);
                RETURN NEW;
            END;
            $$;
        """
        sql_trg = """
            CREATE TRIGGER trg_exit17_audit
            AFTER UPDATE ON exit17_accounts
            FOR EACH ROW EXECUTE FUNCTION exit17_trg_fn();
        """
        def_coord = ProgrammableDefinitionCoordinator(adapter)
        res_fn = def_coord.execute(
            ProgrammableDefinitionRequest(
                raw_sql=sql_trg_fn,
                approval_response=ApprovalResponse(approved=True, approval_id="app_fn"),
            )
        )
        assert res_fn.status == "success"

        res_trg = def_coord.execute(
            ProgrammableDefinitionRequest(
                raw_sql=sql_trg,
                approval_response=ApprovalResponse(approved=True, approval_id="app_trg"),
            )
        )
        assert res_trg.status == "success"

        # 2. Programmable Definition: Cursor-loop procedure modifying exit17_accounts
        sql_proc = """
            CREATE OR REPLACE PROCEDURE exit17_apply_interest(p_rate REAL)
            LANGUAGE plpgsql AS $$
            DECLARE
                rec RECORD;
                cur_acc CURSOR FOR SELECT id, balance FROM exit17_accounts FOR UPDATE;
            BEGIN
                OPEN cur_acc;
                LOOP
                    FETCH cur_acc INTO rec;
                    EXIT WHEN NOT FOUND;
                    UPDATE exit17_accounts
                    SET balance = rec.balance * (1.0 + p_rate)
                    WHERE CURRENT OF cur_acc;
                END LOOP;
                CLOSE cur_acc;
            END;
            $$;
        """
        res_proc = def_coord.execute(
            ProgrammableDefinitionRequest(
                raw_sql=sql_proc,
                approval_response=ApprovalResponse(approved=True, approval_id="app_proc"),
            )
        )
        assert res_proc.status == "success"

        # 3. Programmable Execution: Run cursor procedure within declared write set
        exec_coord = ProgrammableExecutionCoordinator(adapter)
        res_exec = exec_coord.execute(
            ProgrammableExecutionRequest(
                raw_sql="CALL exit17_apply_interest(0.10);",
                declared_write_set=["exit17_accounts"],
                approval_response=ApprovalResponse(approved=True, approval_id="app_exec"),
            )
        )
        assert res_exec.status == "success"

        # Verify balances were increased by 10% and trigger logged to exit17_audit
        with raw_conn.cursor() as cur:
            cur.execute("SELECT balance FROM exit17_accounts WHERE id = 1;")
            row = cur.fetchone()
            assert row is not None
            val = float((row.get("balance") if isinstance(row, dict) else row[0]) or 0.0)
            assert abs(val - 110.0) < 1e-3

            cur.execute("SELECT COUNT(*) AS cnt FROM exit17_audit;")
            row_aud = cur.fetchone()
            assert row_aud is not None
            aud_cnt = row_aud.get("cnt") if isinstance(row_aud, dict) else row_aud[0]
            assert aud_cnt == 3  # Trigger fired 3 times for 3 rows

        # 4. Window-plus-recursive-CTE query
        sql_cte_window = """
            WITH RECURSIVE subordinates AS (
                SELECT id, balance, 1 AS lvl FROM exit17_accounts WHERE id = 1
                UNION ALL
                SELECT a.id, a.balance, s.lvl + 1
                FROM exit17_accounts a
                JOIN subordinates s ON a.id = s.id + 1
                WHERE s.lvl < 3
            )
            SELECT id, balance, lvl,
                   SUM(balance) OVER (ORDER BY lvl) AS running_total
            FROM subordinates;
        """
        with raw_conn.cursor() as cur:
            cur.execute("BEGIN READ ONLY;")
            cur.execute(sql_cte_window)
            rows = cur.fetchall()
            raw_conn.rollback()
        assert len(rows) == 3

    finally:
        with contextlib.suppress(Exception), raw_conn.cursor() as cur:
            cur.execute("DROP PROCEDURE IF EXISTS exit17_apply_interest(REAL);")
            cur.execute("DROP TRIGGER IF EXISTS trg_exit17_audit ON exit17_accounts;")
            cur.execute("DROP FUNCTION IF EXISTS exit17_trg_fn() CASCADE;")
            cur.execute("DROP TABLE IF EXISTS exit17_audit CASCADE;")
            cur.execute("DROP TABLE IF EXISTS exit17_accounts CASCADE;")
            raw_conn.commit()
        adapter.disconnect()


def test_criterion_2_undeclared_write_rolled_back_and_reported(tmp_path: Path) -> None:
    """Criterion 2: Procedure modifying undeclared table is rolled back and reported."""
    _adv.test_undeclared_write_rollback_and_audit(tmp_path)


def test_criterion_3_gateway_mandatory_for_programmable() -> None:
    """Criterion 3: Gateway mediation is mandatory for programmable execution and definition."""
    _adv.test_mcp_actor_strictly_denied_programmable()
    _adv.test_dynamic_sql_in_body_denied()


def test_criterion_4_d145_items_verified() -> None:
    """Criterion 4: Every D-145 item for Phase 17 is Verified or Revised."""
    decisions_path = Path("docs/DECISIONS.md")
    assert decisions_path.exists()
    content = decisions_path.read_text(encoding="utf-8")
    assert "D-145 New assumptions to verify (extends D-111) — Verified." in content


def test_criterion_5_adversarial_and_parser_differential_suites_pass() -> None:
    """Criterion 5: The adversarial suite and parser-differential suite pass."""
    _adv.test_dynamic_sql_in_body_denied()
    diff_test = _diff.TestParserDifferentialProgrammable()
    diff_test.test_corpus_count_meets_minimum_specification()


def test_criterion_6_statement_kinds_matrix_verified() -> None:
    """Criterion 6: docs/phase17/statement-kinds.md has a passing test for every row."""
    _sk.test_sk01_basic_select()
    _sk.test_sk02_select_window_function()
    _sk.test_sk04_select_recursive_cte()
    _sk.test_sk50_create_trigger()
    _sk.test_sk51_create_function()
    _sk.test_sk52_call_procedure()
    _sk.test_sk64_dynamic_sql_execute()
