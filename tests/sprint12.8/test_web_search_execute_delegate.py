import server.engine_rebuild.tools.delegate_search as ds_mod
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools.web_search import WebSearchTool, WebSearchProviderError
from server.engine_rebuild.tools.web_search_result import WebSearchResult, WebSearchSource
import server.engine_rebuild.tools.web_search as ws


def _ctx(model, delegate_model=None, delegate_key=None):
    return ToolContext(session_id="s", agent_id="a", working_dir="/tmp",
                       model=model, api_key="k",
                       web_search_delegate_model=delegate_model,
                       web_search_delegate_api_key=delegate_key)


def _result():
    return WebSearchResult("q", "answer", [WebSearchSource("http://x", "X", "s")],
                           "anthropic", "claude-opus-4-8")


def test_incapable_with_delegate_invokes_delegate_search(monkeypatch):
    seen = {}
    def fake_delegate_search(query, ctx_prime):
        seen["model"] = ctx_prime.model
        seen["key"] = ctx_prime.api_key
        return _result()
    monkeypatch.setattr(ds_mod, "delegate_search", fake_delegate_search)
    ctx = _ctx("deepseek-chat", delegate_model="claude-opus-4-8", delegate_key="sk-d")
    out = WebSearchTool().execute({"query": "q"}, ctx)
    assert out.is_error is False
    # ctx' carried the DELEGATE identity, not the incapable model's
    assert seen == {"model": "claude-opus-4-8", "key": "sk-d"}


def test_incapable_without_delegate_keeps_not_implemented():
    ctx = _ctx("deepseek-chat")  # no delegate fields
    out = WebSearchTool().execute({"query": "q"}, ctx)
    assert out.is_error is True
    # websearch (2026-11-14): the one line naming the model and the setting.
    assert "deepseek-chat" in out.content
    assert "Web search delegate" in out.content


def test_capable_model_unaffected(monkeypatch):
    # capable model: native handler found first; delegate branch never reached
    monkeypatch.setitem(ws._PROVIDER_HANDLERS, "anthropic", lambda q, c: _result())
    ctx = _ctx("claude-opus-4-8", delegate_model="should-be-ignored", delegate_key="x")
    out = WebSearchTool().execute({"query": "q"}, ctx)
    assert out.is_error is False


def test_delegate_failure_surfaces_clean_error(monkeypatch):
    def boom(query, ctx_prime):
        raise WebSearchProviderError("search unavailable via Researcher (rate limit)")
    monkeypatch.setattr(ds_mod, "delegate_search", boom)
    ctx = _ctx("deepseek-chat", delegate_model="claude-opus-4-8", delegate_key="sk-d")
    out = WebSearchTool().execute({"query": "q"}, ctx)
    assert out.is_error is True
    assert "search unavailable via Researcher" in out.content


def test_delegate_unexpected_exception_is_sanitized(monkeypatch):
    def boom(query, ctx_prime):
        raise RuntimeError("secret-internal-leak")
    monkeypatch.setattr(ds_mod, "delegate_search", boom)
    ctx = _ctx("deepseek-chat", delegate_model="claude-opus-4-8", delegate_key="sk-d")
    out = WebSearchTool().execute({"query": "q"}, ctx)
    assert out.is_error is True
    assert "secret-internal-leak" not in out.content  # anti-pattern #4 hygiene
