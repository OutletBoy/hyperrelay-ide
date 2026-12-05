"""Tests for SB-3.14 fixes: F-WEB-4 (num_results validation), F-WEB-6
(is_concurrency_safe override), and a regression guard for F-DRIFT-2.

Coverage:
  F-WEB-4 -- RETIRED: num_results was removed (the provider picks the count);
             the schema is pinned to the query alone.
  F-WEB-6 -- is_concurrency_safe() returns True on WebSearchTool.
  F-DRIFT-2 -- regression guard: remote_trigger_tool.py never names Sprint 3K
               as its wiring home (its sprint labels were since removed).

Execute path (live Tavily API) is NOT covered here per the no-external-API
rule for automated test suites.
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.tools.web_search import WebSearchTool
from server.engine_rebuild.tools.web_fetch import WebFetchTool
from server.engine_rebuild.tool_base import ToolContext


@pytest.fixture
def tool() -> WebSearchTool:
    return WebSearchTool()


@pytest.fixture
def ctx() -> ToolContext:
    return ToolContext(session_id="test", agent_id="test-agent", working_dir="/tmp")


# ---------------------------------------------------------------------------
# F-WEB-4: num_results -- RETIRED (nightly-a group B, 2026-10-03)
# ---------------------------------------------------------------------------
# Retired: the 8 num_results tests (above_10, below_1, non_integer,
# within_range, omitted, boundary_1, boundary_10, float) pinned a field that
# was removed on purpose -- the provider picks how many sources to return
# (web_search.py description + input_schema). The test below pins that.

def test_the_schema_has_no_num_results_the_provider_picks(tool):
    """The model supplies only the query; the source count is the provider's."""
    schema = tool.input_schema()
    # websearch (2026-11-14): the per-call domain lists ride beside the query.
    assert list(schema["properties"]) == ["query", "allowed_domains", "blocked_domains"]
    assert schema["required"] == ["query"]
    assert "num_results" not in tool.description()


def test_validate_query_still_checked_independently(tool, ctx):
    """An invalid query must still fail even when num_results is valid."""
    result = tool.validate({"query": ""}, ctx)
    assert result.result is False
    assert "query" in result.message.lower()


# ---------------------------------------------------------------------------
# F-WEB-6: is_concurrency_safe override
# ---------------------------------------------------------------------------

def test_web_search_is_concurrency_safe_returns_true(tool):
    """WebSearchTool must declare itself concurrency-safe."""
    assert tool.is_concurrency_safe({}) is True


def test_web_search_is_concurrency_safe_consistent_with_web_fetch():
    """Both network-read tools should agree on concurrency safety."""
    search = WebSearchTool()
    fetch = WebFetchTool()
    assert search.is_concurrency_safe({}) is True
    assert fetch.is_concurrency_safe({}) is True


# ---------------------------------------------------------------------------
# F-DRIFT-2: regression guard -- remote_trigger_tool.py never says Sprint 3K
# ---------------------------------------------------------------------------

def test_remote_trigger_never_names_sprint_3k():
    """The F-DRIFT-2 drift was the file naming Sprint 3K as its wiring home.

    The file no longer carries sprint labels at all (so the old "must say
    Sprint 7B" half retired with them); what still holds, and is guarded, is
    that the 3K label never comes back.
    """
    import pathlib

    src = pathlib.Path(__file__).parent.parent / "server" / "engine_rebuild" / "tools" / "remote_trigger_tool.py"
    text = src.read_text(encoding="utf-8")
    assert text.strip(), "remote_trigger_tool.py must exist and be read"
    assert "3K" not in text, "remote_trigger_tool.py must not name Sprint 3K"
