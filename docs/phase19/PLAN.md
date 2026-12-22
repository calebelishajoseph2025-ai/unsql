# Phase 19 Plan — Workflow Parity: Plan Files, Undo, Reports, Sessions, Managed Policy

## Goal
Give UNSQL the review, rewind, and report workflow that makes coding agents trustworthy, rebuilt for databases on top of the Phase 3 safety gateway (`D-115`, `D-116`, `D-135`–`D-143`, `INV-02`, `INV-04`, `INV-07`, `INV-15`, `INV-17`).

## Architecture & Layering
- Package `src/unsql/workflow/` at Rank 6 (`tests/contract/test_import_boundaries.py`), importing only from Rank 0–5 (`domain`, `events`, `config`, `engines`, `sql`, `providers`, `policy`, `planning`, `runtime`).
- CLI entry point `src/unsql/cli.py` at top level (`unsql = "unsql.cli:main"` in `pyproject.toml`), delegating to `unsql.workflow` and `unsql.runtime`.

## Work Packets (Dependency Order)

1. **Packet 19.7 — Managed policy file (`D-140`):**
   - Implement `src/unsql/policy/managed.py` (Rank 3) for loading and validating the system-wide restrict-only `policy.toml` (`%PROGRAMDATA%\unsql\policy.toml` on Windows, `/etc/unsql/policy.toml` on Linux, `/Library/Application Support/unsql/policy.toml` on macOS).
   - Enforce restrict-only rules (`deny`, `ask`, `min_mode` floor); reject `allow` rules and unknown keys; fail closed into `read-only` mode on parse/validation errors; enforce precedence directly below hard invariants so no user, project, or session layer can loosen it.
2. **Packet 19.1 — Plan and build modes (`D-115`):**
   - Implement `src/unsql/workflow/modes.py` and `src/unsql/cli.py` providing `WorkflowMode` (`plan` vs `build`), `TwoAxisStatus` (`access` + `enforced_by`, `approvals`), `/mode plan|build`, and `unsql run` (defaulting to `read-only` / `plan` mode unless `--mode build` is passed, and still requiring approvals).
   - Add automated scan test verifying no bypass, yolo, auto-approve, or skip-permissions flag, config key, or env var exists anywhere.
3. **Packet 19.2 — Plan files (`D-137`):**
   - Implement `src/unsql/workflow/plan_files.py` rendering deterministic `<user data dir>/plans/<plan_id>.md` and `.json` files (steps, dependencies, targets, assumptions, schema fingerprint) and validating schema fingerprint on approval in `build` mode (triggering step regeneration on schema drift while still requiring per-statement policy and approval).
4. **Packet 19.3 — Undo journal (`D-135`, `INV-17`):**
   - Implement `src/unsql/workflow/undo.py` capturing bounded pre-images and post-images (<= 100 rows) inside the transaction at `<user data dir>/undo/<session_id>/<step_id>.json` with owner-only permissions, sensitive-column exclusion (`D-32`), approval-card undo availability disclosure, post-image drift refusal, `/undo [step_id]` compensating plan generation that re-enters the full gateway with zero inherited approval (`INV-17`), and 7-day retention purge with audit logging.
5. **Packet 19.4 — Safety-net export (`D-136`):**
   - Implement `src/unsql/workflow/safety_net.py` offering pre-mutation CSV export before `DROP TABLE`, `TRUNCATE`, or broad `DELETE`/`UPDATE` on tables <= 100,000 rows through the Phase 9 exporter and path policy (`D-99`), plus `[safety_net] always = true` support for tables <= 10,000 rows.
6. **Packet 19.5 — Turn reports (`D-138`):**
   - Implement `src/unsql/workflow/reports.py` deterministically rendering `<user data dir>/reports/<turn_id>.md` purely from recorded `AuditEvent` chains (request, plan, statements, policy decisions, approvals, observed effects, verification results, undo availability, and skipped/failed steps).
7. **Packet 19.6 — Sessions (`D-139`):**
   - Implement `src/unsql/workflow/sessions.py` and CLI subcommands `unsql sessions` and `unsql sessions show <id>` to list audit sessions and replay transcripts read-only from the audit log without resuming execution.
8. **Packet 19.8 — `UNSQL.md` and `/init` (`D-116`):**
   - Implement `src/unsql/workflow/unsql_md.py` loading `<user config dir>/UNSQL.md` and hash-trusted `<project dir>/UNSQL.md` (`<= 8 KiB` each), wrapping content as untrusted data (`D-87`), and generating deterministic `/init` drafts from live `SchemaSnapshot` without model calls.
9. **Packet 19.9 — Exclusions and usage (`D-142`, `D-143`):**
   - Implement `src/unsql/workflow/privacy_usage.py` enforcing user-global `[privacy] exclude_objects` across schema context, result sets, error text, and model-proposed SQL (denying with `excluded_object` unless user-typed), plus provider-reported token usage and optional user-configured model price display (`D-143`).
10. **Packet 19.10 — Adversarial tests (`tests/adversarial/test_workflow_adversarial.py`):**
    - Prove undo cannot bypass approval (`INV-17` negative test), undo refuses when target rows changed, journal files never reach a model, managed policy cannot be loosened, invalid managed policy starts `ReadOnly`, excluded objects never reach a provider, and `plan` mode cannot mutate.
