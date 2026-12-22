"""Structured-output validator, JSON extraction, and bounded format repair (D-40, D-87, D-90).

Enforces:
- Local Pydantic & JSON schema validation against versioned contracts.
- Markdown fence stripping (```json ... ```).
- Detailed validation error reporting.
- Bounded format repair (up to 2 repair attempts under D-40, D-90).
- Terminal failure when format repairs are exhausted.
- Strict prohibition on raw-SQL execution fallback (Exit Criterion 5).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from unsql.providers.errors import ProviderFormatError

T = TypeVar("T", bound=BaseModel)

DEFAULT_MAX_FORMAT_REPAIRS = 2

RE_MARKDOWN_JSON = re.compile(
    r"```(?:json)?\s*([\s\S]*?)\s*```",
    re.MULTILINE,
)

SQL_KEYWORD_PREFIXES = (
    "select",
    "insert",
    "update",
    "delete",
    "create",
    "drop",
    "alter",
    "with",
    "pragma",
)


def extract_json_from_text(text: str) -> str:
    """Extract JSON object string from raw text or markdown fences."""
    clean = text.strip()

    # 1. Check for markdown code fences
    fence_match = RE_MARKDOWN_JSON.search(clean)
    if fence_match:
        fence_content = fence_match.group(1).strip()
        return fence_content

    # 2. Check for surrounding braces
    first_brace = clean.find("{")
    last_brace = clean.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        candidate = clean[first_brace : last_brace + 1].strip()
        try:
            json.loads(candidate, strict=False)
            return candidate
        except json.JSONDecodeError:
            pass

    return clean


def validate_structured_output(raw_text: str, target_cls: type[T]) -> T:
    """Validate raw text against target Pydantic contract, strictly prohibiting raw SQL fallback."""
    stripped = raw_text.strip()
    lowered = stripped.lower()

    # Raw SQL detection: check if response looks like plain SQL without JSON
    if any(lowered.startswith(kw) for kw in SQL_KEYWORD_PREFIXES) and "{" not in stripped:
        msg = (
            "Model returned raw SQL text instead of structured proposal. "
            "Raw SQL execution fallback is forbidden (Exit Criterion 5)."
        )
        raise ProviderFormatError(msg, details={"raw_text": raw_text})

    json_str = extract_json_from_text(stripped)

    try:
        parsed_data = json.loads(json_str)
    except json.JSONDecodeError as exc:
        msg = f"JSON parse error in provider response: {exc}"
        raise ProviderFormatError(
            msg,
            details={
                "raw_text": raw_text,
                "extracted_json": json_str,
                "json_error": str(exc),
            },
        ) from exc

    if not isinstance(parsed_data, dict):
        msg = f"Expected JSON object for {target_cls.__name__}, got {type(parsed_data).__name__}"
        raise ProviderFormatError(msg, details={"raw_text": raw_text, "parsed": parsed_data})

    try:
        return target_cls.model_validate(parsed_data)
    except ValidationError as exc:
        msg = f"Schema validation failed for {target_cls.__name__}: {exc.error_count()} errors"
        raise ProviderFormatError(
            msg,
            details={
                "raw_text": raw_text,
                "parsed": parsed_data,
                "validation_errors": exc.errors(),
            },
        ) from exc


class StructuredOutputValidator:
    """Coordinates structured validation and bounded format repair turns (D-40, D-90)."""

    def __init__(self, max_format_repairs: int = DEFAULT_MAX_FORMAT_REPAIRS) -> None:
        self.max_format_repairs = max_format_repairs

    def build_repair_prompt(self, target_cls: type[BaseModel], error: ProviderFormatError) -> str:
        """Construct deterministic repair prompt containing exact validation defects."""
        error_details: Any = (
            error.details.get("validation_errors")
            or error.details.get("json_error")
            or error.message
        )
        return (
            f"The previous response failed schema validation for {target_cls.__name__}.\n"
            f"Validation errors: {json.dumps(error_details, default=str)}\n"
            "Please respond with ONLY a valid JSON object matching the schema.\n"
            "Do not wrap in extra prose, conversational commentary, or raw SQL."
        )

    def execute_with_repair(
        self,
        initial_response: str,
        target_cls: type[T],
        repair_fn: Callable[[str], str],
    ) -> T:
        """Validate response, executing bounded format repair attempts if invalid."""
        current_response = initial_response
        last_error: ProviderFormatError | None = None

        for attempt in range(self.max_format_repairs + 1):
            try:
                return validate_structured_output(current_response, target_cls)
            except ProviderFormatError as exc:
                last_error = exc
                if attempt >= self.max_format_repairs:
                    break

                repair_prompt = self.build_repair_prompt(target_cls, exc)
                current_response = repair_fn(repair_prompt)

        msg = (
            f"Structured output validation failed: format repair attempts exhausted "
            f"({self.max_format_repairs}/{self.max_format_repairs}). Terminal failure (D-40, D-90)."
        )
        raise ProviderFormatError(
            msg,
            details={
                "last_error": str(last_error),
                "last_details": last_error.details if last_error else {},
            },
        )
