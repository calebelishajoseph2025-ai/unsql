"""Centralized audit ingest reference server and SQLite store (Packet 16.4, D-109).

Rules:
- Built on stdlib http.server with a SQLite storage backend.
- Bearer-token authentication mapping to tenant ID.
- Per-session hash-chain verification on ingest (Phase 1 event contract).
- Tenant-isolated query and export endpoints.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from unsql.enterprise.identity import IdentityProvider


class CentralAuditStore:
    """Thread-safe SQLite storage for centralized multi-tenant audit events."""

    def __init__(self, db_path: Path | str = ":memory:") -> None:
        self._db_path = str(db_path)
        self._lock = threading.Lock()
        self._init_schema()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._get_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS central_audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    event_hash TEXT NOT NULL,
                    raw_event TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(tenant_id, session_id, seq)
                );
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tenant_sess "
                "ON central_audit_events(tenant_id, session_id);"
            )
            conn.commit()

    def ingest_session_events(
        self,
        tenant_id: str,
        session_id: str,
        events: list[dict[str, Any]],
    ) -> tuple[bool, str]:
        """Ingest a sequence of events for a session, validating hash-chain integrity."""
        if not events:
            return False, "No events provided"

        # Verify hash chain locally
        current_prev = "0" * 64
        for idx, ev in enumerate(events):
            expected_prev = ev.get("prev_hash")
            if expected_prev != current_prev:
                msg = (
                    f"Hash chain broken at event {idx}: "
                    f"expected prev {current_prev}, got {expected_prev}"
                )
                return False, msg

            # Validate event hash
            raw = json.dumps(ev.get("payload", {}), sort_keys=True, separators=(",", ":"))
            calc_hash = hashlib.sha256(f"{current_prev}{raw}".encode()).hexdigest()
            given_hash = ev.get("event_hash")
            if given_hash and given_hash != calc_hash:
                return (
                    False,
                    f"Event hash mismatch at seq {idx}: calculated {calc_hash}, given {given_hash}",
                )

            current_prev = given_hash or calc_hash

        with self._lock, self._get_connection() as conn:
            for idx, ev in enumerate(events):
                raw_json = json.dumps(ev, sort_keys=True)
                conn.execute(
                    """
                    INSERT INTO central_audit_events (
                        tenant_id, session_id, seq, event_type,
                        timestamp, prev_hash, event_hash, raw_event
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tenant_id,
                        session_id,
                        idx,
                        ev.get("event_type", "unknown"),
                        ev.get("timestamp", ""),
                        ev.get("prev_hash", "0" * 64),
                        ev.get("event_hash", current_prev),
                        raw_json,
                    ),
                )
            conn.commit()

        return True, "Ingested successfully"

    def query_sessions(self, tenant_id: str) -> list[str]:
        """Return distinct session IDs strictly for the requested tenant."""
        with self._lock, self._get_connection() as conn:
            query = (
                "SELECT DISTINCT session_id FROM central_audit_events "
                "WHERE tenant_id = ? ORDER BY session_id ASC"
            )
            rows = conn.execute(query, (tenant_id,)).fetchall()
            return [str(r["session_id"]) for r in rows]

    def get_session_events(self, tenant_id: str, session_id: str) -> list[dict[str, Any]]:
        """Retrieve full event log for a session, ensuring tenant scoping."""
        with self._lock, self._get_connection() as conn:
            query = (
                "SELECT raw_event FROM central_audit_events "
                "WHERE tenant_id = ? AND session_id = ? ORDER BY seq ASC"
            )
            rows = conn.execute(query, (tenant_id, session_id)).fetchall()
            return [json.loads(r["raw_event"]) for r in rows]


class CentralAuditRequestHandler(BaseHTTPRequestHandler):
    """HTTP Request handler for centralized audit ingest and query."""

    store: CentralAuditStore
    identity_provider: IdentityProvider

    def _authenticate(self) -> str | None:
        auth_header = self.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return None
        token = auth_header[7:].strip()
        ctx = self.identity_provider.authenticate(token)
        return ctx.tenant_id if ctx else None

    def do_POST(self) -> None:
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length).decode("utf-8") if content_length > 0 else ""

        tenant_id = self._authenticate()
        if not tenant_id:
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error": "Unauthorized"}\n')
            return

        parsed_url = urlparse(self.path)
        if parsed_url.path == "/api/v1/audit/ingest":
            try:
                data = json.loads(body)
                session_id = data["session_id"]
                events = data["events"]
                ok, msg = self.store.ingest_session_events(tenant_id, session_id, events)
                if ok:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    resp_data = {"status": "ok", "message": msg}
                    self.wfile.write(json.dumps(resp_data).encode("utf-8") + b"\n")
                else:
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"error": msg}).encode("utf-8") + b"\n")
            except Exception as exc:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(exc)}).encode("utf-8") + b"\n")
            return

        self.send_response(404)
        self.end_headers()

    def do_GET(self) -> None:
        tenant_id = self._authenticate()
        if not tenant_id:
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error": "Unauthorized"}\n')
            return

        parsed_url = urlparse(self.path)
        if parsed_url.path == "/api/v1/audit/sessions":
            sessions = self.store.query_sessions(tenant_id)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"sessions": sessions}).encode("utf-8") + b"\n")
            return

        if parsed_url.path == "/api/v1/audit/events":
            params = parse_qs(parsed_url.query)
            session_id = params.get("session_id", [""])[0]
            events = self.store.get_session_events(tenant_id, session_id)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            resp_payload = {"session_id": session_id, "events": events}
            self.wfile.write(json.dumps(resp_payload).encode("utf-8") + b"\n")
            return

        self.send_response(404)
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        pass  # Suppress console logging during tests
