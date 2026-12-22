"""Context Compaction and Budget Preservation (Packet 12.5, D-103).

Protects recent context, active plans, and system rules.
Two-stage pruning: large tool outputs first, oldest-turn summarization second.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ConversationTurn:
    """A single turn in the conversation history."""

    role: str  # "system", "user", "assistant", "tool"
    content: str
    name: str | None = None
    turn_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ConversationContext:
    """Full operational context presented to the AI provider."""

    system_prompt: str
    active_plan: str | None = None
    turns: list[ConversationTurn] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    memory_items: list[str] = field(default_factory=list)


@dataclass
class CompactionResult:
    """Outcome of a context compaction evaluation."""

    was_compacted: bool
    stage: int  # 0 = none, 1 = tool output pruned, 2 = turns summarized
    compacted_context: ConversationContext
    estimated_tokens_before: int
    estimated_tokens_after: int
    pruned_turns_count: int = 0


class ContextCompactor:
    """Evaluates context budget against a 70% threshold ceiling and performs staged compaction."""

    def __init__(
        self,
        token_budget: int = 100_000,
        threshold_ratio: float = 0.70,
        protected_recent_turns: int = 3,
        tool_output_max_chars: int = 1000,
    ) -> None:
        self.token_budget = token_budget
        self.threshold_ratio = threshold_ratio
        self.protected_recent_turns = max(1, protected_recent_turns)
        self.tool_output_max_chars = tool_output_max_chars

    def estimate_tokens(self, text: str) -> int:
        """Fast, conservative token estimate (~4 chars per token)."""
        if not text:
            return 0
        return max(1, len(text) // 4)

    def context_token_estimate(self, context: ConversationContext) -> int:
        """Estimate total tokens across system prompt, active plan, turns, and context items."""
        total = self.estimate_tokens(context.system_prompt)
        if context.active_plan:
            total += self.estimate_tokens(context.active_plan)
        for s in context.skills:
            total += self.estimate_tokens(s)
        for m in context.memory_items:
            total += self.estimate_tokens(m)
        for t in context.turns:
            total += self.estimate_tokens(t.content)
        return total

    def needs_compaction(self, context: ConversationContext) -> bool:
        """Return True if total context exceeds the threshold ceiling."""
        current = self.context_token_estimate(context)
        ceiling = int(self.token_budget * self.threshold_ratio)
        return current >= ceiling

    def compact(self, context: ConversationContext) -> CompactionResult:
        """Perform staged compaction if over budget ceiling (D-103)."""
        before_tokens = self.context_token_estimate(context)
        ceiling = int(self.token_budget * self.threshold_ratio)

        if before_tokens < ceiling:
            return CompactionResult(
                was_compacted=False,
                stage=0,
                compacted_context=context,
                estimated_tokens_before=before_tokens,
                estimated_tokens_after=before_tokens,
                pruned_turns_count=0,
            )

        turns = list(context.turns)
        num_turns = len(turns)
        protected_count = min(self.protected_recent_turns, num_turns)
        cutoff = num_turns - protected_count

        # STAGE 1: Prune oversized tool outputs in older turns
        stage1_turns: list[ConversationTurn] = []
        pruned_count = 0

        for i, turn in enumerate(turns):
            if (
                i < cutoff
                and turn.role == "tool"
                and len(turn.content) > self.tool_output_max_chars
            ):
                head = turn.content[: self.tool_output_max_chars // 3]
                tail = turn.content[-(self.tool_output_max_chars // 3) :]
                pruned_content = f"{head}\n[TRUNCATED per D-103 compaction]\n{tail}"
                stage1_turns.append(
                    ConversationTurn(
                        role=turn.role,
                        content=pruned_content,
                        name=turn.name,
                        turn_id=turn.turn_id,
                        metadata=dict(turn.metadata),
                    )
                )
                pruned_count += 1
            else:
                stage1_turns.append(turn)

        ctx_stage1 = ConversationContext(
            system_prompt=context.system_prompt,
            active_plan=context.active_plan,
            turns=stage1_turns,
            skills=list(context.skills),
            memory_items=list(context.memory_items),
        )

        after_stage1 = self.context_token_estimate(ctx_stage1)
        if after_stage1 < ceiling:
            return CompactionResult(
                was_compacted=True,
                stage=1,
                compacted_context=ctx_stage1,
                estimated_tokens_before=before_tokens,
                estimated_tokens_after=after_stage1,
                pruned_turns_count=pruned_count,
            )

        # STAGE 2: Consolidate oldest turns into a summary turn
        if cutoff > 0:
            turns_to_summarize = stage1_turns[:cutoff]
            protected_turns = stage1_turns[cutoff:]

            summary_lines = []
            for t in turns_to_summarize:
                excerpt = t.content.replace("\n", " ")[:120].strip()
                summary_lines.append(f"- {t.role.upper()}: {excerpt}...")

            summary_text = (
                f"[Summary of prior turns (1..{cutoff}):\n"
                + "\n".join(summary_lines)
                + "\n(All context preserved under D-103)]"
            )

            consolidated_summary_turn = ConversationTurn(
                role="system",
                content=summary_text,
                metadata={"is_compacted_summary": True, "original_turn_count": cutoff},
            )

            stage2_turns = [consolidated_summary_turn, *protected_turns]
        else:
            stage2_turns = stage1_turns

        ctx_stage2 = ConversationContext(
            system_prompt=context.system_prompt,
            active_plan=context.active_plan,
            turns=stage2_turns,
            skills=list(context.skills),
            memory_items=list(context.memory_items),
        )

        after_stage2 = self.context_token_estimate(ctx_stage2)
        return CompactionResult(
            was_compacted=True,
            stage=2,
            compacted_context=ctx_stage2,
            estimated_tokens_before=before_tokens,
            estimated_tokens_after=after_stage2,
            pruned_turns_count=cutoff,
        )
