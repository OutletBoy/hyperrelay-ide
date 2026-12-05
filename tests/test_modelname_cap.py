"""modelname-b (fix round 1, item 1) -- new names are capped at 60 characters.

Plan: docs/PLANS/ide-chat-experience/2026-10-29-modelname-every-reply-names-its-model.md
("Addendum -- long names" and "Fix round 1 -- modelname-b").

Every name a person types in Settings -- a model's display name, a saved key's
name, a key pool's name and the name of a key inside a pool -- is at most 60
characters: the field stops at 60 (``maxlength``) and the server refuses a
longer one in plain words, never cutting it silently. Characters are counted,
not bytes. A name saved before the cap still loads as it is; it is saved again
only once shortened.

Every route is sent through the real dispatch table, against a real
AgentManager in a temporary relay folder. No key leaves the test; the provider
probe is never reached (every refusal here comes before it).
"""
from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pytest

import server.routes as routes
from server import api_key_store
from server.agent_manager import AgentManager
from server.routes import name_cap
from server.routes.shared_state import state

REPO_ROOT = Path(__file__).resolve().parent.parent
OLD_LONG = "Old saved name " + "x" * 105            # 120 characters, saved before the cap
KEY = "AIzaSyFIXTURE-cap-" + "a" * 21


def _roster():
    return {
        "active_agent_id": "m1", "active_role_id": "default",
        "agents": [
            {"id": "m1", "name": "Short", "provider": "google", "model": "gemini-x",
             "api_key": "", "identity_profile_id": "shared-default", "enabled": True},
            {"id": "m-old", "name": OLD_LONG, "provider": "google", "model": "gemini-x",
             "api_key": "", "identity_profile_id": "shared-default", "enabled": True},
        ],
        "api_keys": [],
        "api_key_pools": [
            {"id": "pool_w", "name": "Work Google", "provider": "google", "version": 1,
             "members": [{"name": "Work 1", "api_key": KEY, "paused": False}]},
        ],
    }


@pytest.fixture
def env(tmp_path, monkeypatch):
    relay = tmp_path / "relay"
    relay.mkdir()
    (relay / "roster.json").write_text(json.dumps(_roster()), encoding="utf-8")
    am = AgentManager(str(relay))
    monkeypatch.setattr(state, "get_agent_manager", lambda relay_dir=None: am)
    monkeypatch.setattr(state, "relay_dir", str(relay))
    from server.routes import model_list
    monkeypatch.setattr(model_list, "after_roster_change", lambda provider: None)
    return type("Env", (), {"am": am, "path": relay / "roster.json"})


class _Handler:
    def __init__(self, path, body):
        data = json.dumps(body).encode("utf-8")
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


def post(path, body):
    handler = _Handler(path, body)
    assert routes.dispatch_post(handler) is True, "%s was not routed" % path
    text = handler.wfile.getvalue().decode("utf-8")
    assert KEY not in text
    return handler.status, json.loads(text)


def disk(env):
    return json.loads(env.path.read_text(encoding="utf-8"))


def agent_on_disk(env, agent_id):
    return next(a for a in disk(env)["agents"] if a["id"] == agent_id)


def words(n):
    return "Names can be up to 60 characters -- this one is %d." % n


def said(body, n, field):
    """The refusal, in words, on the field it is about (``ok: false`` may ride along)."""
    return (body["error"], body["field"], body.get("ok", False)) == (words(n), field, False)


# ================================================================= the rule

def test_the_cap_is_the_one_the_key_store_already_keeps():
    assert name_cap.NAME_CAP == api_key_store.MAX_NAME == 60


@pytest.mark.parametrize("value,expected", [
    ("a" * 60, ""),
    ("a" * 61, words(61)),
    ("a" * 74, words(74)),
    ("é" * 60, ""),                       # 60 characters, 120 bytes: accepted
    ("é" * 61, words(61)),
    ("  " + "a" * 60 + "  ", ""),              # the spaces around it are not the name
    ("a " * 30 + "  ", ""),                    # 59 characters once runs of spaces are one
    (None, ""), (42, ""), ("", ""),            # not a name: the save's own checks answer
])
def test_name_refusal_counts_characters_of_the_name_as_saved(value, expected):
    assert name_cap.name_refusal(value) == expected


# ============================================================ a model's name

def test_a_model_named_with_exactly_60_characters_is_saved(env):
    status, _ = post("/api/agents/manage", {"action": "update", "agent_id": "m1",
                                            "agent": {"name": "n" * 60}})
    assert status == 200 and agent_on_disk(env, "m1")["name"] == "n" * 60


def test_a_model_named_with_61_characters_is_refused_and_nothing_changes(env):
    status, body = post("/api/agents/manage", {"action": "update", "agent_id": "m1",
                                               "agent": {"name": "n" * 61}})
    assert status == 400 and said(body, 61, "name")
    assert agent_on_disk(env, "m1")["name"] == "Short"


def test_a_60_character_name_of_multibyte_characters_is_saved(env):
    name = "名" * 60                       # 60 characters, 180 bytes in UTF-8
    status, _ = post("/api/agents/manage", {"action": "update", "agent_id": "m1", "agent": {"name": name}})
    assert status == 200 and agent_on_disk(env, "m1")["name"] == name


def test_a_new_model_with_a_long_name_is_refused_and_not_added(env):
    status, body = post("/api/agents/manage", {"action": "add", "agent": {
        "id": "m-new", "name": "z" * 74, "provider": "google", "model": "gemini-x", "enabled": True}})
    assert status == 400 and body["error"] == words(74)
    assert all(a["id"] != "m-new" for a in disk(env)["agents"])


def test_an_update_that_names_no_name_never_meets_the_cap(env):
    """An old long-named model still takes a knob, a switch or a key change."""
    status, _ = post("/api/agents/manage", {"action": "update", "agent_id": "m-old",
                                            "agent": {"enabled": False}})
    assert status == 200 and agent_on_disk(env, "m-old")["enabled"] is False
    assert agent_on_disk(env, "m-old")["name"] == OLD_LONG


def test_an_old_120_character_name_loads_and_saves_again_only_once_shortened(env):
    status, body = post("/api/agents/manage", {"action": "update", "agent_id": "m-old",
                                               "agent": {"name": OLD_LONG}})
    assert status == 400 and body["error"] == words(120)
    assert agent_on_disk(env, "m-old")["name"] == OLD_LONG          # never cut behind the person's back
    assert env.am.get_agent("m-old")["name"] == OLD_LONG             # still loads as it was
    status, _ = post("/api/agents/manage", {"action": "update", "agent_id": "m-old",
                                            "agent": {"name": OLD_LONG[:60]}})
    assert status == 200 and agent_on_disk(env, "m-old")["name"] == OLD_LONG[:60]


# ============================================================ a saved key's name

def test_a_saved_key_renamed_past_the_cap_is_refused_not_cut(env):
    status, body = post("/api/agents/keys/rename", {"id": "nope", "name": "k" * 61})
    assert status == 400 and said(body, 61, "name")


def test_a_saved_key_added_with_a_long_name_is_refused_before_the_key_is_looked_at(env):
    status, body = post("/api/agents/keys/add", {"provider": "google", "name": "k" * 70, "api_key": KEY})
    assert status == 400 and said(body, 70, "name")
    assert disk(env)["api_keys"] == []


# ============================================================ a key pool's names

def test_a_pool_renamed_to_60_characters_is_saved(env):
    status, body = post("/api/key-pools/rename", {"pool_id": "pool_w", "name": "p" * 60})
    assert status == 200 and body["pool"]["name"] == "p" * 60


def test_a_pool_renamed_to_61_characters_is_refused_and_keeps_its_name(env):
    status, body = post("/api/key-pools/rename", {"pool_id": "pool_w", "name": "p" * 61})
    assert status == 400 and said(body, 61, "name")
    assert disk(env)["api_key_pools"][0]["name"] == "Work Google"


def test_a_key_in_a_pool_renamed_past_the_cap_is_refused(env):
    status, body = post("/api/key-pools/rename", {"pool_id": "pool_w", "member_id": "x", "name": "q" * 80})
    assert status == 400 and said(body, 80, "name")


def test_a_new_pool_with_a_long_name_is_refused_before_any_key_check(env):
    status, body = post("/api/key-pools/create", {"name": "p" * 61, "api_key": KEY, "terms_accepted": True})
    assert status == 400 and said(body, 61, "name")


@pytest.mark.parametrize("path,body", [
    ("/api/key-pools/create", {"name": "Fine", "api_key": KEY, "terms_accepted": True}),
    ("/api/key-pools/add-key", {"pool_id": "pool_w", "api_key": KEY}),
])
def test_a_key_name_past_the_cap_is_refused_on_the_key_name_field(env, path, body):
    status, answer = post(path, dict(body, key_name="k" * 65))
    assert status == 400 and said(answer, 65, "key_name")


# ============================================================ the fields

def _src(*parts):
    return (REPO_ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def test_the_agent_name_fields_stop_at_60():
    assert re.search(r'id="edit-agent-name"[^>]*maxlength="60"', _src("js", "components", "settings-tabs",
                                                                       "agent-edit.js"))
    assert re.search(r'id="agent-nickname"[^>]*maxlength="60"', _src("js", "components", "settings-tabs",
                                                                      "agent-crud.js"))
    edit = _src("js", "components", "settings", "roster-edit.js")
    assert re.search(r"name\.setAttribute\('maxlength', String\(NAME_CAP\)\)", edit)
    add = _src("js", "components", "settings", "roster-add-dialog.js")
    assert re.search(r"input\.setAttribute\('maxlength', String\(NAME_CAP\)\)", add)


def test_the_page_cap_is_60_in_one_place():
    shared = _src("js", "components", "settings", "settings-dialog-fields.js")
    assert re.search(r"export const NAME_CAP = 60;", shared)
    assert re.search(r"if \(f\.maxLength\) input\.setAttribute\('maxlength', String\(f\.maxLength\)\)", shared)


def test_every_key_and_pool_name_field_stops_at_60():
    pools = _src("js", "components", "settings", "api-key-pool-dialogs.js")
    for field in ("'name', label: 'Pool name'", "name: 'name', label: 'Name'", "name: 'key_name'"):
        line = next(l for l in pools.splitlines() if field in l)
        assert "maxLength: NAME_CAP" in line, line
    keys = _src("js", "components", "settings", "api-keys-dialogs.js")
    names = [l for l in keys.splitlines() if "name: 'name', label: 'Name'" in l]
    assert len(names) == 2 and all("maxLength: NAME_CAP" in l for l in names), names


def test_a_duplicate_of_a_long_named_model_gets_a_name_inside_the_cap():
    cards = _src("js", "components", "settings", "roster-cards.js")
    assert re.search(r"name: copyName\(agent\.name \|\| agent\.id\)", cards)
    assert re.search(r"function copyName\(base\)", cards)


def test_roster_edit_shows_the_servers_words_for_a_name_it_refuses():
    # modeldefaults-a widened this: a failed save shows the server's own sentence for ANY refusal (a name past
    # the cap included), never a generic line over it; the dialog stays open.
    edit = _src("js", "components", "settings", "roster-edit.js")
    assert "typeof d.error === 'string' && d.error.trim() ? d.error : ''" in edit
    assert "Could not save the changes. Try again." in edit
