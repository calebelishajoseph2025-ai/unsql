"""Unit and round-trip tests for canonical domain contracts (D-10, PROMPT.md §5)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from unsql.domain.contracts import (
    AnalyzedStatement,
    AuditEvent,
    ConnectionContext,
    ContractModel,
    ExecutionResult,
    Plan,
    PolicyDecision,
    SchemaSnapshot,
    StatementProposal,
    TurnResult,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
VALID_EXAMPLES_DIR = REPO_ROOT / "docs" / "phase0" / "contracts" / "examples" / "valid"
INVALID_EXAMPLES_DIR = REPO_ROOT / "docs" / "phase0" / "contracts" / "examples" / "invalid"

CONTRACT_MODEL_MAP: dict[str, type[ContractModel]] = {
    "connection_context": ConnectionContext,
    "schema_snapshot": SchemaSnapshot,
    "statement_proposal": StatementProposal,
    "analyzed_statement": AnalyzedStatement,
    "policy_decision": PolicyDecision,
    "execution_result": ExecutionResult,
    "plan": Plan,
    "audit_event": AuditEvent,
}


@pytest.mark.parametrize(("contract_name", "model_cls"), list(CONTRACT_MODEL_MAP.items()))
def test_valid_examples_load_and_roundtrip(
    contract_name: str, model_cls: type[ContractModel]
) -> None:
    example_file = VALID_EXAMPLES_DIR / f"{contract_name}.json"
    assert example_file.exists(), f"Missing example file: {example_file}"

    raw_data = json.loads(example_file.read_text(encoding="utf-8"))
    instance = model_cls.model_validate(raw_data)
    assert instance.schema_version == "1.0"

    # Verify model dump roundtrips
    dumped = instance.model_dump(mode="json")
    # Validate dumped back into model
    instance_2 = model_cls.model_validate(dumped)
    assert instance == instance_2


def test_invalid_examples_rejected() -> None:
    """Ensure all 24 invalid example contract files are rejected by Pydantic models."""
    rejected_count = 0
    for invalid_file in sorted(INVALID_EXAMPLES_DIR.glob("*.json")):
        # state_machine is tested separately
        if invalid_file.name.startswith("state_machine"):
            continue

        raw_data = json.loads(invalid_file.read_text(encoding="utf-8"))

        # Match contract type from filename (e.g. analyzed_statement_invalid_1.json)
        stem = invalid_file.stem
        contract_name = "_".join(stem.split("_")[:-2])
        model_cls = CONTRACT_MODEL_MAP.get(contract_name)
        assert model_cls is not None, f"Could not find model for {invalid_file.name}"

        with pytest.raises(ValidationError):
            model_cls.model_validate(raw_data)
        rejected_count += 1

    assert rejected_count == 24


def test_schema_version_major_version_validation() -> None:
    """Ensure major version != 1 is rejected (D-10)."""
    valid_file = VALID_EXAMPLES_DIR / "connection_context.json"
    data = json.loads(valid_file.read_text(encoding="utf-8"))

    # Major version 2 must be rejected
    data_v2 = dict(data, schema_version="2.0")
    with pytest.raises(ValidationError, match="Unsupported schema major version"):
        ConnectionContext.model_validate(data_v2)

    # Major version 0 must be rejected
    data_v0 = dict(data, schema_version="0.9")
    with pytest.raises(ValidationError, match="Unsupported schema major version"):
        ConnectionContext.model_validate(data_v0)


def test_models_are_frozen() -> None:
    """Ensure models are immutable (frozen=True)."""
    valid_file = VALID_EXAMPLES_DIR / "connection_context.json"
    data = json.loads(valid_file.read_text(encoding="utf-8"))
    instance = ConnectionContext.model_validate(data)

    with pytest.raises(ValidationError, match="Instance is frozen"):
        instance.read_only = True


def test_extra_fields_forbidden() -> None:
    """Ensure extra='forbid' rejects unexpected fields."""
    valid_file = VALID_EXAMPLES_DIR / "connection_context.json"
    data = dict(json.loads(valid_file.read_text(encoding="utf-8")), unknown_field="sneaky")

    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        ConnectionContext.model_validate(data)


def test_turn_result_contract() -> None:
    """Verify TurnResult contract instantiation and validation."""
    tr = TurnResult(
        schema_version="1.0",
        turn_id="trn_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        session_id="ses_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        summary="Updated user email successfully",
        plan_id="pln_01ARZ3NDEKTSV4RRFFQ69G5FAV",
        outcome="Success",
        step_results=[
            {
                "step_id": "stp_01ARZ3NDEKTSV4RRFFQ69G5FAV",
                "status": "ok",
                "rows_affected": 1,
            }
        ],
        duration_ms=45.2,
    )
    assert tr.outcome == "Success"
    assert tr.duration_ms == 45.2
    assert tr.turn_id == "trn_01ARZ3NDEKTSV4RRFFQ69G5FAV"
