"""Wave 3e Task 3 -- gemini_grounding handler tests.

Mock-based tests for the Gemini grounded-generation handler. Live smoke
tests are LA-side per `feedback_smoke_test_policy.md`. Every HTTP
interaction is mocked at the seam where the handler creates its
`httpx.Client`.

The handler under test:

* Resolves the Gemini API key from environment variables (no
  ToolContext credential channel exists yet).
* Validates that the active agent's model identifier is one of the
  grounding-capable Gemini families per the capability matrix sourced
  from live docs 2026-05-02.
* Posts a grounded-generation request to
  ``https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent``
  with ``tools=[{"google_search": {}}]`` and a single user prompt.
* Maps ``candidates[].groundingMetadata.groundingChunks[].web`` rows
  onto ``WebSearchSource`` instances and the synthesized
  ``candidates[].content.parts[].text`` onto ``WebSearchResult.answer``.
* Surfaces any operational failure (auth error, malformed body,
  unsupported model, timeout) as ``WebSearchProviderError`` with a
  sanitized, operator-friendly message.

The Task 2 dispatch shell registry is exercised at the end via an
integration test that confirms registering the handler under the
``"gemini"`` key produces a non-error ``ToolResult`` whose content
parses as ``WebSearchResult``.
"""

from __future__ import annotations

from unittest.mock import patch

import httpx
import pytest

from server.engine_rebuild.tool_base import ToolContext, ToolResult
from server.engine_rebuild.tools.web_search_result import (
    WebSearchResult,
    WebSearchSource,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _temp_relay(tmp_path, monkeypatch):
    """Capability reads never see this machine's relay/ folder; what a
    provider refused (learned.py) starts empty in every test."""
    from server.engine_rebuild.capabilities import learned
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(tmp_path / "relay"))
    learned._READ_CACHE.clear()


def _google_refused(model_id: str) -> None:
    """newmodels: every Google id with no row of its own is offered grounding
    by the ROUTE layer; one Google has refused grounding for (LEARNED) is the
    honest negative the handler refuses before any network hop."""
    from server.engine_rebuild.capabilities import learned
    for route in ("google", "vertex"):
        assert learned.record_denial(route, model_id, {"native_search": False})


def _ctx(agent_id: str = "gemini-3-flash-preview") -> ToolContext:
    """Build a minimal ToolContext targeting a grounding-capable model.

    ``model`` mirrors ``agent_id`` here: production threads the real API
    model id onto ``ctx.model`` (the route layer), and the dispatch shell's
    ADR-026 provider resolution reads ``ctx.model`` exclusively -- never
    ``agent_id``. Leaving ``model`` unset made the dispatch-shell routing
    test resolve "unknown"; mirroring the model name keeps the fixture
    faithful to the post-ADR-026 contract without altering any endpoint URL
    (model == agent_id == bare id for these dev-API model names).
    """
    return ToolContext(
        session_id=f"sess-{agent_id}",
        agent_id=agent_id,
        working_dir=".",
        model=agent_id,
    )


def _full_payload() -> dict:
    """Return a fully-populated grounded-generation response body.

    Mirrors the live-docs response shape (cached 2026-05-02): three
    grounding chunks, two grounding supports, a synthesized answer,
    and a webSearchQueries array.
    """
    return {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"text": "HyperRelay is a multi-provider IDE."}
                    ],
                    "role": "model",
                },
                "groundingMetadata": {
                    "webSearchQueries": ["hyperrelay ide"],
                    "groundingChunks": [
                        {"web": {"uri": "https://example.test/a",
                                 "title": "Example A"}},
                        {"web": {"uri": "https://example.test/b",
                                 "title": "Example B"}},
                        {"web": {"uri": "https://example.test/c",
                                 "title": "Example C"}},
                    ],
                    "groundingSupports": [
                        {
                            "segment": {
                                "startIndex": 0,
                                "endIndex": 12,
                                "text": "HyperRelay is",
                            },
                            "groundingChunkIndices": [0],
                        },
                        {
                            "segment": {
                                "startIndex": 13,
                                "endIndex": 38,
                                "text": "a multi-provider IDE.",
                            },
                            "groundingChunkIndices": [1, 2],
                        },
                    ],
                },
            }
        ]
    }


def _empty_grounding_payload() -> dict:
    """Successful response with synthesized text but no sources."""
    return {
        "candidates": [
            {
                "content": {
                    "parts": [{"text": "An untraced answer."}],
                    "role": "model",
                },
                "groundingMetadata": {
                    "webSearchQueries": [],
                    "groundingChunks": [],
                    "groundingSupports": [],
                },
            }
        ]
    }


def _minimal_chunk_payload() -> dict:
    """Response with a chunk that omits optional enrichment fields."""
    return {
        "candidates": [
            {
                "content": {
                    "parts": [{"text": "Minimal."}],
                    "role": "model",
                },
                "groundingMetadata": {
                    "webSearchQueries": [],
                    "groundingChunks": [
                        {"web": {"uri": "https://example.test/min",
                                 "title": "Minimal Source"}},
                    ],
                    "groundingSupports": [],
                },
            }
        ]
    }


def _mock_response(
    status_code: int,
    json_body: dict | None = None,
    text_body: str | None = None,
) -> httpx.Response:
    """Build an httpx.Response stub for a stubbed Client.post."""
    if text_body is not None:
        return httpx.Response(status_code, text=text_body)
    return httpx.Response(status_code, json=json_body or {})


# ---------------------------------------------------------------------------
# Success-path tests
# ---------------------------------------------------------------------------


def test_success_with_three_grounding_sources() -> None:
    from server.engine_rebuild.providers import gemini_grounding

    ctx = _ctx("gemini-3-flash-preview")
    response = _mock_response(200, json_body=_full_payload())

    with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"},
                    clear=False), \
         patch.object(gemini_grounding,
                      "_http_client_factory",
                      return_value=_StubClient(response)):
        result = gemini_grounding.gemini_grounding_handler(
            "what is hyperrelay", ctx,
        )

    assert isinstance(result, WebSearchResult)
    assert result.query == "what is hyperrelay"
    assert result.provider == "gemini"
    assert result.model_id == "gemini-3-flash-preview"
    assert len(result.sources) == 3
    assert result.sources[0].url == "https://example.test/a"
    assert result.sources[0].title == "Example A"


def test_success_populates_answer_text() -> None:
    from server.engine_rebuild.providers import gemini_grounding

    ctx = _ctx("gemini-3-flash-preview")
    response = _mock_response(200, json_body=_full_payload())

    with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=False), \
         patch.object(gemini_grounding,
                      "_http_client_factory",
                      return_value=_StubClient(response)):
        result = gemini_grounding.gemini_grounding_handler("q", ctx)

    assert result.answer == "HyperRelay is a multi-provider IDE."


def test_success_with_empty_grounding_returns_zero_sources() -> None:
    from server.engine_rebuild.providers import gemini_grounding

    ctx = _ctx("gemini-3-flash-preview")
    response = _mock_response(200, json_body=_empty_grounding_payload())

    with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=False), \
         patch.object(gemini_grounding,
                      "_http_client_factory",
                      return_value=_StubClient(response)):
        result = gemini_grounding.gemini_grounding_handler("q", ctx)

    assert result.sources == []
    assert result.answer == "An untraced answer."


def test_minimal_chunk_yields_empty_optionals() -> None:
    from server.engine_rebuild.providers import gemini_grounding

    ctx = _ctx("gemini-3-flash-preview")
    response = _mock_response(200, json_body=_minimal_chunk_payload())

    with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=False), \
         patch.object(gemini_grounding,
                      "_http_client_factory",
                      return_value=_StubClient(response)):
        result = gemini_grounding.gemini_grounding_handler("q", ctx)

    assert len(result.sources) == 1
    assert result.sources[0].favicon_url is None
    assert result.sources[0].published_iso is None


def test_segment_text_maps_into_source_snippet() -> None:
    """The first groundingSupports segment that references a chunk
    becomes that chunk's snippet."""
    from server.engine_rebuild.providers import gemini_grounding

    ctx = _ctx("gemini-3-flash-preview")
    response = _mock_response(200, json_body=_full_payload())

    with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=False), \
         patch.object(gemini_grounding,
                      "_http_client_factory",
                      return_value=_StubClient(response)):
        result = gemini_grounding.gemini_grounding_handler("q", ctx)

    # Source 0 is referenced by the first segment; expect that segment text.
    assert result.sources[0].snippet == "HyperRelay is"
    # Sources 1 and 2 are referenced by the second segment.
    assert result.sources[1].snippet == "a multi-provider IDE."
    assert result.sources[2].snippet == "a multi-provider IDE."


# ---------------------------------------------------------------------------
# Failure-mode tests
# ---------------------------------------------------------------------------


def test_missing_api_key_raises_provider_error() -> None:
    from server.engine_rebuild.providers import gemini_grounding
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    ctx = _ctx("gemini-3-flash-preview")

    # Strip BOTH env-var names so neither alias resolves.
    with patch.dict(
        "os.environ", {}, clear=True,
    ):
        with pytest.raises(WebSearchProviderError) as excinfo:
            gemini_grounding.gemini_grounding_handler("q", ctx)

    assert str(excinfo.value) == "Gemini API key not configured"


def test_unsupported_model_raises_provider_error() -> None:
    from server.engine_rebuild.providers import gemini_grounding
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    _google_refused("gemini-1.0-pro")
    ctx = _ctx("gemini-1.0-pro")

    with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=False):
        with pytest.raises(WebSearchProviderError) as excinfo:
            gemini_grounding.gemini_grounding_handler("q", ctx)

    msg = str(excinfo.value)
    assert "gemini-1.0-pro" in msg
    assert "not supported" in msg.lower() or "does not support" in msg.lower()


def test_http_401_raises_sanitized_provider_error() -> None:
    from server.engine_rebuild.providers import gemini_grounding
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    ctx = _ctx("gemini-3-flash-preview")
    secret = "RAW PROVIDER ERROR: invalid api key sk-leaked"
    response = _mock_response(401, text_body=secret)

    with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=False), \
         patch.object(gemini_grounding,
                      "_http_client_factory",
                      return_value=_StubClient(response)):
        with pytest.raises(WebSearchProviderError) as excinfo:
            gemini_grounding.gemini_grounding_handler("q", ctx)

    msg = str(excinfo.value)
    assert "sk-leaked" not in msg
    assert "RAW PROVIDER ERROR" not in msg


def test_http_400_raises_provider_error() -> None:
    from server.engine_rebuild.providers import gemini_grounding
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    ctx = _ctx("gemini-3-flash-preview")
    response = _mock_response(400, json_body={"error": "bad payload"})

    with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=False), \
         patch.object(gemini_grounding,
                      "_http_client_factory",
                      return_value=_StubClient(response)):
        with pytest.raises(WebSearchProviderError):
            gemini_grounding.gemini_grounding_handler("q", ctx)


def test_http_503_raises_provider_error() -> None:
    from server.engine_rebuild.providers import gemini_grounding
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    ctx = _ctx("gemini-3-flash-preview")
    response = _mock_response(503, text_body="upstream offline")

    with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=False), \
         patch.object(gemini_grounding,
                      "_http_client_factory",
                      return_value=_StubClient(response)):
        with pytest.raises(WebSearchProviderError) as excinfo:
            gemini_grounding.gemini_grounding_handler("q", ctx)

    # Server-side message should not leak raw upstream body.
    assert "upstream offline" not in str(excinfo.value)


def test_timeout_raises_provider_error() -> None:
    from server.engine_rebuild.providers import gemini_grounding
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    ctx = _ctx("gemini-3-flash-preview")
    client = _StubClient(response=None, raise_on_post=httpx.TimeoutException("t"))

    with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=False), \
         patch.object(gemini_grounding,
                      "_http_client_factory",
                      return_value=client):
        with pytest.raises(WebSearchProviderError) as excinfo:
            gemini_grounding.gemini_grounding_handler("q", ctx)

    assert "time" in str(excinfo.value).lower()


def test_malformed_json_raises_provider_error() -> None:
    from server.engine_rebuild.providers import gemini_grounding
    from server.engine_rebuild.tools.web_search import WebSearchProviderError

    ctx = _ctx("gemini-3-flash-preview")
    # 200 OK but body is HTML, not JSON -- typical of misconfigured proxy.
    response = _mock_response(200, text_body="<html>Not Found</html>")

    with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=False), \
         patch.object(gemini_grounding,
                      "_http_client_factory",
                      return_value=_StubClient(response)):
        with pytest.raises(WebSearchProviderError):
            gemini_grounding.gemini_grounding_handler("q", ctx)


# ---------------------------------------------------------------------------
# Env-var fallback chain
# ---------------------------------------------------------------------------


def test_google_api_key_fallback_when_gemini_key_absent() -> None:
    """Handler accepts GOOGLE_API_KEY when GEMINI_API_KEY is unset."""
    from server.engine_rebuild.providers import gemini_grounding

    ctx = _ctx("gemini-3-flash-preview")
    response = _mock_response(200, json_body=_minimal_chunk_payload())

    env = {"GOOGLE_API_KEY": "fallback-key"}
    with patch.dict("os.environ", env, clear=True), \
         patch.object(gemini_grounding,
                      "_http_client_factory",
                      return_value=_StubClient(response)):
        result = gemini_grounding.gemini_grounding_handler("q", ctx)

    assert isinstance(result, WebSearchResult)


# ---------------------------------------------------------------------------
# Integration with Task 2 dispatch shell
# ---------------------------------------------------------------------------


def test_dispatch_shell_routes_to_gemini_handler_after_registration() -> None:
    """With the import side-effect registering the handler, the dispatch
    shell on a Gemini agent_id returns a successful ToolResult whose
    content round-trips as WebSearchResult."""
    from server.engine_rebuild.providers import gemini_grounding  # noqa: F401
    from server.engine_rebuild.tools import web_search

    ctx = _ctx("gemini-3-flash-preview")
    response = _mock_response(200, json_body=_minimal_chunk_payload())

    # Confirm registration occurred at import time.
    assert "gemini" in web_search._PROVIDER_HANDLERS

    tool = web_search.WebSearchTool()
    with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=False), \
         patch.object(gemini_grounding,
                      "_http_client_factory",
                      return_value=_StubClient(response)):
        result = tool.execute({"query": "q"}, ctx)

    assert isinstance(result, ToolResult)
    assert result.is_error is False
    parsed = WebSearchResult.from_json(result.content)
    assert parsed.provider == "gemini"
    assert parsed.model_id == "gemini-3-flash-preview"


def test_capability_matrix_covers_known_grounding_models() -> None:
    """Spot-check that the Gemini models whose rows offer native search
    resolve as supported. argonrow fold 3: the gate is the resolved
    ``native_search`` axis (the same one that offers the web-search tool),
    no longer a prefix table."""
    from server.engine_rebuild.providers import gemini_grounding

    capable = [
        "gemini-4-argon",
        "gemini-3.5-flash",
        "gemini-3.1-pro-preview",
        "gemini-3-flash-preview",
        "gemini-2.5-pro",
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash",
    ]
    for model_id in capable:
        assert gemini_grounding._supports_grounding(model_id), (
            f"expected {model_id!r} to be grounding-capable"
        )

    # newmodels: a Google id with no row of its own (the image-preview ids,
    # gemini-1.0-pro) is offered grounding by Google's ROUTE fact, so it is
    # no longer a negative; one Google refused grounding for (LEARNED) is. A
    # Claude id with its own native search is refused: it is not a Google model.
    _google_refused("gemini-1.0-pro")
    incapable = ["gemini-1.0-pro", "claude-opus-4-7", ""]
    for model_id in incapable:
        assert not gemini_grounding._supports_grounding(model_id), (
            f"expected {model_id!r} to NOT be grounding-capable"
        )


# ---------------------------------------------------------------------------
# Internal stubs
# ---------------------------------------------------------------------------


class _StubClient:
    """Stand-in for httpx.Client suitable for context-manager usage.

    The handler is expected to call ``with self._http_client_factory()
    as client: client.post(...)``. The stub records the call and yields
    a pre-configured response, or raises a configured exception.
    """

    def __init__(
        self,
        response: httpx.Response | None,
        raise_on_post: Exception | None = None,
    ) -> None:
        self._response = response
        self._raise = raise_on_post
        self.last_url: str | None = None
        self.last_headers: dict | None = None
        self.last_json: dict | None = None

    def __enter__(self) -> "_StubClient":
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
        self.last_url = url
        self.last_headers = headers
        self.last_json = json
        if self._raise is not None:
            raise self._raise
        assert self._response is not None
        return self._response


def test_request_body_carries_google_search_tool() -> None:
    """The handler MUST send tools=[{'google_search': {}}] per live docs."""
    from server.engine_rebuild.providers import gemini_grounding

    ctx = _ctx("gemini-3-flash-preview")
    stub = _StubClient(_mock_response(200, json_body=_minimal_chunk_payload()))

    with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=False), \
         patch.object(gemini_grounding,
                      "_http_client_factory",
                      return_value=stub):
        gemini_grounding.gemini_grounding_handler("hello world", ctx)

    assert stub.last_json is not None
    assert "tools" in stub.last_json
    assert {"google_search": {}} in stub.last_json["tools"]
    # The user prompt threads through contents[0].parts[0].text verbatim.
    contents = stub.last_json["contents"]
    assert contents[0]["parts"][0]["text"] == "hello world"


def test_request_url_targets_correct_model_endpoint() -> None:
    """Endpoint URL embeds the model_id from agent_id verbatim."""
    from server.engine_rebuild.providers import gemini_grounding

    ctx = _ctx("gemini-2.5-flash")
    stub = _StubClient(_mock_response(200, json_body=_minimal_chunk_payload()))

    with patch.dict("os.environ", {"GEMINI_API_KEY": "k"}, clear=False), \
         patch.object(gemini_grounding,
                      "_http_client_factory",
                      return_value=stub):
        gemini_grounding.gemini_grounding_handler("q", ctx)

    assert stub.last_url is not None
    assert stub.last_url.endswith("/v1beta/models/gemini-2.5-flash:generateContent")
    assert stub.last_url.startswith("https://generativelanguage.googleapis.com/")


def test_api_key_passed_in_header() -> None:
    """The API key MUST be sent via the x-goog-api-key header per live docs."""
    from server.engine_rebuild.providers import gemini_grounding

    ctx = _ctx("gemini-3-flash-preview")
    stub = _StubClient(_mock_response(200, json_body=_minimal_chunk_payload()))

    with patch.dict("os.environ", {"GEMINI_API_KEY": "secret-token"},
                    clear=False), \
         patch.object(gemini_grounding,
                      "_http_client_factory",
                      return_value=stub):
        gemini_grounding.gemini_grounding_handler("q", ctx)

    assert stub.last_headers is not None
    assert stub.last_headers.get("x-goog-api-key") == "secret-token"


# ---------------------------------------------------------------------------
# TestCredentialsThreading -- ctx-first credential resolution (Hotfix-3)
# ---------------------------------------------------------------------------


class TestCredentialsThreading:
    """Verify that ToolContext.api_key takes priority over environment variables.

    Each test constructs a ToolContext directly (not via the _ctx() fixture)
    so the api_key slot is exercised explicitly. HTTP interactions are mocked
    at the _http_client_factory seam, identical to the pattern used throughout
    the rest of this module.
    """

    def test_ctx_supplied_key_wins_over_env(self, monkeypatch) -> None:
        """When ctx.api_key is set, it overrides a simultaneously-set env var."""
        from server.engine_rebuild.providers import gemini_grounding
        from server.engine_rebuild.tool_base import ToolContext

        monkeypatch.setenv("GEMINI_API_KEY", "env-key")
        ctx = ToolContext(
            session_id="s",
            agent_id="gemini-3-flash-preview",
            working_dir=".",
            api_key="ctx-key",
        )
        stub = _StubClient(_mock_response(200, json_body=_full_payload()))

        with patch.object(
            gemini_grounding, "_http_client_factory", return_value=stub
        ):
            gemini_grounding.gemini_grounding_handler("query", ctx)

        assert stub.last_headers is not None
        assert stub.last_headers.get("x-goog-api-key") == "ctx-key"

    def test_ctx_none_falls_back_to_gemini_env(self, monkeypatch) -> None:
        """When ctx.api_key is None, the GEMINI_API_KEY env var is used."""
        from server.engine_rebuild.providers import gemini_grounding
        from server.engine_rebuild.tool_base import ToolContext

        monkeypatch.setenv("GEMINI_API_KEY", "env-gemini")
        ctx = ToolContext(
            session_id="s",
            agent_id="gemini-3-flash-preview",
            working_dir=".",
            api_key=None,
        )
        stub = _StubClient(_mock_response(200, json_body=_full_payload()))

        with patch.object(
            gemini_grounding, "_http_client_factory", return_value=stub
        ):
            gemini_grounding.gemini_grounding_handler("query", ctx)

        assert stub.last_headers is not None
        assert stub.last_headers.get("x-goog-api-key") == "env-gemini"

    def test_ctx_none_falls_back_to_google_env_when_gemini_unset(
        self, monkeypatch
    ) -> None:
        """GOOGLE_API_KEY is the secondary fallback when GEMINI_API_KEY is absent."""
        from server.engine_rebuild.providers import gemini_grounding
        from server.engine_rebuild.tool_base import ToolContext

        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        monkeypatch.setenv("GOOGLE_API_KEY", "env-google")
        ctx = ToolContext(
            session_id="s",
            agent_id="gemini-3-flash-preview",
            working_dir=".",
            api_key=None,
        )
        stub = _StubClient(_mock_response(200, json_body=_full_payload()))

        with patch.object(
            gemini_grounding, "_http_client_factory", return_value=stub
        ):
            gemini_grounding.gemini_grounding_handler("query", ctx)

        assert stub.last_headers is not None
        assert stub.last_headers.get("x-goog-api-key") == "env-google"

    def test_ctx_none_and_env_unset_raises_provider_error(
        self, monkeypatch
    ) -> None:
        """No credential anywhere raises WebSearchProviderError."""
        from server.engine_rebuild.providers import gemini_grounding
        from server.engine_rebuild.tool_base import ToolContext
        from server.engine_rebuild.tools.web_search import WebSearchProviderError

        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
        ctx = ToolContext(
            session_id="s",
            agent_id="gemini-3-flash-preview",
            working_dir=".",
            api_key=None,
        )

        with pytest.raises(WebSearchProviderError) as excinfo:
            gemini_grounding.gemini_grounding_handler("query", ctx)

        assert "Gemini API key not configured" in str(excinfo.value)

    def test_ctx_empty_string_treated_as_missing(self, monkeypatch) -> None:
        """An empty-string ctx.api_key falls through to the env var."""
        from server.engine_rebuild.providers import gemini_grounding
        from server.engine_rebuild.tool_base import ToolContext

        monkeypatch.setenv("GEMINI_API_KEY", "env-fallback")
        ctx = ToolContext(
            session_id="s",
            agent_id="gemini-3-flash-preview",
            working_dir=".",
            api_key="",
        )
        stub = _StubClient(_mock_response(200, json_body=_full_payload()))

        with patch.object(
            gemini_grounding, "_http_client_factory", return_value=stub
        ):
            gemini_grounding.gemini_grounding_handler("query", ctx)

        assert stub.last_headers is not None
        assert stub.last_headers.get("x-goog-api-key") == "env-fallback"


# ---------------------------------------------------------------------------
# TestModelRouting -- ctx.model takes priority over ctx.agent_id (Hotfix-4)
# ---------------------------------------------------------------------------


class TestModelRouting:
    """Verify that ToolContext.model is used for the Gemini endpoint URL when set.

    In production, ctx.agent_id is the HyperRelay-internal agent slug (e.g.
    "gemini-3-flash-vnvu") which does not match any Google API model name.
    ctx.model is threaded from config.model_config.model_id in the route
    layer and carries the actual API model name (e.g. "gemini-3-flash-preview").

    The fallback to ctx.agent_id is preserved for test scenarios where _ctx()
    builds a context with agent_id set to a valid model name and model=None.
    """

    def test_ctx_model_wins_over_agent_id(self, monkeypatch) -> None:
        """When ctx.model is set, the endpoint URL uses it, not ctx.agent_id.

        This is the production path: agent_id holds the internal slug
        (not a valid Google model name) while model holds the actual
        API model identifier resolved from the agent roster.
        """
        from server.engine_rebuild.providers import gemini_grounding
        from server.engine_rebuild.tool_base import ToolContext

        monkeypatch.setenv("GEMINI_API_KEY", "key")
        ctx = ToolContext(
            session_id="s",
            agent_id="gemini-3-flash-vnvu",
            working_dir=".",
            api_key="key",
            model="gemini-3-flash-preview",
        )
        stub = _StubClient(_mock_response(200, json_body=_full_payload()))

        with patch.object(
            gemini_grounding, "_http_client_factory", return_value=stub
        ):
            gemini_grounding.gemini_grounding_handler("query", ctx)

        assert stub.last_url is not None
        # The API model name must appear in the URL, NOT the internal slug.
        assert "/gemini-3-flash-preview:" in stub.last_url
        assert "gemini-3-flash-vnvu" not in stub.last_url

    def test_ctx_model_none_falls_back_to_agent_id(self, monkeypatch) -> None:
        """When ctx.model is None, agent_id is used for the endpoint URL.

        This preserves backward compatibility with test helpers that set
        agent_id to a valid API model name and leave model unset.
        """
        from server.engine_rebuild.providers import gemini_grounding
        from server.engine_rebuild.tool_base import ToolContext

        monkeypatch.setenv("GEMINI_API_KEY", "key")
        ctx = ToolContext(
            session_id="s",
            agent_id="gemini-3-flash-preview",
            working_dir=".",
            api_key="key",
            model=None,
        )
        stub = _StubClient(_mock_response(200, json_body=_full_payload()))

        with patch.object(
            gemini_grounding, "_http_client_factory", return_value=stub
        ):
            gemini_grounding.gemini_grounding_handler("query", ctx)

        assert stub.last_url is not None
        assert "/gemini-3-flash-preview:" in stub.last_url


# ---------------------------------------------------------------------------
# TestVertexRouting -- dual-endpoint routing by detect_provider (ADR-026)
# ---------------------------------------------------------------------------


class TestVertexRouting:
    """Verify the handler routes Vertex-pathed Gemini agents to the Agent
    Platform endpoint while leaving the dev-API (GOOGLE) route unchanged.

    A Vertex agent carries a ``publishers/google/models/<bare>`` model id.
    ``detect_provider`` classifies the ORIGINAL id as ``Provider.VERTEX``
    (endpoint selection) while the BARE id (prefix stripped) drives the
    capability gate + request body. The bug this closes: the handler used
    the raw id for both, so (a) the grounding-prefix match failed against
    ``publishers/...`` and (b) the dev-API host was hardwired.
    """

    def _vertex_ctx(self, model: str = "publishers/google/models/gemini-3.5-flash"):
        from server.engine_rebuild.tool_base import ToolContext

        return ToolContext(
            session_id="s",
            agent_id="gemini-3-flash-vnvu",
            working_dir=".",
            api_key="vertex-key",
            model=model,
        )

    # -- Endpoint + body routing -------------------------------------------

    def test_vertex_model_routes_to_aiplatform_endpoint(self) -> None:
        """A Vertex-prefixed model id targets aiplatform with the bare id."""
        from server.engine_rebuild.providers import gemini_grounding

        ctx = self._vertex_ctx()
        stub = _StubClient(_mock_response(200, json_body=_full_payload()))

        with patch.object(
            gemini_grounding, "_http_client_factory", return_value=stub
        ):
            gemini_grounding.gemini_grounding_handler("q", ctx)

        assert stub.last_url == (
            "https://aiplatform.googleapis.com/v1/"
            "publishers/google/models/gemini-3.5-flash:generateContent"
        )

    def test_vertex_body_carries_role_and_camelcase_tool(self) -> None:
        """Vertex body REQUIRES role:'user' and camelCase googleSearch."""
        from server.engine_rebuild.providers import gemini_grounding

        ctx = self._vertex_ctx()
        stub = _StubClient(_mock_response(200, json_body=_full_payload()))

        with patch.object(
            gemini_grounding, "_http_client_factory", return_value=stub
        ):
            gemini_grounding.gemini_grounding_handler("hello vertex", ctx)

        assert stub.last_json is not None
        contents = stub.last_json["contents"]
        assert contents[0]["role"] == "user"
        assert contents[0]["parts"][0]["text"] == "hello vertex"
        # camelCase tool key -- the dev-API snake_case key must NOT appear.
        assert {"googleSearch": {}} in stub.last_json["tools"]
        assert {"google_search": {}} not in stub.last_json["tools"]

    def test_vertex_auth_uses_x_goog_api_key(self) -> None:
        """Vertex express auth mirrors vertex_stream: x-goog-api-key header."""
        from server.engine_rebuild.providers import gemini_grounding

        ctx = self._vertex_ctx()
        stub = _StubClient(_mock_response(200, json_body=_full_payload()))

        with patch.object(
            gemini_grounding, "_http_client_factory", return_value=stub
        ):
            gemini_grounding.gemini_grounding_handler("q", ctx)

        assert stub.last_headers is not None
        assert stub.last_headers.get("x-goog-api-key") == "vertex-key"

    def test_vertex_response_parses_grounding_metadata(self) -> None:
        """The shared groundingMetadata parse applies on the Vertex route."""
        from server.engine_rebuild.providers import gemini_grounding

        ctx = self._vertex_ctx()
        stub = _StubClient(_mock_response(200, json_body=_full_payload()))

        with patch.object(
            gemini_grounding, "_http_client_factory", return_value=stub
        ):
            result = gemini_grounding.gemini_grounding_handler("q", ctx)

        assert result.provider == "gemini"
        # model_id is the BARE id, not the publishers/... prefix.
        assert result.model_id == "gemini-3.5-flash"
        assert len(result.sources) == 3
        assert result.answer == "HyperRelay is a multi-provider IDE."

    def test_vertex_unsupported_bare_model_raises(self) -> None:
        """An honest-negative bare family still fails after the strip, and the
        error names the ORIGINAL id the operator configured."""
        from server.engine_rebuild.providers import gemini_grounding
        from server.engine_rebuild.tools.web_search import WebSearchProviderError

        _google_refused("gemini-1.0-pro")
        ctx = self._vertex_ctx(model="publishers/google/models/gemini-1.0-pro")

        with pytest.raises(WebSearchProviderError) as excinfo:
            gemini_grounding.gemini_grounding_handler("q", ctx)

        assert "gemini-1.0-pro" in str(excinfo.value)

    # -- GOOGLE-route regression -------------------------------------------

    def test_google_model_route_unchanged(self) -> None:
        """A bare dev-API model id keeps the generativelanguage host + body."""
        from server.engine_rebuild.providers import gemini_grounding
        from server.engine_rebuild.tool_base import ToolContext

        ctx = ToolContext(
            session_id="s",
            agent_id="gemini-3-flash-vnvu",
            working_dir=".",
            api_key="dev-key",
            model="gemini-3-flash",
        )
        stub = _StubClient(_mock_response(200, json_body=_full_payload()))

        with patch.object(
            gemini_grounding, "_http_client_factory", return_value=stub
        ):
            gemini_grounding.gemini_grounding_handler("q", ctx)

        assert stub.last_url == (
            "https://generativelanguage.googleapis.com/"
            "v1beta/models/gemini-3-flash:generateContent"
        )
        assert stub.last_json is not None
        # Dev-API body: snake_case tool key, NO role field.
        assert {"google_search": {}} in stub.last_json["tools"]
        assert {"googleSearch": {}} not in stub.last_json["tools"]
        assert "role" not in stub.last_json["contents"][0]

    # -- Capability-gate strip (the load-bearing fix) ----------------------

    def test_supports_grounding_requires_bare_id(self) -> None:
        """argonrow fold 3: the gate reads the resolved profile, which
        resolves a Vertex path as its model, so the raw and the bare id now
        AGREE (the original prefix bug cannot recur). Honest negatives stay
        negative after the strip."""
        from server.engine_rebuild.providers import gemini_grounding as gg

        raw = "publishers/google/models/gemini-3.5-flash"
        assert gg._supports_grounding(raw) is True
        assert gg._supports_grounding(gg._bare_model_id(raw)) is True
        # Honest negative: an unsupported family is still rejected post-strip.
        _google_refused("gemini-1.0-pro")
        raw_old = "publishers/google/models/gemini-1.0-pro"
        assert gg._supports_grounding(gg._bare_model_id(raw_old)) is False

    def test_bare_model_id_passthrough_for_dev_api(self) -> None:
        """A dev-API id (no prefix) passes through unchanged -- regression-safe."""
        from server.engine_rebuild.providers import gemini_grounding as gg

        assert gg._bare_model_id("gemini-3-flash") == "gemini-3-flash"
        assert (
            gg._bare_model_id("publishers/google/models/gemini-2.5-flash")
            == "gemini-2.5-flash"
        )
