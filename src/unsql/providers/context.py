"""Context and privacy controls: injection delimiters, invisible objects, minimization.

Strict invariants:
- INV-12: Untrusted database content wrapped in <untrusted_data nonce="..."> with random nonces;
  closing tags inside content neutralized; never in system messages (D-87).
- INV-15: All credentials and sensitive fields in context/results redacted via Redactor (D-87).
- D-87: Schema context minimized to candidate tables + 1 foreign-key hop; results capped at 50 rows
  and 2000 chars per cell.
- D-142: Model-invisible objects ([privacy] exclude_objects) stripped from context.
"""

from __future__ import annotations

import math
import re
import secrets
from typing import Any

from pydantic import BaseModel, Field

from unsql.domain.contracts import SchemaSnapshot, TableMetadata
from unsql.domain.redaction import Redactor
from unsql.providers.contracts import ChatMessage, MessageRole

DEFAULT_MAX_RESULT_ROWS = 50
DEFAULT_MAX_CELL_CHARS = 2000
DEFAULT_MAX_CONTEXT_TOKENS = 4096
DEFAULT_RESERVED_OUTPUT_TOKENS = 2048


PARTS_TABLE_COL = 2
PARTS_SCHEMA_TABLE_COL = 3


class PromptInjectionDelimiter:
    """Delimits untrusted content with unforgeable random nonces (INV-12, D-87)."""

    def wrap(
        self,
        content: str,
        source: str = "database",
        nonce: str | None = None,
    ) -> tuple[str, str]:
        """Wrap untrusted text with <untrusted_data nonce="...">, neutralizing any closing tags."""
        token = nonce or secrets.token_hex(8)
        neutralized = content.replace("</untrusted_data>", "&lt;/untrusted_data&gt;")
        wrapped = (
            f'<untrusted_data nonce="{token}" source="{source}">\n{neutralized}\n</untrusted_data>'
        )
        return wrapped, token

    def create_message(
        self,
        role: MessageRole,
        content: str,
        is_untrusted: bool = False,
        source: str = "database",
    ) -> ChatMessage:
        """Create a ChatMessage, ensuring untrusted content is never in a system message (D-87)."""
        if is_untrusted:
            if role == MessageRole.SYSTEM:
                msg = "Untrusted data is never permitted in a system message (D-87)."
                raise ValueError(msg)
            wrapped_content, _ = self.wrap(content, source=source)
            return ChatMessage(role=role, content=wrapped_content)

        return ChatMessage(role=role, content=content)


class ModelInvisibleObjectsFilter(BaseModel):
    """Filters model-invisible objects from schemas, results, and errors (D-142)."""

    exclude_objects: list[str] = Field(default_factory=list)

    def _parse_exclusions(self) -> tuple[set[str], set[tuple[str, str]]]:
        excluded_tables: set[str] = set()
        excluded_columns: set[tuple[str, str]] = set()

        for obj in self.exclude_objects:
            clean = obj.strip().lower()
            if "." in clean:
                parts = clean.split(".")
                if len(parts) == PARTS_TABLE_COL:
                    excluded_columns.add((parts[0], parts[1]))
                elif len(parts) >= PARTS_SCHEMA_TABLE_COL:
                    # schema.table.column
                    excluded_columns.add((parts[-2], parts[-1]))
            else:
                excluded_tables.add(clean)

        return excluded_tables, excluded_columns

    def filter_schema(self, snapshot: SchemaSnapshot) -> SchemaSnapshot:
        """Strip excluded tables and columns from SchemaSnapshot."""
        excluded_tables, excluded_columns = self._parse_exclusions()

        filtered_tables: list[TableMetadata] = []
        for t in snapshot.tables:
            t_name_lower = t.name.lower()
            if t_name_lower in excluded_tables:
                continue

            filtered_cols = [
                c
                for c in t.columns
                if (t_name_lower, c.name.lower()) not in excluded_columns
                and ("*", c.name.lower()) not in excluded_columns
            ]
            filtered_table = t.model_copy(update={"columns": filtered_cols})
            filtered_tables.append(filtered_table)

        return snapshot.model_copy(update={"tables": filtered_tables})

    def filter_rows(
        self,
        rows: list[dict[str, Any]],
        table_name: str | None = None,
    ) -> list[dict[str, Any]]:
        """Strip excluded column keys from result rows."""
        _, excluded_columns = self._parse_exclusions()
        table_lower = table_name.lower() if table_name else "*"

        cleaned_rows: list[dict[str, Any]] = []
        for row in rows:
            clean_row = {}
            for k, v in row.items():
                k_lower = k.lower()
                if (table_lower, k_lower) in excluded_columns or ("*", k_lower) in excluded_columns:
                    continue
                clean_row[k] = v
            cleaned_rows.append(clean_row)

        return cleaned_rows

    def filter_error_text(self, error_text: str) -> str:
        """Scrub names of excluded tables and columns from error messages."""
        excluded_tables, excluded_columns = self._parse_exclusions()
        result = error_text

        for tbl in excluded_tables:
            result = re.sub(
                rf"\b{re.escape(tbl)}\b", "[EXCLUDED_OBJECT]", result, flags=re.IGNORECASE
            )

        for tbl, col in excluded_columns:
            if tbl != "*":
                result = re.sub(
                    rf"\b{re.escape(tbl)}\.{re.escape(col)}\b",
                    "[EXCLUDED_OBJECT]",
                    result,
                    flags=re.IGNORECASE,
                )
            result = re.sub(
                rf"\b{re.escape(col)}\b", "[EXCLUDED_OBJECT]", result, flags=re.IGNORECASE
            )

        return result


class SchemaMinimizer:
    """Minimizes schema context to relevant candidate tables and 1 foreign-key hop (D-87)."""

    def get_relevant_tables(
        self,
        snapshot: SchemaSnapshot,
        query_text: str,
    ) -> list[TableMetadata]:
        """Find tables directly mentioned in query plus 1 foreign-key hop (D-87)."""
        tokens = set(re.findall(r"\b[a-zA-Z_][a-zA-Z0-9_]*\b", query_text.lower()))
        table_map = {t.name.lower(): t for t in snapshot.tables}

        # Candidate tables mentioned in query
        candidates = {name for name in table_map if name in tokens}
        if not candidates:
            # If none directly match, return all tables up to a conservative limit
            return list(snapshot.tables)

        expanded = set(candidates)

        # 1 Foreign key hop
        for t in snapshot.tables:
            for constraint in t.constraints:
                if constraint.type == "foreign_key" and constraint.referenced_table:
                    src = t.name.lower()
                    dest = constraint.referenced_table.lower()
                    if src in candidates and dest in table_map:
                        expanded.add(dest)
                    if dest in candidates and src in table_map:
                        expanded.add(src)

        return [table_map[name] for name in expanded if name in table_map]


class ResultMinimizer(BaseModel):
    """Caps result rows at 50, cells at 2000 chars, and redacts secrets (D-87, INV-15)."""

    max_rows: int = DEFAULT_MAX_RESULT_ROWS
    max_cell_chars: int = DEFAULT_MAX_CELL_CHARS

    def minimize(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Cap rows, truncate long cells, and redact credentials."""
        capped = rows[: self.max_rows]
        redactor = Redactor()

        minimized: list[dict[str, Any]] = []
        for r in capped:
            cleaned_row: dict[str, Any] = {}
            for k, v in r.items():
                if isinstance(v, str) and len(v) > self.max_cell_chars:
                    cleaned_row[k] = v[: self.max_cell_chars] + "…"
                else:
                    cleaned_row[k] = v
            redacted_row = redactor.redact(cleaned_row)
            minimized.append(redacted_row)

        return minimized


class ContextBudgeter(BaseModel):
    """Estimates tokens and ensures prompt messages fit within budget (D-87)."""

    max_context_tokens: int = DEFAULT_MAX_CONTEXT_TOKENS
    reserved_output_tokens: int = DEFAULT_RESERVED_OUTPUT_TOKENS

    def estimate_tokens(self, text: str) -> int:
        """Estimate token count: ceil(ceil(len/3) * 1.2) per D-87."""
        if not text:
            return 0
        raw = math.ceil(len(text) / 3.0)
        return math.ceil(raw * 1.2)

    def fits_in_budget(self, texts: list[str]) -> bool:
        """Return True if combined text token estimation fits within available input budget."""
        available = self.max_context_tokens - self.reserved_output_tokens
        total_tokens = sum(self.estimate_tokens(t) for t in texts)
        return total_tokens <= available
