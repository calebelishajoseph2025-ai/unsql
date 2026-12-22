"""Safety-net export for high-impact mutations and destructive DDL (D-136).

Enforces:
- Pre-mutation CSV export offer before DROP TABLE, TRUNCATE, or broad DELETE/UPDATE.
- Interactive export offer on tables <= 100,000 rows.
- Automatic export enabled only when `[safety_net] always = true` and table <= 10,000 rows.
- Never silent; never automatic above 10,000 rows.
- Rejection of safety-net offers for tables exceeding 100,000 rows.
- Routing through export path policy (D-99) and read-only gateway execution.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from unsql.config.loader import get_default_user_data_dir
from unsql.domain.contracts import Actor
from unsql.runtime.gateway import ExecutionGateway

MAX_INTERACTIVE_SAFETY_NET_ROWS: int = 100_000
MAX_AUTO_SAFETY_NET_ROWS: int = 10_000


@dataclass(frozen=True)
class SafetyNetConfig:
    """User-configurable safety-net export settings (D-136)."""

    always: bool = False
    max_interactive_rows: int = MAX_INTERACTIVE_SAFETY_NET_ROWS
    max_auto_rows: int = MAX_AUTO_SAFETY_NET_ROWS
    enabled: bool = True


@dataclass(frozen=True)
class SafetyNetDecision:
    """Evaluated safety-net offer decision."""

    table_name: str
    operation: str
    row_count: int
    eligible: bool
    auto_export: bool
    offer_message: str | None = None


def evaluate_safety_net(
    operation: str,
    table_name: str,
    row_count: int,
    config: SafetyNetConfig | None = None,
    *,
    is_broad: bool = True,
) -> SafetyNetDecision:
    """Evaluate whether an operation triggers a safety-net CSV export offer (D-136)."""
    cfg = config or SafetyNetConfig()
    op_clean = operation.strip().upper()

    # Supported safety net operations: DROP TABLE, TRUNCATE, or broad DELETE/UPDATE
    is_drop_or_trunc = op_clean in ("DROP TABLE", "TRUNCATE")
    is_broad_mutation = op_clean in ("DELETE", "UPDATE") and is_broad

    if not cfg.enabled or not (is_drop_or_trunc or is_broad_mutation):
        return SafetyNetDecision(
            table_name=table_name,
            operation=operation,
            row_count=row_count,
            eligible=False,
            auto_export=False,
            offer_message=None,
        )

    # Empty tables or tables exceeding 100,000 rows do not trigger an export offer
    if row_count <= 0 or row_count > cfg.max_interactive_rows:
        return SafetyNetDecision(
            table_name=table_name,
            operation=operation,
            row_count=row_count,
            eligible=False,
            auto_export=False,
            offer_message=None,
        )

    formatted_count = f"{row_count:,}"

    # Auto-export allowed only if always=True and row_count <= 10,000
    if cfg.always and row_count <= cfg.max_auto_rows:
        msg = (
            f"Safety-net: automatically exporting {formatted_count} rows from "
            f"'{table_name}' to CSV before {operation}"
        )
        return SafetyNetDecision(
            table_name=table_name,
            operation=operation,
            row_count=row_count,
            eligible=True,
            auto_export=True,
            offer_message=msg,
        )

    # Interactive offer for all other eligible tables up to 100,000 rows
    msg = (
        f"Safety-net offer: export {formatted_count} rows from '{table_name}' "
        f"to CSV before {operation}? (D-136)"
    )
    return SafetyNetDecision(
        table_name=table_name,
        operation=operation,
        row_count=row_count,
        eligible=True,
        auto_export=False,
        offer_message=msg,
    )


def execute_safety_net_export(  # noqa: PLR0913
    *,
    gateway: ExecutionGateway,
    table_name: str,
    export_dir: Path | str | None = None,
    path_policy: Any,
    exporter_fn: Callable[..., Any],
    actor: Actor | None = None,
    timestamp: str | None = None,
) -> Any:
    """Execute a safety-net CSV export through the export path policy (D-136, D-99)."""
    base_dir = (
        Path(export_dir) if export_dir is not None else (get_default_user_data_dir() / "exports")
    )
    base_dir.mkdir(parents=True, exist_ok=True)

    ts = timestamp or datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    target_path = base_dir / f"safety_net_{table_name}_{ts}.csv"
    export_sql = f"SELECT * FROM {table_name};"  # noqa: S608

    return exporter_fn(
        gateway=gateway,
        sql=export_sql,
        output_path=target_path,
        export_format="csv",
        path_policy=path_policy,
        actor=actor or Actor(kind="operator", id="safety_net_exporter"),
        overwrite_approved=True,
    )
