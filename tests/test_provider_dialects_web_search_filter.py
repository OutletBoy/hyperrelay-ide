"""
Tests for provider_dialects.format_tools_for_provider — execute_web_search filtering.

Verifies that execute_web_search (Gemini-only proxy) is:
  - Present in Google/Gemini tool lists
  - Stripped from Anthropic, OpenAI, xAI, and DeepSeek tool lists
"""

import pytest
from server.engine.provider_dialects import format_tools_for_provider


def _get_tool_names(provider: str, model: str, mode: str = "code"):
    """Extract flat list of tool names from provider-formatted tool list."""
    tools = format_tools_for_provider(provider, model, mode=mode)
    names = []
    for t in tools:
        # Google wraps in functionDeclarations
        if "functionDeclarations" in t:
            for fd in t["functionDeclarations"]:
                names.append(fd["name"])
        # Anthropic uses top-level name
        elif "name" in t:
            names.append(t["name"])
        # OpenAI nests under function.name
        elif "function" in t:
            names.append(t["function"]["name"])
    return names


class TestExecuteWebSearchFiltering:
    """execute_web_search must only appear for Google provider."""

    def test_google_has_execute_web_search(self):
        names = _get_tool_names("google", "gemini-3-pro")
        assert "execute_web_search" in names

    def test_anthropic_no_execute_web_search(self):
        names = _get_tool_names("anthropic", "claude-sonnet-4-20250514")
        assert "execute_web_search" not in names

    def test_openai_no_execute_web_search(self):
        names = _get_tool_names("openai", "gpt-5")
        assert "execute_web_search" not in names

    def test_xai_no_execute_web_search(self):
        names = _get_tool_names("xai", "grok-3")
        assert "execute_web_search" not in names

    def test_deepseek_no_execute_web_search(self):
        names = _get_tool_names("deepseek", "deepseek-chat")
        assert "execute_web_search" not in names

    def test_other_tools_preserved_for_anthropic(self):
        """Stripping execute_web_search must not remove other tools."""
        names = _get_tool_names("anthropic", "claude-sonnet-4-20250514")
        assert "read_file" in names
        assert "write_file" in names
        assert "search" in names

    def test_strict_chat_returns_empty(self):
        """strict_chat mode should return empty for all providers."""
        for provider, model in [
            ("google", "gemini-3-pro"),
            ("anthropic", "claude-sonnet-4-20250514"),
            ("openai", "gpt-5"),
        ]:
            tools = format_tools_for_provider(provider, model, mode="strict_chat")
            assert tools == [], f"{provider} strict_chat should be empty"
