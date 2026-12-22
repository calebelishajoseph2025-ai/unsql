"""Canonical domain contracts and Pydantic v2 data models (D-10, PROMPT.md §5).

All models are frozen, strict, forbid extra fields, and validate schema major versions.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAJOR_MINOR_PARTS_LEN = 2


class ContractModel(BaseModel):
    """Base class for all versioned domain contract models."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        strict=True,
    )

    schema_version: str = Field(default="1.0")

    @field_validator("schema_version")
    @classmethod
    def validate_schema_major_version(cls, v: str) -> str:
        parts = v.split(".")
        if len(parts) != MAJOR_MINOR_PARTS_LEN or parts[0] != "1" or not parts[1].isdigit():
            raise ValueError(f"Unsupported schema major version: {v!r}; expected '1.x'")
        return v


# --- ConnectionContext ---

EngineType = Literal[
    "sqlite",
    "postgres",
    "mysql",
    "mariadb",
    "oracle",
    "mssql",
    "db2",
    "clickhouse",
    "duckdb",
    "access",
    "snowflake",
]

SECRET_REF_PATTERN = re.compile(r"^(env:[A-Z0-9_]+|keyring:[a-zA-Z0-9_/-]+)$")


class ConnectionCapabilities(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    transactional_ddl: bool
    savepoints: bool
    cancellation: bool
    preview_rollback_safe: bool
    write_observation: bool


class ConnectionContext(ContractModel):
    """Identity, capabilities, and secret references for a database connection."""

    connection_id: str = Field(pattern=r"^con_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    engine: EngineType
    server_version: str
    database_name: str
    schema_name: str
    role_name: str
    read_only: bool
    policy_set_id: str
    capabilities: ConnectionCapabilities
    secret_references: dict[str, str]

    @field_validator("secret_references")
    @classmethod
    def validate_secret_refs(cls, refs: dict[str, str]) -> dict[str, str]:
        for k, v in refs.items():
            if not SECRET_REF_PATTERN.match(v):
                raise ValueError(
                    f"Invalid secret reference format for '{k}': {v!r}. "
                    "Must match '^(env:[A-Z0-9_]+|keyring:[a-zA-Z0-9_/-]+)$'"
                )
        return refs


# --- SchemaSnapshot ---


class TableColumn(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    name: str
    data_type: str
    nullable: bool
    default_value: str | None = None
    sensitive: bool


class TableConstraint(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    name: str
    type: Literal["primary_key", "unique", "foreign_key", "check"]
    columns: list[str]
    referenced_table: str | None = None
    referenced_columns: list[str] | None = None
    on_delete: str | None = None
    on_update: str | None = None


class TableIndex(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    name: str
    columns: list[str]
    unique: bool
    partial: bool


class TableMetadata(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    name: str
    row_level_security: bool
    columns: list[TableColumn]
    constraints: list[TableConstraint]
    indexes: list[TableIndex]
    object_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


class ViewMetadata(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    name: str
    columns: list[TableColumn]
    object_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


class TriggerMetadata(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    name: str
    table_name: str
    timing: Literal["before", "after", "instead_of"]
    events: list[Literal["insert", "update", "delete"]]
    when_clause: str | None = None
    source_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    object_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


class RoutineMetadata(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    name: str
    kind: Literal["function", "procedure", "package"]
    language: str
    compile_status: Literal["valid", "invalid", "unknown"]
    volatility: Literal["immutable", "stable", "volatile"] | None = None
    security_definer: bool | None = None
    source_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    object_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


class SequenceMetadata(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    name: str
    schema_name: str = "public"
    data_type: str = "bigint"
    start_value: int = 1
    increment_by: int = 1
    min_value: int | None = None
    max_value: int | None = None
    object_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


class TypeMetadata(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    name: str
    schema_name: str = "public"
    kind: Literal["enum", "composite", "domain", "base"]
    base_type: str | None = None
    values: list[str] = Field(default_factory=list)
    object_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


class MaterializedViewMetadata(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    name: str
    schema_name: str = "public"
    columns: list[TableColumn] = Field(default_factory=list)
    populated: bool = True
    source_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    object_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


class SchemaSnapshot(ContractModel):
    """Complete captured schema metadata with stable cryptographic fingerprint."""

    connection_id: str = Field(pattern=r"^con_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    capture_time: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
    schema_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    tables: list[TableMetadata]
    views: list[ViewMetadata]
    triggers: list[TriggerMetadata]
    routines: list[RoutineMetadata]
    sequences: list[SequenceMetadata] = Field(default_factory=list)
    types: list[TypeMetadata] = Field(default_factory=list)
    materialized_views: list[MaterializedViewMetadata] = Field(default_factory=list)


# --- StatementProposal ---


class IntendedResource(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    name: str
    kind: str


class StatementProposal(ContractModel):
    """Model proposed SQL unit with separated parameters and intended resources."""

    step_id: str = Field(pattern=r"^stp_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    sql: str = Field(min_length=1)
    parameters: dict[str, Any]
    expected_kind: str
    intended_resources: list[IntendedResource]
    explanation: str
    expected_result_shape: dict[str, Any] | None = None


# --- AnalyzedStatement ---


class ResolvedTarget(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    name: str
    kind: str


RiskClass = Literal[
    "read",
    "bounded_write",
    "broad_write",
    "structural",
    "destructive_structural",
    "privileged",
    "programmable_definition",
    "programmable_execution",
    "unknown",
]


class AnalyzedStatement(ContractModel):
    """Deterministically analyzed SQL statement properties, targets, and risk class."""

    step_id: str = Field(pattern=r"^stp_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    parsed_kind: str
    statement_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    parameter_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    action_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    resolved_targets: list[ResolvedTarget]
    read_resources: list[str]
    write_resources: list[str]
    risk_class: RiskClass
    analysis_confidence: Literal["full", "outline", "opaque"]
    effect_observability: Literal["observed", "unobserved"]
    preview_rollback_safe: bool
    validation_findings: list[str]
    scope_evidence: dict[str, Any] | None = None
    language: str | None = None
    source_hash: str | None = None


# --- PolicyDecision ---


class PolicyDecision(ContractModel):
    """Deterministic policy resolution for an action proposal."""

    step_id: str = Field(pattern=r"^stp_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    effect: Literal["allow", "ask", "deny"]
    winning_rule_id: str
    competing_deny_rule_id: str | None = None
    reason: str
    required_approval_type: Literal["none", "simple", "typed_confirmation"]
    action_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    target_resources: list[str]
    decision_time: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")


# --- ExecutionResult ---


class VerificationResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    passed: bool
    details: str


class ExecutionResult(ContractModel):
    """Database-confirmed execution outcome, affected rows, and verification."""

    step_id: str = Field(pattern=r"^stp_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    status: Literal["ok", "error", "outcome_unknown"]
    rows_affected: int = Field(ge=0)
    columns: list[str]
    rows: list[dict[str, Any]]
    truncated: bool
    execution_time_ms: float = Field(ge=0.0)
    transaction_outcome: Literal["committed", "rolled_back", "non_transactional", "outcome_unknown"]
    cancellation_state: Literal[
        "not_cancelled", "cancel_requested", "driver_confirmed", "outcome_unknown"
    ]
    verification_result: VerificationResult
    error_code: str | None = None
    error_message: str | None = None


# --- Preview and Observation (D-122) ---


class TableDelta(BaseModel):
    """Observed row changes per table during preview run or transaction execution."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    table_name: str
    inserted: int = Field(default=0, ge=0)
    updated: int = Field(default=0, ge=0)
    deleted: int = Field(default=0, ge=0)
    inserts: int = Field(default=0, ge=0)
    updates: int = Field(default=0, ge=0)
    deletes: int = Field(default=0, ge=0)

    @property
    def total_changes(self) -> int:
        ins = max(self.inserted, self.inserts)
        upd = max(self.updated, self.updates)
        dels = max(self.deleted, self.deletes)
        return ins + upd + dels


class PreviewResult(BaseModel):
    """Result of rolled-back transaction preview run and write observation (D-122)."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    status: Literal["observed", "unobserved", "skipped", "failed", "outcome_unknown"]
    is_observed: bool = False
    table_deltas: list[TableDelta] = Field(default_factory=list)
    schema_fingerprint_before: str = ""
    schema_fingerprint_after: str = ""
    schema_changed: bool = False
    sequence_advances: list[str] = Field(default_factory=list)
    partition_mappings: dict[str, str] = Field(default_factory=dict)
    total_rows_affected: int = Field(default=0, ge=0)
    total_changes: int = 0
    rolled_back: bool = True
    error: str | None = None
    failure_reason: str | None = None
    notices: list[str] = Field(default_factory=list)
    execution_time_ms: float = Field(default=0.0, ge=0.0)
    duration_ms: float = Field(default=0.0, ge=0.0)

    @model_validator(mode="after")
    def _sync_preview_fields(self) -> PreviewResult:
        if self.status == "observed" and not self.is_observed:
            object.__setattr__(self, "is_observed", True)
        if self.duration_ms > 0 and self.execution_time_ms == 0.0:
            object.__setattr__(self, "execution_time_ms", self.duration_ms)
        elif self.execution_time_ms > 0 and self.duration_ms == 0.0:
            object.__setattr__(self, "duration_ms", self.execution_time_ms)
        if self.failure_reason and not self.error:
            object.__setattr__(self, "error", self.failure_reason)
        elif self.error and not self.failure_reason:
            object.__setattr__(self, "failure_reason", self.error)
        return self


# --- Plan ---


class PlanTarget(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    name: str
    kind: Literal["table", "view", "routine", "trigger", "type", "sequence", "index"]


class Postcondition(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    type: Literal[
        "row_exists",
        "row_absent",
        "row_count_equals",
        "column_value_equals",
        "table_exists",
        "table_absent",
        "column_exists",
        "index_exists",
        "object_absent",
        "result_shape",
    ]
    parameters: dict[str, Any]


class PlanStep(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    step_id: str = Field(pattern=r"^stp_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    category: RiskClass
    purpose: str
    targets: list[PlanTarget]
    preconditions: list[str]
    postconditions: list[Postcondition]
    dependencies: list[str] = Field(default_factory=list)
    consumes_prior_results: bool
    declared_write_set: list[str] | None = None
    language: str | None = None
    security_attribute: Literal["invoker", "definer", "authid_current_user"] | None = None
    preview: PreviewResult | None = None
    group_id: str | None = None
    group_label: str | None = None

    @model_validator(mode="after")
    def validate_programmable_language(self) -> PlanStep:
        if (
            self.category in {"programmable_definition", "programmable_execution"}
            and not self.language
        ):
            raise ValueError(
                f"PlanStep category '{self.category}' requires 'language' to be declared"
            )
        return self


class Plan(ContractModel):
    """Ordered dependency-aware multi-step execution plan."""

    plan_id: str = Field(pattern=r"^pln_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    schema_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    assumptions: list[str]
    atomicity: Literal["all_or_nothing", "per_step"]
    failure_policy: Literal["stop_on_first_error", "continue_on_error"]
    steps: list[PlanStep] = Field(min_length=1)


# --- AuditEvent ---


class Actor(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    kind: Literal["operator", "mcp", "system", "plugin", "subagent"]
    id: str


class AuditEvent(ContractModel):
    """Immutable audit log event with cryptographic chaining."""

    event_id: str = Field(pattern=r"^evt_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    correlation_id: str
    session_id: str = Field(pattern=r"^ses_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    turn_id: str | None = Field(default=None, pattern=r"^trn_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    plan_id: str | None = Field(default=None, pattern=r"^pln_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    step_id: str | None = Field(default=None, pattern=r"^stp_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    timestamp: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
    actor: Actor
    event_type: str
    payload: dict[str, Any]
    seq: int = Field(ge=0)
    prev_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    event_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


# --- TurnResult ---


class TurnResult(ContractModel):
    """Aggregate result of an entire user turn across all plan steps."""

    turn_id: str = Field(pattern=r"^trn_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    session_id: str = Field(pattern=r"^ses_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    summary: str
    plan_id: str | None = Field(default=None, pattern=r"^pln_[0-9A-HJ-KM-NP-TV-Z]{26}$")
    outcome: Literal["Success", "Partial", "Failed", "Cancelled", "Unknown"]
    step_results: list[dict[str, Any]]
    duration_ms: float = Field(ge=0.0)
