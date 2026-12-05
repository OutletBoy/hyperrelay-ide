"""S7a GC primitive: reference-complete teardown scoped to one chat_uuid."""
import json
from pathlib import Path
from server.engine_rebuild import chat_gc
from server.engine_rebuild.edit_log import EditLog, FileEditRecord


def _seed_editlog(storage_dir: Path, session_id: str) -> EditLog:
    log = EditLog(storage_dir=storage_dir)
    log.record(FileEditRecord(
        edit_id="e-" + session_id, session_id=session_id, timestamp_iso="2026-01-01T00:00:00Z",
        path="/x/f.py", operation="edit", pre_content="old",
        pre_content_hash="p", post_content_hash="q", is_create=False,
    ))
    return log


def _sidecar(chats_dir: Path, chat_uuid: str, ts: str) -> Path:
    p = chats_dir / f".fork-backup-{chat_uuid}-{ts}.json"
    p.write_text(json.dumps([{"id": "discarded"}]), encoding="utf-8")
    return p


def test_gc_purges_editlog_session_and_attributed_sidecars(tmp_path):
    chats_dir = tmp_path / "chats"; chats_dir.mkdir()
    edits_dir = tmp_path / "edits"; edits_dir.mkdir()
    uuid = "deadbeefdeadbeefdeadbeefdeadbeef"
    log = _seed_editlog(edits_dir, uuid)
    sc = _sidecar(chats_dir, uuid, "20260101T000000000000Z")
    assert log.all_records_for_session(uuid)            # seeded
    assert log._session_path(uuid).exists()

    res = chat_gc.gc_deleted_chat(uuid, chats_dir=str(chats_dir), edit_log=log)

    assert log.all_records_for_session(uuid) == []      # records purged
    assert not log._session_path(uuid).exists()         # session file unlinked
    assert not sc.exists()                               # attributed sidecar removed
    assert res["editlog_purged"] is True
    assert res["sidecars_removed"] == 1


def test_gc_NEVER_touches_a_forks_records_or_sidecars(tmp_path):
    # THE S8 should-FAIL mutant in unit form: GC parent must leave the fork intact.
    chats_dir = tmp_path / "chats"; chats_dir.mkdir()
    edits_dir = tmp_path / "edits"; edits_dir.mkdir()
    parent = "1111111111111111111111111111aaaa"
    fork =   "2222222222222222222222222222bbbb"
    log = _seed_editlog(edits_dir, parent)
    log.record(FileEditRecord(
        edit_id="e-fork", session_id=fork, timestamp_iso="2026-01-01T00:00:01Z",
        path="/x/g.py", operation="edit", pre_content="fold",
        pre_content_hash="fp", post_content_hash="fq", is_create=False,
    ))
    p_sc = _sidecar(chats_dir, parent, "20260101T000000000000Z")
    f_sc = _sidecar(chats_dir, fork,   "20260101T000000111111Z")

    chat_gc.gc_deleted_chat(parent, chats_dir=str(chats_dir), edit_log=log)

    # Parent gone; FORK fully intact (own uuid -> separate file + prefix-disjoint sidecar)
    assert log.all_records_for_session(parent) == []
    assert not p_sc.exists()
    assert log.all_records_for_session(fork)            # SURVIVES
    assert log._session_path(fork).exists()
    assert f_sc.exists()                                # SURVIVES


def test_gc_uses_prefix_glob_not_split_uuid_with_no_dashes(tmp_path):
    # chat_uuid is uuid4().hex (no dashes); ensure a sibling uuid sharing a prefix
    # is NOT swept (exact prefix `.fork-backup-<uuid>-`).
    chats_dir = tmp_path / "chats"; chats_dir.mkdir()
    edits_dir = tmp_path / "edits"; edits_dir.mkdir()
    uuid =  "abcd0000abcd0000abcd0000abcd0000"
    other = "abcd0000abcd0000abcd0000abcd9999"   # shares a leading run, different uuid
    log = _seed_editlog(edits_dir, uuid)
    keep = _sidecar(chats_dir, other, "20260101T000000000000Z")
    chat_gc.gc_deleted_chat(uuid, chats_dir=str(chats_dir), edit_log=log)
    assert keep.exists()   # the other chat's sidecar must NOT be swept


def test_gc_chat_uuid_none_is_graceful_noop_on_editlog(tmp_path):
    chats_dir = tmp_path / "chats"; chats_dir.mkdir()
    edits_dir = tmp_path / "edits"; edits_dir.mkdir()
    log = EditLog(storage_dir=edits_dir)
    res = chat_gc.gc_deleted_chat(None, chats_dir=str(chats_dir), edit_log=log)
    assert res["editlog_purged"] is False
    assert res["sidecars_removed"] == 0   # no uuid -> no attributed sidecars to sweep
