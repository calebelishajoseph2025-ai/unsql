# Phase 10 Implementation Plan — Production Terminal UI

- **Date:** 2026-11-07
- **Phase:** 10 — Production Terminal UI
- **Dependencies:** Phase 6 (Multi-step planning), Phase 7 (PostgreSQL), Phase 8 (Benchmark harness), Phase 19 (Workflow Parity)
- **Framework:** Python Textual (`D-43`, `D-100`)
- **Design Guidelines Applied:**
  - `tui-design` (Textual architecture, reactive state, CSS design tokens, Pilot testing)
  - `terminal-ui-design` (Visual hierarchy, box-drawing typography, panels, dynamic status indicators)
  - `tui-design-vybz` (Flow state, glanceability, semantic color principles)
  - `opentui` (Keyboard UX and interaction design patterns)

---

## Architecture Principles & Non-Negotiables

1. **Thin Client over `AppService` (`D-100`):**
   - The TUI layer (`src/unsql/tui/`) is strictly Rank 7 (Frontend/Client).
   - It communicates exclusively through `AppService` (`src/unsql/workflow/app_service.py`).
   - It NEVER imports engine internals (`src/unsql/engines/`), raw adapters, execution ticket factories, or direct SQL execution.
2. **Asynchronous Non-Blocking Execution:**
   - Database operations, provider calls, and multi-step plans run inside Textual background Workers (`@work(exclusive=True)`).
   - The UI thread remains 100% responsive at all times (never blocked by network I/O or database locks).
3. **Approval Safety & Non-Coercive UX (`D-82`, `D-100`):**
   - Approval modal opens with initial focus on **Deny**.
   - Bare `Enter` is NEVER bound to Approve for destructive actions.
   - For destructive operations (`destructive_structural`, `privileged`), Approve is disabled until the operator types the exact confirmation phrase (e.g. table name).
   - Risk is conveyed by clear text labels (`[DESTRUCTIVE]`, `[ELEVATED RISK]`, `[MUTATION]`, `[READ-ONLY]`) as well as semantic colors.
   - No countdown timers, auto-accept countdowns, or pressure prompts.
4. **Responsive Layouts (`D-43`):**
   - Standard mode: >= 80 columns x 24 rows with transcript, header, status bar, and collapsible side drawer.
   - Compact mode: < 80x24 collapses panels into a unified single-column stream.
5. **Two-Axis Status Bar (`D-115`):**
   - Axis 1: Execution mode (`PLAN` vs `BUILD`), toggled with `Tab`.
   - Axis 2: Safety policy mode (`READ-ONLY`, `ASK-ON-MUTATION`, `ASK-ON-ELEVATED-RISK`).
6. **Testing & Evidence:**
   - Every packet verified with automated headless interaction tests using Textual's `App.run_test()` and `Pilot`.
   - Visual SVG snapshots saved under `docs/evidence/phase-10/artifacts/`.

---

## Work Packets in Dependency Order

| Packet | Description | Status |
|---|---|---|
| **10.1** | **Framework Spike & Pilot Baseline:** Verify exact Textual APIs, worker threading, modal interaction, and SVG screenshot capture in `tests/unit/test_tui_spike.py`. | Planned |
| **10.2** | **Session Bridge & Worker Broker:** Async worker integration with `AppService`, `TuiApprovalBroker` implementing `ApprovalBrokerProtocol` via Textual messages and modal screens, responsive cancellation via `Esc` / `Ctrl+C`. | Planned |
| **10.3** | **Core Shell Layout & Styling:** Header, scrollable transcript, two-axis status line (`D-115`), multi-line command input with slash-command autocompletion, TCSS styles following design guidelines. | Planned |
| **10.4** | **Approval Modal & Safety UX:** `ApprovalModal` screen with Deny focus default, text+color risk badges, action context display, typed confirmation input for destructive ops, undo availability line (`D-135`). | Planned |
| **10.5** | **Connection & Model Picker:** Connection info drawer and searchable `/model` picker modal, preserving turn state across model switches. | Planned |
| **10.6** | **Data Table & Result Viewer:** Interactive tabular result viewer with right-aligned numbers, NULL indicators, sensitive column masking badges, and export shortcut (`e`). | Planned |
| **10.7** | **Accessibility, Resize & Error UX:** Keyboard-only navigation (`Tab`/arrows), dynamic 80x24 resize adaptation (compact mode), structured actionable error cards with recovery options. | Planned |
| **10.8** | **Workflow Surfaces & E2E Integration:** Plan cards with action fingerprints, source diff viewer, slash command dispatch (`/plan`, `/undo`, `/report`, `/init`, `/sessions`, `/describe`), end-to-end integration tests with SQLite and PostgreSQL, SVG screenshot artifacts. | Planned |

---

## Exit Criteria

- [ ] Real-app test proves worker -> modal -> response -> worker flow without UI freezing.
- [ ] End-to-end SQLite and PostgreSQL requests update widgets from real runtime events.
- [ ] Destructive approval displays required context, opens on Deny, requires typed confirmation, and cannot be bypassed by UI shortcuts.
- [ ] Model switching preserves connection, schema, history, policy, and plan state.
- [ ] Responsive resize handles >= 80x24 and compact < 80x24 gracefully without layout breakage.
- [ ] Automated headless tests pass using Textual `App.run_test()` and `Pilot`, generating SVG screenshot artifacts.
