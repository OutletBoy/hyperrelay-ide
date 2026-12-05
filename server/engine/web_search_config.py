"""
Web Search Capability Registry for HyperRelay
==============================================
Pure-function module that resolves which native web search tool a given
provider/model combination supports, and generates the exact tool JSON
payload for injection into API requests.

Tiered strategy:
  Tier 1 — Provider-native search (google_search, web_search_20250305, etc.)
  Tier 2 — Tavily MCP fallback (external process, requires API key)
  Tier 3 — No search available (graceful degradation)

This module has ZERO I/O. All functions are pure and deterministic.

Author: HyperRelay Architect
Phase: T1.4 — Native Web Search
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import Any, Dict, List, Optional


# ════════════════════════════════════════════════════════════════════════════
# Constants
# ════════════════════════════════════════════════════════════════════════════

class SearchTier(IntEnum):
    """Search capability tier. Lower = better."""
    NATIVE = 1
    TAVILY_MCP = 2
    NONE = 3


# ════════════════════════════════════════════════════════════════════════════
# Capability Dataclass
# ════════════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class WebSearchCapability:
    """Immutable descriptor of a model's web search capability."""
    tier: SearchTier
    tool_type: str              # e.g. "google_search", "web_search_20250305", "web_search", "search_model"
    provider: str               # "google", "anthropic", "openai", "xai"
    supports_citations: bool    # Whether structured citations are returned
    supports_domain_filter: bool  # Whether domain allow/block lists are supported
    supports_location: bool     # Whether user_location localization is supported
    max_uses_default: int       # Default max searches per turn (0 = unlimited/provider-managed)


# ════════════════════════════════════════════════════════════════════════════
# Provider Capability Maps (verified from official docs 2026-02-26)
# ════════════════════════════════════════════════════════════════════════════

# Google Gemini: google_search grounding
# Supported: All Gemini 2.0+, 2.5, 3.x
# Tool: {"google_search": {}} in the tools array alongside functionDeclarations
# Limitation: Cannot combine with responseMimeType: "application/json"
# IMPORTANT: google_search CANNOT be combined with functionDeclarations on the
# standard REST endpoint (streamGenerateContent). The combination is ONLY supported
# on the Live API (WebSocket). The injection guard in llm_bridge.py enforces this.
# Ref: https://ai.google.dev/gemini-api/docs/function-calling#multi-tool-use
_GEMINI_SEARCH_PREFIXES = (
    "gemini-3",
    "gemini-2.5",
    "gemini-2.0",
    "gemini-2.0-flash",
)

_GEMINI_CAPABILITY = WebSearchCapability(
    tier=SearchTier.NATIVE,
    tool_type="google_search",
    provider="google",
    supports_citations=True,
    supports_domain_filter=False,  # Gemini grounding has no domain filter params
    supports_location=False,       # No user_location param
    max_uses_default=0,            # Model auto-decides, no max_uses cap
)

# Anthropic Claude: web_search_20250305 server tool
# Supported: Claude Opus 4.6/4.5/4.1/4, Sonnet 4.6/4.5/4, Haiku 4.5
# Tool: {"type": "web_search_20250305", "name": "web_search", ...}
_CLAUDE_SEARCH_PREFIXES = (
    "claude-opus-4",
    "claude-sonnet-4",
    "claude-sonnet-3.7",
    "claude-3-7-sonnet",
    "claude-haiku-4",
    "claude-3-5-haiku",
)

_CLAUDE_CAPABILITY = WebSearchCapability(
    tier=SearchTier.NATIVE,
    tool_type="web_search_20250305",
    provider="anthropic",
    supports_citations=True,
    supports_domain_filter=True,   # allowed_domains / blocked_domains
    supports_location=True,        # user_location with city/region/country/timezone
    max_uses_default=0,            # Unlimited — prompt guidance handles search efficiency. Agent params can override.
)

# OpenAI: Responses API web_search tool
# Strategy: Route through /v1/responses with {"type": "web_search"} tool.
# The model decides when to search (like Claude/Gemini). Supports domain
# filtering, user location, and returns structured url_citation annotations.
# Ref: https://platform.openai.com/docs/guides/tools-web-search
_OPENAI_WEB_SEARCH_PREFIXES = (
    "gpt-5",       # GPT-5 family (incl. gpt-5, gpt-5.1, gpt-5.2)
    "gpt-4o",      # GPT-4o, GPT-4o-mini
    "gpt-4.1",     # GPT-4.1, GPT-4.1-mini (NOT gpt-4.1-nano)
    "o3",          # o3 reasoning
    "o4-mini",     # o4-mini reasoning
)

# Models explicitly excluded from web search (per OpenAI docs)
_OPENAI_WEB_SEARCH_EXCLUDED = (
    "gpt-4.1-nano",  # No web search support
)

_OPENAI_CAPABILITY = WebSearchCapability(
    tier=SearchTier.NATIVE,
    tool_type="web_search",
    provider="openai",
    supports_citations=True,
    supports_domain_filter=True,   # Responses API supports filters.allowed_domains
    supports_location=True,        # Responses API supports user_location
    max_uses_default=0,            # Model manages internally
)

# xAI Grok 4: web_search + x_search (already injected in llm_bridge.py)
# This capability entry is used for citation extraction flagging
_XAI_SEARCH_PREFIXES = (
    "grok-4",
    "grok-code",
)

_XAI_CAPABILITY = WebSearchCapability(
    tier=SearchTier.NATIVE,
    tool_type="web_search",
    provider="xai",
    supports_citations=True,
    supports_domain_filter=True,   # allowed_domains, excluded_domains
    supports_location=False,
    max_uses_default=0,            # Model manages internally
)


# ════════════════════════════════════════════════════════════════════════════
# Core Resolver
# ════════════════════════════════════════════════════════════════════════════

def resolve_web_search_capability(
    provider: str,
    model: str,
    agent_params: Optional[Dict[str, Any]] = None,
) -> Optional[WebSearchCapability]:
    """
    Determine the web search capability for a given provider/model.

    Args:
        provider: Provider identifier ("google", "anthropic", "openai", "xai", etc.)
        model: Model identifier string (e.g. "gemini-3.1-pro-preview", "claude-opus-4-6")
        agent_params: Agent parameters dict. If web_search_enabled is explicitly
                      False, returns None regardless of model capability.

    Returns:
        WebSearchCapability if native search is available, None otherwise (Tier 2/3).
    """
    params = agent_params or {}

    # Agent-level kill switch: if explicitly disabled, return None
    if params.get("web_search_enabled") is False:
        return None

    model_lower = model.lower() if model else ""
    provider_lower = provider.lower() if provider else ""

    # Google Gemini
    if provider_lower == "google":
        if any(model_lower.startswith(prefix) for prefix in _GEMINI_SEARCH_PREFIXES):
            return _GEMINI_CAPABILITY
        return None

    # Anthropic Claude
    if provider_lower == "anthropic":
        if any(model_lower.startswith(prefix) for prefix in _CLAUDE_SEARCH_PREFIXES):
            return _CLAUDE_CAPABILITY
        return None

    # OpenAI — Responses API web_search tool
    if provider_lower == "openai":
        # Exclude models that don't support web search
        if any(model_lower.startswith(ex) for ex in _OPENAI_WEB_SEARCH_EXCLUDED):
            return None
        # Check if model is in the supported prefix list
        if any(model_lower.startswith(prefix) for prefix in _OPENAI_WEB_SEARCH_PREFIXES):
            return _OPENAI_CAPABILITY
        return None

    # xAI Grok
    if provider_lower == "xai":
        if any(model_lower.startswith(prefix) for prefix in _XAI_SEARCH_PREFIXES):
            return _XAI_CAPABILITY
        return None

    # Unknown provider or unsupported model → no native search
    return None


# ════════════════════════════════════════════════════════════════════════════
# Tool Definition Generator
# ════════════════════════════════════════════════════════════════════════════

def get_web_search_tool_definition(
    capability: WebSearchCapability,
    agent_params: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Generate the exact tool JSON payload for a given web search capability.

    The returned dict is ready to be appended to the provider's tools array
    in the API request body.

    Args:
        capability: Resolved WebSearchCapability from resolve_web_search_capability.
        agent_params: Agent parameters for optional domain/location config.

    Returns:
        Tool definition dict, or None if capability is None.
    """
    if capability is None:
        return None

    params = agent_params or {}

    # ── Google Gemini ──
    if capability.provider == "google" and capability.tool_type == "google_search":
        # google_search goes into the tools array as a sibling to functionDeclarations
        # Format: {"google_search": {}}
        return {"google_search": {}}

    # ── Anthropic Claude ──
    if capability.provider == "anthropic" and capability.tool_type == "web_search_20250305":
        tool_def: Dict[str, Any] = {
            "type": "web_search_20250305",
            "name": "web_search",
        }

        # Max uses — 0 means unlimited (omit from tool_def so provider uses its own default)
        max_uses = params.get("web_search_max_uses")
        if max_uses is not None:
            try:
                max_uses = max(1, min(20, int(max_uses)))
                tool_def["max_uses"] = max_uses
            except (ValueError, TypeError):
                if capability.max_uses_default > 0:
                    tool_def["max_uses"] = capability.max_uses_default
        else:
            if capability.max_uses_default > 0:
                tool_def["max_uses"] = capability.max_uses_default

        # Domain filtering (allowed_domains and blocked_domains are mutually exclusive)
        allowed = params.get("web_search_allowed_domains")
        blocked = params.get("web_search_blocked_domains")
        if allowed and isinstance(allowed, list) and len(allowed) > 0:
            tool_def["allowed_domains"] = [str(d).strip() for d in allowed if str(d).strip()]
        elif blocked and isinstance(blocked, list) and len(blocked) > 0:
            tool_def["blocked_domains"] = [str(d).strip() for d in blocked if str(d).strip()]

        # User location (optional localization)
        location = params.get("web_search_user_location")
        if location and isinstance(location, dict):
            loc_def: Dict[str, str] = {"type": "approximate"}
            for key in ("city", "region", "country", "timezone"):
                if key in location and location[key]:
                    loc_def[key] = str(location[key])
            if len(loc_def) > 1:  # More than just "type"
                tool_def["user_location"] = loc_def

        return tool_def

    # ── OpenAI (Responses API web_search tool) ──
    if capability.provider == "openai" and capability.tool_type == "web_search":
        tool_def: Dict[str, Any] = {"type": "web_search"}

        # Domain filtering (allowed_domains up to 100 URLs per OpenAI docs)
        allowed = params.get("web_search_allowed_domains")
        if allowed and isinstance(allowed, list) and len(allowed) > 0:
            tool_def["filters"] = {
                "allowed_domains": [str(d).strip() for d in allowed if str(d).strip()][:100]
            }

        # User location (optional geographic localization)
        location = params.get("web_search_user_location")
        if location and isinstance(location, dict):
            loc_def: Dict[str, str] = {"type": "approximate"}
            for key in ("city", "region", "country", "timezone"):
                if key in location and location[key]:
                    loc_def[key] = str(location[key])
            if len(loc_def) > 1:  # More than just "type"
                tool_def["user_location"] = loc_def

        return tool_def

    # ── xAI Grok ──
    if capability.provider == "xai" and capability.tool_type == "web_search":
        # xAI web_search is already injected in llm_bridge.py for Grok 4 family.
        # This tool_def is for parameterization (domain filters, etc.)
        tool_def = {"type": "web_search"}

        allowed = params.get("web_search_allowed_domains")
        blocked = params.get("web_search_blocked_domains")
        if allowed and isinstance(allowed, list) and len(allowed) > 0:
            tool_def["allowed_domains"] = [str(d).strip() for d in allowed if str(d).strip()]
        if blocked and isinstance(blocked, list) and len(blocked) > 0:
            tool_def["excluded_domains"] = [str(d).strip() for d in blocked if str(d).strip()]

        return tool_def

    return None


def requires_responses_api_for_search(
    capability: Optional[WebSearchCapability],
) -> bool:
    """
    Check if this capability requires routing through the Responses API.

    OpenAI web search uses the Responses API (not Chat Completions).
    When this returns True, the caller must route the request through
    /v1/responses instead of /v1/chat/completions.

    Args:
        capability: Resolved capability (may be None).

    Returns:
        True if the Responses API path is required for web search.
    """
    if capability is None:
        return False
    return capability.provider == "openai" and capability.tool_type == "web_search"


def is_openai_reasoning_model(model: str) -> bool:
    """
    Check if an OpenAI model supports the reasoning parameter.

    The Responses API `reasoning` block is only valid for reasoning-capable
    models. Non-reasoning models must omit it entirely.

    Args:
        model: Model identifier string.

    Returns:
        True if the model supports reasoning configuration.
    """
    m = model.lower() if model else ""
    # GPT-5 family: all support reasoning
    if m.startswith("gpt-5"):
        return True
    # o-series: reasoning models
    if m.startswith("o3") or m.startswith("o4"):
        return True
    # GPT-4o, GPT-4.1: NOT reasoning models
    return False


# ════════════════════════════════════════════════════════════════════════════
# Utility: Check if search is available for a provider/model
# ════════════════════════════════════════════════════════════════════════════

def has_native_web_search(
    provider: str,
    model: str,
    agent_params: Optional[Dict[str, Any]] = None,
) -> bool:
    """Quick boolean check — does this model support native web search?"""
    return resolve_web_search_capability(provider, model, agent_params) is not None


def get_all_supported_providers() -> List[str]:
    """Return list of providers that have at least one model with native search."""
    return ["google", "anthropic", "openai", "xai"]
