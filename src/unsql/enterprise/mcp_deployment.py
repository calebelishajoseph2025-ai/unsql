"""Self-hosted MCP deployment server with HTTP transport and bearer auth (Packet 16.5, D-109).

Rules:
- Streamable HTTP transport behind bearer authentication.
- Disabled by default; requires explicit enablement in enterprise configuration.
- Health probe endpoint at /healthz without leaking credentials.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from typing import Any
from urllib.parse import urlparse


@dataclass(frozen=True)
class MCPDeploymentConfig:
    host: str = "127.0.0.1"
    port: int = 8080
    auth_token: str = ""
    enabled: bool = False


class MCPDeploymentRequestHandler(BaseHTTPRequestHandler):
    config: MCPDeploymentConfig

    def do_GET(self) -> None:
        parsed_url = urlparse(self.path)
        if parsed_url.path == "/healthz":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status": "ok", "mcp_enabled": true}\n')
            return

        self.send_response(404)
        self.end_headers()

    def do_POST(self) -> None:
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length).decode("utf-8") if content_length > 0 else ""

        if not self.config.enabled:
            self.send_response(403)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error": "Self-hosted MCP deployment is disabled by default"}\n')
            return

        auth_header = self.headers.get("Authorization", "")
        expected = f"Bearer {self.config.auth_token}"
        if not self.config.auth_token or auth_header != expected:
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error": "Unauthorized"}\n')
            return

        parsed_url = urlparse(self.path)
        if parsed_url.path == "/mcp/v1/rpc":
            try:
                rpc_req = json.loads(body)
                rpc_resp = {
                    "jsonrpc": "2.0",
                    "id": rpc_req.get("id"),
                    "result": {
                        "serverInfo": {"name": "unsql-mcp-enterprise", "version": "0.1.0"},
                        "capabilities": {"tools": True},
                    },
                }
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(rpc_resp).encode("utf-8") + b"\n")
            except Exception as exc:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(exc)}).encode("utf-8") + b"\n")
            return

        self.send_response(404)
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        pass
