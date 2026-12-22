"""Test utilities, deterministic fake provider, failure server, and live ledger (D-40, D-88, D-166).

Enforces:
- Deterministic, offline execution for unit & contract testing (D-88).
- Loopback HTTP fault injection simulating 429, 503, 401, timeouts, and SSE streams.
- Live call ledger tracking daily caps and call budgets (D-166).
"""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from unsql.domain.redaction import Redactor
from unsql.providers.base import ProviderAdapter
from unsql.providers.contracts import (
    FinishReason,
    GenerationRequest,
    ProviderCapabilities,
    ProviderResponse,
    StreamEvent,
    StreamEventType,
    TokenUsage,
)


class ScriptedProvider(ProviderAdapter):
    """Deterministic in-memory provider for unit tests and CI (D-88)."""

    def __init__(
        self,
        provider_name: str = "scripted",
        model_name: str = "scripted-model",
        capabilities: ProviderCapabilities | None = None,
    ) -> None:
        self.provider_name = provider_name
        self.model_name = model_name
        self.capabilities = capabilities or ProviderCapabilities(
            supports_structured_output=True,
            supports_json_mode=True,
            supports_tools=True,
            supports_streaming=True,
            max_context_tokens=128000,
            max_output_tokens=4096,
        )
        self.requests: list[GenerationRequest] = []
        self._responses: list[ProviderResponse | Exception] = []
        self._stream_sequences: list[list[str]] = []

    def queue_response(
        self,
        content: str,
        finish_reason: FinishReason = FinishReason.STOP,
        prompt_tokens: int = 10,
        completion_tokens: int = 5,
        model: str | None = None,
    ) -> None:
        """Queue a pre-canned response for the next generate() call."""
        resp = ProviderResponse(
            content=content,
            finish_reason=finish_reason,
            usage=TokenUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
                estimated=False,
            ),
            model=model or self.model_name,
        )
        self._responses.append(resp)

    def queue_error(self, exc: Exception) -> None:
        """Queue an exception to be raised on the next generate() call."""
        self._responses.append(exc)

    def queue_stream_chunks(self, chunks: list[str]) -> None:
        """Queue a sequence of string chunks for the next stream() call."""
        self._stream_sequences.append(chunks)

    def generate(self, request: GenerationRequest) -> ProviderResponse:
        """Record the request and return the next queued response or raise an error."""
        self.requests.append(request)
        if not self._responses:
            # Fallback canned empty response if queue exhausted
            return ProviderResponse(
                content="",
                finish_reason=FinishReason.STOP,
                usage=TokenUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
                model=self.model_name,
            )

        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def stream(self, request: GenerationRequest) -> Iterator[StreamEvent]:
        """Record the request and yield queued stream tokens."""
        self.requests.append(request)
        chunks = self._stream_sequences.pop(0) if self._stream_sequences else [""]
        for chunk in chunks:
            yield StreamEvent(
                event_type=StreamEventType.TEXT_DELTA,
                delta=chunk,
            )
        yield StreamEvent(
            event_type=StreamEventType.FINISH,
            finish_reason=FinishReason.STOP,
        )


class _FaultHandler(BaseHTTPRequestHandler):
    """Internal HTTP request handler serving configured responses."""

    def log_message(self, format: str, *args: Any) -> None:
        """Silence stdlib HTTP server console logging in tests."""
        return

    def do_POST(self) -> None:
        server: LocalHTTPFailureServer = self.server  # type: ignore[assignment]
        if server.delay_seconds > 0:
            time.sleep(server.delay_seconds)

        # Read incoming payload to prevent connection reset
        content_len = int(self.headers.get("Content-Length", 0))
        if content_len > 0:
            _ = self.rfile.read(content_len)

        self.send_response(server.status_code)
        for k, v in server.response_headers.items():
            self.send_header(k, v)
        if "Content-Type" not in server.response_headers:
            self.send_header("Content-Type", "application/json")
        self.end_headers()

        body_bytes = server.response_body
        self.wfile.write(body_bytes)


class LocalHTTPFailureServer(HTTPServer):
    """Local loopback HTTP server for deterministic fault injection (D-88)."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        super().__init__((host, port), _FaultHandler)
        self.status_code: int = 200
        self.response_body: bytes = b'{"status": "ok"}'
        self.response_headers: dict[str, str] = {}
        self.delay_seconds: float = 0.0
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        """Return base URL of the running loopback server."""
        actual_port = self.server_port
        return f"http://127.0.0.1:{actual_port}"

    def set_response(
        self,
        status_code: int = 200,
        body: Any = None,
        headers: dict[str, str] | None = None,
        delay_seconds: float = 0.0,
    ) -> None:
        """Configure the response that subsequent requests will receive."""
        self.status_code = status_code
        self.delay_seconds = delay_seconds
        self.response_headers = headers or {}

        if body is None:
            self.response_body = b""
        elif isinstance(body, bytes):
            self.response_body = body
        elif isinstance(body, str):
            self.response_body = body.encode("utf-8")
        else:
            self.response_body = json.dumps(body).encode("utf-8")

    def __enter__(self) -> LocalHTTPFailureServer:
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()
        # Ensure server socket is ready
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(2.0)
        sock.connect((self.server_name, self.server_port))
        sock.close()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.shutdown()
        self.server_close()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)


class LiveCallLedger:
    """Persistent call ledger enforcing rate limits and daily call caps (D-166)."""

    def __init__(
        self,
        ledger_path: Path | str | None = None,
        max_openrouter_daily: int = 45,
    ) -> None:
        if ledger_path is None:
            self.path = Path(".unsql-local/live-calls.json")
        else:
            self.path = Path(ledger_path)
        self.max_openrouter_daily = max_openrouter_daily
        self._state: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        today_str = date.today().isoformat()
        if not self.path.exists():
            return {
                "date": today_str,
                "openrouter": {"count": 0, "calls": []},
                "nvidia": {"count": 0, "calls": []},
            }
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    if data.get("date") != today_str:
                        return {
                            "date": today_str,
                            "openrouter": {"count": 0, "calls": []},
                            "nvidia": {"count": 0, "calls": []},
                        }
                    return data
                return {
                    "date": today_str,
                    "openrouter": {"count": 0, "calls": []},
                    "nvidia": {"count": 0, "calls": []},
                }
        except (json.JSONDecodeError, OSError):
            return {
                "date": today_str,
                "openrouter": {"count": 0, "calls": []},
                "nvidia": {"count": 0, "calls": []},
            }

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Redact any accidental credential leaks in ledger
        clean_text = Redactor().scrub_string(json.dumps(self._state, indent=2))
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(clean_text, encoding="utf-8")
        tmp.replace(self.path)

    def can_call(self, provider: str) -> bool:
        """Check if provider call is permitted under daily caps (D-166)."""
        prov_key = provider.lower()
        if prov_key == "openrouter":
            current_count = self._state.get("openrouter", {}).get("count", 0)
            return bool(current_count < self.max_openrouter_daily)
        return True

    def get_call_count(self, provider: str) -> int:
        """Return call count today for the given provider."""
        return int(self._state.get(provider.lower(), {}).get("count", 0))

    def record_call(self, provider: str, model: str) -> None:
        """Record an executed live call in the daily ledger."""
        prov_key = provider.lower()
        if prov_key not in self._state:
            self._state[prov_key] = {"count": 0, "calls": []}

        self._state[prov_key]["count"] = int(self._state[prov_key]["count"]) + 1
        call_entry = {
            "model": model,
            "timestamp": datetime.now(UTC).isoformat(),
        }
        self._state[prov_key]["calls"].append(call_entry)
        self._save()
