"""keypool-a1: the saved key pool, read from the roster and resolved into
its usable keys in the person's order.

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-27-keypool-a-the-pool-and-its-rotation-in-the-engine.md
(decision 8, folds 6, 9 and 11). Fixture keys only, in a temporary relay folder.
"""
from __future__ import annotations

import json

import pytest

from server import key_pool_store as kps
from server.agent_manager import AgentManager
from server.api_key_store import fingerprint

K1 = "AQ.FIXTURE-ONE-" + "a" * 38
K2 = "AQ.FIXTURE-TWO-" + "b" * 38
K3 = "AQ.FIXTURE-THREE-" + "c" * 36


def _member(raw, name="", **extra):
    return dict({"name": name or raw[-4:], "api_key": raw}, **extra)


def _pool(pid="pool_a", name="Work Google", provider="google", members=()):
    return {"id": pid, "name": name, "provider": provider, "members": list(members)}


def _roster(*pools, agents=()):
    return {"agents": list(agents), "api_keys": [], kps.POOLS_FIELD: list(pools)}


# ------------------------------------------------------------- resolution

def test_members_resolve_in_the_persons_order():
    got = kps.resolve(_roster(_pool(members=[_member(K2), _member(K1), _member(K3)])), "pool_a")
    assert isinstance(got, kps.ResolvedPool)
    assert [m.api_key for m in got.members] == [K2, K1, K3]
    assert [m.id for m in got.members] == [fingerprint(K2), fingerprint(K1), fingerprint(K3)]
    assert got.provider == "google" and got.name == "Work Google"


def test_member_id_is_the_keys_fingerprint_even_if_the_record_says_otherwise():
    got = kps.resolve(_roster(_pool(members=[_member(K1, id="k_forged")])), "pool_a")
    assert got.members[0].id == fingerprint(K1)


def test_a_pool_of_one_key_resolves():
    got = kps.resolve(_roster(_pool(members=[_member(K1)])), "pool_a")
    assert len(got.members) == 1


def test_the_detector_vocabulary_is_normalised_to_the_store_id():
    got = kps.resolve(_roster(_pool(provider="google_ai_studio", members=[_member(K1)])), "pool_a")
    assert got.provider == "google"


def test_a_paused_key_is_never_handed_out():
    pool = _pool(members=[_member(K1, paused=True), _member(K2)])
    got = kps.resolve(_roster(pool), "pool_a")
    assert [m.api_key for m in got.members] == [K2]


def test_negative_a_key_not_paused_is_handed_out():
    pool = _pool(members=[_member(K1, paused=False), _member(K2)])
    assert len(kps.resolve(_roster(pool), "pool_a").members) == 2


def test_a_key_listed_twice_is_used_once():
    pool = _pool(members=[_member(K1), _member(K2), _member(" " + K1 + " ")])
    got = kps.resolve(_roster(pool), "pool_a")
    assert [m.api_key for m in got.members] == [K1, K2]


@pytest.mark.parametrize("bad", ["", "Not set", None, 42, {"x": 1}])
def test_a_member_with_no_key_is_skipped(bad):
    pool = _pool(members=[{"name": "broken", "api_key": bad}, _member(K2)])
    assert [m.api_key for m in kps.resolve(_roster(pool), "pool_a").members] == [K2]


def test_a_vertex_members_project_travels_with_its_key():
    pool = _pool(provider="vertex", members=[_member(K1, vertex_project="proj-one"),
                                              _member(K2, vertex_project="proj-two")])
    got = kps.resolve(_roster(pool), "pool_a")
    assert [(m.api_key, m.vertex_project) for m in got.members] == [(K1, "proj-one"), (K2, "proj-two")]


def test_a_vertex_member_without_a_project_is_skipped():
    pool = _pool(provider="vertex", members=[_member(K1), _member(K2, vertex_project="proj-two")])
    got = kps.resolve(_roster(pool), "pool_a")
    assert [m.api_key for m in got.members] == [K2]


def test_negative_a_non_vertex_member_needs_no_project():
    got = kps.resolve(_roster(_pool(provider="google", members=[_member(K1)])), "pool_a")
    assert got.members[0].vertex_project == ""


def test_a_vertex_member_with_a_bad_project_id_is_skipped():
    pool = _pool(provider="vertex", members=[_member(K1, vertex_project="no spaces allowed!"),
                                              _member(K2, vertex_project="proj-two")])
    assert [m.api_key for m in kps.resolve(_roster(pool), "pool_a").members] == [K2]


# ------------------------------------------------- refusals in plain words

def test_an_empty_pool_says_add_a_key_naming_the_pool():
    got = kps.resolve(_roster(_pool(members=[])), "pool_a")
    assert isinstance(got, kps.PoolRefusal)
    assert "add a key to work google" in got.message.lower()


def test_a_pool_whose_keys_are_all_paused_says_so():
    got = kps.resolve(_roster(_pool(members=[_member(K1, paused=True)])), "pool_a")
    assert isinstance(got, kps.PoolRefusal) and "paused" in got.message.lower()


def test_a_vertex_pool_with_no_projects_names_the_project_step():
    got = kps.resolve(_roster(_pool(provider="vertex", members=[_member(K1)])), "pool_a")
    assert isinstance(got, kps.PoolRefusal) and "google cloud project" in got.message.lower()


def test_a_missing_pool_says_add_a_key_never_a_raw_error():
    got = kps.resolve(_roster(), "pool_gone")
    assert isinstance(got, kps.PoolRefusal)
    low = got.message.lower()
    assert "no longer saved" in low and "add a key" in low and "pool_gone" not in got.message


@pytest.mark.parametrize("roster", [
    {}, {kps.POOLS_FIELD: "junk"}, {kps.POOLS_FIELD: [None, 3, "x"]},
    {kps.POOLS_FIELD: [{"id": "pool_a", "members": "junk"}]},
    {kps.POOLS_FIELD: [{"id": "pool_a", "members": [None, "x", 7]}]},
])
def test_malformed_records_never_crash(roster):
    assert isinstance(kps.resolve(roster, "pool_a"), kps.PoolRefusal)


def test_no_raw_key_in_a_refusal_or_a_public_view():
    roster = _roster(_pool(members=[_member(K1), _member(K2, paused=True)]))
    text = json.dumps(kps.public_pools(roster)) + repr(kps.resolve(roster, "pool_a"))
    assert K1 not in text and K2 not in text


def test_public_view_names_count_and_previews():
    roster = _roster(_pool(members=[_member(K1, name="Work 1"), _member(K2, name="Work 2", paused=True)]))
    [view] = kps.public_pools(roster)
    assert view["id"] == "pool_a" and view["count"] == 2 and view["provider"] == "google"
    assert [m["name"] for m in view["members"]] == ["Work 1", "Work 2"]
    assert [m["paused"] for m in view["members"]] == [False, True]
    assert all(m["preview"].startswith("...") for m in view["members"])


def test_member_repr_hides_the_key():
    got = kps.resolve(_roster(_pool(members=[_member(K1)])), "pool_a")
    assert K1 not in repr(got.members[0]) and K1 not in str(got.members[0])


# ------------------------------------------- the agent record's pool field

def test_an_agent_names_its_pool_by_id():
    agent = {"id": "a1", "provider": "google", kps.AGENT_POOL_FIELD: "pool_a"}
    got = kps.resolve_for_agent(_roster(_pool(members=[_member(K1)]), agents=[agent]), agent)
    assert isinstance(got, kps.ResolvedPool) and got.id == "pool_a"


def test_negative_an_agent_without_a_pool_resolves_to_none():
    agent = {"id": "a1", "provider": "google", "api_key": K1}
    assert kps.resolve_for_agent(_roster(_pool(members=[_member(K1)])), agent) is None


@pytest.mark.parametrize("value", ["", "  ", None, 7, ["pool_a"]])
def test_negative_a_blank_or_odd_pool_field_is_no_pool(value):
    agent = {"id": "a1", kps.AGENT_POOL_FIELD: value}
    assert kps.resolve_for_agent(_roster(_pool(members=[_member(K1)])), agent) is None


# ------------------------------------------------ through the real roster

def test_load_pool_reads_the_roster_on_disk(tmp_path):
    relay = tmp_path / "relay"
    relay.mkdir()
    (relay / "roster.json").write_text(json.dumps(_roster(_pool(members=[_member(K1), _member(K2)]))),
                                       encoding="utf-8")
    am = AgentManager(str(relay))
    got = kps.load_pool(am, "pool_a")
    assert [m.api_key for m in got.members] == [K1, K2]


def test_load_pool_sees_an_edit_made_after_the_manager_loaded(tmp_path):
    """Two devices: the pool is re-read on every resolve, never a stale copy."""
    relay = tmp_path / "relay"
    relay.mkdir()
    path = relay / "roster.json"
    path.write_text(json.dumps(_roster(_pool(members=[_member(K1)]))), encoding="utf-8")
    am = AgentManager(str(relay))
    assert len(kps.load_pool(am, "pool_a").members) == 1
    path.write_text(json.dumps(_roster(_pool(members=[_member(K1), _member(K3)]))), encoding="utf-8")
    assert [m.api_key for m in kps.load_pool(am, "pool_a").members] == [K1, K3]


# ------------------------------- keypool-b1: the fill, the strip, the pick

def _pool_agent(pid="pool_a", aid="a1"):
    return {"id": aid, "provider": "google", "api_key": "", kps.AGENT_POOL_FIELD: pid}


def test_strip_returns_a_copy_with_no_pool_key_and_leaves_the_live_roster():
    roster = _roster(_pool(members=[_member(K1)]), agents=[dict(_pool_agent(), api_key=K1),
                                                           {"id": "s", "api_key": K2}])
    out = kps.strip_pool_keys(roster)
    assert out["agents"][0]["api_key"] == "" and out["agents"][1]["api_key"] == K2
    assert roster["agents"][0]["api_key"] == K1          # never the live record


def test_negative_strip_without_pool_models_is_the_same_roster():
    roster = _roster(agents=[{"id": "s", "api_key": K2}])
    assert kps.strip_pool_keys(roster) is roster


def test_fill_gives_each_pool_model_its_pools_key(tmp_path):
    roster = _roster(_pool(members=[_member(K1), _member(K2)]), _pool("pool_b", "B", members=[]),
                     agents=[_pool_agent(), _pool_agent("pool_b", "a2"), _pool_agent("pool_gone", "a3"),
                             {"id": "s", "api_key": K3}])
    kps.fill_pool_keys(roster, str(tmp_path))
    assert [a["api_key"] for a in roster["agents"]] == [K1, "", "", K3]


def test_pick_follows_the_current_key_and_skips_a_resting_one(tmp_path):
    from server.engine_rebuild.key_pool_state import state_for
    roster = _roster(_pool(members=[_member(K1), _member(K2), _member(K3)]))
    st = state_for(str(tmp_path))
    st.record_success("pool_a", fingerprint(K2))
    assert kps.pick_member(roster, "pool_a", str(tmp_path)).api_key == K2
    st.record_failure("pool_a", fingerprint(K2), "rate", retry_after_s=600)
    assert kps.pick_member(roster, "pool_a", str(tmp_path)).api_key == K3   # the next one after it
    for raw in (K1, K3):
        st.record_failure("pool_a", fingerprint(raw), "rate", retry_after_s=600)
    assert kps.pick_member(roster, "pool_a", str(tmp_path), ready_only=True) is None
    assert kps.pick_member(roster, "pool_a", str(tmp_path)).api_key == K2   # all wait: the current one


def test_pick_with_an_unreadable_state_file_uses_the_first_key(tmp_path):
    (tmp_path / "key_pool_state.json").write_text("{not json", encoding="utf-8")
    roster = _roster(_pool(members=[_member(K1), _member(K2)]))
    assert kps.pick_member(roster, "pool_a", str(tmp_path / "elsewhere")).api_key == K1
    assert kps.pick_member(roster, "pool_a", str(tmp_path)).api_key == K1
    assert kps.pick_member(roster, "pool_a", None).api_key == K1


def test_the_list_entry_and_the_live_record_of_a_pool(tmp_path):
    roster = _roster(_pool(members=[_member(K1), _member(K2)]), agents=[_pool_agent()])
    [entry] = kps.list_entries(roster)
    assert (entry["kind"], entry["preview"], entry["agent_ids"]) == ("pool", "2 keys", ["a1"])
    assert K1 not in json.dumps(entry) and K2 not in json.dumps(entry)
    [record] = kps.live_records(roster, str(tmp_path))
    assert (record["id"], record["provider"], record["api_key"]) == ("pool_a", "google", K1)
