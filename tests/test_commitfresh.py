"""commitfresh -- a save made while the AI is replying is never overwritten.

Plan: docs/PLANS/ide-product/2026-11-19-commitfresh-a-save-during-the-reply-is-never-overwritten.md

The commit compares each file with the bytes its first staged change was made
from (C1); a file that differs is left alone with all its changes and the rest
land (C2); the AI and the person are told in plain words and the AI's next
change to that file needs a read (C3); a dropped file leaves no card record and
no shadow snapshot (C4).
"""
from __future__ import annotations

import os
import tracemalloc
import uuid
from pathlib import Path

import pytest

from server.engine_rebuild import session_read_tracker as srt
from server.engine_rebuild import staging as staging_mod
from server.engine_rebuild import staging_base_check
from server.engine_rebuild.edit_log import get_default_edit_log
from server.engine_rebuild.staging import StagingArea
from server.engine_rebuild.staging_flush import flush_staged
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools.file_edit import FileEditTool
from server.engine_rebuild.tools.file_read import FileReadTool
from server.routes import shared_state as _shared_state
from server.routes.stream_parts import error_answer

TOLD = "was changed while I was working (you saved it) -- I did not write my change; read it again first"


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch):
    """Couple shared state to tmp_path and keep the shadow store off disk."""
    puid = os.path.basename(os.path.normpath(str(tmp_path)))
    monkeypatch.setattr(_shared_state.state, "project_uuid", puid, raising=False)
    monkeypatch.setattr(_shared_state.state, "active_project_root", str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "get_active_project_root", lambda: str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "chats_dir", os.path.join(str(tmp_path), "chats"), raising=False)
    monkeypatch.setattr(staging_mod, "_shadow_store", None)
    monkeypatch.setattr(staging_mod, "_get_shadow_store", lambda: None)
    yield


@pytest.fixture
def sid():
    session = f"commitfresh-{uuid.uuid4().hex}"
    yield session
    get_default_edit_log().reset_session(session)
    srt.get_default_tracker().reset_session(session)


def _save(path: Path, data: bytes) -> None:
    """The person's own editor saves *path* (a new time, as an editor would)."""
    path.write_bytes(data)
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 7_000_000))


def _leftovers(folder: Path) -> list[str]:
    return [p.name for p in folder.iterdir() if p.name.endswith(".staged")]


# ---------------------------------------------------------------------------
# C1 / C2: the commit checks each file against its base
# ---------------------------------------------------------------------------

def test_a_save_during_the_reply_is_kept(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"one\n")
    area = StagingArea(tmp_path)
    area.stage_edit(target, "one", "AI")
    _save(target, b"person\n")
    assert area.commit() == []
    assert target.read_bytes() == b"person\n"
    assert area.dropped_paths == (target,)
    assert area.is_sealed()
    assert _leftovers(tmp_path) == []


def test_a_save_with_the_same_bytes_commits(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"one\r\n")
    area = StagingArea(tmp_path)
    area.stage_edit(target, "one", "two")
    _save(target, b"one\r\n")  # a formatter on save that changed nothing
    assert area.commit() == [target]
    assert target.read_bytes() == b"two\r\n"
    assert area.dropped_paths == ()


def test_a_line_ending_only_save_is_a_change(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"one\n")
    area = StagingArea(tmp_path)
    area.stage_edit(target, "one", "two")
    _save(target, b"one\r\n")
    area.commit()
    assert target.read_bytes() == b"one\r\n"


def test_a_file_deleted_during_the_reply_is_left_alone(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"one\n")
    area = StagingArea(tmp_path)
    area.stage_edit(target, "one", "two")
    target.unlink()
    assert area.commit() == []
    assert not target.exists()  # never re-created
    assert area.dropped_paths == (target,)


def test_a_delete_of_a_saved_file_is_left_alone(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"one\n")
    area = StagingArea(tmp_path)
    area.stage_delete(target)
    _save(target, b"person\n")
    area.commit()
    assert target.read_bytes() == b"person\n"


def test_an_emptied_file_is_left_alone(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"one\n")
    area = StagingArea(tmp_path)
    area.stage_write(target, "two\n")
    _save(target, b"")
    area.commit()
    assert target.read_bytes() == b""
    assert area.dropped_paths == (target,)


def test_an_empty_base_still_matches(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"")
    area = StagingArea(tmp_path)
    area.stage_write(target, "two\n")
    assert area.commit() == [target]
    assert target.read_bytes() == b"two\n"


def test_a_file_both_created_is_left_alone(tmp_path: Path) -> None:
    target = tmp_path / "new.txt"
    area = StagingArea(tmp_path)
    area.stage_write(target, "AI\n")
    _save(target, b"person\n")
    area.commit()
    assert target.read_bytes() == b"person\n"
    assert area.dropped_paths == (target,)


def test_a_new_file_nobody_made_lands(tmp_path: Path) -> None:
    target = tmp_path / "sub" / "new.txt"
    area = StagingArea(tmp_path)
    area.stage_write(target, "AI\n")
    assert area.commit() == [target]
    assert target.read_bytes() == b"AI\n"


def test_a_folder_where_the_file_was_is_left_alone(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"one\n")
    area = StagingArea(tmp_path)
    area.stage_edit(target, "one", "two")
    target.unlink()
    target.mkdir()
    area.commit()
    assert target.is_dir()
    assert area.dropped_paths == (target,)


def test_chained_edits_drop_together(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"one two\n")
    area = StagingArea(tmp_path)
    area.stage_edit(target, "one", "ONE")
    area.stage_edit(target, "two", "TWO")  # built on the first, not on disk
    _save(target, b"person\n")
    area.commit()
    assert target.read_bytes() == b"person\n"
    assert area.dropped_paths == (target,)
    assert _leftovers(tmp_path) == []


def test_chained_edits_land_together(tmp_path: Path) -> None:
    """The second op's backup is the staged state, never disk: no false drop."""
    target = tmp_path / "a.txt"
    target.write_bytes(b"one two\n")
    area = StagingArea(tmp_path)
    area.stage_edit(target, "one", "ONE")
    area.stage_edit(target, "two", "TWO")
    area.commit()
    assert target.read_bytes() == b"ONE TWO\n"
    assert area.dropped_paths == ()


def test_the_other_files_land(tmp_path: Path) -> None:
    first, second, third = (tmp_path / n for n in ("one.txt", "two.txt", "three.txt"))
    for p in (first, second, third):
        p.write_bytes(b"x\n")
    area = StagingArea(tmp_path)
    for p in (first, second, third):
        area.stage_edit(p, "x", "y")
    _save(second, b"person\n")
    assert area.commit() == [first, third]
    assert first.read_bytes() == b"y\n" and third.read_bytes() == b"y\n"
    assert second.read_bytes() == b"person\n"
    assert area.dropped_paths == (second,)
    assert _leftovers(tmp_path) == []


def test_a_huge_file_is_compared_once(tmp_path: Path) -> None:
    target = tmp_path / "big.bin"
    data = b"0123456789abcdef" * (50 * 1024 * 1024 // 16)
    target.write_bytes(data)
    area = StagingArea(tmp_path)
    area.stage_write(target, b"small")
    ops = list(area._ops)
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        dropped = staging_base_check.changed_paths(ops)
        _now, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert dropped == []
    assert peak < 8 * 1024 * 1024  # streamed: never a second 50 MB copy
    # One changed byte in the middle is found.
    with open(target, "r+b") as fh:
        fh.seek(len(data) // 2)
        fh.write(b"Z")
    assert staging_base_check.changed_paths(ops) == [target]


def test_a_mid_reply_flush_point_gets_the_same_check(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"one\n")
    ctx = ToolContext(session_id=sid, agent_id="agent", working_dir=str(tmp_path),
                      staging_area=StagingArea(tmp_path))
    ctx.staging_area.stage_edit(target, "one", "two")
    _save(target, b"person\n")
    _next_ctx, err = flush_staged(ctx)
    assert err is not None
    assert target.read_bytes() == b"person\n"


# ---------------------------------------------------------------------------
# C3: the person and the AI are told; the next change needs a read
# ---------------------------------------------------------------------------

def _tool_ctx(tmp_path: Path, sid: str) -> ToolContext:
    return ToolContext(session_id=sid, agent_id="agent", working_dir=str(tmp_path),
                       staging_area=StagingArea(tmp_path))


def _read(ctx: ToolContext, path: Path):
    return FileReadTool().execute({"path": str(path)}, ctx)


def _edit(ctx: ToolContext, path: Path, old: str, new: str):
    return FileEditTool().execute({"path": str(path), "old_str": old, "new_str": new}, ctx)


def test_the_ai_and_the_person_are_told(tmp_path: Path, sid: str) -> None:
    kept = tmp_path / "kept.txt"
    target = tmp_path / "src" / "a.txt"
    target.parent.mkdir()
    kept.write_bytes(b"x\n")
    target.write_bytes(b"one\n")
    ctx = _tool_ctx(tmp_path, sid)
    for p in (kept, target):
        assert not _read(ctx, p).is_error
    assert not _edit(ctx, kept, "x", "y").is_error
    assert not _edit(ctx, target, "one", "two").is_error
    _save(target, b"person\n")
    _next, err = flush_staged(ctx)
    assert err is not None and err.code == "staging_commit_failed" and err.retriable is False
    name = os.path.join("src", "a.txt")
    assert err.message == f"{name} {TOLD}.\nMy other file changes were written."
    assert "kept.txt" not in err.message
    # The AI: the words land in the result of the call the turn ended on.
    assert f"{name} {TOLD}." in error_answer(err)
    # The person: the notice row shows the same words.
    from server.routes.engine_rebuild_stream import _classify_error_payload
    payload = _classify_error_payload(err)
    assert payload["message"] == err.message and payload["code"] == "CLIENT_ERROR"
    assert kept.read_bytes() == b"y\n" and target.read_bytes() == b"person\n"


def test_a_deleted_file_is_named_as_deleted(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"one\n")
    ctx = _tool_ctx(tmp_path, sid)
    _read(ctx, target)
    _edit(ctx, target, "one", "two")
    target.unlink()
    _next, err = flush_staged(ctx)
    assert err is not None
    assert err.message == ("a.txt was deleted while I was working (you removed it) -- "
                           "I did not write my change; read it again first.")


def test_several_dropped_files_are_each_named(tmp_path: Path, sid: str) -> None:
    first, second = tmp_path / "one.txt", tmp_path / "two.txt"
    for p in (first, second):
        p.write_bytes(b"x\n")
    ctx = _tool_ctx(tmp_path, sid)
    for p in (first, second):
        _read(ctx, p)
        _edit(ctx, p, "x", "y")
        _save(p, b"person\n")
    _next, err = flush_staged(ctx)
    assert err is not None
    assert err.message.splitlines() == [f"one.txt {TOLD}.", f"two.txt {TOLD}."]


def test_a_file_outside_the_folder_is_named_in_full(tmp_path: Path, sid: str) -> None:
    work = tmp_path / "work"
    work.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"one\n")
    area = StagingArea(work)
    area.stage_edit(outside, "one", "two")
    _save(outside, b"person\n")
    ctx = ToolContext(session_id=sid, agent_id="agent", working_dir=str(work), staging_area=area)
    _next, err = flush_staged(ctx)
    assert err is not None and err.message == f"{outside} {TOLD}."


def test_a_dropped_file_needs_a_read(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"one\n")
    ctx = _tool_ctx(tmp_path, sid)
    _read(ctx, target)
    assert not _edit(ctx, target, "one", "two").is_error
    # The person saves exactly what the AI meant to write: still not the
    # AI's write, so the AI's next change needs a read first.
    _save(target, b"two\n")
    _same, err = flush_staged(ctx)
    assert err is not None
    later = _tool_ctx(tmp_path, sid)  # the turn ended; the next one is fresh
    res = _edit(later, target, "two", "three")
    assert res.is_error and "read it again" in res.content
    assert target.read_bytes() == b"two\n"
    # After a read, the change goes through.
    _read(later, target)
    assert not _edit(later, target, "two", "three").is_error


def test_no_drop_says_nothing(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"one\n")
    ctx = _tool_ctx(tmp_path, sid)
    _read(ctx, target)
    _edit(ctx, target, "one", "two")
    next_ctx, err = flush_staged(ctx)
    assert err is None and next_ctx.staging_area is not ctx.staging_area
    assert target.read_bytes() == b"two\n"


# ---------------------------------------------------------------------------
# C4: revert and records stay true
# ---------------------------------------------------------------------------

def test_a_dropped_file_has_no_card_record(tmp_path: Path, sid: str, monkeypatch) -> None:
    captured: list = []

    class _Store:
        def capture(self, session_id, ops):
            captured.extend(list(ops))

    monkeypatch.setattr(staging_mod, "_get_shadow_store", lambda: _Store())
    landed, dropped = tmp_path / "landed.txt", tmp_path / "dropped.txt"
    landed.write_bytes(b"x\n")
    dropped.write_bytes(b"x\n")
    area = StagingArea(tmp_path)
    area.set_session_context(sid)
    area.stage_edit(landed, "x", "y")
    area.stage_edit(dropped, "x", "y")
    _save(dropped, b"person\n")
    area.commit()
    records = get_default_edit_log().all_records_for_session(sid)
    names = [Path(r.path).name for r in records]
    assert names == ["landed.txt"]
    assert [op.path.name for op in captured] == ["landed.txt"]


def test_an_all_dropped_commit_writes_no_snapshot(tmp_path: Path, sid: str, monkeypatch) -> None:
    calls: list = []

    class _Store:
        def capture(self, session_id, ops):
            calls.append(list(ops))

    monkeypatch.setattr(staging_mod, "_get_shadow_store", lambda: _Store())
    target = tmp_path / "a.txt"
    target.write_bytes(b"x\n")
    area = StagingArea(tmp_path)
    area.set_session_context(sid)
    area.stage_edit(target, "x", "y")
    _save(target, b"person\n")
    area.commit()
    assert calls == []
    assert get_default_edit_log().all_records_for_session(sid) == []
