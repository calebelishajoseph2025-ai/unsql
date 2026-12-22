"""Desktop notification helper for the UNSQL implementation agent (D-52).

Standard library only. Text is passed to the OS notifier through environment
variables or argv, never interpolated into a shell string. A notification
failure never fails the caller: the script exits 0 unless --strict is given.

Usage:
    python scripts/notify.py --title "UNSQL: Phase 3 finished" \
        --message "..." [--level info|warn|error] [--strict]

Prints one JSON line describing the method that was used, for evidence files.
Every attempt, successful or not, is also appended to
.unsql-local/notify.log (D-149), so a toast hidden by the operating system
(for example Windows Focus Assist) can still be confirmed after the fact.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

# Ensure src is in sys.path for direct script invocation (D-161)
_src_dir = str(Path(__file__).resolve().parent.parent / "src")
if _src_dir not in sys.path:
    sys.path.insert(0, _src_dir)

from unsql.domain.redaction import REDACTED, Redactor, is_credential_shaped  # noqa: E402

MAX_TITLE = 120
MAX_MESSAGE = 400
TIMEOUT_SECONDS = 20

# PowerShell type literals must stay on one line: a newline or a backtick
# continuation inside `[A, B, ContentType = ...]` makes PowerShell fail to parse
# (found on the first build of this project; packet 0.1 re-verifies it on this
# machine and saves the output under docs/evidence/). The lines below are therefore long in
# PowerShell but short in Python: adjacent string literals are concatenated by
# Python before PowerShell ever sees the script.
_TOAST_PS = "\n".join(
    [
        "$ErrorActionPreference = 'Stop'",
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications,"
        " ContentType = WindowsRuntime] | Out-Null",
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument,"
        " ContentType = WindowsRuntime] | Out-Null",
        "$t = [System.Security.SecurityElement]::Escape($env:UNSQL_NOTIFY_TITLE)",
        "$m = [System.Security.SecurityElement]::Escape($env:UNSQL_NOTIFY_MESSAGE)",
        "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument",
        "$xml.LoadXml(\"<toast><visual><binding template='ToastGeneric'>"
        '<text>$t</text><text>$m</text></binding></visual></toast>")',
        "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)",
        "$appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}"
        "\\WindowsPowerShell\\v1.0\\powershell.exe'",
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
        "$appId).Show($toast)",
    ]
)

_BALLOON_PS = "\n".join(
    [
        "$ErrorActionPreference = 'Stop'",
        "Add-Type -AssemblyName System.Windows.Forms",
        "Add-Type -AssemblyName System.Drawing",
        "$n = New-Object System.Windows.Forms.NotifyIcon",
        "$n.Icon = [System.Drawing.SystemIcons]::Information",
        "$n.Visible = $true",
        "$n.BalloonTipTitle = $env:UNSQL_NOTIFY_TITLE",
        "$n.BalloonTipText = $env:UNSQL_NOTIFY_MESSAGE",
        "$n.ShowBalloonTip(10000)",
        "Start-Sleep -Seconds 8",
        "$n.Dispose()",
    ]
)


def clean(text: str, limit: int) -> str:
    """Drop control characters, collapse whitespace, truncate."""
    printable = "".join(ch for ch in text if ch.isprintable() or ch.isspace())
    collapsed = " ".join(printable.split())
    if len(collapsed) > limit:
        collapsed = collapsed[: limit - 1].rstrip() + "…"
    return collapsed


def _is_wsl() -> bool:
    try:
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8").lower()
    except OSError:
        return False


def _run(cmd: list[str], env: dict[str, str] | None = None) -> tuple[bool, str]:
    try:
        # Fixed argv list, no shell. Every element is either a literal in this
        # module or a path resolved with shutil.which, never model or user
        # input, so ruff S603 does not apply.
        proc = subprocess.run(  # noqa: S603 - fixed argv, shell=False
            cmd,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
            env=env,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"{type(exc).__name__}: {exc}"
    detail = (proc.stderr or proc.stdout or "").strip()[:200]
    return proc.returncode == 0, detail


def _powershell(script: str, title: str, message: str) -> tuple[bool, str, str]:
    exe = shutil.which("powershell.exe") or shutil.which("powershell")
    if exe is None:
        return False, "powershell not found", ""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    env = dict(os.environ)
    env["UNSQL_NOTIFY_TITLE"] = title
    env["UNSQL_NOTIFY_MESSAGE"] = message
    if _is_wsl():
        existing = env.get("WSLENV", "")
        extra = "UNSQL_NOTIFY_TITLE:UNSQL_NOTIFY_MESSAGE"
        env["WSLENV"] = f"{existing}:{extra}" if existing else extra
    cmd = [
        exe,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-EncodedCommand",
        encoded,
    ]
    ok, detail = _run(cmd, env)
    return ok, detail, exe


def _try_os_notifier(title: str, message: str) -> tuple[str, bool, str]:  # noqa: PLR0911
    """Return (method, ok, detail) for the best available OS notifier.

    The early returns below are the platform dispatch and its fallback chain
    (toast, then balloon, then the caller decides on the terminal bell). That
    chain is what D-52 depends on, so it is kept flat and explicit rather than
    collapsed into a lookup table.
    """
    if sys.platform == "win32" or _is_wsl():
        ok, detail, _ = _powershell(_TOAST_PS, title, message)
        if ok:
            return "windows-toast", True, ""
        ok2, detail2, _ = _powershell(_BALLOON_PS, title, message)
        if ok2:
            return "windows-balloon", True, f"toast failed: {detail}"
        return "windows", False, f"toast: {detail}; balloon: {detail2}"
    if sys.platform == "darwin":
        osa = shutil.which("osascript")
        if osa is None:
            return "macos", False, "osascript not found"
        script = [
            "-e",
            "on run argv",
            "-e",
            "display notification (item 2 of argv) with title (item 1 of argv)",
            "-e",
            "end run",
        ]
        ok, detail = _run([osa, *script, title, message])
        return "macos-osascript", ok, detail
    sender = shutil.which("notify-send")
    if sender is None:
        return "linux", False, "notify-send not found"
    ok, detail = _run([sender, "--app-name=UNSQL", "--", title, message])
    return "linux-notify-send", ok, detail


def _fallback(title: str, message: str) -> str:
    """Terminal bell plus a stderr line, used only when no OS notifier worked."""
    try:
        sys.stderr.write("\a")
        sys.stderr.write(f"[UNSQL NOTIFY] {title} - {message}\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass
    return "terminal-fallback"


def _log(  # noqa: PLR0913, PLR0917 - flat logging signature, clearer than a wrapper type
    title: str,
    message: str,
    level: str,
    method: str,
    ok: bool,
    detail: str,
) -> None:
    """Append one JSON line per attempt to the ignored local log (D-149)."""
    try:
        log_dir = Path(__file__).resolve().parent.parent / ".unsql-local"
        log_dir.mkdir(parents=True, exist_ok=True)
        entry = {
            "time": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "level": level,
            "title": title,
            "message": message,
            "method": method,
            "ok": ok,
            "detail": detail,
        }
        with (log_dir / "notify.log").open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
    except OSError:
        pass


def notify(title: str, message: str, level: str = "info") -> dict[str, object]:
    """Scrub and dispatch a desktop notification, refusing credential-shaped content (D-161)."""
    # Hardening against credential leakage (D-161)
    if is_credential_shaped(title) or is_credential_shaped(message):
        detail = "Notification refused: title or message contains credential-shaped text (D-161)"
        _log(REDACTED, REDACTED, level, "refused", False, detail)
        return {
            "method": "refused",
            "ok": False,
            "detail": detail,
            "title": REDACTED,
            "level": level,
        }

    redactor = Redactor()
    scrubbed_title = redactor.scrub_string(title)
    scrubbed_message = redactor.scrub_string(message)

    if is_credential_shaped(scrubbed_title) or is_credential_shaped(scrubbed_message):
        detail = "Notification refused: scrubbed text still contains credential-shaped text (D-161)"
        _log(REDACTED, REDACTED, level, "refused", False, detail)
        return {
            "method": "refused",
            "ok": False,
            "detail": detail,
            "title": REDACTED,
            "level": level,
        }

    clean_title = clean(scrubbed_title, MAX_TITLE)
    clean_message = clean(scrubbed_message, MAX_MESSAGE)
    method, ok, detail = _try_os_notifier(clean_title, clean_message)
    if not ok:
        method = _fallback(clean_title, clean_message)
    _log(clean_title, clean_message, level, method, ok, detail)
    return {"method": method, "ok": ok, "detail": detail, "title": clean_title, "level": level}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send a desktop notification.")
    parser.add_argument("--title", required=True)
    parser.add_argument("--message", required=True)
    parser.add_argument("--level", choices=("info", "warn", "error"), default="info")
    parser.add_argument("--strict", action="store_true", help="exit 1 if no OS notifier worked")
    args = parser.parse_args(argv)
    result = notify(args.title, args.message, args.level)
    sys.stdout.write(json.dumps(result, sort_keys=True, ensure_ascii=False) + "\n")
    if args.strict and not result["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
