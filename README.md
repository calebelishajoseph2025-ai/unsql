# UNSQL

UNSQL is a terminal workspace for querying relational databases with SQL or
plain language. Inspect generated SQL, browse and export results, review
proposed changes, and read the audit trail from the same session.

![UNSQL home screen](docs/images/tutorial/home.png)

## Quick start

Install Python 3.11 or newer, uv, and Go 1.27.5 or newer to build from source.

On Windows, open PowerShell in the checkout:

~~~powershell
.\scripts\install-powershell.ps1
unsql
~~~

If PowerShell cannot find `unsql`, add the directory printed by the installer
to your user PATH and reopen PowerShell. On macOS and Linux, build and launch
from the checkout.

~~~sh
uv sync --locked --extra keyring
go -C clients/tui build -o ../../.venv/bin/unsql-tui .
uv run --no-sync unsql
~~~

Run `SELECT 42 AS answer;` to try the workspace without a model. Type
`/help` to find commands and `/tables` to inspect your database. Use
**Up** from an empty composer to focus results, **Enter** to inspect a row,
and **Esc** to return to the composer. **F3** opens the full SQL.
[NOVELTY.md](NOVELTY.md) describes the execution model.

## Database connections

SQLite works without additional drivers. Install the driver extra for your
engine with uv, for example `uv sync --locked --extra postgres`. Available
extras are listed in [pyproject.toml](pyproject.toml).

Set `UNSQL_DB` to a SQLite file or a database connection locator before
launching. To use several connections, set `UNSQL_CONNECTION_PROFILES` to a
JSON map from profile names to environment variable names and open the picker
with `/connect`. [env.example](env.example) lists configuration options.

Start with a scratch database or a read-only account. Plan mode uses a
read-only policy. Build mode permits changes subject to the database account,
policy, and approval requirements.

## Model configuration

You can run SQL and local commands without a model. To use natural language,
set your provider credential in the launch environment, then select a model
with `/model`. For example, NVIDIA uses `NVIDIA_API_KEY` and OpenRouter uses
`OPENROUTER_API_KEY`. You can set `UNSQL_MODEL` before launch to select a
model for the command-line workflow. Keep credentials out of Git.

## Development

~~~sh
uv sync --locked --extra mcp --extra xlsx --extra duckdb --extra postgres --extra clickhouse
uv run --no-sync pytest -q -m "not real_engine and not live_provider and not release_artifacts"
go -C clients/tui test ./...
python scripts/build_release.py
uv run --no-sync pytest -q -m release_artifacts tests/integration/test_packaging_and_migrations.py
~~~

Live-engine tests use dedicated test targets. The [GitHub workflow](.github/workflows/verify.yml)
contains the build and verification matrix. Windows binaries are unsigned.
Compare downloaded artifacts against the release SHA-256 checksums.

UNSQL is distributed under the [MIT license](LICENSE).
