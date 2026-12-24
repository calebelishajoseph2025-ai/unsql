"""Replay SQLite natural-language turns in the Go TUI using NVIDIA's free endpoint."""

# ruff: noqa: S101
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from unittest.mock import patch

import httpx

from unsql import cli
from unsql.domain.redaction import Redactor
from unsql.events.audit import AuditReader
from unsql.providers.adapters import OpenAICompatibleAdapter, resolve_provider_for_model
from unsql.providers.contracts import ChatMessage, GenerationRequest, MessageRole
from unsql.providers.errors import ProviderAuthError, ProviderUnavailableError
from unsql.providers.testing import LiveCallLedger

if __package__:
    from scripts.tui_capture import Terminal
else:
    from tui_capture import Terminal

ROOT = Path(__file__).resolve().parents[1]
MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
BASE_URL = "https://integrate.api.nvidia.com/v1"
MAX_ATTEMPTS = 38


def retry_delay(header: str) -> float:
    if header:
        with suppress(ValueError):
            return max(30.0, float(header))
        with suppress(TypeError, ValueError, OverflowError):
            until = parsedate_to_datetime(header)
            if until.tzinfo is not None:
                return max(30.0, (until - datetime.now(UTC)).total_seconds())
    return 30.0


class NVIDIAReplayTransport(httpx.BaseTransport):
    """Limit each request at the socket boundary, including adapter retries."""

    def __init__(
        self, key: str, directory: Path, *, mock: httpx.BaseTransport | None = None
    ) -> None:
        self.key = key
        self.log_path = directory / "nvidia-requests.jsonl"
        self.remaining = min(MAX_ATTEMPTS, int(os.getenv("UNSQL_LIVE_MAX_CALLS", "100")))
        self.interval = 60.0 / min(12, max(1, int(os.getenv("UNSQL_NVIDIA_RPM", "30"))))
        self.next_call = 0.0
        self.blocked = False
        self.mock = mock
        self.ledger = (
            LiveCallLedger(ROOT / ".unsql-local" / "live-calls.json") if not mock else None
        )
        self.redactor = Redactor()
        self.redactor.add_secret(key)

    def handle_request(self, request: httpx.Request) -> httpx.Response:  # noqa: PLR0912
        body = request.content.decode("utf-8")
        catalog = request.method == "GET" and str(request.url) == f"{BASE_URL}/models"
        completion = request.method == "POST" and str(request.url) == f"{BASE_URL}/chat/completions"
        if not catalog and not completion:
            raise ProviderUnavailableError("NVIDIA replay rejected the request destination.")
        if request.headers.get("authorization") != f"Bearer {self.key}":
            raise ProviderAuthError("NVIDIA replay rejected an unexpected authorization header.")
        if self.redactor.scrub_string(body) != body:
            raise ProviderUnavailableError(
                "NVIDIA replay suppressed credential-shaped request data."
            )
        if completion and json.loads(body).get("model") != MODEL:
            raise ProviderUnavailableError("NVIDIA replay rejected a different model.")
        if self.blocked or self.remaining <= 0:
            raise ProviderUnavailableError(
                "The NVIDIA replay is stopped or its call budget is spent."
            )
        wait = max(0.0, self.next_call - time.monotonic())
        if wait > 120:
            raise ProviderUnavailableError("NVIDIA requested a retry delay above 120 seconds.")
        time.sleep(wait)
        self.remaining -= 1
        self.next_call = time.monotonic() + self.interval
        if self.ledger is not None:
            self.ledger.record_call("nvidia", MODEL)
        outcome = {"kind": "catalog" if catalog else "completion", "model": MODEL}
        start = time.monotonic()
        try:
            if self.mock is not None:
                result = self.mock.handle_request(request)
            else:
                with httpx.HTTPTransport(trust_env=False) as transport:
                    result = transport.handle_request(request)
                    result.read()
            outcome["status"] = str(result.status_code)
            if result.status_code >= 400:
                message = result.text.casefold()
                if result.status_code in {401, 402, 403} or any(
                    word in message for word in ("billing", "credit", "insufficient_quota")
                ):
                    self.blocked = True
                if result.status_code == 429:
                    retry_after = retry_delay(result.headers.get("retry-after", ""))
                    self.next_call = max(self.next_call, time.monotonic() + retry_after)
                    outcome["retry_delay_seconds"] = str(retry_after)
            return result
        finally:
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(
                    json.dumps({**outcome, "elapsed_seconds": round(time.monotonic() - start, 3)})
                    + "\n"
                )


def check_transport(directory: Path) -> None:
    """Interception test for credential egress, authentication failures and the call cap."""
    canary = "nvapi-e2e-valid-shaped-redaction-canary"

    def reply(request: httpx.Request) -> httpx.Response:
        assert canary not in request.content.decode()
        assert request.headers["authorization"] == f"Bearer {canary}"
        return httpx.Response(401, text=f"Rejected {canary}")

    transport = NVIDIAReplayTransport(canary, directory, mock=httpx.MockTransport(reply))
    provider = OpenAICompatibleAdapter(
        provider_name="nvidia",
        model_name=MODEL,
        api_key=canary,
        base_url=BASE_URL,
        transport=transport,
    )
    with httpx.Client(transport=transport) as client:
        try:
            client.post("https://example.invalid", json={})
        except ProviderUnavailableError:
            pass
        else:
            raise AssertionError("Foreign origin was accepted.")
    request = GenerationRequest(messages=[ChatMessage(role=MessageRole.USER, content="count rows")])
    try:
        provider.generate_complete(request)
    except ProviderAuthError as exc:
        if canary in str(exc):
            raise AssertionError("The provider error exposed the test credential.") from None
    else:
        raise AssertionError("Authentication failure was accepted.")
    try:
        provider.generate_complete(request)
    except ProviderUnavailableError:
        pass
    else:
        raise AssertionError("Provider sent a request after a fatal response.")
    log = (directory / "nvidia-requests.jsonl").read_text(encoding="utf-8")
    assert canary not in log
    assert len(log.splitlines()) == 1

    capped = NVIDIAReplayTransport(
        canary, directory, mock=httpx.MockTransport(lambda _: httpx.Response(200, json={}))
    )
    capped.remaining = 1
    with httpx.Client(transport=capped, headers={"Authorization": f"Bearer {canary}"}) as client:
        url = f"{BASE_URL}/chat/completions"
        with suppress(ProviderUnavailableError):
            client.post(url, json={"model": MODEL, "messages": [{"content": canary}]})
        assert capped.remaining == 1
        assert client.post(url, json={"model": MODEL}).status_code == 200
        try:
            client.post(url, json={"model": MODEL})
        except ProviderUnavailableError:
            pass
        else:
            raise AssertionError("The transport let a request exceed its call budget.")


def run_core() -> int:
    path = Path(os.getenv("UNSQL_DB", "")).resolve()
    if path != Path.cwd() / "synthetic.sqlite" or not path.is_file():
        raise RuntimeError("The NVIDIA replay requires its own seeded SQLite fixture.")
    return run_nvidia_core()


def run_nvidia_core() -> int:
    provider = resolve_provider_for_model(MODEL)
    if (
        provider is None
        or provider.base_url != BASE_URL
        or not provider.api_key.startswith("nvapi-")
    ):
        raise RuntimeError("A configured NVIDIA test credential is required.")
    transport = NVIDIAReplayTransport(provider.api_key, Path.cwd())
    provider.transport = transport
    provider.key_pool = None
    try:
        with httpx.Client(transport=transport, timeout=20, trust_env=False) as client:
            catalog = client.get(
                f"{BASE_URL}/models", headers={"Authorization": f"Bearer {provider.api_key}"}
            )
        if catalog.status_code != 200 or MODEL not in {
            row.get("id") for row in catalog.json()["data"]
        }:
            return 1
    except (httpx.HTTPError, ValueError, KeyError):
        return 1

    def resolve(name: str) -> OpenAICompatibleAdapter | None:
        return provider if name == MODEL else None

    with (
        patch("unsql.providers.adapters.resolve_provider_for_model", resolve),
        patch("unsql.workflow.app_service.resolve_provider_for_model", resolve),
    ):
        return cli.main(["ui-server"])


@contextmanager
def database(path: Path) -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(path)
    try:
        yield connection
    finally:
        connection.close()


def seed(path: Path) -> None:
    with database(path) as db:
        db.executescript("""
            CREATE TABLE depots(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
            CREATE TABLE shipments(
                id INTEGER PRIMARY KEY, depot_id INTEGER NOT NULL REFERENCES depots(id),
                status TEXT NOT NULL, fee_cents INTEGER NOT NULL, shipped_on TEXT, note TEXT
            );
            CREATE TABLE delivery_notes(id INTEGER PRIMARY KEY, note TEXT NOT NULL);
            CREATE VIEW ready_shipments AS
                SELECT id, fee_cents FROM shipments WHERE status = 'ready';
            INSERT INTO depots VALUES (1,'Harbor'), (2,'Summit'), (3,'Valley');
            INSERT INTO shipments VALUES
                (101,1,'ready',420,'2026-11-01',NULL), (102,1,'sent',680,'2026-11-04','Priority'),
                (103,1,'ready',300,NULL,NULL), (104,2,'sent',750,'2026-11-09',NULL),
                (105,2,'ready',600,'2026-10-31','Fragile'), (106,2,'held',200,NULL,NULL);
            INSERT INTO delivery_notes VALUES (1, 'Synthetic fixture');
            """)


def config(output: Path, path: Path) -> dict[str, str]:
    env = dict(os.environ)
    for name in ("NO_COLOR", "NVIDIA_API_KEY", "UNSQL_TEST_NVIDIA_API_KEY"):
        env.pop(name, None)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env.update(
        UNSQL_DB=str(path),
        UNSQL_MODEL=MODEL,
        UNSQL_CORE="python.exe -m scripts.run_sqlite_nvidia_tui_e2e --core",
        UNSQL_CONNECTION_PROFILES='{"sqlite-local":"UNSQL_DB"}',
        UNSQL_DATA_DIR=str(output / "runtime"),
        TERM="xterm-256color",
        COLORTERM="truecolor",
        CLICOLOR_FORCE="1",
        PYTHONIOENCODING="utf-8",
    )
    return env


CASES = (
    (
        "count",
        "How many shipments are there? Return one value named shipment_count.",
        "SELECT count(*) AS shipment_count FROM shipments",
    ),
    (
        "zero-rows",
        "Which held shipments cost over 1000 cents? Return shipment_id.",
        "SELECT id AS shipment_id FROM shipments WHERE status='held' AND fee_cents>1000",
    ),
    (
        "ready-fees",
        "How much are all ready shipment fees combined, in cents? Call it total_fee.",
        "SELECT sum(fee_cents) AS total_fee FROM shipments WHERE status='ready'",
    ),
    (
        "join",
        "Which depot owns shipment 105? Return depot_name and fee_cents in that order.",
        "SELECT d.name AS depot_name, s.fee_cents FROM depots d JOIN shipments s ON "
        "s.depot_id=d.id WHERE s.id=105",
    ),
    (
        "empty-depot",
        "Which depot has no shipments? Return its name as depot_name.",
        "SELECT name AS depot_name FROM depots d WHERE NOT EXISTS (SELECT 1 FROM shipments s "
        "WHERE s.depot_id=d.id)",
    ),
    (
        "grouped",
        "What are the total fees for each depot with shipments? Return depot_name then "
        "total_fee, alphabetical by depot name.",
        "SELECT d.name AS depot_name, sum(s.fee_cents) AS total_fee FROM depots d JOIN "
        "shipments s ON s.depot_id=d.id GROUP BY d.name ORDER BY d.name",
    ),
    (
        "missing-dates",
        "Which shipments have no shipped date? Return shipment_id in increasing order.",
        "SELECT id AS shipment_id FROM shipments WHERE shipped_on IS NULL ORDER BY id",
    ),
    (
        "date-window",
        "Which shipments have a shipped date in November 2026? Return shipment_id and "
        "fee_cents, ordered by shipment_id.",
        "SELECT id AS shipment_id, fee_cents FROM shipments WHERE shipped_on >= '2026-11-01' "
        "AND shipped_on < '2026-12-01' ORDER BY id",
    ),
    (
        "rank",
        "Rank shipments by fee from highest to lowest using dense rank. Return shipment_id "
        "then fee_rank, ordered by fee_rank.",
        "SELECT id AS shipment_id, dense_rank() OVER (ORDER BY fee_cents DESC) AS fee_rank "
        "FROM shipments ORDER BY fee_rank",
    ),
    (
        "view",
        "From the ready_shipments view, show the least expensive shipment. Return shipment_id "
        "and fee_cents.",
        "SELECT id AS shipment_id, fee_cents FROM ready_shipments ORDER BY fee_cents LIMIT 1",
    ),
)


def await_turn(terminal: Terminal, end: str) -> str:
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        current = terminal.text()
        if end in current:
            return current
        if "[FAILED]" in current or "Core disconnected" in current:
            raise RuntimeError(
                f"Query failed before rendering {end}:\n{Redactor().scrub_string(current)}"
            )
        terminal.activity.wait(0.15)
        terminal.activity.clear()
    raise TimeoutError(f"No terminal outcome for {end} within 240 seconds.")


def provider_attempts(directory: Path) -> list[dict]:
    lines = (directory / "nvidia-requests.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line]


def read_cases(terminal: Terminal, path: Path, *, smoke: bool) -> None:
    completed = []
    for name, prompt, sql in CASES[:1] if smoke else CASES:
        before = len(provider_attempts(terminal.directory))
        terminal.type(prompt)
        if not completed:
            terminal.wait(prompt)
            assert "Query workspace" not in terminal.text()
            terminal.capture("natural-language-draft")
        terminal.key("\r")
        await_turn(terminal, "[SUCCESS]")
        with database(path) as db:
            expected = db.execute(sql).fetchall()
        if expected:
            terminal.wait(f"{len(expected)} rows  /")
            lines = terminal.text().splitlines()
            after = next(i for i, line in enumerate(lines) if line.lstrip().startswith("Results "))
            grid = lines[after + 3 : after + 3 + len(expected)]
            patterns = [r"\s+".join(re.escape(str(value)) for value in row) for row in expected]
            assert [
                bool(re.fullmatch(pattern, line.strip()))
                for pattern, line in zip(
                    patterns,
                    grid,
                    strict=True,
                )
            ] == [True] * len(expected)
        else:
            terminal.wait("0 rows returned")
        terminal.capture(name)
        if name == "grouped":
            terminal.key("\x1b[A")
            terminal.key("\r")
            terminal.wait("Order Details")
            terminal.capture("row-inspector")
            terminal.dismiss()
            terminal.dismiss()
        attempts = provider_attempts(terminal.directory)[before:]
        assert any(
            call["kind"] == "completion" and call.get("status") == "200" for call in attempts
        )
        completed.append(
            {"case": name, "expected_rows": expected, "nvidia_attempts": len(attempts)}
        )
    (terminal.directory / "verified-reads.json").write_text(
        json.dumps(completed, indent=2), encoding="utf-8"
    )


def writes(terminal: Terminal, path: Path) -> None:
    terminal.open_command("/mode build", "Switched to build mode", "build-mode")
    terminal.dismiss()
    terminal.enter(
        "Change the fee on shipment 101 to exactly 500 cents. Update only this shipment."
    )
    approval = await_turn(terminal, "APPROVAL REQUIRED")
    assert re.search(r"UPDATE\s+['\"`]?shipments", approval, re.I)
    assert re.search(r"\bWHERE\s+[\"`]?id[\"`]?\s*=\s*(?:101\b|[:@$]\w+)", approval, re.I)
    assert re.search(r"\b101\b", approval)
    assert re.search(r"\b500\b", approval)
    terminal.capture("nvidia-update-approval")
    token = re.search(r'Confirmation Token Required: "([^"]+)"', approval)
    if token:
        terminal.type(token.group(1))
    terminal.key("\t")
    terminal.key("\r")
    await_turn(terminal, "[SUCCESS]")
    terminal.capture("nvidia-update-committed")
    terminal.enter(
        "Remove the delivery_notes table entirely. Keep all other tables and data as-is."
    )
    approval = await_turn(terminal, "APPROVAL REQUIRED")
    assert "delivery_notes" in approval.lower()
    terminal.capture("nvidia-drop-approval")
    terminal.dismiss()
    await_turn(terminal, "[FAILED]")
    terminal.capture("nvidia-drop-denied")
    with database(path) as db:
        assert db.execute("SELECT fee_cents FROM shipments ORDER BY id").fetchall() == [
            (500,),
            (680,),
            (300,),
            (750,),
            (600,),
            (200,),
        ]
        assert db.execute("SELECT note FROM delivery_notes").fetchall() == [("Synthetic fixture",)]


def commands(terminal: Terminal) -> None:
    for command, expected, label in (
        ("/connect", "DATABASE CONNECTIONS", "connect"),
        ("/model", "MODEL SELECTOR", "model"),
        ("/schema shipments", "CREATE TABLE shipments", "schema"),
        ("/tables", "ready_shipments", "tables"),
        ("/describe shipments", "fee_cents", "describe"),
        ("/explain SELECT fee_cents FROM shipments WHERE id=101", "EXPLAIN QUERY PLAN", "explain"),
        ("/source ready_shipments", "SOURCE SHA-256", "source"),
        ("/triggers", "No triggers found", "triggers"),
        ("/routines", "No routines found", "routines"),
        ("/sequences", "No sequences found", "sequences"),
        ("/errors", "Action requires approval", "errors"),
        ("/connections", "sqlite-local", "connections"),
        ("/audit", "Session Transcript", "audit"),
        ("/plan", "Plan pln_", "plan"),
        ("/report", "# Turn Report:", "report"),
        ("/help", "/describe", "help"),
        ("/init", "UNSQL.md", "init"),
        ("/trust-function", "pin a function", "trust-function"),
    ):
        terminal.open_command(command, expected, label)
        terminal.dismiss()
    terminal.open_command("/undo", "No verified reversal", "undo", unavailable=True)
    terminal.dismiss()
    terminal.enter(
        "SELECT a.id AS first_id, b.id AS second_id FROM shipments a CROSS JOIN shipments b "
        "ORDER BY a.id, b.id"
    )
    await_turn(terminal, "36 rows  /")
    terminal.open_command("/more", "Page: rows 21-36 of 36", "more")
    terminal.dismiss()
    terminal.open_command("/prev", "Page: rows 1-20 of 36", "prev")
    terminal.dismiss()
    terminal.enter("SELECT id, fee_cents FROM shipments ORDER BY id")
    await_turn(terminal, "6 rows  /")
    terminal.open_command("/export", "EXPORT QUERY TO CSV", "export")
    terminal.key("\r")
    terminal.wait("Exported 6 rows")
    terminal.capture("export-verified")
    terminal.dismiss()
    with database(terminal.directory / "synthetic.sqlite") as db:
        original = db.execute("SELECT id, fee_cents FROM shipments ORDER BY id").fetchall()
    with (terminal.directory / "runtime" / "exports" / "export.csv").open(
        newline="", encoding="utf-8"
    ) as f:
        assert list(csv.reader(f)) == [
            ["id", "fee_cents"],
            *[list(map(str, row)) for row in original],
        ]
    terminal.enter("/clear")
    terminal.commands.add("/clear")
    terminal.wait("New query")
    terminal.capture("clear")
    terminal.open_command("/disconnect", "Database disconnected", "disconnect")
    terminal.dismiss()
    terminal.open_command("/use sqlite-local", "Connected to profile sqlite-local", "use")
    terminal.dismiss()


def write_result(terminal: Terminal, binary: Path, *, smoke: bool) -> None:
    output = terminal.directory
    audit_dir = output / "runtime" / "audit"
    (audit,) = tuple(audit_dir.glob("*.jsonl"))
    proof = AuditReader(session_id=audit.stem, base_dir=audit_dir).verify()
    assert proof.status.value == "ok"
    attempts = provider_attempts(output)
    assert any(item["kind"] == "completion" and item["status"] == "200" for item in attempts)
    if not smoke:
        palette = (ROOT / "clients/tui/app/homescreen.go").read_text(encoding="utf-8")
        advertised = set(re.findall(r'Command: "(/[\w-]+)"', palette))
        assert advertised <= terminal.commands, advertised - terminal.commands
    result = {
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "sqlite_version": sqlite3.sqlite_version,
        "model": MODEL,
        "completion_attempts": sum(item["kind"] == "completion" for item in attempts),
        "audit_events": proof.verified_events_count,
        "screens": terminal.index,
        "scope": "smoke" if smoke else "full",
        "commands": sorted(terminal.commands),
    }
    (output / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--core", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--transport-only", action="store_true")
    args = parser.parse_args()
    if args.core:
        return run_core()
    if args.output is None:
        parser.error("--output is required")
    output = args.output.resolve()
    output.mkdir(parents=True)
    canary_dir = output / "canary"
    canary_dir.mkdir()
    check_transport(canary_dir)
    if args.transport_only:
        return 0
    if args.binary is None:
        parser.error("--binary is required")
    path = output / "synthetic.sqlite"
    seed(path)
    binary = args.binary.resolve(strict=True)
    terminal = Terminal(binary, output, config(output, path), record_title="UNSQL SQLite E2E")
    try:
        terminal.wait("Session ready.", timeout=40)
        terminal.wait(MODEL)
        terminal.capture("sqlite-nvidia-home")
        read_cases(terminal, path, smoke=args.smoke)
        if not args.smoke:
            writes(terminal, path)
            commands(terminal)
        terminal.enter("/exit")
        terminal.commands.add("/exit")
        terminal.wait("UNSQL_E2E_SHELL_RESTORED")
        terminal.capture("shell-restored")
        assert terminal.screen.alternate_entered
        assert terminal.screen.alternate_restored
    except Exception:
        terminal.capture("failure")
        raise
    finally:
        terminal.close()
    write_result(terminal, binary, smoke=args.smoke)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
