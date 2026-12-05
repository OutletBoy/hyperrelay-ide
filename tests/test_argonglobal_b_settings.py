"""argonglobal slice B -- the settings: a Google Cloud project on Vertex models.

Oracle (ADR-022): the plan, never the code under test --
docs/PLANS/rebuild-engine/2026-10-25-argonglobal-argon-on-vertex-in-the-global-region.md
(items 7-9, folds B1-B2, round 7 all of it, round 5 folds 2-3; later sections
win) and slice A's handback concern 5.

Server level only (no browser): the stop-gap is gone; a key change carries
the project rule; a saved key brings the project saved with it; the save-time
probe takes a saved key by its id; the model list verifies a Vertex key with
the project typed in the dialog. The browser walk is
tests/test_argonglobal_b_browser.py. No live model call is made anywhere in
this file: every Google answer is a recorded status.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from server.engine_rebuild import vertex_url

REPO = Path(__file__).resolve().parents[1]
ARGON = "gemini-4-argon"
ARGON_VERTEX = "publishers/google/models/gemini-4-argon"
FLASH = "gemini-2.5-flash"


# ------------------------------------------------- item 6: the stop-gap is gone

def test_the_stop_gap_module_and_its_test_are_gone():
    assert importlib.util.find_spec("server.engine_rebuild.vertex_project_switch") is None
    assert not (REPO / "server" / "engine_rebuild" / "vertex_project_switch.py").exists()
    assert not (REPO / "tests" / "test_vertex_project_switch.py").exists()


def test_a_located_model_with_no_project_is_refused_even_with_the_old_switch_set(
        monkeypatch):
    # The old switch read this name from the environment (and .env); after
    # slice B nothing reads it, so the refusal is A's plain message.
    monkeypatch.setenv("HYPERRELAY_VERTEX_PROJECT", "stop-gap-proj")
    for spelling in (ARGON, ARGON_VERTEX):
        with pytest.raises(vertex_url.VertexRouteError) as caught:
            vertex_url.model_url(spelling)
        assert caught.value.code == "vertex_project_needed"
        assert "Google Cloud project" in caught.value.message
    # Control: the project given by the agent or the request still builds.
    assert "/projects/agent-proj/locations/global/" in vertex_url.model_url(
        ARGON, project="agent-proj")


def test_nothing_in_shipping_code_names_the_old_switch():
    hits = []
    for root in ("server", "js", "tools/cc-relay/lib"):
        for path in (REPO / root).rglob("*"):
            if path.suffix not in (".py", ".js") or not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if "vertex_project_switch" in text or "HYPERRELAY_VERTEX_PROJECT" in text:
                hits.append(str(path.relative_to(REPO)))
    assert hits == []


# --------------------------------------------- shared helpers (no live calls)

KEY_A = "AQ.Ab8RN6" + "a" * 40   # key-shaped strings, never real keys
KEY_B = "AQ.Ab8RN6" + "b" * 40
KEY_C = "AQ.Ab8RN6" + "c" * 40


def _mgr(tmp_path, agents=(), saved=()):
    """A real AgentManager over a temp roster: ``agents`` as given, ``saved``
    a list of (provider, name, raw) in the key list."""
    from server import api_key_store
    from server.agent_manager import AgentManager
    relay = tmp_path / "relay"
    relay.mkdir()
    roster = {"agents": [dict(a) for a in agents],
              "api_keys": [{"id": api_key_store.fingerprint(raw), "name": name,
                            "provider": provider, "api_key": raw,
                            "created_at": "2026-10-27T00:00:00+00:00", "last_check": None}
                           for provider, name, raw in saved]}
    (relay / "roster.json").write_text(json.dumps(roster), encoding="utf-8")
    return AgentManager(str(relay))


def _vertex(agent_id, raw, project=None, **extra):
    rec = {"id": agent_id, "name": agent_id.upper(), "provider": "vertex",
           "model": ARGON_VERTEX, "api_key": raw, "enabled": True, "parameters": {}}
    if project is not None:
        rec["vertex_project"] = project
    rec.update(extra)
    return rec


def _kid(raw):
    from server import api_key_store
    return api_key_store.fingerprint(raw)


# ------------------- round 7 fold 2: a key change on edit carries the project

def test_a_key_change_without_a_project_clears_the_old_one(tmp_path):
    from server import api_key_store as store
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "old-proj-1")],
               saved=[("vertex", "Work", KEY_B)])
    status, body = store.share_key(mgr, "v1", _kid(KEY_B))
    assert status == 200, body
    rec = mgr.get_agent("v1")
    assert rec["api_key"] == KEY_B and rec["vertex_project"] == ""


def test_a_key_change_with_a_project_stores_it_with_the_key(tmp_path):
    from server import api_key_store as store
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "old-proj-1")],
               saved=[("vertex", "Work", KEY_B)])
    status, body = store.share_key(mgr, "v1", _kid(KEY_B), vertex_project=" New-Proj-2 ")
    assert status == 200, body
    rec = mgr.get_agent("v1")
    assert rec["api_key"] == KEY_B and rec["vertex_project"] == "new-proj-2"


def test_the_same_key_keeps_its_project_unless_one_is_named(tmp_path):
    from server import api_key_store as store
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "old-proj-1")],
               saved=[("vertex", "Work", KEY_A)])
    assert store.share_key(mgr, "v1", _kid(KEY_A))[0] == 200
    assert mgr.get_agent("v1")["vertex_project"] == "old-proj-1"
    assert store.share_key(mgr, "v1", _kid(KEY_A), vertex_project="other-proj")[0] == 200
    assert mgr.get_agent("v1")["vertex_project"] == "other-proj"


@pytest.mark.parametrize("bad, words", [
    ("123456789012", "project ID"),            # a project number
    ("a/b", "not a Google Cloud project ID"),  # any other shape
])
def test_a_failed_key_change_leaves_the_record_and_its_project(tmp_path, bad, words):
    from server import api_key_store as store
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "old-proj-1")],
               saved=[("vertex", "Work", KEY_B), ("openai", "Other", KEY_C)])
    status, body = store.share_key(mgr, "v1", _kid(KEY_B), vertex_project=bad)
    assert status == 400 and words in body["error"], body
    rec = mgr.get_agent("v1")
    assert rec["api_key"] == KEY_A and rec["vertex_project"] == "old-proj-1"
    # another provider's key is refused the same way: nothing moves
    status, body = store.share_key(mgr, "v1", _kid(KEY_C), vertex_project="new-proj-2")
    assert status == 400, body
    rec = mgr.get_agent("v1")
    assert rec["api_key"] == KEY_A and rec["vertex_project"] == "old-proj-1"
    # an unknown key: nothing moves
    status, _body = store.share_key(mgr, "v1", "000000000000", vertex_project="new-proj-2")
    assert status == 404
    assert mgr.get_agent("v1")["vertex_project"] == "old-proj-1"


def test_a_key_change_on_an_old_record_with_no_project_field(tmp_path):
    from server import api_key_store as store
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A)], saved=[("vertex", "Work", KEY_B)])
    assert store.share_key(mgr, "v1", _kid(KEY_B))[0] == 200
    assert mgr.get_agent("v1").get("vertex_project", "") == ""


def test_the_share_route_passes_the_project_only_when_the_page_sent_one(monkeypatch):
    from server.routes import agent_keys
    seen = []
    monkeypatch.setattr(agent_keys, "_am", lambda: "AM")
    monkeypatch.setattr(agent_keys.store, "share_key",
                        lambda am, to, kid, frm, **kw: seen.append(kw) or (200, {}))
    agent_keys._run("share", {"to_agent_id": "v1", "key_id": "k"})
    agent_keys._run("share", {"to_agent_id": "v1", "key_id": "k", "vertex_project": "p-roj-1"})
    agent_keys._run("share", {"to_agent_id": "v1", "key_id": "k", "vertex_project": ""})
    assert seen == [{}, {"vertex_project": "p-roj-1"}, {"vertex_project": ""}]


# ------ fix round 2 item 6: the server keeps the project rule on every path

def test_share_key_stores_a_project_only_on_a_vertex_model(tmp_path):
    """CQ 6: the page sends a project only for Vertex, but the server is the
    authority -- a project sent for any other model is never stored."""
    from server import api_key_store as store
    other = {"id": "o1", "name": "O1", "provider": "openai", "model": "gpt-5.2",
             "api_key": KEY_A, "enabled": True, "parameters": {}}
    mgr = _mgr(tmp_path, agents=[other, _vertex("v1", KEY_A, "old-proj-1")],
               saved=[("openai", "Other", KEY_C), ("vertex", "Work", KEY_B)])
    status, body = store.share_key(mgr, "o1", _kid(KEY_C), vertex_project="some-proj-1")
    assert status == 200, body
    rec = mgr.get_agent("o1")
    assert rec["api_key"] == KEY_C and "vertex_project" not in rec, rec
    # control: the same request on a Vertex model stores it
    status, body = store.share_key(mgr, "v1", _kid(KEY_B), vertex_project="some-proj-1")
    assert status == 200 and mgr.get_agent("v1")["vertex_project"] == "some-proj-1", body


def _manage(monkeypatch, mgr, payload):
    """POST /api/agents/manage through the real route over a real roster."""
    import io
    from types import SimpleNamespace
    from server.routes import agents as route, model_list

    class _Handler:
        def __init__(self):
            self.wfile = io.BytesIO()
            self.status = None

        def send_response(self, code):
            self.status = code

        def send_header(self, *a):
            pass

        def end_headers(self):
            pass

    monkeypatch.setattr(model_list, "after_roster_change", lambda p: None)
    monkeypatch.setattr(route, "read_json_body", lambda h: json.loads(json.dumps(payload)))
    monkeypatch.setattr(route, "state", SimpleNamespace(relay_dir="unused",
                                                        get_agent_manager=lambda d: mgr))
    handler = _Handler()
    route._post_agents_manage(handler)
    return handler.status


def test_manage_update_with_a_new_key_clears_the_old_project(tmp_path, monkeypatch):
    """CQ 6 + spec nit 5: the same rule as share_key on the update path."""
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "old-proj-1")])
    assert _manage(monkeypatch, mgr, {"action": "update", "agent_id": "v1",
                                      "agent": {"api_key": KEY_B}}) == 200
    rec = mgr.get_agent("v1")
    assert rec["api_key"] == KEY_B and rec["vertex_project"] == "", rec


def test_manage_update_with_a_new_key_and_a_project_stores_that_project(tmp_path, monkeypatch):
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "old-proj-1")])
    assert _manage(monkeypatch, mgr, {"action": "update", "agent_id": "v1",
                                      "agent": {"api_key": KEY_B, "vertex_project": "New-Proj-2"}}) == 200
    rec = mgr.get_agent("v1")
    assert rec["api_key"] == KEY_B and rec["vertex_project"] == "new-proj-2", rec


@pytest.mark.parametrize("agent", [
    {"api_key": KEY_A},              # the same key again
    {"api_key": "Not set"},          # the masked placeholder, not a key
    {"api_key": ""},                 # no key sent
    {"name": "Renamed"},             # no key field at all
])
def test_manage_update_without_a_key_change_keeps_the_project(tmp_path, monkeypatch, agent):
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "old-proj-1")])
    _manage(monkeypatch, mgr, {"action": "update", "agent_id": "v1", "agent": agent})
    assert mgr.get_agent("v1")["vertex_project"] == "old-proj-1"


# ------------- concern 5 + round 7 minor 5: a saved key brings its project

def _add(mgr, agent):
    from server.routes import agents as route
    route._resolve_saved_key(mgr, agent)
    return mgr.add_agent(agent)


def test_a_new_agent_on_another_agents_key_takes_its_project(tmp_path):
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "proj-one")])
    ok, msg = _add(mgr, {"id": "v2", "name": "V2", "provider": "vertex", "model": ARGON_VERTEX,
                         "api_key_from_agent": "v1"})
    assert ok, msg
    rec = mgr.get_agent("v2")
    assert rec["api_key"] == KEY_A and rec["vertex_project"] == "proj-one"


def test_a_typed_project_wins_over_the_saved_keys(tmp_path):
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "proj-one")])
    ok, msg = _add(mgr, {"id": "v2", "name": "V2", "provider": "vertex", "model": ARGON_VERTEX,
                         "api_key_from_agent": "v1", "vertex_project": "Typed-Proj"})
    assert ok, msg
    assert mgr.get_agent("v2")["vertex_project"] == "typed-proj"


def test_a_key_picked_from_the_key_list_takes_the_project_saved_with_it(tmp_path):
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "proj-one")],
               saved=[("vertex", "Work", KEY_A), ("vertex", "Spare", KEY_B)])
    ok, msg = _add(mgr, {"id": "v2", "name": "V2", "provider": "vertex", "model": ARGON_VERTEX,
                         "api_key_id": _kid(KEY_A)})
    assert ok, msg
    assert mgr.get_agent("v2")["vertex_project"] == "proj-one"
    # a key no model has paired with a project: the field stays empty
    ok, msg = _add(mgr, {"id": "v3", "name": "V3", "provider": "vertex", "model": ARGON_VERTEX,
                         "api_key_id": _kid(KEY_B)})
    assert ok, msg
    assert mgr.get_agent("v3").get("vertex_project", "") == ""


def test_a_saved_project_is_not_copied_onto_a_model_that_is_not_vertex(tmp_path):
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "proj-one")])
    ok, msg = _add(mgr, {"id": "g1", "name": "G1", "provider": "google", "model": FLASH,
                         "api_key_from_agent": "v1"})
    assert ok, msg
    assert "vertex_project" not in mgr.get_agent("g1")


def test_the_key_list_names_the_project_saved_with_a_vertex_key(tmp_path):
    from server import api_key_store as store
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "proj-one"), _vertex("v2", KEY_B)],
               saved=[("vertex", "Work", KEY_A)])
    keys = {k["id"]: k for k in store.list_keys(mgr)}
    assert keys[_kid(KEY_A)]["vertex_project"] == "proj-one"
    assert "vertex_project" not in keys[_kid(KEY_B)]   # none saved: no field
    assert KEY_A not in json.dumps(list(keys.values()))   # never the key itself


# ------------------- B1 + round 7 fold 4: the probe takes a saved key by id

def _probe_handler(body):
    handler = MagicMock()
    raw = json.dumps(body).encode("utf-8")
    handler.rfile.read = MagicMock(return_value=raw)
    handler.headers.get = MagicMock(return_value=str(len(raw)))
    return handler


def _run_probe(monkeypatch, mgr, body):
    from server.routes import agent_probe
    from server.routes.shared_state import state
    seen, sent = {}, {}

    async def _probe(api_key, model, project=""):
        seen.update(api_key=api_key, model=model, project=project)
        return {"recommended": "vertex"}

    monkeypatch.setattr(state, "get_agent_manager", lambda _rd=None: mgr)
    monkeypatch.setattr(agent_probe, "probe_endpoints", _probe)
    monkeypatch.setattr(agent_probe, "send_json_response",
                        lambda _h, payload, status=200: sent.update(status=status, body=payload))
    monkeypatch.setattr(agent_probe, "send_json_error",
                        lambda _h, msg, status=400: sent.update(status=status, error=msg))
    agent_probe.handle_probe_key_post(_probe_handler(body))
    return seen, sent


def test_the_probe_reads_a_saved_key_by_its_id_with_the_project_saved_with_it(
        tmp_path, monkeypatch):
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "proj-one")],
               saved=[("vertex", "Work", KEY_A)])
    seen, sent = _run_probe(monkeypatch, mgr, {"api_key_id": _kid(KEY_A), "model": ARGON})
    assert sent["status"] == 200
    assert seen == {"api_key": KEY_A, "model": ARGON, "project": "proj-one"}
    seen, sent = _run_probe(monkeypatch, mgr, {"api_key_id": _kid(KEY_A), "model": ARGON,
                                               "vertex_project": "Typed-Proj"})
    assert seen["project"] == "typed-proj"
    assert KEY_A not in json.dumps(sent)


def test_the_probe_refuses_a_project_number_in_words_and_an_unknown_key(tmp_path, monkeypatch):
    mgr = _mgr(tmp_path, saved=[("vertex", "Work", KEY_A)])
    seen, sent = _run_probe(monkeypatch, mgr, {"api_key_id": _kid(KEY_A), "model": ARGON,
                                               "vertex_project": "123456789012"})
    assert sent["status"] == 400 and sent["error"] == vertex_url.PROJECT_NUMBER_MESSAGE
    assert seen == {}
    seen, sent = _run_probe(monkeypatch, mgr, {"api_key_id": "000000000000", "model": ARGON})
    assert sent["status"] == 400 and seen == {}


def test_a_saved_key_that_is_gone_is_said_plainly_never_as_a_field_name(tmp_path, monkeypatch):
    """CQ fix 3: a saved key deleted on another device, a model with no key,
    and a model that is itself gone each answer a plain sentence and a reason
    the page shows in the dialog's error line -- never "Missing or invalid
    'api_key' field". Nothing is probed."""
    from server.routes import agent_probe
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "proj-one"), _vertex("v-nokey", "")],
               saved=[("vertex", "Work", KEY_A)])
    cases = (({"api_key_id": _kid(KEY_B)}, agent_probe.KEY_GONE, "saved_key_gone"),
             ({"from_agent_id": "v-nokey"}, agent_probe.NO_KEY, "saved_key_gone"),
             ({"from_agent_id": "v-removed"}, agent_probe.MODEL_GONE, "model_gone"))
    for ask, words, reason in cases:
        seen, sent = _run_probe(monkeypatch, mgr, dict(ask, model=ARGON, vertex_project="new-proj-2"))
        assert sent["status"] == 400 and seen == {}, (ask, sent)
        assert sent["body"] == {"ok": False, "error": words, "reason": reason}, (ask, sent)
        assert "api_key" not in words
    assert agent_probe.KEY_GONE == "That saved key is gone -- choose another key."
    # control: a page that names no key at all is still a malformed request
    seen, sent = _run_probe(monkeypatch, mgr, {"model": ARGON})
    assert sent["status"] == 400 and sent["error"] == "Missing or invalid 'api_key' field"
    # control: the same asks with a key that is there are probed
    seen, sent = _run_probe(monkeypatch, mgr, {"api_key_id": _kid(KEY_A), "model": ARGON})
    assert sent["status"] == 200 and seen["api_key"] == KEY_A


def test_the_page_puts_exactly_the_servers_gone_reasons_in_the_dialog_line():
    from server.routes import agent_probe
    source = PAGE.read_text(encoding="utf-8")
    found = re.search(r"var DIALOG_REASONS = \[(.*?)\];", source, re.S)
    assert found, "DIALOG_REASONS is not in " + PAGE.name
    page = sorted(re.findall(r"'([^']*)'", found.group(1)))
    assert page == sorted(agent_probe.DIALOG_REASONS)


# ------- round 7 fold 3: the model list verifies a key with the typed project

def _run_live(monkeypatch, records, body, raw_for_id=None):
    from server import api_key_store
    from server.engine_rebuild.capabilities import vertex_verify
    from server.routes import engine_rebuild_agent_capabilities as route
    from server.routes.shared_state import state
    calls, out = [], {}

    async def _verify(api_key, provider, **kw):
        calls.append((api_key, kw.get("project", "")))
        return {"models": [{"model_id": ARGON, "display_name": "Gemini 4 Argon",
                            "verified": bool(kw.get("project"))}]}

    monkeypatch.setattr(vertex_verify, "verify_models", _verify)
    monkeypatch.setattr(route, "_saved_records", lambda: [dict(r) for r in records])
    monkeypatch.setattr(route, "write_models", lambda *_a, **_k: None)
    monkeypatch.setattr(state, "get_agent_manager", lambda _rd=None: "AM")
    monkeypatch.setattr(api_key_store, "raw_for_id",
                        lambda _am, kid: (raw_for_id or {}).get(kid, ""))
    monkeypatch.setattr(route, "read_json_body", lambda _h: body)
    monkeypatch.setattr(route, "send_json_response",
                        lambda _h, payload, status=200: out.update(status=status, body=payload))
    monkeypatch.setattr(route, "send_json_error",
                        lambda _h, msg, status=400: out.update(status=status, error=msg))
    route._post_live_models(object())
    return calls, out


def test_the_model_list_verifies_the_chosen_key_with_the_typed_project(monkeypatch):
    records = [_vertex("v1", KEY_A), _vertex("v2", KEY_B, "proj-two")]
    calls, out = _run_live(monkeypatch, records,
                           {"provider": "vertex", "api_key_id": "kid-a",
                            "vertex_project": " Typed-Proj "},
                           raw_for_id={"kid-a": KEY_A})
    assert out["status"] == 200
    assert sorted(calls) == sorted([(KEY_A, "typed-proj"), (KEY_B, "proj-two")])
    argon = [m for m in out["body"]["models"] if m["model_id"] == ARGON]
    assert argon and argon[0]["sources"], "Argon is not listed as verified"


def test_the_model_list_without_a_typed_project_calls_as_before(monkeypatch):
    records = [_vertex("v1", KEY_A), _vertex("v2", KEY_B, "proj-two")]
    calls, out = _run_live(monkeypatch, records, {"provider": "vertex"})
    assert out["status"] == 200
    assert sorted(calls) == sorted([(KEY_A, ""), (KEY_B, "proj-two")])
    # a typed project with no key named rides nowhere
    calls, out = _run_live(monkeypatch, records,
                           {"provider": "vertex", "vertex_project": "typed-proj"})
    assert sorted(calls) == sorted([(KEY_A, ""), (KEY_B, "proj-two")])


def test_the_model_list_refuses_a_project_number_before_any_call(monkeypatch):
    records = [_vertex("v1", KEY_A)]
    calls, out = _run_live(monkeypatch, records,
                           {"provider": "vertex", "api_key_id": "kid-a",
                            "vertex_project": "123456789012"},
                           raw_for_id={"kid-a": KEY_A})
    assert out["status"] == 400 and out["error"] == vertex_url.PROJECT_NUMBER_MESSAGE
    assert calls == []


# ------ item 7 + round 7 fold 1: what the probe tells the form, and the edit

class _Client:
    """httpx.AsyncClient stand-in: recorded statuses, no network."""

    def __init__(self, seen, ai_status=403, vertex_status=200):
        self._seen, self._a, self._v = seen, ai_status, vertex_status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_a):
        return False

    async def get(self, url, **_k):
        self._seen.append(("GET", url.split("?")[0]))
        return type("R", (), {"status_code": self._a})()

    async def post(self, url, **_k):
        self._seen.append(("POST", url))
        return type("R", (), {"status_code": self._v})()


def _probe_direct(monkeypatch, model, project=""):
    from server.routes import agent_probe
    seen: list = []
    monkeypatch.setattr(agent_probe.httpx, "AsyncClient", lambda *a, **k: _Client(seen))
    return asyncio.run(agent_probe.probe_endpoints("k-test", model, project=project)), seen


def test_a_probe_that_needs_a_project_names_the_model_and_its_region(monkeypatch):
    result, _seen = _probe_direct(monkeypatch, ARGON)
    assert result["vertex_project_needed"] is True
    assert result["model_display"] == vertex_url.model_display(ARGON)
    assert result["vertex_location"] == "global"
    result, _seen = _probe_direct(monkeypatch, ARGON, "my-proj-1")
    assert "model_display" not in result and "vertex_location" not in result


def test_a_region_hyperrelay_cannot_reach_is_not_called_a_missing_project(monkeypatch):
    monkeypatch.setattr(vertex_url, "model_location", lambda _m: "mars-north1")
    result, seen = _probe_direct(monkeypatch, ARGON, "my-proj-1")
    assert "vertex_project_needed" not in result, "a project would not help here"
    assert "cannot reach" in result["vertex_note"]
    assert [m for m, _u in seen] == ["GET"]


def test_the_edit_check_does_not_borrow_a_saved_project(tmp_path, monkeypatch):
    """Round 7 fold 2 + concern 5: an edit that changes the key clears the
    old project unless a new one is given, so its check must not quietly use
    the project saved with the key (or the model) instead."""
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "proj-one")],
               saved=[("vertex", "Work", KEY_A)])
    seen, sent = _run_probe(monkeypatch, mgr, {"api_key_id": _kid(KEY_A), "model": ARGON,
                                               "use_saved_project": False})
    assert sent["status"] == 200 and seen["project"] == ""
    seen, sent = _run_probe(monkeypatch, mgr, {"api_key_id": _kid(KEY_A), "model": ARGON,
                                               "vertex_project": "new-proj-2",
                                               "use_saved_project": False})
    assert seen["project"] == "new-proj-2"
    # left out, or an explicit true, keeps the saved project (the add flow)
    for body in ({}, {"use_saved_project": True}):
        seen, sent = _run_probe(monkeypatch, mgr, dict(body, api_key_id=_kid(KEY_A), model=ARGON))
        assert sent["status"] == 200 and seen["project"] == "proj-one"


@pytest.mark.parametrize("off", [False, "false", "FALSE", " 0 ", "0"])
def test_borrowing_the_saved_project_is_off_for_false_and_its_spellings(
        tmp_path, monkeypatch, off):
    """Fix round 3 item 4: JSON false and the strings "false" / "0" all turn
    borrowing off, so a caller sending a form-style value never quietly gets
    the old project checked instead of none."""
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "proj-one")],
               saved=[("vertex", "Work", KEY_A)])
    seen, sent = _run_probe(monkeypatch, mgr, {"api_key_id": _kid(KEY_A), "model": ARGON,
                                               "use_saved_project": off})
    assert sent["status"] == 200 and seen["project"] == ""


@pytest.mark.parametrize("bad", ["no", "true", "1", "", 0, 1, None, [], {}])
def test_any_other_use_saved_project_value_is_refused_before_any_call(
        tmp_path, monkeypatch, bad):
    """Fix round 3 item 4, the other way: a value that is neither a boolean
    nor "false" / "0" is refused with a 400 naming the field, and Google is
    never asked (no guessing which project the caller meant)."""
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "proj-one")],
               saved=[("vertex", "Work", KEY_A)])
    seen, sent = _run_probe(monkeypatch, mgr, {"api_key_id": _kid(KEY_A), "model": ARGON,
                                               "use_saved_project": bad})
    assert sent["status"] == 400 and "use_saved_project" in sent["error"]
    assert seen == {}


def test_the_edit_check_by_model_does_not_borrow_its_project(tmp_path, monkeypatch):
    mgr = _mgr(tmp_path, agents=[_vertex("v1", KEY_A, "proj-one")])
    seen, _sent = _run_probe(monkeypatch, mgr, {"from_agent_id": "v1", "model": ARGON})
    assert seen["project"] == "proj-one"
    seen, _sent = _run_probe(monkeypatch, mgr, {"from_agent_id": "v1", "model": ARGON,
                                                "use_saved_project": False})
    assert seen["project"] == ""


# ---------------- the page says what the server says, and the page is wired

PAGE = REPO / "js" / "components" / "settings" / "roster-vertex-project.js"


def _js_string(source, name):
    """The value of ``var NAME = 'a' + "b" ...;`` in a JS file."""
    found = re.search(r"var " + name + r" = (.*?);\n", source, re.S)
    assert found, name + " is not in " + PAGE.name
    parts = re.findall(r"'([^']*)'|\"([^\"]*)\"", found.group(1))
    return "".join(a or b for a, b in parts)


def test_the_page_refuses_a_project_in_the_servers_words():
    source = PAGE.read_text(encoding="utf-8")
    assert _js_string(source, "PROJECT_NUMBER_MESSAGE") == vertex_url.PROJECT_NUMBER_MESSAGE
    assert _js_string(source, "PROJECT_SHAPE_MESSAGE") == vertex_url.PROJECT_SHAPE_MESSAGE
    shape = re.search(r"var PROJECT_ID = /(.*?)/;", source).group(1)
    assert shape == vertex_url._PROJECT_ID.pattern


def test_the_save_message_says_reachable_never_billing_verified():
    """B2: the free check proves the model answers, nothing about money."""
    text = _js_string(PAGE.read_text(encoding="utf-8"), "REACHABLE_TAIL")
    assert "billing and quota are not checked" in text
    assert "verified" not in text.lower()


def test_the_project_field_is_wired_into_the_add_dialog_and_the_edit_view():
    settings = REPO / "js" / "components" / "settings"
    for name in ("roster-add-dialog.js", "roster-edit.js"):
        assert "from './roster-vertex-project.js'" in (settings / name).read_text(encoding="utf-8"), name
    assert (settings / "roster-vertex-project.css").is_file()
    index = (REPO / "index.html").read_text(encoding="utf-8")
    assert "js/components/settings/roster-vertex-project.css" in index
