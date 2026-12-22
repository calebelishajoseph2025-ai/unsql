#!/usr/bin/env python3
"""UNSQL Test Database Container Management Tool (Packet 7.0, D-113, D-114).

Manages ephemeral test database containers in tests/docker/.
Enforces:
- Verifies docker version first; refuses to run if Docker is unavailable.
- Touches ONLY resources labelled com.unsql.test=true.
- Runs strictly ONE profile at a time.
- Uses pinned images and publishes strictly to 127.0.0.1.
- Never installs or reconfigures Docker, WSL, or Windows features.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

# Allowed profiles across roadmap phases
VALID_PROFILES = {"core", "mssql", "db2", "clickhouse"}

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = REPO_ROOT / "tests" / "docker" / "compose.yaml"
ENV_FILE = REPO_ROOT / "tests" / "docker" / ".env"
LABEL_FILTER = "label=com.unsql.test=true"


def check_docker_available(runner: Any = subprocess.run) -> bool:
    """Verify docker client and daemon are operational."""
    try:
        proc = runner(
            ["docker", "version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        return bool(proc.returncode == 0)
    except (FileNotFoundError, OSError):
        return False


def get_test_containers(runner: Any = subprocess.run) -> list[dict[str, Any]]:
    """Query all containers with label com.unsql.test=true."""
    proc = runner(
        [
            "docker",
            "ps",
            "-a",
            "--format",
            "json",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return []

    containers = []
    for raw_line in proc.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
            labels = data.get("Labels", "")
            if isinstance(labels, str):
                if "com.unsql.test=true" in labels:
                    containers.append(data)
            elif isinstance(labels, dict) and labels.get("com.unsql.test") == "true":
                containers.append(data)
        except json.JSONDecodeError:
            continue
    return containers


def up_profile(profile: str, runner: Any = subprocess.run) -> int:
    """Start services for the specified profile, enforcing one profile at a time."""
    if profile not in VALID_PROFILES:
        allowed = ", ".join(sorted(VALID_PROFILES))
        print(f"Error: Invalid profile '{profile}'. Allowed profiles: {allowed}", file=sys.stderr)
        return 1

    if not check_docker_available(runner):
        print(
            "Error: Docker is not available or the daemon is not running.",
            file=sys.stderr,
        )
        return 1

    # Check if a different profile's containers are already running
    containers = get_test_containers(runner)
    running = [
        c for c in containers if "Up" in c.get("Status", "") or "running" in c.get("State", "")
    ]
    for c in running:
        labels_str = c.get("Labels", "")
        if "com.unsql.profile=" in labels_str:
            for part in labels_str.split(","):
                if part.startswith("com.unsql.profile="):
                    curr_prof = part.split("=", 1)[1]
                    if curr_prof != profile:
                        print(
                            f"Error: Profile '{curr_prof}' is currently running. "
                            "UNSQL strictly allows only ONE profile at a time (D-114). "
                            f"Run 'python scripts/dbs.py down' before starting '{profile}'.",
                            file=sys.stderr,
                        )
                        return 1

    cmd = [
        "docker",
        "compose",
        "-f",
        str(COMPOSE_FILE),
    ]
    if ENV_FILE.exists():
        cmd.extend(["--env-file", str(ENV_FILE)])
    cmd.extend(["--profile", profile, "up", "-d", "--wait"])

    print(f"Starting test database profile '{profile}'...")
    res = runner(cmd, check=False)
    return int(res.returncode)


def down_containers(runner: Any = subprocess.run) -> int:
    """Stop and remove all containers for tests/docker/compose.yaml."""
    if not check_docker_available(runner):
        print(
            "Error: Docker is not available or the daemon is not running.",
            file=sys.stderr,
        )
        return 1

    cmd = [
        "docker",
        "compose",
        "-f",
        str(COMPOSE_FILE),
    ]
    if ENV_FILE.exists():
        cmd.extend(["--env-file", str(ENV_FILE)])
    cmd.extend(["--profile", "*", "down", "--remove-orphans"])

    print("Stopping test database containers...")
    res = runner(cmd, check=False)
    return int(res.returncode)


def status_containers(runner: Any = subprocess.run, as_json: bool = False) -> int:
    """Display status of all test database containers."""
    if not check_docker_available(runner):
        print(
            "Error: Docker is not available or the daemon is not running.",
            file=sys.stderr,
        )
        return 1

    containers = get_test_containers(runner)
    if as_json:
        print(json.dumps(containers, indent=2))
        return 0

    if not containers:
        print("No UNSQL test database containers found (filter: com.unsql.test=true).")
        return 0

    print(f"{'CONTAINER ID':<15} {'IMAGE':<25} {'STATUS':<20} {'PORTS':<30} {'NAMES':<20}")
    print("-" * 110)
    for c in containers:
        cid = c.get("ID", "")[:12]
        img = c.get("Image", "")[:24]
        status = c.get("Status", "")[:19]
        ports = c.get("Ports", "")[:29]
        names = c.get("Names", "")[:19]
        print(f"{cid:<15} {img:<25} {status:<20} {ports:<30} {names:<20}")
    return 0


def clean_containers(runner: Any = subprocess.run) -> int:
    """Stop test containers and purge associated test volumes."""
    if not check_docker_available(runner):
        print(
            "Error: Docker is not available or the daemon is not running.",
            file=sys.stderr,
        )
        return 1

    cmd = [
        "docker",
        "compose",
        "-f",
        str(COMPOSE_FILE),
    ]
    if ENV_FILE.exists():
        cmd.extend(["--env-file", str(ENV_FILE)])
    cmd.extend(["--profile", "*", "down", "-v", "--remove-orphans"])

    print("Cleaning test containers, volumes, and networks...")
    res = runner(cmd, check=False)
    return int(res.returncode)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="UNSQL Test Database Container Harness (Packet 7.0, D-113, D-114)"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    up_parser = subparsers.add_parser("up", help="Start test database containers for a profile")
    up_parser.add_argument(
        "profile",
        choices=sorted(VALID_PROFILES),
        help="Database profile to launch",
    )

    subparsers.add_parser("down", help="Stop all test database containers")

    status_parser = subparsers.add_parser("status", help="Show status of test database containers")
    status_parser.add_argument("--json", action="store_true", help="Output status as JSON")

    subparsers.add_parser("clean", help="Stop and purge test database containers and volumes")

    args = parser.parse_args()

    if args.command == "up":
        return up_profile(args.profile)
    if args.command == "down":
        return down_containers()
    if args.command == "status":
        return status_containers(as_json=args.json)
    if args.command == "clean":
        return clean_containers()
    return 0


if __name__ == "__main__":
    sys.exit(main())
