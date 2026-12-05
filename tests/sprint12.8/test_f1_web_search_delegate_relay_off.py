"""F1 capability tripwire -- delegated web search survives relay-off.

The web-search-delegate setting is GLOBAL (config.json `web_search.delegate_agent_id`,
ADR-026 single-source). Its credential lookup MUST resolve via the GLOBAL agent manager,
NOT the handoff-context manager (best-effort; None on relay-off / no-slug, by design for
[!slug] dispatch -- stream_persistence._resolve_handoff_context).

F1 (showstopper, 2026-06-13): the route reused the handoff manager for the delegate. With
relay OFF the handoff manager is None, so a web-INCAPABLE active model + a configured valid
delegate (a) crashed every send on the unguarded ``None.get_agent`` AND (b) -- once the
interim crash-guard a6e9e43 stopped the crash -- silently disabled delegated web search.

This tripwire asserts CAPABILITY, not just crash-absence: with the handoff manager forced
None (relay-off), an INCAPABLE active model + a configured valid delegate STILL resolves the
delegate (its model + key thread into the ToolContext), a CAPABLE active model needs no
delegate, the resolution rides the GLOBAL roster (not the handoff one), and the worst-case
all-missing path never raises.
"""
import json
import os

from server.routes import engine_rebuild_stream as ers
from server.routes.shared_state import state

CAPABLE_MODEL = "claude-opus-4-8"   # native web-search handler (Anthropic)
INCAPABLE_MODEL = "deepseek-chat"   # no API search -> needs a delegate


class _FakeManager:
    """Minimal agent-roster stand-in: maps slug -> record (mirrors AgentManager.get_agent)."""

    def __init__(self, records):
        self._records = records

    def get_agent(self, agent_id):
        return self._records.get(agent_id)


def _write_delegate_config(relay_dir, delegate_slug):
    with open(os.path.join(relay_dir, "config.json"), "w", encoding="utf-8") as fh:
        json.dump({"web_search": {"delegate_agent_id": delegate_slug}}, fh)


def _arm_global_manager(monkeypatch, tmp_path, manager):
    relay_dir = str(tmp_path)
    monkeypatch.setattr(state, "relay_dir", relay_dir, raising=False)
    monkeypatch.setattr(state, "get_agent_manager", lambda _rd=None: manager, raising=False)
    return relay_dir


def test_incapable_active_plus_delegate_resolves_when_relay_off(monkeypatch, tmp_path):
    """(a) relay-off (handoff manager None) + web-INCAPABLE active + valid global delegate
    -> the delegate RESOLVES; its model + key thread into the ToolContext. Web search
    SURVIVES relay-off because the delegate setting is global, not relay-gated."""
    manager = _FakeManager({
        "active": {"model": INCAPABLE_MODEL, "api_key": "sk-active"},
        "delegate": {"model": CAPABLE_MODEL, "api_key": "sk-delegate"},
    })
    _arm_global_manager(monkeypatch, tmp_path, manager)
    _write_delegate_config(str(tmp_path), "delegate")

    model, key = ers._resolve_web_search_delegate_ctx(
        None,            # handoff-context manager == None (relay-off)
        "active",
        INCAPABLE_MODEL,
    )
    assert model == CAPABLE_MODEL
    assert key == "sk-delegate"


def test_capable_active_needs_no_delegate_when_relay_off(monkeypatch, tmp_path):
    """(b) web-CAPABLE active model -> native path; delegate fields are (None, None) even
    with a delegate configured (incapable-only short-circuit, ADR-029 capable invariant)."""
    manager = _FakeManager({
        "active": {"model": CAPABLE_MODEL, "api_key": "sk-active"},
        "delegate": {"model": CAPABLE_MODEL, "api_key": "sk-delegate"},
    })
    _arm_global_manager(monkeypatch, tmp_path, manager)
    _write_delegate_config(str(tmp_path), "delegate")

    model, key = ers._resolve_web_search_delegate_ctx(None, "active", CAPABLE_MODEL)
    assert model is None
    assert key is None


def test_resolves_via_global_manager_not_handoff(monkeypatch, tmp_path):
    """F1 regression guard: the delegate resolves off the GLOBAL manager. A handoff manager
    that knows nothing (empty -- the present-but-useless analogue of the relay-off None) must
    NOT be the source. A future re-point to the handoff manager would make the delegate
    vanish on relay-off; this asserts it does not."""
    global_mgr = _FakeManager({
        "active": {"model": INCAPABLE_MODEL, "api_key": "sk-active"},
        "delegate": {"model": CAPABLE_MODEL, "api_key": "sk-delegate"},
    })
    _arm_global_manager(monkeypatch, tmp_path, global_mgr)
    _write_delegate_config(str(tmp_path), "delegate")

    model, key = ers._resolve_web_search_delegate_ctx(
        _FakeManager({}),    # handoff manager has NO agents -- must be ignored
        "active",
        INCAPABLE_MODEL,
    )
    assert model == CAPABLE_MODEL
    assert key == "sk-delegate"


def test_no_crash_when_global_accessor_missing(monkeypatch, tmp_path):
    """(c) global accessor unavailable AND handoff manager None -> no AttributeError; falls
    back to no-delegate (None, None). Crash-absence on the worst-case path."""
    relay_dir = str(tmp_path)
    monkeypatch.setattr(state, "relay_dir", relay_dir, raising=False)
    monkeypatch.setattr(state, "get_agent_manager", None, raising=False)
    _write_delegate_config(relay_dir, "delegate")

    model, key = ers._resolve_web_search_delegate_ctx(None, "active", INCAPABLE_MODEL)
    assert model is None
    assert key is None
