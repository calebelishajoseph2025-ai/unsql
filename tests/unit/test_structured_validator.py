"""Unit tests for Phase 4 Packet 4.4: Structured-output validator (D-40, D-87, D-90).

Tests:
- Local Pydantic & JSON schema validation against versioned contracts
- Markdown fence stripping (```json ... ```)
- Detailed validation error reporting on syntax or schema defects
- Bounded format repair (up to 2 repair attempts under D-40, D-90)
- Terminal failure when format repairs are exhausted
- Strict prohibition on raw-SQL execution fallback (Exit Criterion 5)
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from unsql.domain.contracts import StatementProposal
from unsql.providers.contracts import (
    ChatMessage,
    MessageRole,
)
from unsql.providers.errors import ProviderFormatError
from unsql.providers.validator import (
    StructuredOutputValidator,
    extract_json_from_text,
    validate_structured_output,
)

VALID_PROPOSAL_DATA: dict[str, Any] = {
    "schema_version": "1.0",
    "step_id": "stp_01H1VXYZ000000000000000001",
    "sql": "SELECT id, email FROM users WHERE active = :active",
    "parameters": {"active": True},
    "expected_kind": "SELECT",
    "intended_resources": [{"name": "users", "kind": "table"}],
    "explanation": "Retrieve active users by email",
}


# ==============================================================================
# 1. JSON Extraction & Cleaning
# ==============================================================================


def test_extract_json_from_raw_and_markdown() -> None:
    """Extracts JSON object from raw strings and fenced markdown."""
    # Direct JSON
    raw = json.dumps(VALID_PROPOSAL_DATA)
    assert extract_json_from_text(raw) == raw

    # Fenced markdown with ```json
    fenced = f"Here is the requested proposal:\n```json\n{raw}\n```\nHope this helps!"
    assert extract_json_from_text(fenced) == raw

    # Fenced markdown with generic ```
    fenced_generic = f"```\n{raw}\n```"
    assert extract_json_from_text(fenced_generic) == raw

    # Text containing JSON with leading/trailing commentary
    surrounded = f"Prefix text...\n{raw}\nSuffix text..."
    assert extract_json_from_text(surrounded) == raw


def test_validate_clean_statement_proposal() -> None:
    """Valid JSON StatementProposal parses and validates successfully."""
    raw = json.dumps(VALID_PROPOSAL_DATA)
    proposal = validate_structured_output(raw, StatementProposal)
    assert proposal.step_id == "stp_01H1VXYZ000000000000000001"
    assert proposal.sql == "SELECT id, email FROM users WHERE active = :active"
    assert len(proposal.intended_resources) == 1
    assert proposal.intended_resources[0].name == "users"


def test_validate_fenced_markdown_statement_proposal() -> None:
    """Markdown-wrapped JSON StatementProposal parses successfully."""
    raw = json.dumps(VALID_PROPOSAL_DATA)
    wrapped = f"```json\n{raw}\n```"
    proposal = validate_structured_output(wrapped, StatementProposal)
    assert proposal.step_id == "stp_01H1VXYZ000000000000000001"


def test_validate_prose_surrounded_fenced_markdown_statement_proposal() -> None:
    """Markdown-wrapped JSON with commentary prose parses successfully."""
    raw = json.dumps(VALID_PROPOSAL_DATA)
    wrapped = f"Here is your plan proposal:\n```json\n{raw}\n```\nPlease let me know if you want changes."
    proposal = validate_structured_output(wrapped, StatementProposal)
    assert proposal.step_id == "stp_01H1VXYZ000000000000000001"


# ==============================================================================
# 2. Syntax & Schema Validation Failures
# ==============================================================================


def test_validate_broken_json_syntax_raises_format_error() -> None:
    """Malformed JSON (syntax error, trailing comma, unclosed brace) raises ProviderFormatError."""
    broken_json = '{"step_id": "stp_01H1VXYZ000000000000000001", "sql": "SELECT 1",'
    with pytest.raises(ProviderFormatError) as exc_info:
        validate_structured_output(broken_json, StatementProposal)
    assert "json parse error" in str(exc_info.value).lower()
    assert "raw_text" in exc_info.value.details


def test_validate_schema_mismatch_raises_format_error() -> None:
    """JSON missing required fields raises ProviderFormatError with Pydantic validation details."""
    invalid_data = {
        "schema_version": "1.0",
        "sql": "SELECT 1",  # Missing step_id, parameters, expected_kind, explanation
    }
    with pytest.raises(ProviderFormatError) as exc_info:
        validate_structured_output(json.dumps(invalid_data), StatementProposal)
    assert "schema validation failed" in str(exc_info.value).lower()
    assert "validation_errors" in exc_info.value.details


# ==============================================================================
# 3. Bounded Format Repair (D-40, D-90)
# ==============================================================================


def test_bounded_format_repair_succeeds() -> None:
    """Validator executes up to 2 format repair attempts and succeeds when model corrects itself."""
    attempts = 0

    def mock_generate_with_repairs(messages: list[ChatMessage]) -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            # First attempt: invalid JSON (missing required explanation and step_id)
            return '{"schema_version": "1.0", "sql": "SELECT 1", "parameters": {}}'
        # Second attempt (after repair prompt): valid JSON
        return json.dumps(VALID_PROPOSAL_DATA)

    validator = StructuredOutputValidator(max_format_repairs=2)
    proposal = validator.execute_with_repair(
        initial_response=mock_generate_with_repairs([]),
        target_cls=StatementProposal,
        repair_fn=lambda prompt: mock_generate_with_repairs(
            [ChatMessage(role=MessageRole.USER, content=prompt)]
        ),
    )
    assert proposal.step_id == "stp_01H1VXYZ000000000000000001"
    assert attempts == 2


def test_bounded_format_repair_exhausted_terminal_failure() -> None:
    """Validator fails terminally when format repair attempts are exhausted (D-40, D-90)."""
    repair_count = 0

    def mock_broken_generator(prompt: str) -> str:
        nonlocal repair_count
        repair_count += 1
        return "Still completely broken text {{"

    validator = StructuredOutputValidator(max_format_repairs=2)
    with pytest.raises(ProviderFormatError) as exc_info:
        validator.execute_with_repair(
            initial_response="Initial broken text",
            target_cls=StatementProposal,
            repair_fn=mock_broken_generator,
        )
    assert "exhausted" in str(exc_info.value).lower()
    assert repair_count == 2  # Exactly 2 repairs attempted


# ==============================================================================
# 4. Strict Prohibition on Raw SQL Fallback (Exit Criterion 5)
# ==============================================================================


def test_no_raw_sql_execution_fallback() -> None:
    """Raw SQL strings returned by a model MUST NEVER fall back to execution (Exit Criterion 5)."""
    raw_sql = "SELECT id, name FROM users WHERE role = 'admin';"

    with pytest.raises(ProviderFormatError) as exc_info:
        validate_structured_output(raw_sql, StatementProposal)

    assert (
        "raw sql" in str(exc_info.value).lower()
        or "json parse error" in str(exc_info.value).lower()
    )
