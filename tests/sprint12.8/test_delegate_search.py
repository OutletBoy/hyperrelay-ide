import pytest
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools.web_search_result import WebSearchResult, WebSearchSource
from server.engine_rebuild.tools import delegate_search as ds


def _ctx_prime(model):
    # ctx' = a delegate-bound ToolContext (delegate model + key)
    return ToolContext(session_id="s", agent_id="a", working_dir="/tmp",
                       model=model, api_key="delegate-key")


def _fake_result(provider):
    return WebSearchResult(query="q", answer="a",
                           sources=[WebSearchSource("http://x", "X", "snip")],
                           provider=provider, model_id="m")


def test_anthropic_delegate_reuses_native_handler(monkeypatch):
    calls = {}
    def fake_anthropic(query, ctx):
        calls["query"], calls["model"], calls["key"] = query, ctx.model, ctx.api_key
        return _fake_result("anthropic")
    monkeypatch.setitem(ds._PROVIDER_HANDLERS, "anthropic", fake_anthropic)
    out = ds.delegate_search("weather today", _ctx_prime("claude-opus-4-8"))
    assert out.provider == "anthropic"
    # ctx' carried the delegate identity verbatim into the reused handler
    assert calls == {"query": "weather today", "model": "claude-opus-4-8", "key": "delegate-key"}


def test_gemini_delegate_reuses_native_handler(monkeypatch):
    monkeypatch.setitem(ds._PROVIDER_HANDLERS, "gemini", lambda q, c: _fake_result("gemini"))
    out = ds.delegate_search("q", _ctx_prime("gemini-3-flash-preview"))
    assert out.provider == "gemini"


def test_vertex_gemini_delegate_routes_to_gemini_verbatim(monkeypatch):
    # Vertex prefix: registry key resolves to "gemini" (bared), but the handler
    # receives the VERBATIM model so it derives the Vertex route itself.
    seen = {}
    def fake_gemini(q, c):
        seen["model"] = c.model
        return _fake_result("gemini")
    monkeypatch.setitem(ds._PROVIDER_HANDLERS, "gemini", fake_gemini)
    out = ds.delegate_search("q", _ctx_prime("publishers/google/models/gemini-3-pro"))
    assert out.provider == "gemini"
    assert seen["model"] == "publishers/google/models/gemini-3-pro"   # VERBATIM


def test_unresolvable_delegate_raises(monkeypatch):
    # a provider with no dispatched handler AND not a Responses provider
    monkeypatch.setattr(ds, "_RESPONSES_PROVIDERS", frozenset())
    from server.engine_rebuild.tools.web_search import WebSearchProviderError
    with pytest.raises(WebSearchProviderError):
        ds.delegate_search("q", _ctx_prime("deepseek-chat"))


def test_xai_openai_delegate_refused_upstream_raises_cleanly(monkeypatch):
    # Slice B routes xAI/OpenAI delegates to the one-shot Responses search; a
    # refused key upstream is a clean WebSearchProviderError. (stopkill-b: this
    # test used to send the dummy key to the real api.x.ai / api.openai.com --
    # the no-network guard caught it; the upstream is a fake now.)
    import httpx
    from server.engine_rebuild.providers import responses_delegate_search as rds
    from server.engine_rebuild.tools.web_search import WebSearchProviderError
    hosts = []

    def refuse(request):
        hosts.append(request.url.host)
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    monkeypatch.setattr(rds, "_http_client_factory",
                        lambda: httpx.Client(transport=httpx.MockTransport(refuse)))
    for model in ("grok-4", "gpt-5.2"):
        with pytest.raises(WebSearchProviderError, match="HTTP 401"):
            ds.delegate_search("q", _ctx_prime(model))
    assert hosts == ["api.x.ai", "api.openai.com"]
