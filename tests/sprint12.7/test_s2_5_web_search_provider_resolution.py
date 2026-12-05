"""Sprint 12.7 S2.5 -- web-search dispatch provider RESOLUTION tests.

The web-search dispatch must resolve its provider from the active session's
MODEL (``ToolContext.model``) via the same ``model_router.detect_provider``
the capability descriptor uses -- NOT from the free-form ``agent_id``.
Resolving from ``agent_id`` (the prior implementation) disagreed with the
descriptor whenever an agent's id did not encode its model-provider: a
Gemini-model agent named "researcher" resolved to "unknown" (error); one
named "gpt-..." resolved to "openai" ("not implemented" error). One root
cause, two manifestations. This suite drives the REAL resolution and proves
the correct handler is REACHED.

ORACLE (ADR-022/026): the dispatch must resolve the SAME provider family the
capability descriptor lit (single-source-of-truth), per the dispatch's
``Provider`` -> registry-namespace mapping. Current code is NEVER the oracle.

SCOPE: these tests prove the dispatch RESOLVES to the right provider and the
correct handler is REACHED (handlers are MOCKED). They do NOT prove a handler
returns real end-to-end results -- that requires the LA's live
one-query-per-provider §14 smoke (feedback_smoke_test_policy).

MUTANT PROOF: run this file against ``web_search.py`` at its original
agent_id-prefix resolver (the pre-fix HEAD). T1/T2/T3 (and the breadth cases)
FAIL there -- "researcher" -> unknown -> error; "gpt-helper" -> openai ->
wrong handler -- and turn GREEN once ``_provider_for_ctx`` resolves from the
model. The original resolver IS the mutant; no temporary edit is needed.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from server.engine_rebuild.tool_base import ToolContext, ToolResult
from server.engine_rebuild.tools import web_search
from server.engine_rebuild.tools.web_search import WebSearchTool
from server.engine_rebuild.tools.web_search_result import (
    WebSearchResult,
    WebSearchSource,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _ctx(model, agent_id):
    """Build a ToolContext carrying BOTH a model and a (possibly misleading)
    agent_id, so the resolution's model-vs-agent_id contract is exercised.

    (The per-agent web_search_enabled field was removed in the 2026-06-02
    always-on teardown; this fixture exercises pure provider resolution.)"""
    return ToolContext(
        session_id=f"sess-{agent_id}",
        agent_id=agent_id,
        working_dir=".",
        model=model,
    )


def _envelope() -> WebSearchResult:
    return WebSearchResult(
        query="hyperrelay",
        answer="A multi-provider IDE.",
        sources=[
            WebSearchSource(
                url="https://example.test/a",
                title="Example A",
                snippet="An excerpt of A.",
            ),
        ],
        provider="gemini",
        model_id="gemini-3-flash",
    )


# ---------------------------------------------------------------------------
# Resolution mapping -- full 6-family breadth + honest negatives
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "model_id,agent_id,expected",
    [
        # The incident + its symmetric twin: the MODEL wins over a
        # misleading agent_id in both directions.
        ("gemini-3-flash", "researcher", "gemini"),   # T1: semantic id (was -> unknown)
        ("gemini-3-flash", "gpt-helper", "gemini"),    # T2: gpt-prefixed id (was -> openai)
        ("claude-opus-4-8", "coder", "anthropic"),     # T3
        # T4: Vertex-pathed Gemini id resolves through the bare-id strip.
        ("publishers/google/models/gemini-3-flash", "x", "gemini"),
        # Breadth (LA caveat): every family in the Provider->namespace map.
        ("gpt-5-thinking", "researcher", "openai"),
        ("o3-mini", "anything", "openai"),
        ("grok-4-heavy", "anything", "xai"),
        ("deepseek-reasoner", "anything", "deepseek"),
        # Honest negatives -> clean-negative branch.
        (None, "researcher", "unknown"),               # T5: no model
        ("", "researcher", "unknown"),
        ("custom-house-model-7", "anything", "unknown"),  # unclassifiable family
    ],
)
def test_provider_resolves_from_model_not_agent_id(model_id, agent_id, expected):
    tool = WebSearchTool()
    ctx = _ctx(model_id, agent_id)
    assert tool._provider_for_ctx(ctx) == expected


# ---------------------------------------------------------------------------
# Integration -- the resolved handler is REACHED (handlers mocked)
# ---------------------------------------------------------------------------


def test_t1_gemini_handler_reached_despite_semantic_id():
    """Gemini model + a non-provider-prefixed agent id reaches the gemini
    handler (was: agent_id 'researcher' -> unknown -> not-implemented error)."""
    tool = WebSearchTool()
    ctx = _ctx("gemini-3-flash", "researcher")
    seen = {}

    def fake(query, c):
        seen["hit"] = True
        return _envelope()

    with patch.dict(web_search._PROVIDER_HANDLERS, {"gemini": fake}, clear=True):
        result = tool.execute({"query": "hyperrelay"}, ctx)

    assert seen.get("hit") is True, "gemini handler was not reached"
    assert result.is_error is False


def test_t2_incident_gpt_named_gemini_agent_reaches_gemini_not_openai():
    """The exact reported incident: a Gemini-model agent named 'gpt-helper'.
    Both gemini and openai handlers are installed; the gemini one must fire."""
    tool = WebSearchTool()
    ctx = _ctx("gemini-3-flash", "gpt-helper")
    seen = {}

    def gemini_fake(query, c):
        seen["provider"] = "gemini"
        return _envelope()

    def openai_fake(query, c):
        seen["provider"] = "openai"
        return _envelope()

    with patch.dict(
        web_search._PROVIDER_HANDLERS,
        {"gemini": gemini_fake, "openai": openai_fake},
        clear=True,
    ):
        result = tool.execute({"query": "hyperrelay"}, ctx)

    assert seen.get("provider") == "gemini", (
        "resolved to the agent_id-prefix provider instead of the model's"
    )
    assert result.is_error is False


def test_t3_anthropic_handler_reached_despite_semantic_id():
    tool = WebSearchTool()
    ctx = _ctx("claude-opus-4-8", "coder")
    seen = {}

    def fake(query, c):
        seen["hit"] = True
        return _envelope()

    with patch.dict(web_search._PROVIDER_HANDLERS, {"anthropic": fake}, clear=True):
        result = tool.execute({"query": "hyperrelay"}, ctx)

    assert seen.get("hit") is True, "anthropic handler was not reached"
    assert result.is_error is False


def test_t5_unknown_model_returns_clean_negative_state_no_crash():
    """A None model resolves to 'unknown' and surfaces the clean unimplemented
    message -- never a crash, even with a gemini handler installed."""
    tool = WebSearchTool()
    ctx = _ctx(None, "researcher")

    with patch.dict(
        web_search._PROVIDER_HANDLERS,
        {"gemini": lambda q, c: _envelope()},
        clear=True,
    ):
        result = tool.execute({"query": "hyperrelay"}, ctx)

    assert isinstance(result, ToolResult)
    assert result.is_error is True
    # websearch (2026-11-14): the one line naming the setting, not the old
    # "not yet implemented" backlog text.
    assert "no model is set" in result.content
    assert "Web search delegate" in result.content
