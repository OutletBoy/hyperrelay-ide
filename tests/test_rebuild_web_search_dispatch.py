"""Provider-dispatch shell tests for WebSearchTool (Wave 3e Task 2).

The tool no longer talks to any single web-search vendor. Instead, it owns
a registry that maps provider names to handler callables. Each handler
returns a `WebSearchResult` envelope (defined in `web_search_result.py`)
or raises a typed `WebSearchProviderError` for clean failure surfaces.
When the active session's provider has no handler installed, the tool
returns a clean-negative-state ToolResult that names the provider and
points the operator at the Wave 3e-extension backlog.

These tests exercise the dispatch-EXECUTE behavior of the shell. Provider
RESOLUTION (which registry key a ToolContext maps to) is MODEL-based and
lives in its own file, `tests/sprint12.7/test_s2_5_web_search_provider_resolution.py`
(S2.5) -- the obsolete agent_id-prefix derivation test was migrated there when
resolution moved from `ctx.agent_id` to `ctx.model`. The `_ctx` fixture below
therefore carries a resolving `model`; `agent_id` no longer drives resolution.

These tests exercise:

* Unimplemented-provider routing -- the empty registry case Task 2
  ships with; the message must mention the provider name AND the
  Wave 3e-extension routing.
* Implemented-provider success -- patched handler returns a
  `WebSearchResult`; tool returns `is_error=False`; `content` parses
  cleanly via `WebSearchResult.from_json`.
* Provider-error surface -- handler raises `WebSearchProviderError`;
  tool returns `is_error=True` carrying the exception message.
* Unexpected-exception surface -- handler raises a generic exception;
  tool returns a sanitized error ToolResult that does NOT leak the
  exception class name or repr.
* Validation gate -- whitespace-only `query` fails `validate()`; the
  dispatch shell never executes.
* Registry liveness -- the dispatch shell consults the registry per
  call (no cached snapshot at construction time).
* Tavily retirement -- the source file no longer mentions Tavily.
"""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import patch

from server.engine_rebuild.tool_base import ToolContext, ToolResult
from server.engine_rebuild.tools.web_search_result import (
    WebSearchResult,
    WebSearchSource,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _ctx(model_id: str) -> ToolContext:
    """Build a minimal ToolContext for the execute-path tests.

    Resolution is MODEL-based, so the positional value populates `model`
    (the resolving field); `agent_id` is set to the same string only for
    attribution and is deliberately NOT load-bearing for provider routing.
    Since websearch (2026-11-14) the tool searches natively only when the
    RESOLVED profile says so, so these ids are real manifest rows: a made-up
    id runs at the safe floor (no search) and takes the delegate or the line.
    """
    return ToolContext(
        session_id=f"sess-{model_id}",
        agent_id=model_id,
        working_dir=".",
        model=model_id,
    )


def _sample_envelope() -> WebSearchResult:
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
# Unimplemented-provider routing
# ---------------------------------------------------------------------------


def test_unimplemented_provider_returns_clean_negative_state() -> None:
    from server.engine_rebuild.tools import web_search

    tool = web_search.WebSearchTool()
    # OpenAI is the still-unimplemented provider after Wave 3e-extension-alpha
    # (Anthropic and Gemini are now both registered).
    ctx = _ctx("gpt-5")

    # Forcibly clear the registry so this probe exercises the
    # clean-negative-state branch even after later tasks register the
    # OpenAI handler.
    with patch.dict(web_search._PROVIDER_HANDLERS, {}, clear=True):
        result = tool.execute({"query": "hyperrelay"}, ctx)

    # websearch (2026-11-14): an OpenAI seat searches with its own Responses
    # one-shot; with no key on the seat the error names the provider and the
    # fix -- never the old "not yet implemented" backlog line.
    assert isinstance(result, ToolResult)
    assert result.is_error is True
    assert "openai" in result.content
    assert "key" in result.content
    assert "Wave 3e-extension" not in result.content


def test_unimplemented_provider_unknown_branch() -> None:
    """Unknown agent_id derivation also routes through the clean-negative
    path with the resolved provider name embedded."""
    from server.engine_rebuild.tools import web_search

    tool = web_search.WebSearchTool()
    ctx = _ctx("custom-house-model-7")

    with patch.dict(web_search._PROVIDER_HANDLERS, {}, clear=True):
        result = tool.execute({"query": "hyperrelay"}, ctx)

    # websearch (2026-11-14): no search source -> the one line naming the model
    # and the setting that turns search on.
    assert result.is_error is True
    assert "custom-house-model-7" in result.content
    assert "Settings > Model providers > Web search delegate" in result.content
    assert "Wave 3e-extension" not in result.content


# ---------------------------------------------------------------------------
# Implemented-provider success path
# ---------------------------------------------------------------------------


def test_implemented_provider_returns_serialized_envelope() -> None:
    from server.engine_rebuild.tools import web_search

    envelope = _sample_envelope()

    def fake_handler(query: str, ctx: ToolContext) -> WebSearchResult:
        assert query == "hyperrelay"
        return envelope

    tool = web_search.WebSearchTool()
    ctx = _ctx("gemini-3-flash")

    with patch.dict(
        web_search._PROVIDER_HANDLERS,
        {"gemini": fake_handler},
        clear=True,
    ):
        result = tool.execute({"query": "hyperrelay"}, ctx)

    assert result.is_error is False
    # The dispatch shell serializes the compact model-visible projection
    # (to_model_json), which is still a valid envelope, so from_json()
    # reparses it. This sample is trim-invariant (one short-snippet source,
    # no favicon/published), so the reparsed envelope equals the original.
    parsed = WebSearchResult.from_json(result.content)
    assert parsed == envelope


# ---------------------------------------------------------------------------
# Typed-exception surface
# ---------------------------------------------------------------------------


def test_provider_error_returns_message_in_content() -> None:
    from server.engine_rebuild.tools import web_search

    def failing_handler(query: str, ctx: ToolContext) -> WebSearchResult:
        raise web_search.WebSearchProviderError("upstream returned 503")

    tool = web_search.WebSearchTool()
    ctx = _ctx("gemini-3-flash")

    with patch.dict(
        web_search._PROVIDER_HANDLERS,
        {"gemini": failing_handler},
        clear=True,
    ):
        result = tool.execute({"query": "hyperrelay"}, ctx)

    assert result.is_error is True
    assert "upstream returned 503" in result.content


# ---------------------------------------------------------------------------
# Sanitized unexpected-exception surface
# ---------------------------------------------------------------------------


def test_unexpected_exception_is_sanitized() -> None:
    from server.engine_rebuild.tools import web_search

    secret_repr = "RuntimeError('database password leaked')"

    def exploding_handler(query: str, ctx: ToolContext) -> WebSearchResult:
        raise RuntimeError("database password leaked")

    tool = web_search.WebSearchTool()
    ctx = _ctx("gemini-3-flash")

    with patch.dict(
        web_search._PROVIDER_HANDLERS,
        {"gemini": exploding_handler},
        clear=True,
    ):
        result = tool.execute({"query": "hyperrelay"}, ctx)

    assert result.is_error is True
    # Sanitization: neither the exception class name nor the str repr leaks.
    assert "RuntimeError" not in result.content
    assert "database password leaked" not in result.content
    assert secret_repr not in result.content


# ---------------------------------------------------------------------------
# Validation gate
# ---------------------------------------------------------------------------


def test_blank_query_fails_validate() -> None:
    from server.engine_rebuild.tools.web_search import WebSearchTool

    tool = WebSearchTool()
    ctx = _ctx("gemini-3-flash")

    blank = tool.validate({"query": "   "}, ctx)
    assert blank.result is False

    missing = tool.validate({}, ctx)
    assert missing.result is False


def test_num_results_removed_from_schema() -> None:
    """Wave 3e contract: the dispatch shell does not expose num_results --
    each provider returns the count it deems appropriate, and the
    normalized envelope absorbs that count without our intermediation."""
    from server.engine_rebuild.tools.web_search import WebSearchTool

    schema = WebSearchTool().input_schema()
    assert "num_results" not in schema.get("properties", {})
    assert schema["required"] == ["query"]


# ---------------------------------------------------------------------------
# Registry liveness
# ---------------------------------------------------------------------------


def test_registry_consulted_per_call_not_cached() -> None:
    """Patch the registry between two execute() calls -- the second call
    must observe the new state, not a snapshot from instance construction."""
    from server.engine_rebuild.tools import web_search

    envelope = _sample_envelope()

    def handler(query: str, ctx: ToolContext) -> WebSearchResult:
        return envelope

    tool = web_search.WebSearchTool()
    ctx = _ctx("gemini-3-flash")

    # First call: empty registry -> clean-negative-state.
    with patch.dict(web_search._PROVIDER_HANDLERS, {}, clear=True):
        first = tool.execute({"query": "q1"}, ctx)
    assert first.is_error is True

    # Second call on the SAME instance: handler installed -> success.
    with patch.dict(
        web_search._PROVIDER_HANDLERS, {"gemini": handler}, clear=True
    ):
        second = tool.execute({"query": "q2"}, ctx)
    assert second.is_error is False


# ---------------------------------------------------------------------------
# Tavily retirement (belt-and-braces static check)
# ---------------------------------------------------------------------------


def test_tavily_fully_retired() -> None:
    """The dispatch shell carries no Tavily references in any form."""
    source_path = (
        Path(__file__).resolve().parents[1]
        / "server"
        / "engine_rebuild"
        / "tools"
        / "web_search.py"
    )
    text = source_path.read_text(encoding="utf-8")
    assert not re.search(r"tavily", text, re.IGNORECASE), (
        "web_search.py must contain no Tavily references after Wave 3e Task 2"
    )


# ---------------------------------------------------------------------------
# Anthropic handler registration (Wave 3e-extension-alpha)
# ---------------------------------------------------------------------------


def test_anthropic_handler_registered() -> None:
    """The Anthropic native search handler is wired into the registry under
    the 'anthropic' key once the dispatch-shell module loads."""
    from server.engine_rebuild.providers import anthropic_native_search
    from server.engine_rebuild.tools import web_search

    handler = web_search._PROVIDER_HANDLERS.get("anthropic")
    assert handler is not None, "expected 'anthropic' to be a registered provider"
    assert callable(handler)
    assert handler is anthropic_native_search.anthropic_native_search
