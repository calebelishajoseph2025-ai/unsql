"""Validate Phase 0 JSON Schemas against valid and invalid examples (Packet 0.5).

Uses jsonschema (Draft 2020-12) to ensure:
- Every valid example passes its schema.
- Every invalid example fails its schema.
- Negative controls (--self-test) prove broken examples are rejected.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from typing import Any

import jsonschema  # type: ignore[import-untyped]
from jsonschema import Draft202012Validator

CONTRACTS_DIR = Path("docs/phase0/contracts")
EXAMPLES_DIR = CONTRACTS_DIR / "examples"


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def get_schemas() -> dict[str, Any]:
    schemas: dict[str, Any] = {}
    for p in CONTRACTS_DIR.glob("*.json"):
        if p.name == "state-machine.json":
            continue
        data = load_json(p)
        name = p.stem
        schemas[name] = data
    return schemas


def validate_contracts() -> tuple[int, int, list[str]]:
    schemas = get_schemas()
    valid_dir = EXAMPLES_DIR / "valid"
    invalid_dir = EXAMPLES_DIR / "invalid"

    passed_count = 0
    failed_count = 0
    errors: list[str] = []

    # 1. Validate valid examples
    for schema_name, schema_data in schemas.items():
        validator = Draft202012Validator(schema_data)
        example_path = valid_dir / f"{schema_name}.json"
        if not example_path.exists():
            errors.append(f"Missing valid example for {schema_name}: {example_path}")
            failed_count += 1
            continue

        example_data = load_json(example_path)
        try:
            validator.validate(example_data)
            passed_count += 1
        except jsonschema.ValidationError as err:
            errors.append(f"Valid example failed for {schema_name}: {err.message}")
            failed_count += 1

    # Also validate the concrete state-machine.json instance against state_machine schema
    sm_schema = schemas.get("state_machine")
    if sm_schema:
        sm_validator = Draft202012Validator(sm_schema)
        sm_instance_path = CONTRACTS_DIR / "state-machine.json"
        if sm_instance_path.exists():
            sm_data = load_json(sm_instance_path)
            try:
                sm_validator.validate(sm_data)
                passed_count += 1
            except jsonschema.ValidationError as err:
                errors.append(f"Concrete state-machine.json failed schema: {err.message}")
                failed_count += 1

    # 2. Validate invalid examples
    for schema_name, schema_data in schemas.items():
        validator = Draft202012Validator(schema_data)
        invalid_files = list(invalid_dir.glob(f"{schema_name}_invalid_*.json"))
        if len(invalid_files) < 3:
            errors.append(
                f"Expected >=3 invalid examples for {schema_name}, found {len(invalid_files)}"
            )
            failed_count += 1

        for inv_path in invalid_files:
            inv_data = load_json(inv_path)
            try:
                validator.validate(inv_data)
                errors.append(
                    f"Invalid example unexpectedly passed for {schema_name}: {inv_path.name}"
                )
                failed_count += 1
            except jsonschema.ValidationError:
                passed_count += 1

    return passed_count, failed_count, errors


def run_self_test() -> bool:
    print("Running validate_contracts self-test (negative controls)...")
    schemas = get_schemas()
    # Pick connection_context and mutate it to be invalid
    cc_schema = schemas["connection_context"]
    validator = Draft202012Validator(cc_schema)

    valid_example = load_json(EXAMPLES_DIR / "valid" / "connection_context.json")

    # Control 1: Delete required field
    mutant_1 = copy.deepcopy(valid_example)
    del mutant_1["engine"]
    caught_1 = False
    try:
        validator.validate(mutant_1)
    except jsonschema.ValidationError:
        caught_1 = True

    # Control 2: Inject unauthorized extra field
    mutant_2 = copy.deepcopy(valid_example)
    mutant_2["unauthorized_field"] = "malicious"
    caught_2 = False
    try:
        validator.validate(mutant_2)
    except jsonschema.ValidationError:
        caught_2 = True

    # Control 3: Corrupt pattern format
    mutant_3 = copy.deepcopy(valid_example)
    mutant_3["connection_id"] = "not_a_valid_ulid_format"
    caught_3 = False
    try:
        validator.validate(mutant_3)
    except jsonschema.ValidationError:
        caught_3 = True

    all_caught = caught_1 and caught_2 and caught_3
    print(
        f"Self-test controls: missing-required={caught_1}, "
        f"forbid-extra={caught_2}, pattern-check={caught_3} -> "
        f"{'ALL CAUGHT' if all_caught else 'FAILED'}"
    )
    return all_caught


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate Phase 0 contract schemas and examples.")
    parser.add_argument("--self-test", action="store_true", help="Run negative self-test controls")
    args = parser.parse_args(argv)

    if args.self_test:
        ok = run_self_test()
        if not ok:
            return 1

    passed, failed, errors = validate_contracts()
    print(f"Contract Schema Validation: {passed} checks passed, {failed} failed.")
    for err in errors:
        print(f"  ERROR: {err}")

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
