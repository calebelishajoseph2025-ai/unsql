"""Import directionality and architectural boundary tests (D-70, D-71, D-154, D-155).

Enforces the inward-pointing layer table from README.md:
Rank 0: domain
Rank 1: events, config
Rank 2: engines, sql, providers
Rank 3: policy
Rank 4: planning
Rank 5: runtime
Rank 6: workflow, ingest, export, extensions
Rank 7: tui, mcp
Rank 8: testing

Rules:
- A package may import only from a strictly lower rank.
- Modules inside the same package may import each other.
- Concrete engine adapters can only be imported from unsql.engines and unsql.runtime.gateway.
- entitlements is never imported from runtime, policy, sql, or engines.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SRC_UNSQL = REPO_ROOT / "src" / "unsql"

PACKAGE_RANKS: dict[str, int] = {
    "domain": 0,
    "events": 1,
    "config": 1,
    "engines": 2,
    "sql": 2,
    "providers": 2,
    "policy": 3,
    "planning": 4,
    "runtime": 5,
    "workflow": 6,
    "io": 6,
    "ingest": 6,
    "export": 6,
    "extensions": 6,
    "audit": 6,
    "agents": 7,
    "ai": 7,
    "hooks": 7,
    "memory": 7,
    "plugins": 7,
    "skills": 7,
    "uiserver": 7,
    "mcp": 7,
    "diagnostics": 7,
    "enterprise": 7,
    "testing": 8,
}

CONCRETE_ENGINES = {
    "sqlite",
    "postgres",
    "mysql",
    "mariadb",
    "oracle",
    "mssql",
    "db2",
    "clickhouse",
    "duckdb",
}


def get_imported_modules(py_file: Path) -> list[str]:
    """Parse a python file and extract all unsql.* import paths."""
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("unsql."):
                    imports.append(alias.name)
        elif (
            isinstance(node, ast.ImportFrom)
            and node.module
            and (node.module == "unsql" or node.module.startswith("unsql."))
        ):
            imports.append(node.module)
    return imports


def _check_layer_rank(caller_pkg: str, target_pkg: str, caller_rel: str) -> str | None:
    caller_rank = PACKAGE_RANKS[caller_pkg]
    target_rank = PACKAGE_RANKS[target_pkg]
    if caller_pkg == target_pkg:
        return None
    if caller_rank <= target_rank:
        return (
            f"Illegal import in '{caller_rel}': package '{caller_pkg}' (rank {caller_rank}) "
            f"cannot import from '{target_pkg}' (rank {target_rank}). "
            f"Imports must point strictly inward to lower ranks."
        )
    return None


def _check_adapter_rule(target_parts: list[str], caller_rel: str, target_mod: str) -> str | None:
    if len(target_parts) > 2 and target_parts[2] in CONCRETE_ENGINES:
        caller_mod = caller_rel.replace("\\", "/").replace(".py", "").replace("/", ".")
        allowed = {"unsql.engines", "unsql.runtime.gateway"}
        if not any(caller_mod.startswith(ac) for ac in allowed):
            return (
                f"Illegal concrete adapter import in '{caller_rel}': '{target_mod}' "
                f"is only importable by unsql.engines and unsql.runtime.gateway (D-70)."
            )
    return None


def validate_import(caller_rel_path: str, target_module: str) -> str | None:
    """Validate a single import against the layering rules."""
    parts = Path(caller_rel_path).parts
    if len(parts) < 2 or parts[0] != "unsql" or parts[1] not in PACKAGE_RANKS:
        return None

    caller_pkg = parts[1]
    target_parts = target_module.split(".")
    if len(target_parts) < 2 or target_parts[0] != "unsql" or target_parts[1] not in PACKAGE_RANKS:
        return None

    target_pkg = target_parts[1]

    rank_error = _check_layer_rank(caller_pkg, target_pkg, caller_rel_path)
    if rank_error:
        return rank_error

    adapter_error = _check_adapter_rule(target_parts, caller_rel_path, target_module)
    if adapter_error:
        return adapter_error

    if "entitlements" in target_parts and caller_pkg in {"runtime", "policy", "sql", "engines"}:
        return (
            f"Illegal entitlements import in '{caller_rel_path}': "
            f"'entitlements' must not be imported from '{caller_pkg}'."
        )

    return None


@pytest.mark.invariant("INV-02", "positive")
def test_all_src_imports_comply_with_layering() -> None:
    """Scan all tracked source files under src/unsql/ to assert layer boundary compliance."""
    if not SRC_UNSQL.exists():
        pytest.fail(f"Missing {SRC_UNSQL}")

    violations: list[str] = []
    for py_file in SRC_UNSQL.rglob("*.py"):
        rel_path = str(py_file.relative_to(REPO_ROOT / "src"))
        parts = Path(rel_path).parts
        if len(parts) >= 3 and parts[0] == "unsql" and parts[1] not in PACKAGE_RANKS:
            violations.append(
                f"Unknown package '{parts[1]}' in '{rel_path}' is absent "
                "from PACKAGE_RANKS (D-154)."
            )
        imports = get_imported_modules(py_file)
        for imp in imports:
            error = validate_import(rel_path, imp)
            if error:
                violations.append(error)

    assert not violations, "\n".join(violations)


@pytest.mark.invariant("INV-02", "negative")
def test_negative_control_domain_cannot_import_runtime() -> None:
    """Negative control: domain (rank 0) attempting to import runtime (rank 5) must fail."""
    error = validate_import("unsql/domain/contracts.py", "unsql.runtime.gateway")
    assert error is not None
    assert "cannot import from 'runtime'" in error


@pytest.mark.invariant("INV-02", "negative")
def test_negative_control_uiserver_cannot_import_concrete_adapter() -> None:
    """Negative control: uiserver (rank 7) cannot import concrete adapter directly."""
    error = validate_import("unsql/uiserver/server.py", "unsql.engines.sqlite")
    assert error is not None
    assert "only importable by unsql.engines and unsql.runtime.gateway" in error


@pytest.mark.invariant("INV-02", "negative")
def test_negative_control_same_rank_cross_package_import_fails() -> None:
    """Negative control: engines (rank 2) importing providers (rank 2) must fail."""
    error = validate_import("unsql/engines/base.py", "unsql.providers.client")
    assert error is not None
    assert "cannot import from 'providers'" in error
