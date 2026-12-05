"""aimakeup part b1 -- the store behind the make-up panel.

Plan: docs/PLANS/ide-chat-experience/2026-11-27-aimakeup-build-your-ai-from-five-layers.md
("Part b build, sliced" and "Inputs and their classes (part b1)"; every test named in
that table is here under its own name, the extra ones are named for what they prove).
"""
from __future__ import annotations

import io
import json
import os
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

from server.engine_rebuild.makeup import store as store_mod
from server.engine_rebuild.makeup.store import MakeupRefused

OWNER = "mk-01"
OTHER = "mk-02"


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

class _Handler:
    def __init__(self, path, body=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not None else b"")
        self.path = path
        self.headers = {"Content-Length": str(len(data))}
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


def _call(verb, path, body=None, raw=None):
    from server import routes
    h = _Handler(path, body, raw)
    handled = {"GET": routes.dispatch_get, "POST": routes.dispatch_post,
               "DELETE": routes.dispatch_delete}[verb](h)
    return handled, h


class _Roster:
    """The agent manager's one read the make-up routes use."""

    def __init__(self, agents):
        self.agents = {a["id"]: a for a in agents}

    def get_agent(self, agent_id):
        return self.agents.get(agent_id)


@pytest.fixture
def relay(tmp_path, monkeypatch):
    from server.routes.shared_state import state
    path = tmp_path / "relay"
    path.mkdir()
    monkeypatch.setattr(state, "relay_dir", str(path))
    return path


@pytest.fixture
def chats(tmp_path, monkeypatch):
    """A workspace with one chat ("c1.json", uuid u1) and the server pointed at it."""
    from server.routes.shared_state import state
    folder = tmp_path / "ws" / "chats"
    folder.mkdir(parents=True)
    (folder / "c1.json").write_text(json.dumps({"chat_uuid": "u1", "messages": []}),
                                    encoding="utf-8")
    (folder / "c2.json").write_text(json.dumps({"chat_uuid": "u2", "messages": []}),
                                    encoding="utf-8")
    monkeypatch.setattr(state, "chats_dir", str(folder))
    return folder


@pytest.fixture
def diary_folder(tmp_path):
    path = tmp_path / "my-diary"
    path.mkdir()
    return path


def _prompts(relay_dir):
    from server.engine_rebuild.makeup.prompts import PromptStore
    return PromptStore(str(relay_dir))


def _prompts_file(relay: Path) -> Path:
    return relay / "prompts.json"


def _profile(makeup=None, **extra):
    params = {} if makeup is None else {"makeup": makeup}
    return {"id": OWNER, "name": "Claude", "parameters": params, **extra}


# ---------------------------------------------------------------------------
# 3, 4, 10: the personal-prompts library
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["", "   \n\t", None, 5])
def test_b1_prompt_empty_refused(relay, text):
    from server.engine_rebuild.makeup import prompts as pm
    store = _prompts(relay)
    with pytest.raises(MakeupRefused) as refused:
        store.add({"name": "Mine", "text": text})
    assert str(refused.value) in (pm.PROMPT_EMPTY, pm.PROMPT_NOT_TEXT)
    assert not _prompts_file(relay).exists()          # nothing stored
    # the neighbour: one character of text is a prompt
    assert store.add({"name": "Mine", "text": "x"})["text"] == "x"
    # an update to empty text is refused too, and the saved text stands
    pid = store.list()[0]["id"]
    with pytest.raises(MakeupRefused):
        store.update(pid, {"text": "  "})
    assert store.get(pid)["text"] == "x"


def test_b1_prompt_over_limit_refused(relay):
    from server.engine_rebuild.makeup import prompts as pm
    store = _prompts(relay)
    with pytest.raises(MakeupRefused) as refused:
        store.add({"name": "Big", "text": "y" * 50_001, "source_name": "big.md"})
    assert "50,000" in str(refused.value) and "50,001" in str(refused.value)
    assert str(refused.value) == pm.prompt_too_long(50_001)
    assert not _prompts_file(relay).exists()
    # the neighbour: exactly at the limit is kept whole
    entry = store.add({"name": "Big", "text": "y" * 50_000, "source_name": "big.md"})
    assert len(store.get(entry["id"])["text"]) == 50_000
    # a re-import over the limit is refused and the stored copy stands
    with pytest.raises(MakeupRefused):
        store.update(entry["id"], {"text": "z" * 50_001, "source_name": "big.md"})
    assert store.get(entry["id"])["text"] == "y" * 50_000


@pytest.mark.parametrize("bad_bytes", [b"{torn", b"[1, 2]", b'{"prompts": 5}', b"\xff\xfe\x00"])
def test_b1_prompts_corrupt_kept(relay, bad_bytes):
    from server.engine_rebuild.makeup import prompts as pm
    _prompts_file(relay).write_bytes(bad_bytes)
    store = _prompts(relay)
    assert store.list() == [] and store.corrupt is True
    assert store.get("anything") is None
    handled, h = _call("GET", "/api/prompts")
    assert handled and h.status == 503 and h.reply()["error"] == pm.PROMPTS_DAMAGED
    assert _prompts_file(relay).read_bytes() == bad_bytes        # never wiped by a read
    # a save keeps the damaged file beside the new list, byte for byte
    store.add({"name": "Fresh", "text": "Start again."})
    aside = [p for p in relay.iterdir() if p.name.startswith("prompts.json.corrupt-")]
    assert len(aside) == 1 and aside[0].read_bytes() == bad_bytes
    assert [e["name"] for e in _prompts(relay).list()] == ["Fresh"]


def test_b1_damaged_library_is_said_for_a_picked_prompt(relay):
    """Spec review finding 1: a damaged library never silently swaps the person's
    picked prompt for ours -- the panel's data says the file is damaged."""
    from server.engine_rebuild.makeup import prompts as pm
    from server.engine_rebuild.makeup.resolve import effective_makeup
    entry = _prompts(relay).add({"name": "Alone", "text": "Only my words."})
    record = _profile({"prompt": {"mode": "replace", "prompt_id": entry["id"], "off": True}})
    _prompts_file(relay).write_bytes(b"{ not json")
    assert effective_makeup(record, str(relay))["prompt_missing"] == pm.PROMPTS_DAMAGED


def test_b1_prompts_unreadable_is_503_never_empty(relay, monkeypatch):
    from server.engine_rebuild.makeup import prompts as pm
    _prompts(relay).add({"name": "Mine", "text": "Keep me."})
    real = Path.read_bytes

    def locked(self):
        if self.name == "prompts.json":
            raise PermissionError("held open")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", locked)
    handled, h = _call("GET", "/api/prompts")
    assert h.status == 503 and h.reply()["error"] == pm.PROMPTS_UNREADABLE
    with pytest.raises(MakeupRefused) as refused:
        _prompts(relay).add({"name": "Other", "text": "x"})
    assert str(refused.value) == pm.PROMPTS_UNREADABLE
    monkeypatch.setattr(Path, "read_bytes", real)
    assert [e["name"] for e in _prompts(relay).list()] == ["Mine"]


def test_b1_personalities_unreadable_is_503(relay, monkeypatch):
    real = Path.read_bytes

    def locked(self):
        if self.name == "personalities.json":
            raise PermissionError("held open")
        return real(self)

    (relay / "personalities.json").write_text('{"personalities": []}', encoding="utf-8")
    monkeypatch.setattr(Path, "read_bytes", locked)
    handled, h = _call("GET", "/api/personalities")
    assert h.status == 503 and h.reply()["error"] == store_mod.LIBRARY_UNREADABLE_REFUSAL


def test_b1_prompts_two_writers(relay):
    errors = []

    def save(n):
        try:
            _prompts(relay).add({"name": f"P{n}", "text": f"text {n}"})
        except BaseException as exc:   # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=save, args=(n,)) for n in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    names = sorted(e["name"] for e in _prompts(relay).list())
    assert names == sorted(f"P{n}" for n in range(12))
    assert len({e["id"] for e in _prompts(relay).list()}) == 12
    assert [p.name for p in relay.iterdir()] == ["prompts.json"]   # no torn temp left


def test_b1_prompts_atomic(relay, monkeypatch):
    from server.engine_rebuild.makeup import prompts as pm
    _prompts(relay).add({"name": "Old", "text": "Old words."})
    before = _prompts_file(relay).read_bytes()

    def refuse(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", refuse)
    with pytest.raises(MakeupRefused) as refused:
        _prompts(relay).add({"name": "New", "text": "New words."})
    assert str(refused.value) == pm.PROMPT_SAVE_FAILED
    assert _prompts_file(relay).read_bytes() == before            # the old file whole
    assert [p.name for p in relay.iterdir()] == ["prompts.json"]  # the temp removed


def test_b1_prompt_words():
    from server.engine_rebuild.makeup import prompts as pm
    sentences = [pm.PROMPTS_UNREADABLE, pm.PROMPTS_DAMAGED, pm.PROMPT_EMPTY, pm.PROMPT_NOT_TEXT,
                 pm.PROMPT_SAVE_FAILED, pm.PROMPT_GONE, pm.PROMPTS_FULL, pm.BAD_PROMPT_ID,
                 pm.prompt_too_long(60_000), pm.no_such_prompt("p-1")]
    for s in sentences:
        assert isinstance(s, str) and s.endswith(".") and "Traceback" not in s, s
    assert "50,000" in pm.prompt_too_long(60_000) and "60,000" in pm.prompt_too_long(60_000)
    assert str(pm.MAX_PROMPTS) in pm.PROMPTS_FULL
    # the routes hand the store's sentences on as they are: none is written in a route
    route_src = (Path(__file__).resolve().parents[1] / "server" / "routes"
                 / "makeup_prompts.py").read_text(encoding="utf-8")
    for s in sentences[:8]:
        assert s not in route_src
    assert "characters; the limit" not in route_src


def test_b1_prompt_import_keeps_source_and_time(relay, monkeypatch):
    from server.engine_rebuild.makeup import prompts as pm
    monkeypatch.setattr(pm, "_now", lambda: "2026-12-02T15:00:00Z")
    entry = _prompts(relay).add({"text": "Imported words.", "source_name": "house-style.md"})
    assert entry["source_name"] == "house-style.md"
    assert entry["saved_at"] == "2026-12-02T15:00:00Z"
    assert entry["name"] == "house-style"            # named from the file when no name is given
    assert store_mod.valid_id(entry["id"])
    # a re-import replaces the copy and says when; the name the person gave stands
    _prompts(relay).update(entry["id"], {"name": "House style"})
    monkeypatch.setattr(pm, "_now", lambda: "2026-12-03T09:30:00Z")
    again = _prompts(relay).update(entry["id"], {"text": "New words.", "source_name": "house-style.md"})
    assert again["text"] == "New words." and again["saved_at"] == "2026-12-03T09:30:00Z"
    assert again["name"] == "House style"
    # no path is ever kept: only the name the page sent, cut to its limit
    long_name = "a/b\\" + "n" * 400 + ".md"
    third = _prompts(relay).add({"text": "x", "source_name": long_name})
    assert len(third["source_name"]) <= 255 and "/" not in third["source_name"] \
        and "\\" not in third["source_name"]
    # with neither a name nor a file name, it still gets a plain name
    assert _prompts(relay).add({"text": "x"})["name"] == pm.DEFAULT_PROMPT_NAME


def test_b1_prompts_full(relay, monkeypatch):
    from server.engine_rebuild.makeup import prompts as pm
    monkeypatch.setattr(pm, "MAX_PROMPTS", 2)
    _prompts(relay).add({"name": "A", "text": "a"})
    _prompts(relay).add({"name": "B", "text": "b"})
    with pytest.raises(MakeupRefused):
        _prompts(relay).add({"name": "C", "text": "c"})
    assert len(_prompts(relay).list()) == 2


def test_b1_prompt_ids(relay):
    from server.engine_rebuild.makeup import prompts as pm
    with pytest.raises(MakeupRefused) as refused:
        _prompts(relay).add({"id": "../evil", "name": "X", "text": "x"})
    assert str(refused.value) == pm.BAD_PROMPT_ID
    _prompts(relay).add({"id": "house", "name": "X", "text": "x"})
    with pytest.raises(MakeupRefused):
        _prompts(relay).add({"id": "house", "name": "Y", "text": "y"})
    with pytest.raises(MakeupRefused) as missing:
        _prompts(relay).update("nope", {"text": "y"})
    assert str(missing.value) == pm.no_such_prompt("nope")
    with pytest.raises(MakeupRefused):
        _prompts(relay).delete("nope")
    _prompts(relay).delete("house")
    assert _prompts(relay).list() == []


def test_b1_prompt_routes_round_trip(relay):
    handled, h = _call("POST", "/api/prompts",
                       {"prompt": {"name": "Mine", "text": "Be brief.", "source_name": "a.md"}})
    assert handled and h.status == 200
    entry = h.reply()["prompt"]
    handled, h = _call("GET", "/api/prompts")
    reply = h.reply()
    assert h.status == 200 and reply["prompts"] == [entry]
    assert reply["limit"] == 50_000 and reply["max_prompts"] >= 1
    handled, h = _call("POST", f"/api/prompts/{entry['id']}", {"prompt": {"text": "Be kind."}})
    assert h.status == 200 and h.reply()["prompt"]["text"] == "Be kind."
    handled, h = _call("POST", "/api/prompts", {"prompt": {"name": "Big", "text": "q" * 50_001}})
    assert h.status == 400 and "50,000" in h.reply()["error"]
    handled, h = _call("POST", "/api/prompts", {"prompt": "not an object"})
    assert h.status == 400 and h.reply()["error"].endswith(".")
    handled, h = _call("POST", "/api/prompts", raw=b"{torn")
    assert h.status == 400
    handled, h = _call("DELETE", f"/api/prompts/{entry['id']}")
    assert h.status == 200 and h.reply() == {"ok": True, "deleted": entry["id"]}
    handled, h = _call("GET", "/api/prompts")
    assert h.reply()["prompts"] == []
    # paths that are not these routes are left alone
    for verb, path in (("GET", "/api/promptsx"), ("POST", "/api/prompts/a/b"),
                       ("DELETE", "/api/prompts")):
        handled, h = _call(verb, path, {} if verb != "GET" else None)
        assert handled is False, (verb, path)


def test_b1_prompt_routes_no_relay(monkeypatch):
    from server.routes.shared_state import state
    monkeypatch.setattr(state, "relay_dir", "")
    for verb, path, body in (("GET", "/api/prompts", None),
                             ("POST", "/api/prompts", {"prompt": {"name": "x", "text": "x"}}),
                             ("DELETE", "/api/prompts/p-1", None)):
        handled, h = _call(verb, path, body)
        assert handled and h.status == 503 and h.reply()["error"].endswith("."), (verb, path)


# ---------------------------------------------------------------------------
# 3: the make-up keeps the picked prompt id; the engine reads its text at request time
# ---------------------------------------------------------------------------

def test_b1_prompt_id_round_trips_through_the_save():
    from server.agent_parameter_knobs import merge_universal_knobs
    from server.engine_rebuild.makeup import parse_makeup
    raw = {"prompt": {"mode": "add", "prompt_id": "house", "preset": "pro"}}
    saved = merge_universal_knobs({"makeup": raw}, {})["makeup"]
    assert saved["prompt"]["prompt_id"] == "house" and saved["prompt"]["mode"] == "add"
    assert parse_makeup(saved).prompt.prompt_id == "house"
    # replace with a picked prompt is kept as replace: its text lives in the library
    alone = parse_makeup({"prompt": {"mode": "replace", "prompt_id": "house"}})
    assert alone.prompt.mode == "replace"
    # an id that is not text, or too long, is no pick
    for bad in (5, "x" * 65, ["house"]):
        assert parse_makeup({"prompt": {"mode": "add", "prompt_id": bad}}).prompt.prompt_id == ""
    # and replace with neither text nor an id is still ours (never an empty prompt by accident)
    assert parse_makeup({"prompt": {"mode": "replace", "prompt_id": 5}}).prompt.mode == "ours"


def test_b1_prompt_id_reads_the_library_text(relay):
    from server.engine_rebuild.makeup.resolve import resolve_makeup
    entry = _prompts(relay).add({"name": "House", "text": "Library words.", "source_name": "h.md"})
    record = _profile({"prompt": {"mode": "add", "prompt_id": entry["id"]}})
    made = resolve_makeup(record, str(relay))
    assert made.prompt.mode == "add" and made.prompt.text == "Library words."
    assert made.prompt.source_name == "h.md"
    # an edit in the library reaches the next request: never a frozen copy
    _prompts(relay).update(entry["id"], {"text": "Edited words."})
    assert resolve_makeup(record, str(relay)).prompt.text == "Edited words."


@pytest.mark.parametrize("mode", ["add", "replace"])
def test_b1_prompt_id_deleted(relay, mode):
    from server.engine_rebuild.makeup import prompts as pm
    from server.engine_rebuild.makeup.resolve import effective_makeup, resolve_makeup
    entry = _prompts(relay).add({"name": "Gone", "text": "Soon gone."})
    record = _profile({"prompt": {"mode": mode, "prompt_id": entry["id"], "text": "stale inline",
                                  "preset": "pro"}})
    _prompts(relay).delete(entry["id"])
    made = resolve_makeup(record, str(relay))
    assert made.prompt.mode == "ours" and made.prompt.text == ""     # no prompt of theirs
    assert made.prompt.preset == "pro"                                # our pick stands
    view = effective_makeup(record, str(relay))
    assert view["prompt_missing"] == pm.PROMPT_GONE                   # said once, in the data
    # the neighbour: the id present reads its text, and nothing is said
    live = _prompts(relay).add({"name": "Here", "text": "Here."})
    record["parameters"]["makeup"]["prompt"]["prompt_id"] = live["id"]
    assert resolve_makeup(record, str(relay)).prompt.text == "Here."
    assert effective_makeup(record, str(relay))["prompt_missing"] == ""


def test_b1_prompt_id_library_unreadable_is_ours(relay, monkeypatch):
    """A library that cannot be read at request time is never a crash; the safe floor is ours."""
    from server.engine_rebuild.makeup.resolve import resolve_makeup
    entry = _prompts(relay).add({"name": "Mine", "text": "Mine."})
    record = _profile({"prompt": {"mode": "replace", "prompt_id": entry["id"]}})
    real = Path.read_bytes

    def locked(self):
        if self.name == "prompts.json":
            raise PermissionError("held open")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", locked)
    made = resolve_makeup(record, str(relay))
    assert made.prompt.mode == "ours" and made.prompt.text == ""


def test_b1_prompt_off_with_a_deleted_pick_stays_off(relay):
    """Off with nothing of theirs was the person's deliberate pick; a gone id does not undo it."""
    from server.engine_rebuild.makeup.resolve import resolve_makeup
    record = _profile({"prompt": {"mode": "replace", "off": True, "prompt_id": "gone"}})
    made = resolve_makeup(record, str(relay))
    assert made.prompt.mode == "replace" and made.prompt.off is True and made.prompt.text == ""


def test_b1_inline_prompt_still_reads(relay):
    from server.engine_rebuild.makeup import parse_makeup
    from server.engine_rebuild.makeup.resolve import resolve_makeup
    for raw in ({"prompt": {"mode": "add", "text": "Inline words.", "source_name": "a.md"}},
                {"prompt": {"mode": "replace", "text": "Only mine."}},
                None):
        record = _profile(raw)
        assert resolve_makeup(record, str(relay)) == parse_makeup(raw)
    # the old knob still reads as add
    legacy = {"id": OWNER, "parameters": {"system_prompt_override": "Old knob words."}}
    assert resolve_makeup(legacy, str(relay)) == parse_makeup(None, legacy_override="Old knob words.")
    # no record at all is the default, never a crash
    from server.engine_rebuild.makeup import DEFAULT_MAKEUP
    for odd in (None, 5, {"parameters": "junk"}, {"parameters": {"makeup": "junk"}}):
        assert resolve_makeup(odd, str(relay)) == DEFAULT_MAKEUP


# ---------------------------------------------------------------------------
# 1: saving agent.parameters.makeup through the roster's own save
# ---------------------------------------------------------------------------

@pytest.fixture
def manager(tmp_path):
    from server.agent_manager import AgentManager
    relay_dir = tmp_path / "am-relay"
    relay_dir.mkdir()
    (relay_dir / "roster.json").write_text(json.dumps({"agents": [], "active_agent_id": None}))
    (relay_dir / "roles.json").write_text(json.dumps({"roles": [], "active_role_id": "default"}))
    am = AgentManager(str(relay_dir))
    ok, msg = am.add_agent({"id": OWNER, "name": "Claude", "provider": "anthropic",
                            "model": "claude-opus-5", "api_key": "sk-test",
                            "parameters": {"request_timeout": 120}})
    assert ok, msg
    return am


def test_b1_roster_save_round_trips(manager):
    from server.engine_rebuild.makeup import makeup_to_dict, parse_makeup
    makeup = {"prompt": {"mode": "add", "prompt_id": "house", "preset": "pro"},
              "soul": {"on": True}, "personality": {"on": True, "id": "patient-teacher"},
              "role": {"on": False}}
    params = dict(manager.get_agent(OWNER)["parameters"], makeup=makeup)
    ok, msg = manager.update_agent(OWNER, {"parameters": params})
    assert ok, msg
    saved = manager.get_agent(OWNER)["parameters"]
    assert saved["makeup"] == makeup_to_dict(parse_makeup(makeup))
    assert saved["makeup"]["prompt"]["prompt_id"] == "house"
    assert saved.get("request_timeout") == 120
    # a later knob save that carries the parameters it was given keeps the make-up
    knob = dict(saved, request_timeout=90)
    ok, _ = manager.update_agent(OWNER, {"parameters": knob})
    assert ok and manager.get_agent(OWNER)["parameters"]["makeup"] == saved["makeup"]


# ---------------------------------------------------------------------------
# 5: the role pick per profile
# ---------------------------------------------------------------------------

def test_b1_role_pick_per_profile(manager, tmp_path, monkeypatch):
    """The role pick is the profile's own ``role_id`` (written by update_role); the parser
    reads ``current_role_id`` first, then ``role_id``; ``role.on`` only switches its block."""
    ok, msg = manager.add_agent({"id": OTHER, "name": "Other", "provider": "anthropic",
                                 "model": "claude-opus-5", "api_key": "sk-test"})
    assert ok, msg
    ok, _ = manager.update_agent_role(OWNER, "coder")
    assert ok
    assert manager.get_agent(OWNER)["role_id"] == "coder"
    assert manager.get_agent(OTHER).get("role_id", "default") == "default"
    from server.routes import stream_request_parser as srp
    monkeypatch.setattr(srp.state, "relay_dir", str(tmp_path))
    record = dict(manager.get_agent(OWNER), parameters={"makeup": {"role": {"on": False}}})
    cfg, _ = srp._tools_and_prompt({"agent_id": OWNER, "interaction_mode": "code"}, "hi",
                                   ("anthropic", "claude-opus-5"), record,
                                   {"is_interactive": True}, str(tmp_path))
    assert cfg.role_id == "coder" and cfg.makeup.role.on is False


# ---------------------------------------------------------------------------
# 2 and 6: the per-chat make-up and the seat override
# ---------------------------------------------------------------------------

def _choice():
    from server import chat_model_choice as cmc
    return cmc


def test_b1_chat_falls_back_to_profile(relay, chats):
    from server.engine_rebuild.makeup import parse_makeup
    from server.engine_rebuild.makeup.resolve import resolve_makeup
    record = _profile({"soul": {"on": True}, "personality": {"on": True, "id": "straight-talker"}})
    # no choice file, a choice for another seat, a choice with only a model
    assert resolve_makeup(record, str(relay), str(chats), "c1.json", OWNER) == \
        parse_makeup(record["parameters"]["makeup"])
    _choice().write_choice(str(chats), "c1.json", OTHER, makeup={"soul": {"on": False}})
    _choice().write_choice(str(chats), "c1.json", OWNER, model="claude-opus-5")
    assert resolve_makeup(record, str(relay), str(chats), "c1.json", OWNER) == \
        parse_makeup(record["parameters"]["makeup"])
    # another chat's make-up never reaches this one
    _choice().write_choice(str(chats), "c2.json", OWNER, makeup={"soul": {"on": False}})
    assert resolve_makeup(record, str(relay), str(chats), "c1.json", OWNER).soul.on is True
    # a chat name that is not a chat (traversal, missing) reads the profile
    for odd in ("../c1.json", "nope.json", "", None, 5):
        assert resolve_makeup(record, str(relay), str(chats), odd, OWNER).soul.on is True


@pytest.mark.parametrize("content", ["{torn", "[1]", '{"choices": 5}',
                                     '{"chat_uuid": "u1", "choices": {"mk-01": {"makeup": 5}}}',
                                     '{"chat_uuid": "u1", "choices": {"mk-01": {"makeup": [1]}}}'])
def test_b1_chat_makeup_corrupt(relay, chats, content):
    from server.engine_rebuild.makeup.resolve import resolve_makeup
    path = _choice().choice_file_path(str(chats), "c1.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    record = _profile({"soul": {"on": True}})
    assert resolve_makeup(record, str(relay), str(chats), "c1.json", OWNER).soul.on is True
    # the neighbour: a whole file with a chat make-up is read
    _choice().write_choice(str(chats), "c1.json", OWNER, makeup={"soul": {"on": False}})
    assert resolve_makeup(record, str(relay), str(chats), "c1.json", OWNER).soul.on is False


def test_b1_chat_makeup_unknown_key(relay, chats):
    ok, result = _choice().write_choice(
        str(chats), "c1.json", OWNER,
        makeup={"soul": {"on": True}, "voice": {"on": True}, "prompt": "junk",
                "dreams": {"on": "yes"}})
    assert ok
    stored = result["choices"][OWNER]["makeup"]
    assert set(stored) == {"soul", "dreams"}         # unknown and non-object layers dropped
    assert stored["soul"] == {"on": True} and stored["dreams"] == {"on": False}
    # a make-up that keeps nothing is no chat make-up
    ok, result = _choice().write_choice(str(chats), "c1.json", OWNER, makeup={"voice": 1})
    assert "makeup" not in result["choices"].get(OWNER, {})


def test_b1_chat_makeup_cleared(relay, chats):
    from server.engine_rebuild.makeup.resolve import effective_makeup, resolve_makeup
    record = _profile({"soul": {"on": True}})
    _choice().write_choice(str(chats), "c1.json", OWNER, makeup={"soul": {"on": False}})
    assert resolve_makeup(record, str(relay), str(chats), "c1.json", OWNER).soul.on is False
    assert effective_makeup(record, str(relay), str(chats), "c1.json", OWNER)["differs"] is True
    _choice().write_choice(str(chats), "c1.json", OWNER, makeup=None)
    assert resolve_makeup(record, str(relay), str(chats), "c1.json", OWNER).soul.on is True
    view = effective_makeup(record, str(relay), str(chats), "c1.json", OWNER)
    assert view["differs"] is False and view["chat"] == {}
    # a chat make-up that only repeats the profile does not differ
    _choice().write_choice(str(chats), "c1.json", OWNER, makeup={"soul": {"on": True}})
    assert effective_makeup(record, str(relay), str(chats), "c1.json", OWNER)["differs"] is False


def test_b1_chat_choice_keeps_model(relay, chats):
    cmc = _choice()
    cmc.write_choice(str(chats), "c1.json", OWNER, model="claude-opus-5", effort="high")
    ok, result = cmc.write_choice(str(chats), "c1.json", OWNER, makeup={"soul": {"on": True}})
    entry = result["choices"][OWNER]
    assert entry["model"] == "claude-opus-5" and entry["effort"] == "high"
    ok, result = cmc.write_choice(str(chats), "c1.json", OWNER, effort="medium")
    entry = result["choices"][OWNER]
    assert entry["makeup"] == {"soul": {"on": True}} and entry["effort"] == "medium"
    # the page's bulk model save keeps the make-up and the seat
    cmc.write_choice(str(chats), "c1.json", OWNER, seat_on=True, seat_makeup={"role": {"on": False}})
    ok, result = cmc.write_choices_bulk(str(chats), "c1.json", {OWNER: {"model": "claude-sonnet-5"}})
    entry = result["choices"][OWNER]
    assert entry["model"] == "claude-sonnet-5" and entry["makeup"] == {"soul": {"on": True}}
    assert entry["seat"] == {"on": True, "makeup": {"role": {"on": False}}}
    # clearing the model keeps the make-up; clearing everything drops the entry
    ok, result = cmc.write_choices_bulk(str(chats), "c1.json", {OWNER: None})
    assert result["choices"][OWNER]["makeup"] == {"soul": {"on": True}}
    assert "model" not in result["choices"][OWNER]
    cmc.write_choice(str(chats), "c1.json", OWNER, makeup=None, seat_makeup=None, seat_on=False)
    assert OWNER not in cmc.read_choices(str(chats), "c1.json")["choices"]
    # a remade chat (new uuid) starts fresh: no make-up carried over
    cmc.write_choice(str(chats), "c1.json", OWNER, makeup={"soul": {"on": True}})
    (chats / "c1.json").write_text(json.dumps({"chat_uuid": "u9", "messages": []}), encoding="utf-8")
    assert cmc.read_choices(str(chats), "c1.json")["choices"] == {}


def test_b1_seat_override_off(relay, chats):
    from server.engine_rebuild.makeup.resolve import resolve_makeup
    record = _profile({"personality": {"on": True, "id": "patient-teacher"}})
    _choice().write_choice(str(chats), "c1.json", OWNER, seat_on=False,
                           seat_makeup={"personality": {"on": True, "id": "playful-gamer"}})
    made = resolve_makeup(record, str(relay), str(chats), "c1.json", OWNER)
    assert made.personality.id == "patient-teacher"           # off: the Settings profile
    _choice().write_choice(str(chats), "c1.json", OWNER, seat_on=True)
    made = resolve_makeup(record, str(relay), str(chats), "c1.json", OWNER)
    assert made.personality.id == "playful-gamer"             # on: this seat's own pick


def test_b1_seat_override_kept_when_off(relay, chats):
    cmc = _choice()
    cmc.write_choice(str(chats), "c1.json", OWNER, seat_on=True,
                     seat_makeup={"soul": {"on": True}, "role": {"on": False}})
    cmc.write_choice(str(chats), "c1.json", OWNER, seat_on=False)
    seat = cmc.read_choices(str(chats), "c1.json")["choices"][OWNER]["seat"]
    assert seat == {"on": False, "makeup": {"soul": {"on": True}, "role": {"on": False}}}
    cmc.write_choice(str(chats), "c1.json", OWNER, seat_on=True)
    seat = cmc.read_choices(str(chats), "c1.json")["choices"][OWNER]["seat"]
    assert seat["on"] is True and seat["makeup"] == {"soul": {"on": True}, "role": {"on": False}}


def test_b1_makeup_resolution_order(relay, chats):
    """chat over seat (only while its override is on) over profile over the default."""
    from server.engine_rebuild.makeup.resolve import effective_makeup, resolve_makeup
    record = _profile({"soul": {"on": False}, "dreams": {"on": True},
                       "personality": {"on": True, "id": "patient-teacher"}})
    _choice().write_choice(str(chats), "c1.json", OWNER, seat_on=True,
                           seat_makeup={"soul": {"on": True},
                                        "personality": {"on": True, "id": "playful-gamer"}})
    _choice().write_choice(str(chats), "c1.json", OWNER,
                           makeup={"personality": {"on": True, "id": "straight-talker"}})
    made = resolve_makeup(record, str(relay), str(chats), "c1.json", OWNER)
    assert made.personality.id == "straight-talker"   # chat beats seat and profile
    assert made.soul.on is True                       # seat beats profile
    assert made.dreams.on is True                     # profile beats the default
    assert made.role.on is True                       # the default where nobody chose
    view = effective_makeup(record, str(relay), str(chats), "c1.json", OWNER)
    assert view["from"] == {"prompt": "default", "soul": "seat", "dreams": "profile",
                            "personality": "chat", "role": "default"}
    # the seat's override off: its picks no longer apply, the chat's still do
    _choice().write_choice(str(chats), "c1.json", OWNER, seat_on=False)
    made = resolve_makeup(record, str(relay), str(chats), "c1.json", OWNER)
    assert made.soul.on is False and made.personality.id == "straight-talker"


def test_b1_parser_reads_chat_makeup(relay, chats, tmp_path):
    """The real entry: the request parser threads the chat's make-up into the prompt config."""
    from server.routes import stream_request_parser as srp
    record = _profile({"soul": {"on": True}})
    _choice().write_choice(str(chats), "c1.json", OWNER, makeup={"soul": {"on": False},
                                                                 "role": {"on": False}})

    def parsed(chat):
        cfg, _ = srp._tools_and_prompt(
            {"agent_id": OWNER, "interaction_mode": "code", "chat": chat}, "hi",
            ("anthropic", "claude-opus-5"), record, {"is_interactive": True}, str(tmp_path))
        return cfg.makeup

    assert parsed("c1.json").soul.on is False and parsed("c1.json").role.on is False
    assert parsed("c2.json").soul.on is True and parsed("c2.json").role.on is True


def test_b1_chat_choice_route_makeup(relay, chats):
    handled, h = _call("POST", "/api/chat-model-choice",
                       {"chat": "c1.json", "agent_id": OWNER, "makeup": {"soul": {"on": True}}})
    assert handled and h.status == 200
    assert h.reply()["choices"][OWNER]["makeup"] == {"soul": {"on": True}}
    handled, h = _call("POST", "/api/chat-model-choice",
                       {"chat": "c1.json", "agent_id": OWNER, "seat_override": True,
                        "seat_makeup": {"role": {"on": False}}})
    assert h.status == 200
    assert h.reply()["choices"][OWNER]["seat"] == {"on": True, "makeup": {"role": {"on": False}}}
    handled, h = _call("POST", "/api/chat-model-choice",
                       {"chat": "c1.json", "agent_id": OWNER, "seat_override": "yes"})
    assert h.status == 400 and h.reply()["error"] == store_mod.SEAT_SWITCH_NOT_BOOL
    handled, h = _call("POST", "/api/chat-model-choice",
                       {"chat": "c1.json", "agent_id": OWNER, "makeup": "junk"})
    assert h.status == 400 and h.reply()["error"] == store_mod.CHAT_MAKEUP_NOT_OBJECT
    handled, h = _call("GET", "/api/chat-model-choice?chat=c1.json")
    assert h.reply()["choices"][OWNER]["makeup"] == {"soul": {"on": True}}
    # clearing: Back to the profile
    handled, h = _call("POST", "/api/chat-model-choice",
                       {"chat": "c1.json", "agent_id": OWNER, "makeup": None})
    assert h.status == 200 and "makeup" not in h.reply()["choices"][OWNER]


def test_b1_effective_route(relay, chats, monkeypatch):
    from server.routes.shared_state import state
    record = _profile({"soul": {"on": True}})
    monkeypatch.setattr(state, "get_agent_manager", lambda _r=None: _Roster([record]),
                        raising=False)
    _choice().write_choice(str(chats), "c1.json", OWNER, makeup={"soul": {"on": False}})
    handled, h = _call("GET", f"/api/makeup/{OWNER}/effective?chat=c1.json")
    assert handled and h.status == 200
    reply = h.reply()
    assert reply["makeup"]["soul"] == {"on": False} and reply["from"]["soul"] == "chat"
    assert reply["profile"]["soul"] == {"on": True} and reply["differs"] is True
    assert reply["chat"] == {"soul": {"on": False}} and reply["seat"] == {"on": False, "makeup": {}}
    handled, h = _call("GET", f"/api/makeup/{OWNER}/effective")
    assert h.status == 200 and h.reply()["from"]["soul"] == "profile"
    handled, h = _call("GET", "/api/makeup/nobody/effective")
    assert h.status == 404 and h.reply()["error"] == store_mod.NO_SUCH_PROFILE


# ---------------------------------------------------------------------------
# 8: the AI's last edit of the soul or the dreams, and its Undo
# ---------------------------------------------------------------------------

def _ai_tool_write(relay, kind, text, owner=OWNER):
    """The AI's make-up tool, through its real execute."""
    from server.engine_rebuild.tool_base import ToolContext
    from server.engine_rebuild.tools.makeup_write import MakeupWriteTool
    ctx = ToolContext(session_id="b1-s", agent_id=owner, working_dir=str(relay),
                      makeup_agent_id=owner)
    # persona c1: the tool's soul and dreams half records the Undo
    with patch("server.engine_rebuild.tools.makeup_write_docs.record_store_edit"):
        result = MakeupWriteTool().execute({"action": f"edit_{kind}", "text": text}, ctx)
    assert not result.is_error, result.content
    return result


def test_b1_ai_undo_nothing(relay):
    with pytest.raises(MakeupRefused) as refused:
        store_mod.undo_ai_edit(str(relay), OWNER, "soul")
    assert str(refused.value) == store_mod.ai_undo_nothing("soul")
    # a person's own save is not the AI's edit: still nothing to undo
    store_mod.write_doc(str(relay), OWNER, "soul", "Mine.")
    with pytest.raises(MakeupRefused):
        store_mod.undo_ai_edit(str(relay), OWNER, "soul")
    assert store_mod.read_doc(str(relay), OWNER, "soul") == "Mine."
    # a torn record is nothing to undo, never a crash
    _ai_tool_write(relay, "soul", "AI words.")
    record = store_mod.ai_edit_path(str(relay), OWNER, "soul")
    record.write_text("{torn", encoding="utf-8")
    assert store_mod.read_ai_edit(str(relay), OWNER, "soul") is None
    with pytest.raises(MakeupRefused):
        store_mod.undo_ai_edit(str(relay), OWNER, "soul")
    assert store_mod.read_doc(str(relay), OWNER, "soul") == "AI words."


def test_b1_ai_undo_restores(relay):
    store_mod.write_doc(str(relay), OWNER, "soul", "Person's soul.\r\nLine two.")
    _ai_tool_write(relay, "soul", "AI soul.")
    edit = store_mod.read_ai_edit(str(relay), OWNER, "soul")
    assert edit["before"] == "Person's soul.\r\nLine two." and edit["after"] == "AI soul."
    assert store_mod.undo_ai_edit(str(relay), OWNER, "soul") == store_mod.AI_UNDO_DONE
    assert store_mod.read_doc(str(relay), OWNER, "soul") == "Person's soul.\r\nLine two."
    assert store_mod.read_ai_edit(str(relay), OWNER, "soul") is None   # undone once
    with pytest.raises(MakeupRefused):
        store_mod.undo_ai_edit(str(relay), OWNER, "soul")
    # an AI edit of an empty document undoes to empty; the other profile is untouched
    _ai_tool_write(relay, "dreams", "AI dreams.", owner=OTHER)
    _ai_tool_write(relay, "dreams", "Mine too.")
    store_mod.undo_ai_edit(str(relay), OTHER, "dreams")
    assert store_mod.read_doc(str(relay), OTHER, "dreams") == ""
    assert store_mod.read_doc(str(relay), OWNER, "dreams") == "Mine too."


def test_b1_ai_undo_refuses_changed_since(relay):
    store_mod.write_doc(str(relay), OWNER, "soul", "Before.")
    _ai_tool_write(relay, "soul", "AI after.")
    store_mod.write_doc(str(relay), OWNER, "soul", "AI after. And the person's line.")
    with pytest.raises(MakeupRefused) as refused:
        store_mod.undo_ai_edit(str(relay), OWNER, "soul")
    assert str(refused.value) == store_mod.ai_undo_changed("soul")
    assert store_mod.read_doc(str(relay), OWNER, "soul") == "AI after. And the person's line."
    # one character changed is a change
    store_mod.write_doc(str(relay), OWNER, "soul", "AI after")
    with pytest.raises(MakeupRefused):
        store_mod.undo_ai_edit(str(relay), OWNER, "soul")
    # put back exactly what the AI left: the undo works again
    store_mod.write_doc(str(relay), OWNER, "soul", "AI after.")
    store_mod.undo_ai_edit(str(relay), OWNER, "soul")
    assert store_mod.read_doc(str(relay), OWNER, "soul") == "Before."


def test_b1_ai_undo_latest_only(relay):
    store_mod.write_doc(str(relay), OWNER, "dreams", "One.")
    _ai_tool_write(relay, "dreams", "Two.")
    _ai_tool_write(relay, "dreams", "Three.")
    edit = store_mod.read_ai_edit(str(relay), OWNER, "dreams")
    assert edit["before"] == "Two." and edit["after"] == "Three."
    store_mod.undo_ai_edit(str(relay), OWNER, "dreams")
    assert store_mod.read_doc(str(relay), OWNER, "dreams") == "Two."


def test_b1_ai_undo_words():
    sentences = [store_mod.AI_UNDO_DONE, store_mod.ai_undo_changed("soul"),
                 store_mod.ai_undo_nothing("dreams")]
    assert store_mod.AI_UNDO_DONE == "The AI's last edit was undone."
    assert "changed since the AI's last edit" in store_mod.ai_undo_changed("soul")
    assert "left as it is" in store_mod.ai_undo_changed("soul")
    for s in sentences:
        assert s.endswith(".") and "Traceback" not in s
    route_src = (Path(__file__).resolve().parents[1] / "server" / "routes"
                 / "makeup.py").read_text(encoding="utf-8")
    assert store_mod.AI_UNDO_DONE not in route_src
    assert "has changed since the AI's last edit" not in route_src
    assert "There is no edit by the AI" not in route_src


def test_b1_ai_undo_route(relay):
    store_mod.write_doc(str(relay), OWNER, "soul", "Before.")
    _ai_tool_write(relay, "soul", "AI after.")
    handled, h = _call("GET", f"/api/makeup/{OWNER}/doc/soul")
    edit = h.reply()["ai_edit"]
    assert edit["before"] == "Before." and edit["undoable"] is True and edit["at"]
    handled, h = _call("POST", f"/api/makeup/{OWNER}/doc/soul/undo-ai", {})
    assert handled and h.status == 200
    assert h.reply() == {"ok": True, "agent_id": OWNER, "kind": "soul",
                         "text": "Before.", "message": store_mod.AI_UNDO_DONE}
    handled, h = _call("GET", f"/api/makeup/{OWNER}/doc/soul")
    assert h.reply()["ai_edit"] is None
    handled, h = _call("POST", f"/api/makeup/{OWNER}/doc/soul/undo-ai", {})
    assert h.status == 409 and h.reply()["error"] == store_mod.ai_undo_nothing("soul")
    # changed since: shown as not undoable, and refused in words
    _ai_tool_write(relay, "soul", "AI again.")
    store_mod.write_doc(str(relay), OWNER, "soul", "The person's own.")
    handled, h = _call("GET", f"/api/makeup/{OWNER}/doc/soul")
    assert h.reply()["ai_edit"]["undoable"] is False
    handled, h = _call("POST", f"/api/makeup/{OWNER}/doc/soul/undo-ai", {})
    assert h.status == 409 and h.reply()["error"] == store_mod.ai_undo_changed("soul")
    handled, h = _call("POST", f"/api/makeup/{OWNER}/doc/diary/undo-ai", {})
    assert h.status == 400


# ---------------------------------------------------------------------------
# 7: the diary per profile
# ---------------------------------------------------------------------------

def _diary():
    from server.engine_rebuild.makeup import diary
    return diary


def test_b1_diary_global_carried(relay, diary_folder):
    d = _diary()
    d.set_diary(str(relay), True, str(diary_folder))          # the old global setting
    for owner in (OWNER, OTHER, "never-saved"):
        assert d.read_diary(str(relay), owner) == {"on": True, "folder": str(diary_folder)}
        assert d.diary_ready(str(relay), owner) == str(diary_folder)
    # one profile saves its own: the others still read the global one
    d.set_diary(str(relay), False, None, agent_id=OWNER)
    assert d.read_diary(str(relay), OWNER) == {"on": False, "folder": str(diary_folder)}
    assert d.read_diary(str(relay), OTHER)["on"] is True
    assert d.read_diary(str(relay)) == {"on": True, "folder": str(diary_folder)}
    # the global save keeps every profile's own
    d.set_diary(str(relay), False, str(diary_folder))
    assert d.read_diary(str(relay), OWNER) == {"on": False, "folder": str(diary_folder)}


def test_b1_diary_per_profile(relay, diary_folder, tmp_path):
    d = _diary()
    other_folder = tmp_path / "other-diary"
    other_folder.mkdir()
    d.set_diary(str(relay), True, str(diary_folder), agent_id=OWNER)
    d.set_diary(str(relay), True, str(other_folder), agent_id=OTHER)
    assert d.read_diary(str(relay), OWNER)["folder"] == str(diary_folder)
    assert d.read_diary(str(relay), OTHER)["folder"] == str(other_folder)
    assert d.read_diary(str(relay)) == {"on": False, "folder": ""}     # the global left off
    assert d.diary_ready(str(relay), "third") is None
    # the tool is offered (some diary is ready) and writes into the calling profile's folder
    from server.engine_rebuild.tool_base import ToolContext
    from server.engine_rebuild.tools.diary_write import DiaryWriteTool
    tool = DiaryWriteTool()
    assert tool.is_enabled() is True
    for owner, folder in ((OWNER, diary_folder), (OTHER, other_folder)):
        ctx = ToolContext(session_id="b1", agent_id=owner, working_dir=str(tmp_path),
                          makeup_agent_id=owner)
        assert tool.validate({"text": f"From {owner}."}, ctx).result
        assert not tool.execute({"text": f"From {owner}."}, ctx).is_error
        assert any(f"From {owner}." in p.read_text(encoding="utf-8") for p in folder.rglob("*.md"))
    # a profile with no diary of its own (global off) is refused in words, nothing written
    ctx = ToolContext(session_id="b1", agent_id="third", working_dir=str(tmp_path),
                      makeup_agent_id="third")
    vr = tool.validate({"text": "x"}, ctx)
    assert not vr.result and vr.message == "The diary is switched off, so nothing was written."
    assert tool.execute({"text": "x"}, ctx).is_error


def test_b1_diary_offered_per_profile(relay, diary_folder, tmp_path):
    """The real entry: the parser offers diary_write only to a profile whose diary is ready."""
    from server.routes import stream_request_parser as srp
    _diary().set_diary(str(relay), True, str(diary_folder), agent_id=OWNER)

    def offered(record_id):
        cfg, schemas = srp._tools_and_prompt(
            {"agent_id": record_id, "interaction_mode": "code"}, "hi",
            ("anthropic", "claude-opus-5"), {"id": record_id, "parameters": {}},
            {"is_interactive": True}, str(tmp_path))
        return "diary_write" in cfg.enabled_tools

    assert offered(OWNER) is True
    assert offered(OTHER) is False


def test_b1_diary_folder_checked(relay, tmp_path):
    d = _diary()
    missing = tmp_path / "not-made"
    with pytest.raises(MakeupRefused) as refused:
        d.set_diary(str(relay), True, str(missing), agent_id=OWNER)
    assert str(refused.value) == d.FOLDER_MISSING
    with pytest.raises(MakeupRefused) as refused:
        d.set_diary(str(relay), True, str(relay), agent_id=OWNER)
    assert str(refused.value) == d.FOLDER_IN_RELAY
    assert d.read_diary(str(relay), OWNER) == {"on": False, "folder": ""}
    # a profile id that is not usable is refused in words, never a stray key
    with pytest.raises(MakeupRefused) as refused:
        d.set_diary(str(relay), False, None, agent_id="")
    assert str(refused.value) == store_mod.NO_PROFILE_REFUSAL


@pytest.mark.parametrize("profiles", ["5", "[1]", '{"mk-01": 5}',
                                      '{"mk-01": {"on": "yes", "folder": "F"}}'])
def test_b1_diary_torn_profile_entry_is_off(relay, diary_folder, profiles):
    """A torn profile entry reads as off for that profile (the diary writes into a person's
    folder: never on by a guess), and the others keep the global setting."""
    path = relay / "makeup" / "diary.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"on": true, "folder": %s, "profiles": %s}'
                    % (json.dumps(str(diary_folder)), profiles.replace("F", "x")),
                    encoding="utf-8")
    d = _diary()
    if profiles.startswith("{"):
        assert d.read_diary(str(relay), OWNER)["on"] is False
    assert d.read_diary(str(relay), OTHER)["on"] is True


def test_b1_diary_route_per_profile(relay, diary_folder):
    handled, h = _call("POST", "/api/makeup/diary",
                       {"on": True, "folder": str(diary_folder), "agent_id": OWNER})
    assert handled and h.status == 200 and h.reply()["on"] is True
    handled, h = _call("GET", f"/api/makeup/diary?agent_id={OWNER}")
    reply = h.reply()
    assert reply["on"] is True and reply["folder"] == str(diary_folder) and reply["own"] is True
    handled, h = _call("GET", f"/api/makeup/diary?agent_id={OTHER}")
    assert h.reply()["on"] is False and h.reply()["own"] is False
    handled, h = _call("GET", "/api/makeup/diary")
    assert h.reply()["on"] is False


# ---------------------------------------------------------------------------
# 9: the personality lock
# ---------------------------------------------------------------------------

def test_b1_locked_refuses_edit(relay):
    lib = store_mod.PersonalityStore(str(relay))
    lib.add({"id": "mine", "name": "Mine", "text": "Calm."})
    handled, h = _call("POST", "/api/personalities/mine", {"personality": {"locked": True}})
    assert h.status == 200 and h.reply()["personality"]["locked"] is True
    for change in ({"text": "Loud."}, {"name": "Other"}, {"description": "x"}, {"enabled": False}):
        handled, h = _call("POST", "/api/personalities/mine", {"personality": change})
        assert h.status == 400, change
        assert h.reply()["error"] == store_mod.personality_locked("Mine")
    assert store_mod.PersonalityStore(str(relay)).get("mine")["text"] == "Calm."
    # the same values sent back (a whole-entry save) are not an edit
    entry = store_mod.PersonalityStore(str(relay)).get("mine")
    handled, h = _call("POST", "/api/personalities/mine", {"personality": dict(entry)})
    assert h.status == 200
    # unlocking is allowed, and unlocking with an edit in the same save
    handled, h = _call("POST", "/api/personalities/mine",
                       {"personality": {"locked": False, "text": "Warm."}})
    assert h.status == 200 and h.reply()["personality"]["text"] == "Warm."
    # the AI's tool uses the same sentence
    from server.engine_rebuild.tools import makeup_write as mw
    assert mw._locked_or_missing({"name": "Mine", "locked": True}, "mine") == \
        store_mod.personality_locked("Mine")


# ---------------------------------------------------------------------------
# actor=ai and the person-only wall on every new route
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("verb,path,body", [
    ("POST", "/api/prompts", {"prompt": {"name": "x", "text": "x"}}),
    ("POST", "/api/prompts/p-1", {"prompt": {"text": "x"}}),
    ("DELETE", "/api/prompts/p-1", None),
    ("POST", "/api/makeup/mk-01/doc/soul/undo-ai", {}),
    ("POST", "/api/chat-model-choice", {"chat": "c1.json", "agent_id": OWNER,
                                        "makeup": {"soul": {"on": True}}}),
    ("POST", "/api/chat-model-choice", {"chat": "c1.json", "agent_id": OWNER,
                                        "seat_override": True}),
    ("POST", "/api/makeup/diary", {"on": False, "agent_id": OWNER}),
    ("POST", "/api/personalities/mine", {"personality": {"locked": False}}),
])
@pytest.mark.parametrize("where", ["body", "query"])
def test_b1_new_routes_refuse_ai(relay, chats, verb, path, body, where):
    _prompts(relay).add({"id": "p-1", "name": "Keep", "text": "Keep."})
    store_mod.PersonalityStore(str(relay)).add({"id": "mine", "name": "Mine", "text": "x",
                                                "locked": True})
    before = {p.name: p.read_bytes() for p in relay.rglob("*") if p.is_file()}
    if where == "body":
        body = dict(body or {}, actor="ai")
    else:
        path = f"{path}?actor=ai"
    handled, h = _call(verb, path, body if body is not None else {})
    assert handled and h.status == 403, (verb, path, h.status)
    assert h.reply()["error"] in (store_mod.AI_ROUTE_REFUSAL, _diary_ai_refusal())
    after = {p.name: p.read_bytes() for p in relay.rglob("*") if p.is_file()}
    assert after == before                                            # nothing changed


def _diary_ai_refusal():
    from server.routes import makeup as mr
    return mr._DIARY_AI_REFUSAL


def test_b1_new_routes_person_only():
    from server.engine_rebuild.confinement.person_only_routes import person_only_route_for
    for route in ("/api/prompts", "/api/prompts/p-1", "/api/makeup/mk-01/doc/soul/undo-ai",
                  "/api/makeup/mk-01/effective", "/api/chat-model-choice"):
        assert person_only_route_for(route) is not None, route
    assert person_only_route_for("/api/health") is None   # the neighbour


# ---------------------------------------------------------------------------
# the AI's tool descriptions (prompt-impact)
# ---------------------------------------------------------------------------

def test_b1_tool_descriptions():
    from server.engine_rebuild.tools.diary_write import DiaryWriteTool
    from server.engine_rebuild.tools.makeup_write import MakeupWriteTool
    mk = MakeupWriteTool().description()
    assert "undo your last edit of the soul or the dreams" in mk
    assert "Every change is shown to the person, who can undo it; in most modes they are " \
           "asked first." in mk
    dw = DiaryWriteTool().description()
    assert "for this profile" in dw and "never read back" in dw


def test_b1_layer_keys_are_the_makeup_layers():
    """LAYER_KEYS (ADR-072 enforcer): the one list a chat's and a seat's make-up and the
    read order walk is exactly the Makeup's layers and the stored dict's keys, so a sixth
    layer cannot be missed by the chat or seat make-up."""
    import dataclasses
    from server.engine_rebuild.makeup import DEFAULT_MAKEUP, LAYER_KEYS, Makeup, makeup_to_dict
    assert LAYER_KEYS == tuple(f.name for f in dataclasses.fields(Makeup))
    assert set(LAYER_KEYS) == set(makeup_to_dict(DEFAULT_MAKEUP))
