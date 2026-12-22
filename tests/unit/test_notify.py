"""Unit tests for scripts/notify.py (D-52, D-149, D-161)."""

from __future__ import annotations

import io
import json
import subprocess
from unittest.mock import MagicMock, patch

import pytest

import scripts.notify as notify_mod


def test_clean_strips_control_characters_and_truncates() -> None:
    text = "Hello\x00\x08World\nThis   is   a   test"
    cleaned = notify_mod.clean(text, 20)
    assert "\x00" not in cleaned
    assert "   " not in cleaned
    assert len(cleaned) <= 20
    assert cleaned.endswith("…")


def test_clean_short_text() -> None:
    text = "Simple notification"
    assert notify_mod.clean(text, 50) == "Simple notification"


@patch("scripts.notify._try_os_notifier")
def test_notify_success(mock_try_os: MagicMock, tmp_path: pytest.TempPathFactory) -> None:
    mock_try_os.return_value = ("windows-toast", True, "")
    res = notify_mod.notify("Test Title", "Test Message", level="info")
    assert res["ok"] is True
    assert res["method"] == "windows-toast"
    assert res["title"] == "Test Title"
    assert res["level"] == "info"


@patch("scripts.notify._try_os_notifier")
@patch("scripts.notify._fallback")
def test_notify_failure_falls_back(mock_fallback: MagicMock, mock_try_os: MagicMock) -> None:
    mock_try_os.return_value = ("windows", False, "failed to send")
    mock_fallback.return_value = "terminal-fallback"

    res = notify_mod.notify("Fail Title", "Fail Message", level="warn")
    assert res["ok"] is False
    assert res["method"] == "terminal-fallback"
    mock_fallback.assert_called_once_with("Fail Title", "Fail Message")


def test_fallback_writes_to_stderr() -> None:
    stderr_capture = io.StringIO()
    with patch("sys.stderr", stderr_capture):
        method = notify_mod._fallback("Title", "Msg")
    assert method == "terminal-fallback"
    output = stderr_capture.getvalue()
    assert "\a" in output
    assert "[UNSQL NOTIFY] Title - Msg" in output


@patch("subprocess.run")
def test_run_subprocess_success(mock_sub: MagicMock) -> None:
    mock_proc = MagicMock()
    mock_proc.returncode = 0
    mock_proc.stdout = "OK"
    mock_proc.stderr = ""
    mock_sub.return_value = mock_proc

    ok, detail = notify_mod._run(["cmd.exe", "/c", "echo", "test"])
    assert ok is True
    assert detail == "OK"


@patch("subprocess.run")
def test_run_subprocess_exception_handled(mock_sub: MagicMock) -> None:
    mock_sub.side_effect = subprocess.SubprocessError("Process failed")
    ok, detail = notify_mod._run(["nonexistent_cmd"])
    assert ok is False
    assert "SubprocessError: Process failed" in detail


@patch("scripts.notify.notify")
def test_main_cli_success(mock_notify: MagicMock) -> None:
    mock_notify.return_value = {
        "method": "windows-toast",
        "ok": True,
        "detail": "",
        "title": "Cli Title",
        "level": "info",
    }
    stdout_capture = io.StringIO()
    with patch("sys.stdout", stdout_capture):
        code = notify_mod.main(["--title", "Cli Title", "--message", "Cli Msg", "--level", "info"])
    assert code == 0
    data = json.loads(stdout_capture.getvalue())
    assert data["ok"] is True


@patch("scripts.notify.notify")
def test_main_cli_strict_fails_on_fallback(mock_notify: MagicMock) -> None:
    mock_notify.return_value = {
        "method": "terminal-fallback",
        "ok": False,
        "detail": "Failed",
        "title": "Strict Title",
        "level": "error",
    }
    stdout_capture = io.StringIO()
    with patch("sys.stdout", stdout_capture):
        code = notify_mod.main(
            ["--title", "Strict Title", "--message", "Msg", "--level", "error", "--strict"]
        )
    assert code == 1


# --- D-161 Hardening Tests ---


@patch("scripts.notify._try_os_notifier")
def test_notify_refuses_credential_shaped_title(mock_try_os: MagicMock) -> None:
    """notify() must refuse a credential-shaped title without calling OS (D-161)."""
    res = notify_mod.notify("Key: AKIAIOSFODNN7EXAMPLE", "Normal message")
    assert res["method"] == "refused"
    assert res["ok"] is False
    assert "refused" in str(res["detail"])
    mock_try_os.assert_not_called()


@patch("scripts.notify._try_os_notifier")
def test_notify_refuses_credential_shaped_message(mock_try_os: MagicMock) -> None:
    """notify() must refuse a credential-shaped message without calling OS (D-161)."""
    res = notify_mod.notify("Normal Title", "Token: sk-1234567890abcdef1234567890")
    assert res["method"] == "refused"
    assert res["ok"] is False
    assert "refused" in str(res["detail"])
    mock_try_os.assert_not_called()


@patch("scripts.notify._try_os_notifier")
def test_notify_scrubs_dsn_password(mock_try_os: MagicMock) -> None:
    """notify() scrubs DSN passwords before calling the OS (D-161)."""
    mock_try_os.return_value = ("windows-toast", True, "")
    res = notify_mod.notify(
        "DB connected",
        "Connected to postgres://user:secret12345!@localhost/mydb",
    )
    assert res["ok"] is True
    # Verify the OS notifier received the scrubbed string
    call_args = mock_try_os.call_args[0]
    called_message = call_args[1]
    assert "secret12345!" not in called_message
    assert "[REDACTED]" in called_message


@patch("scripts.notify._try_os_notifier")
def test_negative_control_naive_notify_leaks_credential(mock_try_os: MagicMock) -> None:
    """Negative control: without D-161 refusal, a credential-shaped message reaches the OS."""

    def naive_notify(title: str, message: str) -> dict[str, object]:
        # Naive implementation without D-161 check
        clean_title = notify_mod.clean(title, notify_mod.MAX_TITLE)
        clean_message = notify_mod.clean(message, notify_mod.MAX_MESSAGE)
        method, ok, detail = mock_try_os(clean_title, clean_message)
        return {"method": method, "ok": ok, "detail": detail}

    mock_try_os.return_value = ("windows-toast", True, "")
    # Naive notify passes the AWS key straight to the OS
    naive_res = naive_notify("Title", "Key: AKIAIOSFODNN7EXAMPLE")
    assert naive_res["ok"] is True
    called_msg = mock_try_os.call_args[0][1]
    assert "AKIAIOSFODNN7EXAMPLE" in called_msg, "Naive implementation leaked the credential"

    mock_try_os.reset_mock()

    # In contrast, real notify() refuses it immediately
    real_res = notify_mod.notify("Title", "Key: AKIAIOSFODNN7EXAMPLE")
    assert real_res["method"] == "refused"
    mock_try_os.assert_not_called()


@pytest.mark.parametrize("fake_platform", ["win32", "darwin", "linux"])
def test_notify_refusal_across_all_platforms(fake_platform: str) -> None:
    """notify() never invokes any platform subprocess when text is credential-shaped."""
    with patch("sys.platform", fake_platform), patch("subprocess.run") as mock_sub:
        res = notify_mod.notify("Alert", "nvapi-1234567890abcdef1234567890abcdef")
        assert res["method"] == "refused"
        assert res["ok"] is False
        mock_sub.assert_not_called()
