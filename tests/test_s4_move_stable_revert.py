# tests/test_s4_move_stable_revert.py
import os, shutil, hashlib
import pytest
from server.engine_rebuild.edit_log import EditLog, FileEditRecord
from server.engine_rebuild import portable_revert_path as P


def _h(s): return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _point_state(monkeypatch, root, puid):
    chats = os.path.join("relay", "workspaces", puid, "chats")
    monkeypatch.setattr(P, "current_root_and_uuid", lambda: (root, puid))
    return chats


def test_move_stable_revert_restores_at_new_location(tmp_path, monkeypatch):
    from server.routes.engine_rebuild_revert_core import revert_last
    PUID = "UUID-move"
    old_root = tmp_path / "proj_old"; (old_root / "src").mkdir(parents=True)
    (old_root / "src" / "app.py").write_text("NEW", encoding="utf-8")
    log = EditLog()
    monkeypatch.setattr("server.routes.engine_rebuild_revert_core.get_default_edit_log", lambda: log)
    log.record(FileEditRecord(edit_id="e1", session_id="CHATU", timestamp_iso="2026-06-14T00:00:00+00:00",
        path="src/app.py", path_portable=True, origin_project=None, operation="write",
        pre_content="OLD", pre_content_hash=_h("OLD"), post_content_hash=_h("NEW"), is_create=False))
    # MOVE the folder (marker travels -> same PUID); re-point state to the NEW root
    new_root = tmp_path / "proj_new"; shutil.move(str(old_root), str(new_root))
    chats = _point_state(monkeypatch, str(new_root), PUID)
    result = revert_last("CHATU", "src/app.py", working_dir=str(new_root), chats_dir=chats)
    assert result.reverted is True
    assert (new_root / "src" / "app.py").read_text(encoding="utf-8") == "OLD"


def test_mutant_absolute_path_fails_after_move(tmp_path, monkeypatch):
    # MUTANT of the OLD design: the record stores an ABSOLUTE path (path_portable=False,
    # no origin_project). After the move it does NOT match the new location -> no restore.
    from server.routes.engine_rebuild_revert_core import revert_last
    PUID = "UUID-mut"
    old_root = tmp_path / "old"; (old_root / "src").mkdir(parents=True)
    (old_root / "src" / "app.py").write_text("NEW", encoding="utf-8")
    log = EditLog()
    monkeypatch.setattr("server.routes.engine_rebuild_revert_core.get_default_edit_log", lambda: log)
    log.record(FileEditRecord(edit_id="e1", session_id="CHATU", timestamp_iso="2026-06-14T00:00:00+00:00",
        path=str((old_root / "src" / "app.py")), path_portable=False, origin_project=None,
        operation="write", pre_content="OLD", pre_content_hash=_h("OLD"),
        post_content_hash=_h("NEW"), is_create=False))
    new_root = tmp_path / "new"; shutil.move(str(old_root), str(new_root))
    chats = _point_state(monkeypatch, str(new_root), PUID)
    result = revert_last("CHATU", "src/app.py", working_dir=str(new_root), chats_dir=chats)
    # incoming "src/app.py" -> stored "src/app.py"; the absolute-keyed record does NOT match
    assert result.reverted is False and result.kind == "no_history"


def test_outside_root_refuses_after_move(tmp_path, monkeypatch):
    from server.routes.engine_rebuild_revert_core import revert_last
    outside = tmp_path / "ext" / "x.txt"; outside.parent.mkdir(parents=True)
    outside.write_text("NEW", encoding="utf-8")
    log = EditLog()
    monkeypatch.setattr("server.routes.engine_rebuild_revert_core.get_default_edit_log", lambda: log)
    log.record(FileEditRecord(edit_id="e1", session_id="CHATU", timestamp_iso="2026-06-14T00:00:00+00:00",
        path=str(outside), path_portable=False, origin_project="UUID-old", operation="write",
        pre_content="OLD", pre_content_hash=_h("OLD"), post_content_hash=_h("NEW"), is_create=False))
    chats = _point_state(monkeypatch, str(tmp_path / "root"), "UUID-NEW")   # project_uuid changed
    result = revert_last("CHATU", str(outside), working_dir=str(tmp_path / "root"), chats_dir=chats)
    assert result.reverted is False and result.kind == "outside_root_moved"
    # The refusal maps to HTTP 409 (benign-refused), not a 500 server error.
    from server.routes.engine_rebuild_revert_core import _http_status_for_result
    assert _http_status_for_result(result) == 409


def test_coupling_guard_refuses_uncoupled_root(tmp_path, monkeypatch):
    from server.routes.engine_rebuild_revert_core import revert_last
    monkeypatch.setattr(P, "current_root_and_uuid", lambda: (str(tmp_path), "UUID-X"))
    # chats_dir is the FLAT startup default (relay/chats) -> coupling fails -> refuse
    result = revert_last("CHATU", "src/app.py", working_dir=str(tmp_path),
                         chats_dir=os.path.join("relay", "chats"))
    assert result.reverted is False and result.kind == "ambiguous_root"


def test_dual_read_legacy_absolute_record_does_not_crash(tmp_path, monkeypatch):
    # ADR-039 wiped legacy data, but the read path stays TOTAL (spec section 7):
    # a legacy/dual-read absolute IN-ROOT record (path_portable=False,
    # origin_project=None) must NEVER crash revert. Under the single-relative-key
    # design the relative lookup does not match the absolute key, so the benign
    # outcome is no_history -- not an exception. (The plan section 5.6 / spec
    # section 7 binding requirement is 'never crash'; the relative-key lookup
    # makes in-root legacy absolute records unreachable, which is acceptable
    # because ADR-039 guarantees no legacy records exist in production.)
    from server.routes.engine_rebuild_revert_core import revert_last
    PUID = "UUID-legacy"
    root = tmp_path / "proj"; (root / "src").mkdir(parents=True)
    f = root / "src" / "app.py"; f.write_text("NEW", encoding="utf-8")
    log = EditLog()
    monkeypatch.setattr("server.routes.engine_rebuild_revert_core.get_default_edit_log", lambda: log)
    log.record(FileEditRecord(edit_id="e1", session_id="CHATU", timestamp_iso="2026-06-14T00:00:00+00:00",
        path=str(f), path_portable=False, origin_project=None, operation="write",
        pre_content="OLD", pre_content_hash=_h("OLD"), post_content_hash=_h("NEW"), is_create=False))
    chats = _point_state(monkeypatch, str(root), PUID)
    result = revert_last("CHATU", "src/app.py", working_dir=str(root), chats_dir=chats)
    assert result.ok is True and result.reverted is False and result.kind == "no_history"


def test_dual_read_legacy_absolute_outside_root_applies_in_place(tmp_path, monkeypatch):
    # The dual-read shape that DOES round-trip: a non-portable absolute record
    # for an OUTSIDE-root path with no origin_project. to_stored(absolute) keeps
    # the absolute key so the lookup matches; to_target returns it in place;
    # origin_project is None so the move-refuse check is skipped. Applies cleanly.
    from server.routes.engine_rebuild_revert_core import revert_last
    PUID = "UUID-dr2"
    root = tmp_path / "proj"; root.mkdir(parents=True)
    outside = tmp_path / "ext" / "y.txt"; outside.parent.mkdir(parents=True)
    outside.write_text("NEW", encoding="utf-8")
    log = EditLog()
    monkeypatch.setattr("server.routes.engine_rebuild_revert_core.get_default_edit_log", lambda: log)
    log.record(FileEditRecord(edit_id="e1", session_id="CHATU", timestamp_iso="2026-06-14T00:00:00+00:00",
        path=str(outside), path_portable=False, origin_project=None, operation="write",
        pre_content="OLD", pre_content_hash=_h("OLD"), post_content_hash=_h("NEW"), is_create=False))
    chats = _point_state(monkeypatch, str(root), PUID)
    result = revert_last("CHATU", str(outside), working_dir=str(root), chats_dir=chats)
    assert result.reverted is True
    assert outside.read_text(encoding="utf-8") == "OLD"
