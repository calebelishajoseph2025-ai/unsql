"""Base abstract provider adapter and token estimation contracts (D-85, D-86, D-87).

Enforces:
- Inward dependency hierarchy: Never imports or interacts with unsql.engines (D-85).
- Never executes SQL (D-85).
- Canonical token estimation formula (D-87): characters / 3 rounded up with 20% margin.
- Generation and streaming interfaces.
"""

from __future__ import annotations

import json
import math
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator

from unsql.domain.redaction import _CREDENTIAL_PATTERNS, _DSN_PASSWORD_PATTERN, Redactor
from unsql.providers.contracts import (
    ChatMessage,
    FinishReason,
    GenerationRequest,
    MessageRole,
    ProviderCapabilities,
    ProviderResponse,
    StreamEvent,
)
from unsql.providers.errors import ProviderFormatError


def _is_valid_json_payload(text: str) -> bool:
    """Check if the text represents a valid, complete JSON object or array."""
    if not text or not text.strip():
        return False
    s = text.strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```"):
            if lines[-1].startswith("```"):
                s = "\n".join(lines[1:-1]).strip()
            else:
                s = "\n".join(lines[1:]).strip()
    try:
        json.loads(s)
        return True
    except Exception:
        return False


class ProviderAdapter(ABC):
    """Abstract interface satisfied by all LLM provider backends."""

    provider_name: str
    model_name: str
    capabilities: ProviderCapabilities

    @abstractmethod
    def generate(self, request: GenerationRequest) -> ProviderResponse:
        """Execute a non-streaming completion request."""
        ...

    @abstractmethod
    def stream(self, request: GenerationRequest) -> Iterator[StreamEvent]:
        """Execute a streaming completion request yielding incremental deltas."""
        ...

    def generate_complete(
        self,
        request: GenerationRequest,
        *,
        on_response: Callable[[ProviderResponse, str], None] | None = None,
        purpose: str = "completion",
    ) -> ProviderResponse:
        """Require a completed text response before parsing a proposal."""
        redactor = getattr(self, "redactor", None) or Redactor()
        messages = [
            message.model_copy(update={"content": redactor.scrub_string(message.content)})
            for message in request.messages
        ]
        response = self.generate(request.model_copy(update={"messages": messages}))
        if on_response is not None:
            on_response(response, purpose)
        if response.finish_reason == FinishReason.LENGTH:
            if _is_valid_json_payload(response.content):
                response = response.model_copy(update={"finish_reason": FinishReason.STOP})
            else:
                current_max = request.max_tokens or 8192
                is_statement_req = "statement" in purpose.lower()
                if is_statement_req:
                    retry_max = 3072
                    concise_prompt = (
                        "CRITICAL OUTPUT LIMIT: Your previous SQL exceeded token limits because it enumerated individual function names into dozens/hundreds of `UNION ALL` rows. "
                        "NEVER copy individual function names from the roster (`ABBREV`, `ABS`, `ACL*`, `ANY*`, ...) one row per entry! "
                        "Instead output a COMPACT SQL query with AT MOST 6 summary/probe `UNION ALL` rows total (e.g. group unsupported/internal entries into 5-6 short prefix-family rows with 1-2 examples each, <= 50 chars per cell) so the full JSON completes cleanly under 700 tokens."
                    )
                else:
                    retry_max = min(max(current_max * 2, 8192), 16384)
                    concise_prompt = (
                        "Keep any SQL or explanation concise (group repetitive items rather than generating "
                        "hundreds of UNION ALL branches) so the complete valid JSON object fits cleanly within "
                        f"{retry_max} output tokens."
                    )
                if is_statement_req or current_max < 16384:
                    concise_messages = [
                        *messages,
                        ChatMessage(role=MessageRole.USER, content=concise_prompt),
                    ]
                    retry_updates: dict[str, object] = {
                        "messages": concise_messages,
                        "max_tokens": retry_max,
                    }
                    if is_statement_req and (request.temperature or 0.0) < 0.2:
                        retry_updates["temperature"] = 0.2
                    retry_req = request.model_copy(update=retry_updates)
                    retry_resp = self.generate(retry_req)
                    if on_response is not None:
                        on_response(retry_resp, f"{purpose}_length_retry")
                    if retry_resp.finish_reason == FinishReason.STOP or _is_valid_json_payload(
                        retry_resp.content
                    ):
                        response = retry_resp.model_copy(
                            update={"finish_reason": FinishReason.STOP}
                        )
                    else:
                        response = retry_resp
                # Bounded continuation attempt if still truncated
                if response.finish_reason == FinishReason.LENGTH and not _is_valid_json_payload(
                    response.content
                ):
                    if is_statement_req:
                        # Reset from original messages rather than echoing the truncated repetitive loop.
                        cont_messages = [
                            *messages,
                            ChatMessage(
                                role=MessageRole.USER,
                                content=(
                                    "STOP enumerating roster items! Your previous SQL truncated again at token limit because it listed per-function UNION ALL rows.\n"
                                    "STRICT RULE: Output ONLY a minimal SELECT for THIS exact step's purpose and expected columns (NEVER repeat `SELECT version()` unless this step specifically checks version) with AT MOST 5 rows (either probing 5 real built-in calls or 5 grouped family summary rows like `('A-B Bitwise/Box', 'N/A', 'Unsupported PG types')`), "
                                    "ZERO individual roster CTEs (`SELECT 'ABBREV' UNION ALL ...` is FORBIDDEN), and <= 500 output tokens total. Return ONLY the complete valid JSON object."
                                ),
                            ),
                        ]
                        cont_req = request.model_copy(
                            update={"messages": cont_messages, "max_tokens": 4096, "temperature": 0.25}
                        )
                    else:
                        cont_messages = [
                            *messages,
                            ChatMessage(role=MessageRole.ASSISTANT, content=response.content or ""),
                            ChatMessage(
                                role=MessageRole.USER,
                                content=(
                                    "Your previous JSON response was cut off before completion. "
                                    "Keep reasoning minimal, shrink SQL to <= 12 concise UNION ALL rows if enumerating, and return ONLY the complete, valid JSON object "
                                    "matching the required schema."
                                ),
                            ),
                        ]
                        cont_req = request.model_copy(
                            update={"messages": cont_messages, "max_tokens": max(request.max_tokens or 4096, 8192)}
                        )
                    cont_resp = self.generate(cont_req)
                    if on_response is not None:
                        on_response(cont_resp, f"{purpose}_length_continuation")
                    if cont_resp.finish_reason == FinishReason.STOP or _is_valid_json_payload(
                        cont_resp.content
                    ):
                        response = cont_resp.model_copy(
                            update={"finish_reason": FinishReason.STOP}
                        )
                    else:
                        response = cont_resp

        if response.finish_reason != FinishReason.STOP:
            raise ProviderFormatError(
                f"Model response did not complete normally ({response.finish_reason.value})."
            )
        exact_leak = any(s in response.content for s in getattr(redactor, "_exact_secrets", ()))
        dsn_leak = bool(_DSN_PASSWORD_PATTERN.search(response.content))
        explicit_pats = [p for p in _CREDENTIAL_PATTERNS if "{32,}" not in p.pattern]
        pattern_leak = any(p.search(response.content) for p in explicit_pats)
        if exact_leak or dsn_leak or pattern_leak:
            raise ProviderFormatError("Model response contained a credential and was rejected.")
        return response

    def estimate_tokens(self, text: str) -> int:
        """Estimate token count from character length (D-87).

        D-87 specifies:
        Token estimation is characters / 3 rounded up, a deliberate over-estimate,
        with a 20 percent safety margin.
        Formula: ceil(ceil(len(text) / 3) * 1.2)
        """
        if not text:
            return 0
        raw_estimate = math.ceil(len(text) / 3.0)
        with_margin = math.ceil(raw_estimate * 1.2)
        return with_margin
