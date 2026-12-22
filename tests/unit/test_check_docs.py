"""Unit tests for scripts/check_docs.py (D-147, Packet 0.8)."""

from __future__ import annotations

from pathlib import Path

from scripts.check_docs import (
    load,
    main,
    parse_ints,
    roadmap_table,
    run_checks,
    self_test,
    split_sections,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def test_load_repo_documents() -> None:
    docs = load(REPO_ROOT)
    assert docs is not None
    assert "readme" in docs
    assert "prompt" in docs
    assert "roadmap" in docs
    assert "agent" in docs
    assert "decisions" in docs
    assert "notify" in docs


def test_parse_ints() -> None:
    assert parse_ints("Phases 0, 1, 2 to 7") == [0, 1, 2, 7]
    assert parse_ints("No numbers here") == []


def test_roadmap_table_parsing() -> None:
    docs = load(REPO_ROOT)
    assert docs is not None
    table = roadmap_table(docs["roadmap"])
    assert 0 in table
    deps, status = table[0]
    assert deps == []
    assert status in {"Not started", "In progress", "Complete"}
    # Phase 1 depends on 0
    assert table[1][0] == [0]
    # Must have all 25 phases (0 through 24)
    assert len(table) == 25


def test_split_sections() -> None:
    docs = load(REPO_ROOT)
    assert docs is not None
    sections = split_sections(docs["roadmap"])
    assert 0 in sections
    assert "### Work packets" in sections[0]
    assert 24 in sections


def test_run_checks_passes_on_current_docs() -> None:
    docs = load(REPO_ROOT)
    assert docs is not None
    errors = run_checks(docs, REPO_ROOT)
    assert errors == []


def test_self_test_negative_controls() -> None:
    docs = load(REPO_ROOT)
    assert docs is not None
    result = self_test(docs, REPO_ROOT)
    assert result == 0


def test_main_cli_self_test() -> None:
    exit_code = main(["--root", str(REPO_ROOT), "--self-test"])
    assert exit_code == 0


def test_main_cli_standard_check() -> None:
    exit_code = main(["--root", str(REPO_ROOT)])
    assert exit_code == 0
