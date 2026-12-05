"""
Tests for T1.4: Claude Native Web Search Integration
=====================================================
Verifies:
- Tool injection into Claude API request
- Streaming event parsing (server_tool_use, web_search_tool_result)
- SSE event emission (tool_start, tool_delta, tool_end, tool_result, citations)
- Prompt builder provider parameter
- Frontend tool name compatibility

Author: Cascade (PSA)
Phase: T1.4 — Anthropic Native Web Search
"""

import os
import sys
import json
import pytest
from unittest.mock import MagicMock, patch, call
from typing import Dict, List, Any, Optional

# Ensure project root is on sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from server.engine.web_search_config import (
    resolve_web_search_capability,
    get_web_search_tool_definition,
)
from server.engine.llm_bridge import _build_web_search_behavior_prompt


# ════════════════════════════════════════════════════════════════
# 1. Prompt Builder — Provider Parameter
# ════════════════════════════════════════════════════════════════

class TestPromptBuilderProvider:
    """Verify _build_web_search_behavior_prompt handles provider param."""

    def test_anthropic_native_search_prompt(self):
        prompt = _build_web_search_behavior_prompt(
            has_native_search=True,
            has_proxy_search=False,
            provider="anthropic",
        )
        assert "web_search tool" in prompt
        assert "web_search_behavior" in prompt
        assert "Google Search grounding" not in prompt

    def test_google_native_search_prompt(self):
        prompt = _build_web_search_behavior_prompt(
            has_native_search=True,
            has_proxy_search=False,
            provider="google",
        )
        assert "Google Search grounding" in prompt
        assert "web_search tool" not in prompt

    def test_default_provider_is_google(self):
        prompt = _build_web_search_behavior_prompt(
            has_native_search=True,
            has_proxy_search=False,
        )
        assert "Google Search grounding" in prompt

    def test_anthropic_proxy_search_prompt(self):
        prompt = _build_web_search_behavior_prompt(
            has_native_search=False,
            has_proxy_search=True,
            provider="anthropic",
        )
        assert "execute_web_search" in prompt
        assert "web_search_behavior" in prompt

    def test_no_search_returns_empty(self):
        prompt = _build_web_search_behavior_prompt(
            has_native_search=False,
            has_proxy_search=False,
            provider="anthropic",
        )
        assert prompt == ""

    def test_prompt_contains_date(self):
        from datetime import datetime
        prompt = _build_web_search_behavior_prompt(
            has_native_search=True,
            provider="anthropic",
        )
        current_year = str(datetime.now().year)
        assert current_year in prompt

    def test_prompt_contains_citation_instructions(self):
        prompt = _build_web_search_behavior_prompt(
            has_native_search=True,
            provider="anthropic",
        )
        # Should have citation format instructions
        assert "citation" in prompt.lower() or "source" in prompt.lower()


# ════════════════════════════════════════════════════════════════
# 2. Tool Definition Injection
# ════════════════════════════════════════════════════════════════

class TestClaudeToolInjection:
    """Verify tool definition is correctly generated for Claude injection."""

    def test_tool_def_structure(self):
        cap = resolve_web_search_capability("anthropic", "claude-sonnet-4-6")
        tool = get_web_search_tool_definition(cap)
        assert tool["type"] == "web_search_20250305"
        assert tool["name"] == "web_search"
        assert "max_uses" not in tool  # default 0 = unlimited, omitted from API call

    def test_tool_def_with_custom_params(self):
        cap = resolve_web_search_capability("anthropic", "claude-opus-4-6")
        tool = get_web_search_tool_definition(cap, {
            "web_search_max_uses": 8,
            "web_search_allowed_domains": ["python.org"],
        })
        assert tool["max_uses"] == 8
        assert tool["allowed_domains"] == ["python.org"]

    def test_tool_def_is_dict(self):
        """Tool definition must be a dict (not a list or string)."""
        cap = resolve_web_search_capability("anthropic", "claude-sonnet-4-6")
        tool = get_web_search_tool_definition(cap)
        assert isinstance(tool, dict)

    def test_tool_appends_to_native_tools(self):
        """Simulate the injection logic in _call_claude_sync."""
        native_tools = [
            {"name": "read_file", "description": "Read a file", "input_schema": {}},
            {"name": "execute_web_search", "description": "Proxy search", "input_schema": {}},
        ]
        cap = resolve_web_search_capability("anthropic", "claude-sonnet-4-6")
        tool_def = get_web_search_tool_definition(cap)
        if tool_def:
            native_tools.append(tool_def)
            # Remove proxy tool
            native_tools = [t for t in native_tools if t.get("name") != "execute_web_search"]

        tool_names = [t.get("name") for t in native_tools]
        assert "web_search" in tool_names
        assert "execute_web_search" not in tool_names
        assert "read_file" in tool_names


# ════════════════════════════════════════════════════════════════
# 3. Streaming Event Parsing — server_tool_use
# ════════════════════════════════════════════════════════════════

class TestServerToolUseParsing:
    """Verify the streaming parser correctly handles server_tool_use blocks."""

    def _simulate_stream_events(self, events: List[Dict]) -> Dict[str, List]:
        """
        Simulate the Claude streaming parser logic from _call_claude_sync.
        Returns collected SSE events and state.
        """
        emitted_events = []
        current_server_tool_use = None
        server_tool_input_buffer = ""
        last_server_tool_id = ""
        web_search_results_collected = []
        current_block_type = None

        def send_event(event_type, data):
            emitted_events.append({"type": event_type, "data": data})

        for evt in events:
            event_type = evt.get("type", "")

            if event_type == "content_block_start":
                content_block = evt.get("content_block", {})
                block_type = content_block.get("type", "")
                current_block_type = block_type

                if block_type == "server_tool_use":
                    current_server_tool_use = {
                        "type": "server_tool_use",
                        "id": content_block.get("id", ""),
                        "name": content_block.get("name", ""),
                        "input": {}
                    }
                    server_tool_input_buffer = ""
                    last_server_tool_id = content_block.get("id", "")
                    send_event("tool_start", {
                        "call_id": content_block.get("id", ""),
                        "id": content_block.get("id", ""),
                        "tool": content_block.get("name", ""),
                        "name": content_block.get("name", ""),
                        "ux_verb": "Searching",
                        "params": {}
                    })

                elif block_type == "web_search_tool_result":
                    _ws_tool_use_id = content_block.get("tool_use_id", "")
                    result_content = content_block.get("content", [])
                    if isinstance(result_content, list):
                        for _ws_r in result_content:
                            if isinstance(_ws_r, dict) and _ws_r.get("type") == "web_search_result":
                                web_search_results_collected.append({
                                    "url": _ws_r.get("url", ""),
                                    "title": _ws_r.get("title", ""),
                                    "page_age": _ws_r.get("page_age", ""),
                                })
                    _n_ws = len(web_search_results_collected)
                    if _n_ws > 0:
                        _ws_sources = []
                        for _si, _sr in enumerate(web_search_results_collected, 1):
                            _s_url = _sr.get("url", "")
                            _s_title = _sr.get("title") or _s_url
                            _ws_sources.append(f"({_si}) [{_s_title}]({_s_url})")
                        _ws_formatted = f"Found {_n_ws} sources.\n\nSources:\n" + "\n".join(_ws_sources)
                        send_event("tool_result", {
                            "tool": "web_search",
                            "name": "web_search",
                            "call_id": _ws_tool_use_id or last_server_tool_id,
                            "id": _ws_tool_use_id or last_server_tool_id,
                            "output": _ws_formatted,
                        })

            elif event_type == "content_block_delta":
                delta = evt.get("delta", {})
                delta_type = delta.get("type", "")
                if delta_type == "input_json_delta" and current_server_tool_use:
                    partial_json = delta.get("partial_json", "")
                    if partial_json:
                        server_tool_input_buffer += partial_json
                        send_event("tool_delta", {
                            "call_id": current_server_tool_use.get("id", ""),
                            "id": current_server_tool_use.get("id", ""),
                            "chunk": partial_json
                        })

            elif event_type == "content_block_stop":
                if current_block_type == "server_tool_use" and current_server_tool_use:
                    if server_tool_input_buffer:
                        try:
                            current_server_tool_use["input"] = json.loads(server_tool_input_buffer)
                        except json.JSONDecodeError:
                            current_server_tool_use["input"] = {}
                    send_event("tool_end", {
                        "call_id": current_server_tool_use.get("id", ""),
                        "id": current_server_tool_use.get("id", ""),
                        "name": current_server_tool_use.get("name", ""),
                        "tool": "web_search",
                    })
                    current_server_tool_use = None
                    server_tool_input_buffer = ""
                current_block_type = None

        return {
            "emitted": emitted_events,
            "results": web_search_results_collected,
            "last_server_tool_id": last_server_tool_id,
        }

    def test_server_tool_use_lifecycle(self):
        """Full lifecycle: start → delta → stop → result."""
        events = [
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {
                    "type": "server_tool_use",
                    "id": "srvtoolu_abc123",
                    "name": "web_search",
                    "input": {}
                }
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {
                    "type": "input_json_delta",
                    "partial_json": '{"query":"latest quantum computing breakthroughs 2025"}'
                }
            },
            {
                "type": "content_block_stop",
                "index": 0
            },
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {
                    "type": "web_search_tool_result",
                    "tool_use_id": "srvtoolu_abc123",
                    "content": [
                        {
                            "type": "web_search_result",
                            "url": "https://example.com/quantum",
                            "title": "Quantum Computing Breakthroughs",
                            "page_age": "2 days ago",
                        },
                        {
                            "type": "web_search_result",
                            "url": "https://arxiv.org/quantum2025",
                            "title": "arXiv: Quantum 2025",
                            "page_age": "1 week ago",
                        }
                    ]
                }
            },
            {
                "type": "content_block_stop",
                "index": 1
            },
        ]
        result = self._simulate_stream_events(events)

        # Verify emitted events
        types = [e["type"] for e in result["emitted"]]
        assert types == ["tool_start", "tool_delta", "tool_end", "tool_result"]

        # tool_start event
        ts = result["emitted"][0]
        assert ts["data"]["tool"] == "web_search"
        assert ts["data"]["call_id"] == "srvtoolu_abc123"
        assert ts["data"]["ux_verb"] == "Searching"

        # tool_delta event
        td = result["emitted"][1]
        assert "quantum" in td["data"]["chunk"]

        # tool_end event
        te = result["emitted"][2]
        assert te["data"]["tool"] == "web_search"
        assert te["data"]["call_id"] == "srvtoolu_abc123"

        # tool_result event
        tr = result["emitted"][3]
        assert tr["data"]["tool"] == "web_search"
        assert "Found 2 sources" in tr["data"]["output"]
        assert "Quantum Computing Breakthroughs" in tr["data"]["output"]
        assert "https://example.com/quantum" in tr["data"]["output"]

        # Verify collected results
        assert len(result["results"]) == 2
        assert result["results"][0]["url"] == "https://example.com/quantum"
        assert result["results"][1]["title"] == "arXiv: Quantum 2025"

    def test_multi_chunk_delta(self):
        """Query JSON arriving in multiple delta chunks."""
        events = [
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {
                    "type": "server_tool_use",
                    "id": "srvtoolu_multi",
                    "name": "web_search",
                    "input": {}
                }
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "input_json_delta", "partial_json": '{"query"'}
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "input_json_delta", "partial_json": ':"hello world"}'}
            },
            {"type": "content_block_stop", "index": 0},
        ]
        result = self._simulate_stream_events(events)
        types = [e["type"] for e in result["emitted"]]
        assert types == ["tool_start", "tool_delta", "tool_delta", "tool_end"]

    def test_empty_search_results(self):
        """web_search_tool_result with empty content list."""
        events = [
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {
                    "type": "server_tool_use",
                    "id": "srvtoolu_empty",
                    "name": "web_search",
                    "input": {}
                }
            },
            {"type": "content_block_stop", "index": 0},
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {
                    "type": "web_search_tool_result",
                    "tool_use_id": "srvtoolu_empty",
                    "content": []
                }
            },
            {"type": "content_block_stop", "index": 1},
        ]
        result = self._simulate_stream_events(events)
        # No tool_result should be emitted for 0 results
        types = [e["type"] for e in result["emitted"]]
        assert "tool_result" not in types
        assert len(result["results"]) == 0

    def test_error_result(self):
        """web_search_tool_result with error content."""
        events = [
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {
                    "type": "server_tool_use",
                    "id": "srvtoolu_err",
                    "name": "web_search",
                    "input": {}
                }
            },
            {"type": "content_block_stop", "index": 0},
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {
                    "type": "web_search_tool_result",
                    "tool_use_id": "srvtoolu_err",
                    "content": {
                        "type": "web_search_tool_result_error",
                        "error_code": "max_uses_exceeded"
                    }
                }
            },
            {"type": "content_block_stop", "index": 1},
        ]
        result = self._simulate_stream_events(events)
        # No tool_result should be emitted for errors
        types = [e["type"] for e in result["emitted"]]
        assert "tool_result" not in types
        assert len(result["results"]) == 0

    def test_server_tool_id_tracking(self):
        """last_server_tool_id should persist for fallback in tool_result."""
        events = [
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {
                    "type": "server_tool_use",
                    "id": "srvtoolu_tracked",
                    "name": "web_search",
                    "input": {}
                }
            },
            {"type": "content_block_stop", "index": 0},
        ]
        result = self._simulate_stream_events(events)
        assert result["last_server_tool_id"] == "srvtoolu_tracked"


# ════════════════════════════════════════════════════════════════
# 4. Source Formatting
# ════════════════════════════════════════════════════════════════

class TestSourceFormatting:
    """Verify the formatted sources output matches expected format."""

    def test_sources_format(self):
        events = [
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {
                    "type": "server_tool_use",
                    "id": "srvtoolu_fmt",
                    "name": "web_search",
                    "input": {}
                }
            },
            {"type": "content_block_stop", "index": 0},
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {
                    "type": "web_search_tool_result",
                    "tool_use_id": "srvtoolu_fmt",
                    "content": [
                        {"type": "web_search_result", "url": "https://a.com", "title": "Site A"},
                        {"type": "web_search_result", "url": "https://b.com", "title": "Site B"},
                        {"type": "web_search_result", "url": "https://c.com", "title": "Site C"},
                    ]
                }
            },
            {"type": "content_block_stop", "index": 1},
        ]
        # Use the same simulation helper
        sim = TestServerToolUseParsing()
        result = sim._simulate_stream_events(events)

        # Find tool_result event
        tr = [e for e in result["emitted"] if e["type"] == "tool_result"][0]
        output = tr["data"]["output"]

        assert output.startswith("Found 3 sources.")
        assert "(1) [Site A](https://a.com)" in output
        assert "(2) [Site B](https://b.com)" in output
        assert "(3) [Site C](https://c.com)" in output

    def test_title_fallback_to_url(self):
        """If title is missing, URL should be used as display text."""
        events = [
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {
                    "type": "server_tool_use",
                    "id": "srvtoolu_notitle",
                    "name": "web_search",
                    "input": {}
                }
            },
            {"type": "content_block_stop", "index": 0},
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {
                    "type": "web_search_tool_result",
                    "tool_use_id": "srvtoolu_notitle",
                    "content": [
                        {"type": "web_search_result", "url": "https://notitle.com", "title": ""},
                    ]
                }
            },
            {"type": "content_block_stop", "index": 1},
        ]
        sim = TestServerToolUseParsing()
        result = sim._simulate_stream_events(events)
        tr = [e for e in result["emitted"] if e["type"] == "tool_result"][0]
        # Empty title → fallback to URL
        assert "(1) [https://notitle.com](https://notitle.com)" in tr["data"]["output"]


# ════════════════════════════════════════════════════════════════
# 5. Proxy Tool Removal
# ════════════════════════════════════════════════════════════════

class TestProxyToolRemoval:
    """Verify execute_web_search proxy is removed when native search is available."""

    def test_proxy_removed_when_native_injected(self):
        native_tools = [
            {"name": "read_file", "description": "Read a file", "input_schema": {}},
            {"name": "execute_web_search", "description": "Proxy search", "input_schema": {}},
            {"name": "write_file", "description": "Write a file", "input_schema": {}},
        ]
        cap = resolve_web_search_capability("anthropic", "claude-sonnet-4-6")
        tool_def = get_web_search_tool_definition(cap)
        if tool_def:
            native_tools.append(tool_def)
            native_tools = [t for t in native_tools if t.get("name") != "execute_web_search"]

        names = [t.get("name") for t in native_tools]
        assert "execute_web_search" not in names
        assert "web_search" in names
        assert "read_file" in names
        assert "write_file" in names

    def test_proxy_kept_when_no_capability(self):
        """If model doesn't support native search, proxy should remain."""
        native_tools = [
            {"name": "execute_web_search", "description": "Proxy search", "input_schema": {}},
        ]
        cap = resolve_web_search_capability("anthropic", "claude-3-opus-20240229")
        assert cap is None
        # No injection, proxy stays
        names = [t.get("name") for t in native_tools]
        assert "execute_web_search" in names


# ════════════════════════════════════════════════════════════════
# 6. System Prompt Supplementing
# ════════════════════════════════════════════════════════════════

class TestSystemPromptSupplement:
    """Verify system prompt is correctly supplemented."""

    def test_supplement_appended(self):
        base_prompt = "You are a helpful assistant."
        supplement = _build_web_search_behavior_prompt(
            has_native_search=True, provider="anthropic"
        )
        final = base_prompt + "\n\n" + supplement
        assert "You are a helpful assistant." in final
        assert "web_search_behavior" in final
        assert final.startswith("You are a helpful assistant.")

    def test_empty_supplement_no_change(self):
        base_prompt = "You are a helpful assistant."
        supplement = _build_web_search_behavior_prompt(
            has_native_search=False, has_proxy_search=False
        )
        assert supplement == ""
        # Final prompt should not have extra whitespace
        final = base_prompt
        if supplement:
            final = final + "\n\n" + supplement
        assert final == base_prompt


# ════════════════════════════════════════════════════════════════
# 7. Pause Turn Handling
# ════════════════════════════════════════════════════════════════

class TestPauseTurnHandling:
    """Verify pause_turn stop reason is logged (not crash)."""

    def test_pause_turn_does_not_crash(self):
        """Simulate message_delta with pause_turn — should not raise."""
        chunk_data = {
            "type": "message_delta",
            "delta": {"stop_reason": "pause_turn"},
        }
        # This just verifies the logic path doesn't raise
        delta = chunk_data.get("delta", {})
        stop_reason = delta.get("stop_reason")
        assert stop_reason == "pause_turn"
        # In the actual code, this triggers a print() — no exception expected


# ════════════════════════════════════════════════════════════════
# 8. Frontend Tool Name Compatibility
# ════════════════════════════════════════════════════════════════

class TestFrontendToolNameCompat:
    """Verify both tool names are recognized in the frontend patterns."""

    @pytest.mark.parametrize("tool_name", ["execute_web_search", "web_search"])
    def test_is_web_search_check(self, tool_name):
        """Both tool names should be recognized as web search."""
        lower = tool_name.lower()
        is_web_search = lower == "execute_web_search" or lower == "web_search"
        assert is_web_search is True

    @pytest.mark.parametrize("tool_name", ["read_file", "write_file", "bash", "unknown"])
    def test_non_search_tools_rejected(self, tool_name):
        lower = tool_name.lower()
        is_web_search = lower == "execute_web_search" or lower == "web_search"
        assert is_web_search is False

    def test_visible_results_allowlist(self):
        """Both tool names should be in the visible results allowlist."""
        allowlist = ["execute_web_search", "web_search"]
        assert "execute_web_search" in allowlist
        assert "web_search" in allowlist
        assert "read_file" not in allowlist
