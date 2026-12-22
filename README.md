# UNSQL

UNSQL is a terminal-first, safety-first natural-language control layer for relational databases.
It turns user intent into dialect-aware SQL, but an AI model never receives direct execution authority:
deterministic code validates, classifies, authorizes, executes, verifies, and audits every database action.

> **Project state:** a fresh start. The repository holds only the contract
> documents. **No product code exists yet** (no `src/unsql/`, no engine adapter,
> no parser, no TUI). No phase is complete until it passes its gate in
> `ROADMAP.md`, and the phase-status table there is the only status record.

## Read these documents in order

1. **`README.md`** — orientation, scope, and the working agreement for AI implementers.
2. **`docs/DECISIONS.md`** — implementation decisions made up front (stack, parser, transactions, audit, configuration, providers). Implementers append to it and never ask the owner.
3. **`PROMPT.md`** — the product and architecture contract. It defines what must be true.
4. **`ROADMAP.md`** — the implementation sequence and the evidence required at each gate.

Precedence is explicit:

1. Security invariants in `PROMPT.md` override everything.
2. Product and architecture contracts in `PROMPT.md` define required behavior.
3. `docs/DECISIONS.md` fixes implementation choices that `PROMPT.md` leaves open.
4. `ROADMAP.md` controls sequencing and phase completion.
5. Implementation details may vary only when they preserve all of the above and are recorded as a new entry in `docs/DECISIONS.md`.

## Product promise

For every database-affecting request, UNSQL must:

1. identify the user’s intent and target connection;
2. inspect the live schema and relevant engine capabilities;
3. produce an explicit, dependency-aware plan when more than one operation is required;
4. generate dialect-correct SQL in a strict machine-readable envelope;
5. parse and validate every statement deterministically;
6. classify risk and resolve policy before execution;
7. obtain explicit approval whenever policy requires it;
8. execute through the engine adapter only, with the strongest transaction boundary the engine honestly supports;
9. verify the observed result against the step’s stated success condition;
10. emit an append-only audit trail and a clear user-facing summary.

If UNSQL cannot establish that a requested action is safe and well-defined, it must fail closed and explain what information or approval is missing.

## Initial product scope

The first production-capable release is deliberately narrower than the long-term vision.

### In scope for the first production-capable release

- SQLite and PostgreSQL.
- Headless Python API and full-screen terminal UI.
- Natural-language reads, schema changes, and data mutations.
- Advanced SQL (window functions, recursive CTEs, upserts, materialized views) and programmable objects on SQLite and PostgreSQL: triggers, PL/pgSQL functions and procedures, anonymous blocks, and cursors inside bodies, with enforced containment (`PROMPT.md` §7.3).
- Oracle with PL/SQL, claimed only when its phase gate has current evidence.
- MariaDB, MySQL, SQL Server (free Developer or Express edition), IBM Db2 (free Community edition), ClickHouse, a free-tier managed PostgreSQL service and DuckDB, each claimed only when its own phase gate has current evidence (an engine whose live criteria are Evidence pending is listed as not yet verified).
- Plan files, an undo journal for bounded writes, turn reports, session replay, and a restrict-only managed policy file.
- Deterministic SQL parsing, validation, risk classification, policy evaluation, approvals, audit, and postcondition verification.
- Single-step and dependency-aware multi-step plans.
- Bounded repair after database or validation failures.
- CSV and XLSX import plus safe CSV/JSON export.
- Bring-your-own-provider credentials through a provider-neutral interface.
- UNSQL as an MCP server after the same safety boundary is proven headlessly.

### Optional expansion tracks, not required for the first production-capable release

- Engines beyond the ten above (for example CockroachDB, ClickHouse).
- MCP client integrations.
- Persistent memory, skills, custom agents, hooks, and plugins.
- Team synchronization, SSO, centralized audit, hosted inference, and other commercial surfaces.

Later features must not distort or bypass the core safety architecture.

## What UNSQL claims, and what it does not

Terminal agents for code (opencode, Claude Code, Codex, Cursor, Kimi Code, DeepSeek TUI and others) and database tools for agents (the Oracle SQLcl MCP server, Postgres MCP Pro) already exist, and UNSQL borrows from them (`docs/DECISIONS.md` D-112). UNSQL's claim is narrower and checkable: model proposals pass an enforced, deterministic boundary (parse, classify, policy, approval bound to a fingerprint, audit, verification) that behaves the same on every interface and engine. UNSQL does not claim to be the first or only database agent, does not claim an engine or feature without current evidence, and does not offer a mode that approves everything automatically.

Client-side policy is friction against mistakes. The real boundary is what the database role allows, so connect UNSQL with the least privilege the task needs.

### What the execution ticket is, and is not

The execution gateway hands adapters an HMAC `ExecutionTicket`, and an adapter
refuses to run without one (D-70). That is deliberate friction against accidents
and sloppy shortcuts **inside one Python process**. It is **not** a security
boundary against malicious code running in that same process: such code can read
the key or call the adapter directly. Real containment is database-native
privileges (invariant 8), out-of-process plugins with a scrubbed environment
(D-103), and the audit trail. The same limit applies to the audit log, which is
tamper-evident rather than tamper-proof (D-30).

## Non-goals

UNSQL is not:

- a database server or source of truth for user data;
- a general-purpose autonomous agent with unrestricted database credentials;
- a replacement for database-native authorization, backups, migrations, or operational controls;
- a guarantee that every engine can roll back every DDL statement;
- a system that treats model output as trusted SQL or trusted safety metadata;
- a benchmark demo optimized for one model, one prompt, or one schema.

## Architecture at a glance

```text
User / external agent
        |
        v
Command and intent router
        |
        v
Live schema + engine capabilities
        |
        v
Planner -> SQL generator
        |
        v
Deterministic SQL parser and validator
        |
        v
Risk classifier -> policy resolver -> approval broker
        |
        v
Execution coordinator -> engine adapter -> database
        |
        v
Postcondition verifier -> response renderer

Every stage emits structured audit events.
No caller can invoke an adapter through the application core without crossing policy.
```

## Planned package boundaries

```text
src/unsql/
  domain/       immutable contracts, IDs, errors, result types
  events/       event schema, event bus, append-only audit sink
  config/       versioned configuration and credential references
  engines/      adapter contract, capability matrix, dialect implementations
  sql/          parsing, normalization, resource extraction, validation, risk,
                lexers and outline analysis for procedural code (lexers/)
  policy/       rules, precedence, approval broker, grants, read-only enforcement
  providers/    provider-neutral messages, adapters, reliability, capabilities
  planning/     intent routing, plan contracts, SQL generation, repair prompts
  runtime/      orchestration state machine, cancellation, verification
  workflow/     plan files, undo journal, turn reports, sessions, managed policy loading
  ingest/       deterministic file inspection, schema proposal, import
  export/       safe result export and path policy
  uiserver/     thin adapter that serves the terminal client over a local stdio protocol (Phase 10)
  mcp/          server/client transports over the same application service
  extensions/   hooks, skills, agents, and plugin boundaries

tests/
  unit/
  contract/
  integration/
  adversarial/
  benchmark/
  docker/               disposable real-engine containers, tests only (see Live engines)

clients/
  tui/          the Go terminal client (Bubble Tea): draws runtime events and forwards user choices; no credentials, no database driver, no business logic (Phase 10)

scripts/
  notify.py             desktop notification at each phase end (D-52, D-149)
  check_docs.py         documentation consistency checker (D-147)
  dbs.py                start, stop, and clean the disposable test containers

docs/
  DECISIONS.md          decision log (pre-made; implementers append)
  phaseN/               phase notes, e.g. PLAN.md written at the start of each phase
  evidence/phase-NN/    dated evidence records with raw output under artifacts/
  infra/                container setup notes (CONTAINERS.md)
  HANDOFF.md            the agent's memory across sessions (D-53)
  OWNER-TEST-GUIDE.md   written after the last phase: how the owner installs, runs and tests everything

CHANGELOG.md            running log of changes (see Changelog below)
AGENTS.md               short standing rules for the coding agent; points at AGENT-PROMPT.md
```

Dependencies point inward toward `domain`; UI, MCP, and extensions call application services and never import engine internals to execute directly.

### Layer table (used by the import-boundary test, D-71)

A package may import only from a lower rank, never from its own rank or a higher one.

| Rank | Packages |
|---|---|
| 0 | `domain` |
| 1 | `events`, `config` |
| 2 | `engines`, `sql`, `providers` |
| 3 | `policy` |
| 4 | `planning` |
| 5 | `runtime` |
| 6 | `workflow`, `ingest`, `export`, `extensions`, `audit` |
| 7 | `uiserver`, `mcp`, `diagnostics`, `enterprise` |
| 8 | `testing` |

Two extra rules: concrete adapter classes are importable only from `unsql.engines` and `unsql.runtime.gateway` (D-70), and `entitlements` is never imported from `runtime`, `policy`, `sql`, or `engines`. The agent may adjust the table with an Agent-decided entry only if every import still points inward.

Rank 8, `testing`, holds the D-72 test doubles (D-155). They must be importable from every package's tests, and the package imports only from lower ranks. The rank rule applies between packages: modules inside one package may import each other (D-154).

## Greenfield rule

This project starts from scratch. Every component is written against the contracts in `PROMPT.md` and is accepted only when it passes its phase gate in `ROADMAP.md`.

For each component:

1. identify the contract it satisfies;
2. add tests for that contract;
3. run the tests and retain evidence;
4. accept the component only if it passes without weakening the contract.

Do not mark phases complete from test counts or prose claims; only retained evidence counts.

## Working agreement for AI implementers

The owner wants the whole build done by the agent with no approval gates, neither inside a phase nor between phases. The agent runs every phase in the run order of `ROADMAP.md`, one at a time and back to back. At each phase end it runs the phase-end sequence, sends a desktop notification, and starts the next phase immediately. The owner reviews and tests after the last phase, using `docs/OWNER-TEST-GUIDE.md`. This continuous run mode supersedes any wording in `docs/DECISIONS.md` (D-52, D-114) that says to stop at a phase end and wait for the owner to say continue; Phase 0 packet 0.9 records the change and fixes that wording.

1. Do not ask the owner to approve ADRs, work packets, or wording changes. Plan your own packets at the start of each phase, decide, record, and continue. Run phases in the run order of `ROADMAP.md` (D-114). When a phase ends, run `scripts/check_docs.py`, send the desktop notification (D-52), and start the next phase without waiting. Do not end your turn between phases. After the last phase, write `docs/OWNER-TEST-GUIDE.md` and `docs/evidence/FINAL-REPORT.md`.
2. `docs/DECISIONS.md` is authoritative. Where it is silent, choose the safest option (fail closed, fewest dependencies, smallest scope), append a `D-xxx` entry with status "Agent-decided", and continue. Do not create separate ADR files.
3. Stop and ask exactly one concise question only when the next step would change the scope in `PROMPT.md` §3 or weaken an invariant in `PROMPT.md` §2; when two statements in the contract documents contradict each other and the precedence order cannot resolve it; when you need a credential, a paid service, or an external account that this README does not already provide through its environment variables (a missing variable, driver or instance makes that criterion **Evidence pending** and is never a reason to stop); or when an action would touch anything outside this repository. A hard problem, a failing test, or a missing detail is not a reason to stop. These actions do not count as touching anything outside this repository: sending the desktop notification with `scripts/notify.py`; starting and removing throwaway local test containers (D-41, D-104); downloading packages through `uv`, `pip`, or the container runtime.
4. Commit locally after each work packet with the message `phase N packet X.Y: summary`. Never push, never rewrite history, and never commit secrets.
5. Tick a `ROADMAP.md` checkbox or change a phase status only when its evidence file exists and its command was run in the current session. Never infer a pass.
6. Never weaken, skip, or delete a test to pass a gate.
7. An unavailable external service (PostgreSQL, a live provider, or human review) leaves that criterion **Evidence pending**. It does not stop work on later phases, it must appear in the phase report, and the phase is not called Complete.
8. Before finishing a packet, re-read your own diff looking for bugs, and add a test for each one you find.

## Development workflow

The canonical local setup uses `uv`:

```powershell
uv sync
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

If `uv` is unavailable, `python -m venv .venv`, activation, and `python -m pip install -e ".[dev]"` give an equivalent environment. Equivalent commands may be used on Linux and macOS. The supported Python versions and dependency groups are defined in `pyproject.toml` and `docs/DECISIONS.md`, and must be verified in CI.

### Go toolchain (needed from Phase 10)

The terminal UI is a Go program in `clients/tui/`. The owner installs Go once (it is free): `winget install -e --id GoLang.Go`, then opens a new terminal and checks `go version`. An implementer never installs a system toolchain. Without Go, the Go criteria stay **Evidence pending** and the Python-side packets still run.

```powershell
cd clients\tui
go vet ./...
go test ./...
go build -trimpath -o ..\..\dist\unsql-tui.exe .
```

Run the client with `dist\unsql-tui.exe`; it starts the Python core itself (`unsql ui-server`). Windows binaries are unsigned because code-signing certificates cost money (D-167), so Windows may show a SmartScreen warning. Build from source or check the published SHA-256 checksum instead.

Pass `--color` for the blue-accent workspace. `/connect` opens the saved profile picker. Set `UNSQL_CONNECTION_PROFILES` to a JSON object mapping profile names to environment variable names, such as `{"oracle-local":"UNSQL_DB"}`. The core resolves the configured locator and its credential reference when you select the profile. Set `UNSQL_DATA_DIR` to keep audit logs, reports and exports in a separate directory for a test run.

Select a model in the TUI, or set `UNSQL_MODEL` in the launching shell for headless natural-language requests. SQL and local commands work without a model.

### Agent skills for the terminal client (owner-installed, optional)

The owner may place reviewed third-party skills for the Charm stack (Bubble Tea, Bubbles, Lip Gloss, and TUI testing) in `.agent/skills/<name>/SKILL.md`. They are reference text only: they never override this README, `PROMPT.md` or `docs/DECISIONS.md`, and an implementer never installs, updates or fetches a skill. Packet 10.2 pins the Charm major version, and a skill written for a different major version is used for concepts only. The folder is committed so it survives a reset, and its files are Class B in the hygiene rules.

### Live engines (needed from Phase 7)

Real-engine tests run against disposable containers, never against a database you care about. The owner installs Docker Desktop with the WSL2 backend (or Podman) once, and `docker run --rm hello-world` must succeed. An implementer never installs or reconfigures Docker, WSL, or Windows features.

```powershell
uv run python scripts/dbs.py up core      # PostgreSQL, MariaDB, MySQL
uv run python scripts/dbs.py status
uv run python scripts/dbs.py down
```

- One container per engine, selected by a compose profile. Start one profile at a time; 16 GB of RAM does not hold every engine at once.
- Every container is labelled `com.unsql.test=true`, bound to `127.0.0.1`, and uses a generated test-only password stored in the gitignored `tests/docker/.env`. `scripts/dbs.py` touches only labelled resources.
- Licence-acceptance flags for Oracle, SQL Server, and Db2 are set by the owner in `.env`, never by an agent. Without them, that engine's gate stays **Evidence pending**.
- Only the `core` profile (PostgreSQL, MariaDB, MySQL) is defined until a later phase needs more. The `mssql`, `db2` and `clickhouse` profiles are added by packets 20.1, 21.1 and 22.1. No Oracle, `extra` or `heavy` service exists.
- A free-tier managed PostgreSQL service cannot run in Docker, and SQL Server and Db2 may instead use an instance the owner already runs. The owner provides them through environment variables, set in the shell the agent uses or the gitignored `tests/docker/.env`, never in a committed file:
  - `UNSQL_TEST_MSSQL_DSN` and `UNSQL_TEST_DB2_DSN`: optional alternatives to the containers.
  - `UNSQL_TEST_MANAGED_PG_DSN`: a dedicated test database and a non-superuser test role on a free-tier managed PostgreSQL service (Neon recommended, Supabase acceptable), over TLS. Create the account only if its free plan asks for no payment method.
  - ClickHouse runs in the `clickhouse` container profile added by packet 22.1 and needs no variable. DuckDB needs nothing: the tests create their own database files.
  - Any engine whose variable or container is missing keeps its gate **Evidence pending**.
- Oracle may instead use an instance the owner already runs (a local Oracle 26ai install, say), given as a DSN in the environment variable `UNSQL_TEST_ORACLE_DSN`, with no Oracle container. The DSN must name a pluggable database service (for example `FREEPDB1`) and a dedicated test user created by the owner. It must never be `SYS`, `SYSTEM`, or the root container. Tests create and drop objects only inside that user's own schema. If the variable is unset and no `oracle` container is running, the Oracle gate stays **Evidence pending**.
- **Free only (D-167).** Nothing here may need a payment. SQL Server runs as the free Developer or Express edition, Db2 as the free Community image, and Oracle as the Free edition. If any step asks for payment, a card, or an upgrade, stop that item and leave its gate **Evidence pending**.
- A running container is provisioning, not engine support. The engines UNSQL supports are defined by `PROMPT.md` §3 and `ROADMAP.md`. An engine that has a container but no phase (CockroachDB) is unsupported and must not be claimed (D-113).
- When an engine is unreachable, its tests skip with a clear message and the gate stays **Evidence pending**.

### Live AI providers (optional, supplied by the owner)

Live-provider tests and the benchmark's hosted-model runs read credentials only from the environment (or a gitignored `.env.test`), never from a committed file. The variable names are fixed here so the owner can set them before the run starts. The owner has OpenRouter and NVIDIA keys only (D-166):

```text
UNSQL_TEST_OPENROUTER_API_KEY   one key (limits are per account, so more keys add nothing)
UNSQL_TEST_NVIDIA_API_KEY       one build.nvidia.com key (nvapi-...)
UNSQL_TEST_GEMINI_API_KEY       optional: a free Google AI Studio key
UNSQL_LIVE_MAX_CALLS            cap on live calls per test run (default 100)
UNSQL_OPENROUTER_DAILY_LIMIT    cap per rolling 24 hours (default 45; free accounts get 50)
UNSQL_NVIDIA_RPM                requests per minute cap (default 30)
UNSQL_TEST_<PROVIDER>_MODEL     optional: force one model; it must still pass the free check
```

Anthropic, OpenAI and custom-endpoint variables (`UNSQL_TEST_ANTHROPIC_API_KEY`, `UNSQL_TEST_OPENAI_API_KEY`, `UNSQL_TEST_CUSTOM_BASE_URL`, `_API_KEY`, `_MODEL`) keep their names but are not set; those adapters are tested only against the fake provider and a local HTTP server, and their live gates stay **Evidence pending**.

- **Free models only.** The agent never calls a model that has not been verified free (D-166). OpenRouter models must end in `:free` and report zero prices; NVIDIA models must come from the free trial endpoint; a 402 or any billing or credit message stops that provider. There is no `openrouter/auto`, and no fallback to a paid model.
- **The model matrix.** Packet 4.10 surveys the free models and writes `docs/evidence/model-matrix/model-matrix.md` and `.json`: which models work, which fail and why, and which stayed `untested` because a daily cap ran out. Packet 8.8 and the final report update it. Models rotate in and out of the free tier, so the matrix is dated.
- **Pacing.** OpenRouter's free limit is 20 requests a minute and 50 a day per account. The agent stays under it, counts calls in `.unsql-local/live-calls.json`, and never rotates or pools keys to get past a limit.
- **Gemini.** The model that powers the coding agent cannot be called from UNSQL's code, so it cannot act as a provider. Gemini live tests run only if you set a free AI Studio key; otherwise they stay **Evidence pending**.
- A live job runs only when its key is set and the matrix says the model works. Otherwise it skips with a clear message and the gate stays **Evidence pending**. The model is always named explicitly in the evidence; there is no silent fallback to another provider.
- A key is never printed, logged, committed, placed in a prompt, or put in a notification. The redaction gate (packet 4.9) covers this.
- A run stops at `UNSQL_LIVE_MAX_CALLS`. Quota exhaustion or a provider error is recorded as a failed or Evidence-pending run, never converted to success.

## Changelog

AI implementers must keep a running `CHANGELOG.md` at the repository root. It is the human-readable log of what changed and why. `docs/evidence/` remains the proof, and `ROADMAP.md` remains the status record.

1. Create `CHANGELOG.md` in the first packet if it does not exist, with a `## [Unreleased]` section at the top and the newest entries first.
2. Add an entry in the same session as each change, before reporting the packet finished. Do not batch entries or reconstruct them from memory later.
3. Each entry has: the date (`YYYY-MM-DD`), the packet ID, a category (`Added`, `Changed`, `Fixed`, `Removed`, `Security`, or `Failed`), one or two sentences on what changed, the files touched, and a link to the evidence file (or the words "no evidence yet").
4. Log failures and reversals too: bugs found, tests that failed first, approaches abandoned, and anything cleaned up or deleted. A changelog that shows only successes is not acceptable.
5. Never record a pass that the evidence does not show. Link to the evidence record instead of repeating test counts. Do not describe a phase as complete in the changelog; phase status lives only in `ROADMAP.md`.
6. The changelog is append-only. Do not edit or delete past entries; correct a mistake with a new entry that refers to the old one.
7. Decisions belong in `docs/DECISIONS.md`, not in the changelog. A changelog entry may cite the `D-xxx` ID it relies on.

## Definition of done

A phase is complete only when all of the following are true:

- its deliverables and exit criteria in `ROADMAP.md` pass;
- tests exercise public behavior rather than private implementation details;
- required tests have been run, not merely written;
- security-sensitive negative tests prove forbidden paths remain forbidden;
- documentation describes observed behavior and current limitations honestly;
- evidence records the command, environment, result, and relevant artifact paths;
- no unresolved severity-1 or severity-2 defect is being hidden by skips, retries, or wording;
- `ruff`, `mypy`, and the full deterministic suite pass;
- `CHANGELOG.md` has a current entry for the work, linked to its evidence.

Live-provider, real-engine, cross-platform, and benchmark checks are separate evidence lanes. A quota failure or unavailable external service is not a product pass and not automatically a product failure; it is an unverified gate that must remain open.

## Current source of truth

Use the phase-status table in `ROADMAP.md`. All phases start as **Not started**. A phase's status changes only when its evidence exists in the repository.

## License

MIT — see `LICENSE`.
