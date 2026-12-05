"""editchain-a -- two edits to one file in one reply both land; line endings are the file's.

Plan: docs/PLANS/ide-product/2026-11-18-editchain-a-two-edits-to-one-file-both-land.md
Every test works in pytest's tmp_path; no network, no model call.
"""
from __future__ import annotations

import dataclasses
import json
import os
import uuid
from pathlib import Path

import pytest

from server.engine_rebuild import staging as staging_mod
from server.engine_rebuild.edit_log import get_default_edit_log
from server.engine_rebuild.session_read_tracker import SessionReadTracker
from server.engine_rebuild.staging import StagingArea, StagingCommitError
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools.file_edit import FileEditTool
from server.engine_rebuild.tools.file_write import FileWriteTool
from server.routes import shared_state as _shared_state
from server.routes.engine_rebuild_revert_core import revert_last


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _coupled_state(tmp_path: Path, monkeypatch):
    """Couple shared state to tmp_path so revert_last's coupling guard passes."""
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
    session = f"editchain-{uuid.uuid4().hex}"
    yield session
    get_default_edit_log().reset_session(session)


def _ctx(working_dir: Path, area, session_id: str = "editchain-ctx") -> ToolContext:
    import server.engine_rebuild.tool_base as _tb

    tracker = SessionReadTracker()
    original = _tb.get_default_tracker
    _tb.get_default_tracker = lambda: tracker
    try:
        return ToolContext(
            session_id=session_id,
            agent_id="agent-test",
            working_dir=str(working_dir),
            staging_area=area,
        )
    finally:
        _tb.get_default_tracker = original


def _mark_read(ctx: ToolContext, path: Path) -> None:
    ctx.recently_read_paths.add(str(path.absolute()))


def _summary(result) -> str:
    try:
        return json.loads(result.content)["summary"]
    except (ValueError, KeyError, TypeError):
        return result.content


def _rows(envelope: dict) -> set:
    return {(row["kind"], row["text"]) for row in envelope["diff"]["lines"]}


def _edit(ctx, path, old, new, **extra):
    params = {"path": str(path), "old_str": old, "new_str": new, **extra}
    return FileEditTool().execute(params, ctx)


# ---------------------------------------------------------------------------
# E1 -- the staged view
# ---------------------------------------------------------------------------


def test_two_edits_one_file_both_land(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "a.py"
    target.write_bytes(b"alpha = 1\nbeta = 2\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, area, sid)
    _mark_read(ctx, target)

    r1 = _edit(ctx, target, "alpha = 1", "alpha = 10")
    r2 = _edit(ctx, target, "beta = 2", "beta = 20")
    assert not r1.is_error and not r2.is_error
    area.commit()

    assert target.read_bytes() == b"alpha = 10\nbeta = 20\n"


def test_view_falls_back_to_disk(tmp_path: Path) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(b"on disk")
    area = StagingArea(tmp_path)
    assert area.view(target) == b"on disk"
    assert area.view(tmp_path / "missing.txt") is None


def test_view_shows_staged_state(tmp_path: Path) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(b"one two")
    area = StagingArea(tmp_path)
    area.stage_edit(target, "one", "ONE")
    assert area.view(target) == b"ONE two"
    assert target.read_bytes() == b"one two"


def test_view_is_per_area(tmp_path: Path) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(b"one")
    first = StagingArea(tmp_path)
    first.stage_edit(target, "one", "two")
    second = StagingArea(tmp_path)
    assert second.view(target) == b"one"


def test_view_huge_file_chain(tmp_path: Path) -> None:
    target = tmp_path / "big.txt"
    lines = [f"line {i}\n" for i in range(200_000)]
    target.write_text("".join(lines), encoding="utf-8", newline="")
    area = StagingArea(tmp_path)
    for i in range(0, 200_000, 20_000):
        area.stage_edit(target, f"line {i}\n", f"LINE {i}\n")
    area.commit()
    text = target.read_text(encoding="utf-8")
    assert text.count("LINE ") == 10
    assert len(text.splitlines()) == 200_000
    # After commit the area keeps no staged copies: the view is the disk again.
    target.write_bytes(b"changed later")
    assert area.view(target) == b"changed later"


def test_failed_stage_leaves_view(tmp_path: Path) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(b"keep me")
    area = StagingArea(tmp_path)
    with pytest.raises(ValueError):
        area.stage_edit(target, "absent", "x")
    assert area.view(target) == b"keep me"
    assert len(area) == 0
    area.stage_edit(target, "keep", "kept")
    area.commit()
    assert target.read_bytes() == b"kept me"


def test_old_str_from_previous_edit(tmp_path: Path) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(b"value = OLD\n")
    area = StagingArea(tmp_path)
    area.stage_edit(target, "OLD", "MIDDLE")
    area.stage_edit(target, "MIDDLE", "NEW")
    area.commit()
    assert target.read_bytes() == b"value = NEW\n"


def test_edit_after_staged_delete(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "gone.txt"
    target.write_bytes(b"text")
    area = StagingArea(tmp_path)
    area.stage_delete(target)
    assert area.view(target) is None
    ctx = _ctx(tmp_path, area, sid)
    _mark_read(ctx, target)
    result = _edit(ctx, target, "text", "more")
    assert result.is_error
    assert "deleted earlier in this reply" in _summary(result)


def test_write_then_edit_same_reply(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "new.py"
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, area, sid)
    w = FileWriteTool().execute({"path": str(target), "content": "x = 1\ny = 2\n"}, ctx)
    assert not w.is_error
    assert len(ctx.recently_read_paths) == 0
    # No file_read: the reply wrote the whole text itself.
    e = _edit(ctx, target, "y = 2", "y = 3")
    assert not e.is_error, _summary(e)
    assert len(ctx.recently_read_paths) == 0
    area.commit()
    assert target.read_bytes() == b"x = 1\ny = 3\n"
    # Read tracker stayed untouched: in the next reply (fresh StagingArea), an
    # unread edit on new.py is blocked until file_read runs.
    next_ctx = dataclasses.replace(ctx, staging_area=StagingArea(tmp_path))
    later = _edit(next_ctx, target, "y = 3", "y = 4")
    assert later.is_error
    assert "has not been read" in _summary(later)


def test_edit_gate_still_blocks_unread_file(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "unread.py"
    target.write_bytes(b"x = 1\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, area, sid)
    result = _edit(ctx, target, "x = 1", "x = 2")
    assert result.is_error
    assert "has not been read" in _summary(result)


def test_edit_diff_card_built_on_staged_view(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "a.py"
    target.write_bytes(b"alpha = 1\nbeta = 2\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, area, sid)
    _mark_read(ctx, target)
    _edit(ctx, target, "alpha = 1", "alpha = 10")
    second = json.loads(_edit(ctx, target, "beta = 2", "beta = 20").content)
    rows = _rows(second)
    assert ("context", "alpha = 10") in rows  # context comes from the staged state
    assert ("deletion", "beta = 2") in rows and ("addition", "beta = 20") in rows


def test_write_diff_card_built_on_staged_view(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"disk\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, area, sid)
    _mark_read(ctx, target)
    area.stage_edit(target, "disk", "staged")
    out = json.loads(FileWriteTool().execute({"path": str(target), "content": "final\n"}, ctx).content)
    rows = _rows(out)
    assert ("deletion", "staged") in rows and ("deletion", "disk") not in rows


# ---------------------------------------------------------------------------
# E2 -- commit and roll back a chain
# ---------------------------------------------------------------------------


def test_edit_delete_write_chain(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(b"original")
    area = StagingArea(tmp_path)
    area.set_session_context(sid)
    area.stage_edit(target, "original", "edited")
    area.stage_delete(target)
    area.stage_write(target, "rewritten")
    area.commit()
    assert target.read_bytes() == b"rewritten"

    for _ in range(3):
        result = revert_last(sid, str(target), str(tmp_path), str(tmp_path / "chats"))
        assert result.reverted, result.error
    assert target.read_bytes() == b"original"


def test_chain_rollback_restores_original(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(b"a b c")
    area = StagingArea(tmp_path)
    area.stage_edit(target, "a", "A")
    area.stage_edit(target, "b", "B")
    area.stage_edit(target, "c", "C")

    real_replace = os.replace
    calls = {"n": 0}

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError("disk said no")
        return real_replace(src, dst)

    monkeypatch.setattr(staging_mod.os, "replace", flaky_replace)
    with pytest.raises(StagingCommitError) as info:
        area.commit()
    monkeypatch.setattr(staging_mod.os, "replace", real_replace)
    assert info.value.rolled_back is True
    assert target.read_bytes() == b"a b c"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["f.txt"]


def test_shadow_snapshot_once_per_path(tmp_path: Path, monkeypatch) -> None:
    first = tmp_path / "one.txt"
    second = tmp_path / "two.txt"
    first.write_bytes(b"one original")
    second.write_bytes(b"two original")
    captured: list = []

    class _Store:
        def capture(self, session_id, ops):
            captured.extend(list(ops))

    monkeypatch.setattr(staging_mod, "_get_shadow_store", lambda: _Store())
    area = StagingArea(tmp_path)
    area.stage_edit(first, "one", "ONE")
    area.stage_edit(first, "original", "changed")
    area.stage_edit(second, "two", "TWO")
    area.commit()
    by_path = [(op.path.name, op.backup) for op in captured]
    assert by_path == [("one.txt", b"one original"), ("two.txt", b"two original")]


def test_two_files_two_chains(tmp_path: Path) -> None:
    first = tmp_path / "one.txt"
    second = tmp_path / "two.txt"
    first.write_bytes(b"1 2")
    second.write_bytes(b"3 4")
    area = StagingArea(tmp_path)
    area.stage_edit(first, "1", "one")
    area.stage_edit(second, "3", "three")
    area.stage_edit(first, "2", "two")
    area.stage_edit(second, "4", "four")
    area.commit()
    assert first.read_bytes() == b"one two"
    assert second.read_bytes() == b"three four"


# ---------------------------------------------------------------------------
# E3 -- the undo chain
# ---------------------------------------------------------------------------


def test_undo_chain_newest_first(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(b"x = 1\ny = 1\n")
    area = StagingArea(tmp_path)
    area.set_session_context(sid)
    area.stage_edit(target, "x = 1", "x = 2")
    area.stage_edit(target, "y = 1", "y = 2")
    area.commit()

    first = revert_last(sid, str(target), str(tmp_path), str(tmp_path / "chats"))
    assert first.reverted, first.error
    assert target.read_bytes() == b"x = 2\ny = 1\n"
    second = revert_last(sid, str(target), str(tmp_path), str(tmp_path / "chats"))
    assert second.reverted, second.error
    assert target.read_bytes() == b"x = 1\ny = 1\n"


def test_undo_older_first_says_later_first(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(b"v1")
    older = StagingArea(tmp_path)
    older.set_session_context(sid)
    older.stage_edit(target, "v1", "v2")
    older.commit()
    later_sid = f"{sid}-later"
    try:
        later = StagingArea(tmp_path)
        later.set_session_context(later_sid)
        later.stage_edit(target, "v2", "v3")
        later.commit()

        refused = revert_last(sid, str(target), str(tmp_path), str(tmp_path / "chats"))
        assert refused.reverted is False
        assert refused.kind == "hash_mismatch"
        assert "undo the later change first" in (refused.error or "")
        assert target.read_bytes() == b"v3"

        assert revert_last(later_sid, str(target), str(tmp_path), str(tmp_path / "chats")).reverted
        assert revert_last(sid, str(target), str(tmp_path), str(tmp_path / "chats")).reverted
        assert target.read_bytes() == b"v1"
    finally:
        get_default_edit_log().reset_session(later_sid)


def test_outside_change_still_says_modified_externally(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "f.txt"
    target.write_bytes(b"v1")
    area = StagingArea(tmp_path)
    area.set_session_context(sid)
    area.stage_edit(target, "v1", "v2")
    area.commit()
    target.write_bytes(b"typed by the person")
    refused = revert_last(sid, str(target), str(tmp_path), str(tmp_path / "chats"))
    assert refused.reverted is False
    assert "modified externally" in (refused.error or "")


# ---------------------------------------------------------------------------
# E4 -- line endings are the file's
# ---------------------------------------------------------------------------


def test_crlf_multiline_edit_matches(tmp_path: Path) -> None:
    target = tmp_path / "win.txt"
    target.write_bytes(b"one\r\ntwo\r\nthree\r\n")
    area = StagingArea(tmp_path)
    area.stage_edit(target, "one\ntwo", "ONE\nTWO\nextra")
    area.commit()
    assert target.read_bytes() == b"ONE\r\nTWO\r\nextra\r\nthree\r\n"


def test_no_line_break_file_matches_raw(tmp_path: Path) -> None:
    target = tmp_path / "flat.txt"
    target.write_bytes(b"single line")
    area = StagingArea(tmp_path)
    area.stage_edit(target, "single", "one\nmore")
    area.commit()
    assert target.read_bytes() == b"one\nmore line"


def test_mixed_endings_raw_only(tmp_path: Path) -> None:
    target = tmp_path / "mixed.txt"
    target.write_bytes(b"one\r\ntwo\nthree\r\n")
    area = StagingArea(tmp_path)
    with pytest.raises(ValueError) as info:
        area.stage_edit(target, "one\ntwo", "x")
    assert "mixes line endings" in str(info.value)
    with pytest.raises(ValueError) as cr_miss:
        area.stage_edit(target, "absent\rline", "x")
    assert "mixes line endings" in str(cr_miss.value)
    with pytest.raises(ValueError) as single_miss:
        area.stage_edit(target, "absent", "x")
    assert str(single_miss.value) == "old_str not found"
    area.stage_edit(target, "one\r\ntwo", "x")
    area.commit()
    assert target.read_bytes() == b"x\nthree\r\n"

    # Lone CR is also mixed-class: raw match only, multi-line LF says mixes line endings.
    lone_cr = tmp_path / "lone_cr.txt"
    lone_cr.write_bytes(b"one\rtwo\rthree\r")
    area_cr = StagingArea(tmp_path)
    with pytest.raises(ValueError) as cr_info:
        area_cr.stage_edit(lone_cr, "one\ntwo", "x")
    assert "mixes line endings" in str(cr_info.value)
    area_cr.stage_edit(lone_cr, "one\rtwo", "x")
    area_cr.commit()
    assert lone_cr.read_bytes() == b"x\rthree\r"


def test_crlf_write_stays_crlf(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "win.txt"
    target.write_bytes(b"old\r\ntext\r\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, area, sid)
    _mark_read(ctx, target)
    result = FileWriteTool().execute({"path": str(target), "content": "new\nbody\n"}, ctx)
    assert not result.is_error
    area.commit()
    assert target.read_bytes() == b"new\r\nbody\r\n"


def test_lf_write_over_lf_unchanged(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "unix.txt"
    target.write_bytes(b"old\ntext\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, area, sid)
    _mark_read(ctx, target)
    FileWriteTool().execute({"path": str(target), "content": "new\nbody\n"}, ctx)
    area.commit()
    assert target.read_bytes() == b"new\nbody\n"


def test_plain_stage_write_is_byte_exact(tmp_path: Path) -> None:
    """The undo restore path stages exact bytes: no line-ending translation."""
    target = tmp_path / "win.txt"
    target.write_bytes(b"old\r\ntext\r\n")
    area = StagingArea(tmp_path)
    area.stage_write(target, "lf\nonly\n")
    area.commit()
    assert target.read_bytes() == b"lf\nonly\n"


def test_bom_kept(tmp_path: Path, sid: str) -> None:
    bom = b"\xef\xbb\xbf"
    edited = tmp_path / "edit.txt"
    edited.write_bytes(bom + b"name = 1\r\n")
    written = tmp_path / "write.txt"
    written.write_bytes(bom + b"old\r\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, area, sid)
    _mark_read(ctx, edited)
    _mark_read(ctx, written)
    assert not _edit(ctx, edited, "name = 1", "name = 2").is_error
    assert not FileWriteTool().execute({"path": str(written), "content": "new\n"}, ctx).is_error
    area.commit()
    assert edited.read_bytes() == bom + b"name = 2\r\n"
    assert written.read_bytes() == bom + b"new\r\n"


def test_binary_refused(tmp_path: Path) -> None:
    target = tmp_path / "blob.bin"
    target.write_bytes(b"\xff\xfe\x00bad")
    area = StagingArea(tmp_path)
    with pytest.raises(ValueError) as info:
        area.stage_edit(target, "bad", "good")
    assert "not valid UTF-8" in str(info.value)


# ---------------------------------------------------------------------------
# E5 -- one notion of "the same text" for undo
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [b"a\r\nb\r\n", b"a\nb\n", b"a\rb\r", b"a\r\nb\nc\rd", b"", b"\xef\xbb\xbfx\r\n", b"\r\r\n\n"],
)
def test_newline_view_equals_read_text(tmp_path: Path, raw: bytes) -> None:
    from server.engine_rebuild.edit_log import newline_view

    target = tmp_path / "n.txt"
    target.write_bytes(raw)
    assert newline_view(raw.decode("utf-8")) == target.read_text(encoding="utf-8")


def test_crlf_undo_is_byte_identical(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "win.txt"
    original = b"one\r\ntwo\r\n"
    target.write_bytes(original)
    area = StagingArea(tmp_path)
    area.set_session_context(sid)
    area.stage_edit(target, "one\ntwo", "uno\ndos")
    area.commit()
    assert target.read_bytes() == b"uno\r\ndos\r\n"
    result = revert_last(sid, str(target), str(tmp_path), str(tmp_path / "chats"))
    assert result.reverted, result.error
    assert target.read_bytes() == original


def test_undo_after_line_ending_flip(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "win.txt"
    original = b"one\r\ntwo\r\n"
    target.write_bytes(original)
    area = StagingArea(tmp_path)
    area.set_session_context(sid)
    area.stage_edit(target, "two", "2")
    area.commit()
    # An editor re-saves the file with LF endings: not a content change.
    target.write_bytes(target.read_bytes().replace(b"\r\n", b"\n"))
    result = revert_last(sid, str(target), str(tmp_path), str(tmp_path / "chats"))
    assert result.reverted, result.error
    assert target.read_bytes() == original


# ---------------------------------------------------------------------------
# E6 -- replace_all
# ---------------------------------------------------------------------------


def test_replace_all_replaces_every_match(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "r.py"
    target.write_bytes(b"foo()\nbar(foo)\nfoo = 1\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, area, sid)
    _mark_read(ctx, target)
    result = _edit(ctx, target, "foo", "baz", replace_all=True)
    assert not result.is_error, _summary(result)
    assert "3 occurrences" in _summary(result)
    area.commit()
    assert target.read_bytes() == b"baz()\nbar(baz)\nbaz = 1\n"


def test_replace_all_default_false(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "r.py"
    target.write_bytes(b"foo\nfoo\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, area, sid)
    _mark_read(ctx, target)
    result = _edit(ctx, target, "foo", "baz")
    assert result.is_error
    assert len(area) == 0
    assert target.read_bytes() == b"foo\nfoo\n"


def test_replace_all_zero_is_error(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "r.py"
    target.write_bytes(b"foo\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, area, sid)
    _mark_read(ctx, target)
    result = _edit(ctx, target, "nothing", "x", replace_all=True)
    assert result.is_error
    assert "not found" in _summary(result)


def test_replace_all_must_be_boolean(tmp_path: Path) -> None:
    tool = FileEditTool()
    assert tool.input_schema()["properties"]["replace_all"]["type"] == "boolean"
    ctx = _ctx(tmp_path, None)
    bad = tool.validate({"path": "a", "old_str": "x", "new_str": "y", "replace_all": "yes"}, ctx)
    assert bad.result is False
    good = tool.validate({"path": "a", "old_str": "x", "new_str": "y", "replace_all": True}, ctx)
    assert good.result is True


def test_description_names_replace_all() -> None:
    assert "replace_all" in FileEditTool().description()


def test_file_read_names_no_other_tool() -> None:
    # staticgate S4: file_read is on in chat and heartbeat, where file_edit is off, so its
    # description says what to do with the line numbers without naming another tool.
    # The rule for every tool and every mode is tests/test_prompttruth.py's description scan;
    # this pins file_read's own sentence, file_edit's parameters included.
    from server.engine_rebuild.tools.file_read import FileReadTool

    text = FileReadTool().description()
    assert "not part of the file -- leave them out when you quote the file to change it" in text
    for word in ("file_edit", "old_str", "new_str", "file_write"):
        assert word not in text, word


def test_ambiguous_error_names_lines(tmp_path: Path) -> None:
    target = tmp_path / "amb.txt"
    body = ["x"] * 50
    for line in (4, 19, 40):
        body[line - 1] = "hit"
    target.write_bytes(("\n".join(body) + "\n").encode("utf-8"))
    area = StagingArea(tmp_path)
    with pytest.raises(ValueError) as info:
        area.stage_edit(target, "hit", "miss")
    message = str(info.value)
    assert "found 3 matches, at lines 4, 19, 40" in message
    assert "replace_all" in message


def test_ambiguous_error_lists_first_five_lines(tmp_path: Path) -> None:
    target = tmp_path / "amb.txt"
    target.write_bytes(b"hit\r\n" * 7)
    area = StagingArea(tmp_path)
    with pytest.raises(ValueError) as info:
        area.stage_edit(target, "hit", "miss")
    assert "found 7 matches, at lines 1, 2, 3, 4, 5 and more" in str(info.value)


# ---------------------------------------------------------------------------
# Fix round 1 (X1-X7, from spec review)
# ---------------------------------------------------------------------------


def test_bom_kept_on_line1_edit_from_file_read(tmp_path: Path, sid: str) -> None:
    from server.engine_rebuild.tools.file_read import FileReadTool

    bom = b"\xef\xbb\xbf"
    target = tmp_path / "bom_line1.py"
    target.write_bytes(bom + b"x = 1\r\ny = 2\r\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, area, sid)
    read_res = FileReadTool().execute({"path": str(target)}, ctx)
    assert not read_res.is_error
    assert read_res.content.splitlines()[0].endswith("(UTF-8 with BOM).")

    # readfresh F4/F5: the header names the BOM and line 1 is shown without U+FEFF;
    # the model copies line 1 as shown (after its number) and omits \ufeff in new_str.
    e1 = _edit(ctx, target, read_res.content.splitlines()[1].split("\t", 1)[1], "x = 10")
    assert not e1.is_error, _summary(e1)
    assert area.view(target) == bom + b"x = 10\r\ny = 2\r\n"
    # Neighbour: when new_str already starts with \ufeff, do not double the BOM.
    e2 = _edit(ctx, target, "\ufeffx = 10", "\ufeffx = 100")
    assert not e2.is_error, _summary(e2)
    area.commit()
    assert target.read_bytes() == bom + b"x = 100\r\ny = 2\r\n"


def test_undo_older_first_after_restart_says_later_first(tmp_path: Path, sid: str) -> None:
    from server.engine_rebuild.edit_log import FileEditRecord, compute_content_hash

    log = get_default_edit_log()
    store_dir = tmp_path / "edits_store"
    later_sid = f"{sid}-later"
    tie_sid = f"{sid}-tie"
    log.set_storage_dir(store_dir)
    try:
        target = tmp_path / "f.txt"
        target.write_bytes(b"v1")
        older = StagingArea(tmp_path)
        older.set_session_context(sid)
        older.stage_edit(target, "v1", "v2")
        older.commit()

        later = StagingArea(tmp_path)
        later.set_session_context(later_sid)
        later.stage_edit(target, "v2", "v3")
        later.commit()

        # Simulate process restart: clear in-memory maps while session JSONs stay on disk.
        log._records.clear()
        log._loaded_sessions.clear()

        refused = revert_last(sid, str(target), str(tmp_path), str(tmp_path / "chats"))
        assert refused.reverted is False
        assert refused.kind == "hash_mismatch"
        assert "undo the later change first" in (refused.error or "")
        assert target.read_bytes() == b"v3"

        # Same-session list-index tie-breaker when two records share identical timestamp_iso.
        tied_ts = "2026-11-18T12:00:00+00:00"
        r1 = FileEditRecord(
            edit_id=uuid.uuid4().hex,
            session_id=tie_sid,
            timestamp_iso=tied_ts,
            path="tied.txt",
            path_portable=True,
            operation="edit",
            pre_content="a",
            pre_content_hash=compute_content_hash("a"),
            post_content_hash=compute_content_hash("b"),
            is_create=False,
        )
        r2 = FileEditRecord(
            edit_id=uuid.uuid4().hex,
            session_id=tie_sid,
            timestamp_iso=tied_ts,
            path="tied.txt",
            path_portable=True,
            operation="edit",
            pre_content="b",
            pre_content_hash=compute_content_hash("b"),
            post_content_hash=compute_content_hash("c"),
            is_create=False,
        )
        log.record(r1)
        log.record(r2)
        r_other_path = FileEditRecord(
            edit_id=uuid.uuid4().hex,
            session_id=tie_sid,
            timestamp_iso=tied_ts,
            path="other.txt",
            path_portable=True,
            operation="edit",
            pre_content="x",
            pre_content_hash=compute_content_hash("x"),
            post_content_hash=compute_content_hash("d"),
            is_create=False,
        )
        log.record(r_other_path)
        assert log.later_change_matches(r1, r2.post_content_hash) is True
        assert log.later_change_matches(r2, r1.post_content_hash) is False
        assert log.later_change_matches(r1, r_other_path.post_content_hash) is False
        assert log.later_change_matches(r1, compute_content_hash("outside")) is False
    finally:
        log.reset_session(later_sid)
        log.reset_session(tie_sid)
        log.reset_session(sid)
        log.set_storage_dir(None)


def test_bom_write_diff_card_no_phantom_line1_change(tmp_path: Path, sid: str) -> None:
    bom = b"\xef\xbb\xbf"
    target = tmp_path / "bom_write.py"
    target.write_bytes(bom + b"alpha = 1\r\nbeta = 2\r\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, area, sid)
    _mark_read(ctx, target)

    # Identical logical text without \ufeff produces zero diff lines.
    noop = json.loads(
        FileWriteTool().execute({"path": str(target), "content": "alpha = 1\nbeta = 2\n"}, ctx).content
    )
    assert noop["diff"]["lines"] == []

    # Changing line 2 only marks line 2 as deleted/added; line 1 is context only.
    changed = json.loads(
        FileWriteTool().execute({"path": str(target), "content": "alpha = 1\nbeta = 20\n"}, ctx).content
    )
    rows = _rows(changed)
    assert ("deletion", "beta = 2") in rows
    assert ("addition", "beta = 20") in rows
    assert not any(kind in ("deletion", "addition") and "alpha = 1" in text for kind, text in rows)

    # Neighbour: content already starting with \ufeff does not double the BOM.
    explicit_bom = json.loads(
        FileWriteTool().execute({"path": str(target), "content": "\ufeffalpha = 1\nbeta = 20\n"}, ctx).content
    )
    assert explicit_bom["diff"]["lines"] == []
    area.commit()
    assert target.read_bytes() == bom + b"alpha = 1\r\nbeta = 20\r\n"


def test_ambiguous_error_counts_lone_cr_lines(tmp_path: Path) -> None:
    lone_cr = tmp_path / "mac.txt"
    lone_cr.write_bytes(b"first\rhit\rthird\rhit\r")
    area = StagingArea(tmp_path)
    with pytest.raises(ValueError) as info:
        area.stage_edit(lone_cr, "hit", "miss")
    assert "found 2 matches, at lines 2, 4" in str(info.value)

    mixed = tmp_path / "mixed_cr.txt"
    mixed.write_bytes(b"first\rsecond\r\nhit\nhit\n")
    with pytest.raises(ValueError) as minfo:
        area.stage_edit(mixed, "hit", "miss")
    assert "found 2 matches, at lines 3, 4" in str(minfo.value)


def test_tutorial_scope_no_stale_chained_revert_claim() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    tutorial = (repo_root / "skills" / "hyperrelay-tutorial" / "SKILL-rebuild.md").read_text(encoding="utf-8")
    start = tutorial.index("### Reverting the Last File Edit")
    end = tutorial.index("### What's Coming", start)
    section = tutorial[start:end]
    assert "reverts walk them back newest first" in section
    assert "Chaining multiple consecutive reverts" not in section
    assert "browsing a file's complete" in section


def test_dotdot_relative_path_shares_staged_view_and_write_gate(tmp_path: Path, sid: str, monkeypatch) -> None:
    (tmp_path / "sub").mkdir()
    target = tmp_path / "a.py"
    target.write_bytes(b"alpha = 1\nbeta = 2\n")

    captured: list = []

    class _Store:
        def capture(self, session_id, ops):
            captured.extend(list(ops))

    monkeypatch.setattr(staging_mod, "_get_shadow_store", lambda: _Store())
    area = StagingArea(tmp_path)
    area.stage_edit("sub/../a.py", "alpha = 1", "alpha = 10")
    area.stage_edit("a.py", "beta = 2", "beta = 20")
    assert area.view("sub/../a.py") == b"alpha = 10\nbeta = 20\n"
    area.commit()
    assert target.read_bytes() == b"alpha = 10\nbeta = 20\n"
    assert [(op.path.name, op.backup) for op in captured] == [("a.py", b"alpha = 1\nbeta = 2\n")]

    # Write via sub/../new.py then edit via new.py in one reply passes _wrote_here.
    area2 = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, area2, sid)
    w = FileWriteTool().execute({"path": "sub/../new.py", "content": "x = 1\ny = 2\n"}, ctx)
    assert not w.is_error
    e = _edit(ctx, "new.py", "y = 2", "y = 3")
    assert not e.is_error, _summary(e)
    area2.commit()
    assert (tmp_path / "new.py").read_bytes() == b"x = 1\ny = 3\n"
