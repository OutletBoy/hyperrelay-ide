"""Wave 3e-extension-alpha -- anthropic_native_search handler tests.

Mock-based tests for the Anthropic Messages API + web_search server-tool
integration. All HTTP traffic is intercepted at the handler's
``_open_http_session`` factory seam; no live calls escape this suite.

The handler under test:

* Pulls the API credential from ``ToolContext.api_key`` first, falling
  back to the ``ANTHROPIC_API_KEY`` environment variable when the ctx
  channel is empty.
* Confirms the resolved Claude model belongs to a web_search-capable
  family before issuing any network activity.
* Posts a Messages request to ``https://api.anthropic.com/v1/messages``
  with a ``tools`` entry of ``{"type": "web_search_20250305", "name":
  "web_search"}`` and an ``anthropic-version`` header value of
  ``2023-06-01``.
* Walks the response ``content[]`` array, gluing every ``text`` block
  into a single answer string and projecting ``web_search_result_location``
  citation rows onto ``WebSearchSource`` instances.
* Surfaces every operational failure as ``WebSearchProviderError`` with
  an operator-friendly message that never echoes raw upstream content
  or credential values.
"""

from __future__ import annotations

from unittest.mock import patch

import httpx
import pytest

from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools.web_search_result import (
    WebSearchResult,
    WebSearchSource,
)


# ---------------------------------------------------------------------------
# Runtime isolation + ToolContext + payload builders
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _isolated_relay_dir(tmp_path, monkeypatch):
    """Isolate HYPERRELAY_RELAY_DIR so no test reads or writes ./relay."""
    from server.engine_rebuild.capabilities import learned

    relay = tmp_path / "relay"
    relay.mkdir()
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(relay))
    learned._READ_CACHE.clear()
    yield relay
    learned._READ_CACHE.clear()


def _make_ctx(
    *,
    agent_id: str = "claude-opus-4-7",
    api_key: str | None = None,
    model: str | None = None,
) -> ToolContext:
    """Construct a ToolContext aimed at a web_search-capable Claude model."""
    return ToolContext(
        session_id=f"session-{agent_id}",
        agent_id=agent_id,
        working_dir=".",
        api_key=api_key,
        model=model,
    )


def _populated_message_body() -> dict:
    """Three citation rows + assistant prose, mirroring the live-docs sample."""
    return {
        "id": "msg_alpha",
        "model": "claude-opus-4-7",
        "role": "assistant",
        "stop_reason": "end_turn",
        "type": "message",
        "content": [
            {"type": "text", "text": "Let me search for that."},
            {
                "type": "server_tool_use",
                "id": "srvtoolu_aa",
                "name": "web_search",
                "input": {"query": "hyperrelay rebuild"},
            },
            {
                "type": "web_search_tool_result",
                "tool_use_id": "srvtoolu_aa",
                "content": [
                    {
                        "type": "web_search_result",
                        "url": "https://example.test/alpha",
                        "title": "Alpha Source",
                        "encrypted_content": "EncOpaqueA",
                        "page_age": "May 1, 2026",
                    },
                    {
                        "type": "web_search_result",
                        "url": "https://example.test/beta",
                        "title": "Beta Source",
                        "encrypted_content": "EncOpaqueB",
                        "page_age": "May 2, 2026",
                    },
                    {
                        "type": "web_search_result",
                        "url": "https://example.test/gamma",
                        "title": "Gamma Source",
                        "encrypted_content": "EncOpaqueC",
                        "page_age": "May 3, 2026",
                    },
                ],
            },
            {
                "type": "text",
                "text": "HyperRelay is a multi-provider IDE",
                "citations": [
                    {
                        "type": "web_search_result_location",
                        "url": "https://example.test/alpha",
                        "title": "Alpha Source",
                        "encrypted_index": "idx_a",
                        "cited_text": "HyperRelay is a multi-provider IDE.",
                    },
                ],
            },
            {
                "type": "text",
                "text": " built on a content-part ledger.",
                "citations": [
                    {
                        "type": "web_search_result_location",
                        "url": "https://example.test/beta",
                        "title": "Beta Source",
                        "encrypted_index": "idx_b",
                        "cited_text": "Sequential typed ledger.",
                    },
                    {
                        "type": "web_search_result_location",
                        "url": "https://example.test/gamma",
                        "title": "Gamma Source",
                        "encrypted_index": "idx_c",
                        "cited_text": "Content-part architecture detail.",
                    },
                ],
            },
        ],
    }


def _answer_only_body() -> dict:
    """Response with prose but zero citations attached."""
    return {
        "id": "msg_beta",
        "model": "claude-opus-4-7",
        "role": "assistant",
        "stop_reason": "end_turn",
        "type": "message",
        "content": [
            {"type": "text", "text": "An ungrounded summary."},
        ],
    }


def _citations_without_prose_body() -> dict:
    """Response carrying only the search-result block, no narrative text."""
    return {
        "id": "msg_gamma",
        "model": "claude-opus-4-7",
        "role": "assistant",
        "stop_reason": "end_turn",
        "type": "message",
        "content": [
            {
                "type": "server_tool_use",
                "id": "srvtoolu_xa",
                "name": "web_search",
                "input": {"query": "noop"},
            },
            {
                "type": "web_search_tool_result",
                "tool_use_id": "srvtoolu_xa",
                "content": [
                    {
                        "type": "web_search_result",
                        "url": "https://example.test/lone",
                        "title": "Lone Source",
                        "encrypted_content": "EncL",
                        "page_age": "April 30, 2026",
                    },
                ],
            },
        ],
    }


def _stub_response(
    status_code: int,
    json_body: dict | None = None,
    text_body: str | None = None,
) -> httpx.Response:
    if text_body is not None:
        return httpx.Response(status_code, text=text_body)
    return httpx.Response(status_code, json=json_body or {})


class _RecordingSession:
    """Context-manager stand-in for httpx.Client used by the handler.

    Captures the URL, headers, and JSON payload of every ``post`` call so
    the test body can assert on the outbound request shape, then yields
    the pre-staged response (or raises a configured exception).
    """

    def __init__(
        self,
        response: httpx.Response | None,
        raise_with: Exception | None = None,
    ) -> None:
        self._response = response
        self._raise = raise_with
        self.captured_url: str | None = None
        self.captured_headers: dict | None = None
        self.captured_payload: dict | None = None

    def __enter__(self) -> "_RecordingSession":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    def post(
        self,
        url: str,
        *,
        headers: dict | None = None,
        json: dict | None = None,
    ) -> httpx.Response:
        self.captured_url = url
        self.captured_headers = headers
        self.captured_payload = json
        if self._raise is not None:
            raise self._raise
        assert self._response is not None
        return self._response


# ---------------------------------------------------------------------------
# Happy-path tests
# ---------------------------------------------------------------------------


def test_three_citations_populate_envelope_with_answer(monkeypatch) -> None:
    """Rich response: assistant prose joined; three citation rows mapped
    to WebSearchSource entries with provider/model_id audit trail set."""
    from server.engine_rebuild.providers import anthropic_native_search

    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ctx = _make_ctx(agent_id="claude-opus-4-7")
    session = _RecordingSession(_stub_response(200, json_body=_populated_message_body()))

    with patch.object(
        anthropic_native_search, "_open_http_session", return_value=session
    ):
        envelope = anthropic_native_search.anthropic_native_search(
            "what is hyperrelay", ctx,
        )

    assert isinstance(envelope, WebSearchResult)
    assert envelope.query == "what is hyperrelay"
    assert envelope.provider == "anthropic"
    assert envelope.model_id == "claude-opus-4-7"
    assert envelope.answer == (
        "Let me search for that. HyperRelay is a multi-provider IDE  "
        "built on a content-part ledger."
    )
    assert len(envelope.sources) == 3
    urls = [src.url for src in envelope.sources]
    assert urls == [
        "https://example.test/alpha",
        "https://example.test/beta",
        "https://example.test/gamma",
    ]
    titles = [src.title for src in envelope.sources]
    assert titles == ["Alpha Source", "Beta Source", "Gamma Source"]
    snippets = [src.snippet for src in envelope.sources]
    assert "HyperRelay is a multi-provider IDE." in snippets[0]
    assert "Sequential typed ledger." in snippets[1]
    assert "Content-part architecture detail." in snippets[2]


def test_answer_only_body_returns_zero_sources(monkeypatch) -> None:
    """Pure-prose response: answer populated; sources list is empty."""
    from server.engine_rebuild.providers import anthropic_native_search

    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ctx = _make_ctx(agent_id="claude-opus-4-7")
    session = _RecordingSession(_stub_response(200, json_body=_answer_only_body()))

    with patch.object(
        anthropic_native_search, "_open_http_session", return_value=session
    ):
        envelope = anthropic_native_search.anthropic_native_search("q", ctx)

    assert envelope.sources == []
    assert envelope.answer == "An ungrounded summary."
    assert envelope.provider == "anthropic"


def test_citations_without_prose_yields_empty_answer(monkeypatch) -> None:
    """Search-result-only response: sources captured, answer is None."""
    from server.engine_rebuild.providers import anthropic_native_search

    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ctx = _make_ctx(agent_id="claude-opus-4-7")
    session = _RecordingSession(
        _stub_response(200, json_body=_citations_without_prose_body())
    )

    with patch.object(
        anthropic_native_search, "_open_http_session", return_value=session
    ):
        envelope = anthropic_native_search.anthropic_native_search("q", ctx)

    assert envelope.answer is None
    assert len(envelope.sources) == 1
    assert envelope.sources[0].url == "https://example.test/lone"
    assert envelope.sources[0].title == "Lone Source"


# ---------------------------------------------------------------------------
# Failure-mode tests
# ---------------------------------------------------------------------------


def test_http_401_raises_sanitized_error(monkeypatch) -> None:
    """Auth failure returns a clean message that does not leak api keys."""
    from server.engine_rebuild.providers import anthropic_native_search
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ctx = _make_ctx(agent_id="claude-opus-4-7")
    leaked = "ERROR: invalid api key sk-ant-leaked-secret-12345"
    session = _RecordingSession(_stub_response(401, text_body=leaked))

    with patch.object(
        anthropic_native_search, "_open_http_session", return_value=session
    ):
        with pytest.raises(WebSearchProviderError) as excinfo:
            anthropic_native_search.anthropic_native_search("q", ctx)

    msg = str(excinfo.value)
    assert "sk-ant-leaked-secret-12345" not in msg
    assert "ERROR: invalid api key" not in msg


def test_http_429_raises_provider_error(monkeypatch) -> None:
    """Rate-limit response is mapped to WebSearchProviderError."""
    from server.engine_rebuild.providers import anthropic_native_search
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ctx = _make_ctx(agent_id="claude-opus-4-7")
    session = _RecordingSession(
        _stub_response(429, json_body={"error": {"type": "rate_limit_error"}})
    )

    with patch.object(
        anthropic_native_search, "_open_http_session", return_value=session
    ):
        with pytest.raises(WebSearchProviderError):
            anthropic_native_search.anthropic_native_search("q", ctx)


def test_http_500_raises_provider_error(monkeypatch) -> None:
    """Upstream 5xx response surfaces as service-unavailable."""
    from server.engine_rebuild.providers import anthropic_native_search
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ctx = _make_ctx(agent_id="claude-opus-4-7")
    session = _RecordingSession(_stub_response(500, text_body="upstream blew up"))

    with patch.object(
        anthropic_native_search, "_open_http_session", return_value=session
    ):
        with pytest.raises(WebSearchProviderError) as excinfo:
            anthropic_native_search.anthropic_native_search("q", ctx)

    assert "upstream blew up" not in str(excinfo.value)


def test_timeout_raises_provider_error(monkeypatch) -> None:
    """``httpx.TimeoutException`` is caught and re-raised as provider error."""
    from server.engine_rebuild.providers import anthropic_native_search
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ctx = _make_ctx(agent_id="claude-opus-4-7")
    session = _RecordingSession(
        response=None,
        raise_with=httpx.TimeoutException("slow"),
    )

    with patch.object(
        anthropic_native_search, "_open_http_session", return_value=session
    ):
        with pytest.raises(WebSearchProviderError) as excinfo:
            anthropic_native_search.anthropic_native_search("q", ctx)

    assert "time" in str(excinfo.value).lower()


def test_malformed_json_body_raises_provider_error(monkeypatch) -> None:
    """A 200 response with non-JSON body (e.g. proxy HTML) fails cleanly."""
    from server.engine_rebuild.providers import anthropic_native_search
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ctx = _make_ctx(agent_id="claude-opus-4-7")
    session = _RecordingSession(_stub_response(200, text_body="<html>nope</html>"))

    with patch.object(
        anthropic_native_search, "_open_http_session", return_value=session
    ):
        with pytest.raises(WebSearchProviderError):
            anthropic_native_search.anthropic_native_search("q", ctx)


def test_blank_query_raises_provider_error(monkeypatch) -> None:
    """Defensive guard: blank queries that bypass the dispatch shell's
    validate() are still rejected here before any network activity."""
    from server.engine_rebuild.providers import anthropic_native_search
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ctx = _make_ctx(agent_id="claude-opus-4-7")

    with pytest.raises(WebSearchProviderError):
        anthropic_native_search.anthropic_native_search("   ", ctx)


def _pick_unsupported_rowed_model() -> str:
    """Pick a non-stem manifest row whose resolved profile has native_search
    False (nativesearch N1: prefer anthropic-family rows when one exists;
    skip with the reason only when every manifest row is search-capable)."""
    from server.engine_rebuild.capabilities.family import match_family
    from server.engine_rebuild.capabilities.manifest import load_manifest
    from server.engine_rebuild.providers import anthropic_native_search

    manifest = load_manifest()
    anthropic_rows: list[str] = []
    other_rows: list[str] = []
    for key in sorted(manifest.entries):
        if key.endswith("-") or not match_family(manifest, key).same_model:
            continue
        profile = anthropic_native_search._resolve_profile(key)
        if not profile.native_search:
            if profile.capability_family == "anthropic":
                anthropic_rows.append(key)
            else:
                other_rows.append(key)
    if anthropic_rows:
        return anthropic_rows[0]
    if other_rows:
        return other_rows[0]
    pytest.skip("no manifest row resolves with native_search False")


def test_unsupported_model_raises_provider_error(monkeypatch) -> None:
    """N1: a rowed model whose resolved profile has native_search False is
    refused locally before any transport call, naming the model."""
    from server.engine_rebuild.providers import anthropic_native_search
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    model_id = _pick_unsupported_rowed_model()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ctx = _make_ctx(agent_id=model_id)
    session = _RecordingSession(_stub_response(200, json_body=_answer_only_body()))

    with patch.object(
        anthropic_native_search, "_open_http_session", return_value=session
    ):
        with pytest.raises(WebSearchProviderError) as excinfo:
            anthropic_native_search.anthropic_native_search("q", ctx)

    assert str(excinfo.value) == (
        f"Anthropic web search is not supported for model {model_id!r}"
    )
    assert session.captured_url is None


def test_empty_model_refused(monkeypatch) -> None:
    """Empty model id is refused locally before any transport call."""
    from server.engine_rebuild.providers import anthropic_native_search
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ctx = _make_ctx(agent_id="", model="")
    session = _RecordingSession(_stub_response(200, json_body=_answer_only_body()))

    with patch.object(
        anthropic_native_search, "_open_http_session", return_value=session
    ):
        with pytest.raises(WebSearchProviderError) as excinfo:
            anthropic_native_search.anthropic_native_search("q", ctx)

    assert str(excinfo.value) == (
        "Anthropic web search is not supported for model ''"
    )
    assert session.captured_url is None


def test_vertex_claude_model_refused_locally(monkeypatch) -> None:
    """A Claude id served on Vertex has routing_provider 'vertex' and is
    refused locally before any transport call."""
    from server.engine_rebuild.providers import anthropic_native_search
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    model_id = "publishers/anthropic/models/claude-opus-4-7"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ctx = _make_ctx(agent_id=model_id)
    session = _RecordingSession(_stub_response(200, json_body=_answer_only_body()))

    with patch.object(
        anthropic_native_search, "_open_http_session", return_value=session
    ):
        with pytest.raises(WebSearchProviderError) as excinfo:
            anthropic_native_search.anthropic_native_search("q", ctx)

    assert model_id in str(excinfo.value)
    assert session.captured_url is None


def test_picker_skips_when_every_manifest_row_has_native_search(monkeypatch) -> None:
    """Edge case: if every manifest row resolves with native_search True, N1's
    picker skips with its reason rather than passing on nothing."""
    from types import SimpleNamespace
    from server.engine_rebuild.providers import anthropic_native_search

    monkeypatch.setattr(
        anthropic_native_search,
        "_resolve_profile",
        lambda _mid: SimpleNamespace(
            capability_family="anthropic",
            routing_provider="anthropic",
            native_search=True,
        ),
    )
    with pytest.raises(pytest.skip.Exception, match="native_search False"):
        _pick_unsupported_rowed_model()


def test_unrowed_model_tries_then_learns(monkeypatch) -> None:
    """N2: an un-rowed Claude id ('claude-2.1') reaches a faked transport once,
    learns from Anthropic's 4xx web_search refusal, and on the second call
    raises locally before the transport, naming the model."""
    from server.engine_rebuild.capabilities import learned
    from server.engine_rebuild.capabilities.family import match_family
    from server.engine_rebuild.capabilities.manifest import load_manifest
    from server.engine_rebuild.providers import anthropic_native_search
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    model_id = "claude-2.1"
    assert not match_family(load_manifest(), model_id).same_model

    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ctx = _make_ctx(agent_id=model_id)
    refusal = _stub_response(
        400,
        json_body={
            "type": "error",
            "error": {
                "type": "invalid_request_error",
                "message": "'web_search' is not supported on this model",
            },
        },
    )
    sessions: list[_RecordingSession] = []

    def _fake_open() -> _RecordingSession:
        sess = _RecordingSession(refusal)
        sessions.append(sess)
        return sess

    with patch.object(
        anthropic_native_search, "_open_http_session", side_effect=_fake_open
    ):
        with pytest.raises(WebSearchProviderError) as first_exc:
            anthropic_native_search.anthropic_native_search("q", ctx)
        assert len(sessions) == 1
        assert sessions[0].captured_payload is not None
        assert sessions[0].captured_payload["model"] == model_id
        assert model_id in str(first_exc.value)
        assert learned.learned_layer("anthropic", model_id) == {
            "native_search": False
        }

        with pytest.raises(WebSearchProviderError) as second_exc:
            anthropic_native_search.anthropic_native_search("q", ctx)

    assert len(sessions) == 1
    assert str(second_exc.value) == (
        f"Anthropic web search is not supported for model {model_id!r}"
    )


def test_model_is_capable_docstring_states_day_one_and_learned_rule() -> None:
    """N3 (Tier B docstring check, scoped to the stale sentence): _model_is_capable
    documents rowed, ASSUMED/ROUTE day-one profiles, and LEARNED refusals."""
    from server.engine_rebuild.providers import anthropic_native_search

    doc = (anthropic_native_search._model_is_capable.__doc__ or "").lower()
    assert "unprofiled" not in doc
    assert "assumed" in doc
    assert "learned" in doc


# ---------------------------------------------------------------------------
# Credential resolution tests
# ---------------------------------------------------------------------------


def test_ctx_key_takes_priority_over_environment(monkeypatch) -> None:
    """When both ctx.api_key and the env var are set, ctx wins."""
    from server.engine_rebuild.providers import anthropic_native_search

    monkeypatch.setenv("ANTHROPIC_API_KEY", "env-key")
    ctx = _make_ctx(agent_id="claude-opus-4-7", api_key="ctx-key")
    session = _RecordingSession(_stub_response(200, json_body=_answer_only_body()))

    with patch.object(
        anthropic_native_search, "_open_http_session", return_value=session
    ):
        anthropic_native_search.anthropic_native_search("q", ctx)

    assert session.captured_headers is not None
    assert session.captured_headers.get("x-api-key") == "ctx-key"


def test_env_key_used_when_ctx_key_missing(monkeypatch) -> None:
    """Without a ctx-supplied credential, the env var is consulted."""
    from server.engine_rebuild.providers import anthropic_native_search

    monkeypatch.setenv("ANTHROPIC_API_KEY", "env-only-key")
    ctx = _make_ctx(agent_id="claude-opus-4-7", api_key=None)
    session = _RecordingSession(_stub_response(200, json_body=_answer_only_body()))

    with patch.object(
        anthropic_native_search, "_open_http_session", return_value=session
    ):
        anthropic_native_search.anthropic_native_search("q", ctx)

    assert session.captured_headers is not None
    assert session.captured_headers.get("x-api-key") == "env-only-key"


def test_no_credential_anywhere_raises_provider_error(monkeypatch) -> None:
    """Both ctx.api_key absent and ANTHROPIC_API_KEY unset -> provider error."""
    from server.engine_rebuild.providers import anthropic_native_search
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    ctx = _make_ctx(agent_id="claude-opus-4-7", api_key=None)

    with pytest.raises(WebSearchProviderError) as excinfo:
        anthropic_native_search.anthropic_native_search("q", ctx)

    assert "Anthropic API key not configured" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Outbound request shape (live-docs contract guard)
# ---------------------------------------------------------------------------


def test_outbound_request_carries_web_search_tool_entry(monkeypatch) -> None:
    """The handler MUST emit a tools[] entry whose type is the documented
    web_search version and whose name is exactly 'web_search'."""
    from server.engine_rebuild.providers import anthropic_native_search

    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ctx = _make_ctx(agent_id="claude-opus-4-7")
    session = _RecordingSession(_stub_response(200, json_body=_answer_only_body()))

    with patch.object(
        anthropic_native_search, "_open_http_session", return_value=session
    ):
        anthropic_native_search.anthropic_native_search("hello world", ctx)

    payload = session.captured_payload
    assert payload is not None
    assert payload["model"] == "claude-opus-4-7"
    assert "max_tokens" in payload
    tools = payload.get("tools")
    assert isinstance(tools, list) and len(tools) >= 1
    web_entry = next(
        (entry for entry in tools if entry.get("name") == "web_search"),
        None,
    )
    assert web_entry is not None
    # The version string is the public API contract (Section 4.5.5 exempt).
    assert web_entry["type"].startswith("web_search_")
    # User prompt threads through verbatim.
    messages = payload["messages"]
    assert messages[0]["role"] == "user"
    assert messages[0]["content"] == "hello world"


def test_outbound_request_carries_anthropic_version_header(monkeypatch) -> None:
    """The Messages API requires anthropic-version on every request."""
    from server.engine_rebuild.providers import anthropic_native_search

    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    ctx = _make_ctx(agent_id="claude-opus-4-7")
    session = _RecordingSession(_stub_response(200, json_body=_answer_only_body()))

    with patch.object(
        anthropic_native_search, "_open_http_session", return_value=session
    ):
        anthropic_native_search.anthropic_native_search("q", ctx)

    headers = session.captured_headers
    assert headers is not None
    assert headers.get("anthropic-version") is not None
    assert session.captured_url == "https://api.anthropic.com/v1/messages"
