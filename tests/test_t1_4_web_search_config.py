"""
Tests for T1.4 M1: Web Search Capability Registry
===================================================
Verifies capability resolution, tool definition generation, fallback logic,
agent param validation, and edge cases.

Author: Cascade (PSA)
Phase: T1.4 — Native Web Search
"""

import os
import sys
import pytest

# Ensure project root is on sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from server.engine.web_search_config import (
    SearchTier,
    WebSearchCapability,
    resolve_web_search_capability,
    get_web_search_tool_definition,
    has_native_web_search,
    get_all_supported_providers,
    requires_responses_api_for_search,
    is_openai_reasoning_model,
)
from server.engine.web_search_citations import (
    normalize_openai_citations,
    citations_to_dict,
    NormalizedCitations,
)


# ════════════════════════════════════════════════════════════════
# 1. Capability Resolution — Google Gemini
# ════════════════════════════════════════════════════════════════

class TestGeminiCapability:
    """Verify google_search capability resolution for Gemini models."""

    def test_gemini_3_pro_supported(self):
        cap = resolve_web_search_capability("google", "gemini-3.1-pro-preview")
        assert cap is not None
        assert cap.tier == SearchTier.NATIVE
        assert cap.tool_type == "google_search"
        assert cap.provider == "google"
        assert cap.supports_citations is True

    def test_gemini_3_flash_supported(self):
        cap = resolve_web_search_capability("google", "gemini-3-flash")
        assert cap is not None
        assert cap.tool_type == "google_search"

    def test_gemini_2_5_supported(self):
        cap = resolve_web_search_capability("google", "gemini-2.5-pro-preview")
        assert cap is not None
        assert cap.tool_type == "google_search"

    def test_gemini_2_0_flash_supported(self):
        """Gemini 2.0 supports google_search grounding (REST injection guarded in llm_bridge)."""
        cap = resolve_web_search_capability("google", "gemini-2.0-flash")
        assert cap is not None
        assert cap.tool_type == "google_search"

    def test_gemini_1_5_not_supported(self):
        """Gemini 1.5 does NOT have google_search grounding."""
        cap = resolve_web_search_capability("google", "gemini-1.5-pro")
        assert cap is None

    def test_gemini_no_domain_filter(self):
        cap = resolve_web_search_capability("google", "gemini-3.1-pro-preview")
        assert cap.supports_domain_filter is False

    def test_gemini_no_location(self):
        cap = resolve_web_search_capability("google", "gemini-3.1-pro-preview")
        assert cap.supports_location is False


# ════════════════════════════════════════════════════════════════
# 2. Capability Resolution — Anthropic Claude
# ════════════════════════════════════════════════════════════════

class TestClaudeCapability:
    """Verify web_search_20250305 capability for Claude models."""

    def test_claude_opus_4_6(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        assert cap is not None
        assert cap.tier == SearchTier.NATIVE
        assert cap.tool_type == "web_search_20250305"
        assert cap.provider == "anthropic"

    def test_claude_sonnet_4_6(self):
        cap = resolve_web_search_capability("anthropic", "claude-sonnet-4-6")
        assert cap is not None
        assert cap.tool_type == "web_search_20250305"

    def test_claude_sonnet_4_5(self):
        cap = resolve_web_search_capability("anthropic", "claude-sonnet-4-5-20250929")
        assert cap is not None

    def test_claude_sonnet_4(self):
        cap = resolve_web_search_capability("anthropic", "claude-sonnet-4-20250514")
        assert cap is not None

    def test_claude_haiku_4_5(self):
        cap = resolve_web_search_capability("anthropic", "claude-haiku-4-5-20251001")
        assert cap is not None

    def test_claude_3_5_haiku_legacy(self):
        cap = resolve_web_search_capability("anthropic", "claude-3-5-haiku-latest")
        assert cap is not None

    def test_claude_3_7_sonnet_legacy(self):
        cap = resolve_web_search_capability("anthropic", "claude-3-7-sonnet-20250219")
        assert cap is not None

    def test_claude_3_opus_not_supported(self):
        """Claude 3 Opus (non-4.x) is NOT in supported list."""
        cap = resolve_web_search_capability("anthropic", "claude-3-opus-20240229")
        assert cap is None

    def test_claude_supports_domain_filter(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        assert cap.supports_domain_filter is True

    def test_claude_supports_location(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        assert cap.supports_location is True

    def test_claude_default_max_uses(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        assert cap.max_uses_default == 0


# ════════════════════════════════════════════════════════════════
# 3. Capability Resolution — OpenAI
# ════════════════════════════════════════════════════════════════

class TestOpenAICapability:
    """Verify Responses API web_search capability for OpenAI."""

    def test_gpt5_supported(self):
        cap = resolve_web_search_capability("openai", "gpt-5")
        assert cap is not None
        assert cap.tool_type == "web_search"
        assert cap.provider == "openai"
        assert cap.tier == SearchTier.NATIVE

    def test_gpt51_supported(self):
        cap = resolve_web_search_capability("openai", "gpt-5.1")
        assert cap is not None
        assert cap.tool_type == "web_search"

    def test_gpt52_supported(self):
        cap = resolve_web_search_capability("openai", "gpt-5.2-pro")
        assert cap is not None
        assert cap.tool_type == "web_search"

    def test_gpt4o_supported(self):
        cap = resolve_web_search_capability("openai", "gpt-4o")
        assert cap is not None
        assert cap.tool_type == "web_search"

    def test_gpt4o_mini_supported(self):
        cap = resolve_web_search_capability("openai", "gpt-4o-mini")
        assert cap is not None
        assert cap.tool_type == "web_search"

    def test_gpt41_supported(self):
        cap = resolve_web_search_capability("openai", "gpt-4.1")
        assert cap is not None
        assert cap.tool_type == "web_search"

    def test_gpt41_mini_supported(self):
        cap = resolve_web_search_capability("openai", "gpt-4.1-mini")
        assert cap is not None
        assert cap.tool_type == "web_search"

    def test_gpt41_nano_excluded(self):
        """gpt-4.1-nano is explicitly excluded from web search."""
        cap = resolve_web_search_capability("openai", "gpt-4.1-nano")
        assert cap is None

    def test_o3_supported(self):
        cap = resolve_web_search_capability("openai", "o3")
        assert cap is not None
        assert cap.tool_type == "web_search"

    def test_o4_mini_supported(self):
        cap = resolve_web_search_capability("openai", "o4-mini")
        assert cap is not None
        assert cap.tool_type == "web_search"

    def test_gpt3_5_not_supported(self):
        cap = resolve_web_search_capability("openai", "gpt-3.5-turbo")
        assert cap is None

    def test_o1_not_supported(self):
        cap = resolve_web_search_capability("openai", "o1-preview")
        assert cap is None

    def test_openai_supports_domain_filter(self):
        cap = resolve_web_search_capability("openai", "gpt-5")
        assert cap.supports_domain_filter is True

    def test_openai_supports_location(self):
        cap = resolve_web_search_capability("openai", "gpt-5")
        assert cap.supports_location is True

    def test_openai_supports_citations(self):
        cap = resolve_web_search_capability("openai", "gpt-5")
        assert cap.supports_citations is True


# ════════════════════════════════════════════════════════════════
# 4. Capability Resolution — xAI
# ════════════════════════════════════════════════════════════════

class TestXAICapability:
    """Verify web_search capability for xAI Grok."""

    def test_grok_4_supported(self):
        cap = resolve_web_search_capability("xai", "grok-4-1-fast-reasoning")
        assert cap is not None
        assert cap.tool_type == "web_search"
        assert cap.provider == "xai"

    def test_grok_code_supported(self):
        cap = resolve_web_search_capability("xai", "grok-code-v1")
        assert cap is not None

    def test_grok_3_not_supported(self):
        """Grok 3 does NOT support server-side web_search."""
        cap = resolve_web_search_capability("xai", "grok-3-mini")
        assert cap is None

    def test_xai_supports_domain_filter(self):
        cap = resolve_web_search_capability("xai", "grok-4-1-fast-reasoning")
        assert cap.supports_domain_filter is True


# ════════════════════════════════════════════════════════════════
# 5. Agent-Level Kill Switch
# ════════════════════════════════════════════════════════════════

class TestKillSwitch:
    """Verify web_search_enabled=False disables search for any model."""

    def test_gemini_disabled(self):
        cap = resolve_web_search_capability("google", "gemini-3.1-pro-preview",
                                            {"web_search_enabled": False})
        assert cap is None

    def test_claude_disabled(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6",
                                            {"web_search_enabled": False})
        assert cap is None

    def test_openai_disabled(self):
        cap = resolve_web_search_capability("openai", "gpt-5",
                                            {"web_search_enabled": False})
        assert cap is None

    def test_xai_disabled(self):
        cap = resolve_web_search_capability("xai", "grok-4-1-fast-reasoning",
                                            {"web_search_enabled": False})
        assert cap is None

    def test_enabled_explicitly(self):
        """web_search_enabled=True should not block resolution."""
        cap = resolve_web_search_capability("google", "gemini-3.1-pro-preview",
                                            {"web_search_enabled": True})
        assert cap is not None

    def test_enabled_not_set(self):
        """Missing web_search_enabled should default to allowing search."""
        cap = resolve_web_search_capability("google", "gemini-3.1-pro-preview", {})
        assert cap is not None


# ════════════════════════════════════════════════════════════════
# 6. Tool Definition Generation
# ════════════════════════════════════════════════════════════════

class TestToolDefinitionGoogle:
    """Verify google_search tool definition."""

    def test_basic_tool_def(self):
        cap = resolve_web_search_capability("google", "gemini-3.1-pro-preview")
        tool = get_web_search_tool_definition(cap)
        assert tool == {"google_search": {}}

    def test_none_capability(self):
        tool = get_web_search_tool_definition(None)
        assert tool is None


class TestToolDefinitionClaude:
    """Verify web_search_20250305 tool definition."""

    def test_basic_tool_def(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        tool = get_web_search_tool_definition(cap)
        assert tool["type"] == "web_search_20250305"
        assert tool["name"] == "web_search"
        assert "max_uses" not in tool  # 0 = unlimited, omitted from API call

    def test_custom_max_uses(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        tool = get_web_search_tool_definition(cap, {"web_search_max_uses": 10})
        assert tool["max_uses"] == 10

    def test_max_uses_clamped_high(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        tool = get_web_search_tool_definition(cap, {"web_search_max_uses": 999})
        assert tool["max_uses"] == 20

    def test_max_uses_clamped_low(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        tool = get_web_search_tool_definition(cap, {"web_search_max_uses": 0})
        assert tool["max_uses"] == 1

    def test_allowed_domains(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        tool = get_web_search_tool_definition(cap, {
            "web_search_allowed_domains": ["docs.python.org", "github.com"]
        })
        assert tool["allowed_domains"] == ["docs.python.org", "github.com"]
        assert "blocked_domains" not in tool

    def test_blocked_domains(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        tool = get_web_search_tool_definition(cap, {
            "web_search_blocked_domains": ["spam.com"]
        })
        assert tool["blocked_domains"] == ["spam.com"]
        assert "allowed_domains" not in tool

    def test_allowed_takes_precedence_over_blocked(self):
        """If both are set, allowed_domains wins (mutually exclusive)."""
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        tool = get_web_search_tool_definition(cap, {
            "web_search_allowed_domains": ["docs.python.org"],
            "web_search_blocked_domains": ["spam.com"],
        })
        assert "allowed_domains" in tool
        assert "blocked_domains" not in tool

    def test_user_location(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        tool = get_web_search_tool_definition(cap, {
            "web_search_user_location": {
                "city": "San Francisco",
                "region": "California",
                "country": "US",
                "timezone": "America/Los_Angeles",
            }
        })
        assert tool["user_location"]["type"] == "approximate"
        assert tool["user_location"]["city"] == "San Francisco"
        assert tool["user_location"]["country"] == "US"

    def test_empty_location_not_injected(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        tool = get_web_search_tool_definition(cap, {
            "web_search_user_location": {}
        })
        assert "user_location" not in tool

    def test_empty_domains_not_injected(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        tool = get_web_search_tool_definition(cap, {
            "web_search_allowed_domains": [],
            "web_search_blocked_domains": [],
        })
        assert "allowed_domains" not in tool
        assert "blocked_domains" not in tool


class TestToolDefinitionOpenAI:
    """Verify OpenAI Responses API web_search tool definition."""

    def test_basic_tool_def(self):
        cap = resolve_web_search_capability("openai", "gpt-5")
        tool = get_web_search_tool_definition(cap)
        assert tool["type"] == "web_search"

    def test_allowed_domains_via_filters(self):
        """OpenAI uses filters.allowed_domains format."""
        cap = resolve_web_search_capability("openai", "gpt-5")
        tool = get_web_search_tool_definition(cap, {
            "web_search_allowed_domains": ["docs.python.org", "github.com"]
        })
        assert tool["filters"]["allowed_domains"] == ["docs.python.org", "github.com"]

    def test_allowed_domains_capped_at_100(self):
        """OpenAI limits allowed_domains to 100 per docs."""
        cap = resolve_web_search_capability("openai", "gpt-5")
        domains = [f"domain{i}.com" for i in range(150)]
        tool = get_web_search_tool_definition(cap, {
            "web_search_allowed_domains": domains
        })
        assert len(tool["filters"]["allowed_domains"]) == 100

    def test_empty_domains_not_injected(self):
        cap = resolve_web_search_capability("openai", "gpt-5")
        tool = get_web_search_tool_definition(cap, {
            "web_search_allowed_domains": []
        })
        assert "filters" not in tool

    def test_user_location(self):
        cap = resolve_web_search_capability("openai", "gpt-5")
        tool = get_web_search_tool_definition(cap, {
            "web_search_user_location": {
                "city": "New York",
                "region": "New York",
                "country": "US",
                "timezone": "America/New_York",
            }
        })
        assert tool["user_location"]["type"] == "approximate"
        assert tool["user_location"]["city"] == "New York"
        assert tool["user_location"]["country"] == "US"

    def test_empty_location_not_injected(self):
        cap = resolve_web_search_capability("openai", "gpt-5")
        tool = get_web_search_tool_definition(cap, {
            "web_search_user_location": {}
        })
        assert "user_location" not in tool

    def test_no_max_uses_field(self):
        """OpenAI web_search tool does not support max_uses."""
        cap = resolve_web_search_capability("openai", "gpt-5")
        tool = get_web_search_tool_definition(cap)
        assert "max_uses" not in tool


class TestToolDefinitionXAI:
    """Verify xAI web_search tool definition."""

    def test_basic_tool_def(self):
        cap = resolve_web_search_capability("xai", "grok-4-1-fast-reasoning")
        tool = get_web_search_tool_definition(cap)
        assert tool["type"] == "web_search"

    def test_domain_filters(self):
        cap = resolve_web_search_capability("xai", "grok-4-1-fast-reasoning")
        tool = get_web_search_tool_definition(cap, {
            "web_search_allowed_domains": ["x.com"],
            "web_search_blocked_domains": ["spam.com"],
        })
        # xAI supports both simultaneously (different from Claude)
        assert tool["allowed_domains"] == ["x.com"]
        assert tool["excluded_domains"] == ["spam.com"]


# ════════════════════════════════════════════════════════════════
# 7. Responses API Routing Helpers
# ════════════════════════════════════════════════════════════════

class TestRequiresResponsesApi:
    """Verify requires_responses_api_for_search logic."""

    def test_openai_requires_responses(self):
        cap = resolve_web_search_capability("openai", "gpt-5")
        assert requires_responses_api_for_search(cap) is True

    def test_openai_gpt4o_requires_responses(self):
        cap = resolve_web_search_capability("openai", "gpt-4o")
        assert requires_responses_api_for_search(cap) is True

    def test_google_does_not_require_responses(self):
        cap = resolve_web_search_capability("google", "gemini-3.1-pro-preview")
        assert requires_responses_api_for_search(cap) is False

    def test_anthropic_does_not_require_responses(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        assert requires_responses_api_for_search(cap) is False

    def test_xai_does_not_require_responses(self):
        cap = resolve_web_search_capability("xai", "grok-4-1-fast-reasoning")
        assert requires_responses_api_for_search(cap) is False

    def test_none_capability(self):
        assert requires_responses_api_for_search(None) is False


class TestIsOpenAIReasoningModel:
    """Verify reasoning model detection."""

    def test_gpt5_is_reasoning(self):
        assert is_openai_reasoning_model("gpt-5") is True

    def test_gpt51_is_reasoning(self):
        assert is_openai_reasoning_model("gpt-5.1") is True

    def test_gpt52_is_reasoning(self):
        assert is_openai_reasoning_model("gpt-5.2-pro") is True

    def test_o3_is_reasoning(self):
        assert is_openai_reasoning_model("o3") is True

    def test_o4_mini_is_reasoning(self):
        assert is_openai_reasoning_model("o4-mini") is True

    def test_gpt4o_not_reasoning(self):
        assert is_openai_reasoning_model("gpt-4o") is False

    def test_gpt41_not_reasoning(self):
        assert is_openai_reasoning_model("gpt-4.1") is False

    def test_gpt41_mini_not_reasoning(self):
        assert is_openai_reasoning_model("gpt-4.1-mini") is False

    def test_empty_string_not_reasoning(self):
        assert is_openai_reasoning_model("") is False

    def test_none_not_reasoning(self):
        assert is_openai_reasoning_model(None) is False

    def test_case_insensitive(self):
        assert is_openai_reasoning_model("GPT-5.1") is True
        assert is_openai_reasoning_model("O3") is True


# ════════════════════════════════════════════════════════════════
# 7b. OpenAI Citation Normalization
# ════════════════════════════════════════════════════════════════

class TestNormalizeOpenAICitations:
    """Verify normalize_openai_citations converts url_citation annotations."""

    def test_basic_normalization(self):
        annotations = [
            {
                "type": "url_citation",
                "url": "https://example.com/article",
                "title": "Example Article",
                "start_index": 0,
                "end_index": 50,
            }
        ]
        result = normalize_openai_citations(annotations)
        assert result is not None
        assert result.provider == "openai"
        assert len(result.sources) == 1
        assert result.sources[0].url == "https://example.com/article"
        assert result.sources[0].title == "Example Article"
        assert result.sources[0].index == 1  # 1-based
        assert len(result.segments) == 1
        assert result.segments[0].start_index == 0
        assert result.segments[0].end_index == 50

    def test_deduplication_by_url(self):
        """Same URL cited twice should produce one source."""
        annotations = [
            {"type": "url_citation", "url": "https://a.com", "title": "A", "start_index": 0, "end_index": 10},
            {"type": "url_citation", "url": "https://a.com", "title": "A", "start_index": 20, "end_index": 30},
        ]
        result = normalize_openai_citations(annotations)
        assert len(result.sources) == 1
        assert len(result.segments) == 2
        # Both segments reference the same source
        assert result.segments[0].source_indices == [1]
        assert result.segments[1].source_indices == [1]

    def test_multiple_distinct_sources(self):
        annotations = [
            {"type": "url_citation", "url": "https://a.com", "title": "A", "start_index": 0, "end_index": 10},
            {"type": "url_citation", "url": "https://b.com", "title": "B", "start_index": 20, "end_index": 30},
            {"type": "url_citation", "url": "https://c.com", "title": "C", "start_index": 40, "end_index": 50},
        ]
        result = normalize_openai_citations(annotations)
        assert len(result.sources) == 3
        assert result.sources[0].index == 1
        assert result.sources[1].index == 2
        assert result.sources[2].index == 3

    def test_chat_completions_nested_format(self):
        """Chat Completions wraps citation data inside url_citation key."""
        annotations = [
            {
                "type": "url_citation",
                "url_citation": {
                    "url": "https://nested.com",
                    "title": "Nested",
                    "start_index": 5,
                    "end_index": 15,
                },
            }
        ]
        result = normalize_openai_citations(annotations)
        assert result is not None
        assert result.sources[0].url == "https://nested.com"

    def test_empty_list_returns_none(self):
        assert normalize_openai_citations([]) is None

    def test_none_input_returns_none(self):
        assert normalize_openai_citations(None) is None

    def test_non_citation_annotations_skipped(self):
        annotations = [
            {"type": "file_citation", "url": "https://x.com"},
            {"type": "url_citation", "url": "https://valid.com", "title": "Valid", "start_index": 0, "end_index": 5},
        ]
        result = normalize_openai_citations(annotations)
        assert len(result.sources) == 1
        assert result.sources[0].url == "https://valid.com"

    def test_empty_url_skipped(self):
        annotations = [
            {"type": "url_citation", "url": "", "title": "No URL", "start_index": 0, "end_index": 5},
        ]
        result = normalize_openai_citations(annotations)
        assert result is None

    def test_serialization_roundtrip(self):
        annotations = [
            {"type": "url_citation", "url": "https://example.com", "title": "Example", "start_index": 0, "end_index": 20},
        ]
        normalized = normalize_openai_citations(annotations)
        serialized = citations_to_dict(normalized)
        assert serialized["provider"] == "openai"
        assert len(serialized["sources"]) == 1
        assert serialized["sources"][0]["url"] == "https://example.com"

    def test_search_queries_forwarded(self):
        annotations = [
            {"type": "url_citation", "url": "https://a.com", "title": "A", "start_index": 0, "end_index": 5},
        ]
        result = normalize_openai_citations(annotations, search_queries=["test query"])
        assert result.search_queries == ["test query"]


# ════════════════════════════════════════════════════════════════
# 8. Utility Functions
# ════════════════════════════════════════════════════════════════

class TestUtilities:
    """Verify convenience functions."""

    def test_has_native_search_true(self):
        assert has_native_web_search("google", "gemini-3.1-pro-preview") is True

    def test_has_native_search_false(self):
        assert has_native_web_search("google", "gemini-1.5-pro") is False

    def test_has_native_search_disabled(self):
        assert has_native_web_search("google", "gemini-3.1-pro-preview",
                                     {"web_search_enabled": False}) is False

    def test_get_all_supported_providers(self):
        providers = get_all_supported_providers()
        assert set(providers) == {"google", "anthropic", "openai", "xai"}


# ════════════════════════════════════════════════════════════════
# 9. Edge Cases
# ════════════════════════════════════════════════════════════════

class TestEdgeCases:
    """Verify robustness with unusual inputs."""

    def test_empty_provider(self):
        cap = resolve_web_search_capability("", "gemini-3.1-pro-preview")
        assert cap is None

    def test_empty_model(self):
        cap = resolve_web_search_capability("google", "")
        assert cap is None

    def test_none_model(self):
        cap = resolve_web_search_capability("google", None)
        assert cap is None

    def test_none_provider(self):
        cap = resolve_web_search_capability(None, "gemini-3.1-pro-preview")
        assert cap is None

    def test_unknown_provider(self):
        cap = resolve_web_search_capability("together", "llama-3-70b")
        assert cap is None

    def test_case_insensitive_provider(self):
        cap = resolve_web_search_capability("Google", "gemini-3.1-pro-preview")
        assert cap is not None

    def test_case_insensitive_model(self):
        cap = resolve_web_search_capability("google", "Gemini-3.1-Pro-Preview")
        assert cap is not None

    def test_none_agent_params(self):
        cap = resolve_web_search_capability("google", "gemini-3.1-pro-preview", None)
        assert cap is not None

    def test_frozen_dataclass(self):
        """WebSearchCapability must be immutable."""
        cap = resolve_web_search_capability("google", "gemini-3.1-pro-preview")
        with pytest.raises(AttributeError):
            cap.tier = SearchTier.NONE

    def test_domain_filter_whitespace_stripped(self):
        """Whitespace in domain strings should be stripped."""
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        tool = get_web_search_tool_definition(cap, {
            "web_search_allowed_domains": ["  docs.python.org  ", " ", "github.com"]
        })
        assert tool["allowed_domains"] == ["docs.python.org", "github.com"]

    def test_invalid_max_uses_type(self):
        """Non-numeric max_uses should fall back to default (0 = unlimited = omitted)."""
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        tool = get_web_search_tool_definition(cap, {"web_search_max_uses": "invalid"})
        assert "max_uses" not in tool  # capability default is 0 → omitted
