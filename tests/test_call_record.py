"""Tests for server/engine_rebuild/call_record.py (ideaudit part a1).

One content-free JSON row per dispatched tool call, kept on disk in a
records folder; recording never changes a turn. Every test name here is a
row of the plan's Inputs table
(docs/PLANS/ide-product/2026-11-21-ideaudit-the-ide-records-every-tool-call-and-is-measured.md),
plus the done-test (a rig session with two tool calls, then the summary).

Every test writes only to its own pytest tmp_path. Sessions run on a
scripted fake loop (no network, no model call).
"""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import logging
import math
import os
import subprocess
import sys
from collections.abc import AsyncGenerator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from server.engine_rebuild import agent_runner as _runner_module  # noqa: E402
from server.engine_rebuild import call_record  # noqa: E402
from server.engine_rebuild.agent_runner import run_agent_session  # noqa: E402
from server.engine_rebuild.model_router import Provider  # noqa: E402
from server.engine_rebuild.stream_events import (  # noqa: E402
    ToolUseBlock, TurnComplete, TurnResult,
)
from server.engine_rebuild.tool_base import ToolContext  # noqa: E402
from server.engine_rebuild.tool_dispatcher import (  # noqa: E402
    DispatchLogEntry, ToolResultBlock,
)
from server.engine_rebuild.workload import WorkloadKind  # noqa: E402

ROW_KEYS = {"time", "session", "mode", "model", "provider", "tool", "ms",
            "is_error", "size", "reason"}
NOW = datetime(2026, 11, 21, 10, 30, 0, tzinfo=timezone(timedelta(hours=-7)))


# ----------------------------------------------------------------------
# fixtures and the rig
# ----------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _clean_recorder():
    call_record._reset_for_tests()
    yield
    call_record._reset_for_tests()


@dataclasses.dataclass(frozen=True)
class _StubModel:
    model_id: str = "claude-opus-5-5"
    provider: Any = Provider.ANTHROPIC


@dataclasses.dataclass(frozen=True)
class _StubConfig:
    messages: tuple = ()
    model_config: Any = _StubModel()


def _turn(stop: str) -> TurnComplete:
    return TurnComplete(result=TurnResult(
        response_text="", thinking_text="", tool_calls=(), input_tokens=0,
        output_tokens=0, stop_reason=stop,
        workload_kind=WorkloadKind.INTERACTIVE))


def _digest(session: str) -> str:
    return hashlib.sha256(session.encode("utf-8")).hexdigest()[:12]


def _ctx(session="ideaudit-a1-test") -> ToolContext:
    return ToolContext(session_id=session, agent_id="t", working_dir=str(_ROOT))


def _entry(tool="file_read", ms=1.5, is_error=False, size=10, reason=None):
    return DispatchLogEntry(tool_name=tool, duration_ms=ms, is_error=is_error,
                            content_size=size, error_reason=reason)


def _ok_dispatcher(content="dispatch ok"):
    async def _dispatch(tool_use, _ctx, *, approved_ids=None):
        return (ToolResultBlock(tool_use_id=tool_use.tool_use_id,
                                content=content, is_error=False),
                DispatchLogEntry(tool_name=tool_use.name, duration_ms=2.0,
                                 is_error=False, content_size=len(content)))
    return _dispatch


def _session(scripts: list[list[Any]], dispatcher, config=None) -> list[Any]:
    idx = {"i": 0}

    async def _fake_loop(_config) -> AsyncGenerator[Any, None]:
        i = min(idx["i"], len(scripts) - 1)
        idx["i"] += 1
        for ev in scripts[i]:
            yield ev

    async def _go():
        out = []
        with mock.patch.object(_runner_module, "run_agent_loop", _fake_loop):
            async for ev in run_agent_session(config or _StubConfig(), _ctx(),
                                              dispatcher):
                out.append(ev)
        return out

    return asyncio.run(_go())


def _two_call_scripts():
    return [
        [ToolUseBlock(tool_use_id="a1", name="file_read", input={"path": "x"}),
         ToolUseBlock(tool_use_id="a2", name="grep", input={"pattern": "y"}),
         _turn("tool_use")],
        [_turn("end_turn")],
    ]


def _rows(folder: Path) -> list[dict]:
    rows = []
    for path in sorted(folder.glob("tools-*.jsonl")):
        for line in path.read_text(encoding="ascii").splitlines():
            rows.append(json.loads(line))
    return rows


def _day_file(folder: Path, day) -> Path:
    path = folder / ("tools-%s.jsonl" % day.strftime("%Y-%m-%d"))
    path.write_text("", encoding="ascii")
    return path


# ----------------------------------------------------------------------
# a tool call's log entry (R1, R2)
# ----------------------------------------------------------------------

def test_row_without_reason(tmp_path):
    call_record.configure(tmp_path)
    call_record.record_tool_call(_entry(reason=None), _ctx(), _StubConfig(), now=NOW)
    call_record.record_tool_call(_entry(tool=None, reason=""), _ctx(), _StubConfig(), now=NOW)
    row, nameless = _rows(tmp_path)
    assert set(row) == ROW_KEYS
    assert row["reason"] == ""
    assert (nameless["tool"], nameless["reason"]) == ("", "")
    assert row["tool"] == "file_read" and row["ms"] == 1.5
    assert row["is_error"] is False and row["size"] == 10
    assert row["session"] == _digest("ideaudit-a1-test")
    assert row["model"] == "claude-opus-5-5" and row["provider"] == "anthropic"
    assert row["mode"] == "code"  # the engine's own default for an unset session
    assert row["time"].startswith("2026-11-21T10:30:00")


def test_reason_newline_stays_one_line(tmp_path):
    call_record.configure(tmp_path)
    reason = "line one\nline two\r\n\u00e9\u4e2d"
    call_record.record_tool_call(_entry(is_error=True, reason=reason), _ctx(),
                                 _StubConfig(), now=NOW)
    text = (tmp_path / "tools-2026-11-21.jsonl").read_bytes()
    assert text.count(b"\n") == 1 and text.endswith(b"\n")
    text.decode("ascii")  # every byte ASCII: non-ASCII is escaped
    assert json.loads(text)["reason"] == "other"  # not a code's shape (F3)


def test_reason_with_path_written_as_other(tmp_path):
    """F3: shape, not trust -- a reason holding a path and a key-shaped string,
    or a 50k reason, is written `other`; a code up to 64 characters is kept."""
    call_record.configure(tmp_path)
    for reason in ("open failed: C:/Users/me/.env sk-ant-api03-ABCDEF",
                   "r" * 50000, "r" * 65, "permission_block", "r" * 64,
                   "mcp:github.create-issue_2"):
        call_record.record_tool_call(_entry(is_error=True, reason=reason),
                                     _ctx(), _StubConfig(), now=NOW)
    text = (tmp_path / "tools-2026-11-21.jsonl").read_text(encoding="ascii")
    assert ".env" not in text and "sk-ant" not in text and "Users" not in text
    assert [r["reason"] for r in _rows(tmp_path)] == [
        "other", "other", "other", "permission_block", "r" * 64,
        "mcp:github.create-issue_2"]


def test_odd_tool_name_written_as_other(tmp_path):
    """F3: a model-made tool name with a space or slash, or 300 characters,
    is written `other`; a registry-shaped name is kept."""
    call_record.configure(tmp_path)
    for name in ("read C:/Users/me/private.txt", "a/b", "t" * 300,
                 "mcp__github__create_issue"):
        call_record.record_tool_call(_entry(tool=name), _ctx(), _StubConfig(), now=NOW)
    assert [r["tool"] for r in _rows(tmp_path)] == [
        "other", "other", "other", "mcp__github__create_issue"]


def test_session_written_as_digest(tmp_path):
    """F5: the row's session is a 12-hex sha256 digest of the whole id; the
    mode lookup still uses the raw id; the same id gives the same digest."""
    from server.engine_rebuild import mode_state
    title = "My secret plan for Friday"
    huge = "s" * 10000
    mode_state.set_mode(title, "chat")
    try:
        call_record.configure(tmp_path)
        for session in (title, title, huge, ""):
            call_record.record_tool_call(_entry(), _ctx(session), _StubConfig(), now=NOW)
    finally:
        mode_state.clear(title)
    first, again, big, none = _rows(tmp_path)
    assert "secret" not in (tmp_path / "tools-2026-11-21.jsonl").read_text("ascii")
    assert first["session"] == again["session"] == _digest(title)
    assert len(first["session"]) == 12 and int(first["session"], 16) >= 0
    assert first["mode"] == "chat"   # read with the raw id
    assert big["session"] == _digest(huge)
    assert (none["session"], none["mode"]) == ("", "")


def _stop_dispatcher(stopped_tools):
    from server.engine_rebuild import turn_cancel
    ok = _ok_dispatcher()

    async def _dispatch(tool_use, ctx, *, approved_ids=None):
        if tool_use.name in stopped_tools:
            return turn_cancel.not_run(tool_use)
        return await ok(tool_use, ctx, approved_ids=approved_ids)
    return _dispatch


def test_stopped_call_writes_no_row(tmp_path):
    """F2: a call refused on a stopped turn (turn_cancel.not_run, reason
    STOP_REASON) never ran and writes no row; a call that ran beside it does."""
    from server.engine_rebuild import turn_cancel
    assert call_record.NOT_RUN_REASONS == frozenset({turn_cancel.STOP_REASON})
    call_record.configure(tmp_path)
    _session(_two_call_scripts(), _stop_dispatcher({"grep"}))
    assert [r["tool"] for r in _rows(tmp_path)] == ["file_read"]
    _session(_two_call_scripts(), _stop_dispatcher({"grep", "file_read"}))
    assert [r["tool"] for r in _rows(tmp_path)] == ["file_read"]


def test_asked_row_not_an_error(tmp_path, capsys):
    """F2: an approval card's pause then the real run: 1 asked + 1 call, 0
    errors; the summary names an `asked` column. The member is the
    dispatcher's own spelling."""
    src = (_ROOT / "server" / "engine_rebuild" / "tool_dispatcher.py").read_text("utf-8")
    for member in call_record.ASKED_REASONS:
        assert 'reason="%s"' % member in src
    call_record.configure(tmp_path)
    call_record.record_tool_call(_entry(tool="bash", is_error=True,
                                        reason="permission_ask_user"),
                                 _ctx(), _StubConfig(), now=NOW)
    call_record.record_tool_call(_entry(tool="bash"), _ctx(), _StubConfig(), now=NOW)
    [bash] = call_record.summarize(str(tmp_path), today=NOW.date()).tools
    assert (bash["calls"], bash["errors"], bash["asked"]) == (1, 0, 1)
    assert call_record.main(["summary", "--folder", str(tmp_path), "--days", "365"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "asked" in lines[0]
    assert lines[2].split()[:6] == ["bash", "1", "0", "0%", "1", "1.50"]


def test_declined_card_counts_as_asked(tmp_path, capsys):
    """F2: a declined card leaves only its asked row: 1 asked, 0 calls."""
    call_record.configure(tmp_path)
    call_record.record_tool_call(_entry(tool="bash", is_error=True,
                                        reason="permission_ask_user"),
                                 _ctx(), _StubConfig(), now=NOW)
    [bash] = call_record.summarize(str(tmp_path), today=NOW.date()).tools
    assert (bash["calls"], bash["errors"], bash["asked"]) == (0, 0, 1)
    assert call_record.main(["summary", "--folder", str(tmp_path), "--days", "365"]) == 0
    row = capsys.readouterr().out.splitlines()[2].split()
    assert row == ["bash", "0", "0", "-", "1", "-", "-", "-"]


def test_bad_ms_written_as_zero(tmp_path):
    call_record.configure(tmp_path)
    for bad in (-5.0, math.nan, math.inf, None):
        call_record.record_tool_call(_entry(ms=bad), _ctx(), _StubConfig(), now=NOW)
    rows = _rows(tmp_path)
    assert [r["ms"] for r in rows] == [0, 0, 0, 0]
    assert all(r["tool"] == "file_read" for r in rows)


def test_replayed_call_two_rows(tmp_path):
    call_record.configure(tmp_path)
    same = ToolUseBlock(tool_use_id="dup", name="file_read", input={})
    _session([[same, _turn("tool_use")], [same, _turn("tool_use")],
              [_turn("end_turn")]], _ok_dispatcher())
    rows = _rows(tmp_path)
    assert len(rows) == 2
    assert all(r["tool"] == "file_read" and r["time"] for r in rows)


_WRITER = """
import sys
sys.path.insert(0, sys.argv[1])
from server.engine_rebuild import call_record
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tool_dispatcher import DispatchLogEntry
call_record.configure(sys.argv[2])
ctx = ToolContext(session_id=sys.argv[3], agent_id="w", working_dir=".")
for i in range(300):
    call_record.record_tool_call(
        DispatchLogEntry(tool_name="t" * 64, duration_ms=1.0, is_error=True,
                         content_size=i, error_reason="x" * 64), ctx, None)
"""


def test_two_writers_whole_lines(tmp_path):
    procs = [subprocess.Popen([sys.executable, "-c", _WRITER, str(_ROOT),
                               str(tmp_path), "writer-%d" % n])
             for n in range(2)]
    assert [p.wait(timeout=120) for p in procs] == [0, 0]
    lines = []
    for path in tmp_path.glob("tools-*.jsonl"):
        lines.extend(path.read_bytes().split(b"\n")[:-1])
    assert len(lines) == 600
    rows = [json.loads(line) for line in lines]
    assert {r["session"] for r in rows} == {_digest("writer-0"), _digest("writer-1")}
    assert sorted(r["size"] for r in rows
                  if r["session"] == _digest("writer-0")) == list(range(300))


def _hold_lock(path: Path):
    """Another holder of the day file's lock (a second handle: a second
    writer to the recorder), through the recorder's own lock code."""
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND
                 | getattr(os, "O_BINARY", 0))
    return fd, call_record._file_locked(fd)


def test_lock_busy_drops_the_row(tmp_path, caplog):
    """F6: a lock held by another writer is tried without blocking for about
    100 ms, then the row is dropped with the one warning; the call returns."""
    import time as _time
    call_record.configure(tmp_path)
    fd, held = _hold_lock(tmp_path / "tools-2026-11-21.jsonl")
    try:
        with held, caplog.at_level(logging.WARNING, logger=call_record.__name__):
            start = _time.monotonic()
            call_record.record_tool_call(_entry(), _ctx(), _StubConfig(), now=NOW)
            call_record.record_tool_call(_entry(), _ctx(), _StubConfig(), now=NOW)
            elapsed = _time.monotonic() - start
    finally:
        os.close(fd)
    assert elapsed < 0.6, elapsed      # two tries of ~100 ms each, never a block
    assert (tmp_path / "tools-2026-11-21.jsonl").read_bytes() == b""
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1
    call_record.record_tool_call(_entry(), _ctx(), _StubConfig(), now=NOW)
    assert len(_rows(tmp_path)) == 1   # the lock free again: rows resume


def test_write_failure_never_breaks_the_turn(tmp_path, caplog):
    baseline = _session(_two_call_scripts(), _ok_dispatcher())
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("a file where the folder should be", encoding="ascii")
    call_record.configure(blocker)
    with caplog.at_level(logging.WARNING, logger=call_record.__name__):
        events = _session(_two_call_scripts(), _ok_dispatcher())
    assert repr(events) == repr(baseline)
    warnings = [r for r in caplog.records if r.name == call_record.__name__
                and r.levelno == logging.WARNING]
    assert len(warnings) == 1


def test_row_holds_no_content(tmp_path):
    call_record.configure(tmp_path)
    secret_tu = ToolUseBlock(
        tool_use_id="s1", name="file_write",
        input={"path": "C:/private/SECRET-PATH.txt", "content": "SECRET-INPUT"})
    config = _StubConfig(messages=({"role": "user", "content": "SECRET-MESSAGE"},))
    _session([[secret_tu, _turn("tool_use")], [_turn("end_turn")]],
             _ok_dispatcher(content="SECRET-RESULT"), config=config)
    [path] = tmp_path.glob("tools-*.jsonl")
    text = path.read_text(encoding="ascii")
    for word in ("SECRET-PATH", "SECRET-INPUT", "SECRET-MESSAGE", "SECRET-RESULT",
                 "private"):
        assert word not in text
    [row] = _rows(tmp_path)
    assert set(row) == ROW_KEYS
    assert row["size"] == len("SECRET-RESULT")


def test_session_two_calls_two_rows_and_summary(tmp_path, capsys):
    """The done-test: a rig session with two tool calls writes two rows and
    the summary prints them."""
    call_record.configure(tmp_path)
    _session(_two_call_scripts(), _ok_dispatcher())
    rows = _rows(tmp_path)
    assert [r["tool"] for r in rows] == ["file_read", "grep"]
    assert all(r["model"] == "claude-opus-5-5" for r in rows)
    assert call_record.main(["summary", "--folder", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "file_read" in out and "grep" in out


def test_accepted_call_rerun_is_recorded():
    """The runner records at BOTH dispatch points: the first dispatch and the
    re-dispatch after an approval card is accepted (source check: the accept
    path is exercised by the approval suites, not rebuilt here)."""
    src = Path(_runner_module.__file__).read_text(encoding="utf-8")
    assert src.count("record_tool_call(log_entry, tool_ctx, current_config)") == 2


# ----------------------------------------------------------------------
# the records folder (R3, R4)
# ----------------------------------------------------------------------

def test_no_folder_records_nothing(tmp_path):
    call_record.configure(None)
    call_record.record_tool_call(_entry(), _ctx(), _StubConfig(), now=NOW)
    _session(_two_call_scripts(), _ok_dispatcher())
    assert call_record.configured_folder() is None
    assert list(tmp_path.iterdir()) == []


def test_foreign_file_untouched(tmp_path):
    old = NOW - timedelta(days=90)
    foreign = [tmp_path / "notes.txt",
               tmp_path / ("tools-%s.jsonl.bak" % old.strftime("%Y-%m-%d")),
               # a2 R6c: an old models-<date>.jsonl is OURS now (deleted); a
               # bad-dated one is still foreign.
               tmp_path / "models-2026-13-45.jsonl",
               tmp_path / "tools-2026-13-45.jsonl"]
    for path in foreign:
        path.write_text("not ours", encoding="ascii")
    call_record.configure(tmp_path)
    call_record.record_tool_call(_entry(), _ctx(), _StubConfig(), now=NOW)
    for path in foreign:
        assert path.read_text(encoding="ascii") == "not ours"
    today = (tmp_path / "tools-2026-11-21.jsonl").read_text(encoding="ascii")
    assert len(today.splitlines()) == 1
    assert call_record.summarize(str(tmp_path), today=NOW.date()).unreadable == 0


def test_old_days_deleted(tmp_path):
    files = [_day_file(tmp_path, NOW - timedelta(days=n)) for n in range(1, 32)]
    call_record.configure(tmp_path)
    call_record.record_tool_call(_entry(), _ctx(), _StubConfig(), now=NOW)
    assert not files[-1].exists()          # 31 days old: deleted
    assert all(p.exists() for p in files[:-1])  # 1..30 days old: kept
    assert (tmp_path / "tools-2026-11-21.jsonl").exists()


def test_future_file_kept(tmp_path):
    future = _day_file(tmp_path, NOW + timedelta(days=40))
    call_record.configure(tmp_path)
    call_record.record_tool_call(_entry(), _ctx(), _StubConfig(), now=NOW)
    assert future.exists()


def test_day_change_new_file(tmp_path):
    call_record.configure(tmp_path)
    call_record.record_tool_call(_entry(tool="a"), _ctx(), _StubConfig(), now=NOW)
    later = NOW + timedelta(hours=14)  # past local midnight
    stale = _day_file(tmp_path, later - timedelta(days=31))
    call_record.record_tool_call(_entry(tool="b"), _ctx(), _StubConfig(), now=later)
    first = json.loads((tmp_path / "tools-2026-11-21.jsonl").read_text("ascii"))
    second = json.loads((tmp_path / "tools-2026-11-22.jsonl").read_text("ascii"))
    assert (first["tool"], second["tool"]) == ("a", "b")
    assert not stale.exists()  # the day change ran the clean-up again


def test_delete_failure_still_records(tmp_path, monkeypatch):
    old = _day_file(tmp_path, NOW - timedelta(days=45))

    def _refuse(_path, *a, **k):
        raise PermissionError("in use")

    monkeypatch.setattr(call_record.os, "remove", _refuse)
    call_record.configure(tmp_path)
    call_record.record_tool_call(_entry(), _ctx(), _StubConfig(), now=NOW)
    assert old.exists()
    assert len(_rows(tmp_path)) == 1


_SEAT_SRC = (_ROOT / "tools" / "cc-relay" / "headless_seat.py").read_text("utf-8")


def test_api_seat_records_under_relay(tmp_path):
    """F1: an API seat records to <repo>/relay/records with or without --out
    (the seat's main calls configure_for_repo(REPO); --out plays no part)."""
    assert _SEAT_SRC.count("call_record.configure_for_repo(REPO)") == 1
    call_record.configure_for_repo(tmp_path)
    assert call_record.configured_folder() == str(tmp_path / "relay" / "records")
    call_record.record_tool_call(_entry(), _ctx(), _StubConfig(), now=NOW)
    assert len(_rows(tmp_path / "relay" / "records")) == 1


def test_api_seat_out_makes_no_docs_folder(tmp_path):
    """F1: an --out inside docs/ makes no folder beside it."""
    assert not hasattr(call_record, "folder_beside")
    configure_lines = [l for l in _SEAT_SRC.splitlines() if "call_record.configure" in l]
    assert configure_lines and not any("a.out" in l for l in configure_lines)
    hb = tmp_path / "docs" / "superpowers" / "handbacks"
    hb.mkdir(parents=True)
    call_record.configure_for_repo(tmp_path)
    call_record.record_tool_call(_entry(), _ctx(), _StubConfig(), now=NOW)
    assert list(hb.iterdir()) == []


def test_workspace_configure_sets_the_relay_records(tmp_path, monkeypatch):
    from server import workspace
    for name in ("RELAY_DIR", "CHATS_DIR", "ACTIVE_PROJECT_ROOT",
                 "active_terminal_cwd", "_get_rag_engine", "_session_memory"):
        monkeypatch.setattr(workspace, name, getattr(workspace, name, None))
    workspace.configure(str(tmp_path / "relay"), project_root=str(tmp_path))
    assert call_record.configured_folder() == str(tmp_path / "relay" / "records")
    assert not (tmp_path / "relay").exists()  # nothing is made until a row is written


# ----------------------------------------------------------------------
# the summary command (R5)
# ----------------------------------------------------------------------

def _write_rows(folder: Path, day: str, rows: list[dict], tail: str = ""):
    with open(folder / ("tools-%s.jsonl" % day), "a", encoding="ascii") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")
        fh.write(tail)


def _row(tool, ms=1.0, is_error=False, size=5):
    return {"time": "t", "session": "s", "mode": "code", "model": "m",
            "provider": "p", "tool": tool, "ms": ms, "is_error": is_error,
            "size": size, "reason": ""}


def test_summary_empty_folder(tmp_path, capsys):
    assert call_record.main(["summary", "--folder", str(tmp_path)]) == 0
    assert "no records" in capsys.readouterr().out


def test_summary_missing_folder(tmp_path, capsys):
    code = call_record.main(["summary", "--folder", str(tmp_path / "nope")])
    assert code == 2
    assert "no such folder" in capsys.readouterr().out


def test_summary_skips_torn_line(tmp_path, capsys):
    _write_rows(tmp_path, "2026-11-21", [_row("grep"), _row("grep")],
                tail='{"tool": "grep", "ms": 1')
    assert call_record.main(["summary", "--folder", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "1 unreadable line" in out
    grep_line = [l for l in out.splitlines() if l.startswith("grep")][0]
    assert grep_line.split()[1] == "2"


def test_summary_large_folder(tmp_path):
    rows = [_row("t%d" % (i % 7), ms=float(i % 100), is_error=(i % 10 == 0))
            for i in range(100000)]
    _write_rows(tmp_path, "2026-11-20", rows[:50000])
    _write_rows(tmp_path, "2026-11-21", rows[50000:])
    table = call_record.summarize(str(tmp_path))
    assert sum(t["calls"] for t in table.tools) == 100000
    assert table.unreadable == 0 and table.files == 2


def test_summary_days_range(tmp_path, capsys):
    for bad in ("0", "-3", "366"):
        assert call_record.main(["summary", "--folder", str(tmp_path),
                                 "--days", bad]) == 2
        assert "from 1 to 365" in capsys.readouterr().out
    today = datetime.now().astimezone().date()
    _write_rows(tmp_path, today.strftime("%Y-%m-%d"), [_row("recent")])
    _write_rows(tmp_path, (today - timedelta(days=5)).strftime("%Y-%m-%d"),
                [_row("older")])
    assert call_record.main(["summary", "--folder", str(tmp_path),
                             "--days", "2"]) == 0
    out = capsys.readouterr().out
    assert "recent" in out and "older" not in out


def test_summary_table_columns(tmp_path, capsys):
    _write_rows(tmp_path, "2026-11-21",
                [_row("grep", ms=m, size=s) for m, s in
                 ((1.0, 10), (2.0, 20), (3.0, 30), (4.0, 40), (10.0, 50))]
                + [_row("bash", ms=5.0, is_error=True, size=7),
                   _row("bash", ms=7.0, size=9)])
    assert call_record.main(["summary", "--folder", str(tmp_path)]) == 0
    lines = capsys.readouterr().out.splitlines()
    header = lines[0]
    for column in ("tool", "calls", "errors", "error share", "asked", "median ms",
                   "p90 ms", "median size"):
        assert column in header
    body = [l.split() for l in lines[2:4]]
    assert body[0] == ["grep", "5", "0", "0%", "0", "3.00", "10.00", "30"]
    assert body[1] == ["bash", "2", "1", "50%", "0", "6.00", "7.00", "8"]


def test_summary_reason_not_a_string(tmp_path):
    """F2 summary: a hand-edited row whose reason is not a string is a plain
    call, never a crash of the asked / not-run lookups."""
    odd = dict(_row("grep"), reason=["permission_ask_user"])
    _write_rows(tmp_path, "2026-11-21", [odd])
    [grep] = call_record.summarize(str(tmp_path)).tools
    assert (grep["calls"], grep["asked"]) == (1, 0)
