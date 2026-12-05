"""Epic B Slice B5-iii-a -- per-(chat, agent) in-chat model dropdown.

Oracle = the B5-iii-a FIRE dispatch (2026-07-11) + spec Sec 8 (LOCKED Option 2:
durable default_model + per-(chat, agent) active model) + the plan Task 4.2 body
and its DESIGN-REFRESH ADDENDUM R5 (persistence) -- ADR-022: the intent, never
the code under test.

Two families:
  1. BACKEND (behavioral, zero live network): the refresh-capabilities response
     ADDITIVELY carries the discovered model list -- the dropdown's population
     source. Existing consumers (refreshed / fetched_at / absent_model_ids) are
     delta-zero.
  2. FRONTEND (source-introspection): the per-(chat, agent) override map, its
     nested keying (a flat per-chat key would leak one agent's choice onto a
     handoff target -- spec Sec 8 Helper pin), the >1-model visibility gate,
     populate-on-open, the payload injection keyed on the TURN's agent_id
     (= handoff-correct), reload persistence, and default_model left untouched.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from unittest.mock import MagicMock


# ===========================================================================
# FAMILY 1 -- backend: refresh-capabilities ADDITIVELY returns `models`
# (fake handler; zero live network -- mirrors test_b4_ii_writer_routes harness)
# ===========================================================================

def _mock_handler(body):
    body_bytes = json.dumps(body).encode("utf-8")
    h = MagicMock()
    h.rfile.read = MagicMock(return_value=body_bytes)
    h.headers.get = MagicMock(return_value=str(len(body_bytes)))
    h._status = []
    h.send_response = lambda status: h._status.append(status)
    return h


def _resp(h):
    written = h.wfile.write.call_args_list[-1][0][0]
    return json.loads(written.decode("utf-8"))


def _async(value):
    async def _fn(*a, **k):
        return value
    return _fn


def _DM(model_id, display_name="", axes=None):
    from server.engine_rebuild.capabilities.adapters import DiscoveredModel
    return DiscoveredModel(model_id, display_name, axes or {})


class _FakeAM:
    def __init__(self, agents, by_id):
        self._agents, self._by_id = agents, by_id

    def get_agent(self, agent_id):
        return self._by_id.get(agent_id)

    def list_agents(self, redact_keys=True, include_disabled=False):
        return list(self._agents)


def _refresh(target, roster, adapters, tmp_path, monkeypatch):
    import server.routes.agent_key_detect as akd
    from server.routes.shared_state import state
    am = _FakeAM(roster, {target["id"]: target})
    monkeypatch.setattr(state, "get_agent_manager", lambda relay_dir=None: am)
    monkeypatch.setattr(akd, "ADAPTERS", adapters)
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))
    h = _mock_handler({"agent_id": target["id"]})
    akd.handle_post(h, "/api/agents/refresh-capabilities")
    return _resp(h)


def test_refresh_returns_discovered_model_list(tmp_path, monkeypatch):
    """The dropdown's population source: refresh-capabilities now carries
    `models: [{model_id, display_name}]` from the SAME discovery it already ran."""
    target = {"id": "a1", "provider": "anthropic", "model": "claude-live",
              "api_key": "sk-ant-REAL", "base_url": "https://api.anthropic.com/v1"}
    roster = [target]
    adapters = {"anthropic": _async([_DM("claude-live", "Claude Live", {}),
                                     _DM("claude-old", "Claude Old", {})])}
    resp = _refresh(target, roster, adapters, tmp_path, monkeypatch)
    assert resp["models"] == [
        {"model_id": "claude-live", "display_name": "Claude Live"},
        {"model_id": "claude-old", "display_name": "Claude Old"},
    ]
    # ADDITIVE -- the existing consumer fields are untouched (delta-zero).
    assert resp["refreshed"] == 2
    assert isinstance(resp["fetched_at"], str) and resp["fetched_at"]
    assert resp["absent_model_ids"] == []
    # key hygiene preserved
    assert "sk-ant-REAL" not in json.dumps(resp)


def test_refresh_models_display_name_is_sanitized(tmp_path, monkeypatch):
    """The provider-controlled display_name reaches the UI -- it must pass the
    SAME single sanitizer detect-key uses (no control chars, no markup)."""
    target = {"id": "a1", "provider": "anthropic", "model": "claude-live",
              "api_key": "***", "base_url": "https://api.anthropic.com/v1"}
    adapters = {"anthropic": _async([_DM("claude-x", "Claude\nX <b>evil</b>", {})])}
    resp = _refresh(target, [target], adapters, tmp_path, monkeypatch)
    dn = resp["models"][0]["display_name"]
    assert "\n" not in dn and "<" not in dn and ">" not in dn


def test_refresh_additive_leaves_absent_signal_delta_zero(tmp_path, monkeypatch):
    """Adding `models` must not disturb the Sec-15 absence computation: a
    rostered same-provider model missing from the fresh discovery is still
    flagged absent, exactly as before."""
    target = {"id": "a1", "provider": "anthropic", "model": "claude-live",
              "api_key": "***", "base_url": "https://api.anthropic.com/v1"}
    roster = [
        target,
        {"id": "a2", "provider": "anthropic", "model": "claude-gone", "api_key": "***"},
    ]
    adapters = {"anthropic": _async([_DM("claude-live", "Claude Live", {})])}
    resp = _refresh(target, roster, adapters, tmp_path, monkeypatch)
    assert resp["absent_model_ids"] == ["claude-gone"]
    assert resp["models"] == [{"model_id": "claude-live", "display_name": "Claude Live"}]


def test_refresh_vertex_empty_still_carries_models_key(tmp_path, monkeypatch):
    """A Vertex refresh that returns [] (un-enumerable catalog) still exposes a
    `models` key (empty) so the client can populate/omit without a KeyError; the
    Sec-15 rule-2 no-absence contract is untouched."""
    vid = "publishers/google/models/gemini-3.5-flash"
    target = {"id": "v1", "provider": "google", "model": vid,
              "api_key": "AQ.key", "base_url": "https://aiplatform.googleapis.com/v1"}
    adapters = {"vertex": _async([])}
    resp = _refresh(target, [target], adapters, tmp_path, monkeypatch)
    assert resp["models"] == []
    assert resp["refreshed"] == 0
    assert resp["absent_model_ids"] == []


# ===========================================================================
# FAMILY 2 -- frontend source-introspection (the JS contract)
# ===========================================================================

_ROOT = Path(__file__).resolve().parents[2]


def _src(rel):
    return (_ROOT / rel).read_text(encoding="utf-8")


def test_agent_roster_owns_the_chat_model_dropdown():
    """chat-model-menu.js (extracted from agent-roster.js in modeldefaults-b)
    RENDERS/MOUNTS the in-chat model dropdown and writes the per-(chat, agent)
    map; the population source (refresh-capabilities) and the >1-model visibility
    gate live in js/services/model-pick-source.js."""
    menu = _src("js/components/chat-model-menu.js")
    mps = _src("js/services/model-pick-source.js")
    # chat-model-menu keeps render/mount + the per-(chat, agent) write
    assert "_chatActiveModels" in menu or "setChatActiveModel" in menu
    assert "_chatModelSelectorEl" in menu or "chat-model-selector" in menu
    # population source: the additive refresh-capabilities `models` list -> extracted
    assert "refresh-capabilities" in mps
    # visibility gate: shown only when the provider exposes >1 selectable model -> extracted
    assert re.search(r"length\s*>\s*1", mps), "missing the >1-model visibility gate"


def test_chat_model_override_is_per_chat_AGENT_keyed_not_flat():
    """The override is nested [chat][agent_id]. A lone per-chat key would leak
    one agent's selection onto a handoff target (spec Sec 8, Helper pin)."""
    src = _src("js/components/chat-model-menu.js")
    # the write passes BOTH the chat id and the agent id (a two-arg keying)
    m = re.search(r"setChatActiveModel\s*\(([^)]*)\)", src)
    assert m, "expected a setChatActiveModel(chat, agentId, modelId) write site"
    args = m.group(1)
    assert "," in args, "setChatActiveModel must be keyed by chat AND agent (>=2 args)"


def test_persistence_module_roundtrips_chat_active_models():
    """The per-(chat, agent) override store moved to js/services/chat-model-choice.js
    (backed by /api/chat-model-choice on the server, migrating the legacy
    hyperrelay_chat_active_models localStorage key once), while widget-state.js
    preserves the four exported/window seam names."""
    store = _src("js/services/chat-model-choice.js")
    shim = _src("js/services/widget-state.js")
    assert "_chatActiveModels" in store
    assert "/api/chat-model-choice" in store
    assert "hyperrelay_chat_active_models" in store  # one-time migration key
    assert "setChatActiveModel" in shim and "getChatActiveModel" in shim
    assert "loadChatActiveModels" in shim
    assert re.search(r"\[\s*chat\s*\]", store), "storage must be keyed by chat first"
    assert re.search(r"\[\s*agent", store), "storage must be keyed by agent second"


def test_stream_client_injects_model_override_keyed_on_turn_agent():
    """rebuild_stream_client.js resolves the override from the map keyed on the
    TURN's own agent_id (= the handed-off agent) and injects payload.model when
    set -- so an @handoff turn uses THAT agent's override, never the previous
    one. NOT the _stopPayload object. Since keypool-c2b (857302cd8) the
    lookup is `chatModelOverride` in rebuild_stream_keypool.js, which the
    client calls."""
    src = _src("js/services/rebuild_stream_client.js")
    helper = _src("js/services/rebuild_stream_keypool.js")
    lookup = helper[helper.index("export function chatModelOverride"):]
    lookup = lookup[:lookup.index("\n}\n")]
    assert "_chatActiveModels" in lookup
    # resolution keyed on the turn's chat AND its agent_id
    assert re.search(r"models\[o\.chat\]", lookup), "keyed by chat first"
    assert re.search(r"\[o\.agent_id\]", lookup), "keyed by the turn's agent second"
    assert "chatModelOverride(options)" in src
    # the override lands on the turn payload's `model` field
    assert re.search(r"payload\.model\s*=", src), "override must set payload.model"
    # the resolution must NOT be inside the _stopPayload stash (wrong object)
    stop_block = src[src.index("_stopPayload ="): src.index("_stopPayload =") + 200]
    assert "chatModelOverride" not in stop_block


def test_dropdown_never_writes_the_durable_default_model():
    """Settings owns default_model. The dropdown's change handler writes ONLY the
    per-(chat, agent) override map -- it never PATCHes the roster record / writes
    the durable `default_model` (grep the write sites: the dropdown is not one)."""
    src = _src("js/components/chat-model-menu.js")
    handler = _extract_fn(src, "_onChatModelSelected")
    assert handler, "expected the _onChatModelSelected change handler"
    assert "default_model" not in handler
    # it does not mutate the agent record on the server (no add/update POST)
    assert "/api/agents/active" not in handler
    assert "/api/agent" not in handler
    # it DOES write the per-(chat, agent) override
    assert "setChatActiveModel" in handler or "_chatActiveModels" in handler


def _extract_fn(src, name):
    """Return the body text of `function <name>(...) { ... }` (brace-matched)."""
    m = re.search(r"function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", src)
    if not m:
        return ""
    i = m.end() - 1
    depth, start = 0, i
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[start:j + 1]
    return src[start:]


def test_every_chat_mutation_reflects_the_model_dropdown():
    """M5 smoke defect (Helper-caught TWICE, 2026-07-12): the dropdown kept the
    PRIOR chat's override after a chat change. The first fix patched only
    switchChat and createNewChat still shipped the bug -- per-seam patching is
    the failure mode. The invariant is a CHOKE POINT: chat-list.js assigns
    currentChat ONLY through _setCurrentChat (which reflects), and the shell
    path's state-store setChat reflects too.

    Mutants: (a) add a bare `window.currentChat = currentChat;` outside the
    setter -> the exactly-one assertion fails; (b) delete the setter's reflect
    -> the reflect-inside-setter assertion fails; (c) drop the state.js
    reflect -> its assertion fails."""
    src = _src("js/components/chat-list.js")
    # exactly ONE direct mirror-write: the one inside _setCurrentChat.
    assert src.count("window.currentChat = currentChat;") == 1, (
        "chat-list.js must assign window.currentChat ONLY inside _setCurrentChat")
    setter = src.split("function _setCurrentChat(")[1].split("\n}")[0]
    assert "window._reflectChatModelForActiveAgent()" in setter, (
        "the choke-point setter must reflect the per-(chat,agent) dropdown")
    assert src.count("_setCurrentChat(") >= 7, (
        "the mutation sites must all route through the setter")
    state_src = _src("js/core/state.js")
    assert "window._reflectChatModelForActiveAgent()" in state_src, (
        "the shell-mode state-store setChat must reflect too")
