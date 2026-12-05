"""Sprint 12.7 S2.5 -- claude_code web-search descriptor gate (Tier A behavioral).

REGRESSION TRIPWIRE for the S2.5 FAKE-CONTROL fix in
``server/engine_rebuild/agent_capabilities.get_agent_capabilities``.

The bug: a claude_code agent's ``model`` is a Claude id/alias, so
``detect_provider`` returns ANTHROPIC and native web search resolves TRUE
(historically via ``_resolve_web_search``, deleted at B3.5-iii -- now the
capability layer's ``native_search`` axis / ``get_model_config``),
which the descriptor surfaced unconditionally -- rendering a web-search toggle
that controls nothing (claude_code search is Claude-Code-SDK-managed; HyperRelay's
native web_search handler never touches the SDK dispatch path). The fix keys the
gate on the RAW agent record ``provider`` field (NOT detect_provider, which
reports ANTHROPIC for a Claude model and would miss claude_code entirely).

THE FIX assertion: claude_code agent -> both web-search axes False.
THE NO-REGRESSION assertion: a real Anthropic agent still surfaces web-search.
"""
import pytest

from server.engine_rebuild.agent_capabilities import get_agent_capabilities


class _FakeAgentManager:
    def __init__(self, agents): self._a = {a["id"]: a for a in agents}
    def get_agent(self, aid): return self._a.get(aid)


def _agent(model, *, aid="a", provider=None):
    r = {"id": aid, "model": model}
    if provider is not None: r["provider"] = provider
    return r


@pytest.mark.parametrize("model", ["claude-opus-4-8", "opus"])
def test_claude_code_gated_out_of_web_search_both_axes(model):
    # THE FIX: a claude_code agent (Claude model -> detect_provider==ANTHROPIC)
    # MUST surface BOTH web-search axes as False because the toggle would control
    # an SDK-managed path. The gate keys on record provider=="claude_code", NOT
    # detect_provider(model) -- which is the whole point (it returns ANTHROPIC here).
    mgr = _FakeAgentManager([_agent(model, aid="cc", provider="claude_code")])
    cap = get_agent_capabilities("cc", mgr)
    assert cap["supports_web_search"] is False, (
        "claude_code MUST gate out of supports_web_search (SDK-managed search = fake toggle).")
    assert cap["supports_web_search_max_uses"] is False, (
        "claude_code MUST gate out of supports_web_search_max_uses (SDK-managed search = fake toggle).")


def test_anthropic_agent_keeps_web_search():
    # NO-REGRESSION: the gate-out touches ONLY claude_code. A real Anthropic agent
    # on the same Claude model still surfaces native web-search (handled by
    # HyperRelay's web_search handler), so the descriptor MUST stay True.
    mgr = _FakeAgentManager([_agent("claude-opus-4-8", aid="an", provider="anthropic")])
    cap = get_agent_capabilities("an", mgr)
    assert cap["supports_web_search"] is True, (
        "the claude_code gate MUST NOT regress a real Anthropic agent's web-search descriptor.")
