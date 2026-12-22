"""Unit and property tests for Packet 9.3 — Schema Proposal (D-97, INV-04, INV-06)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from unsql.domain.errors import ValidationError
from unsql.io.inspector import inspect_tabular_file
from unsql.io.schema_proposal import (
    ColumnOverride,
    LogicalColumnType,
    apply_schema_overrides,
    coerce_cell_value,
    propose_table_schema,
)


class TestTypeInferenceRules:
    """Tests for D-97 deterministic type inference, leading zeros, booleans, and ISO dates."""

    def test_mixed_types_inferred_for_sqlite_and_postgres(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "employees.csv"
        csv_path.write_text(
            "emp_id,salary,is_active,hire_date,last_login,zip_code,notes\n"
            "1,120500.50,true,2024-01-15,2026-03-10T08:30:00Z,02138,Senior Dev\n"
            "2,95000,false,2025-06-01,2026-03-11T19:45:10+00:00,10001,\n"
            "3,110250.75,yes,2023-11-20,2026-03-12T12:00:00,00501,On leave\n",
            encoding="utf-8",
        )
        report = inspect_tabular_file(csv_path)

        prop_sqlite = propose_table_schema(report, engine="sqlite")
        col_map_sq = {c.name: c for c in prop_sqlite.columns}

        assert col_map_sq["emp_id"].logical_type == LogicalColumnType.INTEGER
        assert col_map_sq["emp_id"].sql_type == "INTEGER"
        assert col_map_sq["emp_id"].nullable is False

        assert col_map_sq["salary"].logical_type == LogicalColumnType.REAL
        assert col_map_sq["salary"].sql_type == "REAL"

        assert col_map_sq["is_active"].logical_type == LogicalColumnType.BOOLEAN
        assert col_map_sq["is_active"].sql_type == "BOOLEAN"

        assert col_map_sq["hire_date"].logical_type == LogicalColumnType.DATE
        assert col_map_sq["hire_date"].sql_type == "DATE"

        assert col_map_sq["last_login"].logical_type == LogicalColumnType.TIMESTAMP
        assert col_map_sq["last_login"].sql_type == "TIMESTAMP"

        # Leading zeros stay TEXT (D-97)
        assert col_map_sq["zip_code"].logical_type == LogicalColumnType.TEXT
        assert any("leading zero" in w.lower() for w in col_map_sq["zip_code"].warnings)

        # Nullable column detected
        assert col_map_sq["notes"].logical_type == LogicalColumnType.TEXT
        assert col_map_sq["notes"].nullable is True

        # On PostgreSQL, REAL maps to NUMERIC (D-97)
        prop_pg = propose_table_schema(report, engine="postgres")
        col_map_pg = {c.name: c for c in prop_pg.columns}
        assert col_map_pg["salary"].logical_type == LogicalColumnType.REAL
        assert col_map_pg["salary"].sql_type == "NUMERIC"

    def test_failed_parse_in_sample_falls_back_to_text_with_warning(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "dirty_numbers.csv"
        csv_path.write_text(
            "id,amount,flag,event_date\n"
            "1,100.50,true,2026-01-01\n"
            "2,200.00,no,2026-01-02\n"
            "3,TBD,1,2026-01-03\n"
            "4,400.25,maybe,03/15/2026\n",
            encoding="utf-8",
        )
        report = inspect_tabular_file(csv_path)
        prop = propose_table_schema(report, engine="sqlite")
        cols = {c.name: c for c in prop.columns}

        assert cols["id"].logical_type == LogicalColumnType.INTEGER
        # amount has 'TBD' -> TEXT with warning
        assert cols["amount"].logical_type == LogicalColumnType.TEXT
        assert any("failed to parse" in w.lower() for w in cols["amount"].warnings)
        # flag has 'maybe' (outside true/false/yes/no/0/1) -> TEXT
        assert cols["flag"].logical_type == LogicalColumnType.TEXT
        # event_date has locale date '03/15/2026' (not ISO 8601) -> TEXT with warning
        assert cols["event_date"].logical_type == LogicalColumnType.TEXT
        assert any("failed to parse" in w.lower() for w in cols["event_date"].warnings)

    def test_all_null_column_defaults_to_nullable_text_with_warning(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "nulls.csv"
        csv_path.write_text("id,empty_col\n1,\n2,\n", encoding="utf-8")
        report = inspect_tabular_file(csv_path)
        prop = propose_table_schema(report, engine="sqlite")
        cols = {c.name: c for c in prop.columns}
        assert cols["empty_col"].logical_type == LogicalColumnType.TEXT
        assert cols["empty_col"].nullable is True
        assert cols["empty_col"].confidence == 0.0
        assert any("null" in w.lower() for w in cols["empty_col"].warnings)


class TestSchemaOverridesAndCoercion:
    """Tests for user schema confirmation/override contract and value coercion."""

    def test_apply_schema_overrides_and_confirmation(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "items.csv"
        csv_path.write_text("code,price\n100,19.99\n200,29.99\n", encoding="utf-8")
        report = inspect_tabular_file(csv_path)
        prop = propose_table_schema(report, engine="postgres")
        assert prop.confirmed is False

        overridden = apply_schema_overrides(
            prop,
            table_name="Catalog Items",
            column_overrides={
                "code": ColumnOverride(
                    new_name="item_code",
                    logical_type=LogicalColumnType.TEXT,
                    nullable=False,
                )
            },
            confirmed=True,
        )
        assert overridden.confirmed is True
        assert overridden.table_name == "catalog_items"
        cols = {c.name: c for c in overridden.columns}
        assert "item_code" in cols
        assert cols["item_code"].logical_type == LogicalColumnType.TEXT
        assert cols["item_code"].sql_type == "TEXT"
        assert cols["price"].sql_type == "NUMERIC"

    def test_invalid_override_column_or_duplicate_rename_rejected(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "items.csv"
        csv_path.write_text("a,b\n1,2\n", encoding="utf-8")
        report = inspect_tabular_file(csv_path)
        prop = propose_table_schema(report)

        with pytest.raises(ValidationError):
            apply_schema_overrides(
                prop,
                column_overrides={"nonexistent": ColumnOverride(new_name="c")},
            )

        with pytest.raises(ValidationError):
            apply_schema_overrides(
                prop,
                column_overrides={"a": ColumnOverride(new_name="b")},
            )

    def test_coerce_cell_value_for_all_logical_types(self) -> None:
        assert coerce_cell_value(None, LogicalColumnType.INTEGER) is None
        assert coerce_cell_value("42", LogicalColumnType.INTEGER) == 42
        assert coerce_cell_value("19.95", LogicalColumnType.REAL) == Decimal("19.95")
        assert coerce_cell_value("YES", LogicalColumnType.BOOLEAN) is True
        assert coerce_cell_value("0", LogicalColumnType.BOOLEAN) is False
        assert coerce_cell_value("2026-03-15", LogicalColumnType.DATE) == "2026-03-15"
        assert (
            coerce_cell_value("2026-03-15T10:20:30Z", LogicalColumnType.TIMESTAMP)
            == "2026-03-15T10:20:30Z"
        )
        assert coerce_cell_value("00123", LogicalColumnType.TEXT) == "00123"

        with pytest.raises(ValidationError):
            coerce_cell_value("not_an_int", LogicalColumnType.INTEGER)

    @given(ints=st.lists(st.integers(min_value=-(10**9), max_value=10**9), min_size=1, max_size=20))
    @settings(max_examples=25)
    def test_property_integer_columns_always_infer_as_integer(
        self, tmp_path_factory: pytest.TempPathFactory, ints: list[int]
    ) -> None:
        base = tmp_path_factory.mktemp("prop_schema")
        p = base / "ints.csv"
        p.write_text("val\n" + "\n".join(str(x) for x in ints) + "\n", encoding="utf-8")
        rep = inspect_tabular_file(p)
        prop = propose_table_schema(rep)
        assert prop.columns[0].logical_type == LogicalColumnType.INTEGER
