# SQLite terminal replay with live NVIDIA SQL generation

The Windows Go client drove a fresh SQLite 3.53.1 fixture through the standard UI server, planner, execution gateway, approvals, and audit path. The core used the owner's existing NVIDIA key to generate plans and SQL on the NVIDIA NIM free prototype endpoint for `nvidia/nemotron-3-ultra-550b-a55b`. The outbound transport verified the catalog entry and recorded only the model, request type, status and timing. [NVIDIA model and free endpoint](https://build.nvidia.com/nvidia/nemotron-3-ultra-550b-a55b)

## Verified results

| Check | Outcome |
|---|---|
| Ten natural-language reads | Every displayed result matched an independent SQLite query in row order. The cases covered a count, an empty result, aggregation, joins, missing dates, a date range, window ranking and a view. |
| Basic and grouped quantities | Six shipments, 1,320 cents in ready shipment fees, and 1,400 and 1,550 cents for Harbor and Summit before the update. |
| Approved generated update | Shipment 101 moved from 420 to 500 cents. Independent readback confirmed the six shipment fees. |
| Denied generated drop | `delivery_notes` and its fixture row survived the approval refusal. |
| Terminal workflow | All 27 advertised slash commands ran. Pagination, CSV export, disconnect, reconnect and shell restoration were verified. The complete CSV matched SQLite readback. |
| NVIDIA requests | 24 successful completions and six HTTP 429 responses across 30 completion attempts. The separate model catalog request returned HTTP 200. The run continued with the same key and model after waiting. |
| Recording | The continuous 6 minute 48 second terminal recording replays through shell restoration. There are 44 individual PNG and text pairs, plus a highlight GIF. The 89-event audit chain verified. |

[Full recording](../../../.unsql-local/sqlite-nvidia-final/session.cast) · [Highlight GIF](../../../.unsql-local/sqlite-nvidia-final/highlights.gif) · [Gallery and transcripts](../../../.unsql-local/sqlite-nvidia-final/GALLERY.md) · [Verified reads](../../../.unsql-local/sqlite-nvidia-final/verified-reads.json)

## Problems found and fixed

- A valid empty read failed because the planner replaced `expected_columns` with `min_rows=1`. Generated read shape checks retain the expected column list without guessing row count. The new regression covers both a correctly shaped empty result and a wrong-column failure. The same empty prompt succeeded in the live replay.
- Short retry delays exhausted the earlier run's attempts after NVIDIA returned repeated HTTP 429 responses. The replay transport now caps dispatch at 12 requests per minute and gives rate-limit retries at least 30 seconds, honoring longer `Retry-After` values. It counts individual HTTP attempts against the run budget and stops on authentication or billing errors.
- SQLite's connection header displayed a hardcoded engine version and long outcome messages lost their trailing diagnostics. It now reports the installed runtime version and wraps long messages within the workspace.

## Reproduce from the workspace

The private NVIDIA configuration stays local. The capture harness uses the existing `pywinpty`, `pyte` and Pillow dependencies under `.unsql-local/tui-e2e-deps` on this machine. Use a new output directory for each run.

```powershell
Push-Location clients/tui
go test -count=1 ./...
go vet ./...
go build -trimpath -o ../../.unsql-local/unsql-tui-sqlite-nvidia.exe .
Pop-Location
$env:PYTHONPATH = (Resolve-Path .unsql-local/tui-e2e-deps).Path
.venv/Scripts/python.exe -m scripts.run_sqlite_nvidia_tui_e2e --binary .unsql-local/unsql-tui-sqlite-nvidia.exe --output .unsql-local/sqlite-nvidia-replay
```

Use `asciinema play session.cast` from the replay directory with asciinema installed, or open the highlight GIF. The recorded replay is disposable and uses synthetic data. The canary path checks foreign-origin rejection, request-body credential suppression, sanitized authentication errors, and exhaustion of the request budget before the live session starts.

Go tests and vet passed. The Python regression suite passed 153 tests, and the standing SQLite benchmark passed all 42 cases and their prompt variants. Ruff passed on the runner, capture helper, and new regression test. Documentation and invariant checks passed. The repository-wide mypy run retained the 64 baseline findings.

[Run manifest](artifacts/2026-11-17-sqlite-nvidia-result.json) · [Capture log](artifacts/2026-11-17-sqlite-nvidia-captures.txt) · [Regression log](artifacts/2026-11-17-sqlite-nvidia-pytest.txt)
