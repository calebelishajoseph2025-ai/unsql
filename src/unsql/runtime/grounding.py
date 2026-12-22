"""Live database grounding and schema snapshot capture (INV-05, D-70, D-142).

Enforces:
- Fresh live introspection of active engine schema and capabilities before planning.
- Exclusion of model-invisible objects (D-142) before context creation.
- Cryptographic schema fingerprinting bound to plan proposals and execution tickets.
- Deterministic drift detection between proposal time and execution time (INV-05).
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

from unsql.domain.contracts import SchemaSnapshot
from unsql.domain.ids import ConnectionID
from unsql.engines.base import EngineAdapter, EngineCapabilities
from unsql.providers.context import ModelInvisibleObjectsFilter
from unsql.sql.validator import check_schema_drift


class GroundingSnapshot(BaseModel):
    """Immutable record of grounded database state at a point in time (INV-05)."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    connection_id: str = Field(pattern=r"^con_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    schema_snapshot: SchemaSnapshot
    raw_schema: SchemaSnapshot
    capabilities: EngineCapabilities
    schema_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    captured_at: datetime
    context_text: str

    @property
    def typed_connection_id(self) -> ConnectionID:
        """Typed ConnectionID wrapper."""
        return ConnectionID(self.connection_id)


def _format_schema_for_context(snapshot: SchemaSnapshot) -> str:
    """Format a clean, readable text representation of schema for prompt grounding."""
    lines: list[str] = []
    for table in snapshot.tables:
        pk_cols = {
            col
            for constraint in table.constraints
            if constraint.type == "primary_key"
            for col in constraint.columns
        }
        col_parts = []
        for col in table.columns:
            pk_str = " PRIMARY KEY" if col.name in pk_cols else ""
            null_str = " NOT NULL" if not col.nullable else ""
            col_parts.append(f"  {col.name} {col.data_type}{pk_str}{null_str}")

        for constraint in table.constraints:
            if (
                constraint.type == "foreign_key"
                and constraint.referenced_table
                and constraint.referenced_columns
            ):
                src_cols = ", ".join(constraint.columns)
                target_cols = ", ".join(constraint.referenced_columns)
                ref_table = constraint.referenced_table
                fk_clause = f"  FOREIGN KEY ({src_cols}) REFERENCES {ref_table} ({target_cols})"
                col_parts.append(fk_clause)

        lines.append(f"TABLE {table.name} (\n" + ",\n".join(col_parts) + "\n)")

    for view in snapshot.views:
        col_names = ", ".join(c.name for c in view.columns)
        lines.append(f"VIEW {view.name} ({col_names})")

    for routine in snapshot.routines:
        lines.append(f"{routine.kind.upper()} {routine.name} LANGUAGE {routine.language}")

    for trigger in snapshot.triggers:
        events = " OR ".join(event.upper() for event in trigger.events)
        lines.append(f"TRIGGER {trigger.name} {trigger.timing.upper()} {events} ON {trigger.table_name}")

    return "\n\n".join(lines)


class GroundingManager:
    """Captures and verifies live schema grounding from active database connections."""

    def __init__(self, exclude_objects: list[str] | None = None) -> None:
        self.exclude_objects = exclude_objects or []
        self._filter = ModelInvisibleObjectsFilter(exclude_objects=self.exclude_objects)

    def capture(self, engine: EngineAdapter) -> GroundingSnapshot:
        """Capture fresh schema, capabilities, and fingerprint from active connection."""
        raw_schema = engine.introspect()
        capabilities = engine.capabilities

        # Filter model-invisible objects (D-142)
        filtered_schema = self._filter.filter_schema(raw_schema)

        context_text = _format_schema_for_context(filtered_schema)
        captured_at = datetime.now(UTC)

        conn_id_raw = str(engine.context.connection_id)

        return GroundingSnapshot(
            connection_id=conn_id_raw,
            schema_snapshot=filtered_schema,
            raw_schema=raw_schema,
            capabilities=capabilities,
            schema_fingerprint=raw_schema.schema_fingerprint,
            captured_at=captured_at,
            context_text=context_text,
        )

    def check_drift(
        self,
        current: GroundingSnapshot,
        base_fingerprint: str,
        target_resources: list[str] | None = None,
    ) -> tuple[bool, list[str]]:
        """Verify current schema matches expected fingerprint, returning (is_drifted, details)."""
        drift_res = check_schema_drift(
            proposed_schema_fingerprint=base_fingerprint,
            current_snapshot=current.raw_schema,
            base_snapshot=None,
            target_resources=target_resources,
        )
        return drift_res.drift_detected, drift_res.details
