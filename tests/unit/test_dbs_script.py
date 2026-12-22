"""Unit tests for scripts/dbs.py test container harness (Packet 7.0, D-113, D-114)."""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock

from scripts.dbs import (
    check_docker_available,
    clean_containers,
    down_containers,
    get_test_containers,
    status_containers,
    up_profile,
)


def test_docker_available_true() -> None:
    """check_docker_available returns True when docker version exits 0."""
    ret: subprocess.CompletedProcess[str] = subprocess.CompletedProcess(
        args=["docker", "version"], returncode=0
    )
    runner = MagicMock(return_value=ret)
    assert check_docker_available(runner) is True


def test_docker_available_false_on_error() -> None:
    """check_docker_available returns False when docker version fails or is missing."""
    ret: subprocess.CompletedProcess[str] = subprocess.CompletedProcess(
        args=["docker", "version"], returncode=1
    )
    runner = MagicMock(return_value=ret)
    assert check_docker_available(runner) is False

    runner_missing = MagicMock(side_effect=FileNotFoundError("No docker"))
    assert check_docker_available(runner_missing) is False


def test_up_profile_rejects_invalid_profile() -> None:
    """up_profile rejects profiles not in VALID_PROFILES."""
    runner = MagicMock()
    code = up_profile("invalid_profile_name", runner=runner)
    assert code == 1
    runner.assert_not_called()


def test_up_profile_fails_if_docker_unavailable() -> None:
    """up_profile aborts if docker is unavailable."""
    ret: subprocess.CompletedProcess[str] = subprocess.CompletedProcess(
        args=["docker", "version"], returncode=1
    )
    runner = MagicMock(return_value=ret)
    code = up_profile("core", runner=runner)
    assert code == 1


def test_up_profile_enforces_one_profile_at_a_time() -> None:
    """up_profile fails if another profile is already running (D-114)."""

    def fake_runner(cmd, **kwargs):
        if cmd == ["docker", "version"]:
            return subprocess.CompletedProcess(args=cmd, returncode=0)
        if "ps" in cmd:
            json_line = (
                '{"ID":"123","Image":"mssql","Status":"Up 2 hours",'
                '"Labels":"com.unsql.test=true,com.unsql.profile=mssql"}'
            )
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=json_line)
        return subprocess.CompletedProcess(args=cmd, returncode=0)

    runner = MagicMock(side_effect=fake_runner)
    code = up_profile("core", runner=runner)
    assert code == 1


def test_up_profile_invokes_compose_up_on_core() -> None:
    """up_profile runs compose with correct profile flags."""

    def fake_runner(cmd, **kwargs):
        if cmd == ["docker", "version"]:
            return subprocess.CompletedProcess(args=cmd, returncode=0)
        if "ps" in cmd:
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="")
        return subprocess.CompletedProcess(args=cmd, returncode=0)

    runner = MagicMock(side_effect=fake_runner)
    code = up_profile("core", runner=runner)
    assert code == 0

    compose_calls = [call for call in runner.call_args_list if "compose" in call[0][0]]
    assert len(compose_calls) == 1
    args = compose_calls[0][0][0]
    assert "--profile" in args
    assert "core" in args
    assert "up" in args


def test_down_containers_invokes_compose_down() -> None:
    """down_containers invokes docker compose down."""

    def fake_runner(cmd, **kwargs):
        if cmd == ["docker", "version"]:
            return subprocess.CompletedProcess(args=cmd, returncode=0)
        return subprocess.CompletedProcess(args=cmd, returncode=0)

    runner = MagicMock(side_effect=fake_runner)
    code = down_containers(runner=runner)
    assert code == 0

    compose_calls = [call for call in runner.call_args_list if "compose" in call[0][0]]
    assert len(compose_calls) == 1
    args = compose_calls[0][0][0]
    assert "--profile" in args
    assert "down" in args


def test_status_containers_uses_filter() -> None:
    """status_containers filters only com.unsql.test=true labelled containers."""

    def fake_runner(cmd, **kwargs):
        if cmd == ["docker", "version"]:
            return subprocess.CompletedProcess(args=cmd, returncode=0)
        if "ps" in cmd:
            json_line = (
                '{"ID":"123","Image":"postgres:16.8-alpine","Status":"Up 1 minute",'
                '"Labels":"com.unsql.test=true,com.unsql.profile=core","Ports":"5432",'
                '"Names":"unsql-test-postgres"}\n'
                '{"ID":"456","Image":"other","Status":"Up 1 minute",'
                '"Labels":"other=label","Ports":"8080","Names":"other-container"}'
            )
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=json_line)
        return subprocess.CompletedProcess(args=cmd, returncode=0)

    runner = MagicMock(side_effect=fake_runner)
    containers = get_test_containers(runner=runner)
    assert len(containers) == 1
    assert containers[0]["Names"] == "unsql-test-postgres"

    code = status_containers(runner=runner)
    assert code == 0


def test_clean_containers_removes_volumes() -> None:
    """clean_containers invokes compose down with volume purge."""

    def fake_runner(cmd, **kwargs):
        if cmd == ["docker", "version"]:
            return subprocess.CompletedProcess(args=cmd, returncode=0)
        return subprocess.CompletedProcess(args=cmd, returncode=0)

    runner = MagicMock(side_effect=fake_runner)
    code = clean_containers(runner=runner)
    assert code == 0

    compose_calls = [call for call in runner.call_args_list if "compose" in call[0][0]]
    args = compose_calls[0][0][0]
    assert "down" in args
    assert "-v" in args
