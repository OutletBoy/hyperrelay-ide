"""
Rebuild Engine -- Shared Usage-Emission Gate
============================================
Provides a lightweight, per-turn single-shot barrier that prevents provider
stream handlers from emitting duplicate ``InputTokensUsed`` and
``OutputTokensUsed`` events when a streaming API delivers ``usage_metadata``
on more than one chunk in a single turn.

Typical pattern in streaming LLM APIs: a "rolling total" field that is
re-transmitted on every chunk rather than emitted once at stream close.
Without a gate, a turn-handler that uses ``+=`` accumulation will multiply
the real token count by the number of chunks that carried the field.

Each provider stream normaliser instantiates exactly ONE ``UsageGate`` at
the start of its streaming loop and threads it through the per-chunk
dispatch path. Once the first non-zero prompt count is observed, subsequent
chunks that also carry a prompt count are silently dropped. The same
one-shot policy applies to completion (output) tokens.

This module intentionally carries zero dependencies beyond the Python
standard library so that any provider normaliser can import it without
creating circular dependency chains.
"""

from __future__ import annotations

__all__ = ["UsageGate"]


class UsageGate:
    """Per-turn single-shot barrier for provider token-usage events.

    Instantiate once per streaming turn at the loop boundary; pass to every
    per-chunk usage-extraction helper. The gate ensures that regardless of
    how many chunks the provider places ``usage_metadata`` on, only the
    first observed non-zero prompt count yields an ``InputTokensUsed`` event
    and only the first observed non-zero completion count yields an
    ``OutputTokensUsed`` event for that turn.

    Attributes
    ----------
    prompt_emitted:
        True once an ``InputTokensUsed`` event has been cleared for emission
        this turn. Set by the caller after emitting; gates all subsequent
        prompt-count observations.
    completion_emitted:
        True once an ``OutputTokensUsed`` event has been cleared for
        emission this turn. Set by the caller after emitting; gates all
        subsequent completion-count observations.
    cache_emitted:
        True once a ``CacheTokensUsed`` event has been cleared for emission
        this turn (C3). Gated for the same reason as the other two, and the
        consequence of not gating it is worse: the cache record feeds the
        floor self-check and the cost dashboard, so a rolling-total field
        re-read on every chunk would inflate measured savings rather than
        merely inflate a token count.

    Notes
    -----
    The gate is not thread-safe. Each streaming turn runs inside a single
    async generator; shared access across coroutines is not expected.
    """

    __slots__ = ("prompt_emitted", "completion_emitted", "cache_emitted")

    def __init__(self) -> None:
        self.prompt_emitted: bool = False
        self.completion_emitted: bool = False
        self.cache_emitted: bool = False
