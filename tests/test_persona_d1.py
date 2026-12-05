"""persona d1 -- the panel follow-ups: the Undo strip in its own space, "This chat" for
every control, the scope words and the two buttons, top-p, persona Rename and Delete,
outside edits, and the help line.

Plan: docs/PLANS/ide-chat-experience/2026-12-02-persona-redesign-the-who-it-is-panel.md
("persona-d1" and its Inputs table: every cell the table names is a test here, under the
cell's name; the AI-and-person-at-once cell is c1's test_pcf_hash_stale_auto).

The server half drives the real routes and services in temp folders with FAKE values; the
browser half drives the real page on a real server (test_persona_b2_panel's harness).
Nothing here makes a network or model call.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path
from types import SimpleNamespace

import pytest

from server.engine_rebuild.persona import library, places
from server.engine_rebuild.persona import store as pstore
from server.routes import shared_state as _shared_state

REPO = Path(__file__).resolve().parents[1]
TESTS = str(REPO / "tests")
AID = "pd1-a"
FAKE_KEY = "sk-test-fake-pd1"


# ---------------------------------------------------------------------------
# The server half: fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def env(tmp_path, monkeypatch):
    relay = tmp_path / "relay"
    relay.mkdir(parents=True)
    monkeypatch.setattr(places, "default_home", lambda: tmp_path / "default-home")
    home = tmp_path / "home"
    places.set_home(str(relay), str(home))
    proj = tmp_path / "proj"
    chats = proj / "chats"
    chats.mkdir(parents=True)
    for n in (1, 2, 3):
        (chats / f"c{n}.json").write_text(json.dumps({"chat_uuid": f"u{n}", "messages": []}),
                                          encoding="utf-8")
    st = _shared_state.state
    monkeypatch.setattr(st, "relay_dir", str(relay), raising=False)
    monkeypatch.setattr(st, "chats_dir", str(chats), raising=False)
    monkeypatch.setattr(st, "active_project_root", str(proj), raising=False)
    from server.agent_manager import AgentManager
    manager = AgentManager(str(relay))
    monkeypatch.setattr(st, "get_agent_manager", lambda *_a, **_k: manager, raising=False)
    ok, msg = manager.add_agent({"id": AID, "name": "Claude", "provider": "openai",
                                 "model": "gpt-4o", "api_key": FAKE_KEY, "enabled": True,
                                 "parameters": {"temperature": 0.9, "top_p": 0.8,
                                                "reasoning_effort": "medium"}})
    assert ok, msg
    return SimpleNamespace(tmp=tmp_path, relay=str(relay), home=home, proj=proj, chats=chats,
                           manager=manager)


class _Handler:
    def __init__(self, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else b""
        self.path = path
        self.headers = {"Content-Length": str(len(data))}
        import io
        self.rfile = io.BytesIO(data)
        self.wfile = io.BytesIO()
        self.status = None
        self.close_connection = False

    def send_response(self, code):
        self.status = code

    def send_header(self, *_a):
        pass

    def end_headers(self):
        pass

    def reply(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _call(verb, path, body=None):
    from server import routes
    h = _Handler(path, body)
    handled = {"GET": routes.dispatch_get, "POST": routes.dispatch_post}[verb](h)
    assert handled
    return h


def _relay_bytes(env) -> dict:
    """Every file under the temp relay folder, byte for byte (the profile lives there)."""
    out = {}
    for path in sorted(Path(env.relay).rglob("*")):
        if path.is_file():
            out[str(path.relative_to(env.relay))] = path.read_bytes()
    return out


def _request(monkeypatch, chat, agent_id=AID):
    """The real parser's loop config for one message in *chat* (no model call)."""
    import server.routes.stream_request_parser as parser_mod
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda *a, **k: False)
    config, _key, err = parser_mod.parse_stream_request(
        {"message": "hi", "chat": chat, "agent_id": agent_id})
    assert err is None, err
    return config


def _post_choice(chat, **fields):
    return _call("POST", "/api/chat-model-choice", dict({"chat": chat, "agent_id": AID}, **fields))


def _sampled(config):
    s = config.sampling
    return None if s is None else (s.temperature, s.top_p)


# ---------------------------------------------------------------------------
# Item 2 -- "This chat" means this chat for every control
# ---------------------------------------------------------------------------

def test_pd1_chat_temperature_reaches_its_request_only(env, monkeypatch):
    """A temperature picked for this chat reaches this chat's request; the profile's file
    is byte for byte unchanged, and a second chat still gets the profile's value."""
    before = _relay_bytes(env)
    h = _post_choice("c1.json", params={"temperature": 0.3})
    assert h.status == 200, h.reply()
    assert h.reply()["choices"][AID]["params"] == {"temperature": 0.3}
    assert _relay_bytes(env) == before
    assert _sampled(_request(monkeypatch, "c1.json")) == (0.3, 0.8)
    assert _sampled(_request(monkeypatch, "c2.json")) == (0.9, 0.8)


def test_pd1_chat_thinking_reaches_its_request(env):
    """Extended thinking and the thinking level picked for this chat are what the request
    reads (the parameters the bridges read), never the profile's."""
    from server.engine_rebuild.makeup.resolve import with_chat_params
    _post_choice("c1.json", params={"extended_thinking_enabled": True, "thinking_level": "low"})
    record = env.manager.get_agent(AID)
    got = with_chat_params(record, str(env.chats), {"chat": "c1.json", "agent_id": AID})
    assert got["parameters"]["extended_thinking_enabled"] is True
    assert got["parameters"]["thinking_level"] == "low"
    assert "extended_thinking_enabled" not in (record.get("parameters") or {})
    other = with_chat_params(record, str(env.chats), {"chat": "c2.json", "agent_id": AID})
    assert other["parameters"] == record["parameters"]


def test_pd1_chat_falls_back(env, monkeypatch):
    """What this chat did not set comes from the profile; a value cleared falls back."""
    _post_choice("c1.json", params={"top_p": 0.4})
    assert _sampled(_request(monkeypatch, "c1.json")) == (0.9, 0.4)
    _post_choice("c1.json", params={"top_p": None})
    assert _sampled(_request(monkeypatch, "c1.json")) == (0.9, 0.8)
    _post_choice("c1.json", params={"temperature": 0.2, "top_p": 0.1})
    _post_choice("c1.json", params=None)       # Reset: every own value cleared
    assert _sampled(_request(monkeypatch, "c1.json")) == (0.9, 0.8)
    # no chat named at all: the profile's
    from server.engine_rebuild.makeup.resolve import with_chat_params
    record = env.manager.get_agent(AID)
    assert with_chat_params(record, str(env.chats), {"agent_id": AID}) is record
    assert with_chat_params(None, str(env.chats), {"chat": "c1.json"}) is None


def test_pd1_choice_torn(env, monkeypatch):
    """A torn choice file: the request runs on the profile's values, no raise."""
    _post_choice("c1.json", params={"temperature": 0.3})
    from server import chat_model_choice as cmc
    cmc.choice_file_path(str(env.chats), "c1.json").write_text("{torn", encoding="utf-8")
    assert _sampled(_request(monkeypatch, "c1.json")) == (0.9, 0.8)
    assert cmc.read_choices(str(env.chats), "c1.json")["torn"] is True


def test_pd1_params_refused(env):
    """A value of the wrong kind or out of range is refused with words, and so is the AI."""
    for bad in ({"temperature": 5}, {"top_p": "x"}, {"top_p": 1.5}, {"temperature": True},
                {"extended_thinking_enabled": "yes"}, {"thinking_level": "../x"}, {"nope": 1}):
        h = _post_choice("c1.json", params=bad)
        assert h.status == 400, bad
        assert "top-p" in h.reply()["error"], bad
    assert _post_choice("c1.json", params=[1]).status == 400
    h = _post_choice("c1.json", params={"temperature": 0.5}, actor="ai")
    assert h.status == 403
    from server import chat_model_choice as cmc
    assert cmc.read_choices(str(env.chats), "c1.json")["choices"] == {}


def test_pd1_chat_pick_survives_reload(env):
    """A chat's own settings are on disk: a fresh read (a reload) has them, and a model
    save from the page (the bulk write) keeps them."""
    _post_choice("c1.json", params={"temperature": 0.3}, effort="high")
    got = _call("GET", "/api/chat-model-choice?chat=c1.json").reply()["choices"][AID]
    assert got["params"] == {"temperature": 0.3} and got["effort"] == "high"
    from server import chat_model_choice as cmc
    cmc.write_choices_bulk(str(env.chats), "c1.json", {AID: {"model": "gpt-4o", "effort": "high"}})
    assert cmc.read_choices(str(env.chats), "c1.json")["choices"][AID]["params"] == {"temperature": 0.3}


def test_pd1_two_devices(env, monkeypatch):
    """Two devices change two different settings of one chat: both are kept (a patch,
    never a whole-entry overwrite), and the last write of one setting wins."""
    _post_choice("c1.json", params={"temperature": 0.3})     # the PC
    _post_choice("c1.json", params={"top_p": 0.5})           # the phone, not knowing of it
    assert _sampled(_request(monkeypatch, "c1.json")) == (0.3, 0.5)
    _post_choice("c1.json", params={"temperature": 0.6})     # the phone again
    assert _sampled(_request(monkeypatch, "c1.json")) == (0.6, 0.5)


def test_pd1_save_fails(env, monkeypatch):
    """The disk refuses the write: the person is told, nothing changed (the chat's file
    and the profile)."""
    from server import chat_model_choice as cmc
    _post_choice("c1.json", params={"temperature": 0.3})
    path = cmc.choice_file_path(str(env.chats), "c1.json")
    held, profile = path.read_bytes(), _relay_bytes(env)

    def refuse(*_a, **_k):
        raise OSError("disk full")
    monkeypatch.setattr(cmc, "_atomic_write", refuse)
    h = _post_choice("c1.json", params={"temperature": 0.7})
    assert h.status == 500
    assert "could not be saved" in h.reply()["error"]
    assert path.read_bytes() == held and _relay_bytes(env) == profile


# ---------------------------------------------------------------------------
# Item 3 (server half) -- what this chat has of its own, and the two buttons
# ---------------------------------------------------------------------------

def _view(env, chat="c1.json"):
    from server.engine_rebuild.makeup.resolve import effective_makeup
    return effective_makeup(env.manager.get_agent(AID), env.relay, str(env.chats), chat, AID)


def _defaults(chat="c1.json", **extra):
    return _call("POST", "/api/chat-model-choice/defaults", dict({"chat": chat, "agent_id": AID}, **extra))


def test_pd1_view_names_what_differs(env):
    """The view names each setting this chat has of its own that differs from the
    profile; ``differs`` (the chip's dot, the top line) follows it."""
    assert _view(env)["own"] == [] and _view(env)["differs"] is False
    _post_choice("c1.json", params={"temperature": 0.3}, effort="high")
    view = _view(env)
    assert view["own"] == ["effort", "temperature"] and view["differs"] is True
    assert view["own_values"] == {"effort": "high", "temperature": 0.3}
    scout = pstore.create_persona(env.relay, "Scout")["id"]
    _post_choice("c1.json", persona=scout)
    assert "persona" in _view(env)["own"]
    assert _view(env, "c2.json")["differs"] is False


def test_pd1_no_line_when_same_view(env):
    """A chat whose own values equal the profile's does not differ (no line, no dot)."""
    _post_choice("c1.json", params={"temperature": 0.9, "top_p": 0.8}, effort="medium")
    view = _view(env)
    assert view["own"] == [] and view["differs"] is False


def test_pd1_defaults_copy(env, monkeypatch):
    """Make these defaults: this chat's own settings become the profile's, the chat
    stops differing, and every chat on the profile now gets them."""
    scout = pstore.create_persona(env.relay, "Scout")["id"]
    _post_choice("c1.json", params={"temperature": 0.3}, effort="high", persona=scout)
    h = _defaults()
    assert h.status == 200, h.reply()
    record = env.manager.get_agent(AID)
    assert record["parameters"]["temperature"] == 0.3
    assert record["parameters"]["reasoning_effort"] == "high"
    assert places.bound_persona(env.relay, AID) == scout
    assert _view(env)["differs"] is False
    assert _sampled(_request(monkeypatch, "c2.json")) == (0.3, 0.8)


def test_pd1_defaults_replace_named(env):
    """The profile changed on another device since the panel read it: the copy names
    the values it replaces as they are at write time."""
    _post_choice("c1.json", params={"temperature": 0.3})
    params = dict(env.manager.get_agent(AID)["parameters"], temperature=0.5)
    env.manager.update_agent(AID, {"parameters": params})        # the other device
    h = _defaults()
    assert h.status == 200, h.reply()
    assert h.reply()["replaced"] == [{"what": "temperature", "was": 0.5, "now": 0.3}]
    assert "temperature 0.5" in h.reply()["detail"]


def test_pd1_defaults_all_or_nothing(env, monkeypatch):
    """The copy fails part way (the role step refused): nothing is half written -- the
    profile and the chat are as they were -- and the person is told."""
    from server import chat_model_choice as cmc
    scout = pstore.create_persona(env.relay, "Scout")["id"]
    _post_choice("c1.json", params={"temperature": 0.3}, persona=scout, role="default")
    env.manager.update_agent_role(AID, "reviewer")
    choice = cmc.choice_file_path(str(env.chats), "c1.json").read_bytes()
    profile = _relay_bytes(env)
    monkeypatch.setattr(env.manager, "update_agent_role", lambda *_a: (False, "refused"))
    h = _defaults()
    assert h.status == 500
    assert "Nothing was changed" in h.reply()["error"]
    assert cmc.choice_file_path(str(env.chats), "c1.json").read_bytes() == choice
    assert _relay_bytes(env) == profile


def test_pd1_defaults_words_and_undo(env):
    """The words, and Undo puts the profile and the chat back; an Undo after a second
    change, or replayed, is refused with words."""
    _post_choice("c1.json", params={"temperature": 0.3})
    h = _defaults()
    assert h.reply()["words"] == "Saved as Claude's defaults."
    token = h.reply()["undo"]
    u = _call("POST", "/api/chat-model-choice/defaults/undo", {"undo": token})
    assert u.status == 200, u.reply()
    assert env.manager.get_agent(AID)["parameters"]["temperature"] == 0.9
    assert _view(env)["own_values"] == {"temperature": 0.3}
    again = _call("POST", "/api/chat-model-choice/defaults/undo", {"undo": token})
    assert again.status == 409 and "could not be undone" in again.reply()["error"]
    token = _defaults().reply()["undo"]
    params = dict(env.manager.get_agent(AID)["parameters"], temperature=1.5)
    env.manager.update_agent(AID, {"parameters": params})        # a second change
    stale = _call("POST", "/api/chat-model-choice/defaults/undo", {"undo": token})
    assert stale.status == 409
    assert env.manager.get_agent(AID)["parameters"]["temperature"] == 1.5


def test_pd1_defaults_refused(env):
    """Nothing to copy, a torn file, no such seat, and the AI: refused with words."""
    assert _defaults().status == 400
    assert "nothing of its own" in _defaults().reply()["error"]
    assert _defaults(agent_id="nobody").status == 404
    _post_choice("c1.json", params={"temperature": 0.3})
    assert _defaults(actor="ai").status == 403
    from server import chat_model_choice as cmc
    cmc.choice_file_path(str(env.chats), "c1.json").write_text("{torn", encoding="utf-8")
    assert _defaults().status == 409


# ---------------------------------------------------------------------------
# Item 5 (server half) -- persona Rename and Delete, personality Duplicate and Rename
# ---------------------------------------------------------------------------

def _scout(env):
    return pstore.create_persona(env.relay, "Scout")["id"]


def _choice_of(env, chat):
    from server import chat_model_choice as cmc
    return cmc.read_choices(str(env.chats), chat)["choices"].get(AID, {})


def test_pd1_rename_follows_chats(env):
    """A rename keeps every chat that picked the persona on it (the chat's pick and the
    seat override's follow the new id), and a profile bound to it follows too."""
    pid = _scout(env)
    places.bind(env.relay, AID, pid)
    _post_choice("c1.json", persona=pid)
    _post_choice("c2.json", seat_persona=pid, seat_override=True)
    h = _call("POST", f"/api/persona/personas/{pid}/rename", {"name": "Ranger"})
    assert h.status == 200, h.reply()
    new = h.reply()["persona"]["id"]
    assert new != pid
    assert _choice_of(env, "c1.json")["persona"] == new
    assert _choice_of(env, "c2.json")["seat"]["persona"] == new
    assert places.bound_persona(env.relay, AID) == new


def test_pd1_persona_gone(env):
    """A persona gone since the list was read: Rename and Delete are refused with words."""
    for verb, body in (("rename", {"name": "X"}), ("delete", {})):
        h = _call("POST", f"/api/persona/personas/ghost/{verb}", body)
        assert h.status == 404 and h.reply()["error"] == pstore.NO_SUCH_PERSONA


def test_pd1_rename_torn(env):
    """A torn persona.json: the rename is refused (the panel offers Repair), never renamed."""
    pid = _scout(env)
    doc = env.home / "personas" / pid / "persona.json"
    doc.write_text("{torn", encoding="utf-8")
    h = _call("POST", f"/api/persona/personas/{pid}/rename", {"name": "Ranger"})
    assert h.status == 400 and "couldn't be read" in h.reply()["error"]
    assert (env.home / "personas" / pid).is_dir()
    assert not (env.home / "personas" / "ranger").exists()
    listed = [p for p in pstore.list_personas(env.relay) if p["id"] == pid][0]
    assert listed["state"] == "needs_repair"


def test_pd1_rename_long(env):
    """A 200-character name is refused, with the limit said."""
    pid = _scout(env)
    h = _call("POST", f"/api/persona/personas/{pid}/rename", {"name": "n" * 200})
    assert h.status == 400 and str(pstore.MAX_NAME_CHARS) in h.reply()["error"]
    h = _call("POST", "/api/persona/personalities/x/rename", {"name": "n" * 200})
    assert h.status in (400, 404)


def test_pd1_rename_taken(env):
    """A name another persona has: refused with a free name offered, nothing overwritten."""
    pid = _scout(env)
    other = pstore.create_persona(env.relay, "Ranger")["id"]
    soul = env.home / "personas" / other / "SOUL.md"
    held = soul.read_bytes() if soul.exists() else None
    h = _call("POST", f"/api/persona/personas/{pid}/rename", {"name": "ranger"})
    assert h.status == 400 and "taken" in h.reply()["error"] and "(2)" in h.reply()["error"]
    assert (env.home / "personas" / pid).is_dir()
    assert (soul.read_bytes() if soul.exists() else None) == held


def test_pd1_undo_stale(env):
    """An Undo after a second change is refused with words: a delete's Undo used twice,
    and a rename's Undo (rename back) after the persona was renamed again."""
    pid = _scout(env)
    token = _call("POST", f"/api/persona/personas/{pid}/delete", {}).reply()["undo"]
    assert _call("POST", "/api/persona/undo", {"undo": token}).status == 200
    again = _call("POST", "/api/persona/undo", {"undo": token})
    assert again.status == 400 and again.reply()["error"] == pstore.UNDO_GONE
    new = _call("POST", f"/api/persona/personas/{pid}/rename", {"name": "Ranger"}).reply()["persona"]["id"]
    _call("POST", f"/api/persona/personas/{new}/rename", {"name": "Tracker"})   # the second change
    back = _call("POST", f"/api/persona/personas/{new}/rename", {"name": "Scout"})
    assert back.status == 404 and back.reply()["error"] == pstore.NO_SUCH_PERSONA


def test_pd1_delete_in_use(env, monkeypatch):
    """The persona in use asks first: the delete is refused until confirmed, naming the
    models and the chats using it; confirmed, it goes to the trash."""
    pid = _scout(env)
    places.bind(env.relay, AID, pid)
    _post_choice("c1.json", persona=pid)
    _post_choice("c3.json", persona=pid)
    h = _call("POST", f"/api/persona/personas/{pid}/delete", {})
    assert h.status == 409
    body = h.reply()
    assert body["in_use"] == {"models": ["Claude"], "chats": ["c1.json", "c3.json"]}
    assert "Claude" in body["error"] and "2 chats" in body["error"]
    assert (env.home / "personas" / pid).is_dir()
    h = _call("POST", f"/api/persona/personas/{pid}/delete", {"confirm": True})
    assert h.status == 200 and h.reply()["undo"]["kind"] == "delete"
    assert not (env.home / "personas" / pid).exists()
    # a persona nothing uses is deleted at once
    free = pstore.create_persona(env.relay, "Spare")["id"]
    assert _call("POST", f"/api/persona/personas/{free}/delete", {}).status == 200


def test_pd1_delete_fails(env, monkeypatch):
    """The trash move fails: the persona stays, and the person is told."""
    pid = _scout(env)
    from server.engine_rebuild.makeup import store as mstore

    def refuse(*_a, **_k):
        raise OSError("in use")
    monkeypatch.setattr(mstore, "replace_with_retry", refuse)
    h = _call("POST", f"/api/persona/personas/{pid}/delete", {"confirm": True})
    assert h.status == 400 and h.reply()["error"] == pstore.DELETE_FAILED
    assert (env.home / "personas" / pid).is_dir()


def _pers(env, name="Calm"):
    return library.save_entry(env.relay, "personalities", {"name": name, "text": "Calm words."})


def test_pd1_personality_rename(env):
    """A personality's Rename: the name changes, the file and its words stay (references
    keep working); a taken name is refused with a free one; a locked one is refused."""
    calm = _pers(env)
    _pers(env, "Brisk")
    path = Path(calm["path"])
    words = library.parse_md(path.read_text(encoding="utf-8"))[1]
    h = _call("POST", f"/api/persona/personalities/{calm['id']}/rename", {"name": "Gentle"})
    assert h.status == 200, h.reply()
    assert h.reply()["entry"]["name"] == "Gentle" and h.reply()["entry"]["id"] == calm["id"]
    assert library.parse_md(path.read_text(encoding="utf-8"))[1] == words
    taken = _call("POST", f"/api/persona/personalities/{calm['id']}/rename", {"name": "brisk"})
    assert taken.status == 400 and "taken -- try brisk (2)" in taken.reply()["error"]
    library.save_entry(env.relay, "personalities", {"locked": True}, eid=calm["id"])
    locked = _call("POST", f"/api/persona/personalities/{calm['id']}/rename", {"name": "Other"})
    assert locked.status in (400, 403)
    gone = _call("POST", "/api/persona/personalities/ghost/rename", {"name": "Other"})
    assert gone.status in (400, 404)


def test_pd1_personality_duplicate(env):
    """A personality's Duplicate makes "<name> (copy)"-style own file beside it."""
    calm = _pers(env)
    h = _call("POST", f"/api/persona/personalities/{calm['id']}/duplicate", {})
    assert h.status == 200, h.reply()
    assert h.reply()["entry"]["id"] != calm["id"]


# ===========================================================================
# The browser half: the real page on a real server (test_persona_b2_panel's harness:
# its own user-data folder, its own persona home, FAKE roster; no network, no model call)
# ===========================================================================

from test_persona_b2_panel import (  # noqa: E402  -- the module-scoped server and browser
    world, browser, _api, _fresh, _persona, _load, _new_chat, _open_chip, _persona_tab, _row,
    _wait, _text, _click, _type, _choose, _stub, _unstub, _calls, _has, _js, _write, _read,
    _open_part, _edit, _model_text, DESKTOP, PHONE)

SHOTS = str(REPO / "docs" / "superpowers" / "handbacks" / "persona-d1-shots")


def _shot(browser, name, sel):
    """A PNG of *sel*'s box only (the panel), under 1 MB, beside the handback."""
    import base64
    r = browser.eval("(function(){var n=document.querySelector(%s);if(!n)return null;var b=n.getBoundingClientRect();"
                     "return {x:Math.max(0,b.left),y:Math.max(0,b.top),w:Math.min(b.width,innerWidth),"
                     "h:Math.min(b.height,innerHeight-Math.max(0,b.top))};})()" % _js(sel))
    assert r, "nothing to shoot at " + sel
    data = browser.send("Page.captureScreenshot", {"format": "png", "clip": {
        "x": r["x"], "y": r["y"], "width": r["w"], "height": r["h"], "scale": 1}})
    blob = base64.b64decode(data["data"])
    assert len(blob) < 1024 * 1024, (name, len(blob))
    os.makedirs(SHOTS, exist_ok=True)
    with open(os.path.join(SHOTS, name + ".png"), "wb") as fh:
        fh.write(blob)


def _open_phone_who(browser):
    browser.eval("document.getElementById('hr-bar-model').click()")
    _wait(browser, '#hr-sheet-body [data-mkp][data-ready="1"]', timeout=20)
    _click(browser, '#hr-sheet-body [data-mkp-acc="who"]')
    _wait(browser, '#hr-sheet-body [data-pp][data-pp-ready="1"]')


# The scroller that holds the Persona rows, and the row at its visible bottom edge.
_STRIP_CHECK = r"""
(function(){
  var pp = document.querySelector('[data-pp][data-pp-ready="1"]');
  var s = pp;
  while (s && s !== document.body) {
    var o = getComputedStyle(s).overflowY;
    if ((o === 'auto' || o === 'scroll') && s.scrollHeight > s.clientHeight + 1) break;
    s = s.parentElement;
  }
  if (!s || s === document.body) return {err: 'no scroller'};
  var t = document.querySelector('[data-mkp-toast]');
  if (!t) return {err: 'no strip'};
  var sr = s.getBoundingClientRect(), tr = t.getBoundingClientRect();
  var x = sr.left + sr.width / 2, y = sr.bottom - 4;
  var at = document.elementFromPoint(x, y);
  var tx = tr.left + tr.width / 2, ty = tr.top + tr.height / 2;
  var onStrip = document.elementFromPoint(tx, ty);
  return {overlap: !(tr.top >= sr.bottom - 0.5 || tr.bottom <= sr.top + 0.5),
          rowAtEdge: !!(at && s.contains(at) && !t.contains(at)), atEdge: at ? (at.outerHTML || '').slice(0, 90) : null,
          stripSeen: !!(onStrip && t.contains(onStrip)), scrolls: s.scrollHeight - s.clientHeight};
})()
"""


@pytest.mark.parametrize("size", [DESKTOP, PHONE], ids=["1280", "390"])
def test_pd1_strip_takes_its_own_space(world, browser, size):
    """Item 1: the Undo strip never covers a row. With the Persona rows scrolled so a row
    runs under the scroller's bottom edge, a strip shown (Copy path's words) sits outside
    the scroller: elementFromPoint at the scroller's bottom edge is still a row, the strip
    itself is seen, and the two boxes never overlap -- at 1280 and at 390."""
    _fresh(world)
    p = _persona(world, "Strip", bind="claude-a")
    _write(os.path.join(world["home"], "personas", p["id"], "SOUL.md"), "Line of soul.\n" * 40)
    _load(browser, world, size)
    _new_chat(browser, "Strip chat")
    if size == PHONE:
        _open_phone_who(browser)
    else:
        _open_chip(browser)
        _persona_tab(browser)
    # half way down, so rows run under the bottom edge
    browser.eval(r"""(function(){var s=document.querySelector('[data-pp]');
      while (s && !(/(auto|scroll)/.test(getComputedStyle(s).overflowY) && s.scrollHeight > s.clientHeight + 1)) s = s.parentElement;
      s.scrollTop = Math.floor((s.scrollHeight - s.clientHeight) / 2); return true;})()""")
    _click(browser, _row("soul") + " [data-pp-copy]")
    _wait(browser, "[data-mkp-toast]")
    seen = browser.eval(_STRIP_CHECK)
    assert "err" not in seen, seen
    assert seen["scrolls"] > 0, seen
    assert not seen["overlap"], seen
    assert seen["rowAtEdge"], seen
    assert seen["stripSeen"], seen
    _shot(browser, "strip-%d" % size[0], "#makeup-popover" if size == DESKTOP else "#hr-phone-sheet")


# ---------------------------------------------------------------------------
# Item 6 -- outside edits show; item 7 -- the help line
# ---------------------------------------------------------------------------

def _soul_path(world, pid):
    return os.path.join(world["home"], "personas", pid, "SOUL.md")


def _who_open(world, browser, name="Ranger", soul="Short soul.\n"):
    _fresh(world)
    p = _persona(world, name, bind="claude-a")
    _write(_soul_path(world, p["id"]), soul)
    _load(browser, world, DESKTOP)
    _new_chat(browser, "Disk chat")
    _open_chip(browser)
    _persona_tab(browser)
    _disk_settled(browser)
    return p


def _disk_settled(browser):
    """The Persona tab's own read from disk has finished (so what follows is the focus's)."""
    browser.wait_for("document.querySelector('[data-mkp][data-mkp-disk-busy]') === null", timeout=15)


def _focus_back(browser):
    """The person comes back to the window (from File Explorer)."""
    browser.eval("window.dispatchEvent(new Event('focus')); true")


def _sub(browser, part):
    return _text(browser, _row(part) + " [data-mkp-sub]") or ""


def test_pd1_outside_words(world, browser):
    """Item 6, the words: a soul changed outside HyperRelay shows on the next window focus --
    "Updated from disk" on its row, the new count -- and on the next Persona tab opening."""
    p = _who_open(world, browser)
    assert not _has(browser, '[data-pp-disk]')
    _write(_soul_path(world, p["id"]), "Changed in File Explorer, longer now.\n")
    _focus_back(browser)
    _wait(browser, _row("soul") + ' [data-pp-disk="soul"]')
    assert _text(browser, _row("soul") + ' [data-pp-disk="soul"]') == \
        "Updated from disk: SOUL.md changed since this panel last read it."
    assert "38 characters" in _sub(browser, "soul"), _sub(browser, "soul")
    # the Persona tab opening reads again too
    _click(browser, '[data-mkp] [data-mkp-tab="model"]')
    _write(_soul_path(world, p["id"]), "Third words.\n")
    _click(browser, '[data-mkp] [data-mkp-tab="who"]')
    browser.wait_for("(document.querySelector(%s)||{}).textContent && "
                     "document.querySelector(%s).textContent.indexOf('13 characters') !== -1"
                     % (_js(_row("soul") + " [data-mkp-sub]"), _js(_row("soul") + " [data-mkp-sub]")), timeout=15)
    _wait(browser, _row("soul") + ' [data-pp-disk="soul"]')
    browser.eval("document.querySelector(%s).scrollIntoView({block: 'center'}); true"
                 % _js(_row("soul") + ' [data-pp-disk="soul"]'))
    _shot(browser, "outside-updated-1280", "#makeup-popover")


def test_pd1_outside_deleted(world, browser):
    """A soul file deleted outside: the row says so on the next focus (never just "empty")."""
    p = _who_open(world, browser)
    os.remove(_soul_path(world, p["id"]))
    _focus_back(browser)
    _wait(browser, _row("soul") + ' [data-pp-disk-how="deleted"]')
    assert "SOUL.md was deleted from disk, so its soul adds nothing now." in _text(browser, _row("soul") + " [data-pp-disk]")


def test_pd1_outside_torn(world, browser):
    """A half-written file is read as it is, then read again whole on the next focus."""
    p = _who_open(world, browser)
    _write(_soul_path(world, p["id"]), "## Who I")
    _focus_back(browser)
    browser.wait_for("document.querySelector(%s).textContent.indexOf('8 characters') !== -1"
                     % _js(_row("soul") + " [data-mkp-sub]"), timeout=15)
    _write(_soul_path(world, p["id"]), "## Who I am\nCalm.\n")
    _focus_back(browser)
    browser.wait_for("document.querySelector(%s).textContent.indexOf('18 characters') !== -1"
                     % _js(_row("soul") + " [data-mkp-sub]"), timeout=15)


def test_pd1_outside_huge(world, browser):
    """A 1 MB soul written outside: the row shows its count, the page stays whole."""
    p = _who_open(world, browser)
    _write(_soul_path(world, p["id"]), "x" * (1024 * 1024))
    _focus_back(browser)
    _wait(browser, _row("soul") + ' [data-pp-disk="soul"]', timeout=30)
    # a read that caught the file mid-write is read again: the panel settles on the whole file
    browser.wait_for("document.querySelector(%s).textContent.indexOf('empty') === -1"
                     % _js(_row("soul") + " [data-mkp-sub]"), timeout=30)
    sub = _sub(browser, "soul")
    assert "empty" not in sub and any(ch.isdigit() for ch in sub), sub
    assert browser.eval("window.__pageErrors") == []


def test_pd1_outside_list(world, browser):
    """A persona folder made outside the panel shows in the list on the next focus, said once."""
    _who_open(world, browser)
    _persona(world, "Outsider")
    _focus_back(browser)
    _wait(browser, '[data-pp] [data-pp-disk="list"]')
    assert _text(browser, '[data-pp-disk="list"]') == "Updated from disk: your personas folder changed."


def test_pd1_outside_conflict(world, browser):
    """Unsaved words in the editor and an outside edit: the person's words are kept and the
    row names the outside change beside them."""
    p = _who_open(world, browser)
    _open_part(browser, "soul")
    _edit(browser, "My own unsaved words.\n")
    _open_chip(browser)
    _persona_tab(browser)
    _write(_soul_path(world, p["id"]), "Someone else's words.\n")
    _focus_back(browser)
    _wait(browser, _row("soul") + ' [data-pp-disk="soul"]')
    note = _text(browser, _row("soul") + ' [data-pp-disk="soul"]')
    assert "Your unsaved words for it in the editor are kept" in note, note
    assert _model_text(browser) == "My own unsaved words.\n"


def test_pd1_help_line(world, browser):
    """Item 7: the Persona part says the AI can make a persona, in the words to ask it."""
    _who_open(world, browser)
    words = _text(browser, "[data-pp-ask-ai]")
    assert 'You can also ask Claude in the chat to make a persona, for example "make a persona called Scout"' in words, words


# ---------------------------------------------------------------------------
# Item 2 (screen half) and item 4 -- the Model tab in This chat; top-p
# ---------------------------------------------------------------------------

def _roster_bytes(world):
    with open(os.path.join(world["relay"], "roster.json"), "rb") as fh:
        return fh.read()


def _model_tab(browser, agent_id):
    """The Model tab's rows drawn for *agent_id* (never the last model's rows still showing)."""
    sel = '#makeup-popover .mch-llm-rows[data-agent-id="%s"]' % agent_id
    browser.wait_for("(function(){var r=document.querySelector(%s);"
                     "return !!(r && !r.querySelector('.mch-row-loading') && r.querySelector('.mch-row'));})()"
                     % _js(sel), timeout=20)


def _chip_for(browser, agent_id):
    """The person picks the model in the model picker, then opens the chip by the chat box."""
    _choose(browser, "#target-selector", agent_id)
    browser.wait_for("window.activeAgentId === %s" % _js(agent_id), timeout=10)
    _open_chip(browser, agent_id)
    _model_tab(browser, agent_id)


def _agents_params(world):
    return {a["id"]: a.get("parameters") for a in json.loads(_roster_bytes(world).decode("utf-8"))["agents"]}


def _set_number(browser, sel, value):
    browser.eval("""(function(){var n=document.querySelector(%s); n.value=%s;
      n.dispatchEvent(new Event('change', {bubbles: true})); return true;})()""" % (_js(sel), _js(str(value))))


def test_pd1_panel_temperature_this_chat_only(world, browser):
    """Item 2 on screen: in This chat, the Model tab's temperature saves to this chat's entry
    (POST /api/chat-model-choice), never the profile -- the roster file is byte for byte the
    same -- the strip says "in this chat only"; a reload keeps the chat's 0.3; another chat
    still shows the profile's value."""
    _fresh(world)
    _load(browser, world, DESKTOP)
    _new_chat(browser, "Temp chat")
    chat = browser.eval("window.currentChat")
    _chip_for(browser, "gem-b")
    before = _roster_bytes(world)
    params = _agents_params(world)
    _set_number(browser, "#makeup-popover .mch-temp-number", 0.3)
    _wait(browser, "[data-mkp-toast] [data-mkp-toast-text]")
    assert _text(browser, "[data-mkp-toast-text]") == "Temperature 0.3 in this chat only."
    sent = [c for c in _calls(browser, "/api/chat-model-choice", "POST") if (c["body"] or {}).get("params")]
    assert sent and sent[-1]["body"]["params"] == {"temperature": 0.3}, sent
    assert not [c for c in _calls(browser, "/api/agents/manage", "POST")
                if (c["body"] or {}).get("action") == "update"]
    assert _roster_bytes(world) == before
    view = _api(world, "GET", "/api/makeup/gem-b/effective?chat=" + urllib.parse.quote(chat))
    assert view["own_values"].get("temperature") == 0.3, view.get("own_values")
    # a reload keeps the chat's pick
    _load(browser, world, DESKTOP)
    browser.eval("window.switchChat ? window.switchChat(%s) : null" % _js(chat))
    browser.wait_for("window.currentChat === %s" % _js(chat), timeout=15)
    _chip_for(browser, "gem-b")
    assert browser.eval("document.querySelector('#makeup-popover .mch-temp-number').value") == "0.3"
    # another chat still has the profile's
    _new_chat(browser, "Other chat")
    _chip_for(browser, "gem-b")
    assert browser.eval("document.querySelector('#makeup-popover .mch-temp-number').value") != "0.3"
    assert _agents_params(world) == params   # picking a model writes the active id, never a parameter


def test_pd1_top_p_hidden_when_unsupported(world, browser):
    """Item 4: top-p sits under More beside temperature with one line of help (Gemini 3 Pro:
    its resolved capability takes temperature); a model whose resolved capability takes no
    temperature (Claude Opus 5.5 here: temperature_max null) shows no top-p row at all --
    read from the capability descriptor, never a model-name list."""
    _fresh(world)
    assert _api(world, "GET", "/api/engine-rebuild/agent-capabilities/claude-a").get("temperature_max") is None
    assert _api(world, "GET", "/api/engine-rebuild/agent-capabilities/gem-b").get("temperature_max") == 2.0
    _load(browser, world, DESKTOP)
    _new_chat(browser, "TopP chat")
    _chip_for(browser, "gem-b")
    _wait(browser, "#makeup-popover [data-mch-more] .mch-top-p-number")
    assert _text(browser, "#makeup-popover [data-mch-more] > summary") == "More"
    assert _text(browser, "#makeup-popover [data-mch-top-p-help]") == (
        "Top-p: how wide a pool of words the AI picks from -- lower is more focused. "
        "Change temperature or top-p, not both: leave the other at its default.")
    browser.eval("document.querySelector('#makeup-popover [data-mch-more]').open = true")
    _shot(browser, "model-top-p-1280", "#makeup-popover")
    _chip_for(browser, "claude-a")
    time.sleep(0.5)
    assert not _has(browser, "#makeup-popover .mch-row-temperature")
    assert not _has(browser, "#makeup-popover [data-mch-more]")
    assert not _has(browser, "#makeup-popover .mch-top-p-number")


# ---------------------------------------------------------------------------
# Item 3 (screen half) -- the scope words, the top line and its two buttons
# ---------------------------------------------------------------------------

def _gem_temp(world, browser, chat_name):
    _fresh(world)
    _api(world, "POST", "/api/agents/manage", {"action": "update", "agent_id": "gem-b",
                                               "agent": {"parameters": {}}})
    _load(browser, world, DESKTOP)
    _new_chat(browser, chat_name)
    chat = browser.eval("window.currentChat")
    _chip_for(browser, "gem-b")
    return chat


def test_pd1_scope_words(world, browser):
    """Item 3 and 7: the switch reads This chat / Model's defaults, and the line under it
    says what each means."""
    _gem_temp(world, browser, "Words chat")
    assert _text(browser, '[data-mkp-scope-pick="chat"]') == "This chat"
    assert _text(browser, '[data-mkp-scope-pick="profile"]') == "Model's defaults"
    assert _text(browser, "[data-mkp-editing]") == (
        "Editing this chat only. A change here stays in this chat. Gemini's defaults and your other chats "
        "stay as they are.")
    _click(browser, '[data-mkp-scope-pick="profile"]')
    browser.wait_for("%s.textContent.indexOf(\"Editing Gemini's defaults.\") === 0"
                     % "document.querySelector('[data-mkp-editing]')", timeout=10)
    assert _text(browser, "[data-mkp-editing]") == (
        "Editing Gemini's defaults. Every chat on Gemini starts from them, except a chat with its own settings.")
    _click(browser, '[data-mkp-scope-pick="chat"]')


def test_pd1_no_line_when_same(world, browser):
    """Nothing differs: no top line and no buttons."""
    _gem_temp(world, browser, "Same chat")
    time.sleep(0.5)
    assert not _has(browser, "[data-mkp-own]")


def test_pd1_differs_line(world, browser):
    """A This chat temperature: the top line names it, with its two buttons."""
    _gem_temp(world, browser, "Differs chat")
    _set_number(browser, "#makeup-popover .mch-temp-number", 0.3)
    _wait(browser, "[data-mkp-own-line]")
    assert _text(browser, "[data-mkp-own-line]") == "This chat has its own settings: temperature."
    assert _text(browser, "[data-mkp-make-defaults]") == "Make these Gemini's defaults"
    assert _text(browser, "[data-mkp-reset]") == "Reset to defaults"
    _shot(browser, "own-settings-line-1280", "#makeup-popover")


def test_pd1_defaults_words(world, browser):
    """Make these defaults: the chat's temperature becomes Gemini's, the strip says
    "Saved as Gemini's defaults." with Undo, the line goes; Undo puts the defaults back."""
    _gem_temp(world, browser, "Defaults chat")
    _set_number(browser, "#makeup-popover .mch-temp-number", 0.3)
    _wait(browser, "[data-mkp-make-defaults]")
    _click(browser, "[data-mkp-make-defaults]")
    browser.wait_for("(document.querySelector('[data-mkp-toast-text]')||{}).textContent && "
                     "document.querySelector('[data-mkp-toast-text]').textContent.indexOf('Saved as') === 0", timeout=10)
    assert _text(browser, "[data-mkp-toast-text]").startswith("Saved as Gemini's defaults.")
    assert _agents_params(world)["gem-b"].get("temperature") == 0.3
    browser.wait_for("document.querySelector('[data-mkp-own]') === null", timeout=10)
    _click(browser, "[data-mkp-toast] [data-mkp-undo]")
    browser.wait_for("document.querySelector('[data-mkp-own-line]') !== null", timeout=10)
    assert "temperature" not in (_agents_params(world)["gem-b"] or {})


def test_pd1_reset_to_defaults(world, browser):
    """Reset to defaults clears every setting this chat has of its own in one write; the row
    shows the default again; Undo puts the chat's 0.3 back."""
    chat = _gem_temp(world, browser, "Reset chat")
    _set_number(browser, "#makeup-popover .mch-temp-number", 0.3)
    _wait(browser, "[data-mkp-reset]")
    _click(browser, "[data-mkp-reset]")
    browser.wait_for("(document.querySelector('[data-mkp-toast-text]')||{}).textContent === "
                     "\"Back to Gemini's defaults: this chat's own settings are off.\"", timeout=10)
    assert not _has(browser, "[data-mkp-own]")
    sent = _calls(browser, "/api/chat-model-choice", "POST")[-1]["body"]
    assert sent["params"] is None and sent["makeup"] is None and sent["effort"] == "", sent
    assert _text(browser, "[data-mkp-toast-text]") == "Back to Gemini's defaults: this chat's own settings are off."
    view = _api(world, "GET", "/api/makeup/gem-b/effective?chat=" + urllib.parse.quote(chat))
    assert view["own"] == [], view["own"]
    _model_tab(browser, "gem-b")
    browser.wait_for("document.querySelector('#makeup-popover .mch-temp-number').value !== '0.3'", timeout=10)
    _click(browser, "[data-mkp-toast] [data-mkp-undo]")
    browser.wait_for("document.querySelector('[data-mkp-own-line]') !== null", timeout=10)
    view = _api(world, "GET", "/api/makeup/gem-b/effective?chat=" + urllib.parse.quote(chat))
    assert view["own_values"] == {"temperature": 0.3}, view["own_values"]


# ---------------------------------------------------------------------------
# Item 5 (screen half) -- persona Rename and Delete; personality Duplicate and Rename
# ---------------------------------------------------------------------------

def _personas(world):
    return {p["name"]: p for p in _api(world, "GET", "/api/persona/personas?agent_id=claude-a")["personas"]}


def _toast_is(browser, words, timeout=10):
    browser.wait_for("(document.querySelector('[data-mkp-toast-text]')||{}).textContent === %s" % _js(words),
                     timeout=timeout)


def test_pd1_rename_panel(world, browser):
    """Rename: the form opens with the name selected, Enter-or-Rename saves, the strip says
    "Renamed Scout to Ranger." and the pick shows Ranger; Undo puts Scout back."""
    _fresh(world)
    _persona(world, "Scout", bind="claude-a")
    _load(browser, world, DESKTOP)
    _new_chat(browser, "Rename chat")
    _open_chip(browser)
    _persona_tab(browser)
    _click(browser, '[data-pp-row="persona"] [data-pp-rename-open="persona"]')
    _wait(browser, '[data-pp-rename="persona"] [data-pp-rename-name]')
    _shot(browser, "persona-rename-1280", "#makeup-popover")
    _type(browser, "[data-pp-rename-name]", "Ranger")
    _click(browser, "[data-pp-rename-save]")
    _toast_is(browser, "Renamed Scout to Ranger.")
    browser.wait_for("(function(){var s=document.querySelector('[data-pp-pick]');"
                     "return s && s.options[s.selectedIndex].text === 'Ranger';})()", timeout=10)
    assert "Ranger" in _personas(world) and "Scout" not in _personas(world)
    _click(browser, "[data-mkp-toast] [data-mkp-undo]")
    browser.wait_for("(function(){var s=document.querySelector('[data-pp-pick]');"
                     "return s && s.options[s.selectedIndex].text === 'Scout';})()", timeout=10)
    assert "Scout" in _personas(world)


def test_pd1_rename_taken_panel(world, browser):
    """A name taken: refused in the form with the server's words, the typed name kept,
    nothing renamed."""
    _fresh(world)
    _persona(world, "Scout", bind="claude-a")
    _persona(world, "Ranger")
    _load(browser, world, DESKTOP)
    _new_chat(browser, "Taken chat")
    _open_chip(browser)
    _persona_tab(browser)
    _click(browser, '[data-pp-rename-open="persona"]')
    _wait(browser, "[data-pp-rename-name]")
    _type(browser, "[data-pp-rename-name]", "Ranger")
    _click(browser, "[data-pp-rename-save]")
    _wait(browser, "[data-pp-rename-error]")
    assert _text(browser, "[data-pp-rename-error]"), "no words"
    assert browser.eval("document.querySelector('[data-pp-rename-name]').value") == "Ranger"
    assert set(_personas(world)) == {"Scout", "Ranger"}


def test_pd1_delete_words(world, browser):
    """Delete a persona in use: it asks first with the server's words naming who uses it and
    the chats by name; Delete anyway moves it to the trash -- "Moved Scout to the trash." --
    and Undo brings it back."""
    _fresh(world)
    scout = _persona(world, "Scout", bind="claude-a")
    _load(browser, world, DESKTOP)
    _new_chat(browser, "Scout chat")
    chat = browser.eval("window.currentChat")
    assert _api(world, "POST", "/api/chat-model-choice", {"chat": chat, "agent_id": "claude-a",
                                                         "persona": scout["id"]}).get("ok") is not False
    _open_chip(browser)
    _persona_tab(browser)
    _click(browser, '[data-pp-row="persona"] [data-pp-delete]')
    _wait(browser, "[data-pp-del-ask]")
    words = _text(browser, "[data-pp-del-words]")
    assert words.startswith("Scout is in use by Claude, 1 chat. Delete it anyway?"), words
    assert _text(browser, "[data-pp-del-chats]") == "Chats using it: %s." % chat[:-len(".json")]
    assert "Scout" in _personas(world)          # nothing deleted before the answer
    _shot(browser, "persona-delete-ask-1280", "#makeup-popover")
    _click(browser, "[data-pp-del-yes]")
    _toast_is(browser, "Moved Scout to the trash.")
    assert "Scout" not in _personas(world)
    _click(browser, "[data-mkp-toast] [data-mkp-undo]")
    browser.wait_for("document.querySelector('[data-mkp-toast-text]') === null || "
                     "document.querySelector('[data-mkp-toast-text]').textContent.indexOf('could not') === -1", timeout=10)
    deadline = time.time() + 10
    while "Scout" not in _personas(world) and time.time() < deadline:
        time.sleep(0.2)
    assert "Scout" in _personas(world)


def test_pd1_delete_keep_it(world, browser):
    """Keep it: the ask closes and the persona stays."""
    _fresh(world)
    _persona(world, "Scout", bind="claude-a")
    _load(browser, world, DESKTOP)
    _new_chat(browser, "Keep chat")
    _open_chip(browser)
    _persona_tab(browser)
    _click(browser, '[data-pp-row="persona"] [data-pp-delete]')
    _wait(browser, "[data-pp-del-ask]")
    _click(browser, "[data-pp-del-no]")
    browser.wait_for("document.querySelector('[data-pp-del-ask]') === null", timeout=10)
    assert "Scout" in _personas(world)


def test_pd1_personality_dup_rename_panel(world, browser):
    """A personality: Duplicate makes a copy with Undo; Rename (the person's own file) renames
    it, the select shows the new name."""
    _fresh(world)
    _persona(world, "Scout", bind="claude-a")
    _write(os.path.join(world["home"], "personalities", "calm.md"), "---\nname: Calm\n---\n\nSlow and kind.\n")
    _load(browser, world, DESKTOP)
    _new_chat(browser, "Pers chat")
    _open_chip(browser)
    _persona_tab(browser)
    _wait(browser, "[data-pp-pers]")
    _choose(browser, "[data-pp-pers]", "calm")
    _wait(browser, '[data-pp-pers-dup="calm"]')
    _click(browser, '[data-pp-pers-dup="calm"]')
    browser.wait_for("(document.querySelector('[data-mkp-toast-text]')||{}).textContent && "
                     "document.querySelector('[data-mkp-toast-text]').textContent.indexOf(', a copy of Calm.') !== -1",
                     timeout=10)
    names = [e["name"] for e in _api(world, "GET", "/api/persona/personalities")["entries"]]
    assert len([n for n in names if n.startswith("Calm")]) == 2, names
    _click(browser, '[data-pp-rename-open="personalities"]')
    _wait(browser, '[data-pp-rename="personalities"] [data-pp-rename-name]')
    _type(browser, "[data-pp-rename-name]", "Calmer")
    _click(browser, "[data-pp-rename-save]")
    _toast_is(browser, "Renamed Calm to Calmer.")
    browser.wait_for("(function(){var s=document.querySelector('[data-pp-pers]');"
                     "return s && s.options[s.selectedIndex].text.indexOf('Calmer') === 0;})()", timeout=10)
    _shot(browser, "personality-actions-1280", "#makeup-popover")


# ---------------------------------------------------------------------------
# The phone, 390 wide: the scope line and its two buttons, Rename / Delete, 44 px targets
# ---------------------------------------------------------------------------

_HEIGHTS = r"""
(function(sels){ var out = {};
  sels.forEach(function(s){ var n = document.querySelector(s);
    out[s] = n ? Math.round(n.getBoundingClientRect().height) : null; });
  return out; })(%s)
"""


def test_pd1_phone_targets(world, browser):
    """At 390: the own-settings line with its two buttons, the scope switch, Rename and
    Delete -- each a 44 px target, each on screen -- and no sideways scroll in the sheet."""
    _fresh(world)
    _persona(world, "Scout", bind="claude-a")
    _load(browser, world, PHONE)
    _new_chat(browser, "Phone chat")
    chat = browser.eval("window.currentChat")
    assert _api(world, "POST", "/api/chat-model-choice", {"chat": chat, "agent_id": "claude-a",
                                                         "effort": "low"}).get("ok") is not False
    browser.eval("document.getElementById('hr-bar-model').click()")
    _wait(browser, '#hr-sheet-body [data-mkp][data-ready="1"]', timeout=20)
    _wait(browser, "#hr-sheet-body [data-mkp-own-line]")
    assert _text(browser, "#hr-sheet-body [data-mkp-own-line]") == "This chat has its own settings: effort."
    sels = ['#hr-sheet-body [data-mkp-scope-pick="chat"]', '#hr-sheet-body [data-mkp-scope-pick="profile"]',
            "#hr-sheet-body [data-mkp-make-defaults]", "#hr-sheet-body [data-mkp-reset]"]
    tall = browser.eval(_HEIGHTS % _js(sels))
    assert all(v is not None and v >= 44 for v in tall.values()), tall
    # the Model rows (effort's list included) never scroll the sheet sideways
    _wait(browser, "#hr-sheet-body .mch-row-effort .cog-effort-options")
    wide = browser.eval("(function(){var b=document.getElementById('hr-sheet-body');"
                        "return [b.scrollWidth, b.clientWidth];})()")
    assert wide[0] <= wide[1] + 1, wide
    _shot(browser, "phone-own-line-390", "#hr-phone-sheet")
    _click(browser, '#hr-sheet-body [data-mkp-acc="who"]')
    _wait(browser, '#hr-sheet-body [data-pp][data-pp-ready="1"]')
    sels = ['#hr-sheet-body [data-pp-rename-open="persona"]', "#hr-sheet-body [data-pp-delete]"]
    browser.eval("document.querySelector(%s).scrollIntoView({block: 'center'})" % _js(sels[0]))
    tall = browser.eval(_HEIGHTS % _js(sels))
    assert all(v is not None and v >= 44 for v in tall.values()), tall
    _shot(browser, "phone-persona-actions-390", "#hr-phone-sheet")
    _click(browser, sels[1])
    _wait(browser, "#hr-sheet-body [data-pp-del-ask]")
    browser.eval("document.querySelector('#hr-sheet-body [data-pp-del-ask]').scrollIntoView({block: 'center'})")
    tall = browser.eval(_HEIGHTS % _js(["#hr-sheet-body [data-pp-del-yes]", "#hr-sheet-body [data-pp-del-no]"]))
    assert all(v is not None and v >= 44 for v in tall.values()), tall
    _shot(browser, "phone-delete-ask-390", "#hr-phone-sheet")
    _click(browser, "#hr-sheet-body [data-pp-del-no]")
