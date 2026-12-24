"""Path policy, canonicalization, symlink defense, and audit logging for file I/O (Packet 9.1).

Implements D-42, D-98, D-99, INV-04 (fail closed), and INV-10 (audit precedes side effects).
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path, PureWindowsPath
from typing import Literal

from platformdirs import user_data_dir

from unsql.domain.contracts import Actor
from unsql.domain.errors import ErrorCode, PolicyError, ValidationError
from unsql.domain.ids import generate_id
from unsql.events.audit import AuditWriter


class PathOperation(StrEnum):
    """Direction of file movement operation."""

    IMPORT = "import"
    EXPORT = "export"


def default_export_dir() -> Path:
    """Return the default export directory `<user data dir>/exports` (D-99)."""
    return Path(user_data_dir("unsql", appauthor=False)) / "exports"


@dataclass(frozen=True)
class PathPolicy:
    """Policy governing file import allow-lists and safe export directory confinement.

    Per D-98:
    - `allowed_import_roots` defaults to empty `()`.
    - Human interactive selection in TUI/CLI counts as explicit selection; MCP or headless
      callers must have the target inside `allowed_import_roots`.
    Per D-99:
    - `export_dir` defaults to `<user data dir>/exports`.
    - No component of an import or export path may be a symlink.
    """

    allowed_import_roots: tuple[Path, ...] = ()
    export_dir: Path = field(default_factory=default_export_dir)


@dataclass(frozen=True)
class PathResolutionResult:
    """Validated, canonicalized path resolution outcome."""

    operation: PathOperation
    raw_path: str
    canonical_path: Path
    selection_source: Literal["explicit_user_selection", "allowlist", "export_dir"]
    file_sha256: str | None = None
    file_size_bytes: int | None = None
    overwrite_existing: bool = False


def compute_file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a file in 64 KiB chunks (D-98)."""
    hasher = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def find_symlink_component(path: Path) -> Path | None:
    """Return the first symlink component in `path` or its ancestors, or None if none exist."""
    current = path
    visited: set[str] = set()
    while True:
        key = str(current)
        if key in visited:
            break
        visited.add(key)
        try:
            if current.is_symlink():
                return current
        except OSError:
            return current
        parent = current.parent
        if parent == current:
            break
        current = parent
    return None


def _find_nearest_existing_ancestor(path: Path) -> Path:
    """Find the closest existing directory ancestor for writability checks."""
    curr = path
    while not curr.exists():
        parent = curr.parent
        if parent == curr:
            break
        curr = parent
    return curr


def _audit_path_event(  # noqa: PLR0913
    audit_writer: AuditWriter | None,
    *,
    event_type: str,
    actor: Actor,
    correlation_id: str | None,
    raw_path: str,
    canonical_path: str | None,
    operation: PathOperation,
    reason: str,
    file_sha256: str | None = None,
) -> None:
    """Append an audit event for path policy checks if an AuditWriter is supplied."""
    if audit_writer is None:
        return
    corr = correlation_id or generate_id("cor_")
    payload: dict[str, object] = {
        "operation": operation.value,
        "raw_path": raw_path,
        "canonical_path": canonical_path,
        "reason": reason,
    }
    if file_sha256 is not None:
        payload["file_sha256"] = file_sha256
    audit_writer.append(
        event_type=event_type,
        payload=payload,
        correlation_id=corr,
        actor=actor,
    )


def resolve_import_path(  # noqa: PLR0913
    raw_path: str | Path,
    *,
    policy: PathPolicy,
    actor: Actor,
    explicit_user_selection: bool = False,
    audit_writer: AuditWriter | None = None,
    correlation_id: str | None = None,
) -> PathResolutionResult:
    """Canonicalize, authorize, and verify a source file path for import (D-42, D-98)."""
    raw_str = str(raw_path).strip()
    if not raw_str or "\x00" in raw_str:
        _audit_path_event(
            audit_writer,
            event_type="io.import_path_denied",
            actor=actor,
            correlation_id=correlation_id,
            raw_path=raw_str,
            canonical_path=None,
            operation=PathOperation.IMPORT,
            reason="Empty or null-byte import path",
        )
        raise ValidationError(
            message="Import path must be a non-empty valid file path.",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )

    expanded = Path(raw_str).expanduser()
    if not expanded.is_absolute():
        expanded = Path.cwd() / expanded

    # Check symlink components before resolving (D-42, D-99)
    symlink_hit = find_symlink_component(expanded)
    if symlink_hit is not None:
        reason = f"Import path rejected because component '{symlink_hit}' is a symlink"
        _audit_path_event(
            audit_writer,
            event_type="io.import_path_denied",
            actor=actor,
            correlation_id=correlation_id,
            raw_path=raw_str,
            canonical_path=str(expanded),
            operation=PathOperation.IMPORT,
            reason=reason,
        )
        raise PolicyError(message=reason, error_code=ErrorCode.POLICY_DENIED)

    canonical = expanded.resolve(strict=False)
    symlink_after = find_symlink_component(canonical)
    if symlink_after is not None:
        reason = f"Import path rejected because resolved component '{symlink_after}' is a symlink"
        _audit_path_event(
            audit_writer,
            event_type="io.import_path_denied",
            actor=actor,
            correlation_id=correlation_id,
            raw_path=raw_str,
            canonical_path=str(canonical),
            operation=PathOperation.IMPORT,
            reason=reason,
        )
        raise PolicyError(message=reason, error_code=ErrorCode.POLICY_DENIED)

    # Check allow-list vs explicit human selection (D-98)
    matched_allowlist = False
    for root in policy.allowed_import_roots:
        root_expanded = root.expanduser()
        if find_symlink_component(root_expanded) is not None:
            continue
        root_resolved = root_expanded.resolve(strict=False)
        if canonical.is_relative_to(root_resolved):
            matched_allowlist = True
            break

    selection_source: Literal["explicit_user_selection", "allowlist"]
    is_interactive_operator = actor.kind == "operator" and not actor.id.startswith("headless:")
    if matched_allowlist:
        selection_source = "allowlist"
    elif is_interactive_operator and explicit_user_selection:
        selection_source = "explicit_user_selection"
    else:
        reason = (
            f"Import path '{canonical}' is outside allowed import roots and caller "
            f"(actor kind='{actor.kind}', id='{actor.id}', "
            f"explicit_user_selection={explicit_user_selection}) "
            "requires allow-list membership"
        )
        _audit_path_event(
            audit_writer,
            event_type="io.import_path_denied",
            actor=actor,
            correlation_id=correlation_id,
            raw_path=raw_str,
            canonical_path=str(canonical),
            operation=PathOperation.IMPORT,
            reason=reason,
        )
        raise PolicyError(message=reason, error_code=ErrorCode.POLICY_DENIED)

    if not canonical.exists() or not canonical.is_file():
        reason = f"Import file '{canonical}' does not exist or is not a regular file"
        _audit_path_event(
            audit_writer,
            event_type="io.import_path_denied",
            actor=actor,
            correlation_id=correlation_id,
            raw_path=raw_str,
            canonical_path=str(canonical),
            operation=PathOperation.IMPORT,
            reason=reason,
        )
        raise ValidationError(
            message=reason,
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )

    if not os.access(canonical, os.R_OK):
        reason = f"Import file '{canonical}' is not readable"
        _audit_path_event(
            audit_writer,
            event_type="io.import_path_denied",
            actor=actor,
            correlation_id=correlation_id,
            raw_path=raw_str,
            canonical_path=str(canonical),
            operation=PathOperation.IMPORT,
            reason=reason,
        )
        raise PolicyError(message=reason, error_code=ErrorCode.POLICY_DENIED)

    file_sha256 = compute_file_sha256(canonical)
    file_size = canonical.stat().st_size

    _audit_path_event(
        audit_writer,
        event_type="io.import_path_allowed",
        actor=actor,
        correlation_id=correlation_id,
        raw_path=raw_str,
        canonical_path=str(canonical),
        operation=PathOperation.IMPORT,
        reason=f"Authorized via {selection_source}",
        file_sha256=file_sha256,
    )

    return PathResolutionResult(
        operation=PathOperation.IMPORT,
        raw_path=raw_str,
        canonical_path=canonical,
        selection_source=selection_source,
        file_sha256=file_sha256,
        file_size_bytes=file_size,
        overwrite_existing=False,
    )


def resolve_export_path(  # noqa: PLR0913
    raw_path: str | Path,
    *,
    policy: PathPolicy,
    actor: Actor,
    overwrite_approved: bool = False,
    audit_writer: AuditWriter | None = None,
    correlation_id: str | None = None,
) -> PathResolutionResult:
    """Canonicalize, confine to export_dir, and check overwrite policy for export (D-42, D-99)."""
    raw_str = str(raw_path).strip()
    windows_path = PureWindowsPath(raw_str)
    foreign_path = os.name != "nt" and ("\\" in raw_str or bool(windows_path.drive))
    partial_windows_path = (
        os.name == "nt" and bool(windows_path.anchor) and not windows_path.is_absolute()
    )
    if not raw_str or "\x00" in raw_str or foreign_path or partial_windows_path:
        _audit_path_event(
            audit_writer,
            event_type="io.export_path_denied",
            actor=actor,
            correlation_id=correlation_id,
            raw_path=raw_str,
            canonical_path=None,
            operation=PathOperation.EXPORT,
            reason="Empty, invalid, or ambiguous export path",
        )
        raise ValidationError(
            message="Export path must be a non-empty valid path for this platform.",
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )

    export_root_raw = policy.export_dir.expanduser()
    if find_symlink_component(export_root_raw) is not None:
        reason = f"Configured export directory '{export_root_raw}' contains a symlink component"
        _audit_path_event(
            audit_writer,
            event_type="io.export_path_denied",
            actor=actor,
            correlation_id=correlation_id,
            raw_path=raw_str,
            canonical_path=str(export_root_raw),
            operation=PathOperation.EXPORT,
            reason=reason,
        )
        raise PolicyError(message=reason, error_code=ErrorCode.POLICY_DENIED)

    export_root = export_root_raw.resolve(strict=False)
    input_path = Path(raw_str).expanduser()
    candidate = input_path if input_path.is_absolute() else export_root / input_path

    # Reject if any component before resolution is a symlink
    symlink_hit = find_symlink_component(candidate)
    if symlink_hit is not None:
        reason = f"Export path rejected because component '{symlink_hit}' is a symlink"
        _audit_path_event(
            audit_writer,
            event_type="io.export_path_denied",
            actor=actor,
            correlation_id=correlation_id,
            raw_path=raw_str,
            canonical_path=str(candidate),
            operation=PathOperation.EXPORT,
            reason=reason,
        )
        raise PolicyError(message=reason, error_code=ErrorCode.POLICY_DENIED)

    canonical = candidate.resolve(strict=False)
    if not canonical.is_relative_to(export_root) or canonical == export_root:
        reason = f"Export path '{canonical}' escapes configured export directory '{export_root}'"
        _audit_path_event(
            audit_writer,
            event_type="io.export_path_denied",
            actor=actor,
            correlation_id=correlation_id,
            raw_path=raw_str,
            canonical_path=str(canonical),
            operation=PathOperation.EXPORT,
            reason=reason,
        )
        raise PolicyError(message=reason, error_code=ErrorCode.POLICY_DENIED)

    symlink_after = find_symlink_component(canonical)
    if symlink_after is not None:
        reason = f"Export path rejected because resolved component '{symlink_after}' is a symlink"
        _audit_path_event(
            audit_writer,
            event_type="io.export_path_denied",
            actor=actor,
            correlation_id=correlation_id,
            raw_path=raw_str,
            canonical_path=str(canonical),
            operation=PathOperation.EXPORT,
            reason=reason,
        )
        raise PolicyError(message=reason, error_code=ErrorCode.POLICY_DENIED)

    if canonical.exists() and canonical.is_dir():
        reason = f"Export target '{canonical}' is an existing directory, not a file"
        _audit_path_event(
            audit_writer,
            event_type="io.export_path_denied",
            actor=actor,
            correlation_id=correlation_id,
            raw_path=raw_str,
            canonical_path=str(canonical),
            operation=PathOperation.EXPORT,
            reason=reason,
        )
        raise ValidationError(
            message=reason,
            error_code=ErrorCode.VALIDATION_SCHEMA_INVALID,
        )

    ancestor = _find_nearest_existing_ancestor(canonical.parent)
    if ancestor.exists() and not os.access(ancestor, os.W_OK):
        reason = f"Export directory ancestor '{ancestor}' is not writable"
        _audit_path_event(
            audit_writer,
            event_type="io.export_path_denied",
            actor=actor,
            correlation_id=correlation_id,
            raw_path=raw_str,
            canonical_path=str(canonical),
            operation=PathOperation.EXPORT,
            reason=reason,
        )
        raise PolicyError(message=reason, error_code=ErrorCode.POLICY_DENIED)

    overwrite_existing = canonical.exists()
    if overwrite_existing:
        is_interactive_operator = actor.kind == "operator" and not actor.id.startswith("headless:")
        if not is_interactive_operator:
            reason = (
                f"Export target '{canonical}' already exists and non-interactive caller "
                f"(kind='{actor.kind}', id='{actor.id}') cannot grant overwrite approval (D-99)"
            )
            _audit_path_event(
                audit_writer,
                event_type="io.export_path_denied",
                actor=actor,
                correlation_id=correlation_id,
                raw_path=raw_str,
                canonical_path=str(canonical),
                operation=PathOperation.EXPORT,
                reason=reason,
            )
            raise PolicyError(message=reason, error_code=ErrorCode.POLICY_DENIED)

        if not overwrite_approved:
            reason = (
                f"Export target '{canonical}' already exists; explicit human overwrite "
                "approval is required (D-42, D-99)"
            )
            _audit_path_event(
                audit_writer,
                event_type="io.export_path_denied",
                actor=actor,
                correlation_id=correlation_id,
                raw_path=raw_str,
                canonical_path=str(canonical),
                operation=PathOperation.EXPORT,
                reason=reason,
            )
            raise PolicyError(
                message=reason,
                error_code=ErrorCode.POLICY_APPROVAL_REQUIRED,
            )

        _audit_path_event(
            audit_writer,
            event_type="io.export_overwrite_approved",
            actor=actor,
            correlation_id=correlation_id,
            raw_path=raw_str,
            canonical_path=str(canonical),
            operation=PathOperation.EXPORT,
            reason="Interactive operator approved overwriting existing export file",
        )

    _audit_path_event(
        audit_writer,
        event_type="io.export_path_allowed",
        actor=actor,
        correlation_id=correlation_id,
        raw_path=raw_str,
        canonical_path=str(canonical),
        operation=PathOperation.EXPORT,
        reason="Confined within export_dir",
    )

    return PathResolutionResult(
        operation=PathOperation.EXPORT,
        raw_path=raw_str,
        canonical_path=canonical,
        selection_source="export_dir",
        file_sha256=None,
        file_size_bytes=None,
        overwrite_existing=overwrite_existing,
    )
