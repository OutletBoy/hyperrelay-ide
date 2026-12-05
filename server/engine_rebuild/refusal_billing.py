"""
Rebuild Engine -- What a Refused Request Costs, in Plain Words
==============================================================
refusalnotice RN-1. When a model declines, the person is told whether the
request was charged, in the words of THAT provider's published rule. Each
rule below is quoted from the provider's current page (read 2026-09-26); a
provider that publishes no refusal-specific rule is billed by the tokens it
reports, and the line says so with the counts.

- Anthropic, build-with-claude/refusals-and-fallback, "How refusals are
  billed" -- applies on every platform (Claude API, Amazon Bedrock, Google
  Cloud, Microsoft Foundry): a refusal before any output is billed when its
  category is ``bio``, ``frontier_llm`` or ``reasoning_extraction``; "A
  refusal before any output in any other category, or with a null category,
  is not billed." "A mid-stream refusal bills the input tokens and the output
  already streamed at normal rates." The billed set "may change".
- Google Cloud Vertex AI pricing: "Prediction requests that lead to filtered
  responses are charged for the input only."
- Gemini API pricing, OpenAI, DeepSeek ("The expense = number of tokens x
  price"), xAI: no refusal-specific rule; the request's reported tokens.
- Ollama, LM Studio: the model runs on the person's own machine; no provider
  bills it.
- Amazon Bedrock (non-Claude), custom OpenAI-compatible endpoints, unknown
  providers: no rule on record, so the line says it may be charged.

The Anthropic rule follows the REFUSAL CHANNEL (a Claude refusal on any
platform); every other rule follows the platform the request went to.
"""

from __future__ import annotations

RULES_READ = "2026-09-26"

# Anthropic stop_details.category values, from the vendor's category table.
# Closed at RULES_READ; a category outside both sets reads as "unknown".
ANTHROPIC_BILLED_BEFORE_OUTPUT = frozenset({"bio", "frontier_llm", "reasoning_extraction"})
ANTHROPIC_FREE_BEFORE_OUTPUT = frozenset({"cyber", "general_harms"})

# Every Provider value -> its billing rule family. Pinned against the
# Provider enum by tests/test_refusalnotice.py, so a new provider cannot
# arrive without a line.
PLATFORM_RULES: dict[str, str] = {
    "anthropic": "anthropic",
    "bedrock": "unknown",       # Claude on Bedrock is caught by the channel
    "vertex": "input_only",
    "google": "tokens_reported",
    "openai": "tokens_reported",
    "deepseek": "tokens_reported",
    "xai": "tokens_reported",
    "ollama": "local",
    "lmstudio": "local",
    "openai_compat": "unknown",
    "unknown": "unknown",
}

_NAMES = {
    "google": "Google", "openai": "OpenAI", "deepseek": "DeepSeek", "xai": "xAI",
}

_UNKNOWN_LINE = (
    "May be charged: HyperRelay has no record of how this provider bills a "
    "declined request; its billing page has the answer."
)


def _anthropic(category: str, stage: str) -> tuple[str, str]:
    if stage == "mid_stream":
        return ("billed_so_far",
                "Charged at normal rates for what was sent and the part written "
                "before it stopped (Anthropic's rule for a refusal part-way through).")
    if stage != "before_output":
        return "unknown", _UNKNOWN_LINE
    if category in ANTHROPIC_BILLED_BEFORE_OUTPUT:
        return ("billed",
                "Charged like a normal request: Anthropic bills a refusal in this "
                "area even though nothing was written.")
    if not category or category in ANTHROPIC_FREE_BEFORE_OUTPUT:
        return ("not_billed",
                "Not charged: Anthropic does not bill a refusal like this one when "
                "it comes before anything is written.")
    return ("unknown",
            "May be charged: Anthropic has not said whether it bills this area; "
            "its refusals page lists the areas it bills.")


def _tokens(platform: str, input_tokens: int, output_tokens: int) -> tuple[str, str]:
    name = _NAMES.get(platform, "The provider")
    counts = ""
    if input_tokens or output_tokens:
        counts = f": {input_tokens} tokens sent and {output_tokens} written"
    return ("tokens_reported",
            f"{name} has no separate price for a refusal, so it bills the tokens "
            f"it counted for this request{counts}.")


def billing_for(
    channel: str,
    platform: str,
    category: str,
    stage: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
) -> tuple[str, str]:
    """Return ``(billing_rule, billing_line)`` for one refused request.

    ``channel`` is the provider whose refusal signal was read (the bridge's
    name); ``platform`` is the provider the request was sent to.
    """
    if channel == "anthropic":
        return _anthropic(category, stage)
    key = platform if platform and platform != "unknown" else ""
    rule = PLATFORM_RULES.get(key, "unknown") if key else "unknown"
    if rule == "input_only":
        return ("input_only",
                "Charged only for what was sent: Google Cloud does not bill the "
                "reply it filtered.")
    if rule == "tokens_reported":
        return _tokens(key, input_tokens, output_tokens)
    if rule == "local":
        return ("local",
                "No charge from any provider: this model runs on your own machine.")
    return "unknown", _UNKNOWN_LINE
