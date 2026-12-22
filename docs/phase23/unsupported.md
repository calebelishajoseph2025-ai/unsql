# Managed PostgreSQL Unsupported Behaviors & Operational Boundaries (Phase 23)

This document formalizes the operational limitations, dialect differences, and safety boundaries for **Managed PostgreSQL** on a hosted free tier (Neon Serverless PostgreSQL, D-165, D-167).

---

## 1. Auto-Suspend and Scale-to-Zero Compute

### Operational Behavior
- Neon free-tier compute endpoints automatically suspend (scale to zero) after 5 minutes of idle time.
- Awakening from cold storage requires 1.0 to 3.0 seconds during initial handshake.
- If a compute node terminates or rebalances during an active transaction, the PostgreSQL server sends termination signals (`57P01` `admin_shutdown`, `57P02` `crash_shutdown`, `57P03` `cannot_connect_now`).

### Engine Adapter Enforcement
- **Outcome Unknown:** In accordance with D-168 and Phase 23 safety contracts, any connection dropped or terminated during a write transaction returns:
  ```python
  transaction_outcome = "outcome_unknown"
  cancellation_state = "outcome_unknown"
  ```
- **Zero Automatic Retries:** UNSQL never automatically retries an in-flight write when the connection is severed mid-transaction. Automatic re-execution could cause duplicate inserts, double charges, or corrupt data states.
- The dead socket handle is discarded and closed immediately.

---

## 2. Superuser Role and Database Privileges

### Host Limitations
- Managed PostgreSQL providers do not provide `SUPERUSER` privileges to client credentials (`usesuper = false`).
- Low-level system commands (`pg_read_file`, `COPY ... PROGRAM`, `ALTER SYSTEM`, `REPLICATION`) are prohibited by the cloud control plane.

### Engine Adapter Enforcement
- **Superuser Rejection:** The adapter refuses any connection string specifying superuser accounts (`postgres`, `root`, `superuser`).
- **Production Target Rejection:** The adapter refuses connections to default or production database identifiers (`postgres`, `template1`, `prod`, `production`).
- **Role Verification:** Connect-time inspection confirms non-superuser role (`unsql_test_user`) and records the verified capability in `ConnectionContext`.

---

## 3. Transaction-Mode Connection Pooling (PgBouncer)

### Host Limitations
- Many managed PostgreSQL architectures front compute nodes with PgBouncer operating in `transaction` pooling mode.
- In transaction mode, server connections are returned to the pool at each `COMMIT` or `ROLLBACK`.
- Session-level configuration commands (e.g., `SET search_path`, `SET timezone`, `SET statement_timeout`) do not persist to subsequent transactions.
- Server-side named cursors (`DECLARE ... CURSOR WITH HOLD`) and session-level prepared statements cannot span transactions.

### Engine Adapter Enforcement
- **Session State Flag:** `MANAGED_POSTGRES_CAPABILITIES.session_state_persistent = False`.
- **Server-Side Cursors:** `MANAGED_POSTGRES_CAPABILITIES.server_side_cursors = False`.
- **Per-Transaction Local Configuration:** The adapter injects `SET LOCAL` statements immediately upon `begin()`:
  ```sql
  SET LOCAL application_name = 'unsql';
  SET LOCAL statement_timeout = 30000;
  SET LOCAL lock_timeout = 5000;
  ```

---

## 4. Resource Quotas and Free-Tier Ceilings

### Host Limitations
- Free tier capacity is capped at 0.5 GiB storage and 0.25 shared vCPU.
- No payment method or credit card is attached.
- Exceeding the storage quota causes writes to fail with `disk_full` or read-only transaction errors (`25006`).

### Engine Adapter Enforcement
- Test suites and benchmark runs clean up created tables immediately following execution.
- Transient and benchmark tables are dropped in `finally` and fixture teardown blocks.
