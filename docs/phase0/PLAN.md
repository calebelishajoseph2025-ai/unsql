# Phase 0 Plan — Decisions Lock and Specification Baseline

Dependency order: 0.1 -> 0.2 -> 0.3 -> 0.4 -> 0.5 -> 0.6 -> 0.7 -> 0.8 -> 0.9

---

## Packet 0.1 — Repository Baseline & Toolchain

- **Objective:** Establish the repository baseline, packaging setup, toolchain configuration, git attributes, initial changelog, and verify the startup desktop notification.
- **In scope:** `.gitattributes`, `.gitignore` verification per D-05, `LICENSE` (MIT), empty `CHANGELOG.md` with `## [Unreleased]`, `pyproject.toml` declaring package metadata, dependencies, extras, and tool configurations (ruff, mypy, pytest) per D-01..D-04, D-54, D-57, D-150; generation of `uv.lock`; tests for `scripts/notify.py` mocking subprocess execution; raw output of the startup notification recorded as evidence.
- **Out of scope:** Product source code (`src/unsql`), engine adapters.
- **Contracts touched:** Repository root config files, `scripts/notify.py`.
- **Security invariants:** INV-10 (audit/redaction), INV-15 (no secrets in logs/notifications).
- **Acceptance tests:** `tests/unit/test_notify.py` passing, `git ls-files --eol` confirming LF line endings, `git check-attr -a --all` confirming text/binary rules, `uv lock` resolution.
- **Failure/negative tests:** `test_notify.py` negative tests (bad level, subprocess failure fallback to bell and log).
- **Commands to run:** `uv lock`, `uv run pytest tests/unit/test_notify.py`, `git ls-files --eol`.
- **Evidence to record:** `docs/evidence/phase-00/artifacts/0.1-startup-notify.txt`, `0.1-git-eol.txt`, `0.1-git-attrs.txt`, `0.1-pytest.txt`.

---

## Packet 0.2 — Scope Baseline

- **Objective:** Explicitly map every capability in `PROMPT.md` §3 to exactly one owning phase in the roadmap per D-59 and D-152.
- **In scope:** `docs/phase0/scope-baseline.md` mapping all first-release and expansion capabilities to a single owning phase.
- **Out of scope:** Capability implementation.
- **Contracts touched:** Scope baseline documentation.
- **Security invariants:** INV-01..INV-17 scope boundary.
- **Acceptance tests:** Validated against `PROMPT.md` §3.1 and §3.2 and `ROADMAP.md` table.
- **Failure/negative tests:** Verification script check that every capability has exactly one owner and no orphan capabilities exist.
- **Commands to run:** `python scripts/check_docs.py`.
- **Evidence to record:** `docs/evidence/phase-00/artifacts/0.2-scope-baseline.txt`.

---

## Packet 0.3 — Threat Model

- **Objective:** Author comprehensive threat model covering all trust boundaries per D-62.
- **In scope:** `docs/phase0/threat-model.md` structured with tables per boundary: asset, actor, attack path, mitigation, enforcing component, planned test ID. Boundaries: model output, database content, files, providers, TUI, MCP server, MCP client, hooks, plugins, config files, audit directory.
- **Out of scope:** Threat mitigations implementation.
- **Contracts touched:** Threat model documentation.
- **Security invariants:** INV-01 through INV-17.
- **Acceptance tests:** Review against D-62 requirements.
- **Failure/negative tests:** Completeness check for all trust boundaries and threat vectors.
- **Commands to run:** `python scripts/check_docs.py`.
- **Evidence to record:** `docs/evidence/phase-00/artifacts/0.3-threat-model.txt`.

---

## Packet 0.4 — Decision Verification

- **Objective:** Verify every `Verify` item in `docs/DECISIONS.md` on the real environment per D-20, D-22, D-42, D-44, D-111, D-145.
- **In scope:** Running verification experiments on installed wheels (`sqlglot`, `pydantic`, `httpx`, `textual`, `psycopg`, `openpyxl`, `hypothesis`, `mcp`, `tomli-w`), checking licenses in installed `.dist-info/licenses/`, testing SQLite `complete_statement`, savepoints, `Connection.interrupt()`, verifying Windows atomic replacement / notifications, updating `docs/DECISIONS.md` status to Verified / Revised / Locked, recording raw outputs.
- **Out of scope:** Real server-engine verifications (PostgreSQL deferred to Phase 7, Oracle to Phase 18 per D-131/D-163).
- **Contracts touched:** `docs/DECISIONS.md`.
- **Security invariants:** INV-04 (fail closed), INV-09 (explicit capabilities).
- **Acceptance tests:** Verification script outputs showing green results for local capabilities, documented fallbacks for any deviation.
- **Failure/negative tests:** Negative assertions in verification experiments (e.g. unparseable SQL rejected, invalid options caught).
- **Commands to run:** `uv run python docs/phase0/verify_decisions.py`.
- **Evidence to record:** `docs/evidence/phase-00/artifacts/0.4-verify-decisions.txt`, updated `docs/DECISIONS.md`.

---

## Packet 0.5 — Contract Catalog & State Machine

- **Objective:** Formalize `PROMPT.md` §5 domain contracts and §6 state machine into draft 2020-12 JSON Schemas, state machine transition table, valid/invalid examples, and a validator script per D-60.
- **In scope:** `docs/phase0/contracts/*.json`, `state-machine.json`, valid/invalid examples, `scripts/validate_contracts.py` with self-test / negative controls.
- **Out of scope:** Pydantic models (Phase 1).
- **Contracts touched:** JSON Schemas for ConnectionContext, SchemaSnapshot, Plan, StatementProposal, AnalyzedStatement, PolicyDecision, ExecutionResult, TurnResult, AuditEvent, StateMachine.
- **Security invariants:** INV-01, INV-02, INV-04, INV-10, INV-16, INV-17.
- **Acceptance tests:** `uv run python scripts/validate_contracts.py` passing on all valid examples.
- **Failure/negative tests:** Validator rejecting at least 3 invalid examples per contract, negative control proving deliberate mutation fails.
- **Commands to run:** `uv run python scripts/validate_contracts.py --self-test`.
- **Evidence to record:** `docs/evidence/phase-00/artifacts/0.5-contract-validation.txt`.

---

## Packet 0.6 — Test and Evidence Plan

- **Objective:** Document test methodology, deterministic CI, live test isolation, markers, evidence retention, defect severity policy per `ROADMAP.md` 0.6.
- **In scope:** `docs/phase0/test-and-evidence-plan.md`.
- **Out of scope:** Writing test suites for future phases.
- **Contracts touched:** Test plan documentation.
- **Security invariants:** INV-01..INV-17 verification gates.
- **Acceptance tests:** Review against D-03, D-55, D-56, D-164, D-166, D-167.
- **Failure/negative tests:** Traceability check against exit criteria.
- **Commands to run:** `python scripts/check_docs.py`.
- **Evidence to record:** `docs/evidence/phase-00/artifacts/0.6-test-plan.txt`.

---

## Packet 0.7 — Invariant Traceability Matrix

- **Objective:** Map all 17 invariants from `PROMPT.md` §2 to owning phases and negative tests per D-61 and D-146; build `scripts/traceability.py`.
- **In scope:** `docs/phase0/traceability-matrix.md`, `scripts/traceability.py` scanning for `@pytest.mark.invariant(id, kind)`.
- **Out of scope:** Test implementations for later phases.
- **Contracts touched:** Traceability matrix and script.
- **Security invariants:** INV-01 through INV-17.
- **Acceptance tests:** `uv run python scripts/traceability.py` successfully parses `PROMPT.md` and generates matrix report.
- **Failure/negative tests:** Negative control proving missing invariant or unmapped invariant fails the checker.
- **Commands to run:** `uv run python scripts/traceability.py`.
- **Evidence to record:** `docs/evidence/phase-00/artifacts/0.7-traceability.txt`.

---

## Packet 0.8 — Documentation Checker & Negative Controls

- **Objective:** Finalize and verify `scripts/check_docs.py` (D-147) with comprehensive unit tests and self-test mode.
- **In scope:** `tests/unit/test_check_docs.py`, running `scripts/check_docs.py --self-test`.
- **Out of scope:** Modifying core contract documents unnecessarily.
- **Contracts touched:** `scripts/check_docs.py`.
- **Security invariants:** Integrity of contract documents and run order.
- **Acceptance tests:** `uv run pytest tests/unit/test_check_docs.py`, `uv run python scripts/check_docs.py`.
- **Failure/negative tests:** `--self-test` proving every check in `check_docs.py` fails on broken inputs.
- **Commands to run:** `uv run python scripts/check_docs.py --self-test`, `uv run pytest tests/unit/test_check_docs.py`.
- **Evidence to record:** `docs/evidence/phase-00/artifacts/0.8-check-docs.txt`.

---

## Packet 0.9 — Run-Mode Check & Continuous Mode Verification

- **Objective:** Audit all contract documents to confirm continuous run mode per D-162 and ensure no obsolete stop-and-wait wording remains.
- **In scope:** Textual audit of `docs/DECISIONS.md`, `README.md`, `ROADMAP.md`, `AGENT-PROMPT.md`; verify no stale `wait for "continue"` instructions; re-verify `scripts/check_docs.py`.
- **Out of scope:** Modifying semantic invariants.
- **Contracts touched:** `docs/DECISIONS.md`, `ROADMAP.md`.
- **Security invariants:** Continuous autonomous run discipline without authorization bypass.
- **Acceptance tests:** Grep / regex audit across all repo docs showing zero stale stop phrases.
- **Failure/negative tests:** Grep pattern negative control.
- **Commands to run:** `python scripts/check_docs.py`, text search command.
- **Evidence to record:** `docs/evidence/phase-00/artifacts/0.9-run-mode.txt`.
