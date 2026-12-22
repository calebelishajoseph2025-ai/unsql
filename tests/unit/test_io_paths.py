"""Unit and property tests for Packet 9.1 — Path Policy (D-42, D-98, D-99, INV-04, INV-10)."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from unsql.domain.contracts import Actor
from unsql.domain.errors import ErrorCode, PolicyError, ValidationError
from unsql.domain.ids import generate_id
from unsql.events.audit import AuditReader, AuditWriter
from unsql.io.paths import (
    PathOperation,
    PathPolicy,
    PathResolutionResult,
    compute_file_sha256,
    resolve_export_path,
    resolve_import_path,
)


def _human_actor() -> Actor:
    return Actor(id="user:alice", kind="operator")


def _headless_actor() -> Actor:
    return Actor(id="headless:cli", kind="system")


def _mcp_actor() -> Actor:
    return Actor(id="mcp:claude-desktop", kind="mcp")


class TestImportPathPolicy:
    """Tests for import path allow-list, explicit user selection, symlinks, and traversal."""

    def test_default_policy_has_empty_import_allowlist(self, tmp_path: Path) -> None:
        policy = PathPolicy(export_dir=tmp_path / "exports")
        assert policy.allowed_import_roots == ()

    def test_explicit_human_selection_allowed_even_with_empty_allowlist(
        self, tmp_path: Path
    ) -> None:
        csv_file = tmp_path / "customers.csv"
        csv_file.write_text("id,name\n1,Alice\n", encoding="utf-8")
        expected_sha = hashlib.sha256(csv_file.read_bytes()).hexdigest()

        audit_dir = tmp_path / "audit"
        sid = generate_id("ses_")
        with AuditWriter(sid, audit_dir) as writer:
            policy = PathPolicy(export_dir=tmp_path / "exports")
            result = resolve_import_path(
                csv_file,
                policy=policy,
                actor=_human_actor(),
                explicit_user_selection=True,
                audit_writer=writer,
                correlation_id=generate_id("cor_"),
            )

        assert isinstance(result, PathResolutionResult)
        assert result.operation == PathOperation.IMPORT
        assert result.canonical_path == csv_file.resolve()
        assert result.selection_source == "explicit_user_selection"
        assert result.file_sha256 == expected_sha
        assert result.file_size_bytes == csv_file.stat().st_size

        reader = AuditReader(sid, audit_dir)
        events = reader.read_all()
        assert len(events) == 1
        assert events[0].event_type == "io.import_path_allowed"
        assert events[0].payload["file_sha256"] == expected_sha

    def test_headless_and_mcp_denied_when_allowlist_empty_even_if_flag_passed(
        self, tmp_path: Path
    ) -> None:
        csv_file = tmp_path / "customers.csv"
        csv_file.write_text("id,name\n1,Alice\n", encoding="utf-8")
        policy = PathPolicy(export_dir=tmp_path / "exports")

        for actor in (_headless_actor(), _mcp_actor()):
            with pytest.raises(PolicyError) as exc_info:
                resolve_import_path(
                    csv_file,
                    policy=policy,
                    actor=actor,
                    explicit_user_selection=True,
                )
            assert exc_info.value.error_code == ErrorCode.POLICY_DENIED

    def test_allowlisted_directory_permits_headless_and_mcp_import(self, tmp_path: Path) -> None:
        allowed_dir = tmp_path / "allowed_imports"
        allowed_dir.mkdir()
        sub_dir = allowed_dir / "2026"
        sub_dir.mkdir()
        csv_file = sub_dir / "orders.csv"
        csv_file.write_text("order_id,total\n10,99.5\n", encoding="utf-8")

        policy = PathPolicy(
            allowed_import_roots=(allowed_dir,),
            export_dir=tmp_path / "exports",
        )
        result = resolve_import_path(
            csv_file,
            policy=policy,
            actor=_mcp_actor(),
            explicit_user_selection=False,
        )
        assert result.canonical_path == csv_file.resolve()
        assert result.selection_source == "allowlist"
        assert result.file_sha256 == compute_file_sha256(csv_file)

    def test_path_traversal_outside_allowlist_blocked_and_audited(self, tmp_path: Path) -> None:
        allowed_dir = tmp_path / "allowed"
        allowed_dir.mkdir()
        secret_file = tmp_path / "outside_secret.csv"
        secret_file.write_text("secret\n123\n", encoding="utf-8")

        traversal_path = allowed_dir / ".." / "outside_secret.csv"
        audit_dir = tmp_path / "audit"
        policy = PathPolicy(
            allowed_import_roots=(allowed_dir,),
            export_dir=tmp_path / "exports",
        )

        sid = generate_id("ses_")
        with AuditWriter(sid, audit_dir) as writer:
            with pytest.raises(PolicyError) as exc_info:
                resolve_import_path(
                    traversal_path,
                    policy=policy,
                    actor=_human_actor(),
                    explicit_user_selection=False,
                    audit_writer=writer,
                )
            assert exc_info.value.error_code == ErrorCode.POLICY_DENIED

        reader = AuditReader(sid, audit_dir)
        events = reader.read_all()
        assert len(events) == 1
        assert events[0].event_type == "io.import_path_denied"
        assert "outside allowed import roots" in events[0].payload["reason"]

    def test_symlink_escape_rejected_for_import(self, tmp_path: Path) -> None:
        allowed_dir = tmp_path / "allowed"
        allowed_dir.mkdir()
        outside_file = tmp_path / "outside.csv"
        outside_file.write_text("a,b\n1,2\n", encoding="utf-8")

        link_path = allowed_dir / "linked.csv"
        try:
            os.symlink(outside_file, link_path)
        except (OSError, NotImplementedError):
            pytest.skip("OS does not permit creating symlinks without elevation")

        policy = PathPolicy(
            allowed_import_roots=(allowed_dir,),
            export_dir=tmp_path / "exports",
        )
        with pytest.raises(PolicyError) as exc_info:
            resolve_import_path(
                link_path,
                policy=policy,
                actor=_human_actor(),
                explicit_user_selection=True,
            )
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED
        assert "symlink" in exc_info.value.message.lower()

    def test_missing_or_directory_import_target_rejected(self, tmp_path: Path) -> None:
        policy = PathPolicy(
            allowed_import_roots=(tmp_path,),
            export_dir=tmp_path / "exports",
        )
        with pytest.raises(ValidationError):
            resolve_import_path(
                tmp_path / "does_not_exist.csv",
                policy=policy,
                actor=_human_actor(),
                explicit_user_selection=True,
            )

        sub_dir = tmp_path / "adir"
        sub_dir.mkdir()
        with pytest.raises(ValidationError):
            resolve_import_path(
                sub_dir,
                policy=policy,
                actor=_human_actor(),
                explicit_user_selection=True,
            )


class TestExportPathPolicy:
    """Tests for export directory confinement, symlink defense, and overwrite approval (D-99)."""

    def test_relative_export_path_resolves_inside_export_dir(self, tmp_path: Path) -> None:
        export_dir = tmp_path / "exports"
        policy = PathPolicy(export_dir=export_dir)
        audit_dir = tmp_path / "audit"

        sid = generate_id("ses_")
        with AuditWriter(sid, audit_dir) as writer:
            res = resolve_export_path(
                "reports/q1_sales.csv",
                policy=policy,
                actor=_human_actor(),
                audit_writer=writer,
            )

        assert res.operation == PathOperation.EXPORT
        assert res.canonical_path == (export_dir / "reports" / "q1_sales.csv").resolve()
        assert res.overwrite_existing is False

        events = AuditReader(sid, audit_dir).read_all()
        assert len(events) == 1
        assert events[0].event_type == "io.export_path_allowed"

    def test_export_traversal_outside_export_dir_denied(self, tmp_path: Path) -> None:
        export_dir = tmp_path / "exports"
        export_dir.mkdir()
        policy = PathPolicy(export_dir=export_dir)

        with pytest.raises(PolicyError) as exc_info:
            resolve_export_path(
                "../escaped.csv",
                policy=policy,
                actor=_human_actor(),
            )
        assert exc_info.value.error_code == ErrorCode.POLICY_DENIED

        with pytest.raises(PolicyError) as exc_info2:
            resolve_export_path(
                tmp_path / "outside.csv",
                policy=policy,
                actor=_human_actor(),
            )
        assert exc_info2.value.error_code == ErrorCode.POLICY_DENIED

    def test_existing_export_file_requires_human_overwrite_approval(self, tmp_path: Path) -> None:
        export_dir = tmp_path / "exports"
        export_dir.mkdir()
        existing = export_dir / "out.csv"
        existing.write_text("col\n1\n", encoding="utf-8")

        policy = PathPolicy(export_dir=export_dir)

        # Human without overwrite_approved -> POLICY_APPROVAL_REQUIRED
        with pytest.raises(PolicyError) as exc_info:
            resolve_export_path(
                existing,
                policy=policy,
                actor=_human_actor(),
                overwrite_approved=False,
            )
        assert exc_info.value.error_code == ErrorCode.POLICY_APPROVAL_REQUIRED

        # Headless / MCP even with overwrite_approved=True -> POLICY_DENIED (D-99)
        for non_human in (_headless_actor(), _mcp_actor()):
            with pytest.raises(PolicyError) as exc_nh:
                resolve_export_path(
                    existing,
                    policy=policy,
                    actor=non_human,
                    overwrite_approved=True,
                )
            assert exc_nh.value.error_code == ErrorCode.POLICY_DENIED

        # Human with overwrite_approved=True -> allowed and audited
        audit_dir = tmp_path / "audit"
        sid = generate_id("ses_")
        with AuditWriter(sid, audit_dir) as writer:
            res = resolve_export_path(
                existing,
                policy=policy,
                actor=_human_actor(),
                overwrite_approved=True,
                audit_writer=writer,
            )
        assert res.overwrite_existing is True
        events = AuditReader(sid, audit_dir).read_all()
        event_types = [e.event_type for e in events]
        assert "io.export_overwrite_approved" in event_types
        assert "io.export_path_allowed" in event_types

    @given(
        segments=st.lists(
            st.sampled_from(["..", "../..", "sub", "nested", "..\\.."]),
            min_size=1,
            max_size=5,
        )
    )
    @settings(max_examples=25)
    def test_property_export_never_escapes_export_dir(
        self, tmp_path_factory: pytest.TempPathFactory, segments: list[str]
    ) -> None:
        base = tmp_path_factory.mktemp("prop_export")
        export_dir = base / "exports"
        export_dir.mkdir(exist_ok=True)
        policy = PathPolicy(export_dir=export_dir)

        rel = "/".join([*segments, "file.csv"])
        try:
            res = resolve_export_path(rel, policy=policy, actor=_human_actor())
            assert res.canonical_path.is_relative_to(export_dir.resolve())
        except (PolicyError, ValidationError):
            pass
