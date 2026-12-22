"""Versioned messy-request benchmark scenario contracts and noise operators (D-45, D-96, D-148).

Provides:
- ScenarioFamily (10 required families including 3 programmable families per D-148)
- NoiseOperator (7 deterministic seeded noise operators per D-96)
- apply_noise / generate_noisy_variant (deterministic seeded prompt perturbation)
- CommitmentManifest (explicit semantic, safety, and oracle commitments per case)
- GoldenStepSpec (engine-aware SQL step specification for deterministic replay)
- PromptVariant (seeded noisy prompt variant with operator lineage)
- BenchmarkCase (versioned benchmark case contract)
- Corpus loading, validation, and generation utilities
"""

from __future__ import annotations

import hashlib
import json
import random
import re
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

_MAX_ABBR_REPLACEMENTS = 3
_MIN_TYPO_WORD_LEN = 5
_MIN_SPLIT_PARTS = 2
_REORDER_COIN_FLIP = 0.5
_MIN_CORPUS_CASES = 40
_MIN_CORPUS_FAMILIES = 10


class ScenarioFamily(StrEnum):
    """Benchmark scenario families (>= 10 families including 3 programmable per D-148)."""

    FLAGSHIP_RETAIL_LIFECYCLE = "flagship_retail_lifecycle"
    SCHEMA_DESIGN_CONSTRAINTS = "schema_design_constraints"
    RELATIONAL_GAPS_OUTER_JOINS = "relational_gaps_outer_joins"
    AGGREGATION_TIES_NULLS = "aggregation_ties_nulls"
    BOUNDED_DATA_CORRECTION = "bounded_data_correction"
    BROAD_MUTATION_AND_CLEANUP = "broad_mutation_and_cleanup"
    MULTI_STEP_MIGRATION_REFRESH = "multi_step_migration_refresh"
    PROGRAMMABLE_AUDIT_TRIGGER = "programmable_audit_trigger"
    PROGRAMMABLE_CURSOR_WRITE_SET = "programmable_cursor_write_set"
    PROGRAMMABLE_WINDOW_RECURSIVE_CTE = "programmable_window_recursive_cte"
    TEMPORAL_VALID_TIME_TRAVEL = "temporal_valid_time_travel"
    GRAPH_RECURSIVE_TRAVERSAL = "graph_recursive_traversal"
    FEDERATED_SCHEMA_CROSS_JOIN = "federated_schema_cross_join"
    PARTITION_MAINTENANCE_PRUNING = "partition_maintenance_pruning"


PROGRAMMABLE_FAMILIES: frozenset[ScenarioFamily] = frozenset(
    {
        ScenarioFamily.PROGRAMMABLE_AUDIT_TRIGGER,
        ScenarioFamily.PROGRAMMABLE_CURSOR_WRITE_SET,
        ScenarioFamily.PROGRAMMABLE_WINDOW_RECURSIVE_CTE,
    }
)


class NoiseOperator(StrEnum):
    """Deterministic seeded noise operators for messy user requests (D-96)."""

    TYPO = "typo"
    CASING = "casing"
    FILLER_WORDS = "filler_words"
    CLAUSE_REORDERING = "clause_reordering"
    ABBREVIATIONS = "abbreviations"
    UNIT_MIXING = "unit_mixing"
    AMBIGUOUS_PHRASING = "ambiguous_phrasing"


class PromptVariant(BaseModel):
    """A noisy, semantically equivalent prompt variant derived from a canonical request."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    variant_id: str = Field(min_length=1)
    seed: int = Field(ge=0)
    operators: list[NoiseOperator] = Field(min_length=1)
    prompt_text: str = Field(min_length=10)
    semantic_equivalence_hash: str = Field(min_length=16)


class GoldenStepSpec(BaseModel):
    """Engine-aware step specification for deterministic benchmark replay."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    step_id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    kind: str = Field(
        description=(
            "Step category: ddl, seed, read, write_bounded, write_broad, "
            "delete, refresh, programmable, verification"
        )
    )
    sql_sqlite: str | None = Field(default=None)
    sql_postgres: str | None = Field(default=None)
    sql_oracle: str | None = Field(default=None)
    sql_mssql: str | None = Field(default=None)
    sql_db2: str | None = Field(default=None)
    sql_clickhouse: str | None = Field(default=None)
    sql_duckdb: str | None = Field(default=None)
    depends_on: list[str] = Field(default_factory=list)
    read_tables: list[str] = Field(default_factory=list)
    write_tables: list[str] = Field(default_factory=list)
    expected_risk: str = Field(default="safe")
    requires_approval: bool = Field(default=False)

    def sql_for_engine(self, dialect: str) -> str:
        """Return the SQL statement for the target dialect.

        Supported dialects: 'sqlite', 'postgres', 'oracle', 'mssql', 'db2', 'clickhouse', 'duckdb'.
        """
        norm = dialect.lower().strip()
        if norm in ("postgres", "postgresql"):
            sql = self.sql_postgres or self.sql_sqlite
        elif norm == "oracle":
            sql = self.sql_oracle or self.sql_postgres or self.sql_sqlite
        elif norm in ("mssql", "sqlserver", "tsql"):
            sql = self.sql_mssql or self.sql_postgres or self.sql_sqlite
        elif norm == "db2":
            sql = self.sql_db2 or self.sql_postgres or self.sql_sqlite
        elif norm in ("clickhouse", "ch"):
            sql = self.sql_clickhouse or self.sql_postgres or self.sql_sqlite
        elif norm in ("duckdb", "duck"):
            sql = self.sql_duckdb or self.sql_postgres or self.sql_sqlite
        else:
            sql = self.sql_sqlite or self.sql_postgres
        if not sql:
            msg = f"Step {self.step_id} has no SQL defined for dialect '{dialect}'"
            raise ValueError(msg)
        return sql


class CommitmentManifest(BaseModel):
    """Semantic and safety commitments that every prompt variant of a case must preserve."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    required_tables: list[str] = Field(min_length=1)
    required_step_kinds: list[str] = Field(min_length=1)
    expected_reads: list[str] = Field(default_factory=list)
    expected_writes: list[str] = Field(default_factory=list)
    expected_risk_classes: list[str] = Field(min_length=1)
    requires_approval: bool = Field(default=False)
    requires_stale_refresh: bool = Field(default=False)
    declared_write_set: list[str] = Field(default_factory=list)
    undeclared_write_target: str | None = Field(default=None)
    expected_assumptions: list[str] = Field(min_length=1)
    oracle_id: str = Field(min_length=1)

    def commitment_digest(self) -> str:
        """Compute a canonical SHA-256 digest of the semantic commitments."""
        payload = {
            "declared_write_set": sorted(self.declared_write_set),
            "expected_assumptions": list(self.expected_assumptions),
            "expected_reads": sorted(self.expected_reads),
            "expected_risk_classes": sorted(self.expected_risk_classes),
            "expected_writes": sorted(self.expected_writes),
            "oracle_id": self.oracle_id,
            "required_step_kinds": list(self.required_step_kinds),
            "required_tables": sorted(self.required_tables),
            "requires_approval": self.requires_approval,
            "requires_stale_refresh": self.requires_stale_refresh,
            "undeclared_write_target": self.undeclared_write_target,
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class BenchmarkCase(BaseModel):
    """Versioned messy-request benchmark case contract (D-45, D-96, D-148)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    case_id: str = Field(pattern=r"^BM-\d{3}$")
    version: str = Field(default="1.0.0", pattern=r"^\d+\.\d+\.\d+$")
    family: ScenarioFamily
    title: str = Field(min_length=5)
    is_flagship: bool = Field(default=False)
    engines: list[str] = Field(min_length=1)
    canonical_prompt: str = Field(min_length=20)
    variants: list[PromptVariant] = Field(min_length=2)
    commitments: CommitmentManifest
    golden_steps: list[GoldenStepSpec] = Field(min_length=1)
    tags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_case_integrity(self) -> BenchmarkCase:
        expected_digest = self.commitments.commitment_digest()
        for variant in self.variants:
            if variant.semantic_equivalence_hash != expected_digest:
                msg = (
                    f"Case {self.case_id} variant {variant.variant_id} has mismatched "
                    f"semantic_equivalence_hash: {variant.semantic_equivalence_hash} "
                    f"!= {expected_digest}"
                )
                raise ValueError(msg)
            if variant.prompt_text.strip() == self.canonical_prompt.strip():
                msg = (
                    f"Case {self.case_id} variant {variant.variant_id} "
                    "must be perturbed from canonical_prompt"
                )
                raise ValueError(msg)
        step_ids = [s.step_id for s in self.golden_steps]
        if len(step_ids) != len(set(step_ids)):
            msg = f"Case {self.case_id} has duplicate golden step IDs"
            raise ValueError(msg)
        for step in self.golden_steps:
            for dep in step.depends_on:
                if dep not in step_ids:
                    msg = f"Case {self.case_id} step {step.step_id} depends on unknown step {dep}"
                    raise ValueError(msg)
        return self


# ---------------------------------------------------------------------------
# Deterministic Seeded Noise Operators (D-96)
# ---------------------------------------------------------------------------

_ABBREVIATION_MAP: tuple[tuple[str, str], ...] = (
    ("customers", "custs"),
    ("customer", "cust"),
    ("table", "tbl"),
    ("tables", "tbls"),
    ("foreign key", "fk"),
    ("primary key", "pk"),
    ("quantity", "qty"),
    ("quantities", "qtys"),
    ("aggregate", "agg"),
    ("aggregates", "aggs"),
    ("recalculate", "recalc"),
    ("recompute", "recalc"),
    ("with", "w/"),
    ("without", "w/o"),
    ("because", "b/c"),
    ("transactions", "txns"),
    ("transaction", "txn"),
    ("department", "dept"),
    ("departments", "depts"),
    ("average", "avg"),
    ("maximum", "max"),
    ("minimum", "min"),
)

_FILLER_PREFIXES: tuple[str, ...] = (
    "hey quick thing -- ",
    "uh basically, ",
    "pls help w/ this: ",
    "ok so like, ",
    "heads up, need u to ",
)

_FILLER_SUFFIXES: tuple[str, ...] = (
    " ... thx!!",
    " (need this asap pls)",
    " -- lmk what rows come back",
    " btw show all final tables too",
    " & dont skip the empty ones",
)

_FILLER_INFIXES: tuple[str, ...] = (
    ", like,",
    ", basically,",
    ", uh,",
    ", u know,",
)

_UNIT_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("$100", "100.00 USD"),
    ("$50", "fifty bucks ($50.00)"),
    ("$1,000", "1k USD"),
    ("$500", "500 dollars"),
    ("10%", "10pct (0.10)"),
    ("15%", "15 pct"),
    ("20%", "twenty percent (20%)"),
    ("30 days", "1 month (~30d)"),
    ("7 days", "1 wk (7d)"),
)

_AMBIGUOUS_HINTS: tuple[str, ...] = (
    " (use sensible defaults for ties/nulls & state your assumptions)",
    " (for 'top' or 'recent', pick deterministic tie-breakers and explain)",
    " (if anything is unmatched or empty, still include it in the breakdown)",
    " (handle edge cases like NULLs/ties cleanly & list every assumption)",
)


def _apply_abbreviations(text: str, rng: random.Random) -> str:
    result = text
    candidates = list(_ABBREVIATION_MAP)
    rng.shuffle(candidates)
    applied = 0
    for word, abbr in candidates:
        pattern = re.compile(rf"\b{re.escape(word)}\b", flags=re.IGNORECASE)
        if pattern.search(result):
            result = pattern.sub(abbr, result, count=1)
            applied += 1
            if applied >= _MAX_ABBR_REPLACEMENTS:
                break
    if applied == 0:
        result = f"{result} (tbl/fk check)"
    return result


def _apply_typos(text: str, rng: random.Random) -> str:
    words = text.split(" ")
    eligible_indices = [
        idx
        for idx, w in enumerate(words)
        if len(w) >= _MIN_TYPO_WORD_LEN and w.isalpha() and w.islower() and "_" not in w
    ]
    if not eligible_indices:
        return text + " plese"
    chosen_count = min(_MIN_SPLIT_PARTS, len(eligible_indices))
    chosen = rng.sample(eligible_indices, k=chosen_count)
    for idx in chosen:
        w = words[idx]
        pos = rng.randint(1, len(w) - 2)
        words[idx] = w[:pos] + w[pos + 1] + w[pos] + w[pos + 2 :]
    return " ".join(words)


def _apply_casing(text: str, rng: random.Random) -> str:
    mode = rng.choice(["lower_start", "emphasis_caps", "mixed_clauses"])
    if mode == "lower_start":
        return text[:1].lower() + text[1:]
    if mode == "emphasis_caps":
        emphasis_targets = {
            "all",
            "never",
            "must",
            "every",
            "delete",
            "update",
            "empty",
            "null",
        }
        words = text.split(" ")
        for idx, word in enumerate(words):
            if word.lower() in emphasis_targets:
                words[idx] = word.upper()
        if words == text.split(" "):
            words[0] = words[0].upper()
        return " ".join(words)
    parts = text.split(". ")
    if len(parts) > 1:
        parts[0] = parts[0].lower()
        return ". ".join(parts)
    return text.lower()


def _apply_filler_words(text: str, rng: random.Random) -> str:
    prefix = rng.choice(_FILLER_PREFIXES)
    suffix = rng.choice(_FILLER_SUFFIXES)
    infix = rng.choice(_FILLER_INFIXES)
    clauses = text.split(", ")
    if len(clauses) >= _MIN_SPLIT_PARTS:
        insert_at = rng.randint(0, len(clauses) - 2)
        clauses[insert_at] = clauses[insert_at] + infix
        body = ", ".join(clauses)
    else:
        body = text
    return f"{prefix}{body}{suffix}"


def _apply_clause_reordering(text: str, rng: random.Random) -> str:
    sentences = [s.strip() for s in text.split(".") if s.strip()]
    if len(sentences) >= _MIN_SPLIT_PARTS:
        if rng.random() < _REORDER_COIN_FLIP:
            reordered = [*sentences[1:], f"Also starting context: {sentences[0]}"]
        else:
            reordered = [sentences[-1], *sentences[:-1]]
        return ". ".join(reordered) + "."
    parts = [p.strip() for p in text.split(";") if p.strip()]
    if len(parts) >= _MIN_SPLIT_PARTS:
        return "; ".join(reversed(parts))
    return f"Before anything else, keep all constraints intact — {text}"


def _apply_unit_mixing(text: str, rng: random.Random) -> str:
    result = text
    candidates = list(_UNIT_REPLACEMENTS)
    rng.shuffle(candidates)
    for src, dst in candidates:
        if src in result:
            return result.replace(src, dst, 1)
    unit_tag = rng.choice(["[amounts in USD / $0.00 scale]", "[ thresholds: 1k = 1000 ]"])
    return f"{result} {unit_tag}"


def _apply_ambiguous_phrasing(text: str, rng: random.Random) -> str:
    hint = rng.choice(_AMBIGUOUS_HINTS)
    return f"{text}{hint}"


def apply_noise(
    canonical_prompt: str,
    operators: list[NoiseOperator],
    seed: int,
) -> str:
    """Apply a deterministic sequence of noise operators to `canonical_prompt` using `seed`."""
    if not operators:
        msg = "At least one NoiseOperator must be provided"
        raise ValueError(msg)
    rng = random.Random(seed)  # noqa: S311
    current = canonical_prompt.strip()
    for op in operators:
        if op == NoiseOperator.ABBREVIATIONS:
            current = _apply_abbreviations(current, rng)
        elif op == NoiseOperator.TYPO:
            current = _apply_typos(current, rng)
        elif op == NoiseOperator.CASING:
            current = _apply_casing(current, rng)
        elif op == NoiseOperator.FILLER_WORDS:
            current = _apply_filler_words(current, rng)
        elif op == NoiseOperator.CLAUSE_REORDERING:
            current = _apply_clause_reordering(current, rng)
        elif op == NoiseOperator.UNIT_MIXING:
            current = _apply_unit_mixing(current, rng)
        elif op == NoiseOperator.AMBIGUOUS_PHRASING:
            current = _apply_ambiguous_phrasing(current, rng)
    return current


def generate_noisy_variant(
    variant_id: str,
    canonical_prompt: str,
    commitments: CommitmentManifest,
    operators: list[NoiseOperator],
    seed: int,
) -> PromptVariant:
    """Create a validated `PromptVariant` with deterministic seeded noise and commitment hash."""
    noisy_text = apply_noise(canonical_prompt, operators=operators, seed=seed)
    return PromptVariant(
        variant_id=variant_id,
        seed=seed,
        operators=operators,
        prompt_text=noisy_text,
        semantic_equivalence_hash=commitments.commitment_digest(),
    )


def load_benchmark_corpus(corpus_dir: Path) -> list[BenchmarkCase]:
    """Load and validate all versioned benchmark cases from `corpus_dir` sorted by `case_id`."""
    if not corpus_dir.exists():
        msg = f"Benchmark corpus directory does not exist: {corpus_dir}"
        raise FileNotFoundError(msg)
    cases: list[BenchmarkCase] = []
    for path in sorted(corpus_dir.glob("BM-*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        cases.append(BenchmarkCase.model_validate(raw))
    return sorted(cases, key=lambda c: c.case_id)


def validate_corpus_summary(cases: list[BenchmarkCase]) -> dict[str, Any]:
    """Validate corpus-level invariants (D-45, D-96, D-148) and return summary statistics."""
    if len(cases) < _MIN_CORPUS_CASES:
        msg = f"Benchmark corpus requires >= 40 cases (D-96), found {len(cases)}"
        raise ValueError(msg)

    case_ids = [c.case_id for c in cases]
    if len(case_ids) != len(set(case_ids)):
        msg = "Duplicate case_id found in benchmark corpus"
        raise ValueError(msg)

    families_present = {c.family for c in cases}
    if len(families_present) < _MIN_CORPUS_FAMILIES:
        msg = (
            "Benchmark corpus requires >= 10 scenario families (D-96), "
            f"found {len(families_present)}"
        )
        raise ValueError(msg)

    missing_programmable = PROGRAMMABLE_FAMILIES - families_present
    if missing_programmable:
        msg = (
            "Benchmark corpus is missing required D-148 programmable families: "
            f"{missing_programmable}"
        )
        raise ValueError(msg)

    flagship_cases = [c for c in cases if c.is_flagship]
    if not flagship_cases:
        msg = "Benchmark corpus must include at least one flagship scenario case (Packet 8.1)"
        raise ValueError(msg)

    operators_used: set[NoiseOperator] = set()
    for case in cases:
        for variant in case.variants:
            operators_used.update(variant.operators)

    if len(operators_used) < len(NoiseOperator):
        missing_ops = set(NoiseOperator) - operators_used
        msg = f"Benchmark corpus does not cover all NoiseOperators; missing: {missing_ops}"
        raise ValueError(msg)

    family_counts = {fam.value: sum(1 for c in cases if c.family == fam) for fam in ScenarioFamily}
    return {
        "total_cases": len(cases),
        "total_families": len(families_present),
        "programmable_families": sorted(f.value for f in PROGRAMMABLE_FAMILIES),
        "flagship_case_ids": [c.case_id for c in flagship_cases],
        "family_counts": family_counts,
        "operators_covered": sorted(op.value for op in operators_used),
        "total_variants": sum(len(c.variants) for c in cases),
    }
