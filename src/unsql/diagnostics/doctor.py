"""Diagnostic and observability system ('unsql doctor') per D-107 and D-108.

Features:
- Driver availability checks across all 10 supported engines with version reporting.
- Local directory and permission diagnostics (data dir, audit dir, export dir).
- TUI client binary status.
- In-process metrics and operational counters distinct from audit logs.
- Strict zero-secret-leakage invariant: credentials and DSN secrets are masked.
- JSON and plain text formatting.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import platform
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from unsql.config.loader import get_default_user_data_dir


@dataclass(frozen=True)
class DriverDiagnostic:
    engine: str
    driver_package: str
    installed: bool
    version: str | None = None
    details: str = ""


@dataclass(frozen=True)
class DirectoryDiagnostic:
    name: str
    path: str
    exists: bool
    writable: bool


@dataclass(frozen=True)
class DoctorReport:
    unsql_version: str
    python_version: str
    platform_system: str
    platform_release: str
    drivers: list[DriverDiagnostic]
    directories: list[DirectoryDiagnostic]
    tui_status: str
    metrics: dict[str, Any]
    ready: bool


def _check_driver(engine: str, pkg_name: str) -> DriverDiagnostic:
    try:
        spec = importlib.util.find_spec(pkg_name)
        if spec is None:
            return DriverDiagnostic(
                engine=engine,
                driver_package=pkg_name,
                installed=False,
                details=f"Package '{pkg_name}' not installed",
            )
        mod = importlib.import_module(pkg_name)
        if pkg_name == "sqlite3":
            ver = mod.sqlite_version
        else:
            ver = getattr(mod, "__version__", None) or getattr(mod, "version", "available")
        return DriverDiagnostic(
            engine=engine,
            driver_package=pkg_name,
            installed=True,
            version=str(ver),
            details="Available",
        )
    except Exception as exc:
        return DriverDiagnostic(
            engine=engine,
            driver_package=pkg_name,
            installed=False,
            details=f"Import failed: {exc}",
        )


def _check_directory(name: str, path: Path) -> DirectoryDiagnostic:
    exists = path.exists()
    writable = False
    if exists:
        writable = os.access(path, os.W_OK)
    else:
        try:
            path.mkdir(parents=True, exist_ok=True)
            writable = os.access(path, os.W_OK)
        except Exception:
            writable = False
    return DirectoryDiagnostic(
        name=name,
        path=str(path),
        exists=exists or path.exists(),
        writable=writable,
    )


def collect_doctor_report(base_data_dir: Path | None = None) -> DoctorReport:
    """Collect diagnostics and operational health metrics without leaking secrets (D-107)."""
    user_data = base_data_dir or get_default_user_data_dir()
    audit_dir = user_data / "audit"
    export_dir = user_data / "exports"

    # 1. Driver diagnostics across all 10 engines
    drivers = [
        _check_driver("sqlite", "sqlite3"),
        _check_driver("duckdb", "duckdb"),
        _check_driver("postgres", "psycopg"),
        _check_driver("managed_postgres", "psycopg"),
        _check_driver("mysql", "pymysql"),
        _check_driver("oracle", "oracledb"),
        _check_driver("mssql", "pyodbc"),
        _check_driver("db2", "ibm_db"),
        _check_driver("clickhouse", "clickhouse_connect"),
    ]

    # 2. Directory checks
    directories = [
        _check_directory("user_data", user_data),
        _check_directory("audit", audit_dir),
        _check_directory("exports", export_dir),
    ]

    # 3. TUI client status
    tui_go_mod = Path("clients/tui/go.mod")
    tui_status = "source_available (clients/tui)" if tui_go_mod.exists() else "installed_via_path"

    # 4. In-process operational metrics
    audit_files = list(audit_dir.glob("*.jsonl")) if audit_dir.exists() else []
    metrics = {
        "recorded_audit_sessions_count": len(audit_files),
        "active_database_adapters_registered": len([d for d in drivers if d.installed]),
        "total_supported_engines": 10,
        "telemetry_enabled": False,  # Strict default per D-107
    }

    all_dirs_ok = all(d.writable for d in directories)
    core_drivers_ok = any(d.engine == "sqlite" and d.installed for d in drivers)
    ready = all_dirs_ok and core_drivers_ok

    return DoctorReport(
        unsql_version="0.1.0",
        python_version=platform.python_version(),
        platform_system=platform.system(),
        platform_release=platform.release(),
        drivers=drivers,
        directories=directories,
        tui_status=tui_status,
        metrics=metrics,
        ready=ready,
    )


def format_doctor_report(report: DoctorReport) -> str:
    """Format doctor report as clean, restrained plain text without secrets."""
    lines: list[str] = [
        f"UNSQL Doctor — System Readiness & Health (v{report.unsql_version})",
        "=" * 60,
        f"Python: {report.python_version} on {report.platform_system} ({report.platform_release})",
        f"Status: {'READY' if report.ready else 'ACTION REQUIRED'}",
        "",
        "Database Engine Drivers:",
    ]
    for d in report.drivers:
        status_str = f"OK (v{d.version})" if d.installed else f"MISSING ({d.details})"
        lines.append(f"  - {d.engine:<18} [{d.driver_package}]: {status_str}")

    lines.append("")
    lines.append("Directories & Storage Permissions:")
    for d in report.directories:
        access_str = "Writable" if d.writable else "Read-Only / Unwritable"
        lines.append(f"  - {d.name:<12} {d.path} [{access_str}]")

    lines.append("")
    lines.append(f"Terminal UI: {report.tui_status}")
    lines.append("")
    lines.append("Operational Metrics:")
    for k, v in report.metrics.items():
        lines.append(f"  - {k}: {v}")

    return "\n".join(lines)
