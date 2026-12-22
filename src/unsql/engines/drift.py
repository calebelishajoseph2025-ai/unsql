"""Schema drift detection and differential analysis.

Enforces D-75, D-121, and INV-05.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from unsql.domain.contracts import (
    MaterializedViewMetadata,
    RoutineMetadata,
    SchemaSnapshot,
    SequenceMetadata,
    TableMetadata,
    TriggerMetadata,
    TypeMetadata,
    ViewMetadata,
)


@dataclass(frozen=True)
class ResourceDrift:
    """Detailed structural difference for a specific database object."""

    kind: Literal[
        "table",
        "view",
        "trigger",
        "routine",
        "sequence",
        "type",
        "materialized_view",
    ]
    name: str
    change_type: Literal["added", "removed", "modified"]
    details: list[str] = field(default_factory=list)
    old_fingerprint: str | None = None
    new_fingerprint: str | None = None


@dataclass(frozen=True)
class SchemaDriftReport:
    """Complete differential report between two SchemaSnapshots (D-75)."""

    has_drift: bool
    base_fingerprint: str
    target_fingerprint: str
    added_resources: list[str] = field(default_factory=list)
    removed_resources: list[str] = field(default_factory=list)
    modified_resources: list[ResourceDrift] = field(default_factory=list)


def _diff_table_columns(base: TableMetadata, target: TableMetadata) -> list[str]:
    """Identify column additions, removals, and modifications."""
    diffs: list[str] = []
    base_cols = {c.name: c for c in base.columns}
    target_cols = {c.name: c for c in target.columns}

    for name in sorted(target_cols.keys() - base_cols.keys()):
        diffs.append(f"column added: {name} ({target_cols[name].data_type})")
    for name in sorted(base_cols.keys() - target_cols.keys()):
        diffs.append(f"column removed: {name}")
    for name in sorted(base_cols.keys() & target_cols.keys()):
        bc = base_cols[name]
        tc = target_cols[name]
        if bc.data_type != tc.data_type:
            diffs.append(f"column type changed: {name} {bc.data_type} -> {tc.data_type}")
        if bc.nullable != tc.nullable:
            diffs.append(f"column nullable changed: {name} {bc.nullable} -> {tc.nullable}")
        if bc.default_value != tc.default_value:
            diffs.append(
                f"column default changed: {name} {bc.default_value!r} -> {tc.default_value!r}"
            )
    return diffs


def _diff_table_constraints(base: TableMetadata, target: TableMetadata) -> list[str]:
    """Identify constraint additions, removals, and modifications (including D-121 FK actions)."""
    diffs: list[str] = []
    base_cons = {c.name: c for c in base.constraints}
    target_cons = {c.name: c for c in target.constraints}

    for name in sorted(target_cons.keys() - base_cons.keys()):
        diffs.append(f"constraint added: {name} ({target_cons[name].type})")
    for name in sorted(base_cons.keys() - target_cons.keys()):
        diffs.append(f"constraint removed: {name}")
    for name in sorted(base_cons.keys() & target_cons.keys()):
        bc = base_cons[name]
        tc = target_cons[name]
        if bc.type == "foreign_key" and tc.type == "foreign_key":
            if bc.on_delete != tc.on_delete:
                diffs.append(
                    f"foreign key on_delete changed: {name} {bc.on_delete} -> {tc.on_delete}"
                )
            if bc.on_update != tc.on_update:
                diffs.append(
                    f"foreign key on_update changed: {name} {bc.on_update} -> {tc.on_update}"
                )
        elif bc.columns != tc.columns:
            diffs.append(f"constraint columns changed: {name} {bc.columns} -> {tc.columns}")
    return diffs


def _diff_table_indexes(base: TableMetadata, target: TableMetadata) -> list[str]:
    """Identify index additions, removals, and modifications."""
    diffs: list[str] = []
    base_idxs = {i.name: i for i in base.indexes}
    target_idxs = {i.name: i for i in target.indexes}

    for name in sorted(target_idxs.keys() - base_idxs.keys()):
        diffs.append(f"index added: {name}")
    for name in sorted(base_idxs.keys() - target_idxs.keys()):
        diffs.append(f"index removed: {name}")
    for name in sorted(base_idxs.keys() & target_idxs.keys()):
        bi = base_idxs[name]
        ti = target_idxs[name]
        if bi.unique != ti.unique:
            diffs.append(f"index unique changed: {name} {bi.unique} -> {ti.unique}")
        if bi.columns != ti.columns:
            diffs.append(f"index columns changed: {name} {bi.columns} -> {ti.columns}")
    return diffs


def _diff_tables(
    base_tables: list[TableMetadata],
    target_tables: list[TableMetadata],
) -> tuple[list[str], list[str], list[ResourceDrift]]:
    added: list[str] = []
    removed: list[str] = []
    modified: list[ResourceDrift] = []

    b_map = {t.name: t for t in base_tables}
    t_map = {t.name: t for t in target_tables}

    for name in sorted(t_map.keys() - b_map.keys()):
        added.append(f"table:{name}")
    for name in sorted(b_map.keys() - t_map.keys()):
        removed.append(f"table:{name}")

    for name in sorted(b_map.keys() & t_map.keys()):
        bt = b_map[name]
        tt = t_map[name]
        if bt.object_fingerprint != tt.object_fingerprint:
            details: list[str] = []
            details.extend(_diff_table_columns(bt, tt))
            details.extend(_diff_table_constraints(bt, tt))
            details.extend(_diff_table_indexes(bt, tt))
            modified.append(
                ResourceDrift(
                    kind="table",
                    name=name,
                    change_type="modified",
                    details=details,
                    old_fingerprint=bt.object_fingerprint,
                    new_fingerprint=tt.object_fingerprint,
                )
            )
    return added, removed, modified


def _diff_views(
    base_views: list[ViewMetadata],
    target_views: list[ViewMetadata],
) -> tuple[list[str], list[str], list[ResourceDrift]]:
    added: list[str] = []
    removed: list[str] = []
    modified: list[ResourceDrift] = []

    b_map = {v.name: v for v in base_views}
    t_map = {v.name: v for v in target_views}

    for name in sorted(t_map.keys() - b_map.keys()):
        added.append(f"view:{name}")
    for name in sorted(b_map.keys() - t_map.keys()):
        removed.append(f"view:{name}")
    for name in sorted(b_map.keys() & t_map.keys()):
        bv = b_map[name]
        tv = t_map[name]
        if bv.object_fingerprint != tv.object_fingerprint:
            modified.append(
                ResourceDrift(
                    kind="view",
                    name=name,
                    change_type="modified",
                    details=["view definition or columns modified"],
                    old_fingerprint=bv.object_fingerprint,
                    new_fingerprint=tv.object_fingerprint,
                )
            )
    return added, removed, modified


def _diff_triggers(
    base_triggers: list[TriggerMetadata],
    target_triggers: list[TriggerMetadata],
) -> tuple[list[str], list[str], list[ResourceDrift]]:
    added: list[str] = []
    removed: list[str] = []
    modified: list[ResourceDrift] = []

    b_map = {tr.name: tr for tr in base_triggers}
    t_map = {tr.name: tr for tr in target_triggers}

    for name in sorted(t_map.keys() - b_map.keys()):
        added.append(f"trigger:{name}")
    for name in sorted(b_map.keys() - t_map.keys()):
        removed.append(f"trigger:{name}")
    for name in sorted(b_map.keys() & t_map.keys()):
        btr = b_map[name]
        ttr = t_map[name]
        if btr.object_fingerprint != ttr.object_fingerprint:
            modified.append(
                ResourceDrift(
                    kind="trigger",
                    name=name,
                    change_type="modified",
                    details=["trigger definition or when_clause modified"],
                    old_fingerprint=btr.object_fingerprint,
                    new_fingerprint=ttr.object_fingerprint,
                )
            )
    return added, removed, modified


def _diff_routines(
    base_routines: list[RoutineMetadata],
    target_routines: list[RoutineMetadata],
) -> tuple[list[str], list[str], list[ResourceDrift]]:
    added: list[str] = []
    removed: list[str] = []
    modified: list[ResourceDrift] = []

    b_map = {r.name: r for r in base_routines}
    t_map = {r.name: r for r in target_routines}

    for name in sorted(t_map.keys() - b_map.keys()):
        added.append(f"routine:{name}")
    for name in sorted(b_map.keys() - t_map.keys()):
        removed.append(f"routine:{name}")
    for name in sorted(b_map.keys() & t_map.keys()):
        br = b_map[name]
        tr = t_map[name]
        if br.object_fingerprint != tr.object_fingerprint:
            modified.append(
                ResourceDrift(
                    kind="routine",
                    name=name,
                    change_type="modified",
                    details=["routine source or definition modified"],
                    old_fingerprint=br.object_fingerprint,
                    new_fingerprint=tr.object_fingerprint,
                )
            )
    return added, removed, modified


def _diff_sequences(
    base_sequences: list[SequenceMetadata],
    target_sequences: list[SequenceMetadata],
) -> tuple[list[str], list[str], list[ResourceDrift]]:
    added: list[str] = []
    removed: list[str] = []
    modified: list[ResourceDrift] = []

    b_map = {s.name: s for s in base_sequences}
    t_map = {s.name: s for s in target_sequences}

    for name in sorted(t_map.keys() - b_map.keys()):
        added.append(f"sequence:{name}")
    for name in sorted(b_map.keys() - t_map.keys()):
        removed.append(f"sequence:{name}")
    for name in sorted(b_map.keys() & t_map.keys()):
        bs = b_map[name]
        ts = t_map[name]
        if bs.object_fingerprint != ts.object_fingerprint:
            modified.append(
                ResourceDrift(
                    kind="sequence",
                    name=name,
                    change_type="modified",
                    details=["sequence definition modified"],
                    old_fingerprint=bs.object_fingerprint,
                    new_fingerprint=ts.object_fingerprint,
                )
            )
    return added, removed, modified


def _diff_types(
    base_types: list[TypeMetadata],
    target_types: list[TypeMetadata],
) -> tuple[list[str], list[str], list[ResourceDrift]]:
    added: list[str] = []
    removed: list[str] = []
    modified: list[ResourceDrift] = []

    b_map = {t.name: t for t in base_types}
    t_map = {t.name: t for t in target_types}

    for name in sorted(t_map.keys() - b_map.keys()):
        added.append(f"type:{name}")
    for name in sorted(b_map.keys() - t_map.keys()):
        removed.append(f"type:{name}")
    for name in sorted(b_map.keys() & t_map.keys()):
        bt = b_map[name]
        tt = t_map[name]
        if bt.object_fingerprint != tt.object_fingerprint:
            modified.append(
                ResourceDrift(
                    kind="type",
                    name=name,
                    change_type="modified",
                    details=["type or enum definition modified"],
                    old_fingerprint=bt.object_fingerprint,
                    new_fingerprint=tt.object_fingerprint,
                )
            )
    return added, removed, modified


def _diff_materialized_views(
    base_mvs: list[MaterializedViewMetadata],
    target_mvs: list[MaterializedViewMetadata],
) -> tuple[list[str], list[str], list[ResourceDrift]]:
    added: list[str] = []
    removed: list[str] = []
    modified: list[ResourceDrift] = []

    b_map = {m.name: m for m in base_mvs}
    t_map = {m.name: m for m in target_mvs}

    for name in sorted(t_map.keys() - b_map.keys()):
        added.append(f"materialized_view:{name}")
    for name in sorted(b_map.keys() - t_map.keys()):
        removed.append(f"materialized_view:{name}")
    for name in sorted(b_map.keys() & t_map.keys()):
        bm = b_map[name]
        tm = t_map[name]
        if bm.object_fingerprint != tm.object_fingerprint:
            modified.append(
                ResourceDrift(
                    kind="materialized_view",
                    name=name,
                    change_type="modified",
                    details=["materialized view definition modified"],
                    old_fingerprint=bm.object_fingerprint,
                    new_fingerprint=tm.object_fingerprint,
                )
            )
    return added, removed, modified


def detect_schema_drift(base: SchemaSnapshot, target: SchemaSnapshot) -> SchemaDriftReport:
    """Compare two SchemaSnapshots and produce a structured differential report (D-75)."""
    if base.schema_fingerprint == target.schema_fingerprint:
        return SchemaDriftReport(
            has_drift=False,
            base_fingerprint=base.schema_fingerprint,
            target_fingerprint=target.schema_fingerprint,
        )

    added_resources: list[str] = []
    removed_resources: list[str] = []
    modified_resources: list[ResourceDrift] = []

    t_add, t_rem, t_mod = _diff_tables(base.tables, target.tables)
    added_resources.extend(t_add)
    removed_resources.extend(t_rem)
    modified_resources.extend(t_mod)

    v_add, v_rem, v_mod = _diff_views(base.views, target.views)
    added_resources.extend(v_add)
    removed_resources.extend(v_rem)
    modified_resources.extend(v_mod)

    tr_add, tr_rem, tr_mod = _diff_triggers(base.triggers, target.triggers)
    added_resources.extend(tr_add)
    removed_resources.extend(tr_rem)
    modified_resources.extend(tr_mod)

    r_add, r_rem, r_mod = _diff_routines(base.routines, target.routines)
    added_resources.extend(r_add)
    removed_resources.extend(r_rem)
    modified_resources.extend(r_mod)

    seq_add, seq_rem, seq_mod = _diff_sequences(base.sequences, target.sequences)
    added_resources.extend(seq_add)
    removed_resources.extend(seq_rem)
    modified_resources.extend(seq_mod)

    typ_add, typ_rem, typ_mod = _diff_types(base.types, target.types)
    added_resources.extend(typ_add)
    removed_resources.extend(typ_rem)
    modified_resources.extend(typ_mod)

    mv_add, mv_rem, mv_mod = _diff_materialized_views(
        base.materialized_views, target.materialized_views
    )
    added_resources.extend(mv_add)
    removed_resources.extend(mv_rem)
    modified_resources.extend(mv_mod)

    has_drift = bool(added_resources or removed_resources or modified_resources)
    return SchemaDriftReport(
        has_drift=has_drift,
        base_fingerprint=base.schema_fingerprint,
        target_fingerprint=target.schema_fingerprint,
        added_resources=added_resources,
        removed_resources=removed_resources,
        modified_resources=modified_resources,
    )
