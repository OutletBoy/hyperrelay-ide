# tests/test_revert_engine_redux_drift.py
"""Track-3 S6a -- drift-protective transactional redux core."""
import os
import pytest
from server.engine_rebuild.edit_log import EditLog, FileEditRecord, compute_content_hash
from server.engine_rebuild import revert_engine_redux as redux


def _record(path, pre, post_src, *, is_create=False, session="s1"):
    """Build a FileEditRecord with a real post_content_hash from post_src text."""
    return FileEditRecord(
        edit_id=os.urandom(8).hex(), session_id=session,
        timestamp_iso="2026-06-20T00:00:00+00:00", path=path, path_portable=True,
        origin_project=None, operation="edit" if not is_create else "create",
        pre_content=pre, pre_content_hash=compute_content_hash(pre),
        post_content_hash=compute_content_hash(post_src), is_create=is_create,
    )


def test_classify_file_carries_record_key(tmp_path):
    """classify_file carries the EditLog stored key onto the FileRevertRecord."""
    f = tmp_path / "a.txt"
    f.write_text("AI-LEFT", encoding="utf-8")
    rec = _record("a.txt", pre="ORIG", post_src="AI-LEFT")  # stored key = "a.txt"
    fr = redux.classify_file(str(f), rec)
    assert fr.record_key == "a.txt"


def test_drift_check_clean_when_current_matches_baseline(tmp_path):
    """current on disk == AI's last-left (post_content_hash) -> NOT drifted."""
    f = tmp_path / "a.txt"
    f.write_text("AI-LEFT", encoding="utf-8")
    assert redux._drift_check(str(f), compute_content_hash("AI-LEFT")) is False


def test_drift_check_drifted_when_user_edited(tmp_path):
    """current != baseline (user edited out-of-band) -> DRIFTED."""
    f = tmp_path / "a.txt"
    f.write_text("USER-EDIT", encoding="utf-8")
    assert redux._drift_check(str(f), compute_content_hash("AI-LEFT")) is True


def test_drift_check_core_parity_newline_translation(tmp_path):
    """Mirrors core EXACTLY: the gate reads via Path.read_text (core's read at
    engine_rebuild_revert_core.py:248), which applies universal-newline
    translation (\\r\\n -> \\n on read). A pure line-ending representation
    difference is therefore NOT drift -- a Windows-editor / git-autocrlf
    checkout that turns LF into CRLF must not false-drift a clean,
    legitimately-revertable file. This is the behavior the live OG-Revert
    route tests depend on (Path.write_text emits CRLF on Windows while the
    seeded post_content_hash is the LF form).

    The "NO line-ending normalization" guardrail forbids layering classify's
    explicit .replace() on top of read_text -- it does NOT mean read_bytes."""
    f = tmp_path / "crlf.txt"
    f.write_bytes(b"line1\r\nline2")
    # baseline from the LF form: read_text normalizes the CRLF file -> CLEAN.
    assert redux._drift_check(str(f), compute_content_hash("line1\nline2")) is False
    # baseline from the CRLF form: read_text already collapsed it to LF, so a
    # CRLF-hash baseline no longer matches -> DRIFTED (core parity).
    assert redux._drift_check(str(f), compute_content_hash("line1\r\nline2")) is True


def test_execute_result_has_skipped_drifted_field():
    """ExecuteResult carries a skipped_drifted list (default empty)."""
    r = redux.ExecuteResult(total=0, succeeded=0, failed=0, errors=[], outcomes=[], skipped_drifted=[])
    assert r.skipped_drifted == []


def test_file_skipped_drifted_shape():
    s = redux.FileSkippedDrifted(path="/x/a.txt", reason=redux._SKIP_DRIFTED)
    assert s.path == "/x/a.txt"
    assert s.reason == "skipped_drifted"


def _seed_log(tmp_path, *records):
    log = EditLog(storage_dir=str(tmp_path / "editlog"))
    for r in records:
        log.record(r)
    return log


def test_drifted_modify_is_skipped_not_clobbered(tmp_path):
    """AC4 (modify): a file the user edited after the AI's edit is SKIPPED +
    reported; its user content is preserved on disk; clean files still revert."""
    drift = tmp_path / "drifted.txt"
    drift.write_text("USER-MANUAL-EDIT", encoding="utf-8")          # != AI-LEFT
    clean = tmp_path / "clean.txt"
    clean.write_text("AI-LEFT", encoding="utf-8")                   # == AI-LEFT
    rec_d = _record("drifted.txt", pre="ORIG-D", post_src="AI-LEFT")
    rec_c = _record("clean.txt",   pre="ORIG-C", post_src="AI-LEFT")
    log = _seed_log(tmp_path, rec_d, rec_c)
    fr_d = redux.classify_file(str(drift), rec_d)
    fr_c = redux.classify_file(str(clean), rec_c)

    result = redux.execute_revert([fr_d, fr_c], "s1", edit_log=log,
                                  chats_dir=str(tmp_path), working_dir=str(tmp_path))

    assert drift.read_text(encoding="utf-8") == "USER-MANUAL-EDIT"  # PRESERVED
    assert clean.read_text(encoding="utf-8") == "ORIG-C"           # reverted
    assert [s.path for s in result.skipped_drifted] == [str(drift)]


def test_drifted_create_delete_is_skipped_not_removed(tmp_path):
    """AC4 (create): a file the AI created then the USER edited must NOT be
    deleted by the revert (core hash-gates the created file too)."""
    created = tmp_path / "new.txt"
    created.write_text("USER-EDITED-THE-NEW-FILE", encoding="utf-8")
    # is_create: pre="" ; AI left it as "AI-CREATED"; user changed it since
    rec = _record("new.txt", pre="", post_src="AI-CREATED", is_create=True)
    log = _seed_log(tmp_path, rec)
    fr = redux.classify_file(str(created), rec)
    assert fr.action == "delete"

    result = redux.execute_revert([fr], "s1", edit_log=log,
                                  chats_dir=str(tmp_path), working_dir=str(tmp_path))

    assert created.exists()                                         # NOT removed
    assert created.read_text(encoding="utf-8") == "USER-EDITED-THE-NEW-FILE"
    assert [s.path for s in result.skipped_drifted] == [str(created)]


def test_all_or_nothing_on_prepare_failure(tmp_path, monkeypatch):
    """AC1: a Phase-1 prepare failure reverts 0 files; originals byte-identical."""
    a = tmp_path / "a.txt"; a.write_text("AI", encoding="utf-8")
    b = tmp_path / "b.txt"; b.write_text("AI", encoding="utf-8")
    rec_a = _record("a.txt", pre="ORIG-A", post_src="AI")
    rec_b = _record("b.txt", pre="ORIG-B", post_src="AI")
    log = _seed_log(tmp_path, rec_a, rec_b)
    frs = [redux.classify_file(str(a), rec_a), redux.classify_file(str(b), rec_b)]

    import server.engine_rebuild.staging as staging_mod
    real_mkstemp = staging_mod.tempfile.mkstemp
    calls = {"n": 0}
    def boom(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:           # fail preparing the 2nd op
            raise OSError("disk full")
        return real_mkstemp(*args, **kwargs)
    monkeypatch.setattr(staging_mod.tempfile, "mkstemp", boom)

    result = redux.execute_revert(frs, "s1", edit_log=log,
                                  chats_dir=str(tmp_path), working_dir=str(tmp_path))
    assert a.read_text(encoding="utf-8") == "AI"   # untouched
    assert b.read_text(encoding="utf-8") == "AI"   # untouched
    assert result.succeeded == 0
    assert result.failed >= 1


def test_zero_new_edit_records(tmp_path):
    """AC5: a revert through StagingArea (session_ctx=None) emits NO new
    FileEditRecord entries."""
    a = tmp_path / "a.txt"; a.write_text("AI", encoding="utf-8")
    rec_a = _record("a.txt", pre="ORIG-A", post_src="AI")
    log = _seed_log(tmp_path, rec_a)
    before = len(log.all_records_for_session("s1"))
    fr = redux.classify_file(str(a), rec_a)
    redux.execute_revert([fr], "s1", edit_log=log,
                         chats_dir=str(tmp_path), working_dir=str(tmp_path))
    # the revert consumes/leaves records via the route layer, NOT via staging;
    # staging itself must add none. Assert no NET ADD from the staging commit:
    after = len(log.all_records_for_session("s1"))
    assert after <= before          # staging added zero


def test_resurrect_parent_on_recreate(tmp_path):
    """AC6 (ADR-046): revert-recreate of a file whose parent dir was deleted
    recreates the parent (staging Phase-1 mkdir)."""
    sub = tmp_path / "sub"
    target = sub / "gone.txt"
    rec = _record("sub/gone.txt", pre="RESTORE-ME", post_src="RESTORE-ME")
    # file + parent absent on disk -> recreatable
    log = _seed_log(tmp_path, rec)
    fr = redux.classify_file(str(target), rec)
    assert fr.action == "recreate"
    redux.execute_revert([fr], "s1", edit_log=log,
                         chats_dir=str(tmp_path), working_dir=str(tmp_path))
    assert target.read_text(encoding="utf-8") == "RESTORE-ME"


def test_rollback_on_swap_failure(tmp_path, monkeypatch):
    """AC2/AC3: a Phase-2 swap failure after k swaps rolls back completed ops
    from backups (all-or-nothing); nothing claims success."""
    a = tmp_path / "a.txt"; a.write_text("AI", encoding="utf-8")
    b = tmp_path / "b.txt"; b.write_text("AI", encoding="utf-8")
    rec_a = _record("a.txt", pre="ORIG-A", post_src="AI")
    rec_b = _record("b.txt", pre="ORIG-B", post_src="AI")
    log = _seed_log(tmp_path, rec_a, rec_b)
    frs = [redux.classify_file(str(a), rec_a), redux.classify_file(str(b), rec_b)]

    import server.engine_rebuild.staging as staging_mod
    real_replace = staging_mod.os.replace
    calls = {"n": 0}
    def boom(src, dst, *a, **k):
        calls["n"] += 1
        if calls["n"] == 2:                 # fail the 2nd swap
            raise OSError("swap failed")
        return real_replace(src, dst, *a, **k)
    monkeypatch.setattr(staging_mod.os, "replace", boom)

    result = redux.execute_revert(frs, "s1", edit_log=log,
                                  chats_dir=str(tmp_path), working_dir=str(tmp_path))
    # all-or-nothing: rolled back from backups -> both originals restored to "AI".
    assert a.read_text(encoding="utf-8") == "AI"
    assert b.read_text(encoding="utf-8") == "AI"
    assert result.succeeded == 0
