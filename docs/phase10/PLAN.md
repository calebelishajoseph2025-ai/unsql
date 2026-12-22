# Phase 10 — Production Terminal UI: Plan

Work packets in dependency order (safety-critical protocol and core boundaries first).
Run order: 10.1 -> 10.2 -> 10.3 -> 10.4 -> 10.5 -> 10.6 -> 10.7 -> 10.8 -> 10.9 -> 10.10 -> 10.11 -> 10.13 -> 10.12.

---

### Packet 10.1 — Teardown of the Textual client and decision check

Objective:
Remove Textual dependency and legacy code completely, verify owner-applied decision edits, create empty `src/unsql/uiserver/`, update import boundary tests and test doubles, verify full test suite passes.

In scope:
- Remove `textual` from `pyproject.toml` and `uv.lock`.
- Remove legacy textual imports in `src/unsql/cli.py` or elsewhere.
- Create `src/unsql/uiserver/__init__.py`.
- Update `tests/contract/test_import_boundaries.py` and `src/unsql/testing/doubles.py` (rank 7 `uiserver`).
- Verify owner decisions D-168, D-43, D-100, D-54, D-108, D-155 and Phase 0 verify list.
- Run `git grep -i textual` and `git grep unsql.tui`.
- Run `scripts/check_docs.py` and test suite.

Out of scope:
- Implementing Go code (Packet 10.2+).

Contracts touched:
- `pyproject.toml`, `uv.lock`, `src/unsql/cli.py`, `tests/contract/test_import_boundaries.py`.

Security invariants:
- None degraded; ensures layer table purity and clean dependency tree.

Acceptance tests:
- `uv run ruff check .`
- `uv run ruff format --check .`
- `uv run mypy`
- `uv run pytest`
- `uv run python scripts/check_docs.py`
- `git grep -i textual` outside superseded docs.

Commands to run:
- `uv remove textual`
- `uv lock --check`
- `uv run pytest`
- `uv run python scripts/check_docs.py`

Evidence to record:
- `docs/evidence/phase-10/10.1-teardown.md`

---

### Packet 10.2 — Go framework spike & Charm v2 pinning

Objective:
Verify `go version`, verify Charm v2 libraries (`charm.land/bubbletea/v2`, `charm.land/bubbles/v2`, `charm.land/lipgloss/v2`), verify licenses (MIT), test terminal behaviors, pin exact module versions, record Agent-decided entry D-169.

In scope:
- Check `go version`.
- Initialize `clients/tui/go.mod` with pinned v2 modules.
- Check licenses of Charm v2 libraries.
- Spike alternate screen, resize handling, teatest harness, Unicode width, Windows pipe behaviors.
- Record D-169 in `docs/DECISIONS.md`.

Out of scope:
- Full UI client implementation.

Contracts touched:
- `docs/DECISIONS.md` (append D-169), `clients/tui/go.mod`.

Security invariants:
- Client holds no credentials and links no database driver (checked via `go list -m all`).

Acceptance tests:
- `go vet ./...` in `clients/tui/`
- `go test ./...` in `clients/tui/`
- Dependency check verifying zero SQL drivers / credentials libraries.

Commands to run:
- `cd clients/tui; go vet ./...; go test ./...`

Evidence to record:
- `docs/evidence/phase-10/10.2-framework-spike.md`

---

### Packet 10.3 — UI protocol contract & Threat Model

Objective:
Define `docs/contracts/ui-protocol.md`, Pydantic models for frames, generate JSON Schemas, update `docs/phase0/threat-model.md` with UI protocol trust boundary.

In scope:
- Frame definitions: `hello`, `submit_request`, `approval_response`, `clarification_response`, `cancel`, `command`, `switch_model`, `switch_connection`.
- Core to client frames: `event`, `approval_request` (with `challenge_id`), `clarification_request`, `status`, `error`.
- Strict schema validation, max frame size, newline-delimited JSON.
- Add threat boundary to `docs/phase0/threat-model.md`.

Out of scope:
- Go implementation.

Contracts touched:
- `docs/contracts/ui-protocol.md`, `src/unsql/uiserver/protocol.py`, `docs/phase0/threat-model.md`.

Security invariants:
- INV-01, INV-02, INV-04, INV-06, INV-07: core validates approvals; forged challenge_id rejected; single-use approval.

Acceptance tests:
- `tests/unit/test_ui_protocol_schema.py`
- Negative control tests for malformed / oversized frames.

Commands to run:
- `uv run pytest tests/unit/test_ui_protocol_schema.py`

Evidence to record:
- `docs/evidence/phase-10/10.3-protocol-contract.md`

---

### Packet 10.4 — Core-side UI Server

Objective:
Implement `unsql ui-server` in `src/unsql/uiserver/`: local stdio server over `AppService`, frame serialization, single-use `challenge_id` tracking, cancellation on EOF/SIGINT, stdout carries protocol frames only.

In scope:
- `src/unsql/uiserver/server.py`, `src/unsql/uiserver/runner.py`.
- Wire `unsql ui-server` into `src/unsql/cli.py`.
- Unit and integration tests for stdio server.
- Verifying stdout carries only JSON frames (logs go to stderr/file).

Out of scope:
- Go client implementation.

Contracts touched:
- `src/unsql/uiserver/`, `src/unsql/cli.py`.

Security invariants:
- INV-02: gateway enforcement; client cannot bypass policy or approve actions without valid challenge and matching confirmation.

Acceptance tests:
- `tests/integration/test_ui_server.py`
- Test that logging does not leak to stdout.

Commands to run:
- `uv run pytest tests/integration/test_ui_server.py`

Evidence to record:
- `docs/evidence/phase-10/10.4-core-ui-server.md`

---

### Packet 10.5 — Cross-language contract tests & Fuzzing

Objective:
Verify protocol compatibility between Go client decoder and Python encoder, schema drift tests, hostile frame corpus, fuzz tests.

In scope:
- Hostile frame test corpus (oversized, invalid UTF-8, wrong types, unknown kinds, duplicate IDs, replayed approval, forged challenge).
- Go fuzz test on frame decoder.
- Python-side property tests on frame serialization/deserialization.

Out of scope:
- Full UI components.

Contracts touched:
- `clients/tui/protocol/`, `tests/adversarial/test_ui_protocol_adversarial.py`.

Security invariants:
- Fail closed on hostile frames; session termination on protocol violation.

Acceptance tests:
- `go test ./protocol/...`
- `uv run pytest tests/adversarial/test_ui_protocol_adversarial.py`

Commands to run:
- `go test -v ./clients/tui/protocol/...`
- `uv run pytest tests/adversarial/test_ui_protocol_adversarial.py`

Evidence to record:
- `docs/evidence/phase-10/10.5-cross-language-contracts.md`

---

### Packet 10.6 — Go client skeleton & Session bridge

Objective:
Implement `clients/tui/` client skeleton, process supervisor (spawns `unsql ui-server`), handshake, Bubble Tea model/update/view separation, Ctrl+C cancellation, disconnect handling.

In scope:
- Process launcher (`UNSQL_CORE` or `unsql ui-server`).
- Handshake and session initialization.
- Bubble tea event loop decoupled from stdio reader/writer.
- Cancellation dispatch on Ctrl+C.
- Teatest golden frames for connection and handshake.

Out of scope:
- Detailed widgets.

Contracts touched:
- `clients/tui/main.go`, `clients/tui/app/`.

Security invariants:
- Outcome unknown if core dies during mutation; never falsely reports success.

Acceptance tests:
- `go test -v ./clients/tui/app/...`

Commands to run:
- `cd clients/tui; go test -v ./...`

Evidence to record:
- `docs/evidence/phase-10/10.6-client-skeleton.md`

---

### Packet 10.7 — Core layout & Transcript view

Objective:
Implement restrained layout in Go: transcript of events, plan overview, status bar, prompt input, Unicode width handling, 80x24 baseline, compact mode (<80x24).

In scope:
- Lip Gloss layout (widths, borders, joins).
- Plain white text, no neon/cartoon styling, no emoji.
- Expandable event cards.
- Teatest golden frames.

Out of scope:
- Approval modal (Packet 10.8).

Contracts touched:
- `clients/tui/ui/`.

Security invariants:
- State carried by words and symbols, never by color alone.

Acceptance tests:
- `go test -v ./clients/tui/ui/...`
- Teatest golden frame generation and inspection.

Commands to run:
- `cd clients/tui; go test -v ./...`

Evidence to record:
- `docs/evidence/phase-10/10.7-core-layout.md`

---

### Packet 10.8 — Approval UX & Typed Confirmation

Objective:
Implement approval modal with focus on Deny, typed confirmation matching target name for destructive/privileged actions, non-coercive layout, undo availability line, full context display.

In scope:
- Modal component with focus defaulting to Deny.
- Input field for typed confirmation (object name or statement kind).
- Approve button disabled until match; Enter cannot approve without match.
- Core validation verification.
- Teatest golden frames.

Out of scope:
- Model picker.

Contracts touched:
- `clients/tui/ui/approval.go`.

Security invariants:
- INV-06, INV-07: destructive actions require fresh explicit approval and typed confirmation; core deterministically validates.

Acceptance tests:
- `go test -v ./clients/tui/ui/... -run TestApproval`
- Teatest golden frames of approval modal.

Commands to run:
- `cd clients/tui; go test -v ./...`

Evidence to record:
- `docs/evidence/phase-10/10.8-approval-ux.md`

---

### Packet 10.9 — Connection & Provider flows

Objective:
Implement database connection form, provider setup, searchable model picker modal, state-preserving model switch, secret reference handling (no plaintext secrets typed).

In scope:
- Model picker modal with arrow navigation and search filtering.
- Connection info view.
- Secret reference entry only (`env:VAR` or keyring).
- Teatest golden frames.

Out of scope:
- Workflow commands.

Contracts touched:
- `clients/tui/ui/connection.go`, `clients/tui/ui/models.go`.

Security invariants:
- INV-15: secrets never typed into client or stored in client logs.

Acceptance tests:
- `go test -v ./clients/tui/ui/... -run TestModelPicker`

Commands to run:
- `cd clients/tui; go test -v ./...`

Evidence to record:
- `docs/evidence/phase-10/10.9-connection-provider.md`

---

### Packet 10.10 — Outcome UX, Accessibility and Scale

Objective:
Render all execution outcomes (succeeded, partial, failed, cancelled, unknown), windowed data table for large results (up to 100,000 rows without lag), keyboard-only navigation, terminal resize handling.

In scope:
- Dual-encoded badges for all 6 outcomes.
- Windowed table view with paging/scrolling.
- Handling window resize dynamically.
- Teatest golden frames.

Out of scope:
- Owner specific acceptance items (Packet 10.13).

Contracts touched:
- `clients/tui/ui/table.go`, `clients/tui/ui/outcomes.go`.

Security invariants:
- Clear, honest outcome presentation; unknown outcome never hidden.

Acceptance tests:
- `go test -v ./clients/tui/ui/... -run TestTable`

Commands to run:
- `cd clients/tui; go test -v ./...`

Evidence to record:
- `docs/evidence/phase-10/10.10-outcomes-scale.md`

---

### Packet 10.11 — Workflow surfaces

Objective:
Wire Phase 19 workflow surfaces into Go TUI: `Tab` plan/build toggle, two-axis status line, source diff view for replaced code, `/plan`, `/undo`, `/report`, `/more`, `/prev`, `/describe`, `/init`, `/sessions`.

In scope:
- Plan vs Build mode toggle.
- Status bar displaying access level and policy mode.
- Source diff modal / view.
- Dispatching commands to core as `command` frames.
- Teatest golden frames.

Out of scope:
- Polish & Owner acceptance items (Packet 10.13).

Contracts touched:
- `clients/tui/ui/workflow.go`.

Security invariants:
- Client contains no policy or execution logic; all workflow commands routed to core.

Acceptance tests:
- `go test -v ./clients/tui/ui/... -run TestWorkflow`

Commands to run:
- `cd clients/tui; go test -v ./...`

Evidence to record:
- `docs/evidence/phase-10/10.11-workflow-surfaces.md`

---

### Packet 10.13 — Owner UX acceptance and visual polish

Objective:
Implement and verify owner UX acceptance items (a) through (h) with teatest golden frames and transcripts:
(a) separator line before and after AI response (trailing omitted on clarifying question);
(b) completed actions end with "anything else?" returning to prompt;
(c) engine-native tabular layout for results / DESCRIBE without value wrapping/redaction;
(d) 7-row fixed-height scrollable model/provider picker with scroll indicators;
(e) create-table interactive clarification flow;
(f) primary-key collision 3-way resolution selection;
(g) reserved commands (`set apikey`, `connect`, `disconnect`, `list`, `functions`, `exit`);
(h) 60-second end-to-end smoke transcript.

In scope:
- Visual polish: plain white text on terminal background, no grey/dim status text, no emoji, no neon colors, no cartoon bubbles.
- Acceptance items (a)-(h).
- Golden frames and transcripts under `docs/evidence/phase-10/`.

Out of scope:
- Cross-platform release packaging.

Contracts touched:
- `clients/tui/ui/`, `docs/phase10/unsupported.md` (if any conflicts).

Security invariants:
- Restrained professional aesthetic, contract adherence.

Acceptance tests:
- Golden frames matching items (a)-(h).
- Automated smoke run producing 60s transcript.

Commands to run:
- `cd clients/tui; go test -v ./...`

Evidence to record:
- `docs/evidence/phase-10/10.13-owner-acceptance.md`

---

### Packet 10.12 — Build, Release Artifacts and Launch

Objective:
Produce cross-compiled release binaries for Windows, Linux, and macOS with `-trimpath` and version stamping, generate `SHA256SUMS`, verify `govulncheck`, ensure `unsql` CLI command prints how to launch Go client.

In scope:
- Build script `scripts/build_tui.py` or `go build` invocations.
- `govulncheck ./...`
- `SHA256SUMS` generation.
- CLI message update for `unsql`.

Out of scope:
- None.

Contracts touched:
- `src/unsql/cli.py`, `docs/release/`.

Security invariants:
- Dependency check verifying no SQL drivers / credentials libraries linked.

Acceptance tests:
- `cd clients/tui; go vet ./...; go test ./...`
- `govulncheck ./...`
- Binary execution check on Windows.

Commands to run:
- `cd clients/tui; go build -trimpath -o ../../dist/unsql-tui.exe .`
- `govulncheck ./...`

Evidence to record:
- `docs/evidence/phase-10/10.12-build-release.md`
