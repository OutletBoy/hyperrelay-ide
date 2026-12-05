"""keypool-a2 -- a model record that names a key pool, from the request to
the bridge (plan folds 5 and 6).

Driven through the real entry, ``parse_stream_request``; the roster is a fake
agent manager holding fixture keys in a temporary relay folder (never
``relay/roster.json``), and the pool state lives beside it.
"""
from __future__ import annotations

import asyncio
import dataclasses

import pytest

from server.engine_rebuild import key_pool_stream as kps
from server.engine_rebuild.key_pool_errors import RATE
from server.engine_rebuild.key_pool_state import state_for
from server.routes import stream_send_target as target_mod
from server.routes.shared_state import state

GEMINI = "gemini-2.5-flash"
ARGON_VERTEX = "publishers/google/models/gemini-4-argon"


class FakeManager:
    """The two members of the agent manager the saved-key store reads."""

    def __init__(self, roster):
        self._roster = roster
        self.loads = 0

    def _load_roster(self):
        self.loads += 1


def _member(i, project=""):
    m = {"name": "Key %d" % i, "api_key": "fixture-key-%d" % i}
    if project:
        m["vertex_project"] = project
    return m


def _roster(members, provider="google", pool_id="pool_w", name="Work"):
    return {"api_keys": [], "api_key_pools": [
        {"id": pool_id, "name": name, "provider": provider, "members": members}]}


@pytest.fixture
def relay(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "relay_dir", str(tmp_path))
    return tmp_path


def _parse(monkeypatch, record, roster, **body):
    import server.routes.stream_request_parser as parser_mod
    manager = FakeManager(roster)
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda data: record)
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m, *_a: False)
    monkeypatch.setattr(state, "get_agent_manager", lambda relay_dir: manager, raising=False)
    data = {"message": "hi"}
    data.update(body)
    return parser_mod.parse_stream_request(data)


def _record(**extra):
    rec = {"name": "Gem", "provider": "google", "model": GEMINI, "api_key_pool": "pool_w"}
    rec.update(extra)
    return rec


# -- fold 6: a record naming a pool sends through it ---------------------------

def test_a_record_naming_a_pool_parses_with_the_pools_current_key(relay, monkeypatch):
    config, api_key, err = _parse(monkeypatch, _record(), _roster([_member(1), _member(2)]))
    assert err is None
    assert isinstance(config.key_pool, kps.KeyPoolHandle)
    assert api_key == "fixture-key-1"
    assert [m.id for m in config.key_pool.pool.members] == config.key_pool.member_ids()


def test_the_pools_current_key_is_the_one_the_state_says(relay, monkeypatch):
    roster = _roster([_member(1), _member(2)])
    _cfg, _key, _err = _parse(monkeypatch, _record(), roster)
    ids = _cfg.key_pool.member_ids()
    pool_state = state_for(str(relay))
    pool_state.record_failure("pool_w", ids[0], RATE)
    pool_state.pick("pool_w", ids, GEMINI)                      # another chat moved on to key 2
    config, api_key, err = _parse(monkeypatch, _record(), roster)
    assert err is None and api_key == "fixture-key-2"


def test_a_pool_wins_over_a_stale_key_on_the_same_record(relay, monkeypatch):
    config, api_key, err = _parse(monkeypatch, _record(api_key="old-record-key"),
                                  _roster([_member(1)]))
    assert err is None and config.key_pool is not None and api_key == "fixture-key-1"


def test_negative_a_key_in_the_request_body_is_a_single_key_send(relay, monkeypatch):
    config, api_key, err = _parse(monkeypatch, _record(), _roster([_member(1)]),
                                  api_key="body-key")
    assert err is None and config.key_pool is None and api_key == "body-key"


def test_negative_a_record_without_a_pool_is_unchanged(relay, monkeypatch):
    rec = {"name": "Gem", "provider": "google", "model": GEMINI, "api_key": "record-key"}
    config, api_key, err = _parse(monkeypatch, rec, _roster([_member(1)]))
    assert err is None and config.key_pool is None and api_key == "record-key"


def test_negative_a_record_with_neither_key_nor_pool_still_says_missing_key(relay, monkeypatch):
    rec = {"name": "Gem", "provider": "google", "model": GEMINI}
    _config, _key, err = _parse(monkeypatch, rec, _roster([_member(1)]))
    assert err == {"error": "missing_field", "field": "api_key"}


# -- a pool that cannot be used says what to do, never a raw error --------------

def test_a_missing_pool_says_add_a_key(relay, monkeypatch):
    _c, _k, err = _parse(monkeypatch, _record(api_key_pool="pool_gone"), _roster([_member(1)]))
    assert err["error"] == "key_pool_unusable" and err["field"] == "api_key_pool"
    assert "Add a key or a key pool" in err["message"]


def test_an_empty_pool_says_add_a_key_naming_the_pool(relay, monkeypatch):
    _c, _k, err = _parse(monkeypatch, _record(), _roster([]))
    assert err["error"] == "key_pool_unusable"
    assert err["message"] == "Work has no keys yet. Add a key to Work in Settings."


def test_a_pool_of_another_providers_keys_is_refused_in_plain_words(relay, monkeypatch):
    _c, _k, err = _parse(monkeypatch, _record(), _roster([_member(1)], provider="anthropic"))
    assert err["error"] == "key_pool_wrong_provider"
    assert "Work" in err["message"] and "fixture-key" not in err["message"]


def test_negative_the_detector_spelling_of_the_same_provider_is_accepted(relay, monkeypatch):
    rec = _record(provider="google_ai_studio")
    config, _k, err = _parse(monkeypatch, rec, _roster([_member(1)], provider="google"))
    assert err is None and config.key_pool is not None


def test_the_roster_is_read_fresh_for_every_send(relay, monkeypatch):
    roster = _roster([_member(1)])
    _parse(monkeypatch, _record(), roster)
    roster["api_key_pools"][0]["members"] = [_member(5)]          # edited on another device
    config, api_key, err = _parse(monkeypatch, _record(), roster)
    assert err is None and api_key == "fixture-key-5"


# -- decision 7 at parse: the project travels with the pool's key ---------------

def test_a_vertex_pool_takes_its_project_from_the_member_not_the_record(relay, monkeypatch):
    rec = {"name": "Argon", "provider": "vertex", "model": ARGON_VERTEX,
           "api_key_pool": "pool_w", "vertex_project": "12345"}   # a number: refused on a single key
    config, api_key, err = _parse(monkeypatch, rec,
                                  _roster([_member(1, "proj-one")], provider="vertex"))
    assert err is None
    from server.routes.stream_turn_binding import bind_turn_key
    bound = bind_turn_key(config, api_key)
    assert (bound.api_key, bound.vertex_project) == ("fixture-key-1", "proj-one")


def test_negative_a_single_vertex_key_still_refuses_a_project_number(relay, monkeypatch):
    rec = {"name": "Argon", "provider": "vertex", "model": ARGON_VERTEX,
           "api_key": "record-key", "vertex_project": "12345"}
    _c, _k, err = _parse(monkeypatch, rec, _roster([]))
    assert err is not None and err["field"] == "vertex_project"


# -- fold 5: the route binds the turn and the tools through the pool handle -------

def test_negative_a_single_key_turn_binds_exactly_as_before(relay, monkeypatch):
    from server.routes.stream_turn_binding import bind_turn_key, pooled_dispatcher
    rec = {"name": "Gem", "provider": "google", "model": GEMINI, "api_key": "record-key"}
    config, api_key, _err = _parse(monkeypatch, rec, _roster([]))
    bound = bind_turn_key(config, api_key)
    assert bound == dataclasses.replace(config, api_key="record-key")

    def inner(*a, **k):
        return None
    assert pooled_dispatcher(inner, None) is inner


def test_a_tool_call_after_a_rotation_gets_the_new_key(relay, monkeypatch):
    from server.engine_rebuild.tool_base import ToolContext
    from server.routes.stream_turn_binding import pooled_dispatcher
    config, api_key, _err = _parse(monkeypatch, _record(provider="vertex", model=ARGON_VERTEX),
                                   _roster([_member(1, "proj-one"), _member(2, "proj-two")],
                                           provider="vertex"))
    handle = config.key_pool
    seen = {}

    async def inner(tu, tool_ctx, **kw):
        seen["key"], seen["project"], seen["kw"] = tool_ctx.api_key, tool_ctx.vertex_project, kw
        return "ok"

    dispatch = pooled_dispatcher(inner, handle)
    tool_ctx = ToolContext(session_id="s", agent_id="a", working_dir=str(relay),
                           api_key=api_key, vertex_project="proj-one")
    handle.use(handle.pool.members[1])                         # the wrapper rotated to key 2
    assert asyncio.run(dispatch("tu", tool_ctx, approved_ids={"x"})) == "ok"
    assert seen == {"key": "fixture-key-2", "project": "proj-two", "kw": {"approved_ids": {"x"}}}


def test_the_stream_route_uses_the_binding_helper():
    """sec-9: the config and ToolContext binding moved out of the 857-line route."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "server/routes/engine_rebuild_stream.py"
           ).read_text(encoding="utf-8")
    assert "bind_turn_key(" in src and "pooled_dispatcher(" in src
