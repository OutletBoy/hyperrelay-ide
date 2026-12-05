"""keypool-b1: the key pool as a saved key -- the server side.

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-b1-the-pool-as-a-saved-key.md
(items 1-5, the edge cases, plan check folds 1-10). Every route is sent
through the real dispatch tables (fold 7). Fixture keys only, a temporary
relay folder, a real AgentManager; the provider network call
(``detection._probe_one``) and the live model list are faked, so no key
leaves the test and no paid call is made.
"""
from __future__ import annotations

import io
import json
import os
import threading

import pytest

import server.routes as routes
from server import api_key_store as keys
from server import key_pool_store as kps
from server.agent_manager import AgentManager
from server.engine_rebuild.capabilities import detection
from server.engine_rebuild.key_pool_state import state_for
from server.routes import agent_key_pools as kp_routes
from server.routes.shared_state import state

G1 = "AIzaSyFIXTURE-one-" + "a" * 21
G2 = "AIzaSyFIXTURE-two-" + "b" * 21
G3 = "AIzaSyFIXTURE-three-" + "c" * 19
G4 = "AIzaSyFIXTURE-four-" + "d" * 20
GV = "AIzaSyFIXTURE-vertexonly-" + "e" * 14      # works on Vertex only
ANT = "sk-ant-api03-FIXTURE-" + "f" * 30
OAI = "sk-proj-FIXTURE-" + "g" * 30
ODD = "zz-FIXTURE-no-known-shape-" + "h" * 20
POOL_KEYS = (G1, G2, G3, G4, GV)
ALL_KEYS = POOL_KEYS + (ANT, OAI, ODD)

# provider row -> keys it accepts (HTTP 200); everything else is 401/403
ACCEPTS = {"google_ai_studio": {G1, G2, G3, G4}, "vertex": {GV}, "anthropic": {ANT}, "openai": {OAI}}


def _member(raw, name):
    return {"name": name, "api_key": raw, "paused": False}


def _seed_roster():
    return {
        "active_agent_id": "m-claude", "active_role_id": "default",
        "agents": [
            {"id": "m-claude", "name": "Claude", "provider": "anthropic", "model": "claude-x",
             "api_key": ANT, "identity_profile_id": "shared-default", "enabled": True},
            {"id": "m-pool", "name": "Gemini Pool", "provider": "google", "model": "gemini-x",
             "api_key": "", "api_key_pool": "pool_w", "identity_profile_id": "shared-default",
             "enabled": True},
        ],
        "api_keys": [],
        "api_key_pools": [
            {"id": "pool_w", "name": "Work Google", "provider": "google", "version": 3,
             "members": [_member(G1, "Work 1"), _member(G2, "Work 2")]},
            {"id": "pool_h", "name": "Home Google", "provider": "google", "version": 1,
             "members": [_member(G4, "Home 1")]},
        ],
    }


@pytest.fixture
def env(tmp_path, monkeypatch):
    relay = tmp_path / "relay"
    relay.mkdir()
    (relay / "roster.json").write_text(json.dumps(_seed_roster()), encoding="utf-8")
    am = AgentManager(str(relay))
    monkeypatch.setattr(state, "get_agent_manager", lambda relay_dir=None: am)
    monkeypatch.setattr(state, "relay_dir", str(relay))
    from server.routes import model_list
    monkeypatch.setattr(model_list, "after_roster_change", lambda provider: None)
    kp_routes._CACHE.clear()
    calls = []

    async def fake_probe_one(row, api_key):
        calls.append((row.provider, api_key))
        status = STATUS_OVERRIDE.get((row.provider, api_key))
        if status is not None:
            return status
        return 200 if api_key in ACCEPTS.get(row.provider, ()) else 401

    STATUS_OVERRIDE = {}
    monkeypatch.setattr(detection, "_probe_one", fake_probe_one)
    live_calls = []

    async def fake_live(provider, records, on_discovered=None):
        live_calls.append((provider, [r["api_key"] for r in records]))
        return {"provider": provider, "models": [{"model_id": "gemini-x", "display_name": "Gemini X",
                                                  "sources": ["Google AI Studio"]}],
                "sources": [{"label": "Google AI Studio", "ok": True, "count": 1, "error": ""}], "live": True}

    monkeypatch.setattr(kp_routes, "_live", fake_live)
    return type("Env", (), {"relay": relay, "am": am, "calls": calls, "status": STATUS_OVERRIDE,
                            "live_calls": live_calls, "path": relay / "roster.json"})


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


_DISPATCH = {"GET": routes.dispatch_get, "POST": routes.dispatch_post, "DELETE": routes.dispatch_delete}


def call(method, path, body=None, raw=None):
    handler = _Handler(path, body, raw)
    assert _DISPATCH[method](handler) is True, "%s %s was not routed" % (method, path)
    text = handler.wfile.getvalue().decode("utf-8")
    assert not leaks(text), "a key reached an answer: %s" % text[:300]
    return handler.status, json.loads(text)


def leaks(text):
    return any(k in text or k[8:-4] in text for k in ALL_KEYS)


def disk(env):
    return json.loads(env.path.read_text(encoding="utf-8"))


def disk_agent(env, agent_id):
    return next(a for a in disk(env)["agents"] if a["id"] == agent_id)


def assert_no_pool_key_in_records(env):
    """Fold 1: no model record on disk holds a key of any pool."""
    saved = disk(env)
    pooled = {m["api_key"] for p in saved.get("api_key_pools", []) for m in p["members"]}
    for agent in saved["agents"]:
        if agent.get("api_key_pool"):
            assert agent.get("api_key", "") == "", agent["id"]
        assert agent.get("api_key") not in pooled or not agent.get("api_key"), agent["id"]


def fp(raw):
    return keys.fingerprint(raw)


# ===================================================================== fold 7

def test_each_verb_is_routed_under_its_own_prefix(env):
    status, body = call("GET", "/api/key-pools")
    assert status == 200 and [p["id"] for p in body["pools"]] == ["pool_w", "pool_h"]
    status, body = call("POST", "/api/key-pools/rename", {"pool_id": "pool_h", "name": "Home"})
    assert status == 200 and body["pool"]["name"] == "Home"
    status, body = call("DELETE", "/api/key-pools/pool_h")
    assert status == 200 and body["deleted"] == "pool_h"


def test_negative_other_paths_are_not_taken_by_the_pool_routes(env):
    assert routes.dispatch_delete(_Handler("/api/key-pools/pool_w/oops")) is False
    assert routes.dispatch_delete(_Handler("/api/key-pools/")) is False
    assert kp_routes.handle_post(_Handler("/api/key-pools/nope", {}), "/api/key-pools/nope") is False
    assert kp_routes.handle_get(_Handler("/api/key-poolsx"), "/api/key-poolsx", {}) is False
    # the saved-key routes still answer their own paths
    status, body = call("GET", "/api/agents/keys")
    assert status == 200


def test_path_spellings_a_trailing_slash_a_query_and_an_encoded_id(env):
    assert call("GET", "/api/key-pools/?x=1")[0] == 200
    assert call("POST", "/api/key-pools/rename/?from=phone", {"pool_id": "pool_h", "name": "H2"})[0] == 200
    status, body = call("DELETE", "/api/key-pools/pool_h%2Fkeys%2F" + fp(G4))
    assert (status, body["error"]) == (404, kps.POOL_GONE)       # one encoded id, never a path
    status, body = call("DELETE", "/api/key-pools/pool_h/keys/" + fp(G4) + "?v=2")
    assert status == 200 and body["pool"]["count"] == 0


def test_a_body_that_is_not_json_is_refused(env):
    status, body = call("POST", "/api/key-pools/create", raw=b"{name: 'x'")
    assert status == 400 and body["error"].startswith("Invalid JSON body")


def test_the_number_of_pools_is_limited_and_named(env):
    roster = disk(env)
    roster["api_key_pools"] = [{"id": "p%d" % n, "name": "P%d" % n, "provider": "google", "members": []}
                               for n in range(kps.MAX_POOLS)]
    env.path.write_text(json.dumps(roster), encoding="utf-8")
    status, body = _create()
    assert status == 400 and body["error"].startswith("You have 50 key pools, the most HyperRelay keeps.")
    assert env.calls == []


# ================================================= item 1 / fold 1: the fill and the strip

def test_the_pool_model_reads_the_pools_key_in_memory_and_saves_none(env):
    assert env.am.get_agent("m-pool")["api_key"] == G1      # filled at load
    assert disk_agent(env, "m-pool")["api_key"] == ""
    assert_no_pool_key_in_records(env)


@pytest.mark.parametrize("writer", [
    "set_active_agent", "update_agent", "update_agent_role", "update_agent_slug", "add_agent",
    "delete_agent", "set_active_role", "key_store_add", "key_store_rename", "reorder", "pool_write"])
def test_every_roster_writer_saves_no_pool_key(env, writer):
    am = env.am
    if writer == "set_active_agent":
        assert am.set_active_agent("m-pool")[0]
    elif writer == "update_agent":
        assert am.update_agent("m-pool", {"name": "Gemini Pooled"})[0]
    elif writer == "update_agent_role":
        assert am.update_agent_role("m-pool", "__auto__")[0]
    elif writer == "update_agent_slug":
        assert am.update_agent_slug("m-pool", "gpool")[0]
    elif writer == "add_agent":
        ok, msg = am.add_agent({"id": "m-new", "name": "New Pool Model", "provider": "google",
                                "model": "gemini-x", "api_key_pool": "pool_w"})
        assert ok, msg
        assert am.get_agent("m-new")["api_key"] == G1
    elif writer == "delete_agent":
        assert am.delete_agent("m-claude")[0]
    elif writer == "set_active_role":
        assert am.set_active_role("default")
    elif writer == "key_store_add":
        assert keys.add_key(am, "anthropic", "Spare", "sk-ant-api03-FIXTURE-spare-" + "z" * 24)[0] == 200
    elif writer == "key_store_rename":
        assert keys.rename_key(am, fp(ANT), "Claude key")[0] == 200
    elif writer == "reorder":
        from server.agent_roster_order import apply_order
        assert apply_order(am, ["m-pool", "m-claude"])[0]
    elif writer == "pool_write":
        assert call("POST", "/api/key-pools/rename", {"pool_id": "pool_w", "name": "Work G"})[0] == 200
    assert_no_pool_key_in_records(env)
    assert env.am.get_agent("m-pool")["api_key"] == G1      # still filled in memory


def test_a_new_manager_fills_the_key_from_the_file(env):
    fresh = AgentManager(str(env.relay))
    assert fresh.get_agent("m-pool")["api_key"] == G1
    assert fresh.list_agents(redact_keys=False)[1]["api_key"] == G1


def test_the_fill_uses_the_pools_current_key_and_skips_a_resting_one(env):
    st = state_for(str(env.relay))
    st.record_success("pool_w", fp(G2))
    env.am._load_roster()
    assert env.am.get_agent("m-pool")["api_key"] == G2
    st.record_failure("pool_w", fp(G2), "rate", retry_after_s=600)
    env.am._load_roster()
    assert env.am.get_agent("m-pool")["api_key"] == G1      # the next ready key after it


def test_the_stream_still_sends_through_the_pool(env):
    from server.routes.stream_send_target import resolve_send_target
    target, err = resolve_send_target({}, env.am.get_agent("m-pool"))
    assert err is None and target.pool is not None and target[2] == G1


def test_a_save_that_fails_leaves_the_file_whole(env, monkeypatch):
    """Fold 10: a temp file then a swap -- a failed write never blanks the roster."""
    before = env.path.read_text(encoding="utf-8")

    def broken_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", broken_replace)
    env.am.update_agent("m-claude", {"name": "Claude Renamed"})
    assert env.path.read_text(encoding="utf-8") == before
    assert not [p for p in os.listdir(env.relay) if p.endswith(".tmp")]


def test_a_pool_write_the_disk_refuses_says_so_and_changes_nothing(env, monkeypatch):
    def broken_replace(src, dst):
        raise PermissionError("locked")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", broken_replace)
        patch.setattr("server.agent_roster_order.time.sleep", lambda s: None)
        status, body = call("POST", "/api/key-pools/rename", {"pool_id": "pool_w", "name": "Never Saved"})
    assert (status, body["error"]) == (500, kps.SAVE_FAILED)
    assert call("GET", "/api/key-pools")[1]["pools"][0]["name"] == "Work Google"
    assert env.am.get_agent("m-pool")["api_key"] == G1


def test_a_roster_unreadable_for_a_moment_never_saves_an_empty_one_over_the_pools(env):
    """Every write re-reads the file (fold 6); a read that fails keeps the
    last good roster rather than an empty default that the write would save."""
    good = env.path.read_text(encoding="utf-8")
    env.path.write_text(good[: len(good) // 2], encoding="utf-8")   # a half-written file
    ok, msg = env.am.update_agent("m-claude", {"name": "Claude 3"})
    assert ok, msg
    saved = disk(env)
    assert [p["id"] for p in saved["api_key_pools"]] == ["pool_w", "pool_h"]
    assert disk_agent(env, "m-claude")["name"] == "Claude 3"
    assert_no_pool_key_in_records(env)


# ======================================= item 2 / fold 5: the legacy forms and leaving a pool

def test_a_legacy_save_with_the_masked_key_keeps_the_pool(env):
    ok, msg = env.am.update_agent("m-pool", {"name": "Gemini Pool", "api_key": "AIza***aaaa"})
    assert ok, msg
    assert disk_agent(env, "m-pool")["api_key_pool"] == "pool_w"
    assert_no_pool_key_in_records(env)


@pytest.mark.parametrize("sent", [G1, G2, "", "Not set"])
def test_a_legacy_save_sending_the_pools_own_key_back_keeps_the_pool(env, sent):
    ok, msg = env.am.update_agent("m-pool", {"api_key": sent, "model": "gemini-y"})
    assert ok, msg
    saved = disk_agent(env, "m-pool")
    assert saved["api_key_pool"] == "pool_w" and saved["model"] == "gemini-y" and saved["api_key"] == ""


def test_a_legacy_save_with_a_new_key_is_refused_in_plain_words(env):
    ok, msg = env.am.update_agent("m-pool", {"api_key": G3})
    assert not ok
    assert msg == "This model uses the pool Work Google; choose a single key to switch."
    assert disk_agent(env, "m-pool")["api_key_pool"] == "pool_w"


def test_the_legacy_form_through_the_real_route(env):
    status, body = call("POST", "/api/agents/manage",
                        {"action": "update", "agent_id": "m-pool", "agent": {"api_key": G3}})
    assert status == 400 and "choose a single key to switch" in body["error"]
    status, body = call("POST", "/api/agents/manage",
                        {"action": "update", "agent_id": "m-pool", "agent": {"api_key": "AIza***aaaa",
                                                                             "name": "Gem P"}})
    assert status == 200
    assert disk_agent(env, "m-pool")["api_key_pool"] == "pool_w"


LEAVE_WORDS = "To move this model off the pool Work Google, paste a key or choose a saved key."


@pytest.mark.parametrize("sent", [{}, {"api_key": ""}, {"api_key": "AIza***aaaa"}, {"api_key": "Not set"},
                                  {"api_key": "   "}])
def test_leaving_a_pool_with_no_real_key_is_refused_in_plain_words(env, sent):
    """Fix round 1, CQ 4 (pin changed on purpose, lesson 123: this save used
    to be accepted with no key, and the person found out at the next send)."""
    ok, msg = env.am.update_agent("m-pool", dict({"api_key_pool": ""}, **sent))
    assert (ok, msg) == (False, LEAVE_WORDS)
    saved = disk_agent(env, "m-pool")
    assert saved["api_key_pool"] == "pool_w" and saved["api_key"] == ""
    assert env.am.get_agent("m-pool")["api_key"] == G1


def test_leaving_a_pool_with_no_key_through_the_real_route(env):
    status, body = call("POST", "/api/agents/manage", {"action": "update", "agent_id": "m-pool",
                                                       "agent": {"api_key_pool": "", "api_key": "AIza***aaaa"}})
    assert status == 400 and body["error"] == LEAVE_WORDS
    assert disk_agent(env, "m-pool")["api_key_pool"] == "pool_w"


def test_leaving_a_pool_whose_record_is_gone_names_no_pool(env):
    roster = disk(env)
    roster["api_key_pools"] = [p for p in roster["api_key_pools"] if p["id"] != "pool_w"]
    env.path.write_text(json.dumps(roster), encoding="utf-8")
    ok, msg = env.am.update_agent("m-pool", {"api_key_pool": ""})
    assert (ok, msg) == (False, "To move this model off its key pool, paste a key or choose a saved key.")


def test_leaving_a_pool_for_a_provider_that_needs_no_key(env):
    ok, msg = env.am.update_agent("m-pool", {"api_key_pool": "", "provider": "ollama",
                                             "base_url": "http://localhost:11434"})
    assert ok, msg
    saved = disk_agent(env, "m-pool")
    assert saved["api_key_pool"] == "" and saved["api_key"] == "" and saved["provider"] == "ollama"
    assert env.am.get_agent("m-pool")["api_key"] == ""        # never the pool's key as its own


def test_leaving_a_pool_for_a_pasted_key_that_is_also_in_the_pool(env):
    """The same key on its own is allowed: a key pasted with the explicit
    leave is the person's choice and is kept, never blanked."""
    ok, msg = env.am.update_agent("m-pool", {"api_key_pool": "", "api_key": G2})
    assert ok, msg
    saved = disk_agent(env, "m-pool")
    assert saved["api_key_pool"] == "" and saved["api_key"] == G2


def test_the_refusals_way_out_choose_a_saved_key(env):
    """The words say "choose a saved key": that is share-key, and it works."""
    assert keys.add_key(env.am, "google", "Solo", G3)[0] == 200
    status, body = call("POST", "/api/agents/share-key", {"to_agent_id": "m-pool", "key_id": fp(G3)})
    assert status == 200, body
    saved = disk_agent(env, "m-pool")
    assert not saved.get("api_key_pool") and saved["api_key"] == G3


def test_leaving_a_pool_for_a_new_key(env):
    ok, msg = env.am.update_agent("m-pool", {"api_key_pool": "", "api_key": G3})
    assert ok, msg
    assert disk_agent(env, "m-pool")["api_key"] == G3


def test_a_key_and_a_pool_together_are_refused(env):
    ok, msg = env.am.update_agent("m-claude", {"api_key_pool": "pool_w", "api_key": G3, "provider": "google"})
    assert (ok, msg) == (False, "Choose a key or a key pool for this model, not both.")
    ok, msg = env.am.add_agent({"id": "m-x", "name": "X", "provider": "google", "model": "g",
                                "api_key": G3, "api_key_pool": "pool_w"})
    assert (ok, msg) == (False, "Choose a key or a key pool for this model, not both.")


def test_a_pool_satisfies_the_key_requirement_and_its_neighbour_does_not(env):
    ok, msg = env.am.add_agent({"id": "m-a", "name": "A", "provider": "google", "model": "g",
                                "api_key_pool": "pool_w"})
    assert ok, msg
    ok, msg = env.am.add_agent({"id": "m-b", "name": "B", "provider": "google", "model": "g"})
    assert (ok, msg) == (False, "Missing required field: api_key")
    ok, msg = env.am.add_agent({"id": "m-c", "name": "C", "provider": "google", "model": "g",
                                "api_key_pool": "   "})
    assert (ok, msg) == (False, "Missing required field: api_key")


def test_a_gone_pool_and_a_wrong_provider_pool_are_refused(env):
    ok, msg = env.am.add_agent({"id": "m-a", "name": "A", "provider": "google", "model": "g",
                                "api_key_pool": "pool_gone"})
    assert (ok, msg) == (False, "That key pool is no longer saved. Choose another key or pool.")
    ok, msg = env.am.add_agent({"id": "m-b", "name": "B", "provider": "anthropic", "model": "c",
                                "api_key_pool": "pool_w"})
    assert (ok, msg) == (False, "Work Google is a pool of Google AI Studio keys; B needs an Anthropic key.")
    ok, msg = env.am.add_agent({"id": "m-c", "name": "C", "provider": "google", "model": "g",
                                "api_key_pool": ["pool_w"]})
    assert (ok, msg) == (False, "Missing required field: api_key")   # not a pool, so no key
    ok, msg = env.am.update_agent("m-pool", {"api_key_pool": ["pool_w"]})
    assert (ok, msg) == (False, "Choose a key pool from the list.")


def test_moving_a_pool_model_to_another_provider_is_refused(env):
    ok, msg = env.am.update_agent("m-pool", {"provider": "anthropic"})
    assert (ok, msg) == (False, "Work Google is a pool of Google AI Studio keys; Gemini Pool needs an "
                                "Anthropic key.")


def test_a_new_key_takes_over_when_the_models_pool_is_gone(env):
    roster = disk(env)
    roster["api_key_pools"] = [p for p in roster["api_key_pools"] if p["id"] != "pool_w"]
    env.path.write_text(json.dumps(roster), encoding="utf-8")
    ok, msg = env.am.update_agent("m-pool", {"api_key": G3})
    assert ok, msg
    saved = disk_agent(env, "m-pool")
    assert saved["api_key"] == G3 and saved["api_key_pool"] == ""


def test_picking_a_pool_for_a_single_key_model(env):
    ok, msg = env.am.update_agent("m-claude", {"provider": "google", "api_key_pool": "pool_h"})
    assert ok, msg
    assert disk_agent(env, "m-claude")["api_key"] == ""
    assert env.am.get_agent("m-claude")["api_key"] == G4


# ================================================= fold 3: the saved-key list

def test_the_key_list_shows_the_pool_once_and_never_the_filled_key(env):
    status, body = call("GET", "/api/agents/keys")
    assert status == 200
    pools = [k for k in body["keys"] if k.get("kind") == "pool"]
    assert [(p["id"], p["preview"], p["agent_ids"]) for p in pools] == [
        ("pool_w", "2 keys", ["m-pool"]), ("pool_h", "1 key", [])]
    singles = [k for k in body["keys"] if k.get("kind") != "pool"]
    assert [k["id"] for k in singles] == [fp(ANT)]       # G1 is not listed as a single key


def test_the_same_key_saved_on_its_own_is_allowed_with_the_one_balance_note(env):
    status, body = keys.add_key(env.am, "google", "Spare G1", G1)
    assert status == 200
    assert body["note"] == ("This key is also in the pool Work Google. Both draw on one balance, so a limit "
                            "on one is a limit on the other.")


def test_negative_a_key_in_no_pool_gets_no_note(env):
    status, body = keys.add_key(env.am, "google", "Spare G3", G3)
    assert status == 200 and "note" not in body


def test_removing_a_single_key_says_no_pool_model_lost_it(env):
    keys.add_key(env.am, "google", "Spare G1", G1)
    status, body = keys.remove_key(env.am, fp(G1))
    assert status == 200 and body["cleared"] == []
    assert env.am.get_agent("m-pool")["api_key"] == G1


def test_removing_or_replacing_a_single_key_never_touches_the_pool_model(env):
    keys.add_key(env.am, "google", "Spare G1", G1)
    assert keys.replace_key(env.am, fp(G1), G3)[0] == 200
    assert env.am.get_agent("m-pool")["api_key"] == G1
    assert keys.remove_key(env.am, fp(G3))[0] == 200
    assert env.am.get_agent("m-pool")["api_key"] == G1
    assert disk_agent(env, "m-pool")["api_key_pool"] == "pool_w"
    assert [m["api_key"] for m in disk(env)["api_key_pools"][0]["members"]] == [G1, G2]


def test_the_legacy_key_listing_and_delete_never_see_a_pool_models_key(env):
    assert [k["agent_ids"] for k in env.am.list_unique_keys()] == [["m-claude"]]
    ok, msg = env.am.delete_api_key_cascade(keys.legacy_preview(G1))
    assert env.am.get_agent("m-pool")["api_key"] == G1
    assert "Gemini Pool" not in msg


@pytest.mark.parametrize("action", ["rename", "replace", "remove", "check"])
def test_a_key_action_on_a_pool_id_says_it_is_a_pool(env, action):
    status, body = call("POST", "/api/agents/keys/" + action, {"id": "pool_w", "name": "X", "api_key": G3})
    assert status == 400 and body["error"] == kps.NOT_A_KEY


def test_raw_for_id_never_returns_a_pool_key(env):
    assert keys.raw_for_id(env.am, "pool_w") == ""
    assert keys.raw_for_id(env.am, fp(G1)) == ""


# ================================================= fold 4: the two copy paths

def test_use_the_key_from_a_pool_model_copies_the_pool(env):
    status, body = call("POST", "/api/agents/manage", {"action": "add", "agent": {
        "id": "m-copy", "name": "Copy", "provider": "google", "model": "g", "api_key_from_agent": "m-pool"}})
    assert status == 200, body
    saved = disk_agent(env, "m-copy")
    assert saved["api_key_pool"] == "pool_w" and saved["api_key"] == ""


def test_a_pool_picked_from_the_key_list_by_its_id(env):
    status, body = call("POST", "/api/agents/manage", {"action": "add", "agent": {
        "id": "m-pick", "name": "Pick", "provider": "google", "model": "g", "api_key_id": "pool_h"}})
    assert status == 200, body
    assert disk_agent(env, "m-pick")["api_key_pool"] == "pool_h"


def test_share_from_a_pool_model_shares_the_pool(env):
    env.am.add_agent({"id": "m-g", "name": "G", "provider": "google", "model": "g", "api_key": G3})
    status, body = call("POST", "/api/agents/share-key", {"to_agent_id": "m-g", "from_agent_id": "m-pool"})
    assert status == 200 and body["message"] == "G now uses the pool Work Google."
    saved = disk_agent(env, "m-g")
    assert saved["api_key_pool"] == "pool_w" and saved["api_key"] == ""


def test_share_a_pool_by_its_id_and_its_provider_must_match(env):
    status, body = call("POST", "/api/agents/share-key", {"to_agent_id": "m-claude", "key_id": "pool_w"})
    assert status == 400
    assert body["error"] == "Work Google is a pool of Google AI Studio keys; Claude needs an Anthropic key."
    assert disk_agent(env, "m-claude")["api_key"] == ANT


def test_sharing_a_single_key_to_a_pool_model_moves_it_off_the_pool(env):
    keys.add_key(env.am, "google", "Spare", G3)
    status, body = call("POST", "/api/agents/share-key", {"to_agent_id": "m-pool", "key_id": fp(G3)})
    assert status == 200, body
    saved = disk_agent(env, "m-pool")
    assert saved["api_key"] == G3 and "api_key_pool" not in saved


# ================================================= item 4: making a pool (the first key)

def _create(name="New Pool", key=G3, **extra):
    return call("POST", "/api/key-pools/create", dict({"name": name, "api_key": key,
                                                       "terms_accepted": True}, **extra))


def test_a_pool_is_made_with_its_first_key_through_the_detector(env):
    status, body = _create()
    assert status == 200
    pool = body["pool"]
    assert (pool["provider"], pool["count"], body["version"]) == ("google", 1, 1)
    assert pool["terms_accepted_at"]
    assert {p for p, _ in env.calls} == {"google_ai_studio", "vertex"}   # the add flow's detector
    assert kps.find_pool(disk(env), pool["id"])["members"][0]["api_key"] == G3


@pytest.mark.parametrize("accepted", [None, False, "yes", 1])
def test_a_pool_needs_the_terms_accepted(env, accepted):
    body = {"name": "New Pool", "api_key": G3}
    if accepted is not None:
        body["terms_accepted"] = accepted
    status, answer = call("POST", "/api/key-pools/create", body)
    assert status == 400 and answer["error"] == kps.NO_TERMS and answer["field"] == "terms_accepted"
    assert env.calls == []


def test_an_unknown_providers_first_key_is_refused_in_plain_words(env):
    status, body = _create(key=ODD)
    assert status == 400
    assert body["error"].startswith("HyperRelay could not tell which provider this key is from")
    assert "Anthropic, Google AI Studio, Google Vertex AI, xAI, OpenAI and DeepSeek" in body["error"]


def test_a_detector_that_breaks_is_a_plain_refusal(env, monkeypatch):
    async def broken(raw):
        raise RuntimeError("boom " + raw)

    monkeypatch.setattr(kp_routes, "_detect", broken)
    status, body = _create()
    assert status == 400 and body["error"].startswith("HyperRelay could not check this key just now")


def test_a_detector_naming_a_provider_hyperrelay_cannot_pool(env, monkeypatch):
    async def odd(raw):
        return detection.DetectionResult("mistral", "endpoint-validated", {"mistral": 200})

    monkeypatch.setattr(kp_routes, "_detect", odd)
    status, body = _create()
    assert (status, body["error"]) == (400, "HyperRelay cannot make a pool of mistral keys yet.")


def test_a_key_good_on_both_google_apis(env):
    env.status[("vertex", G3)] = 200   # dual-valid: the detector prefers Vertex
    status, body = _create()
    assert status == 400 and body["field"] == "vertex_project"
    status, body = _create(provider=" Google_AI_Studio ")   # either spelling, any case
    assert status == 200 and body["pool"]["provider"] == "google"


def test_a_vertex_pool_needs_each_keys_project(env):
    status, body = _create(key=GV)
    assert status == 400
    assert body["error"] == ("A Google Vertex AI key needs its Google Cloud project. Type the project id "
                             "beside the key, then add it.")
    status, body = _create(key=GV, vertex_project="123456")
    assert status == 400 and body["field"] == "vertex_project"
    status, body = _create(key=GV, vertex_project="my-proj")
    assert status == 200 and body["pool"]["provider"] == "vertex"
    assert body["pool"]["members"][0]["vertex_project"] == "my-proj"


def test_a_chosen_provider_that_refuses_the_key_names_both(env):
    status, body = _create(key=GV, provider="google")
    assert status == 400
    assert body["error"] == ("This key works with Google Vertex AI, not Google AI Studio. Make the pool for "
                             "Google Vertex AI, or paste a Google AI Studio key.")


def test_a_first_key_already_in_a_pool_is_refused_before_any_call(env):
    status, body = _create(key=G2)
    assert (status, body["error"]) == (409, "This key is already in Work Google.")
    assert env.calls == []


def test_pool_names_are_unique_and_required(env):
    assert _create(name="work google")[1]["error"] == "A pool is already called work google. Pick another name."
    assert _create(name="   ")[1]["error"] == "Give the pool a name, like Work Google."


def test_the_first_key_saved_on_its_own_gets_the_note(env):
    keys.add_key(env.am, "google", "Alone", G3)
    status, body = _create()
    assert status == 200 and body["note"].startswith("This key is also saved on its own as Alone.")


# ================================================= item 4: keys 2..N, the limited probe

def _add(key, pool_id="pool_w", **extra):
    return call("POST", "/api/key-pools/add-key", dict({"pool_id": pool_id, "api_key": key}, **extra))


def test_more_keys_go_only_to_the_pools_own_provider(env):
    status, body = _add(G3, key_name="Work 3")
    assert status == 200
    assert env.calls == [("google_ai_studio", G3)]          # never Vertex, never anyone else
    assert body["version"] == 4 and body["pool"]["count"] == 3
    assert body["pool"]["members"][2]["name"] == "Work 3"


def test_a_new_shape_key_is_still_probed_on_the_pool_provider_only(env):
    aq = "AQ.FIXTURE-new-shape-" + "q" * 30
    ACCEPTS["google_ai_studio"].add(aq)
    try:
        status, _ = _add(aq)
    finally:
        ACCEPTS["google_ai_studio"].discard(aq)
    assert status == 200 and env.calls == [("google_ai_studio", aq)]


@pytest.mark.parametrize("key,named", [(ANT, "an Anthropic"), (OAI, "an OpenAI or DeepSeek")])
def test_a_key_from_another_provider_is_refused_naming_both_and_never_sent(env, key, named):
    status, body = _add(key)
    assert status == 400
    assert body["error"] == "This looks like %s key; Work Google is a pool of Google AI Studio keys." % named
    assert env.calls == []


def test_a_key_for_the_other_google_api_names_both(env):
    status, body = _add(GV)
    assert status == 400
    assert body["error"] == ("Google AI Studio did not accept this key, so it was not added to Work Google. "
                             "If it is a Google Vertex AI key, add it to a pool of Google Vertex AI keys instead.")
    assert env.calls == [("google_ai_studio", GV)]


@pytest.mark.parametrize("key,where", [(G1, "Work Google"), (G4, "Home Google")])
def test_a_key_already_in_this_or_another_pool(env, key, where):
    status, body = _add(key)
    assert (status, body["error"]) == (409, "This key is already in %s." % where)
    assert env.calls == []


def test_a_rate_limited_key_is_added_with_a_note(env):
    env.status[("google_ai_studio", G3)] = 429
    status, body = _add(G3)
    assert status == 200
    assert body["note"] == "Google AI Studio says this key is at its limit right now. It is used once the limit lifts."


def test_no_answer_saves_nothing(env):
    env.status[("google_ai_studio", G3)] = 0
    status, body = _add(G3)
    assert status == 400 and "did not answer" in body["error"]
    assert len(kps.find_pool(disk(env), "pool_w")["members"]) == 2


def test_a_full_pool_names_the_limit(env):
    roster = disk(env)
    roster["api_key_pools"][0]["members"] = [
        _member("AIzaSyFIXTURE-bulk-%03d-" % n + "x" * 16, "k%d" % n) for n in range(kps.MAX_MEMBERS)]
    env.path.write_text(json.dumps(roster), encoding="utf-8")
    status, body = _add(G3)
    assert status == 409
    assert body["error"] == ("Work Google already holds 50 keys, the most a pool can hold. Make a second "
                             "pool for more.")
    assert env.calls == []


def test_adding_to_a_gone_pool(env):
    status, body = _add(G3, pool_id="pool_nope")
    assert (status, body["error"]) == (404, kps.POOL_GONE)


@pytest.mark.parametrize("key,words", [
    (None, "Paste the key."), ("   ", "Paste the key."), (12345, keys.NOT_TEXT),
    ("A" * (keys.MAX_KEY + 1), "That is longer than any API key")])
def test_what_is_not_a_key_is_refused_before_any_call(env, key, words):
    status, body = _add(key)
    assert status == 400 and body["error"].startswith(words)
    assert env.calls == []


def test_a_huge_body_is_refused_unread(env):
    raw = json.dumps({"pool_id": "pool_w", "api_key": "x" * (70 * 1024)}).encode("utf-8")
    status, body = call("POST", "/api/key-pools/add-key", raw=raw)
    assert status == 413


def test_a_body_that_is_not_an_object(env):
    status, body = call("POST", "/api/key-pools/add-key", raw=b"[1, 2]")
    assert (status, body["error"]) == (400, "Send a JSON object.")


def test_a_vertex_pool_key_needs_its_project(env):
    status, body = _create(name="Cloud", key=GV, vertex_project="my-proj")
    pool_id = body["pool"]["id"]
    gv2 = "AIzaSyFIXTURE-vertex-two-" + "r" * 14
    ACCEPTS["vertex"].add(gv2)
    try:
        status, body = _add(gv2, pool_id=pool_id)
        assert status == 400 and body["field"] == "vertex_project"
        status, body = _add(gv2, pool_id=pool_id, vertex_project="other-proj")
        assert status == 200
    finally:
        ACCEPTS["vertex"].discard(gv2)


# ================================================= rename, reorder, remove, delete

def test_rename_the_pool_and_one_key(env):
    status, body = call("POST", "/api/key-pools/rename", {"pool_id": "pool_w", "member_id": fp(G2), "name": "Spare"})
    assert status == 200 and body["pool"]["members"][1]["name"] == "Spare"
    assert call("POST", "/api/key-pools/rename", {"pool_id": "pool_w", "name": "Home Google"})[1]["error"] == \
        "A pool is already called Home Google. Pick another name."
    assert call("POST", "/api/key-pools/rename", {"pool_id": "pool_w", "name": " "})[1]["error"] == \
        "Give the pool a name."
    assert call("POST", "/api/key-pools/rename", {"pool_id": "pool_w", "member_id": "k_x", "name": "Q"})[1][
        "error"] == "That key is no longer in Work Google. Refresh the page to see its keys."


def test_a_pool_renamed_while_a_chat_uses_it(env):
    before = kps.load_pool(env.am, "pool_w")
    call("POST", "/api/key-pools/rename", {"pool_id": "pool_w", "name": "Renamed"})
    after = kps.load_pool(env.am, "pool_w")
    assert after.id == before.id and after.members == before.members and after.name == "Renamed"
    from server.routes.stream_send_target import resolve_send_target
    target, err = resolve_send_target({}, env.am.get_agent("m-pool"))
    assert err is None and target.pool is not None


def test_reorder_keeps_a_key_added_on_another_device(env):
    _add(G3)
    status, body = call("POST", "/api/key-pools/reorder", {"pool_id": "pool_w", "member_ids": [fp(G2), "k_gone", fp(G1)]})
    assert status == 200
    assert [m["id"] for m in body["pool"]["members"]] == [fp(G2), fp(G1), fp(G3)]


@pytest.mark.parametrize("ids", ["k_1", None, [1, 2], ["k"] * (kps.MAX_MEMBERS + 1)])
def test_reorder_needs_a_list_of_ids(env, ids):
    status, body = call("POST", "/api/key-pools/reorder", {"pool_id": "pool_w", "member_ids": ids})
    assert (status, body["error"]) == (400, "Send the keys in their new order.")


def test_removing_the_current_key_hands_over_and_never_uses_it_again(env):
    state_for(str(env.relay)).record_success("pool_w", fp(G1))
    status, body = call("DELETE", "/api/key-pools/pool_w/keys/" + fp(G1))
    assert status == 200 and [m["id"] for m in body["pool"]["members"]] == [fp(G2)]
    assert env.am.get_agent("m-pool")["api_key"] == G2
    assert G1 not in env.path.read_text(encoding="utf-8")


def test_an_emptied_pool_says_so_on_the_next_send(env):
    call("DELETE", "/api/key-pools/pool_w/keys/" + fp(G1))
    status, body = call("DELETE", "/api/key-pools/pool_w/keys/" + fp(G2))
    assert status == 200 and body["pool"]["count"] == 0
    assert env.am.get_agent("m-pool")["api_key"] == ""
    from server.routes.stream_send_target import resolve_send_target
    target, err = resolve_send_target({}, env.am.get_agent("m-pool"))
    assert target is None
    assert err["message"] == "Work Google has no keys yet. Add a key to Work Google in Settings."


def test_removing_a_key_that_is_gone(env):
    status, body = call("DELETE", "/api/key-pools/pool_w/keys/k_nothere")
    assert status == 404 and body["error"].startswith("That key is no longer in Work Google")


def test_deleting_a_pool_in_use_names_the_models(env):
    env.am.add_agent({"id": "m-2", "name": "Second", "provider": "google", "model": "g", "api_key_pool": "pool_w"})
    status, body = call("DELETE", "/api/key-pools/pool_w")
    assert status == 409
    assert body["error"] == ("Work Google is used by Gemini Pool and Second. Move them to another key or pool "
                             "first, then delete it.")
    assert body["used_by"] == ["Gemini Pool", "Second"]
    # fix round 1 (pin changed on purpose, lesson 123): a model leaves a pool for a real key
    assert env.am.update_agent("m-pool", {"api_key_pool": "", "api_key": G3})[0]
    assert env.am.update_agent("m-2", {"api_key_pool": "", "api_key": G3})[0]
    assert call("DELETE", "/api/key-pools/pool_w")[0] == 200
    assert kps.find_pool(disk(env), "pool_w") is None


def test_deleting_a_gone_pool(env):
    assert call("DELETE", "/api/key-pools/pool_nope") == (404, {"ok": False, "error": kps.POOL_GONE})


# ================================================= check now and the live model list (fold 9)

def test_check_now_asks_the_pools_provider_once_a_minute(env):
    status, body = call("POST", "/api/key-pools/check", {"pool_id": "pool_w", "member_id": fp(G2)})
    assert status == 200 and body["ok"] and body["reason"] == "This key works with Google AI Studio."
    assert body["cached"] is False
    status, again = call("POST", "/api/key-pools/check", {"pool_id": "pool_w", "member_id": fp(G2)})
    assert again["cached"] is True and env.calls == [("google_ai_studio", G2)]
    view = call("GET", "/api/key-pools")[1]["pools"][0]
    assert view["members"][1]["last_check"]["kind"] == "ok"


def test_check_now_after_the_minute_asks_again(env, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(kp_routes, "_clock", lambda: now[0])
    call("POST", "/api/key-pools/check", {"pool_id": "pool_w", "member_id": fp(G2)})
    now[0] += kp_routes.CACHE_S + 1
    call("POST", "/api/key-pools/check", {"pool_id": "pool_w", "member_id": fp(G2)})
    assert len(env.calls) == 2


@pytest.mark.parametrize("status_code,kind", [(401, "refused"), (429, "rate"), (0, "no_answer"), (503, "no_answer")])
def test_check_now_says_what_the_provider_said(env, status_code, kind):
    env.status[("google_ai_studio", G1)] = status_code
    status, body = call("POST", "/api/key-pools/check", {"pool_id": "pool_w", "member_id": fp(G1)})
    assert status == 200 and body["kind"] == kind and body["ok"] is False
    assert body["reason"] == kp_routes._CHECK_WORDS[kind] % "Google AI Studio"


def test_check_now_on_a_gone_key(env):
    status, body = call("POST", "/api/key-pools/check", {"pool_id": "pool_w", "member_id": "k_zz"})
    assert status == 404


def test_check_now_the_disk_refuses_says_so_and_gives_no_new_version(env, monkeypatch):
    """Fix round 1, CQ 3: the check's save goes through the committing writer."""
    def broken_replace(src, dst):
        raise PermissionError("locked")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", broken_replace)
        patch.setattr("server.agent_roster_order.time.sleep", lambda s: None)
        status, body = call("POST", "/api/key-pools/check", {"pool_id": "pool_w", "member_id": fp(G2)})
    assert (status, body["error"]) == (500, kps.SAVE_FAILED) and "version" not in body
    view = call("GET", "/api/key-pools")[1]["pools"][0]
    assert view["version"] == 3 and view["members"][1]["last_check"] is None
    assert env.am.get_agent("m-pool")["api_key"] == G1
    status, body = call("POST", "/api/key-pools/check", {"pool_id": "pool_w", "member_id": fp(G2)})
    assert status == 200 and body["cached"] is False and body["version"] == 4    # never cached


def test_check_now_on_a_pool_deleted_while_it_was_checked(env, monkeypatch):
    async def probe_then_gone(raw, provider):
        assert call("DELETE", "/api/key-pools/pool_h")[0] == 200     # another device
        return detection.PoolProbeResult(True, "google_ai_studio", 200)

    monkeypatch.setattr(kp_routes, "_probe", probe_then_gone)
    status, body = call("POST", "/api/key-pools/check", {"pool_id": "pool_h", "member_id": fp(G4)})
    assert (status, body["error"]) == (404, kps.POOL_GONE)


def test_a_key_removed_then_added_back_is_checked_fresh(env):
    """Fix round 1, CQ 5: removing a key drops its Check now answer."""
    call("POST", "/api/key-pools/check", {"pool_id": "pool_w", "member_id": fp(G2)})
    assert call("DELETE", "/api/key-pools/pool_w/keys/" + fp(G2))[0] == 200
    assert _add(G2)[0] == 200
    status, body = call("POST", "/api/key-pools/check", {"pool_id": "pool_w", "member_id": fp(G2)})
    assert status == 200 and body["cached"] is False
    assert [c for c in env.calls if c == ("google_ai_studio", G2)] == [("google_ai_studio", G2)] * 3


def test_removing_one_key_keeps_the_other_keys_check(env):
    call("POST", "/api/key-pools/check", {"pool_id": "pool_w", "member_id": fp(G1)})
    assert call("DELETE", "/api/key-pools/pool_w/keys/" + fp(G2))[0] == 200
    status, body = call("POST", "/api/key-pools/check", {"pool_id": "pool_w", "member_id": fp(G1)})
    assert body["cached"] is True


def test_the_live_model_list_asks_the_first_key_not_waiting_once(env):
    state_for(str(env.relay)).record_failure("pool_w", fp(G1), "rate", retry_after_s=600)
    status, body = call("POST", "/api/key-pools/models", {"pool_id": "pool_w"})
    assert status == 200 and body["ok"] and body["models"][0]["model_id"] == "gemini-x"
    assert env.live_calls == [("google", [G2])]
    status, again = call("POST", "/api/key-pools/models", {"pool_id": "pool_w"})
    assert again["cached"] is True and len(env.live_calls) == 1


def test_the_live_model_list_when_every_key_waits_or_none_is_left(env):
    st = state_for(str(env.relay))
    st.record_failure("pool_w", fp(G1), "rate", retry_after_s=600)
    st.record_failure("pool_w", fp(G2), "rate", retry_after_s=600)
    status, body = call("POST", "/api/key-pools/models", {"pool_id": "pool_w"})
    assert status == 200 and body["ok"] is False and "is resting after a limit" in body["reason"]
    call("DELETE", "/api/key-pools/pool_h/keys/" + fp(G4))
    status, body = call("POST", "/api/key-pools/models", {"pool_id": "pool_h"})
    assert body["ok"] is False and body["reason"] == "Home Google has no keys yet. Add a key to Home Google in Settings."
    assert env.live_calls == []


def test_the_add_a_model_live_list_asks_each_pool_once(env):
    from server.routes.engine_rebuild_agent_capabilities import _saved_records
    env.am.add_agent({"id": "m-2", "name": "Second", "provider": "google", "model": "g", "api_key_pool": "pool_w"})
    records = _saved_records()
    assert [r.get("id") for r in records if r.get("api_key") in POOL_KEYS] == ["pool_w", "pool_h"]
    assert not [r for r in records if r.get("api_key_pool")]


# ================================================= item 5 / fold 6: two devices

def test_every_write_returns_the_new_version_and_the_last_write_wins(env):
    a = call("POST", "/api/key-pools/rename", {"pool_id": "pool_w", "name": "From Phone"})[1]
    b = call("POST", "/api/key-pools/rename", {"pool_id": "pool_w", "name": "From Desk"})[1]
    assert (a["version"], b["version"]) == (4, 5)
    assert call("GET", "/api/key-pools")[1]["pools"][0]["name"] == "From Desk"


def test_a_model_save_on_a_stale_copy_never_erases_a_pool(env):
    other = AgentManager(str(env.relay))          # the other device's writer
    status, body = keys.add_key(other, "anthropic", "Other", "sk-ant-api03-FIXTURE-other-" + "o" * 24)
    assert status == 200
    other_pool = kps.create_pool(other, "Made Elsewhere", "google", G3)
    assert other_pool[0] == 200
    env.am.update_agent("m-claude", {"name": "Claude 2"})   # env.am never re-read since
    saved = disk(env)
    assert [p["name"] for p in saved["api_key_pools"]][-1] == "Made Elsewhere"
    assert [k["name"] for k in saved["api_keys"]] == ["Other"]


def test_two_devices_adding_one_key_to_two_pools(env, monkeypatch):
    gate = threading.Barrier(2, timeout=10)

    async def slow_probe(raw, provider):
        gate.wait()            # both pass the first check before either writes
        return detection.PoolProbeResult(True, "google_ai_studio", 200)

    monkeypatch.setattr(kp_routes, "_probe", slow_probe)
    results = []

    def add(pool_id):
        results.append(_add(G3, pool_id=pool_id))

    threads = [threading.Thread(target=add, args=(p,)) for p in ("pool_w", "pool_h")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
    assert sorted(s for s, _ in results) == [200, 409]
    refused = next(b for s, b in results if s == 409)
    assert refused["error"] in ("This key is already in Work Google.", "This key is already in Home Google.")
    holders = [p["id"] for p in disk(env)["api_key_pools"] if G3 in [m["api_key"] for m in p["members"]]]
    assert len(holders) == 1


def test_a_pool_write_and_a_model_save_at_once_both_land(env):
    errors = []

    def model_saves():
        for n in range(15):
            ok, msg = env.am.update_agent("m-claude", {"name": "Claude %d" % n})
            if not ok:
                errors.append(msg)

    def pool_writes():
        for n in range(15):
            if call("POST", "/api/key-pools/rename", {"pool_id": "pool_h", "name": "Home %d" % n})[0] != 200:
                errors.append(n)

    threads = [threading.Thread(target=model_saves), threading.Thread(target=pool_writes)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    saved = disk(env)
    assert errors == []
    assert disk_agent(env, "m-claude")["name"] == "Claude 14"
    assert kps.find_pool(saved, "pool_h")["name"] == "Home 14"
    assert kps.find_pool(saved, "pool_h")["version"] == 16


def test_a_reader_during_a_load_never_sees_a_pool_model_without_its_key(env, monkeypatch):
    """Fix round 1, CQ 1: the load builds the roster in a local and assigns
    it once. This probe runs at the moment the load fills the keys -- what a
    reader on another thread (summary, research) would see right then."""
    seen = []
    real_fill = kps.fill_pool_keys

    def probing_fill(roster, relay_dir):
        seen.append(env.am.get_agent("m-pool")["api_key"])
        real_fill(roster, relay_dir)

    monkeypatch.setattr(kps, "fill_pool_keys", probing_fill)
    env.am.list_agents()
    env.am.reload()
    assert seen and set(seen) == {G1}
    assert env.am.get_agent("m-pool")["api_key"] == G1


def _reload_on_another_thread_inside_each_write(env, monkeypatch):
    """Every roster write first lets another thread try a model-list reload
    (the page's GET), giving it time to finish if nothing holds it back."""
    import server.agent_manager as agent_manager_module
    import server.agent_roster_order as order_module
    real_write, racers = order_module.write_roster, []

    def racing_write(manager, roster=None):
        racer = threading.Thread(target=env.am.list_agents)
        racer.start()
        racer.join(0.5)          # without the lock it reloads now, mid-write
        racers.append(racer)
        real_write(manager, roster)

    monkeypatch.setattr(order_module, "write_roster", racing_write)
    monkeypatch.setattr(agent_manager_module, "write_roster", racing_write)
    return racers


@pytest.mark.parametrize("writer", ["pool_write", "model_save"])
def test_a_reload_during_a_write_never_loses_the_change(env, monkeypatch, writer):
    """Fix round 1, CQ 2: every reload takes the key store's lock, so a reload
    on another thread waits for the write instead of swapping the roster the
    write is about to save (the change was lost, the answer said saved)."""
    racers = _reload_on_another_thread_inside_each_write(env, monkeypatch)
    if writer == "pool_write":
        status, body = call("POST", "/api/key-pools/rename", {"pool_id": "pool_w", "name": "Raced"})
        assert status == 200 and body["version"] == 4
    else:
        assert env.am.update_agent("m-claude", {"name": "Raced"})[0]
    for racer in racers:
        racer.join(10)
    assert racers and not any(r.is_alive() for r in racers)
    if writer == "pool_write":
        assert kps.find_pool(disk(env), "pool_w")["name"] == "Raced"
    else:
        assert disk_agent(env, "m-claude")["name"] == "Raced"
    assert env.am.get_agent("m-pool")["api_key"] == G1
    assert_no_pool_key_in_records(env)


# ================================================= GET

def test_the_pool_list_carries_state_terms_and_the_limit(env):
    state_for(str(env.relay)).record_failure("pool_w", fp(G1), "rate", retry_after_s=600)
    status, body = call("GET", "/api/key-pools")
    assert status == 200 and body["terms"] == kps.TERMS_NOTICE and body["max_keys"] == kps.MAX_MEMBERS
    work = body["pools"][0]
    assert work["used_by"] == [{"id": "m-pool", "name": "Gemini Pool"}] and work["version"] == 3
    assert work["members"][0]["state"]["ready_at"] is not None
    assert work["members"][1]["state"]["ready_at"] is None


# ================================================= keypool-b2b: b1's server nits (b3, folded)
# Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-30-keypool-b2b-the-provider-guide.md item 6.

def _cached_pools():
    return sorted({k[1] for k in kp_routes._CACHE})


def test_deleting_a_pool_forgets_its_cached_answers(env):
    """A deleted pool leaves no Check now or model-list answer behind; another pool's stay."""
    call("POST", "/api/key-pools/check", {"pool_id": "pool_h", "member_id": fp(G4)})
    call("POST", "/api/key-pools/models", {"pool_id": "pool_h"})
    call("POST", "/api/key-pools/check", {"pool_id": "pool_w", "member_id": fp(G1)})
    assert _cached_pools() == ["pool_h", "pool_w"]
    assert call("DELETE", "/api/key-pools/pool_h")[0] == 200
    assert _cached_pools() == ["pool_w"]


def test_negative_a_refused_delete_keeps_the_pools_cached_answers(env):
    """A pool a model uses is not deleted (409), so its answers are still true."""
    call("POST", "/api/key-pools/check", {"pool_id": "pool_w", "member_id": fp(G1)})
    assert call("DELETE", "/api/key-pools/pool_w")[0] == 409
    assert _cached_pools() == ["pool_w"]


def test_deleting_a_pool_forgets_its_rotation_state(env):
    """No stale rotation after a delete: the pool's resting keys and current key are gone
    from the state file; another pool's state stays."""
    st = state_for(str(env.relay))
    st.record_failure("pool_h", fp(G4), "rate", retry_after_s=600)
    st.record_failure("pool_w", fp(G1), "rate", retry_after_s=600)
    assert call("DELETE", "/api/key-pools/pool_h")[0] == 200
    saved = json.loads((env.relay / "key_pool_state.json").read_text(encoding="utf-8"))
    assert "pool_h" not in saved["pools"]
    assert st.snapshot("pool_w", [fp(G1)])[fp(G1)]["ready_at"] is not None


def test_negative_a_refused_delete_keeps_the_rotation_state(env):
    st = state_for(str(env.relay))
    st.record_failure("pool_w", fp(G1), "rate", retry_after_s=600)
    assert call("DELETE", "/api/key-pools/pool_w")[0] == 409
    assert st.snapshot("pool_w", [fp(G1)])[fp(G1)]["ready_at"] is not None


def test_record_validation_names_no_provider(env):
    """ADR-072: which providers need no saved key is the parser's one set, never a
    name written into the record checks."""
    import inspect
    from server import agent_record_validation as arv
    assert "claude_code" not in inspect.getsource(arv)


def test_a_claude_code_model_still_saves_with_no_key(env):
    from server import agent_record_validation as arv
    from server.routes.stream_request_parser import KEYLESS_PROVIDERS, NO_SAVED_KEY_PROVIDERS
    record = {"id": "m-cc", "name": "Claude Code", "provider": "claude_code", "model": "claude-x"}
    assert arv.missing_field(record) == ""
    assert "claude_code" in NO_SAVED_KEY_PROVIDERS and KEYLESS_PROVIDERS <= NO_SAVED_KEY_PROVIDERS
    # the stream's keyless rule is unchanged: claude_code never streams through it
    assert "claude_code" not in KEYLESS_PROVIDERS
    assert arv.missing_field(dict(record, provider="anthropic")) == "Missing required field: api_key"


def test_a_claude_code_model_leaves_a_pool_with_no_key(env):
    assert env.am.update_agent("m-pool", {"provider": "claude_code", "api_key_pool": ""})[0]
    assert disk_agent(env, "m-pool").get("api_key", "") == ""


def _asides(env):
    return sorted(p.name for p in env.relay.iterdir() if p.name.startswith("roster.json.unreadable-"))


def test_an_unreadable_roster_is_copied_aside_before_the_next_write(env):
    from server.agent_roster_order import load_roster
    broken = b'{"agents": [ {"id": "hand-edited", '
    env.path.write_bytes(broken)
    load_roster(env.am)
    assert len(_asides(env)) == 1
    env.am._save_roster()                                  # the next write saves the last good roster
    assert json.loads(env.path.read_text(encoding="utf-8"))["agents"]
    assert (env.relay / _asides(env)[0]).read_bytes() == broken   # the person's file survives whole


def test_the_same_unreadable_roster_is_copied_once_and_a_new_one_never_overwrites(env):
    from server.agent_roster_order import load_roster
    env.path.write_bytes(b"{one")
    load_roster(env.am)
    load_roster(env.am)
    assert len(_asides(env)) == 1
    env.path.write_bytes(b"{two, longer")
    load_roster(env.am)
    copies = _asides(env)
    assert len(copies) == 2
    assert sorted((env.relay / c).read_bytes() for c in copies) == [b"{one", b"{two, longer"]


def test_negative_a_readable_roster_is_never_copied_aside(env):
    from server.agent_roster_order import load_roster
    load_roster(env.am)
    assert _asides(env) == []


def test_a_roster_that_cannot_be_copied_aside_still_loads_the_last_good_one(env, monkeypatch):
    from server import agent_roster_order as aro
    good = env.am._roster
    env.path.write_bytes(b"{broken")

    def no_copy(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(aro.shutil, "copy2", no_copy)
    aro.load_roster(env.am)
    assert env.am._roster is good and _asides(env) == []


# ================================================= keypool-b2b fix round: a passing failure says so (CQ 3)
# A refusal of a key the person should fix carries kind "refused" or "wrong_provider";
# one no setup step fixes -- the provider did not answer, or HyperRelay cannot check or
# pool that provider's keys yet -- carries "no_answer" or "unsupported", so the page
# opens no guide for it (provider-guide-data.js failureOf).

def test_the_refusal_kinds_are_one_closed_set(env):
    assert kp_routes.REFUSAL_KINDS == ("refused", "wrong_provider", "no_answer", "unsupported", "malformed")
    assert kp_routes.PASSING_KINDS == ("no_answer", "unsupported", "malformed")


def test_a_first_key_nobody_could_check_is_no_answer(env, monkeypatch):
    async def broken(raw):
        raise RuntimeError("boom")

    monkeypatch.setattr(kp_routes, "_detect", broken)
    status, body = _create()
    assert (status, body["field"], body["kind"]) == (400, "api_key", "no_answer")


@pytest.mark.parametrize("how", ["detected", "chosen"])
def test_a_first_key_of_a_provider_hyperrelay_cannot_pool_is_unsupported(env, monkeypatch, how):
    async def odd(raw):
        return detection.DetectionResult("mistral", "endpoint-validated", {"mistral": 200})

    if how == "detected":
        monkeypatch.setattr(kp_routes, "_detect", odd)
        status, body = _create()
    else:
        status, body = _create(provider="mistral")
    assert (status, body["kind"]) == (400, "unsupported"), body
    assert body["error"] == "HyperRelay cannot make a pool of mistral keys yet."


@pytest.mark.parametrize("make,kind", [
    (lambda: _create(key=ODD), "refused"),                         # nobody accepted it
    (lambda: _create(key=GV, provider="google"), "wrong_provider"),  # it works elsewhere
])
def test_negative_a_first_key_turned_down_is_a_refusal_the_page_can_fix(env, make, kind):
    status, body = make()
    assert (status, body["field"], body["kind"]) == (400, "api_key", kind)


def test_negative_a_first_key_the_chosen_provider_refused_is_refused(env):
    status, body = _create(key=ODD, provider="google")
    assert (status, body["kind"]) == (400, "refused")


def _probe_says(monkeypatch, result=None, raises=False):
    async def fake(raw, provider):
        if raises:
            raise RuntimeError("boom")
        return result

    monkeypatch.setattr(kp_routes, "_probe", fake)


@pytest.mark.parametrize("status_code", [0, 500])
def test_more_keys_nobody_answered_for_are_no_answer(env, status_code):
    env.status[("google_ai_studio", G3)] = status_code
    status, body = _add(G3)
    assert (status, body["field"], body["kind"]) == (400, "api_key", "no_answer")


def test_a_probe_that_breaks_is_no_answer(env, monkeypatch):
    _probe_says(monkeypatch, raises=True)
    status, body = _add(G3)
    assert (status, body["kind"]) == (400, "no_answer")


def test_more_keys_of_a_provider_hyperrelay_cannot_check_are_unsupported(env, monkeypatch):
    _probe_says(monkeypatch, detection.PoolProbeResult(False, "google_ai_studio", 0, (), False))
    status, body = _add(G3)
    assert (status, body["kind"]) == (400, "unsupported")
    assert body["error"].startswith("HyperRelay cannot check Google AI Studio keys yet")


@pytest.mark.parametrize("key,kind", [(GV, "refused"), (ANT, "wrong_provider")])
def test_negative_more_keys_turned_down_are_refusals_the_page_can_fix(env, key, kind):
    status, body = _add(key)
    assert (status, body["field"], body["kind"]) == (400, "api_key", kind)


def test_negative_a_project_or_duplicate_refusal_carries_no_kind(env):
    """Only the key verdicts carry a kind; the page reads the field for the rest."""
    assert "kind" not in _create(key=GV)[1]                 # the project box
    assert "kind" not in _add(G1)[1]                        # already in this pool (409)


# ================================================= keypool-b2b fix round: CQ 6 and CQ 7

def test_deleting_a_pool_by_a_spaced_id_forgets_the_stored_ids_answers(env):
    """_find trims the id; the cache is cleared for the pool's stored id, not the typed one."""
    call("POST", "/api/key-pools/check", {"pool_id": "pool_h", "member_id": fp(G4)})
    assert _cached_pools() == ["pool_h"]
    assert call("DELETE", "/api/key-pools/%20pool_h%20")[0] == 200
    assert _cached_pools() == []


def test_a_readable_roster_whose_later_load_step_fails_is_never_copied_aside(env, monkeypatch):
    """Only a file that cannot be opened or parsed is copied aside; a fill or migration
    error on a good file keeps the last good roster and leaves no misnamed copy."""
    from server import agent_roster_order as aro
    import server.key_pool_store as store_mod
    good = env.am._roster

    def broken_fill(*_a, **_k):
        raise RuntimeError("fill failed")

    monkeypatch.setattr(store_mod, "fill_pool_keys", broken_fill)
    aro.load_roster(env.am)
    assert _asides(env) == []
    assert env.am._roster is good


def test_a_roster_that_parses_but_is_not_an_object_is_copied_aside(env):
    from server.agent_roster_order import load_roster
    env.path.write_bytes(b"[1, 2, 3]")
    good = env.am._roster
    load_roster(env.am)
    assert len(_asides(env)) == 1 and env.am._roster is good


# ================================================= keypool-b2b fix round 2: a refusal no setup step fixes
# (plan "Fix round 2", ADR-166). The detector turns a network error into status 0 and
# never raises, so a first key nobody answered for must be read from the statuses; a
# paste that is not a key is "malformed"; and every 400 on api_key carries a kind.

GOOGLE_ROWS = ("google_ai_studio", "vertex")
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _all_rows_say(env, key, code, rows=None):
    for row in rows or [r.provider for r in detection.DETECTION_TABLE]:
        env.status[(row, key)] = code


def _hinted(hint):
    return {"provider": hint} if hint else {}


@pytest.mark.parametrize("code", [0, 503])
@pytest.mark.parametrize("hint", [None, "google"])
def test_a_first_key_nobody_answered_for_is_no_answer(env, code, hint):
    """Status 0 (no network) or 5xx on every row the key could belong to: no definite
    no, so the key is not refused -- the page opens no guide for it."""
    _all_rows_say(env, G3, code, GOOGLE_ROWS)
    status, body = _create(**_hinted(hint))
    assert (status, body["field"], body["kind"]) == (400, "api_key", "no_answer"), body
    assert "did not answer" in body["error"] and "Nothing was saved" in body["error"]
    assert len(kps.public_pools(disk(env))) == 2   # nothing was made


@pytest.mark.parametrize("hint", [None, "google"])
def test_negative_a_first_key_every_row_refused_stays_refused(env, hint):
    _all_rows_say(env, G3, 401, GOOGLE_ROWS)
    status, body = _create(**_hinted(hint))
    assert (status, body["kind"]) == (400, "refused"), body


@pytest.mark.parametrize("code", [400, 403])
def test_negative_a_definite_no_of_any_code_is_refused(env, code):
    _all_rows_say(env, G3, code, GOOGLE_ROWS)
    assert _create()[1]["kind"] == "refused"


def test_a_first_key_one_row_refused_and_one_did_not_answer_is_no_answer(env):
    """Google AI Studio down, Vertex says no: the key may be AI Studio's -- not refused."""
    env.status[("google_ai_studio", G3)] = 0
    status, body = _create()
    assert (status, body["kind"]) == (400, "no_answer"), body
    assert body["error"].startswith("Google AI Studio did not answer")


def test_an_unknown_shape_with_one_provider_down_is_no_answer(env):
    env.status[("anthropic", ODD)] = 502
    status, body = _create(key=ODD)
    assert (status, body["kind"]) == (400, "no_answer"), body


def test_a_chosen_provider_that_did_not_answer_is_no_answer_even_if_another_took_it(env):
    """The chosen provider was not heard from, so "works with X, not Y" would be untrue."""
    env.status[("google_ai_studio", G3)] = 0
    env.status[("vertex", G3)] = 200
    status, body = _create(provider="google")
    assert (status, body["kind"]) == (400, "no_answer"), body


@pytest.mark.parametrize("hint", [None, "google"])
def test_a_first_key_at_its_limit_is_accepted_with_its_note(env, hint):
    """429 is handled the way keys 2..N are: the key is real, so the pool is made."""
    env.status[("google_ai_studio", G3)] = 429
    status, body = _create(**_hinted(hint))
    assert status == 200, body
    assert body["pool"]["provider"] == "google"
    assert "at its limit right now" in body["note"]
    assert kps.find_pool(disk(env), body["pool"]["id"])["members"][0]["api_key"] == G3


def test_a_first_key_at_its_limit_keeps_the_one_balance_note(env):
    """Both notes are kept: the limit and the key also saved on its own."""
    assert keys.add_key(env.am, "google", "Alone", G3)[0] == 200
    env.status[("google_ai_studio", G3)] = 429
    status, body = _create()
    assert status == 200 and "at its limit" in body["note"] and "also saved on its own" in body["note"]


def test_a_first_key_at_its_limit_on_two_rows_is_no_answer_never_a_guess(env):
    """Two providers both at their limit: which one the key is from cannot be told."""
    _all_rows_say(env, G3, 429, GOOGLE_ROWS)
    status, body = _create()
    assert (status, body["kind"]) == (400, "no_answer"), body
    assert "at its limit" in body["error"]


@pytest.mark.parametrize("raw,words", [
    ("", "Paste the key."), ("   ", "Paste the key."), (5, keys.NOT_TEXT),
    ("x" * (keys.MAX_KEY + 1), "That is longer than any API key"),
])
@pytest.mark.parametrize("route", ["create", "add"])
def test_a_paste_that_is_not_a_key_is_malformed(env, raw, words, route):
    status, body = _create(key=raw) if route == "create" else _add(raw)
    assert (status, body["field"], body["kind"]) == (400, "api_key", "malformed"), body
    assert body["error"].startswith(words)
    assert env.calls == []   # refused before any provider call


def test_malformed_is_a_passing_kind(env):
    assert "malformed" in kp_routes.REFUSAL_KINDS and "malformed" in kp_routes.PASSING_KINDS


# ------------------------------------- the class: every 400 on api_key carries a kind (item 3)

_KEY_ROUTE_INPUTS = [
    # (route, body) -- every way the two route files answer 400 on api_key
    ("/api/key-pools/create", {"name": "P", "terms_accepted": True, "api_key": ""}),
    ("/api/key-pools/create", {"name": "P", "terms_accepted": True, "api_key": ["x"]}),
    ("/api/key-pools/create", {"name": "P", "terms_accepted": True, "api_key": "x" * 9000}),
    ("/api/key-pools/create", {"name": "P", "terms_accepted": True, "api_key": ODD}),
    ("/api/key-pools/create", {"name": "P", "terms_accepted": True, "api_key": GV, "provider": "google"}),
    ("/api/key-pools/create", {"name": "P", "terms_accepted": True, "api_key": G3, "provider": "mistral"}),
    ("/api/key-pools/add-key", {"pool_id": "pool_w", "api_key": None}),
    ("/api/key-pools/add-key", {"pool_id": "pool_w", "api_key": "x" * 9000}),
    ("/api/key-pools/add-key", {"pool_id": "pool_w", "api_key": GV}),
    ("/api/key-pools/add-key", {"pool_id": "pool_w", "api_key": ANT}),
    ("/api/agents/keys/add", {"provider": "google", "name": "K", "api_key": ""}),
    ("/api/agents/keys/add", {"provider": "google", "name": "K", "api_key": 7}),
    ("/api/agents/keys/add", {"provider": "google", "name": "K", "api_key": "x" * 9000}),
    ("/api/agents/keys/replace", {"id": "@ANT", "api_key": ""}),
    ("/api/agents/keys/replace", {"id": "@ANT", "api_key": {}}),
    ("/api/agents/keys/replace", {"id": "@ANT", "api_key": "x" * 9000}),
    ("/api/agents/keys/replace", {"id": "@ANT", "api_key": OAI}),
]


def _with_ids(body):
    return {k: (fp(ANT) if v == "@ANT" else v) for k, v in body.items()}


@pytest.mark.parametrize("path,body", _KEY_ROUTE_INPUTS)
def test_every_400_on_api_key_from_the_key_routes_carries_a_known_kind(env, path, body):
    status, answer = call("POST", path, _with_ids(body))
    assert (status, answer.get("field")) == (400, "api_key"), answer
    assert answer.get("kind") in kp_routes.REFUSAL_KINDS, answer


@pytest.mark.parametrize("path,body,kind", [
    ("/api/agents/keys/add", {"provider": "google", "name": "K", "api_key": "x" * 9000}, "malformed"),
    ("/api/agents/keys/replace", {"id": "@ANT", "api_key": ""}, "malformed"),
    ("/api/agents/keys/replace", {"id": "@ANT", "api_key": OAI}, "wrong_provider"),
])
def test_the_single_key_routes_name_whose_fault_it_was(env, path, body, kind):
    """A paste that is not a key is passing; a replacement another provider's
    shape names is the key's own fault (the guide can say where to make one)."""
    assert call("POST", path, _with_ids(body))[1]["kind"] == kind


@pytest.mark.parametrize("path,body", [
    ("/api/agents/keys/add", {"provider": "google", "name": "K", "api_key": G3}),
    ("/api/agents/keys/add", {"provider": "", "name": "K", "api_key": G3}),        # field: provider
    ("/api/agents/keys/replace", {"id": "nope", "api_key": G3}),                   # 404
])
def test_negative_an_answer_that_is_not_a_400_on_api_key_gets_no_refusal_kind(env, path, body):
    status, answer = call("POST", path, body)
    assert not (status == 400 and answer.get("field") == "api_key")
    assert "kind" not in answer, answer


def _answers_400(path):
    """(line, key names, field) for every ``return 400, {...}`` dict literal in a source file."""
    import ast
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    out = []
    for node in ast.walk(tree):
        value = node.value if isinstance(node, ast.Return) else None
        if not (isinstance(value, ast.Tuple) and len(value.elts) == 2
                and isinstance(value.elts[0], ast.Constant) and value.elts[0].value == 400
                and isinstance(value.elts[1], ast.Dict)):
            continue
        names = {k.value: v for k, v in zip(value.elts[1].keys, value.elts[1].values)
                 if isinstance(k, ast.Constant)}
        field = names.get("field")
        out.append((node.lineno, set(names), field.value if isinstance(field, ast.Constant) else field))
    return out


@pytest.mark.parametrize("rel", ["server/routes/agent_key_pools.py", "server/routes/agent_keys.py",
                                 "server/key_pool_store.py"])
def test_no_400_on_api_key_in_the_source_lacks_a_kind(rel):
    """The enforcer for the class: a new refusal on api_key -- or one whose field is
    computed, so it could be api_key -- without a kind fails here, by line."""
    found = _answers_400(os.path.join(REPO_ROOT, rel))
    assert found, "the scan found no 400 answers in %s: it is not reading the file" % rel
    bad = [line for line, names, field in found
           if "field" in names and (not isinstance(field, str) or field == "api_key") and "kind" not in names]
    assert bad == [], "%s: a 400 on api_key without a kind at line(s) %s" % (rel, bad)


def test_the_single_key_store_refusals_are_the_ones_agent_keys_classifies():
    """agent_keys.py names the kind for api_key_store's refusals (format -> malformed,
    a replacement another provider's prefix names -> wrong_provider). A new 400 on
    api_key in api_key_store.py changes this count: classify it in agent_keys._kinded."""
    on_key = [line for line, _n, field in _answers_400(os.path.join(REPO_ROOT, "server", "api_key_store.py"))
              if field == "api_key"]
    assert len(on_key) == 7, on_key
