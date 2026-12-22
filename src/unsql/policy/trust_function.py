"""Function Pinning and Trust Management enforcing D-124 and D-133.

Enforces:
- D-124: /trust-function records schema, name, argument types, and source SHA-256
         in the user-global config only after an approval event.
- D-124: Pinned function is classified as Read.
- D-124: Function loses its pin the moment its live source hash changes on the database.
- D-124: Project config cannot pin functions (fails closed).
- D-133: Oracle functions are never pinned in the first release.
"""

from __future__ import annotations

import logging
import tomllib
from pathlib import Path
from typing import Any

import platformdirs
import tomli_w
from pydantic import BaseModel, ConfigDict, Field

from unsql.domain.contracts import RoutineMetadata, SchemaSnapshot
from unsql.domain.errors import ErrorCode, PolicyError
from unsql.engines.base import EngineAdapter
from unsql.policy.broker import ApprovalResponse

logger = logging.getLogger(__name__)


class PinnedFunction(BaseModel):
    """Pinned user-defined function metadata stored in user-global config (D-124)."""

    model_config = ConfigDict(extra="forbid")

    schema_name: str
    function_name: str
    argument_types: list[str] = Field(default_factory=list)
    source_sha256: str


class TrustFunctionManager:
    """Manages user-global pinned function persistence, drift invalidation, and policy checks."""

    def __init__(self, user_config_path: Path | None = None) -> None:
        if user_config_path is not None:
            self.user_config_path = user_config_path
        else:
            base_dir = Path(platformdirs.user_config_dir("unsql", appauthor=False))
            self.user_config_path = base_dir / "config.toml"

    def validate_no_project_pins(self, project_config: dict[str, Any]) -> None:
        """Verify project configuration does not attempt to pin functions (D-124)."""
        if "trusted_functions" in project_config or "pinned_functions" in project_config:
            raise PolicyError(
                message="Project config cannot pin functions (D-124: user-global config only)",
                error_code=ErrorCode.POLICY_DENIED,
            )

    def load_pinned_functions(self) -> list[PinnedFunction]:
        """Load pinned functions strictly from the user-global configuration file."""
        if not self.user_config_path.exists():
            return []

        try:
            content = self.user_config_path.read_text(encoding="utf-8")
            data = tomllib.loads(content)
        except Exception as exc:
            logger.warning("Failed reading user-global config %s: %s", self.user_config_path, exc)
            return []

        raw_pins = data.get("trusted_functions", [])
        pins: list[PinnedFunction] = []

        if isinstance(raw_pins, list):
            for item in raw_pins:
                if isinstance(item, dict):
                    try:
                        fn = item.get("function_name") or item.get("name", "")
                        pins.append(
                            PinnedFunction(
                                schema_name=item.get("schema_name") or item.get("schema", "public"),
                                function_name=fn,
                                argument_types=item.get("argument_types", []),
                                source_sha256=item["source_sha256"],
                            )
                        )
                    except Exception as exc:
                        logger.debug("Failed parsing pinned function entry: %s", exc)

        elif isinstance(raw_pins, dict):
            for _, item in raw_pins.items():
                if isinstance(item, dict):
                    try:
                        fn = item.get("function_name") or item.get("name", "")
                        pins.append(
                            PinnedFunction(
                                schema_name=item.get("schema_name") or item.get("schema", "public"),
                                function_name=fn,
                                argument_types=item.get("argument_types", []),
                                source_sha256=item["source_sha256"],
                            )
                        )
                    except Exception as exc:
                        logger.debug("Failed parsing pinned function entry: %s", exc)

        return pins

    def save_pinned_functions(self, pins: list[PinnedFunction]) -> None:
        """Persist pinned functions into user-global config.toml file."""
        self.user_config_path.parent.mkdir(parents=True, exist_ok=True)

        existing_data: dict[str, Any] = {}
        if self.user_config_path.exists():
            try:
                content = self.user_config_path.read_text(encoding="utf-8")
                existing_data = tomllib.loads(content)
            except Exception:
                existing_data = {}

        existing_data["trusted_functions"] = [
            {
                "schema_name": p.schema_name,
                "function_name": p.function_name,
                "argument_types": p.argument_types,
                "source_sha256": p.source_sha256,
            }
            for p in pins
        ]

        raw_toml = tomli_w.dumps(existing_data)
        self.user_config_path.write_text(raw_toml, encoding="utf-8")

    def pin_function(
        self,
        adapter: EngineAdapter,
        function_signature: str,
        approval_response: ApprovalResponse | None,
        snapshot: SchemaSnapshot,
    ) -> PinnedFunction:
        """Pin a user-defined function after explicit approval and bind to stored source SHA-256."""
        # 1. Approval Check (D-124)
        if approval_response is None or not approval_response.approved:
            raise PolicyError(
                message="Pinning a function requires explicit approval event (D-124)",
                error_code=ErrorCode.POLICY_APPROVAL_REQUIRED,
            )

        # 2. Oracle Exclusion (D-133, D-124)
        dialect = getattr(
            adapter,
            "dialect",
            getattr(getattr(adapter, "context", None), "engine", None)
            or str(getattr(getattr(adapter, "capabilities", None), "engine_type", "")),
        ).lower()
        if dialect in ("oracle", "plsql"):
            raise PolicyError(
                message="Oracle functions are never pinned in the first release (D-133, D-124)",
                error_code=ErrorCode.POLICY_DENIED,
            )

        # 3. Resolve Routine from Snapshot
        sig = function_signature.strip().lower()
        target_schema = "public"
        target_name = sig
        if "." in sig:
            parts = sig.split(".", 1)
            target_schema = parts[0]
            target_name = parts[1]

        matched_routine: RoutineMetadata | None = None
        for r in snapshot.routines:
            if r.name.lower() == target_name:
                matched_routine = r
                break

        if matched_routine is None:
            raise PolicyError(
                message=f"Routine '{function_signature}' not found in database catalog",
                error_code=ErrorCode.POLICY_DENIED,
            )

        # 4. Create Pinned Record and Persist
        pinned = PinnedFunction(
            schema_name=target_schema,
            function_name=matched_routine.name,
            argument_types=[],
            source_sha256=matched_routine.source_hash,
        )

        existing_pins = self.load_pinned_functions()
        # Replace if existing pin for same schema.function
        updated_pins = [
            p
            for p in existing_pins
            if not (
                p.schema_name.lower() == pinned.schema_name.lower()
                and p.function_name.lower() == pinned.function_name.lower()
            )
        ]
        updated_pins.append(pinned)
        self.save_pinned_functions(updated_pins)

        return pinned

    def unpin_function(self, function_signature: str) -> bool:
        """Remove a trusted function pin from user-global config."""
        sig = function_signature.strip().lower()
        target_schema = "public"
        target_name = sig
        if "." in sig:
            parts = sig.split(".", 1)
            target_schema = parts[0]
            target_name = parts[1]

        existing = self.load_pinned_functions()
        updated = [
            p
            for p in existing
            if not (
                p.schema_name.lower() == target_schema and p.function_name.lower() == target_name
            )
        ]
        if len(updated) < len(existing):
            self.save_pinned_functions(updated)
            return True
        return False

    def get_active_pinned_set(self, snapshot: SchemaSnapshot) -> set[str]:
        """Return active pinned function identifiers whose source hash has not drifted."""
        pinned_list = self.load_pinned_functions()
        if not pinned_list:
            return set()

        active_set: set[str] = set()

        # Build index of live routines by name
        live_routines: dict[str, RoutineMetadata] = {}
        for r in snapshot.routines:
            live_routines[r.name.lower()] = r

        for pinned in pinned_list:
            live = live_routines.get(pinned.function_name.lower())
            if live is not None and live.source_hash == pinned.source_sha256:
                # Live source matches pinned source hash! Pin is active (D-124)
                active_set.add(f"{pinned.schema_name}.{pinned.function_name}".lower())
                active_set.add(pinned.function_name.lower())
            else:
                # Source hash changed on database -> function LOSES ITS PIN immediately! (D-124)
                logger.debug(
                    "Function %s.%s lost its pin due to source drift",
                    pinned.schema_name,
                    pinned.function_name,
                )

        return active_set
