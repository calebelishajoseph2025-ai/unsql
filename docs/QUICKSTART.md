# UNSQL Quickstart & Operator Guide (Phase 15, Packet 15.6)

Welcome to UNSQL — the terminal-first, safety-first natural language control layer for relational databases.

---

## 1. Installation

### From Wheel
Install the minimal core (zero mandatory C-extensions or external database drivers):
```bash
pip install unsql-0.1.0-py3-none-any.whl
```

### With Database Extras
Install optional database engine drivers as needed:
```bash
# PostgreSQL & Managed PostgreSQL (Neon)
pip install 'unsql[postgres]'

# MySQL & MariaDB
pip install 'unsql[mysql]'

# DuckDB (embedded OLAP)
pip install 'unsql[duckdb]'

# All supported engines and features
pip install 'unsql[all]'
```

### System Health & Driver Diagnostics
Verify your environment and installed drivers anytime with `unsql doctor`:
```bash
unsql doctor
```

---

## 2. Interactive Terminal UI Client (Go Client, D-168)

Launch the native, restrained terminal client:
```bash
# Using installed binary
unsql-tui

# Or run directly from source
go run ./clients/tui
```

Key features of the terminal interface:
- **Plain, restrained opencode-style presentation**: clean text, no emoji, no cartoon bubbles, no saturated neon colors.
- **Workflow Modes**: toggle between `Plan` (ReadOnly, safe inspection) and `Build` (allows proposal of approved mutations) with `F2` or `/mode build`.
- **Approval Gate**: mutating statements display an explicit confirmation challenge requiring a typed confirmation phrase before execution.
- **State by Words**: transaction and approval state is indicated explicitly by clear textual badges, never by color alone.

---

## 3. Headless CLI Usage

### Safe SQLite Quickstart
Execute read-only queries safely without configuring any database:
```bash
# In-memory SQLite read-only query
unsql run "SELECT 1 AS status, 'UNSQL operational' AS msg;"

# Query a local SQLite database
unsql run --db ./my_database.db "List all tables and their row counts"
```

### Proposing and Approving Mutations
By default, `unsql run` operates in `plan` mode (ReadOnly). To propose and attempt mutations, pass `--mode build`:
```bash
unsql run --mode build --db ./my_database.db "INSERT INTO customers (id, name) VALUES (1, 'Ada Lovelace');"
```
*Note: In headless mode without an interactive operator, operations requiring manual approval fail closed safely.*

---

## 4. Connecting to Remote Databases (PostgreSQL Example)

### Configuration with Secret Indirection (D-33)
UNSQL strictly prohibits plaintext credentials in configuration files. Store passwords in environment variables or your system keyring:

1. Set the password environment variable:
   ```bash
   export DB_PASSWORD="my_strong_password"
   ```

2. Configure connection in `~/.config/unsql/config.toml` (or `%APPDATA%\unsql\config.toml`):
   ```toml
   schema_version = "1.0"

   [connections.main_pg]
   engine = "postgres"
   database = "my_app"
   host = "127.0.0.1"
   port = 5432
   user = "app_user"
   password = "env:DB_PASSWORD"
   sslmode = "prefer"
   ```

3. Run against the configured connection:
   ```bash
   unsql run --connection main_pg "Summarize total orders placed today"
   ```

---

## 5. Approval Model & Security Invariants

- **Single-Use Execution Tickets**: Execution tickets are minted with cryptographic nonces and bound to a specific statement fingerprint. Replaying a ticket or forging a challenge fails closed immediately.
- **No YOLO / Auto-Approve Flags**: There are no `--yes`, `--force`, or `--auto-approve` flags. Destructive operations require explicit operator confirmation.
- **Fail-Closed Audit Logging**: If the local audit logger encounters a storage failure (e.g. disk full), mutation execution aborts immediately before any database side-effect can occur.

---

## 6. Audit Logs, Inspection & Recovery

### Audit Log Location
Session audit logs are saved locally as append-only cryptographic JSONL chains:
- **Linux / macOS**: `~/.local/share/unsql/audit/`
- **Windows**: `%LOCALAPPDATA%\unsql\audit\`

### Inspecting Sessions
```bash
# List recent audit sessions
unsql sessions list

# Show detailed transcript of a session
unsql sessions show <session_id>
```

### Crash Recovery & Operator Guidance
If the system or database terminates mid-transaction:
1. On next startup, `StartupReconciler` automatically scans audit logs.
2. Interrupted turns are recorded with a `recovery.reconciled` event in the new session.
3. The original audit log and hash chain are left strictly immutable.
4. UNSQL never blindly replays interrupted writes — it emits explicit operator guidance to inspect the affected tables.
