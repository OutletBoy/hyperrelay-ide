"""
Phase 2: Model-Specific Hints Registry
=======================================
A typed, provider/model-aware hint system that injects small, high-signal
behavioral nudges into the prompt in a deterministic way.

Design Principles:
- Data-driven (registry-based)
- Unit-testable (no hidden behavior)
- Non-invasive (safe defaults, returns empty when unknown)
- Deterministic (first match wins)

Hard Invariants:
- INVARIANT A: Model hints injected at exactly one location
- INVARIANT B: Unknown models/providers yield "" (not exception)
- INVARIANT C: First match wins for deterministic resolution
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Protocol


@dataclass(frozen=True)
class ModelDescriptor:
    """
    Describes a model for hint matching.
    
    Attributes:
        provider: Provider string (e.g., "google", "anthropic", "openai", "xai", "deepseek")
        model: Model identifier (e.g., "gemini-2.5-flash", "claude-sonnet-4")
    """
    provider: str
    model: str


class ModelHintProvider(Protocol):
    """Protocol for model hint providers."""
    
    def get_hint(self, descriptor: ModelDescriptor) -> str:
        """
        Return a short hint string, or empty string if none applies.
        
        Args:
            descriptor: ModelDescriptor with provider and model info
            
        Returns:
            Hint string or "" if no match
        """
        ...


@dataclass(frozen=True)
class StaticHintRule:
    """
    A static rule for matching provider/model and returning a hint.
    
    Matching is case-insensitive substring matching.
    Both match_provider_substr and match_model_substr can be specified;
    if both are set, BOTH must match for the rule to apply.
    
    Attributes:
        match_provider_substr: Substring to match in provider (case-insensitive)
        match_model_substr: Substring to match in model (case-insensitive)
        hint: The hint text to return if this rule matches
    """
    match_provider_substr: Optional[str] = None
    match_model_substr: Optional[str] = None
    hint: str = ""
    
    def matches(self, descriptor: ModelDescriptor) -> bool:
        """
        Check if this rule matches the given descriptor.
        
        Args:
            descriptor: ModelDescriptor to check against
            
        Returns:
            True if rule matches, False otherwise
        """
        provider_lower = descriptor.provider.lower() if descriptor.provider else ""
        model_lower = descriptor.model.lower() if descriptor.model else ""
        
        # If provider substr specified, it must match
        if self.match_provider_substr:
            if self.match_provider_substr.lower() not in provider_lower:
                return False
        
        # If model substr specified, it must match
        if self.match_model_substr:
            if self.match_model_substr.lower() not in model_lower:
                return False
        
        # At least one condition must be specified for a valid rule
        if not self.match_provider_substr and not self.match_model_substr:
            return False
        
        return True


class StaticModelHintProvider:
    """
    A model hint provider that uses a static list of rules.
    
    Resolution is deterministic: first matching rule wins.
    If no rules match, returns empty string (INVARIANT B).
    """
    
    def __init__(self, rules: List[StaticHintRule]):
        """
        Initialize with a list of rules.
        
        Args:
            rules: List of StaticHintRule to evaluate in order
        """
        self._rules = list(rules)
    
    def get_hint(self, descriptor: ModelDescriptor) -> str:
        """
        Get the hint for a model descriptor.
        
        INVARIANT C: First match wins for deterministic resolution.
        INVARIANT B: Returns "" if no match (never raises).
        
        Args:
            descriptor: ModelDescriptor with provider and model info
            
        Returns:
            Hint string from first matching rule, or "" if no match
        """
        for rule in self._rules:
            if rule.matches(descriptor):
                return rule.hint
        return ""
    
    @property
    def rules(self) -> List[StaticHintRule]:
        """Return a copy of the rules list."""
        return list(self._rules)


# ════════════════════════════════════════════════════════════════════════════
# DEFAULT MODEL HINTS REGISTRY
# ════════════════════════════════════════════════════════════════════════════
# These hints are short, high-signal behavioral nudges based on observed
# model tendencies. They are NOT provider dialect instructions (those belong
# in provider_dialects.py).
#
# Rule Order Matters: More specific rules should come before general ones.
# ════════════════════════════════════════════════════════════════════════════

DEFAULT_HINT_RULES: List[StaticHintRule] = [
    # ─────────────────────────────────────────────────────────────────────────
    # Google / Gemini
    # Tendency: Over-verifies work, re-reads files unnecessarily
    # ─────────────────────────────────────────────────────────────────────────
    StaticHintRule(
        match_provider_substr="google",
        hint="You tend to over-verify. Trust your edits. Don't re-read files immediately after writing them."
    ),
    StaticHintRule(
        match_model_substr="gemini",
        hint="You tend to over-verify. Trust your edits. Don't re-read files immediately after writing them."
    ),
    
    # ─────────────────────────────────────────────────────────────────────────
    # Anthropic / Claude
    # Tendency: Can be verbose; benefits from brevity reminder
    # ─────────────────────────────────────────────────────────────────────────
    StaticHintRule(
        match_provider_substr="anthropic",
        hint="Keep output terse unless the user requests detail. Avoid unnecessary preamble."
    ),
    StaticHintRule(
        match_model_substr="claude",
        hint="Keep output terse unless the user requests detail. Avoid unnecessary preamble."
    ),
    
    # ─────────────────────────────────────────────────────────────────────────
    # OpenAI / GPT
    # Tendency: Sometimes hallucinates APIs or imports
    # ─────────────────────────────────────────────────────────────────────────
    StaticHintRule(
        match_provider_substr="openai",
        hint="Verify imports exist before using them. Don't invent APIs or methods that don't exist."
    ),
    StaticHintRule(
        match_model_substr="gpt",
        hint="Verify imports exist before using them. Don't invent APIs or methods that don't exist."
    ),
    
    # ─────────────────────────────────────────────────────────────────────────
    # XAI / Grok
    # Tendency: Can skip steps; needs thoroughness reminder
    # ─────────────────────────────────────────────────────────────────────────
    StaticHintRule(
        match_provider_substr="xai",
        hint="Be thorough. Don't skip steps. Verify each action completes before proceeding."
    ),
    StaticHintRule(
        match_model_substr="grok",
        hint="Be thorough. Don't skip steps. Verify each action completes before proceeding."
    ),
    
    # ─────────────────────────────────────────────────────────────────────────
    # DeepSeek
    # Tendency: Reasoning model; keep output concise, avoid tool hallucinations
    # Note: DeepSeek does NOT support vision (text-only)
    # ─────────────────────────────────────────────────────────────────────────
    StaticHintRule(
        match_provider_substr="deepseek",
        hint="Reason step-by-step internally. Keep final output concise. Use only tools that exist."
    ),
    StaticHintRule(
        match_model_substr="deepseek",
        hint="Reason step-by-step internally. Keep final output concise. Use only tools that exist."
    ),
]

# The default provider instance used by LLMBridge
DEFAULT_MODEL_HINT_PROVIDER = StaticModelHintProvider(DEFAULT_HINT_RULES)


def get_model_hint(provider: str, model: str) -> str:
    """
    Convenience function to get a model hint.
    
    Args:
        provider: Provider string (e.g., "google", "openai")
        model: Model identifier (e.g., "gemini-2.5-flash")
        
    Returns:
        Hint string or "" if no match
    """
    descriptor = ModelDescriptor(provider=provider, model=model)
    return DEFAULT_MODEL_HINT_PROVIDER.get_hint(descriptor)
