"""
Adaptive Context Window for HyperRelay T1.5
=============================================
Token-based recent message window replacing the fixed MAX_RECENT_MESSAGES=8.

Instead of keeping a fixed number of messages (unpredictable: 8 short msgs
= 200 tokens, 8 tool results = 96K tokens), this keeps messages that FIT
within a model-aware token budget (3K-10K tokens).

Phase: T1.5 — Context Extension & Compaction Pipeline
Author: Cascade (PSA)
Invariant: K (Token-Based Windowing)

Usage:
    window = AdaptiveContextWindow(config)
    recent, tokens = window.calculate_recent_window(messages, model)
"""

import json
from typing import Dict, List, Tuple, Optional

from .token_counter import estimate_tokens, get_token_limit
from .context_utils import token_budget_slice, model_recent_budget


class AdaptiveContextWindow:
    """
    Token-based recent message window (replaces count-based MAX_RECENT_MESSAGES=8).

    The budget is model-aware:
      >=500K model  -> 10K recent tokens
      128K-500K     ->  8K recent tokens
      32K-128K      ->  5K recent tokens
      <32K          ->  3K recent tokens

    Always keeps at least min_messages (2) for conversational coherence.
    Never truncates mid-message -- keeps whole messages only.
    """

    def __init__(self, config: Dict):
        """
        Initialize from summarizer config.

        Args:
            config: Full summarizer config dict (from load_summarizer_config()).
                    Expected keys under 'adaptive_window':
                      - enabled (bool, default True)
                      - min_recent_messages (int, default 2)
                      - recent_token_budget (int or None, default None = auto)
        """
        adaptive = config.get("adaptive_window", {})
        self.enabled = adaptive.get("enabled", True)
        self.min_messages = adaptive.get("min_recent_messages", 2)
        self.custom_budget = adaptive.get("recent_token_budget", None)

    def calculate_recent_window(
        self,
        messages: List[Dict],
        model: str,
        manifest_tokens: int = 0
    ) -> Tuple[List[Dict], int]:
        """
        Calculate which recent messages to keep, based on token budget.

        When enabled, uses token-based windowing. When disabled, falls back
        to the legacy count-based MAX_RECENT_MESSAGES=8 behavior for
        backward compatibility (Invariant F / SLO-6).

        Args:
            messages: Full message list (oldest first).
            model: Model identifier for context limit lookup.
            manifest_tokens: Tokens already used by the checkpoint manifest.
                             Subtracted from the available budget so we don't
                             crowd out the manifest.

        Returns:
            (recent_messages, total_tokens)
        """
        if not messages:
            return [], 0

        if not self.enabled:
            # Legacy fallback: count-based (MAX_RECENT_MESSAGES = 8)
            recent = messages[-8:] if len(messages) > 8 else list(messages)
            total = sum(
                estimate_tokens(json.dumps(m, default=str)) for m in recent
            )
            return recent, total

        model_limit = get_token_limit(model)

        # Determine token budget for recent messages (model-aware)
        if self.custom_budget is not None:
            budget = self.custom_budget
        else:
            budget = model_recent_budget(model_limit)

        # Subtract manifest from available budget if present,
        # but never go below a minimum floor (400 tokens ~ 2 short messages)
        budget = max(budget - manifest_tokens, 400)

        # Use the shared token_budget_slice for the actual windowing
        recent, total_tokens = token_budget_slice(
            messages,
            max_tokens=budget,
            min_messages=self.min_messages
        )

        return recent, total_tokens

    def get_budget_info(self, model: str, manifest_tokens: int = 0) -> Dict:
        """
        Return diagnostic info about the current budget configuration.
        Useful for logging and the Context Wheel UI.

        Args:
            model: Model identifier.
            manifest_tokens: Current manifest token count.

        Returns:
            Dict with enabled, budget, model_limit, effective_budget.
        """
        model_limit = get_token_limit(model)

        if not self.enabled:
            return {
                "enabled": False,
                "mode": "legacy_count",
                "max_messages": 8,
                "model_limit": model_limit
            }

        if self.custom_budget is not None:
            raw_budget = self.custom_budget
            mode = "custom"
        else:
            raw_budget = model_recent_budget(model_limit)
            mode = "auto"

        effective_budget = max(raw_budget - manifest_tokens, 400)

        return {
            "enabled": True,
            "mode": mode,
            "raw_budget": raw_budget,
            "manifest_tokens": manifest_tokens,
            "effective_budget": effective_budget,
            "min_messages": self.min_messages,
            "model_limit": model_limit
        }
