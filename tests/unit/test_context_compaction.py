"""Unit tests for Context Compaction & Budget Preservation (Packet 12.5).

Enforces D-103:
- Budget monitoring with 70% threshold ceiling.
- Two-stage compaction: large tool output truncation first, oldest-turn summarization second.
- Hard protection: active plan, system rules, and last 3 turns are immutable.
- Retrieval/preservation verification after compaction.
"""

from __future__ import annotations

from unsql.ai.compaction import (
    ContextCompactor,
    ConversationContext,
    ConversationTurn,
)


def test_no_compaction_under_threshold() -> None:
    """When context usage is below 70% of budget, compaction is a no-op."""
    compactor = ContextCompactor(token_budget=10_000, threshold_ratio=0.70)
    context = ConversationContext(
        system_prompt="You are UNSQL database assistant.",
        active_plan="1. Inspect orders table\n2. Add index on status",
        turns=[
            ConversationTurn(role="user", content="Hi"),
            ConversationTurn(role="assistant", content="Hello! How can I help?"),
        ],
    )

    assert compactor.needs_compaction(context) is False
    result = compactor.compact(context)
    assert result.was_compacted is False
    assert len(result.compacted_context.turns) == 2


def test_stage_one_large_tool_output_truncation() -> None:
    """Stage 1 truncates large tool outputs in older turns while preserving recent turns."""
    compactor = ContextCompactor(
        token_budget=2000,
        threshold_ratio=0.50,  # 1000 tokens ceiling
        protected_recent_turns=3,
        tool_output_max_chars=200,
    )

    huge_tool_output = "ROW_DATA_LINE\n" * 500  # ~7000 chars, ~1750 tokens
    context = ConversationContext(
        system_prompt="System rules (immutable)",
        active_plan="Active Plan (immutable)",
        turns=[
            # Old turns (eligible for output pruning)
            ConversationTurn(role="user", content="Select all records from log"),
            ConversationTurn(role="tool", content=huge_tool_output, name="execute_query"),
            # Recent turns (protected: 3 turns)
            ConversationTurn(role="assistant", content="Found 500 log rows."),
            ConversationTurn(role="user", content="What was the error in the last row?"),
            ConversationTurn(role="assistant", content="The error was timeout."),
        ],
    )

    assert compactor.needs_compaction(context) is True
    result = compactor.compact(context)

    assert result.was_compacted is True
    assert result.stage == 1  # Solved at stage 1 without needing summarization
    compacted = result.compacted_context

    # Old tool turn was pruned
    old_tool = compacted.turns[1]
    assert old_tool.role == "tool"
    assert len(old_tool.content) <= 300
    assert "[TRUNCATED per D-103 compaction]" in old_tool.content

    # System prompt, active plan, and recent 3 turns remain verbatim
    assert compacted.system_prompt == "System rules (immutable)"
    assert compacted.active_plan == "Active Plan (immutable)"
    assert compacted.turns[-3].content == "Found 500 log rows."
    assert compacted.turns[-2].content == "What was the error in the last row?"
    assert compacted.turns[-1].content == "The error was timeout."


def test_stage_two_oldest_turn_summarization() -> None:
    """Stage 2 summarises oldest conversation turns when pruning tool outputs is insufficient."""
    compactor = ContextCompactor(
        token_budget=1000,
        threshold_ratio=0.70,  # 700 tokens ceiling
        protected_recent_turns=3,
    )

    # 10 conversational turns with substantial text (no tool outputs to prune)
    old_turns = [
        ConversationTurn(role="user", content=f"User discussion message number {i} " * 20)
        for i in range(8)
    ]
    recent_turns = [
        ConversationTurn(role="user", content="Recent query 1"),
        ConversationTurn(role="assistant", content="Recent response 1"),
        ConversationTurn(role="user", content="Recent query 2"),
    ]

    context = ConversationContext(
        system_prompt="System invariant rules",
        active_plan="Step 1: Verify data\nStep 2: Commit transaction",
        turns=old_turns + recent_turns,
    )

    assert compactor.needs_compaction(context) is True
    result = compactor.compact(context)

    assert result.was_compacted is True
    assert result.stage == 2
    compacted = result.compacted_context

    # First turn is now a consolidated summary
    assert compacted.turns[0].role == "system"
    assert "Summary of prior turns" in compacted.turns[0].content

    # System rules, active plan, and last 3 turns remain untouched
    assert compacted.system_prompt == "System invariant rules"
    assert compacted.active_plan == "Step 1: Verify data\nStep 2: Commit transaction"
    assert compacted.turns[-3].content == "Recent query 1"
    assert compacted.turns[-2].content == "Recent response 1"
    assert compacted.turns[-1].content == "Recent query 2"


def test_active_plan_and_system_prompt_never_discarded() -> None:
    """Even under extreme pressure, active plan and system prompt are strictly protected."""
    compactor = ContextCompactor(
        token_budget=500,
        threshold_ratio=0.10,
        protected_recent_turns=1,
    )

    context = ConversationContext(
        system_prompt="CRITICAL SYSTEM RULES: Never drop tables.",
        active_plan="ACTIVE COMMITMENT: Finish migration batch 4.",
        turns=[
            ConversationTurn(role="user", content="Message A " * 50),
            ConversationTurn(role="assistant", content="Message B " * 50),
            ConversationTurn(role="user", content="Latest command"),
        ],
    )

    result = compactor.compact(context)
    compacted = result.compacted_context

    assert "CRITICAL SYSTEM RULES" in compacted.system_prompt
    assert "ACTIVE COMMITMENT" in compacted.active_plan
    assert compacted.turns[-1].content == "Latest command"
