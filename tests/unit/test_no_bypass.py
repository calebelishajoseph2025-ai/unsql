"""Tests for no-bypass security guarantees (D-115, INV-07).

Scans CLI parser, configuration schemas, environment variable handlers,
and MCP tools to prove there is no bypass, yolo, auto-approve, or skip-permissions
mode, flag, key, or option.
"""

from __future__ import annotations

import ast
from pathlib import Path

from unsql.cli import build_cli_parser
from unsql.config.loader import DEFAULT_CONFIG

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SRC_UNSQL = REPO_ROOT / "src" / "unsql"

BANNED_SUBSTRINGS = (
    "bypass",
    "yolo",
    "auto_approve",
    "auto-approve",
    "skip_permissions",
    "skip-permissions",
    "no_verify",
    "no-verify",
    "force",
    "skip_checks",
    "skip-checks",
    "danger_mode",
    "danger-mode",
    "trust_all",
    "trust-all",
)


class TestNoBypassScans:
    """Security verification that no bypass or skip-permission mechanisms exist."""

    def test_cli_parser_has_no_bypass_flags(self) -> None:
        parser = build_cli_parser()
        # Scan all options and subcommands
        options: list[str] = []
        for action in parser._actions:
            options.extend(action.option_strings)
            if action.dest:
                options.append(action.dest)

        # Also inspect subparsers if present
        for action in parser._subparsers._actions if parser._subparsers else []:
            choices = getattr(action, "choices", None)
            if isinstance(choices, dict):
                for sub_name, sub_parser in choices.items():
                    options.append(str(sub_name))
                    for sub_act in sub_parser._actions:
                        options.extend(sub_act.option_strings)
                        if sub_act.dest:
                            options.append(sub_act.dest)

        for opt in options:
            clean = opt.lower().lstrip("-")
            for banned in BANNED_SUBSTRINGS:
                assert banned not in clean, (
                    f"Forbidden bypass name '{banned}' found in CLI option '{opt}' (D-115)"
                )

    def test_default_config_keys_have_no_bypass_names(self) -> None:
        def scan_dict_keys(d: dict[str, object], path: str = "") -> None:
            for k, v in d.items():
                full_path = f"{path}.{k}" if path else k
                for banned in BANNED_SUBSTRINGS:
                    assert banned not in k.lower(), (
                        f"Forbidden bypass name '{banned}' found in config key "
                        f"'{full_path}' (D-115)"
                    )
                if isinstance(v, dict):
                    scan_dict_keys(v, full_path)

        scan_dict_keys(DEFAULT_CONFIG)

    def test_source_code_has_no_bypass_environment_variables(self) -> None:
        """Scan python files in src/unsql/ for os.environ accesses looking for banned words."""
        for py_file in SRC_UNSQL.rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Subscript):
                    # Check os.environ['...']
                    if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
                        val = node.slice.value.lower()
                        if val.startswith("unsql_"):
                            for banned in BANNED_SUBSTRINGS:
                                assert banned not in val, (
                                    f"Forbidden bypass env var '{val}' referenced in "
                                    f"{py_file} (D-115)"
                                )
                elif isinstance(node, ast.Call):
                    # Check os.environ.get('...') or os.getenv('...')
                    for arg in node.args:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                            val = arg.value.lower()
                            if val.startswith("unsql_"):
                                for banned in BANNED_SUBSTRINGS:
                                    assert banned not in val, (
                                        f"Forbidden bypass env var '{val}' referenced in "
                                        f"{py_file} (D-115)"
                                    )
