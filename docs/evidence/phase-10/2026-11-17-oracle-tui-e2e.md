# Native Oracle terminal acceptance

The Go binary ran in Windows ConPTY against the native Windows Oracle AI Database 26ai Free listener on `localhost:1521/FREEPDB1`. The server reported `23.26.3.0.0`. The dedicated PDB-local account `UNSQL_TUI_E2E` used a generated password resolved from Windows Credential Manager. The run used direct SQL and local clarification handling.

## Results

| Check | Verified outcome |
|---|---|
| Startup | Connection events and an unsent draft stayed on Home. A single Enter submitted the Oracle query and returned `42`. |
| SQL | Six approved writes created a table and view, inserted three rows, and updated one row. More than ten distinct SELECTs covered joins, aggregate and subquery results, an empty result, median and rank, an exact large integer, horizontal panning, and pagination. |
| Readback | A separate Oracle connection returned Meera `27000`, Nila `31000`, and Asha `29500` in `TUI_PAY_68515106`. Total pay was `87500`. Meera was `2500` below the `29500` median. |
| Approval | The operator denied the DROP at the typed-confirmation screen. A separate Oracle read found all three rows intact. |
| Clarification | Three table tabs, custom fields, answer review, and the numeric threshold dialog were driven and captured. Escape cancelled both requests before SQL generation. |
| Commands | All 27 advertised commands ran. Aliases and the reserved provider-credential command raised the total to 38 command forms across both runs. `/more` displayed rows 21–27 and `/prev` returned to rows 1–20. `/errors` showed the denied DROP. |
| Export | CSV matched the Oracle readback. The export alias preserved both spaces in a quoted SQL literal. An overwrite attempt was denied and the existing file still matched. |
| Connection | A missing credential reference produced a recovery message. `/disconnect` blocked a subsequent query and `/use` reattached the saved profile. A new Oracle query then returned `42`. |
| Audit and exit | The full run's audit chain verified 155 events. `/exit` and `/quit` restored the shell in separate runs using the same binary. |

The gallery indexes 89 PNG captures with matching terminal cell transcripts. [Local gallery](../../../.unsql-local/oracle-tui-final/GALLERY.md)

The manifests and logs record the two live runs and the regression checks. [Full-run manifest](artifacts/2026-11-17-oracle-tui-result.json), [Quit-alias manifest](artifacts/2026-11-17-oracle-tui-quit.json), [Raw capture log](artifacts/2026-11-17-oracle-tui-captures.txt), [Pytest log](artifacts/2026-11-17-oracle-tui-pytest.txt)

Oracle `/source` shows the view query and its digest. For stored objects, it reads line-ordered source owned by the active user. [Oracle USER_VIEWS](https://docs.oracle.com/en/database/oracle/oracle-database/26/refrn/USER_VIEWS.html), [Oracle USER_SOURCE](https://docs.oracle.com/en/database/oracle/oracle-database/26/refrn/USER_SOURCE.html)

## Run from the workspace

The Oracle test fixture grants `CREATE SESSION`, `CREATE TABLE`, `CREATE VIEW`, and `CREATE SEQUENCE` directly to the scratch user. The Windows Credential Manager entry is `unsql-oracle-tui-e2e/UNSQL_TUI_E2E`.

```powershell
$env:UNSQL_CORE = (Resolve-Path .venv/Scripts/unsql.exe).Path
$env:UNSQL_DB = $env:UNSQL_TEST_ORACLE_DSN
$env:UNSQL_CONNECTION_PROFILES = '{"oracle-local":"UNSQL_DB"}'
& .\.unsql-local\unsql-tui-oracle.exe --color
```

Build and replay with a fresh output directory. The Windows capture harness uses `pywinpty`, `pyte`, and Pillow.

```powershell
Push-Location clients/tui
go test -count=1 ./...
go vet ./...
go build -trimpath -o ../../.unsql-local/unsql-tui-oracle.exe .
Pop-Location
$env:PYTHONPATH = (Resolve-Path .unsql-local/tui-e2e-deps).Path
.venv/Scripts/python.exe scripts/run_oracle_tui_e2e.py --binary .unsql-local/unsql-tui-oracle.exe --output .unsql-local/oracle-tui-replay
.venv/Scripts/python.exe scripts/run_oracle_tui_e2e.py --binary .unsql-local/unsql-tui-oracle.exe --output .unsql-local/oracle-tui-replay-quit --smoke --exit-command /quit
```

## Regression scope

Go tests and vet passed. The 155 passing Python tests included the UI protocol, command and workflow handlers, gateway, native Oracle connection and adapter, import boundaries, and benchmark safety stress. Ruff passed on the capture harness and the UI protocol, command and application-service modules. Documentation and invariant coverage checks passed. The repository-wide mypy run retained its 64 baseline errors.

The Oracle policy refused function pinning and reported that the run had no verified reversal. The broader Oracle PL/SQL benchmark and procedure tests require a separately provisioned fixture with procedure privileges. This scratch account retained its scoped grants. Oracle account provisioning remains an operator-side workflow. A diagnostic test trace exposed the earlier scratch password. The password was rotated, the previous login was rejected, and the saved diagnostic was redacted before the final replay.
