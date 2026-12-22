"""Plugin Sandbox & Out-of-Process Execution Runtime (Packet 12.9, D-103).

Enforces:
- Manifest SHA-256 user-pin verification (fails closed on mismatch).
- Out-of-process isolation over stdio JSON-RPC.
- Scrubbed environment (all keys containing secret/key/token/pass/dsn stripped).
- Clean enable/disable and fail-closed timeout handling.
"""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any

from unsql.domain.errors import ErrorCode, PolicyError
from unsql.events.bus import Event, EventBus
from unsql.plugins.contracts import PluginManifest, PluginRunner

_SENSITIVE_ENV_SUBSTRINGS = (
    "KEY",
    "SECRET",
    "PASS",
    "TOKEN",
    "CRED",
    "AUTH",
    "DSN",
    "URL",
)


class SubprocessPluginRunner(PluginRunner):
    """Executes external plugin process over stdio JSON-RPC."""

    def run_rpc(
        self,
        manifest: PluginManifest,
        method: str,
        params: dict[str, Any],
        clean_env: dict[str, str],
        timeout_seconds: float = 10.0,
    ) -> dict[str, Any]:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params,
        }
        raw_in = json.dumps(payload)
        try:
            proc = subprocess.Popen(  # noqa: S603
                manifest.entrypoint,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=clean_env,
                text=True,
            )
            stdout, stderr = proc.communicate(input=raw_in, timeout=timeout_seconds)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"Plugin '{manifest.id}' process exited with code "
                    f"{proc.returncode}: {stderr.strip()}"
                )
            return json.loads(stdout.strip())
        except subprocess.TimeoutExpired as exc:
            proc.kill()
            msg = f"Plugin '{manifest.id}' timed out after {timeout_seconds}s"
            raise TimeoutError(msg) from exc
        except Exception as exc:
            raise RuntimeError(f"Plugin '{manifest.id}' RPC error: {exc}") from exc


class PluginSandbox:
    """Manages plugin execution, environment isolation, and cryptographic pinning."""

    def __init__(
        self,
        runner: PluginRunner | None = None,
        pinned_hashes: dict[str, str] | None = None,
        event_bus: EventBus | None = None,
    ) -> None:
        self.runner = runner or SubprocessPluginRunner()
        self.pinned_hashes: dict[str, str] = dict(pinned_hashes or {})
        self.event_bus = event_bus

    def pin_plugin_hash(self, plugin_id: str, sha256_hash: str) -> None:
        """Register or update operator-pinned hash for a plugin."""
        self.pinned_hashes[plugin_id] = sha256_hash.strip().lower()

    def invoke(  # noqa: PLR0913, PLR0917
        self,
        manifest: PluginManifest,
        method: str,
        params: dict[str, Any] | None = None,
        host_env: dict[str, str] | None = None,
        timeout_seconds: float = 10.0,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """Invoke a plugin method inside isolated environment with pin verification (D-103)."""
        # 1. State check
        if not manifest.enabled:
            raise PolicyError(
                message=f"Plugin '{manifest.id}' is disabled or uninstalled (D-103)",
                error_code=ErrorCode.POLICY_DENIED,
            )

        # 2. Cryptographic pin check
        pinned = self.pinned_hashes.get(manifest.id)
        if pinned is not None and pinned.lower() != manifest.sha256.lower():
            raise PolicyError(
                message=(
                    f"Plugin '{manifest.id}' SHA-256 mismatch (pinned: '{pinned}', "
                    f"actual: '{manifest.sha256}'): possible tampering detected (D-103)"
                ),
                error_code=ErrorCode.POLICY_DENIED,
            )

        # 3. Environment sanitization
        clean_env = self._scrub_environment(host_env)

        # 4. Out-of-process RPC execution
        arguments = params or {}
        try:
            response = self.runner.run_rpc(
                manifest=manifest,
                method=method,
                params=arguments,
                clean_env=clean_env,
                timeout_seconds=timeout_seconds,
            )
        except Exception as exc:
            if self.event_bus:
                self.event_bus.publish(
                    Event(
                        event_type="plugin.error",
                        payload={"plugin": manifest.id, "method": method, "error": str(exc)},
                        correlation_id=session_id or "ses_01HJ0000000000000000000000",
                        session_id=session_id or "ses_01HJ0000000000000000000000",
                    )
                )
            raise

        if self.event_bus:
            self.event_bus.publish(
                Event(
                    event_type="plugin.invoked",
                    payload={"plugin": manifest.id, "method": method},
                    correlation_id=session_id or "ses_01HJ0000000000000000000000",
                    session_id=session_id or "ses_01HJ0000000000000000000000",
                )
            )

        return response

    def _scrub_environment(self, host_env: dict[str, str] | None = None) -> dict[str, str]:
        """Strip all sensitive keys matching credential patterns from process environment."""
        source = dict(host_env if host_env is not None else os.environ)
        clean: dict[str, str] = {}
        for k, v in source.items():
            upper = k.upper()
            if any(sub in upper for sub in _SENSITIVE_ENV_SUBSTRINGS):
                continue
            clean[k] = v
        return clean
