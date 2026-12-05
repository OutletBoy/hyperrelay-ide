"""
Token Monitor for HyperRelay T1.5
===================================
Continuous token usage monitor for context growth detection.

Fires at THREE points (not just mid-loop):
  1. After each tool result is appended (mid-stream, in loop.py)
  2. Before the next user message is appended (pre-turn, in routes.py)
  3. After LLM streaming response completes (post-response, in routes.py)

Why all three? A streaming LLM response can itself push context past
the threshold. If we only check between tool calls, the next user
message arrives into an already-overflowed context.

Phase: T1.5 — Context Extension & Compaction Pipeline
Author: Cascade (PSA)
Invariant: C (Tool Loop Integrity — never interrupts a running tool)

Usage:
    monitor = TokenMonitor(model="gpt-5.1", config=summarizer_config)
    monitor.update(messages)
    if monitor.should_compact:
        # trigger compaction
        monitor.reset()
"""

import json
from typing import Dict, List, Optional

from .token_counter import estimate_tokens, get_token_limit


class TokenMonitor:
    """
    Continuous token usage monitor for context growth.

    Tracks accumulated token count across messages and signals when
    compaction thresholds are reached. Stateless between resets —
    each update() recomputes from the full message list.

    Thresholds (configurable via relay/config.json):
      - 80%: memory_flush_pct — pre-flush warning (logging only)
      - 85%: sre_compact_pct — trigger full compaction pipeline
      - 95%: force_truncate_pct — emergency truncation (skip flush + SRE)
    """

    def __init__(self, model: str, config: Dict):
        """
        Initialize TokenMonitor.

        Args:
            model: Model identifier for context limit lookup.
            config: Full summarizer config dict (from load_summarizer_config()).
        """
        self.model = model
        self.token_limit = get_token_limit(model)
        self._accumulated_tokens = 0
        self._pending_compact = False
        self._force_truncate = False
        self._usage_pct = 0.0
        self._baseline_snapshot = 0  # Set by routes.py before agentic loop starts

        thresholds = config.get("thresholds", {})
        self.flush_threshold = thresholds.get("memory_flush_pct", 0.80)
        self.compact_threshold = thresholds.get("sre_compact_pct", 0.85)
        self.force_threshold = thresholds.get("force_truncate_pct", 0.95)

    def update(self, messages: List[Dict]) -> None:
        """
        Update token estimate from the current message list.

        Must be called AFTER a message is appended to the list (tool result,
        assistant response, etc.). Recomputes total tokens from scratch to
        avoid drift from incremental counting.

        Args:
            messages: The current full message list.
        """
        if not messages:
            self._accumulated_tokens = 0
            self._usage_pct = 0.0
            self._pending_compact = False
            self._force_truncate = False
            return

        self._accumulated_tokens = sum(
            estimate_tokens(json.dumps(m, default=str)) for m in messages
        )

        self._usage_pct = (
            self._accumulated_tokens / self.token_limit
            if self.token_limit > 0
            else 1.0
        )

        if self._usage_pct >= self.force_threshold:
            self._pending_compact = True
            self._force_truncate = True
        elif self._usage_pct >= self.compact_threshold:
            self._pending_compact = True
            self._force_truncate = False

    @property
    def should_compact(self) -> bool:
        """Whether compaction should be triggered (85%+ usage)."""
        return self._pending_compact

    @property
    def should_force_truncate(self) -> bool:
        """Whether emergency truncation is needed (95%+ usage)."""
        return self._force_truncate

    @property
    def usage_percentage(self) -> float:
        """Current usage as a decimal (0.0 to 1.0+)."""
        return self._usage_pct

    @property
    def accumulated_tokens(self) -> int:
        """Current accumulated token count from last update()."""
        return self._accumulated_tokens

    def reset(self) -> None:
        """
        Reset compaction signals after compaction completes.

        Called after check_and_act() returns successfully. Does NOT reset
        accumulated_tokens — those are recomputed on next update().
        """
        self._pending_compact = False
        self._force_truncate = False

    def switch_model(self, new_model: str) -> None:
        """
        Update the model and token limit (e.g., during handoff).

        After switching, the usage percentage is recalculated against
        the new model's limit. This may trigger compaction if the new
        model has a smaller context window.

        Args:
            new_model: New model identifier.
        """
        self.model = new_model
        self.token_limit = get_token_limit(new_model)

        # Recalculate usage against new limit
        if self.token_limit > 0 and self._accumulated_tokens > 0:
            self._usage_pct = self._accumulated_tokens / self.token_limit
            if self._usage_pct >= self.force_threshold:
                self._pending_compact = True
                self._force_truncate = True
            elif self._usage_pct >= self.compact_threshold:
                self._pending_compact = True
                self._force_truncate = False

    def get_status(self) -> Dict:
        """
        Return current monitor status for logging and diagnostics.

        Returns:
            Dict with model, tokens, limit, usage_pct, thresholds,
            and current signal states.
        """
        return {
            "model": self.model,
            "accumulated_tokens": self._accumulated_tokens,
            "token_limit": self.token_limit,
            "usage_pct": round(self._usage_pct, 4),
            "should_compact": self._pending_compact,
            "should_force_truncate": self._force_truncate,
            "thresholds": {
                "flush": self.flush_threshold,
                "compact": self.compact_threshold,
                "force": self.force_threshold
            }
        }
