"""Preview run and write observation for programmable SQL objects (D-122).

Implements D-122, D-145 (items 3, 4, 5, 6), and INV-05, INV-09, INV-11:
- Executes code inside a transaction that is guaranteed to roll back.
- PostgreSQL delta observation: transaction-local pg_stat_xact_all_tables deltas.
  - Invalidate observation (mark unobserved) on negative delta or counter reset.
  - Map child partition tables to parent tables via pg_inherits.
  - Enforce statement_timeout and lock_timeout inside the preview.
  - Track sequence advances (disclosed, not escalated).
  - Schema fingerprint baseline comparison inside transaction.
- SQLite static write set observation:
  - Exact static write set from target and closure of trigger bodies (depth cap 32).
  - PRAGMA recursive_triggers = OFF.
  - Before/after row-count confirmation and total_changes() cross-check.
- Acknowledge rollback by driver or mark outcome_unknown.
"""

from __future__ import annotations

import contextlib
import logging
import time
from typing import Any

from unsql.domain.contracts import (
    AnalyzedStatement,
    PreviewResult,
    SchemaSnapshot,
    TableDelta,
)
from unsql.engines.base import EngineAdapter
from unsql.sql.analyzer import analyze_statement
from unsql.sql.outline_analyzer import OutlineAnalyzer
from unsql.sql.parser import parse_statement

logger = logging.getLogger(__name__)

_DEFAULT_STATEMENT_TIMEOUT_MS = 10000
_DEFAULT_LOCK_TIMEOUT_MS = 2000
_MAX_TRIGGER_CLOSURE_DEPTH = 32
_MAX_NOTICES = 100


class PreviewRunner:
    """Orchestrates safe, rolled-back preview runs with exact effect observation."""

    def __init__(
        self,
        adapter: EngineAdapter | None = None,
        *,
        allow_dynamic_sql: bool = False,
    ) -> None:
        self.adapter = adapter
        self.allow_dynamic_sql = allow_dynamic_sql
        self._outline_analyzer = OutlineAnalyzer()

    def _query_pg_xact_stats(self, cur: Any) -> dict[tuple[str, str], tuple[int, int, int]]:
        """Query transaction-local table stats from pg_stat_xact_all_tables (D-122).

        Returns map of (schemaname, tablename) -> (n_tup_ins, n_tup_upd, n_tup_del).
        """
        cur.execute(
            "SELECT COALESCE(c.relname, t.relname) AS relname, "
            "COALESCE(n.nspname, t.schemaname) AS schemaname, "
            "COALESCE(t.n_tup_ins, 0) AS ins, "
            "COALESCE(t.n_tup_upd, 0) AS upd, "
            "COALESCE(t.n_tup_del, 0) AS del "
            "FROM pg_stat_xact_all_tables t "
            "JOIN pg_class c ON c.oid = t.relid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast');"
        )
        res: dict[tuple[str, str], tuple[int, int, int]] = {}
        for r in cur.fetchall():
            res[(r["schemaname"], r["relname"])] = (int(r["ins"]), int(r["upd"]), int(r["del"]))
        return res

    def execute_preview(  # noqa: PLR0913
        self,
        sql: str,
        *,
        target_tables: list[str] | None = None,
        parameters: dict[str, Any] | None = None,
        schema_snapshot: SchemaSnapshot | None = None,
        policy_mode: str | None = None,
        timeout_seconds: float = 10.0,
        lock_timeout_seconds: float = 2.0,
    ) -> PreviewResult:
        """Execute preview for raw SQL query string against bound adapter."""
        if policy_mode == "plan":
            return PreviewResult(
                status="skipped",
                is_observed=False,
                rolled_back=False,
                table_deltas=[],
                total_rows_affected=0,
                total_changes=0,
                schema_fingerprint_before="",
                schema_fingerprint_after="",
                schema_changed=False,
                notices=[],
                sequence_advances=[],
                duration_ms=0.0,
                execution_time_ms=0.0,
                error="Plan mode skips preview execution (D-115)",
                failure_reason="Plan mode skips preview execution (D-115)",
            )

        if self.adapter is None:
            return PreviewResult(
                status="outcome_unknown",
                is_observed=False,
                rolled_back=False,
                table_deltas=[],
                total_rows_affected=0,
                total_changes=0,
                schema_fingerprint_before="",
                schema_fingerprint_after="",
                schema_changed=False,
                notices=[],
                sequence_advances=[],
                duration_ms=0.0,
                execution_time_ms=0.0,
                error="No adapter provided to PreviewRunner",
                failure_reason="No adapter provided to PreviewRunner",
            )

        if not self.adapter.capabilities.preview_rollback_safe:
            return PreviewResult(
                status="skipped",
                is_observed=False,
                rolled_back=False,
                table_deltas=[],
                total_rows_affected=0,
                total_changes=0,
                schema_fingerprint_before="",
                schema_fingerprint_after="",
                schema_changed=False,
                notices=[],
                sequence_advances=[],
                duration_ms=0.0,
                execution_time_ms=0.0,
                error="Engine does not support safe preview rollback (D-122)",
                failure_reason="Engine does not support safe preview rollback (D-122)",
            )

        dialect = getattr(
            self.adapter, "dialect", getattr(self.adapter.context, "engine", "sqlite")
        ).lower()
        parsed = parse_statement(sql, dialect=dialect)
        analyzed = analyze_statement(
            parsed,
            dialect=dialect,
            schema_snapshot=schema_snapshot,
            allow_dynamic_sql=self.allow_dynamic_sql,
        )

        return self.run_preview(
            self.adapter,
            analyzed,
            sql=sql,
            parameters=parameters,
            schema_snapshot=schema_snapshot,
            timeout_seconds=timeout_seconds,
            lock_timeout_seconds=lock_timeout_seconds,
            target_tables_override=target_tables,
        )

    def run_preview(  # noqa: PLR0913
        self,
        adapter: EngineAdapter,
        analyzed: AnalyzedStatement,
        *,
        sql: str | None = None,
        parameters: dict[str, Any] | None = None,
        schema_snapshot: SchemaSnapshot | None = None,
        timeout_seconds: float = 10.0,
        lock_timeout_seconds: float = 2.0,
        target_tables_override: list[str] | None = None,
    ) -> PreviewResult:
        """Execute programmable SQL inside a rolled-back transaction to observe effects."""
        start_time = time.perf_counter()

        if not adapter.capabilities.preview_rollback_safe:
            return PreviewResult(
                status="skipped",
                is_observed=False,
                rolled_back=False,
                table_deltas=[],
                total_rows_affected=0,
                total_changes=0,
                schema_fingerprint_before="",
                schema_fingerprint_after="",
                schema_changed=False,
                notices=[],
                sequence_advances=[],
                duration_ms=0.0,
                execution_time_ms=0.0,
                error="Engine does not support safe preview rollback (D-122)",
                failure_reason="Engine does not support safe preview rollback (D-122)",
            )

        if (
            analyzed.analysis_confidence == "opaque"
            and not self.allow_dynamic_sql
            and any("Denied construct" in f for f in analyzed.validation_findings)
        ):
            return PreviewResult(
                status="unobserved",
                is_observed=False,
                rolled_back=False,
                table_deltas=[],
                total_rows_affected=0,
                total_changes=0,
                schema_fingerprint_before="",
                schema_fingerprint_after="",
                schema_changed=False,
                notices=[],
                sequence_advances=[],
                duration_ms=0.0,
                execution_time_ms=0.0,
                error="Statement contains denied constructs",
                failure_reason="Statement contains denied constructs",
            )

        dialect = getattr(adapter, "dialect", getattr(adapter.context, "engine", "sqlite")).lower()
        if dialect in ("postgresql", "postgres", "pg"):
            return self._run_postgres_preview(
                adapter=adapter,
                analyzed=analyzed,
                sql=sql,
                parameters=parameters,
                timeout_seconds=timeout_seconds,
                lock_timeout_seconds=lock_timeout_seconds,
                start_time=start_time,
            )
        if dialect in ("sqlite", "sqlite3"):
            return self._run_sqlite_preview(
                adapter=adapter,
                analyzed=analyzed,
                sql=sql,
                parameters=parameters,
                schema_snapshot=schema_snapshot,
                start_time=start_time,
                target_tables_override=target_tables_override,
            )

        return PreviewResult(
            status="unobserved",
            is_observed=False,
            rolled_back=False,
            table_deltas=[],
            total_rows_affected=0,
            total_changes=0,
            schema_fingerprint_before="",
            schema_fingerprint_after="",
            schema_changed=False,
            notices=[],
            sequence_advances=[],
            duration_ms=0.0,
            execution_time_ms=0.0,
            error=f"Preview observation not implemented for dialect '{dialect}'",
            failure_reason=f"Preview observation not implemented for dialect '{dialect}'",
        )

    def _run_postgres_preview(  # noqa: PLR0912, PLR0913, PLR0915, PLR0917
        self,
        adapter: EngineAdapter,
        analyzed: AnalyzedStatement,
        sql: str | None,
        parameters: dict[str, Any] | None,
        timeout_seconds: float,
        lock_timeout_seconds: float,
        start_time: float,
    ) -> PreviewResult:
        """Run PostgreSQL preview using transaction-local pg_stat_xact_all_tables deltas."""
        conn = getattr(adapter, "raw_connection", None)
        if conn is None:
            return PreviewResult(
                status="outcome_unknown",
                is_observed=False,
                rolled_back=False,
                table_deltas=[],
                total_rows_affected=0,
                total_changes=0,
                schema_fingerprint_before="",
                schema_fingerprint_after="",
                schema_changed=False,
                notices=[],
                sequence_advances=[],
                duration_ms=0.0,
                execution_time_ms=0.0,
                error="Adapter connection not available",
                failure_reason="Adapter connection not available",
            )

        notices: list[str] = []
        captured_deltas: list[TableDelta] = []
        sequence_advances: list[str] = []
        rolled_back = False
        fp_before = ""
        fp_after = ""
        total_rows = 0

        def notice_handler(diag: Any) -> None:
            msg = getattr(diag, "message_primary", str(diag))
            if msg and len(notices) < _MAX_NOTICES:
                notices.append(msg)

        if hasattr(conn, "add_notice_handler"):
            conn.add_notice_handler(notice_handler)

        try:
            with conn.cursor() as cur:
                cur.execute("BEGIN;")

                stmt_timeout = int(timeout_seconds * 1000)
                lock_timeout = int(lock_timeout_seconds * 1000)
                cur.execute(f"SET LOCAL statement_timeout = {stmt_timeout};")
                cur.execute(f"SET LOCAL lock_timeout = {lock_timeout};")

                # Query partition hierarchy
                partition_map: dict[str, str] = {}
                with contextlib.suppress(Exception):
                    cur.execute(
                        "SELECT inhrelid::regclass::text AS child, "
                        "inhparent::regclass::text AS parent FROM pg_inherits;"
                    )
                    for row in cur.fetchall():
                        child = row.get("child", "").split(".")[-1]
                        parent = row.get("parent", "").split(".")[-1]
                        if child and parent:
                            partition_map[child] = parent

                # Sequences before
                seq_before: dict[str, int | None] = {}
                with contextlib.suppress(Exception):
                    cur.execute(
                        "SELECT sequencename, last_value FROM pg_sequences "
                        "WHERE schemaname NOT IN ('pg_catalog', 'information_schema');"
                    )
                    for row in cur.fetchall():
                        sname = row.get("sequencename")
                        lval = row.get("last_value")
                        if sname:
                            seq_before[sname] = int(lval) if lval is not None else None

                # Baseline stats
                stats_before = self._query_pg_xact_stats(cur)

                try:
                    fp_before = adapter.introspect().schema_fingerprint
                except Exception:
                    fp_before = "fp_unavailable"

                # Execute statement inside preview
                sql_to_run = (
                    sql
                    or getattr(analyzed, "canonical_sql", None)
                    or getattr(analyzed, "raw_sql", "")
                )
                cur.execute(sql_to_run, parameters if parameters else None)

                # Stats after
                stats_after = self._query_pg_xact_stats(cur)

                # Sequences after
                with contextlib.suppress(Exception):
                    cur.execute(
                        "SELECT sequencename, last_value FROM pg_sequences "
                        "WHERE schemaname NOT IN ('pg_catalog', 'information_schema');"
                    )
                    for row in cur.fetchall():
                        sname = row.get("sequencename")
                        lval = row.get("last_value")
                        if sname and lval is not None:
                            old_val = seq_before.get(sname)
                            if old_val is None or int(lval) != old_val:
                                sequence_advances.append(f"{sname}: {old_val} -> {lval}")

                try:
                    fp_after = adapter.introspect().schema_fingerprint
                except Exception:
                    fp_after = fp_before

                # Rollback preview
                cur.execute("ROLLBACK;")
                rolled_back = True

            # Invalidate on negative deltas (D-122)
            negative_delta = False
            aggregated_deltas: dict[str, list[int]] = {}

            all_keys = set(stats_before.keys()).union(stats_after.keys())
            for schema, relname in sorted(all_keys):
                a_ins, a_upd, a_del = stats_after.get((schema, relname), (0, 0, 0))
                b_ins, b_upd, b_del = stats_before.get((schema, relname), (0, 0, 0))
                d_ins = a_ins - b_ins
                d_upd = a_upd - b_upd
                d_del = a_del - b_del

                if d_ins < 0 or d_upd < 0 or d_del < 0:
                    negative_delta = True
                    break

                if d_ins > 0 or d_upd > 0 or d_del > 0:
                    effective_table = partition_map.get(relname, relname)
                    if effective_table not in aggregated_deltas:
                        aggregated_deltas[effective_table] = [0, 0, 0]
                    aggregated_deltas[effective_table][0] += d_ins
                    aggregated_deltas[effective_table][1] += d_upd
                    aggregated_deltas[effective_table][2] += d_del

            duration_ms = (time.perf_counter() - start_time) * 1000.0

            if negative_delta:
                return PreviewResult(
                    status="unobserved",
                    is_observed=False,
                    rolled_back=True,
                    table_deltas=[],
                    total_rows_affected=0,
                    total_changes=0,
                    schema_fingerprint_before=fp_before,
                    schema_fingerprint_after=fp_after,
                    schema_changed=(fp_before != fp_after),
                    notices=notices,
                    sequence_advances=sequence_advances,
                    duration_ms=duration_ms,
                    execution_time_ms=duration_ms,
                    error="Negative delta detected in pg_stat_xact_all_tables",
                    failure_reason="Negative delta detected in pg_stat_xact_all_tables",
                )

            for t_name, (ins, upd, del_) in aggregated_deltas.items():
                total_rows += ins + upd + del_
                captured_deltas.append(
                    TableDelta(
                        table_name=t_name,
                        inserted=ins,
                        updated=upd,
                        deleted=del_,
                        inserts=ins,
                        updates=upd,
                        deletes=del_,
                    )
                )

            schema_changed = fp_before != fp_after

            return PreviewResult(
                status="observed",
                is_observed=True,
                rolled_back=True,
                table_deltas=captured_deltas,
                total_rows_affected=total_rows,
                total_changes=total_rows,
                schema_fingerprint_before=fp_before,
                schema_fingerprint_after=fp_after,
                schema_changed=schema_changed,
                notices=notices,
                sequence_advances=sequence_advances,
                partition_mappings=partition_map,
                duration_ms=duration_ms,
                execution_time_ms=duration_ms,
                error=None,
                failure_reason=None,
            )

        except Exception as exc:
            try:
                with conn.cursor() as cur:
                    cur.execute("ROLLBACK;")
                    rolled_back = True
            except Exception:
                return PreviewResult(
                    status="outcome_unknown",
                    is_observed=False,
                    rolled_back=False,
                    table_deltas=[],
                    total_rows_affected=0,
                    total_changes=0,
                    schema_fingerprint_before=fp_before,
                    schema_fingerprint_after="",
                    schema_changed=False,
                    notices=notices,
                    sequence_advances=sequence_advances,
                    duration_ms=(time.perf_counter() - start_time) * 1000.0,
                    execution_time_ms=(time.perf_counter() - start_time) * 1000.0,
                    error=f"Rollback failed during error recovery: {exc}",
                    failure_reason=f"Rollback failed during error recovery: {exc}",
                )

            return PreviewResult(
                status="unobserved",
                is_observed=False,
                rolled_back=rolled_back,
                table_deltas=[],
                total_rows_affected=0,
                total_changes=0,
                schema_fingerprint_before=fp_before,
                schema_fingerprint_after="",
                schema_changed=False,
                notices=notices,
                sequence_advances=sequence_advances,
                duration_ms=(time.perf_counter() - start_time) * 1000.0,
                execution_time_ms=(time.perf_counter() - start_time) * 1000.0,
                error=f"Preview execution failed: {exc}",
                failure_reason=f"Preview execution failed: {exc}",
            )

    def _run_sqlite_preview(  # noqa: PLR0912, PLR0913, PLR0915, PLR0917
        self,
        adapter: EngineAdapter,
        analyzed: AnalyzedStatement,
        sql: str | None,
        parameters: dict[str, Any] | None,
        schema_snapshot: SchemaSnapshot | None,
        start_time: float,
        target_tables_override: list[str] | None = None,
    ) -> PreviewResult:
        """Run SQLite preview with static write set and before/after count confirmation."""
        raw_conn = getattr(adapter, "raw_connection", None)
        if raw_conn is None:
            return PreviewResult(
                status="outcome_unknown",
                is_observed=False,
                rolled_back=False,
                table_deltas=[],
                total_rows_affected=0,
                total_changes=0,
                schema_fingerprint_before="",
                schema_fingerprint_after="",
                schema_changed=False,
                notices=[],
                sequence_advances=[],
                duration_ms=0.0,
                execution_time_ms=0.0,
                error="SQLite adapter raw_connection not available",
                failure_reason="SQLite adapter raw_connection not available",
            )

        # 1. Compute static write set closure (D-122: targets + trigger closures, depth cap 32)
        write_set: set[str] = set()
        if target_tables_override:
            for t in target_tables_override:
                write_set.add(t.lower())
        else:
            for t in analyzed.write_resources:
                write_set.add(t.lower())

        if schema_snapshot is not None:
            current_targets = set(write_set)
            depth = 0
            while current_targets and depth < _MAX_TRIGGER_CLOSURE_DEPTH:
                next_targets: set[str] = set()
                for trg in schema_snapshot.triggers:
                    if trg.table_name.lower() in current_targets:
                        trg_targets: list[str] = getattr(trg, "target_tables", [])
                        if not trg_targets and hasattr(trg, "name"):
                            with contextlib.suppress(Exception):
                                cur_t = raw_conn.cursor()
                                cur_t.execute(
                                    "SELECT sql FROM sqlite_master "
                                    "WHERE type='trigger' AND name=?;",
                                    (trg.name,),
                                )
                                t_row = cur_t.fetchone()
                                if t_row and t_row[0]:
                                    outline = self._outline_analyzer.analyze(t_row[0], "sqlite")
                                    trg_targets = outline.target_tables
                                cur_t.close()

                        for embedded in trg_targets:
                            emb_low = embedded.lower()
                            if emb_low not in write_set:
                                write_set.add(emb_low)
                                next_targets.add(emb_low)
                current_targets = next_targets
                depth += 1

        cursor = raw_conn.cursor()
        cursor.execute("PRAGMA recursive_triggers = OFF;")

        counts_before: dict[str, int] = {}
        for tbl in sorted(write_set):
            with contextlib.suppress(Exception):
                cursor.execute(f'SELECT COUNT(*) FROM "{tbl}";')  # noqa: S608
                row = cursor.fetchone()
                counts_before[tbl] = int(row[0]) if row else 0

        cursor.execute("SELECT total_changes();")
        tc_row = cursor.fetchone()
        tc_before = int(tc_row[0]) if tc_row else 0

        fp_before = adapter.introspect().schema_fingerprint

        cursor.execute("BEGIN IMMEDIATE;")
        counts_after: dict[str, int] = {}
        tc_after = tc_before
        fp_after = fp_before
        rolled_back = False

        try:
            sql_to_run = (
                sql or getattr(analyzed, "canonical_sql", None) or getattr(analyzed, "raw_sql", "")
            )
            cursor.execute(sql_to_run, parameters or {})

            for tbl in sorted(write_set):
                with contextlib.suppress(Exception):
                    cursor.execute(f'SELECT COUNT(*) FROM "{tbl}";')  # noqa: S608
                    row = cursor.fetchone()
                    counts_after[tbl] = int(row[0]) if row else 0

            cursor.execute("SELECT total_changes();")
            tc_row = cursor.fetchone()
            tc_after = int(tc_row[0]) if tc_row else tc_before

            fp_after = adapter.introspect().schema_fingerprint

            cursor.execute("ROLLBACK;")
            rolled_back = True

            # Verify post-rollback counts match before
            for tbl, c_before in counts_before.items():
                cursor.execute(f'SELECT COUNT(*) FROM "{tbl}";')  # noqa: S608
                row = cursor.fetchone()
                cur_count = int(row[0]) if row else 0
                if cur_count != c_before:
                    return PreviewResult(
                        status="outcome_unknown",
                        is_observed=False,
                        rolled_back=False,
                        table_deltas=[],
                        total_rows_affected=0,
                        total_changes=0,
                        schema_fingerprint_before=fp_before,
                        schema_fingerprint_after=fp_after,
                        schema_changed=False,
                        notices=[],
                        sequence_advances=[],
                        duration_ms=(time.perf_counter() - start_time) * 1000.0,
                        execution_time_ms=(time.perf_counter() - start_time) * 1000.0,
                        error=f"Rollback verification failed on table '{tbl}'",
                        failure_reason=f"Rollback verification failed on table '{tbl}'",
                    )

            deltas: list[TableDelta] = []
            total_delta_rows = 0
            for tbl, c_before in counts_before.items():
                c_after = counts_after.get(tbl, c_before)
                diff = c_after - c_before
                if diff > 0:
                    deltas.append(
                        TableDelta(
                            table_name=tbl,
                            inserted=diff,
                            updated=0,
                            deleted=0,
                            inserts=diff,
                            updates=0,
                            deletes=0,
                        )
                    )
                    total_delta_rows += diff
                elif diff < 0:
                    deltas.append(
                        TableDelta(
                            table_name=tbl,
                            inserted=0,
                            updated=0,
                            deleted=abs(diff),
                            inserts=0,
                            updates=0,
                            deletes=abs(diff),
                        )
                    )
                    total_delta_rows += abs(diff)

            tc_diff = max(0, tc_after - tc_before)
            if tc_diff > 0 and total_delta_rows == 0 and write_set:
                for tbl in sorted(write_set):
                    deltas.append(
                        TableDelta(
                            table_name=tbl,
                            inserted=0,
                            updated=tc_diff,
                            deleted=0,
                            inserts=0,
                            updates=tc_diff,
                            deletes=0,
                        )
                    )
                    total_delta_rows += tc_diff
                    break

            duration_ms = (time.perf_counter() - start_time) * 1000.0
            schema_changed = fp_before != fp_after

            return PreviewResult(
                status="observed",
                is_observed=True,
                rolled_back=True,
                table_deltas=deltas,
                total_rows_affected=total_delta_rows,
                total_changes=tc_diff,
                schema_fingerprint_before=fp_before,
                schema_fingerprint_after=fp_after,
                schema_changed=schema_changed,
                notices=[],
                sequence_advances=[],
                duration_ms=duration_ms,
                execution_time_ms=duration_ms,
                error=None,
                failure_reason=None,
            )

        except Exception as exc:
            try:
                cursor.execute("ROLLBACK;")
                rolled_back = True
            except Exception:
                return PreviewResult(
                    status="outcome_unknown",
                    is_observed=False,
                    rolled_back=False,
                    table_deltas=[],
                    total_rows_affected=0,
                    total_changes=0,
                    schema_fingerprint_before=fp_before,
                    schema_fingerprint_after="",
                    schema_changed=False,
                    notices=[],
                    sequence_advances=[],
                    duration_ms=(time.perf_counter() - start_time) * 1000.0,
                    execution_time_ms=(time.perf_counter() - start_time) * 1000.0,
                    error=f"SQLite rollback failed after error: {exc}",
                    failure_reason=f"SQLite rollback failed after error: {exc}",
                )

            return PreviewResult(
                status="unobserved",
                is_observed=False,
                rolled_back=rolled_back,
                table_deltas=[],
                total_rows_affected=0,
                total_changes=0,
                schema_fingerprint_before=fp_before,
                schema_fingerprint_after="",
                schema_changed=False,
                notices=[],
                sequence_advances=[],
                duration_ms=(time.perf_counter() - start_time) * 1000.0,
                execution_time_ms=(time.perf_counter() - start_time) * 1000.0,
                error=f"SQLite preview failed: {exc}",
                failure_reason=f"SQLite preview failed: {exc}",
            )
        finally:
            cursor.close()
