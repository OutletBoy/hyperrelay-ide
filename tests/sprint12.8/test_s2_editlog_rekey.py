"""Track-3 S2 -- EditLog re-key on chat_uuid -- implementer + mutant-proof suite.

S2 partitions the EditLog (the revert ledger) on the stable ``chat_uuid`` S1
mints, with EXACT-MATCH resolution, and DELETES the name-derived, glob-resolved
key (the one structural defect Track-3 exists to close). Tasks:

  Task 1 -- the ``resolve_chat_uuid`` seam (reads ``state.chats_dir`` dynamically
            via the chat_io chokepoint; graceful None).
  Task 2 -- the WRITE-side key (``_resolve_session_id`` keys on chat_uuid) +
            ``FileEditRecord.agent_id`` field (field-only per the Q2 ruling).
  Task 3 -- the READ-side: BOTH twin resolvers become exact-match-by-chat_uuid.
  Task 5 -- the Section-17.1 Mutant Proofs (oracle = the SPEC, never the code).

The fixture ``live_chats_dir`` monkeypatches ``state.chats_dir`` because the seam
reads it LIVE. NOTE (binding, Task 5 Step 2b): because the units monkeypatch
``state.chats_dir``, a GREEN unit suite is NOT acceptance for this slice -- the
production read of ``state.chats_dir`` is only exercised by a real edit->revert
in the live IDE (+ a mid-session project switch). That live-verify is the LA's,
not this suite's.
"""
from __future__ import annotations

import json

import pytest

from server.engine_rebuild import edit_log as el


def _seed_chat(chats_dir, filename, chat_uuid):
    chats_dir.mkdir(parents=True, exist_ok=True)
    (chats_dir / filename).write_text(
        json.dumps({"chat_uuid": chat_uuid, "messages": []}), encoding="utf-8")


@pytest.fixture
def live_chats_dir(tmp_path, monkeypatch):
    """Point state.chats_dir at a temp chats dir -- the seam reads it dynamically."""
    from server.routes.shared_state import state
    chats = tmp_path / "chats"
    monkeypatch.setattr(state, "chats_dir", str(chats), raising=False)
    return chats


# ---------------------------------------------------------------------------
# Task 1 -- the chat_uuid seam
# ---------------------------------------------------------------------------


def test_seam_reads_chat_uuid_via_chat_io(live_chats_dir):
    _seed_chat(live_chats_dir, "c.json", "a" * 32)
    assert el.resolve_chat_uuid("c.json") == "a" * 32


def test_seam_absent_chat_returns_none_graceful(live_chats_dir):
    assert el.resolve_chat_uuid("missing.json") is None     # never raises -> no records


def test_seam_bare_chat_returns_none(live_chats_dir):
    live_chats_dir.mkdir(parents=True, exist_ok=True)
    (live_chats_dir / "bare.json").write_text(json.dumps([{"id": "m1"}]), encoding="utf-8")
    assert el.resolve_chat_uuid("bare.json") is None        # pre-mint bare (dual-read) -> None


def test_seam_unbound_chats_dir_returns_none(monkeypatch):
    # The Helper's wired-to-None blind spot, asserted directly: chats_dir None ->
    # None, never a crash. (Dynamic read means there is no binding to misconfigure.)
    from server.routes.shared_state import state
    monkeypatch.setattr(state, "chats_dir", None, raising=False)
    assert el.resolve_chat_uuid("c.json") is None


# ---------------------------------------------------------------------------
# Task 2 -- the WRITE-side key + the agent_id record field (field-only, Q2)
# ---------------------------------------------------------------------------


def test_write_keys_on_chat_uuid(live_chats_dir):
    from server.routes import stream_request_parser as srp
    _seed_chat(live_chats_dir, "c.json", "b" * 32)
    sid = srp._resolve_session_id({"chat": "c.json", "agent_id": "gemini-3-flash"})
    assert sid == "b" * 32                       # keyed on the chat_uuid, NOT chat__agent


def test_write_falls_back_to_synthetic_for_pre_mint_bare(live_chats_dir):
    # No minted chat on disk -> resolve_chat_uuid is None -> the transitional
    # name-derived fallback (Track-1 sanitize defense still live) keys it.
    from server.routes import stream_request_parser as srp
    sid = srp._resolve_session_id({"chat": "more test.json", "agent_id": "gemini-3-flash"})
    assert sid == "more_test__gemini-3-flash"    # sanitized synthetic, transitional


def _record(session_id, agent_id=None, edit_id="e", path="/f", ts="2026-06-13T00:00:00+00:00"):
    return el.FileEditRecord(
        edit_id=edit_id,
        session_id=session_id,
        timestamp_iso=ts,
        path=path,
        operation="edit",
        pre_content="x",
        pre_content_hash=el.compute_content_hash("x"),
        post_content_hash=el.compute_content_hash("y"),
        is_create=False,
        agent_id=agent_id,
    )


def test_agent_id_field_round_trips(tmp_path):
    # Field-only (Q2): agent_id is an optional FileEditRecord field that survives
    # the disk save -> load round-trip. (Live-path threading deferred.)
    log = el.EditLog(tmp_path)
    log.record(_record("u" * 32, agent_id="gemini-3-flash", edit_id="e1"))
    fresh = el.EditLog(tmp_path)
    recs = fresh.all_records_for_session("u" * 32)
    assert [r.agent_id for r in recs] == ["gemini-3-flash"]


def test_agent_id_defaults_none_when_omitted(tmp_path):
    # Existing constructors that omit agent_id keep working (record None).
    log = el.EditLog(tmp_path)
    log.record(_record("u" * 32, edit_id="e1"))   # no agent_id passed
    assert log.all_records_for_session("u" * 32)[0].agent_id is None


# ---------------------------------------------------------------------------
# Task 3 -- the READ-side: both twin resolvers exact-match-by-chat_uuid
# ---------------------------------------------------------------------------


def test_sentinel_resolves_exact_no_glob_no_bleed(live_chats_dir):
    _seed_chat(live_chats_dir, "my chat.json", "c" * 32)   # sanitizes to my_chat
    _seed_chat(live_chats_dir, "my_chat.json", "d" * 32)   # the over-match sibling
    log = el.EditLog()
    assert log._resolve_session_ids("chat:my chat.json") == ["c" * 32]   # exact, no bleed to d
    assert log._resolve_session_ids("real-uuid-passes-through") == ["real-uuid-passes-through"]


def test_sentinel_absent_chat_resolves_empty_graceful(live_chats_dir):
    assert el.EditLog()._resolve_session_ids("chat:gone.json") == []   # orphan-edge: no records, no crash


def test_route_twin_resolver_exact_no_glob_no_bleed(live_chats_dir):
    # The route-side TWIN must behave identically (exact-match by chat_uuid).
    from server.routes.revert_preview_compute import _resolve_session_ids_for_chat_sentinel as r
    _seed_chat(live_chats_dir, "my chat.json", "c" * 32)
    _seed_chat(live_chats_dir, "my_chat.json", "d" * 32)
    assert r("chat:my chat.json") == ["c" * 32]            # exact, no bleed
    assert r("real-uuid-passes-through") == ["real-uuid-passes-through"]
    assert r("chat:gone.json") == []                       # orphan-edge graceful


# ---------------------------------------------------------------------------
# Task 5 -- Section 17.1 Mutant Proofs (oracle = the SPEC, never the code)
# ---------------------------------------------------------------------------
# Each proof kills a specific broken variant the spec forbids:
#   - exact-match-no-bleed   -> test_sentinel_resolves_exact_no_glob_no_bleed (Task 3):
#                               a glob impl FAILS (the my_chat sibling bleeds).
#   - orphan-edge graceful   -> test_sentinel_absent_chat_resolves_empty_graceful (Task 3).
#   - agent-as-field         -> test_agent_id_field_round_trips (Task 2) + the collapse below.
#   - collision-dissolved    -> below.
# (no-glob-key-remains is the Task 5 Step 2 acceptance grep, recorded in handback.)


def test_mutant_collision_dissolved_distinct_uuids_distinct_histories(live_chats_dir, tmp_path):
    # SPEC acceptance #1 + the program's reason to exist: two chats whose names
    # sanitize to the SAME stem ("my_chat") but mint DISTINCT chat_uuids get
    # DISTINCT EditLog files -> DISTINCT revert histories. A glob-on-stem key
    # (the killed mutant) would UNION them (collision); exact-match dissolves it.
    _seed_chat(live_chats_dir, "my chat.json", "1" * 32)
    _seed_chat(live_chats_dir, "my_chat.json", "2" * 32)
    log = el.EditLog(tmp_path / "edits")
    log.record(_record("1" * 32, edit_id="a", path="/fileA"))
    log.record(_record("2" * 32, edit_id="b", path="/fileB"))
    a = log.all_records_for_session("chat:my chat.json")
    b = log.all_records_for_session("chat:my_chat.json")
    assert [r.edit_id for r in a] == ["a"]                  # only its own history
    assert [r.edit_id for r in b] == ["b"]                  # zero cross-talk


def test_mutant_two_agents_collapse_to_one_chat_file(tmp_path):
    # SPEC: agent demoted from the KEY to a record FIELD. Two agents editing one
    # chat (one chat_uuid) land in ONE <chat_uuid>.json with BOTH records, each
    # carrying its own agent_id -- NOT two <chat>__<agent>.json files (the killed
    # mutant: per-agent key still partitioning the storage).
    storage = tmp_path / "edits"
    log = el.EditLog(storage)
    log.record(_record("z" * 32, agent_id="gemini-3-flash", edit_id="a", path="/f1"))
    log.record(_record("z" * 32, agent_id="gpt-5", edit_id="b", path="/f2"))
    files = sorted(storage.glob("*.json"))
    assert len(files) == 1                                  # ONE file per chat, not per agent
    assert files[0].stem == "z" * 32
    recs = el.EditLog(storage).all_records_for_session("z" * 32)
    assert {(r.edit_id, r.agent_id) for r in recs} == {
        ("a", "gemini-3-flash"), ("b", "gpt-5"),
    }
