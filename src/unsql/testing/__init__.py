"""Deterministic test doubles, fake adapters, and harness primitives (Rank 8)."""

from __future__ import annotations

from unsql.testing.benchmark import (
    PROGRAMMABLE_FAMILIES,
    BenchmarkCase,
    CommitmentManifest,
    GoldenStepSpec,
    NoiseOperator,
    PromptVariant,
    ScenarioFamily,
    apply_noise,
    generate_noisy_variant,
    load_benchmark_corpus,
    validate_corpus_summary,
)
from unsql.testing.doubles import (
    Clock,
    FakeApprovalBroker,
    FakeClarificationBroker,
    FakeEngineAdapter,
    FrozenClock,
    IdSource,
    MemoryAuditStore,
    RecordingEventBus,
    ScriptedProvider,
    SequentialIdSource,
)

__all__ = [
    "PROGRAMMABLE_FAMILIES",
    "BenchmarkCase",
    "Clock",
    "CommitmentManifest",
    "FakeApprovalBroker",
    "FakeClarificationBroker",
    "FakeEngineAdapter",
    "FrozenClock",
    "GoldenStepSpec",
    "IdSource",
    "MemoryAuditStore",
    "NoiseOperator",
    "PromptVariant",
    "RecordingEventBus",
    "ScenarioFamily",
    "ScriptedProvider",
    "SequentialIdSource",
    "apply_noise",
    "generate_noisy_variant",
    "load_benchmark_corpus",
    "validate_corpus_summary",
]
