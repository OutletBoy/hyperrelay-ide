"""readfresh -- a file changed since the AI read it is read again before it is changed.

Plan: docs/PLANS/ide-product/2026-11-19-readfresh-a-file-changed-since-it-was-read-is-read-again.md
One test per Inputs-table cell (names match the table), then the edge-case hunt.
Every test runs in its own temp folder and its own session id.
"""
from __future__ import annotations

import json
import os
import sys
import tracemalloc
import uuid
from pathlib import Path

import pytest

from server.engine_rebuild import session_read_tracker as srt
from server.engine_rebuild.chat_gc import gc_deleted_chat
from server.engine_rebuild.edit_log import EditLog
from server.engine_rebuild.staging import StagingArea
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools import file_read as file_read_mod
from server.engine_rebuild.tools.file_delete import FileDeleteTool
from server.engine_rebuild.tools.file_edit import FileEditTool
from server.engine_rebuild.tools.file_read import DEFAULT_LIMIT, FileReadTool
from server.engine_rebuild.tools.file_write import FileWriteTool

CHANGED_WORDS = "changed since you read it -- read it again before changing it"
UTF16_BOM = b"\xff\xfe"


@pytest.fixture
def sid() -> str:
    session = f"readfresh-{uuid.uuid4().hex}"
    yield session
    srt.get_default_tracker().reset_session(session)


def _ctx(tmp: Path, sid: str, area: StagingArea | None = None) -> ToolContext:
    return ToolContext(
        session_id=sid, agent_id="agent", working_dir=str(tmp),
        staging_area=area if area is not None else StagingArea(tmp),
    )


def _read(ctx: ToolContext, path, **window):
    return FileReadTool().execute({"path": str(path), **window}, ctx)


def _write(ctx: ToolContext, path, content: str):
    return FileWriteTool().execute({"path": str(path), "content": content}, ctx)


def _edit(ctx: ToolContext, path, old: str, new: str):
    return FileEditTool().execute({"path": str(path), "old_str": old, "new_str": new}, ctx)


def _delete(ctx: ToolContext, path):
    return FileDeleteTool().execute({"path": str(path)}, ctx)


def _summary(result) -> str:
    try:
        return json.loads(result.content)["summary"]
    except (ValueError, KeyError, TypeError):
        return result.content


def _outside_edit(path: Path, data: bytes) -> None:
    """The person's own editor (or a second device) saves *path*."""
    path.write_bytes(data)
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 7_000_000))


# ---------------------------------------------------------------------------
# Row 1: a change to a file the AI read (F1, F2)
# ---------------------------------------------------------------------------

def test_a_write_without_a_read_is_refused(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(("one\n").encode("utf-8"))
    ctx = _ctx(tmp_path, sid)
    res = _write(ctx, target, "two\n")
    assert res.is_error and "has not been read in this session" in _summary(res)
    # A new file nobody read is not refused.
    assert not _write(ctx, tmp_path / "new.txt", "fresh\n").is_error


def test_a_file_deleted_after_the_read_says_so(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "gone.txt"
    target.write_bytes(("here\n").encode("utf-8"))
    ctx = _ctx(tmp_path, sid)
    assert not _read(ctx, target).is_error
    target.unlink()
    for res in (_edit(ctx, target, "here", "there"), _write(ctx, target, "back\n")):
        assert res.is_error
        assert "was deleted since you read it" in _summary(res)
    # Read it again: "file not found", and now writing it is a plain create.
    again = _read(ctx, target)
    assert again.is_error and "file not found" in again.content
    assert not _write(ctx, target, "back\n").is_error


def test_an_empty_file_round_trips(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "empty.txt"
    target.write_bytes(b"")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    res = _read(ctx, target)
    assert not res.is_error and "empty file (0 lines, UTF-8)" in res.content
    assert srt.get_default_tracker().check_fresh(sid, str(target)) == srt.FRESH
    assert not _write(ctx, target, "filled\n").is_error
    area.commit()
    assert target.read_bytes() == b"filled\n"


def test_an_outside_edit_is_refused_until_read_again(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "notes.md"
    target.write_bytes(("alpha\nbeta\n").encode("utf-8"))
    ctx = _ctx(tmp_path, sid)
    assert not _read(ctx, target).is_error
    _outside_edit(target, b"ALPHA\nbeta\n")  # same size: only the hash can tell

    res = _write(ctx, target, "replaced\n")
    assert res.is_error
    assert _summary(res) == f"write blocked: {str(target)!r} {CHANGED_WORDS}."
    for res in (_edit(ctx, target, "beta", "gamma"), _delete(ctx, target)):
        assert res.is_error and CHANGED_WORDS in _summary(res)

    assert not _read(ctx, target).is_error
    assert not _edit(ctx, target, "beta", "gamma").is_error


def test_two_own_edits_in_one_reply_both_land(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "code.py"
    target.write_bytes(("a = 1\nb = 2\n").encode("utf-8"))
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    assert not _read(ctx, target).is_error
    assert not _edit(ctx, target, "a = 1", "a = 10").is_error
    # A command mid-reply flushes the staged edit to disk (editchain-flush);
    # the reply's next edit builds on the AI's own change and is not refused.
    area.commit()
    area2 = StagingArea(tmp_path)
    ctx2 = _ctx(tmp_path, sid, area2)
    second = _edit(ctx2, target, "b = 2", "b = 20")
    assert not second.is_error, _summary(second)
    area2.commit()
    assert target.read_text(encoding="utf-8") == "a = 10\nb = 20\n"


def test_two_own_edits_staged_together_both_land(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "code.py"
    target.write_bytes(("a = 1\nb = 2\n").encode("utf-8"))
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    assert not _read(ctx, target).is_error
    assert not _edit(ctx, target, "a = 1", "a = 10").is_error
    assert not _edit(ctx, target, "b = 2", "b = 20").is_error
    area.commit()
    # The next reply edits again without a re-read: its own change landed.
    ctx_next = _ctx(tmp_path, sid)
    assert not _edit(ctx_next, target, "a = 10", "a = 100").is_error


def test_a_refused_change_leaves_the_file(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "keep.txt"
    target.write_bytes(("mine\n").encode("utf-8"))
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    assert not _read(ctx, target).is_error
    _outside_edit(target, b"person's words\n")
    assert _write(ctx, target, "overwrite\n").is_error
    assert _edit(ctx, target, "person", "robot").is_error
    assert _delete(ctx, target).is_error
    assert len(area) == 0
    area.commit()
    assert target.read_bytes() == b"person's words\n"


# ---------------------------------------------------------------------------
# Row 2: the path spelling (F1)
# ---------------------------------------------------------------------------

def test_outside_paths_keep_their_walls(tmp_path: Path, sid: str) -> None:
    ws = tmp_path / "ws"
    (ws / "sub").mkdir(parents=True)
    inside, outside = ws / "a.txt", tmp_path / "a.txt"
    inside.write_bytes(("inside\n").encode("utf-8"))
    outside.write_bytes(("outside\n").encode("utf-8"))
    ctx = _ctx(ws, sid)
    assert not _read(ctx, "a.txt").is_error
    # `..` is collapsed to the file it really names: the file outside the
    # workspace is another key, still unread, still refused.
    escaping = "sub/../../a.txt"
    assert srt.path_key(str(ws / escaping)) == srt.path_key(str(outside))
    assert srt.path_key(str(ws / escaping)) != srt.path_key(str(inside))
    res = _write(ctx, escaping, "x\n")
    assert res.is_error and "has not been read" in _summary(res)
    # The path parameters the confinement walls inspect are unchanged.
    for tool in (FileReadTool(), FileWriteTool(), FileEditTool(), FileDeleteTool()):
        assert tool.path_params() == ("path",)


@pytest.mark.skipif(sys.platform != "win32", reason="case-folding is a Windows rule")
def test_path_spellings_share_one_key(tmp_path: Path, sid: str) -> None:
    (tmp_path / "src").mkdir()
    target = tmp_path / "README.md"
    target.write_bytes(("# Title\n").encode("utf-8"))
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    assert not _read(ctx, "README.md").is_error
    first = _edit(ctx, "readme.md", "# Title", "# Better title")
    assert not first.is_error, _summary(first)
    second = _edit(ctx, "src/../README.md", "Better", "Best")
    assert not second.is_error, _summary(second)
    assert srt.path_key(str(tmp_path / "README.md")) == srt.path_key(
        str(tmp_path).replace("\\", "/") + "/src/../readme.md"
    )


# ---------------------------------------------------------------------------
# Row 3: a read (F3, F4, F5)
# ---------------------------------------------------------------------------

def test_a_missing_file_says_so(tmp_path: Path, sid: str) -> None:
    res = _read(_ctx(tmp_path, sid), tmp_path / "nope.txt")
    assert res.is_error and res.content.startswith("file not found:")


def test_an_unknown_encoding_says_so(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "blob.bin"
    target.write_bytes(b"abc\x81\x8d\x90\x9d")  # not UTF-8, and not Windows-1252
    res = _read(_ctx(tmp_path, sid), target)
    assert res.is_error
    assert "not text in UTF-8, UTF-16 with a byte-order mark, or Windows-1252" in res.content
    assert not srt.get_default_tracker().has_read(sid, str(target))


def test_a_window_of_a_huge_file_is_streamed(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "huge.log"
    line = b"x" * 99 + b"\n"
    with open(target, "wb") as fh:
        block = line * 10_000
        for _ in range(50):  # 50 MB, 500,000 lines
            fh.write(block)
    ctx = _ctx(tmp_path, sid)
    tracemalloc.start()
    try:
        res = _read(ctx, target, offset=10, limit=10)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert not res.is_error
    assert res.content.splitlines()[0].endswith(
        "lines 10-19 of 500,000 (UTF-8). More remain: read on with offset=20."
    )
    assert len(res.content.splitlines()) == 11
    assert peak < 10 * 1024 * 1024, f"peak {peak:,} bytes: the file was loaded whole"
    # The fingerprint still covers the whole file: a change past the window counts.
    with open(target, "r+b") as fh:
        fh.seek(-2, os.SEEK_END)
        fh.write(b"y\n")
    st = os.stat(target)
    os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns + 7_000_000))
    assert srt.get_default_tracker().check_fresh(sid, str(target)) == srt.CHANGED


def test_a_placeholder_read_is_not_a_read(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "wide.txt"
    target.write_bytes((("w" * 200 + "\n") * 1000).encode("utf-8"))  # ~200,000 characters
    ctx = _ctx(tmp_path, sid)
    res = _read(ctx, target, offset=1, limit=1000)
    assert res.is_error
    assert "does not count as read" in res.content
    assert "offset=1 limit=" in res.content
    assert not srt.get_default_tracker().has_read(sid, str(target))
    assert _write(ctx, target, "gone\n").is_error  # still refused as never read
    # Following the advice works and counts.
    limit = int(res.content.rsplit("limit=", 1)[1].rstrip("."))
    assert not _read(ctx, target, offset=1, limit=limit).is_error
    assert srt.get_default_tracker().has_read(sid, str(target))
    # The tool keeps itself whole: the dispatcher never offloads it to a placeholder.
    assert FileReadTool().allow_offload is False


def test_an_offset_past_the_end_says_so(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "short.txt"
    target.write_bytes(("1\n2\n3\n").encode("utf-8"))
    res = _read(_ctx(tmp_path, sid), target, offset=40, limit=10)
    assert not res.is_error
    assert "no lines from offset 40 -- the file has 3 lines (UTF-8)" in res.content


def test_the_newest_read_wins(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "twice.txt"
    target.write_bytes(("v1\n").encode("utf-8"))
    ctx = _ctx(tmp_path, sid)
    assert not _read(ctx, target).is_error
    _outside_edit(target, b"v2\n")
    assert not _read(ctx, target).is_error
    assert not _edit(ctx, target, "v2", "v3").is_error
    assert srt.get_default_tracker().session_paths(sid) == {str(target.absolute())}


def test_a_failed_read_records_nothing(tmp_path: Path, sid: str, monkeypatch) -> None:
    target = tmp_path / "flaky.txt"
    target.write_bytes(("line\n" * 10).encode("utf-8"))

    class _Breaks:
        def __init__(self, fh):
            self._fh, self._reads = fh, 0

        def read(self, n=-1):
            self._reads += 1
            if self._reads > 2:  # the BOM sniff, then one block, then the disk fails
                raise OSError("the disk went away")
            return self._fh.read(n)

        def __getattr__(self, name):
            return getattr(self._fh, name)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._fh.close()

    monkeypatch.setattr(file_read_mod, "_CHUNK", 8)
    monkeypatch.setattr(file_read_mod, "open", lambda p, m: _Breaks(open(p, m)), raising=False)
    res = _read(_ctx(tmp_path, sid), target)
    assert res.is_error and "read failed" in res.content
    assert not srt.get_default_tracker().has_read(sid, str(target))


def test_the_header_names_lines_and_encoding(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "h.txt"
    target.write_bytes(("first\nsecond\nthird\n").encode("utf-8"))
    ctx = _ctx(tmp_path, sid)
    res = _read(ctx, target, offset=2, limit=1)
    lines = res.content.splitlines()
    assert lines[0] == f"{target}: lines 2-2 of 3 (UTF-8). More remain: read on with offset=3."
    assert lines[1] == "     2\tsecond"
    whole = _read(ctx, target).content.splitlines()
    assert whole[0] == f"{target}: lines 1-3 of 3 (UTF-8)."
    utf16 = tmp_path / "w.ps1"
    utf16.write_bytes(UTF16_BOM + "Write-Host hi\r\n".encode("utf-16-le"))
    res16 = _read(ctx, utf16)
    assert res16.content.splitlines() == [f"{utf16}: lines 1-1 of 1 (UTF-16 LE).", "     1\tWrite-Host hi"]


# ---------------------------------------------------------------------------
# Row 4: a UTF-16 file (F5)
# ---------------------------------------------------------------------------

def test_a_torn_utf16_file_says_so(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "torn.txt"
    target.write_bytes(UTF16_BOM + "abc".encode("utf-16-le") + b"\x00\xd8\x41")
    res = _read(_ctx(tmp_path, sid), target)
    assert res.is_error
    assert "starts with a UTF-16 LE byte-order mark but its text is cut off or damaged" in res.content
    assert not srt.get_default_tracker().has_read(sid, str(target))


def test_an_empty_utf16_file_reads(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "e16.txt"
    target.write_bytes(UTF16_BOM)
    res = _read(_ctx(tmp_path, sid), target)
    assert not res.is_error and "empty file (0 lines, UTF-16 LE)" in res.content


def test_an_edit_keeps_utf16(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "script.ps1"
    target.write_bytes(UTF16_BOM + "$a = 1\r\n$b = 2\r\n".encode("utf-16-le"))
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    assert not _read(ctx, target).is_error
    res = _edit(ctx, target, "$a = 1\n$b = 2", "$a = 10\n$b = 20")
    assert not res.is_error, _summary(res)
    assert json.loads(res.content)["diff"] is not None  # the card still shows the change
    area.commit()
    assert target.read_bytes() == UTF16_BOM + "$a = 10\r\n$b = 20\r\n".encode("utf-16-le")
    # The AI's own change landed: its next edit is not refused.
    assert not _edit(_ctx(tmp_path, sid), target, "$a = 10", "$a = 11").is_error


# ---------------------------------------------------------------------------
# The edge-case hunt
# ---------------------------------------------------------------------------

def test_a_write_keeps_utf16_big_endian(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "be.txt"
    target.write_bytes(b"\xfe\xff" + "old\n".encode("utf-16-be"))
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    assert "(UTF-16 BE)" in _read(ctx, target).content
    assert not _write(ctx, target, "new text\n").is_error
    area.commit()
    assert target.read_bytes() == b"\xfe\xff" + "new text\n".encode("utf-16-be")


def test_a_cp1252_file_keeps_its_encoding_and_refuses_what_it_cannot_hold(
    tmp_path: Path, sid: str
) -> None:
    target = tmp_path / "legacy.txt"
    target.write_bytes("caf\xe9\n".encode("cp1252"))
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    assert "(Windows-1252)" in _read(ctx, target).content
    bad = _edit(ctx, target, "caf\xe9", "caf\xe9 ☃")
    assert bad.is_error and "Windows-1252, which cannot hold" in _summary(bad)
    assert not _edit(ctx, target, "caf\xe9", "na\xefve").is_error
    area.commit()
    assert target.read_bytes() == "na\xefve\n".encode("cp1252")


def test_a_file_touched_with_the_same_bytes_is_fresh(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "touched.txt"
    target.write_bytes(("same\n").encode("utf-8"))
    ctx = _ctx(tmp_path, sid)
    assert not _read(ctx, target).is_error
    _outside_edit(target, b"same\n")  # a new time, the same bytes
    assert not _edit(ctx, target, "same", "different").is_error


def test_coarse_times_still_hash(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "netdrive.txt"
    target.write_bytes(("abcd\n").encode("utf-8"))
    whole_second = 1_700_000_000 * 1_000_000_000
    os.utime(target, ns=(whole_second, whole_second))
    ctx = _ctx(tmp_path, sid)
    assert not _read(ctx, target).is_error
    target.write_bytes(b"ABCD\n")  # same size, and the time put back as a coarse drive shows it
    os.utime(target, ns=(whole_second, whole_second))
    assert _write(ctx, target, "x\n").is_error


def test_offset_zero_reads_as_one(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "z.txt"
    target.write_bytes(("one\ntwo\n").encode("utf-8"))
    res = _read(_ctx(tmp_path, sid), target, offset=0, limit=1)
    assert res.content.splitlines()[1] == "     1\tone"


def test_negative_offset_and_zero_limit_are_refused(tmp_path: Path, sid: str) -> None:
    tool, ctx = FileReadTool(), _ctx(tmp_path, sid)
    assert not tool.validate({"path": "a", "offset": -1}, ctx).result
    assert not tool.validate({"path": "a", "limit": 0}, ctx).result
    assert not tool.validate({"path": "a", "limit": True}, ctx).result


def test_the_default_window_says_more_remain(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "long.txt"
    target.write_bytes(("".join(f"{i}\n" for i in range(1, 2501))).encode("utf-8"))
    res = _read(_ctx(tmp_path, sid), target)
    lines = res.content.splitlines()
    assert lines[0].endswith(f"lines 1-{DEFAULT_LIMIT} of 2,500 (UTF-8). More remain: read on with offset=2001.")
    assert len(lines) == DEFAULT_LIMIT + 1


def test_a_default_window_too_wide_ends_where_it_fits(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "widefile.txt"
    target.write_bytes((("w" * 200 + "\n") * 1000).encode("utf-8"))
    ctx = _ctx(tmp_path, sid)
    res = _read(ctx, target)
    assert not res.is_error
    assert "More remain: read on with offset=" in res.content.splitlines()[0]
    assert len(res.content) <= FileReadTool().max_result_chars
    assert srt.get_default_tracker().has_read(sid, str(target))


def test_a_huge_single_line_is_cut_with_a_note(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "bundle.min.js"
    target.write_bytes(("v" * 120_000).encode("utf-8"))
    ctx = _ctx(tmp_path, sid)
    res = _read(ctx, target)
    assert not res.is_error
    assert res.content.splitlines()[-1].startswith("[line 1 has 120,000 characters; only the first")
    assert len(res.content) <= FileReadTool().max_result_chars
    assert srt.get_default_tracker().has_read(sid, str(target))


def test_crlf_lines_show_without_carriage_returns(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "win.txt"
    target.write_bytes(b"a\r\nb\r\n")
    res = _read(_ctx(tmp_path, sid), target)
    assert res.content.splitlines()[1:] == ["     1\ta", "     2\tb"]
    assert "\r" not in res.content


def test_after_the_own_change_lands_the_old_text_counts_as_changed(
    tmp_path: Path, sid: str
) -> None:
    target = tmp_path / "ratchet.txt"
    target.write_bytes(("old\n").encode("utf-8"))
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    assert not _read(ctx, target).is_error
    assert not _write(ctx, target, "new\n").is_error
    area.commit()
    assert srt.get_default_tracker().check_fresh(sid, str(target)) == srt.FRESH
    _outside_edit(target, b"old\n")  # the person puts the old text back
    assert srt.get_default_tracker().check_fresh(sid, str(target)) == srt.CHANGED


def test_a_file_created_after_a_missing_read_is_refused(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "later.txt"
    ctx = _ctx(tmp_path, sid)
    assert _read(ctx, target).is_error  # not there yet: nothing is recorded
    assert len(ctx.recently_read_paths) == 0
    target.write_bytes(("someone else made this\n").encode("utf-8"))
    res = _write(ctx, target, "mine\n")
    assert res.is_error and "has not been read in this session" in _summary(res)


def test_an_own_delete_then_write_is_a_create(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "cycle.txt"
    target.write_bytes(("x\n").encode("utf-8"))
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    assert not _read(ctx, target).is_error
    assert not _delete(ctx, target).is_error
    area.commit()
    assert not _write(_ctx(tmp_path, sid), target, "y\n").is_error


def test_a_symlink_is_fingerprinted_by_its_target(tmp_path: Path, sid: str) -> None:
    real = tmp_path / "real.txt"
    real.write_bytes(("data\n").encode("utf-8"))
    link = tmp_path / "link.txt"
    try:
        link.symlink_to(real)
    except (OSError, NotImplementedError):
        pytest.skip("this machine cannot make symlinks")
    ctx = _ctx(tmp_path, sid)
    assert not _read(ctx, link).is_error
    _outside_edit(real, b"DATA\n")
    assert _write(ctx, link, "z\n").is_error


def test_chat_delete_clears_the_read_set(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "c.txt"
    target.write_bytes(("c\n").encode("utf-8"))
    assert not _read(_ctx(tmp_path, sid), target).is_error
    other = f"{sid}-other"
    assert not _read(_ctx(tmp_path, other), target).is_error
    gc_deleted_chat(sid, chats_dir=str(tmp_path), edit_log=EditLog())
    tracker = srt.get_default_tracker()
    assert tracker.session_paths(sid) == set()
    assert tracker.has_read(other, str(target))
    tracker.reset_session(other)


def test_a_plain_set_double_keeps_membership_semantics() -> None:
    reads = {"/x/a.txt"}
    assert srt.freshness(reads, "/x/a.txt") == srt.FRESH
    assert srt.freshness(reads, "/x/b.txt") == srt.NEVER_READ
    srt.note_change(reads, "/x/a.txt", b"ignored")  # no tracker: a no-op
    srt.note_read(reads, "/x/b.txt", None)
    assert "/x/b.txt" in reads


# ---------------------------------------------------------------------------
# Fix round 1, R1 and R3: after the AI's own change lands, the state it read
# before that change is no longer accepted. No test here calls check_fresh in
# between: the gate itself must refuse.
# ---------------------------------------------------------------------------

def test_a_revert_to_the_read_state_is_refused(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "card.txt"
    target.write_bytes(b"v0\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    assert not _read(ctx, target).is_error
    assert not _edit(ctx, target, "v0", "v1").is_error
    area.commit()
    _outside_edit(target, b"v0\n")  # the person reverts the card
    res = _edit(_ctx(tmp_path, sid), target, "v0", "mine")
    assert res.is_error
    assert _summary(res) == f"edit blocked: {str(target)!r} {CHANGED_WORDS}."
    assert target.read_bytes() == b"v0\n"


def test_an_undo_to_the_read_state_is_refused(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "undo.txt"
    target.write_bytes(b"v0\n")
    original = os.stat(target)
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    assert not _read(ctx, target).is_error
    assert not _write(ctx, target, "v1\n").is_error
    area.commit()
    # An editor undo back to v0, even keeping the very time it had at the read.
    target.write_bytes(b"v0\n")
    os.utime(target, ns=(original.st_atime_ns, original.st_mtime_ns))
    res = _write(_ctx(tmp_path, sid), target, "overwrite\n")
    assert res.is_error and CHANGED_WORDS in _summary(res)
    assert target.read_bytes() == b"v0\n"


def test_a_reverted_create_is_a_change(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "made.txt"
    area = StagingArea(tmp_path)
    assert not _write(_ctx(tmp_path, sid, area), target, "made\n").is_error
    area.commit()
    target.unlink()  # the person reverts the AI's create
    res = _write(_ctx(tmp_path, sid), target, "again\n")
    assert res.is_error and CHANGED_WORDS in _summary(res)
    assert not target.exists()


def test_a_reverted_delete_is_a_change(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "gone.txt"
    target.write_bytes(b"keep me\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    assert not _read(ctx, target).is_error
    assert not _delete(ctx, target).is_error
    area.commit()
    _outside_edit(target, b"keep me\n")  # the person reverts the AI's delete
    for res in (
        _write(_ctx(tmp_path, sid), target, "x\n"),
        _edit(_ctx(tmp_path, sid), target, "keep", "lose"),
        _delete(_ctx(tmp_path, sid), target),
    ):
        assert res.is_error and CHANGED_WORDS in _summary(res)
    assert target.read_bytes() == b"keep me\n"


def test_a_read_after_an_own_edit_keeps_it(tmp_path: Path, sid: str) -> None:
    target = tmp_path / "same_reply.txt"
    target.write_bytes(b"v0\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    assert not _read(ctx, target).is_error
    assert not _edit(ctx, target, "v0", "v1").is_error
    assert not _read(ctx, target).is_error  # the disk still holds v0
    area.commit()
    res = _edit(_ctx(tmp_path, sid), target, "v1", "v2")
    assert not res.is_error, _summary(res)


def test_a_read_after_a_revert_is_trusted(tmp_path: Path, sid: str) -> None:
    # The AI's change landed, the person reverted it, and the AI read the
    # revert: what it read is what it knows now.
    target = tmp_path / "seen_revert.txt"
    target.write_bytes(b"v0\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    assert not _read(ctx, target).is_error
    assert not _edit(ctx, target, "v0", "v1").is_error
    area.commit()
    _outside_edit(target, b"v0\n")
    ctx_next = _ctx(tmp_path, sid)
    assert not _read(ctx_next, target).is_error
    res = _edit(ctx_next, target, "v0", "v2")
    assert not res.is_error, _summary(res)


def test_a_rolled_back_change_asks_for_a_read(tmp_path: Path, sid: str) -> None:
    # The change never landed (a failed commit; a stopped reply flushes, so it lands): the tracker cannot tell
    # that from a revert, so it takes the safe side and asks for a read.
    target = tmp_path / "rolled.txt"
    target.write_bytes(b"v0\n")
    area = StagingArea(tmp_path)
    ctx = _ctx(tmp_path, sid, area)
    assert not _read(ctx, target).is_error
    assert not _edit(ctx, target, "v0", "v1").is_error
    area.rollback()
    res = _edit(_ctx(tmp_path, sid), target, "v0", "v2")
    assert res.is_error and CHANGED_WORDS in _summary(res)
    ctx_again = _ctx(tmp_path, sid)
    assert not _read(ctx_again, target).is_error
    assert not _edit(ctx_again, target, "v0", "v2").is_error


# ---------------------------------------------------------------------------
# Fix round 1, R2: reads count against the turn's size limit. file_read stays
# out of the offload, so a read that would push the turn past the limit is
# refused in plain words and the read it recorded is forgotten.
# ---------------------------------------------------------------------------

READ_REFUSED_WORDS = (
    "Not shown and not read: this turn's reads are over the size limit -- "
    "read fewer files or a smaller window."
)


def _wide_read_block(ctx: ToolContext, path: Path, call_id: str):
    from server.engine_rebuild.confinement.egress import call_scope
    from server.engine_rebuild.stream_events import ToolResultBlock

    with call_scope(ctx.session_id, call_id):
        res = _read(ctx, path)
    assert not res.is_error
    return ToolResultBlock(tool_use_id=call_id, content=res.content, is_error=False)


def test_reads_over_the_turn_limit_are_refused(tmp_path: Path, sid: str) -> None:
    from server.engine_rebuild.turn_budget import TurnBudget, apply_turn_budget

    ctx = _ctx(tmp_path, sid)
    paths = []
    for n in range(8):
        target = tmp_path / f"wide{n}.txt"
        target.write_bytes((("w" * 200 + "\n") * 1000).encode("utf-8"))
        paths.append(target)
    # One parallel batch: every read runs (and records) before any result is processed.
    blocks = [_wide_read_block(ctx, p, f"toolu_{n}") for n, p in enumerate(paths)]
    tracker = srt.get_default_tracker()
    assert all(tracker.has_read(sid, str(p)) for p in paths)

    budget = TurnBudget(200_000)
    out = [
        apply_turn_budget(b, session_id=sid, tool=FileReadTool(), storage=None, budget=budget)
        for b in blocks
    ]
    shown = [b for b in out if not b.is_error]
    refused = [b for b in out if b.is_error]
    assert len(shown) == 200_000 // len(blocks[0].content)  # every read that fits
    assert shown == out[: len(shown)] and refused
    for block in refused:
        assert block.content == READ_REFUSED_WORDS
    for path, block in zip(paths, out):
        assert tracker.has_read(sid, str(path)) is (not block.is_error)
    assert budget.used <= 200_000
    # A refused read does not count: writing that file is refused as never read.
    res = _write(ctx, paths[-1], "x\n")
    assert res.is_error and "has not been read in this session" in _summary(res)


def test_one_wide_read_is_shown(tmp_path: Path, sid: str) -> None:
    from server.engine_rebuild.turn_budget import TurnBudget, apply_turn_budget

    target = tmp_path / "alone.txt"
    target.write_bytes((("w" * 200 + "\n") * 1000).encode("utf-8"))
    ctx = _ctx(tmp_path, sid)
    block = _wide_read_block(ctx, target, "toolu_alone")
    out = apply_turn_budget(
        block, session_id=sid, tool=FileReadTool(), storage=None, budget=TurnBudget(200_000)
    )
    assert out == block
    assert srt.get_default_tracker().has_read(sid, str(target))


def test_an_over_limit_result_that_is_not_a_read_is_unchanged(tmp_path: Path, sid: str) -> None:
    # The refusal is for reads only (what the call recorded decides, not the
    # tool's name): another result that cannot be offloaded passes as before.
    from server.engine_rebuild.stream_events import ToolResultBlock
    from server.engine_rebuild.turn_budget import TurnBudget, apply_turn_budget

    budget = TurnBudget(10)
    block = ToolResultBlock(tool_use_id="toolu_other", content="x" * 50)
    out = apply_turn_budget(block, session_id=sid, tool=FileReadTool(), storage=None, budget=budget)
    assert out == block and budget.used == 50


# ---------------------------------------------------------------------------
# Fix round 1, R4: the read card opens the line the read started at (offset
# is 1-based; 0 or missing opens line 1).
# ---------------------------------------------------------------------------

def test_the_read_card_opens_the_right_line(tmp_path: Path) -> None:
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node, "node is not on PATH: the read card test cannot run (a failure, not a skip)"
    module = (Path(__file__).resolve().parent.parent / "js" / "components" / "open-file-at.js")
    script = tmp_path / "read_range.mjs"
    script.write_text(
        "import { pathToFileURL } from 'node:url';\n"
        "globalThis.window = {};\n"
        "globalThis.document = { addEventListener() {} };\n"
        f"const m = await import(pathToFileURL({json.dumps(str(module))}).href);\n"
        "const cases = [{offset: 10, limit: 5}, {offset: 10}, {offset: 0, limit: 3},\n"
        "  {limit: 4}, {}, {offset: 1, limit: 1}, {offset: -2, limit: 2}];\n"
        "console.log(JSON.stringify(cases.map(c => m.readRange(c))));\n",
        encoding="utf-8",
    )
    done = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-2000:]
    ranges = json.loads(done.stdout.strip().splitlines()[-1])
    assert ranges == [
        {"startLine": 10, "endLine": 14},
        {"startLine": 10, "endLine": None},
        {"startLine": 1, "endLine": 3},
        {"startLine": 1, "endLine": 4},
        None,
        {"startLine": 1, "endLine": 1},
        {"startLine": 1, "endLine": 2},
    ]


def test_a_parallel_batch_through_the_dispatcher_forgets_the_refused_read(
    tmp_path: Path, sid: str
) -> None:
    # The real entry: reads dispatched in parallel (each in its own call
    # scope, run in a worker thread), then the runner's turn budget.
    import asyncio

    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
    from server.engine_rebuild.stream_events import ToolUseBlock
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    from server.engine_rebuild.turn_budget import TurnBudget, apply_turn_budget

    paths = []
    for n in range(3):
        target = tmp_path / f"batch{n}.txt"
        target.write_bytes((("w" * 200 + "\n") * 1000).encode("utf-8"))
        paths.append(target)
    eng = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path)))
    registry = {"file_read": FileReadTool()}
    ctx = ToolContext(session_id=sid, agent_id="agent", working_dir=str(tmp_path))
    uses = [
        ToolUseBlock(tool_use_id=f"toolu_batch_{n}", name="file_read", input={"path": str(p)})
        for n, p in enumerate(paths)
    ]

    async def _batch():
        return await asyncio.gather(*(dispatch_tool_use(tu, ctx, registry, eng) for tu in uses))

    results = [block for block, _log in asyncio.run(_batch())]
    assert not any(b.is_error for b in results), [b.content[:200] for b in results]
    budget = TurnBudget(len(results[0].content) * 2 + 10)
    out = [
        apply_turn_budget(b, session_id=sid, tool=registry["file_read"], storage=None, budget=budget)
        for b in results
    ]
    assert [b.is_error for b in out] == [False, False, True]
    assert out[2].content == READ_REFUSED_WORDS
    tracker = srt.get_default_tracker()
    assert [tracker.has_read(sid, str(p)) for p in paths] == [True, True, False]
