"""websearch (2026-11-14) -- web search on every model, asked like Claude Code.

Plan: docs/PLANS/ide-product/2026-11-14-websearch-web-search-on-every-model.md.
Every provider call is mocked (FREE ONLY): the Anthropic and Gemini HTTP seams
are replaced by scripted fakes, the Responses one-shot by a recorder, and the
A3 overseer by a pass-through so no reviewer model is consulted.

Sections:
  S1/S2  search support is DATA, every spelling of a Claude id finds its row
  S3     no silent gap: native, the delegate, or one line naming the setting
  S4     the mode matrix -- through the REAL dispatcher and the REAL tool
  S5     one retry on a timeout or a 5xx; the error names provider + seconds
  S6     the model card's web-search line
  query  blank / bad UTF-8 / huge / quotes / filters / repeats / parallel
"""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from server.engine_rebuild import mode_state
from server.engine_rebuild.agent_capabilities import (
    model_supports_web_search,
    preview_capabilities,
    web_search_status,
)
from server.engine_rebuild.capabilities import resolve
from server.engine_rebuild.mode_policy import (
    CANONICAL_MODES,
    Tier,
    approval_posture,
    availability_tiers,
    is_tool_available,
    tool_tier,
)
from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
from server.engine_rebuild.providers import anthropic_native_search as ans
from server.engine_rebuild.providers import gemini_grounding as gg
from server.engine_rebuild.stream_events import ToolUseBlock
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
from server.engine_rebuild.tools import web_search as ws
from server.engine_rebuild.tools.web_search_result import WebSearchResult, WebSearchSource


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------

_OK_ANTHROPIC = {
    "model": "claude-opus-5-5",
    "content": [{
        "type": "text", "text": "An answer.",
        "citations": [{"type": "web_search_result_location", "url": "https://a.example/x",
                       "title": "A", "cited_text": "excerpt"}],
    }],
}
_OK_GEMINI = {
    "candidates": [{
        "content": {"parts": [{"text": "A grounded answer."}]},
        "groundingMetadata": {"groundingChunks": [{"web": {"uri": "https://g.example/y",
                                                           "title": "G"}}]},
    }],
}


class _Resp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


class _Session:
    """A scripted httpx.Client stand-in. Each item in *script* is a _Resp or an
    exception instance raised from post()."""

    def __init__(self, script, calls):
        self._script = script
        self._calls = calls

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, url, **kw):
        self._calls.append({"url": url, **kw})
        item = self._script[min(len(self._calls) - 1, len(self._script) - 1)]
        if isinstance(item, BaseException):
            raise item
        return item


@pytest.fixture
def anthropic_http(monkeypatch):
    """Script the Anthropic transport; returns (set_script, calls)."""
    calls: list = []
    state = {"script": [_Resp(200, _OK_ANTHROPIC)]}
    monkeypatch.setattr(ans, "_open_http_session", lambda: _Session(state["script"], calls))
    monkeypatch.setattr(ws, "_retry_pause", lambda: None)

    def set_script(*items):
        state["script"] = list(items)

    return set_script, calls


@pytest.fixture
def gemini_http(monkeypatch):
    calls: list = []
    state = {"script": [_Resp(200, _OK_GEMINI)]}
    monkeypatch.setattr(gg, "_http_client_factory", lambda: _Session(state["script"], calls))
    monkeypatch.setattr(ws, "_retry_pause", lambda: None)

    def set_script(*items):
        state["script"] = list(items)

    return set_script, calls


@pytest.fixture(autouse=True)
def _no_network_and_clean_modes(monkeypatch):
    """No test here may reach a real provider or reviewer model."""
    mode_state._reset_for_tests()

    def _refuse(*_a, **_k):
        raise AssertionError("a real HTTP client was opened in a FREE-ONLY test")

    monkeypatch.setattr(httpx, "Client", _refuse)

    from server.engine_rebuild.confinement import a3_overseer

    class _Passthrough:
        def __init__(self, decision):
            self.decision = decision
            self.a3_verdict = self.a3_reason = None
            self.bypass_denied = False
            self.a3_recommendation = self.a3_recommendation_reason = ""
            self.a3_recommendation_reviewer = ""
            self.a3_consult_status = None
            self.a3_reviewer_unavailable = False
            self.substituted = False

    async def _review(_eset, _gated, decision, **_kw):
        return _Passthrough(decision)

    monkeypatch.setattr(a3_overseer, "review", _review)
    yield
    mode_state._reset_for_tests()


def _ctx(model, *, key="sk-fake-test", delegate=None, delegate_key="sk-fake-delegate",
         session="s1", **kw):
    return ToolContext(
        session_id=session, agent_id="agent-x", working_dir=".", model=model,
        api_key=key,
        web_search_delegate_model=delegate,
        web_search_delegate_api_key=delegate_key if delegate else None,
        **kw,
    )


def _run(model, query="latest python release", **kw):
    return ws.WebSearchTool().execute({"query": query}, _ctx(model, **kw))


def _envelope(provider="anthropic", model_id="claude-opus-5-5"):
    return WebSearchResult(query="q", answer="a", provider=provider, model_id=model_id,
                           sources=[WebSearchSource(url="https://d.example", title="D",
                                                    snippet="s")])


# ---------------------------------------------------------------------------
# S1 / S2 -- search support is data; every spelling of a Claude id
# ---------------------------------------------------------------------------

def test_old_name_list_is_gone():
    assert not hasattr(ans, "_CAPABLE_MODEL_TOKENS"), "search support is read from data"


@pytest.mark.parametrize("model", [
    "claude-opus-5-5", "claude-sonnet-5", "claude-fable-5-1", "claude-fable-5",
    "claude-opus-5", "claude-opus-4-8", "claude-haiku-4-5",
])
def test_claude5_and_fable_search_natively(anthropic_http, model):
    _, calls = anthropic_http
    result = _run(model)
    assert result.is_error is False, result.content
    assert len(calls) == 1
    assert calls[0]["json"]["model"] == model
    assert calls[0]["json"]["tools"][0]["type"].startswith("web_search")


@pytest.mark.parametrize("spelling,row_id", [
    ("claude-opus-5-5", "claude-opus-5-5"),
    ("opus", "opus"),                                     # the alias's own row
    ("claude-opus-5-5-20260601", "claude-opus-5-5"),      # dated snapshot
    ("publishers/anthropic/models/claude-opus-5-5", "claude-opus-5-5"),  # Vertex
    ("CLAUDE-OPUS-5-5", "claude-opus-5-5"),               # upper case
    ("  claude-opus-5-5  ", "claude-opus-5-5"),           # surrounding spaces
    ("claude-fable-5-1", "claude-fable-5-1"),
])
def test_claude_id_spellings_resolve_to_their_row(spelling, row_id):
    got = resolve(spelling, {})
    want = resolve(row_id, {})
    assert got.capability_family == "anthropic", spelling
    # Off the floor: the floor answers no tools and no search, so a spelling
    # that fell to it fails here even when its comparison row fell too.
    assert got.tool_calling is True, spelling
    if not spelling.strip().lower().startswith("publishers/"):
        assert got.native_search is True, spelling
    # The model's own axes (the search axes are per ROUTE: Vertex has no
    # Anthropic-search route -- test_vertex_claude_routes_vertex_...).
    for axis in ("thinking_supported", "thinking_levels", "max_output_tokens",
                 "tool_calling", "effort_supported", "vision"):
        assert getattr(got, axis) == getattr(want, axis), (spelling, axis)


def test_vertex_claude_routes_vertex_and_has_no_native_search():
    p = resolve("publishers/anthropic/models/claude-opus-5-5", {"provider": "vertex"})
    assert p.routing_provider == "vertex"
    assert p.capability_family == "anthropic"
    # No Anthropic-search route exists on Vertex here: the delegate or the line.
    assert p.native_search is False
    assert model_supports_web_search("publishers/anthropic/models/claude-opus-5-5",
                                     {"provider": "vertex"}) is False


def test_vertex_gemini_unchanged():
    p = resolve("publishers/google/models/gemini-3.5-flash", {"provider": "vertex"})
    assert p.routing_provider == "vertex" and p.capability_family == "google"
    assert p.native_search is True


def test_vertex_claude_uses_delegate_never_key_error(anthropic_http, monkeypatch):
    seen = {}

    def _delegate(query, dctx):
        seen["model"] = dctx.model
        return _envelope("gemini", "gemini-3.5-flash")

    from server.engine_rebuild.tools import delegate_search as ds
    monkeypatch.setattr(ds, "delegate_search", _delegate)
    _, calls = anthropic_http
    r = _run("publishers/anthropic/models/claude-opus-5-5", key="AQ.fake-vertex",
             delegate="gemini-3.5-flash", vertex_route=True)
    assert r.is_error is False, r.content
    assert seen["model"] == "gemini-3.5-flash"
    assert calls == [], "the Anthropic endpoint is never called with a Vertex key"


def test_vertex_claude_without_delegate_gets_the_line(anthropic_http):
    _, calls = anthropic_http
    r = _run("publishers/anthropic/models/claude-opus-5-5", key="AQ.fake", vertex_route=True)
    assert r.is_error is True
    assert "Web search delegate" in r.content
    assert "key" not in r.content.lower()
    assert calls == []


def test_new_manifest_row_read(anthropic_http, monkeypatch, tmp_path):
    """Search support follows the data: a brand-new Claude id with no row
    searches natively, assumed from the line it continues (newmodels N1/N2);
    once the provider has refused it (a LEARNED denial, N3) it falls to the
    line; a manifest row for it then wins over the denial."""
    from server.engine_rebuild.capabilities import learned
    from server.engine_rebuild.capabilities import manifest as manifest_mod
    from server.engine_rebuild.capabilities import resolver

    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(tmp_path))
    new_id = "claude-opus-9-1"
    _, calls = anthropic_http
    assert _run(new_id).is_error is False         # no row: assumed, native
    assert calls[-1]["json"]["model"] == new_id
    assert learned.record_denial("anthropic", new_id, {"native_search": False},
                                 str(tmp_path))
    sent = len(calls)
    assert _run(new_id).is_error is True          # refused once: not native
    assert len(calls) == sent
    base = resolver._cached_manifest()
    entries = dict(base.entries)
    entries[new_id] = dict(entries["claude-opus-5-5"])
    grown = manifest_mod.Manifest(entries=entries, version=base.version)
    monkeypatch.setattr(resolver, "_cached_manifest", lambda: grown)
    r = _run(new_id)
    assert r.is_error is False, r.content
    assert calls[-1]["json"]["model"] == new_id


def test_a_refused_claude_model_falls_to_delegate(anthropic_http, monkeypatch, tmp_path):
    # newmodels N3 (replaces the modelsense-floor pin "an unprofiled Claude id
    # is never sent to Anthropic search"): a row-less Claude id the provider
    # has refused search for is never sent to Anthropic search again
    from server.engine_rebuild.capabilities import learned
    from server.engine_rebuild.tools import delegate_search as ds
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(tmp_path))
    learned.record_denial("anthropic", "claude-opus-9-1", {"native_search": False},
                          str(tmp_path))
    monkeypatch.setattr(ds, "delegate_search", lambda q, c: _envelope("gemini", c.model))
    _, calls = anthropic_http
    r = _run("claude-opus-9-1", delegate="gemini-3.5-flash")
    assert r.is_error is False
    assert calls == [], "a refused Claude id is never sent to Anthropic search"


# ---------------------------------------------------------------------------
# S3 -- no silent gap
# ---------------------------------------------------------------------------

def _assert_line(result):
    assert result.is_error is True
    assert "Settings > Model providers > Web search delegate" in result.content
    assert "not yet implemented" not in result.content
    assert "Wave 3e" not in result.content


def test_no_model_id_gets_the_line():
    _assert_line(_run(None))
    _assert_line(_run(""))


@pytest.mark.parametrize("bad", [123, ["claude-opus-5-5"], {"m": 1}, 4.5])
def test_malformed_model_id_floor(bad):
    _assert_line(_run(bad))
    assert model_supports_web_search(bad, {}) is False


def test_huge_model_id(anthropic_http, monkeypatch):
    count = {"n": 0}
    real = ws.resolve

    def _counting(*a, **k):
        count["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(ws, "resolve", _counting)
    # newmodels N2: a row-less Claude id takes the Anthropic route's search
    r = _run("claude-" + "x" * 2048)
    assert r.is_error is False, r.content
    assert count["n"] == 1, "the id is resolved once per call"
    _assert_line(_run("mystery-" + "x" * 2048))      # no route: the line


@pytest.mark.parametrize("model", ["mystery-model-9", "deepseek-chat", "llama-4-local"])
def test_unknown_provider_search_fallback(model, monkeypatch):
    _assert_line(_run(model))
    from server.engine_rebuild.tools import delegate_search as ds
    monkeypatch.setattr(ds, "delegate_search", lambda q, c: _envelope("gemini", c.model))
    r = _run(model, delegate="gemini-3.5-flash")
    assert r.is_error is False
    assert json.loads(r.content)["provider"] == "gemini"


def test_resolve_failure_still_offers_search(monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("manifest unreadable")

    import server.engine_rebuild.agent_capabilities as ac
    monkeypatch.setattr(ac, "resolve", _boom)
    monkeypatch.setattr(ws, "resolve", _boom)
    assert model_supports_web_search("claude-opus-5-5", {}) is False   # never a crash
    _assert_line(_run("claude-opus-5-5"))
    from server.engine_rebuild.tools import delegate_search as ds
    monkeypatch.setattr(ds, "delegate_search", lambda q, c: _envelope("gemini", c.model))
    assert _run("claude-opus-5-5", delegate="gemini-3.5-flash").is_error is False


def test_openai_seat_dispatched_search_uses_its_own_responses_search(monkeypatch):
    seen = {}

    def _responses(query, rctx):
        seen.update(model=rctx.model, key=rctx.api_key, query=query)
        return _envelope("openai", rctx.model)

    from server.engine_rebuild.tools import delegate_search as ds
    monkeypatch.setattr(ds, "responses_delegate_search", _responses)
    r = _run("gpt-5", key="sk-fake-openai")
    assert r.is_error is False, r.content
    assert seen == {"model": "gpt-5", "key": "sk-fake-openai", "query": "latest python release"}


def test_responses_seat_without_key_named_error(monkeypatch):
    from server.engine_rebuild.tools import delegate_search as ds

    def _never(*_a, **_k):
        raise AssertionError("no call without a key")

    monkeypatch.setattr(ds, "responses_delegate_search", _never)
    r = _run("grok-4", key=None)
    assert r.is_error is True
    assert "xai" in r.content.lower() and "key" in r.content.lower()


def test_claude_code_seat_keeps_its_own_search():
    rec = {"provider": "claude_code", "model": "claude-opus-5-5"}
    assert model_supports_web_search("claude-opus-5-5", rec) is False
    line = web_search_status("claude-opus-5-5", rec)
    assert "Claude Code" in line and "WebSearch" in line


def test_delegate_env_and_setting_same(anthropic_http, monkeypatch):
    """The delegate's key from the setting (ctx) or from the environment reaches the
    same delegate model through the same handler."""
    _, calls = anthropic_http
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-fake-env")
    r1 = _run("deepseek-chat", delegate="claude-opus-5-5", delegate_key="sk-fake-setting")
    r2 = _run("deepseek-chat", delegate="claude-opus-5-5", delegate_key=None)
    assert r1.is_error is False and r2.is_error is False
    assert [c["json"]["model"] for c in calls] == ["claude-opus-5-5", "claude-opus-5-5"]
    assert calls[0]["headers"]["x-api-key"] == "sk-fake-setting"
    assert calls[1]["headers"]["x-api-key"] == "sk-fake-env"


def test_handler_error_is_named_never_nothing_found(anthropic_http):
    set_script, _ = anthropic_http
    set_script(_Resp(400, {"error": {"message": "unknown tool type"}}))
    r = _run("claude-opus-5-5")
    assert r.is_error is True
    assert "Anthropic web search" in r.content


# ---------------------------------------------------------------------------
# S4 -- the mode matrix
# ---------------------------------------------------------------------------

_ASKING = ("code", "semi_auto", "plan", "web_chat", "chat")   # manual, accept-edits, ...
_QUIET = ("auto", "bypass", "heartbeat")


def test_web_search_has_the_search_tier():
    assert tool_tier("web_search") is Tier.NET_SEARCH


@pytest.mark.parametrize("mode", _ASKING)
def test_search_posture_asks_in_the_approval_modes(mode):
    assert approval_posture(mode, Tier.NET_SEARCH) == "card"


@pytest.mark.parametrize("mode", _QUIET)
def test_search_posture_quiet_in_auto_and_bypass(mode):
    assert approval_posture(mode, Tier.NET_SEARCH) == "auto"


@pytest.mark.parametrize("mode", ["bogus-mode", "AUTO-ish", "yolo"])
def test_search_unknown_mode_cards(mode):
    assert approval_posture(mode, Tier.NET_SEARCH) == "card"


@pytest.mark.parametrize("mode", [None, ""])
def test_search_no_mode_cards(mode):
    assert approval_posture(mode, Tier.NET_SEARCH) == "card"


def test_every_mode_is_classified_for_search():
    for mode in CANONICAL_MODES:
        assert approval_posture(mode, Tier.NET_SEARCH) in ("auto", "card")
    assert set(_ASKING) | set(_QUIET) | {"strict_chat"} == set(CANONICAL_MODES)


@pytest.mark.parametrize("mode", ["web_chat", "chat", "plan", "code", "semi_auto",
                                  "auto", "bypass", "heartbeat"])
def test_web_chat_keeps_search(mode):
    assert Tier.NET_SEARCH in availability_tiers(mode)
    assert is_tool_available("web_search", mode) is True


def test_strict_chat_still_has_no_search():
    assert is_tool_available("web_search", "strict_chat") is False


def _dispatch(mode, *, query="python release notes", session="s1", tu_id="tu1",
              allowed=frozenset(), registry=None, model="claude-opus-5-5"):
    mode_state.set_mode(session, mode)
    tool = ws.WebSearchTool()
    eng = PermissionEngine(SessionPermConfig(working_dir=".", yolo_mode=False,
                                             allowed_tool_ids=allowed))
    tu = ToolUseBlock(tool_use_id=tu_id, name="web_search", input={"query": query})
    reg = {"web_search": tool} if registry is None else registry
    return dispatch_tool_use(tu, _ctx(model, session=session), reg, eng)


@pytest.mark.parametrize("mode", ["auto", "bypass"])
def test_dispatch_search_runs_quietly_in_auto_and_bypass(anthropic_http, mode):
    _, calls = anthropic_http
    result, log = asyncio.run(_dispatch(mode))
    assert log.error_reason != "permission_ask_user"
    assert result.is_error is False, result.content
    assert len(calls) == 1


def test_dispatch_search_refused_in_strict_chat(anthropic_http):
    _, calls = anthropic_http
    result, log = asyncio.run(_dispatch("strict_chat"))
    assert log.error_reason == "mode_unavailable"
    assert calls == []


def test_search_turned_off_by_the_user_refuses_in_bypass(anthropic_http):
    """The user's off switch (the tool left out of the seat's tools) holds in bypass."""
    _, calls = anthropic_http
    result, log = asyncio.run(_dispatch("bypass", registry={}))
    assert result.is_error is True and log.error_reason == "registry_miss"
    assert calls == []


def test_same_query_twice_runs_twice(anthropic_http):
    _, calls = anthropic_http
    for i in range(2):
        r, _ = asyncio.run(_dispatch("auto", tu_id=f"tu{i}"))
        assert r.is_error is False
    assert len(calls) == 2


def test_two_parallel_searches(anthropic_http):
    _, calls = anthropic_http

    async def both():
        return await asyncio.gather(_dispatch("auto", tu_id="a", query="first"),
                                    _dispatch("auto", tu_id="b", query="second"))

    (r1, _), (r2, _) = asyncio.run(both())
    assert r1.is_error is False and r2.is_error is False
    assert sorted(c["json"]["messages"][0]["content"] for c in calls) == ["first", "second"]


# The card at dispatch (webfinish H1: permission_engine asks for the search tier).


@pytest.mark.parametrize("mode", _ASKING)
def test_dispatch_search_cards_in_the_approval_modes(anthropic_http, mode):
    _, calls = anthropic_http
    result, log = asyncio.run(_dispatch(mode))
    assert log.error_reason == "permission_ask_user"
    assert calls == [], "a carded search does not run before the answer"


def test_dispatch_search_unknown_mode_cards(anthropic_http):
    result, log = asyncio.run(_dispatch("bogus-mode"))
    assert log.error_reason == "permission_ask_user"


def test_search_mode_change_mid_reply(anthropic_http):
    _, calls = anthropic_http
    r1, _ = asyncio.run(_dispatch("auto", tu_id="a"))
    r2, log2 = asyncio.run(_dispatch("code", tu_id="b"))
    assert r1.is_error is False and len(calls) == 1
    assert log2.error_reason == "permission_ask_user"


def test_search_card_unanswered_waits(anthropic_http):
    _, calls = anthropic_http
    result, log = asyncio.run(_dispatch("code"))
    assert log.error_reason == "permission_ask_user" and calls == []


def test_search_card_text(anthropic_http):
    result, log = asyncio.run(_dispatch("code", query="rust 2.0 release date"))
    # The card's words ride the ASK_USER log entry to ApprovalRequestEvent.decision_reason.
    assert log.decision_reason == "Allow web search for: rust 2.0 release date?"
    assert log.decision_card_kind == "web_search"


def test_two_parallel_searches_each_card(anthropic_http):
    async def both():
        return await asyncio.gather(_dispatch("code", tu_id="a", query="one"),
                                    _dispatch("code", tu_id="b", query="two"))

    (_, l1), (_, l2) = asyncio.run(both())
    assert l1.error_reason == l2.error_reason == "permission_ask_user"


def test_no_rule_cards(anthropic_http):
    _, log = asyncio.run(_dispatch("code"))
    assert log.error_reason == "permission_ask_user"


def test_after_dont_ask_again_quiet(anthropic_http):
    """A saved allow for web search (the session allowlist) runs it quietly in the
    manual modes."""
    _, calls = anthropic_http
    for mode in _ASKING:
        r, log = asyncio.run(_dispatch(mode, allowed=frozenset({"web_search"})))
        assert log.error_reason != "permission_ask_user", mode
        assert r.is_error is False, (mode, r.content)
    assert len(calls) == len(_ASKING)


# ---------------------------------------------------------------------------
# S5 -- one retry, named error, the one timeout setting
# ---------------------------------------------------------------------------

def test_timeout_retry_then_named_error(anthropic_http, gemini_http, monkeypatch):
    monkeypatch.setattr(ws, "resolve_timeout", lambda key: 42)
    a_set, a_calls = anthropic_http
    a_set(httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow"), _Resp(200, _OK_ANTHROPIC))
    r = _run("claude-opus-5-5")
    assert r.is_error is True
    assert len(a_calls) == 2, "exactly one retry"
    assert "Anthropic" in r.content and "42 s" in r.content
    g_set, g_calls = gemini_http
    g_set(httpx.ReadTimeout("slow"), httpx.ReadTimeout("slow"), _Resp(200, _OK_GEMINI))
    r = _run("gemini-3.5-flash", key="fake-gemini")
    assert r.is_error is True
    assert len(g_calls) == 2
    assert "Gemini" in r.content and "42 s" in r.content


def test_timeout_error_text(anthropic_http, monkeypatch):
    monkeypatch.setattr(ws, "resolve_timeout", lambda key: 60)
    set_script, _ = anthropic_http
    set_script(httpx.ReadTimeout("x"))
    r = _run("claude-opus-5-5")
    assert r.content == ("Anthropic web search timed out after 60 s "
                         "(tried twice). Try again, or ask a narrower question.")


def test_timeout_then_ok(anthropic_http, gemini_http):
    a_set, a_calls = anthropic_http
    a_set(httpx.ReadTimeout("slow"), _Resp(200, _OK_ANTHROPIC))
    assert _run("claude-opus-5-5").is_error is False
    assert len(a_calls) == 2
    g_set, g_calls = gemini_http
    g_set(httpx.ReadTimeout("slow"), _Resp(200, _OK_GEMINI))
    assert _run("gemini-3.5-flash", key="fake-gemini").is_error is False
    assert len(g_calls) == 2


@pytest.mark.parametrize("status", [500, 502, 503, 529])
def test_5xx_retried_once(anthropic_http, gemini_http, status):
    a_set, a_calls = anthropic_http
    a_set(_Resp(status), _Resp(200, _OK_ANTHROPIC))
    assert _run("claude-opus-5-5").is_error is False
    assert len(a_calls) == 2
    g_set, g_calls = gemini_http
    g_set(_Resp(status), _Resp(status), _Resp(200, _OK_GEMINI))
    r = _run("gemini-3.5-flash", key="fake-gemini")
    assert r.is_error is True and len(g_calls) == 2
    assert "Gemini" in r.content and str(status) in r.content


def test_vertex_grounding_5xx_retried_once(gemini_http):
    g_set, g_calls = gemini_http
    g_set(_Resp(503, {"error": {"message": "busy"}}), _Resp(200, _OK_GEMINI))
    r = _run("publishers/google/models/gemini-3.5-flash", key="AQ.fake",
             vertex_route=True, vertex_project="proj-1")
    assert r.is_error is False, r.content
    assert len(g_calls) == 2


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429])
def test_4xx_not_retried(anthropic_http, status):
    set_script, calls = anthropic_http
    set_script(_Resp(status), _Resp(200, _OK_ANTHROPIC))
    assert _run("claude-opus-5-5").is_error is True
    assert len(calls) == 1


def test_anthropic_reads_the_web_search_read_setting(monkeypatch):
    seen = {}

    class _Client:
        def __init__(self, timeout=None, **_k):
            seen["timeout"] = timeout

    monkeypatch.setattr(ans.httpx, "Client", _Client)
    monkeypatch.setattr(ans, "resolve_timeout", lambda key: {"web_search_read": 77}[key])
    ans._open_http_session()
    assert seen["timeout"].read == 77


def test_stop_is_not_retried(anthropic_http):
    from server.engine_rebuild.tools.web_search import WebSearchProviderError
    set_script, calls = anthropic_http
    set_script(WebSearchProviderError("Stopped."), _Resp(200, _OK_ANTHROPIC))
    r = _run("claude-opus-5-5")
    assert r.is_error is True and len(calls) == 1


# ---------------------------------------------------------------------------
# Query handling
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("q", ["", "   ", "\n\t", None, 5])
def test_blank_query_refused(q):
    v = ws.WebSearchTool().validate({"query": q}, _ctx("claude-opus-5-5"))
    assert not _ok(v)


def test_query_bad_utf8(anthropic_http):
    _, calls = anthropic_http
    r = _run("claude-opus-5-5", query="caf\udce9 menu")
    assert r.is_error is False, r.content
    sent = calls[0]["json"]["messages"][0]["content"]
    sent.encode("utf-8")                      # sendable
    assert sent.startswith("caf") and sent.endswith(" menu")


def test_query_capped(anthropic_http):
    _, calls = anthropic_http
    tool = ws.WebSearchTool()
    v = tool.validate({"query": "x" * 10_240}, _ctx("claude-opus-5-5"))
    assert not _ok(v)
    assert "10240" in _msg(v) and str(ws.MAX_QUERY_CHARS) in _msg(v)
    assert _ok(tool.validate({"query": "x" * ws.MAX_QUERY_CHARS}, _ctx("claude-opus-5-5")))
    assert calls == []


def test_query_with_quotes_and_newlines(anthropic_http):
    _, calls = anthropic_http
    q = 'release "3.14" notes\n- *bold* `code` [link](x)'
    assert _run("claude-opus-5-5", query=q).is_error is False
    assert calls[0]["json"]["messages"] == [{"role": "user", "content": q}]


def _ok(v):
    return bool(v.result)


def _msg(v):
    return str(v.message or "")


def test_domain_filters_pass_through(anthropic_http, gemini_http):
    _, a_calls = anthropic_http
    tool = ws.WebSearchTool()
    params = {"query": "q", "allowed_domains": ["docs.python.org", "peps.python.org"]}
    assert _ok(tool.validate(params, _ctx("claude-opus-5-5")))
    assert tool.execute(params, _ctx("claude-opus-5-5")).is_error is False
    spec = a_calls[0]["json"]["tools"][0]
    assert spec["allowed_domains"] == ["docs.python.org", "peps.python.org"]
    assert "blocked_domains" not in spec
    tool.execute({"query": "q", "blocked_domains": ["spam.example"]}, _ctx("claude-opus-5-5"))
    assert a_calls[1]["json"]["tools"][0]["blocked_domains"] == ["spam.example"]
    # Gemini grounding takes no domain list: the search runs and says so.
    _, g_calls = gemini_http
    r = tool.execute(params, _ctx("gemini-3.5-flash", key="fake-gemini"))
    assert r.is_error is False
    body = json.loads(r.content)
    assert "domain" in body["note"].lower()
    assert "allowed_domains" not in json.dumps(g_calls[0]["json"])


@pytest.mark.parametrize("params", [
    {"query": "q", "allowed_domains": ["a.example"], "blocked_domains": ["b.example"]},
    {"query": "q", "allowed_domains": "a.example"},
    {"query": "q", "allowed_domains": [""]},
    {"query": "q", "blocked_domains": [5]},
    {"query": "q", "allowed_domains": ["d%d.example" % i for i in range(101)]},
])
def test_domain_filters_bad_shapes_refused(params):
    assert not _ok(ws.WebSearchTool().validate(params, _ctx("claude-opus-5-5")))


def test_domain_filters_in_schema():
    props = ws.WebSearchTool().input_schema()["properties"]
    assert props["allowed_domains"]["type"] == "array"
    assert props["blocked_domains"]["type"] == "array"


# ---------------------------------------------------------------------------
# S6 -- the model card's line
# ---------------------------------------------------------------------------

def test_card_reason_line_per_state():
    assert web_search_status("claude-opus-5-5", {}).startswith("web search: native")
    assert "bills" in web_search_status("claude-opus-5-5", {})
    assert web_search_status("gemini-3.5-flash", {}) == "web search: native"
    assert web_search_status("deepseek-chat", {}, delegate_label="Gemini Flash") == \
        "web search: through Gemini Flash"
    off = web_search_status("deepseek-chat", {})
    assert off.startswith("web search: off -- ")
    assert "Settings > Model providers > Web search delegate" in off
    no_tools = web_search_status("deepseek-reasoner", {})
    assert no_tools.startswith("web search: off -- ") and "tools" in no_tools
    vertex = web_search_status("publishers/anthropic/models/claude-opus-5-5",
                               {"provider": "vertex"})
    assert vertex.startswith("web search: off -- ") and "Vertex" in vertex
    # newmodels N1/N2: a row-less Claude id searches through its route
    assert web_search_status("claude-opus-9-1", {}).startswith("web search: native")
    unknown = web_search_status("mystery-model-9", {})
    assert unknown.startswith("web search: off -- ") and "no capability row" in unknown
    assert web_search_status(None, {}).startswith("web search: off -- ")


def test_descriptor_carries_the_line():
    caps = preview_capabilities("anthropic", "claude-opus-5-5")
    assert caps["web_search_status"] == web_search_status(
        "claude-opus-5-5", {"provider": "anthropic", "model": "claude-opus-5-5"})
