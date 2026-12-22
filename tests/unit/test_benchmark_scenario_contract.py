"""Unit and property tests for Packet 8.1: Benchmark scenario contract and 40+ case corpus."""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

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

CASES_DIR = Path(__file__).resolve().parent.parent / "benchmark" / "cases"


def test_corpus_loads_40_plus_cases_across_10_families() -> None:
    """Verify corpus contains >= 40 cases across >= 10 families including D-148 families."""
    cases = load_benchmark_corpus(CASES_DIR)
    assert len(cases) >= 40
    summary = validate_corpus_summary(cases)
    assert summary["total_cases"] == len(cases)
    assert summary["total_cases"] >= 40
    assert summary["total_families"] >= 10
    assert set(summary["programmable_families"]) == {
        ScenarioFamily.PROGRAMMABLE_AUDIT_TRIGGER.value,
        ScenarioFamily.PROGRAMMABLE_CURSOR_WRITE_SET.value,
        ScenarioFamily.PROGRAMMABLE_WINDOW_RECURSIVE_CTE.value,
    }
    assert "BM-001" in summary["flagship_case_ids"]
    assert len(summary["operators_covered"]) == len(NoiseOperator)


def test_flagship_scenario_has_equivalent_noisy_variants_and_commitments() -> None:
    """Verify flagship scenario BM-001 has noisy variants sharing commitment digest."""
    cases = load_benchmark_corpus(CASES_DIR)
    flagship = next(c for c in cases if c.case_id == "BM-001")
    assert flagship.is_flagship is True
    assert len(flagship.variants) >= 2
    expected_digest = flagship.commitments.commitment_digest()
    seen_texts: set[str] = {flagship.canonical_prompt}
    for variant in flagship.variants:
        assert variant.semantic_equivalence_hash == expected_digest
        assert variant.prompt_text not in seen_texts
        seen_texts.add(variant.prompt_text)
    assert flagship.commitments.requires_stale_refresh is True
    assert flagship.commitments.requires_approval is True
    assert "archived_orders" in flagship.commitments.required_tables


def test_programmable_families_include_trigger_cursor_and_window_cte() -> None:
    """Verify all three D-148 programmable scenario families and undeclared-write rollback case."""
    cases = load_benchmark_corpus(CASES_DIR)
    by_family: dict[ScenarioFamily, list[BenchmarkCase]] = {
        fam: [] for fam in PROGRAMMABLE_FAMILIES
    }
    for case in cases:
        if case.family in by_family:
            by_family[case.family].append(case)

    for fam, fam_cases in by_family.items():
        assert len(fam_cases) >= 4, f"Expected >= 4 cases for programmable family {fam}"

    undeclared_cases = [
        c
        for c in by_family[ScenarioFamily.PROGRAMMABLE_CURSOR_WRITE_SET]
        if c.commitments.undeclared_write_target is not None
    ]
    assert len(undeclared_cases) >= 1
    bm037 = undeclared_cases[0]
    assert bm037.commitments.declared_write_set == ["customer_spend_summary"]
    assert bm037.commitments.undeclared_write_target == "products"


def test_each_noise_operator_perturbs_prompt_deterministically() -> None:
    """Verify every NoiseOperator deterministically transforms prompt text."""
    base = (
        "Inspect customers and orders tables with foreign key checks; "
        "update order 103 quantity and $100 discount by 10%. "
        "Recompute aggregate summary table."
    )
    for op in NoiseOperator:
        out1 = apply_noise(base, [op], seed=42)
        out2 = apply_noise(base, [op], seed=42)
        assert out1 == out2
        assert out1 != base, f"Operator {op} did not perturb base prompt"


def test_invalid_variant_hash_rejected() -> None:
    """Verify BenchmarkCase rejects a variant whose hash does not match commitments."""
    commitments = CommitmentManifest(
        required_tables=["customers"],
        required_step_kinds=["read"],
        expected_reads=["customers"],
        expected_writes=[],
        expected_risk_classes=["safe"],
        expected_assumptions=["All customers returned"],
        oracle_id="oracle_test",
    )
    bad_variant = PromptVariant(
        variant_id="v_bad",
        seed=1,
        operators=[NoiseOperator.TYPO],
        prompt_text="Select all custs from customers tbl plese.",
        semantic_equivalence_hash="0" * 64,
    )
    v_good = generate_noisy_variant(
        "v_good",
        "Select all customers from customers table please.",
        commitments,
        [NoiseOperator.ABBREVIATIONS],
        seed=2,
    )
    with pytest.raises(ValueError, match="semantic_equivalence_hash"):
        BenchmarkCase(
            case_id="BM-999",
            family=ScenarioFamily.RELATIONAL_GAPS_OUTER_JOINS,
            title="Invalid Hash Test",
            engines=["sqlite"],
            canonical_prompt="Select all customers from customers table please.",
            variants=[v_good, bad_variant],
            commitments=commitments,
            golden_steps=[
                GoldenStepSpec(
                    step_id="s1",
                    description="Read customers",
                    kind="read",
                    sql_sqlite="SELECT * FROM customers;",
                )
            ],
        )


@given(
    seed=st.integers(min_value=0, max_value=100_000),
    ops=st.lists(st.sampled_from(list(NoiseOperator)), min_size=1, max_size=5, unique=True),
)
@settings(max_examples=50)
def test_property_seeded_noise_is_pure_and_preserves_commitment_digest(
    seed: int, ops: list[NoiseOperator]
) -> None:
    """Property: seeded noise generation is pure (deterministic) and preserves commitment digest."""
    canonical = (
        "Query customers and orders tables with $50 threshold. "
        "Update customer spend aggregate and recalculate 10% discount."
    )
    commitments = CommitmentManifest(
        required_tables=["customers", "orders"],
        required_step_kinds=["read"],
        expected_reads=["customers", "orders"],
        expected_writes=[],
        expected_risk_classes=["safe"],
        expected_assumptions=["Default sorting by customer_id"],
        oracle_id="oracle_prop",
    )
    v1 = generate_noisy_variant("v1", canonical, commitments, ops, seed)
    v2 = generate_noisy_variant("v1", canonical, commitments, ops, seed)
    assert v1.prompt_text == v2.prompt_text
    assert v1.semantic_equivalence_hash == commitments.commitment_digest()
    assert v1.prompt_text != canonical
