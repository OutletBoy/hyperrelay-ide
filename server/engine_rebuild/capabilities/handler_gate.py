"""Static shipped-handler registry -- the ADR-026 'a comment is not a handler'
rule as a first-class merge input. Keyed on BOTH the capability provider AND the
RAW record provider (claude_code detects as anthropic but its search is
SDK-managed -> a TRUE descriptor would render a dead control; spec Sec 6)."""
from __future__ import annotations

# Providers with a SHIPPED Rebuild web-search delivery path today:
#   anthropic + google -> native handlers (web_search.py _PROVIDER_HANDLERS)
#   xai + openai       -> Responses-API handler (responses_stream)
# Extend ONLY when a handler actually ships (never ahead of it).
_SEARCH_HANDLER_PROVIDERS: frozenset[str] = frozenset(
    {"anthropic", "google", "xai", "openai"}
)

# Raw record providers whose search delivery is managed OUTSIDE the Rebuild
# handlers (SDK-managed) -> deny regardless of detected provider.
_RAW_PROVIDER_SEARCH_DENY: frozenset[str] = frozenset({"claude_code"})


def handler_allows_search(capability_provider: str, raw_record_provider: str) -> bool:
    if (raw_record_provider or "").strip().lower() in _RAW_PROVIDER_SEARCH_DENY:
        return False
    return (capability_provider or "").strip().lower() in _SEARCH_HANDLER_PROVIDERS
