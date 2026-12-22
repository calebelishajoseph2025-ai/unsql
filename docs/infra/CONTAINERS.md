# UNSQL Test Database Container Infrastructure

**Packet:** 7.0 (Test Infrastructure & Container Harness)  
**Decisions Enforced:** `D-113` (No services for engines without phases), `D-114` (Fixed run order, one profile at a time), `D-167` (Zero billing, local disposable test containers)

---

## 1. Container Profiles & Port Mappings

All test database containers are declared in [`tests/docker/compose.yaml`](file:///c:/Users/Caleb%20EJ/Documents/PROJECTS/UNSQL/tests/docker/compose.yaml).
Services are strictly bound to loopback `127.0.0.1` and tagged with `com.unsql.test=true` labels.

### Profile: `core` (Phase 7 & Phase 13)

| Service | Engine | Pinned Image Version | Local Port | Default Database | Default Admin User | Healthcheck Command |
|---|---|---|---|---|---|---|
| `postgres` | PostgreSQL | `postgres:16.8-alpine` | `127.0.0.1:5432` | `unsql_test_db` | `unsql_admin` | `pg_isready -U unsql_admin -d unsql_test_db` |
| `mariadb` | MariaDB | `mariadb:11.4.5` | `127.0.0.1:3307` | `unsql_test_db` | `unsql_admin` | `healthcheck.sh --connect --innodb_initialized` |
| `mysql` | MySQL | `mysql:8.4.4` | `127.0.0.1:3306` | `unsql_test_db` | `unsql_admin` | `mysqladmin ping -h 127.0.0.1 -u root` |

> [!IMPORTANT]
> - Never run multiple profiles simultaneously. The test harness (`scripts/dbs.py`) strictly enforces **one profile at a time** (D-114).
> - Containers for engines without a roadmap phase are strictly prohibited (D-113).
> - Oracle (Phase 18) uses the pre-configured local FreePDB instance (`UNSQL_TEST_ORACLE_DSN`) and starts NO container.
> - Managed PostgreSQL (Phase 23) uses free Neon tier (`UNSQL_TEST_MANAGED_PG_DSN`) and starts NO container.

---

## 2. Container Lifecycle Commands (`scripts/dbs.py`)

All container operations must be executed via [`scripts/dbs.py`](file:///c:/Users/Caleb%20EJ/Documents/PROJECTS/UNSQL/scripts/dbs.py):

```bash
# Start core profile containers (PostgreSQL, MariaDB, MySQL)
uv run python scripts/dbs.py up core

# Check status of running test containers
uv run python scripts/dbs.py status

# Output status in JSON format
uv run python scripts/dbs.py status --json

# Stop test containers
uv run python scripts/dbs.py down

# Stop and purge test containers, volumes, and networks
uv run python scripts/dbs.py clean
```

---

## 3. Using Native External DSNs Instead of Containers

If you have a native PostgreSQL, MariaDB, or MySQL database instance running on your host or external server, you can direct test suites to use your native instance instead of local Docker containers:

1. In your gitignored `.env` or `.env.test`, export the engine test DSN:
   ```bash
   UNSQL_TEST_PG_DSN="postgresql://unsql_admin:<password>@127.0.0.1:5432/unsql_test_db"
   ```
2. When `UNSQL_TEST_PG_DSN` is set, test fixtures will prioritize connecting directly to the configured DSN rather than requiring `scripts/dbs.py up core`.
