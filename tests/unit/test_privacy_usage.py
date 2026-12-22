"""Unit tests for Phase 19 Packet 19.9: Exclusions and usage (D-142, D-143).

Covers:
- Model-invisible objects (D-142):
  - Excluded objects stripped from SchemaSnapshot sent to model.
  - Excluded objects stripped/masked from result sets sent to model.
  - Excluded objects sanitized from error messages sent to model.
  - Proposed SQL referencing excluded objects denied with reason 'excluded_object'.
  - Project config cannot shrink the user-global exclusion list.
- Token usage and cost display (D-143):
  - Displays provider-reported token usage.
  - Money figure displayed ONLY if user configured a price per model.
  - UNSQL ships no default price table.
  - Character-count estimates never presented as usage.
"""

from __future__ import annotations

from pathlib import Path

from unsql.config.loader import load_config, trust_project
from unsql.domain.contracts import (
    SchemaSnapshot,
    TableColumn,
    TableConstraint,
    TableMetadata,
)
from unsql.domain.ids import ConnectionID
from unsql.workflow.privacy_usage import (
    TokenUsage,
    calculate_usage_cost,
    check_proposed_sql_exclusions,
    filter_result_data_for_model,
    filter_schema_snapshot_for_model,
    format_usage_summary,
    sanitize_error_text_for_model,
)


def _make_privacy_snapshot() -> SchemaSnapshot:
    return SchemaSnapshot(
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
                    TableColumn(name="username", data_type="TEXT", nullable=False, sensitive=False),
                    TableColumn(name="ssn", data_type="TEXT", nullable=False, sensitive=True),
                ],
                constraints=[
                    TableConstraint(name="pk_users", type="primary_key", columns=["id"]),
                ],
                indexes=[],
                object_fingerprint="1" * 64,
            ),
            TableMetadata(
                name="salary_records",
                row_level_security=False,
                columns=[
                    TableColumn(name="id", data_type="INTEGER", nullable=False, sensitive=False),
                    TableColumn(
                        name="user_id", data_type="INTEGER", nullable=False, sensitive=False
                    ),
                    TableColumn(name="salary", data_type="REAL", nullable=False, sensitive=True),
                ],
                constraints=[
                    TableConstraint(name="pk_salary", type="primary_key", columns=["id"]),
                ],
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


def test_schema_snapshot_filtering_omits_excluded_tables_and_columns() -> None:
    """Excluded tables are omitted and excluded columns are stripped from snapshot."""
    snapshot = _make_privacy_snapshot()
    excluded = ["salary_records", "users.ssn"]

    filtered = filter_schema_snapshot_for_model(snapshot, excluded)

    # 1. Whole table salary_records must be omitted
    table_names = [t.name for t in filtered.tables]
    assert "users" in table_names
    assert "salary_records" not in table_names

    # 2. Column users.ssn must be omitted
    users_table = next(t for t in filtered.tables if t.name == "users")
    col_names = [c.name for c in users_table.columns]
    assert "id" in col_names
    assert "username" in col_names
    assert "ssn" not in col_names


def test_result_data_filtering_masks_excluded_columns() -> None:
    """Rows sent to model have excluded columns removed or masked."""
    rows = [
        {"id": 1, "username": "alice", "ssn": "123-45-6789"},
        {"id": 2, "username": "bob", "ssn": "987-65-4321"},
    ]
    excluded = ["users.ssn"]

    cleaned = filter_result_data_for_model(rows, excluded, table_name="users")
    assert len(cleaned) == 2
    for r in cleaned:
        assert "id" in r
        assert "username" in r
        assert "ssn" not in r


def test_error_sanitization_replaces_excluded_names() -> None:
    """Database error messages mentioning excluded objects are redacted before reaching model."""
    raw_error = "OperationalError: column users.ssn cannot be null in table users"
    sanitized = sanitize_error_text_for_model(raw_error, ["users.ssn"])

    assert "ssn" not in sanitized.lower()
    assert "[EXCLUDED_OBJECT]" in sanitized


def test_check_proposed_sql_exclusions_denies_excluded_objects() -> None:
    """Statements proposed by model referencing excluded tables or columns are denied."""
    excluded = ["salary_records", "users.ssn"]

    # Denied: references excluded column
    allowed_1, reason_1 = check_proposed_sql_exclusions(
        "SELECT id, ssn FROM users WHERE id = 1;",
        excluded,
    )
    assert allowed_1 is False
    assert "excluded_object" in (reason_1 or "").lower()

    # Denied: references excluded table
    allowed_2, reason_2 = check_proposed_sql_exclusions(
        "SELECT * FROM salary_records;",
        excluded,
    )
    assert allowed_2 is False
    assert "excluded_object" in (reason_2 or "").lower()

    # Allowed: references only permitted objects
    allowed_3, reason_3 = check_proposed_sql_exclusions(
        "SELECT id, username FROM users WHERE id = 1;",
        excluded,
    )
    assert allowed_3 is True
    assert reason_3 is None


def test_project_config_cannot_shrink_exclude_objects(tmp_path: Path) -> None:
    """Project configuration cannot shrink the user-global exclusion list (D-142)."""
    user_cfg = tmp_path / "user_cfg"
    user_cfg.mkdir()
    user_file = user_cfg / "config.toml"
    user_file.write_text(
        '[privacy]\nexclude_objects = ["users.ssn", "secret_table"]\n',
        encoding="utf-8",
    )

    proj_dir = tmp_path / "project"
    proj_dir.mkdir()
    proj_file = proj_dir / "unsql.toml"
    # Project config attempts to set exclude_objects to an empty list or subset
    proj_file.write_text(
        '[privacy]\nexclude_objects = ["extra_table"]\n',
        encoding="utf-8",
    )

    # Trust project config so it gets loaded
    trust_project(proj_dir, user_config_dir=user_cfg)

    cfg = load_config(user_config_dir=user_cfg, project_dir=proj_dir)
    effective_exclusions = cfg.get("privacy.exclude_objects", [])

    # Must contain both user-global exclusions AND project additions
    assert "users.ssn" in effective_exclusions
    assert "secret_table" in effective_exclusions
    assert "extra_table" in effective_exclusions


def test_token_usage_and_cost_formatting() -> None:
    """Provider-reported tokens and optional money figure formatted per D-143."""
    usage = TokenUsage(input_tokens=1000, output_tokens=500, total_tokens=1500)

    # 1. No pricing configured -> no money figure
    cost_none = calculate_usage_cost(usage, model="openai/gpt-4o", pricing_table=None)
    assert cost_none is None

    summary_no_cost = format_usage_summary(usage, model="openai/gpt-4o", pricing_table=None)
    assert "1,000 in, 500 out (1,500 total)" in summary_no_cost
    assert "$" not in summary_no_cost

    # 2. User configured price per model
    pricing = {
        "custom-model": {
            "input_per_million": 2.0,  # $2 per 1M in
            "output_per_million": 10.0,  # $10 per 1M out
        }
    }
    cost = calculate_usage_cost(usage, model="custom-model", pricing_table=pricing)
    assert cost is not None
    # 1000 * 2 / 1_000_000 = 0.002
    # 500 * 10 / 1_000_000 = 0.005
    # Total = 0.007
    assert round(cost, 5) == 0.007

    summary_with_cost = format_usage_summary(usage, model="custom-model", pricing_table=pricing)
    assert "1,000 in, 500 out (1,500 total)" in summary_with_cost
    assert "$0.007" in summary_with_cost
