"""Revert session-id resolution -- exact-match by chat_uuid (Track-3 S2 re-key).

ORIGINALLY (Track-1, 2026-06-08) this suite proved the read-side glob resolvers
used ``sanitize_session_component`` (not ``glob.escape``) so a spaced/metachar
chat name resolved to its on-disk ``<stem>__<agent>.json`` EditLog session files.

Track-3 S2 (2026-06-13) DELETED that glob entirely. The EditLog is now
partitioned on the chat's minted ``chat_uuid``: both twin resolvers
(``EditLog._resolve_session_ids`` and the route-side
``_resolve_session_ids_for_chat_sentinel``) resolve a ``chat:<file>`` sentinel
EXACTLY to ``[chat_uuid]`` via the ``resolve_chat_uuid`` seam (one file per chat;
agent is a record field). The name-derivation -> over-match collision class is
now STRUCTURALLY dissolved -- distinct chats mint distinct uuids -> distinct
files -> zero over-match by construction.

S2 Q1 ruling (LA-ratified 2026-06-13): the glob-RESOLUTION tests below were
rewritten to the new exact-match contract (intent preserved/strengthened: no
spurious union, now by construction). The ``sanitize_session_component`` HELPER
SURVIVES -- it still guards the ``_session_path`` storage-traversal encoder and
sanitizes the write-side transitional fallback id for a pre-mint bare chat -- so
its three isolation tests stay green unchanged.
"""
from __future__ import annotations

import json

import pytest

from server.engine_rebuild.edit_log import (
    EditLog,
    FileEditRecord,
    compute_content_hash,
)
from server.engine_rebuild.session_ids import sanitize_session_component
from server.routes.revert_preview_compute import (
    _resolve_session_ids_for_chat_sentinel,
)
from server.routes.stream_request_parser import _resolve_session_id

_SPACED_CHAT = "more test.json"
_SIBLING_CHAT = "more_test.json"        # the same-sanitize over-match sibling
_METACHAR_CHAT = "Q1 [draft].json"


def _seed_chat(chats_dir, filename, chat_uuid):
    """Seed a wrapped {chat_uuid, messages} chat file the seam reads exactly."""
    chats_dir.mkdir(parents=True, exist_ok=True)
    (chats_dir / filename).write_text(
        json.dumps({"chat_uuid": chat_uuid, "messages": []}), encoding="utf-8")


@pytest.fixture
def live_chats_dir(tmp_path, monkeypatch):
    """Point state.chats_dir at a temp chats dir -- resolve_chat_uuid reads it live."""
    from server.routes.shared_state import state
    chats = tmp_path / "chats"
    monkeypatch.setattr(state, "chats_dir", str(chats), raising=False)
    return chats


# -- SURVIVORS: the sanitize DEFENSE in isolation -----------------------------
# The helper still guards the _session_path storage-traversal encoder and the
# write-side bare-chat fallback; these three are unchanged from Track-1.


def test_sanitize_maps_space_to_underscore():
    assert sanitize_session_component("more test") == "more_test"


def test_sanitize_maps_metachars_and_dots():
    assert sanitize_session_component("Q1 [draft]") == "Q1__draft_"
    assert sanitize_session_component("a.b") == "a_b"


def test_sanitize_is_idempotent_on_clean_input():
    once = sanitize_session_component("more test")
    assert sanitize_session_component(once) == once


# -- WRITE-side: a minted chat keys on its chat_uuid --------------------------
# (Rewritten from test_sanitize_reproduces_writer_stem_component, which asserted
#  the OLD glob-key stem contract.)


def test_write_side_keys_on_chat_uuid_when_minted(live_chats_dir):
    _seed_chat(live_chats_dir, _SPACED_CHAT, "a" * 32)
    assert _resolve_session_id({"chat": _SPACED_CHAT, "agent_id": "g"}) == "a" * 32


def test_write_side_bare_chat_falls_back_to_sanitized_synthetic(live_chats_dir):
    # Pre-mint bare/absent -> transitional name-derived fallback (sanitized).
    assert _resolve_session_id({"chat": _SPACED_CHAT, "agent_id": "g"}) == "more_test__g"


# -- READER-1: revert_preview_compute twin -- exact-match, no bleed -----------


def test_reader1_spaced_chat_resolves_exact(live_chats_dir):
    _seed_chat(live_chats_dir, _SPACED_CHAT, "a" * 32)
    assert _resolve_session_ids_for_chat_sentinel("chat:" + _SPACED_CHAT) == ["a" * 32]


def test_reader1_sibling_not_over_matched(live_chats_dir):
    _seed_chat(live_chats_dir, _SPACED_CHAT, "a" * 32)
    _seed_chat(live_chats_dir, _SIBLING_CHAT, "b" * 32)   # same sanitize, DISTINCT uuid
    resolved = _resolve_session_ids_for_chat_sentinel("chat:" + _SPACED_CHAT)
    assert resolved == ["a" * 32]
    assert "b" * 32 not in resolved                       # no over-match -- structural


def test_reader1_metachar_chat_resolves_exact(live_chats_dir):
    _seed_chat(live_chats_dir, _METACHAR_CHAT, "c" * 32)
    assert _resolve_session_ids_for_chat_sentinel("chat:" + _METACHAR_CHAT) == ["c" * 32]


# -- READER-2: EditLog._resolve_session_ids -- same contract ------------------


def test_reader2_spaced_resolves_and_no_over_match(live_chats_dir):
    _seed_chat(live_chats_dir, _SPACED_CHAT, "a" * 32)
    _seed_chat(live_chats_dir, _SIBLING_CHAT, "b" * 32)
    resolved = EditLog()._resolve_session_ids("chat:" + _SPACED_CHAT)
    assert resolved == ["a" * 32]
    assert "b" * 32 not in resolved


def test_reader2_metachar_resolves(live_chats_dir):
    _seed_chat(live_chats_dir, _METACHAR_CHAT, "c" * 32)
    assert EditLog()._resolve_session_ids("chat:" + _METACHAR_CHAT) == ["c" * 32]


def test_reader2_real_id_passes_through_and_absent_resolves_empty(live_chats_dir):
    # S2 removes the literal-sentinel append: a real (non-sentinel) id passes
    # through unchanged; an absent/bare/re-minted chat sentinel resolves to [].
    assert EditLog()._resolve_session_ids("real-id") == ["real-id"]
    assert EditLog()._resolve_session_ids("chat:gone.json") == []


# -- End-to-end: resolve -> load -> records, keyed on chat_uuid ---------------


def test_end_to_end_sentinel_finds_recorded_edit(live_chats_dir, tmp_path):
    _seed_chat(live_chats_dir, _SPACED_CHAT, "a" * 32)
    log = EditLog(tmp_path / "edits")
    pre = "<html>original</html>"
    log.record(
        FileEditRecord(
            edit_id="e1",
            session_id="a" * 32,                 # the chat_uuid the sentinel resolves to
            timestamp_iso="2026-06-13T00:00:00+00:00",
            path=str((tmp_path / "fireworks.html").absolute()),
            operation="write",
            pre_content=pre,
            pre_content_hash=compute_content_hash(pre),
            post_content_hash=compute_content_hash(""),
            is_create=False,
        )
    )
    found = log.all_records_for_session("chat:" + _SPACED_CHAT)
    assert [r.edit_id for r in found] == ["e1"]
