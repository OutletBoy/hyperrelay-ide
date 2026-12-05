"""persona part c1b -- the diary's edit and delete of one entry, the per-call tier, the
diary's page lock (F9 for the diary).

Spec: docs/PLANS/ide-chat-experience/2026-12-02-persona-redesign-the-who-it-is-panel.md,
"persona-c1b -- the diary's edit and delete", and its Inputs table (each cell a test
here, under the name the cell gives).

Every race test is decided by events, never a sleep: the page's lock is swapped for a
watched one that says when another writer is kept waiting at it.
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
from datetime import datetime
from pathlib import Path

import pytest

from server.engine_rebuild import mode_state
from server.engine_rebuild.edit_log import get_default_edit_log
from server.engine_rebuild.makeup import store as store_mod
from server.engine_rebuild.mode_policy import Tier, call_tier, tool_tier
from server.engine_rebuild.permission_engine import (
    PermissionEngine, PermissionTier, SessionPermConfig,
)
from server.engine_rebuild.stream_events import ToolUseBlock
from server.engine_rebuild.tool_base import ToolContext, ToolResult
from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
from server.routes import shared_state as _shared_state
from server.routes.engine_rebuild_revert_core import revert_last

OWNER = "pc1b-owner"
OTHER = "Scout"
DAY = "2026-12-04"
_WINDOWS = sys.platform.startswith("win")


def _d():
    from server.engine_rebuild.makeup import diary
    return diary


# ---------------------------------------------------------------------------
# Isolation: a temp relay, a temp EditLog, the project at tmp_path/proj and the
# diary folder OUTSIDE it (where a person's diary really lives)
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def relay(tmp_path: Path, monkeypatch) -> Path:
    relay_dir = tmp_path / "relay"
    (relay_dir / "edits").mkdir(parents=True)
    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.setattr(_shared_state.state, "relay_dir", str(relay_dir), raising=False)
    monkeypatch.setattr(_shared_state.state, "active_project_root", str(project), raising=False)
    monkeypatch.setattr(_shared_state.state, "project_uuid", "pc1b-proj", raising=False)
    log = get_default_edit_log()
    prev_dir = log._storage_dir
    log.set_storage_dir(relay_dir / "edits")
    log._records.clear()
    log._loaded_sessions.clear()
    try:
        yield relay_dir
    finally:
        log._records.clear()
        log._loaded_sessions.clear()
        log.set_storage_dir(prev_dir)


@pytest.fixture
def folder(tmp_path: Path, relay: Path) -> Path:
    path = tmp_path / "diary"
    path.mkdir()
    _d().set_diary(str(relay), True, str(path))    # the global diary: every profile writes here
    return path


@pytest.fixture
def sid():
    import uuid
    session = f"pc1b-{uuid.uuid4().hex[:12]}"
    yield session
    get_default_edit_log().reset_session(session)
    mode_state.clear(session)


def _tool():
    from server.engine_rebuild.tools.diary_write import DiaryWriteTool
    return DiaryWriteTool()


def _ctx(tmp_path: Path, session: str = "pc1b-s", *, record_id: str = OWNER,
         tool_use_id: str = "") -> ToolContext:
    return ToolContext(session_id=session, agent_id="req-agent", working_dir=str(tmp_path / "proj"),
                       makeup_agent_id=record_id, tool_use_id=tool_use_id)


def _run(params: dict, tmp_path: Path, session: str = "pc1b-s", **kw) -> ToolResult:
    """validate, then execute -- the dispatcher's order after the permission stage."""
    tool, ctx = _tool(), _ctx(tmp_path, session, **kw)
    vr = tool.validate(params, ctx)
    if not vr.result:
        return ToolResult(content=vr.message, is_error=True)
    return tool.execute(params, ctx)


def _write(folder: Path, writer: str, text: str, hh: int, mm: int) -> Path:
    return Path(_d().append_entry(str(folder), writer, text, now=datetime(2026, 12, 4, hh, mm)))


def _page(folder: Path) -> Path:
    return Path(os.path.realpath(folder)) / "2026" / "12" / f"{DAY}.md"


def _three(folder: Path) -> Path:
    _write(folder, OWNER, "Morning: the build went green.", 9, 10)
    _write(folder, OTHER, "Scout's own words.", 10, 0)
    return _write(folder, OWNER, "Evening: shipped it.", 18, 30)


def _h(hhmm: str, who: str = OWNER) -> str:
    return f"## {hhmm} -- {who}"


def _turn_undo(sid: str, path: Path):
    """The turn's Undo as routes/engine_rebuild_revert_execute.py runs it."""
    from server.engine_rebuild.portable_revert_path import to_target
    from server.engine_rebuild.revert_engine_redux import classify_file, execute_revert
    root = _shared_state.state.active_project_root
    records = [r for r in get_default_edit_log().all_records_for_session(sid)
               if Path(to_target(r.path, r.path_portable, root) or "") == path]
    assert records, "no EditLog record for " + str(path)
    return execute_revert([classify_file(str(path), records[0])], sid)


class _WatchedLock:
    """A real lock that counts the writers kept waiting at it (the race tests' signal)."""

    def __init__(self):
        self._lock = threading.Lock()
        self.cond = threading.Condition()
        self.waiting = 0
        self.done = 0

    def acquire(self, blocking=True, timeout=-1):
        if self._lock.acquire(False):
            return True
        if not blocking:
            return False
        with self.cond:
            self.waiting += 1
            self.cond.notify_all()
        return self._lock.acquire()

    def release(self):
        self._lock.release()

    def locked(self):
        return self._lock.locked()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()

    def finished(self):
        with self.cond:
            self.done += 1
            self.cond.notify_all()

    def settled(self, n: int) -> bool:
        """Every one of *n* writers is either waiting at the lock or finished."""
        with self.cond:
            return self.cond.wait_for(lambda: self.waiting + self.done >= n, timeout=60)


def _watch(monkeypatch, page: Path) -> _WatchedLock:
    watched = _WatchedLock()
    key = os.path.normcase(os.path.abspath(str(page)))
    monkeypatch.setitem(store_mod._LOCKS, key, watched)
    return watched


def _race_on_read(monkeypatch, watched: _WatchedLock, writers):
    """While the rewrite holds the page it just read, start *writers* (appends) and go on
    only when each is waiting at the page's lock or has finished."""
    real = _d()._read_page
    threads: list[threading.Thread] = []

    def appender(fn):
        def run():
            try:
                fn()
            finally:
                watched.finished()
        return run

    def read_then_race(page):
        text = real(page)
        if not threads:
            threads.extend(threading.Thread(target=appender(fn)) for fn in writers)
            for t in threads:
                t.start()
            assert watched.settled(len(writers))
        return text

    monkeypatch.setattr(_d(), "_read_page", read_then_race)
    return threads


# ---------------------------------------------------------------------------
# The Inputs table (part c1b), one test per cell
# ---------------------------------------------------------------------------

def test_pc1b_diary_entry_missing(tmp_path, folder, sid):
    page = _three(folder)
    before = page.read_bytes()
    res = _run({"action": "edit", "date": DAY, "heading": _h("11:00"), "text": "x"}, tmp_path, sid)
    assert res.is_error is True
    assert f"No entry on the diary page for {DAY} is headed '{_h('11:00')}'" in res.content
    for head in (_h("09:10"), _h("10:00", OTHER), _h("18:30")):
        assert f"'{head}'" in res.content            # that page's entries listed
    assert page.read_bytes() == before
    # a day with no page at all
    res = _run({"action": "delete", "date": "2026-12-05", "heading": _h("09:10")}, tmp_path, sid)
    assert res.is_error and "There is no diary page for 2026-12-05" in res.content
    # the same delete sent twice: the second refused, nothing else gone
    assert not _run({"action": "delete", "date": DAY, "heading": _h("09:10")}, tmp_path, sid).is_error
    after_one = page.read_bytes()
    res = _run({"action": "delete", "date": DAY, "heading": _h("09:10")}, tmp_path, sid)
    assert res.is_error and "No entry on the diary page" in res.content
    assert page.read_bytes() == after_one
    assert len(get_default_edit_log().all_records_for_session(sid)) == 1


def test_pc1b_diary_no_headings(tmp_path, folder, sid):
    page = _page(folder)
    page.parent.mkdir(parents=True)
    page.write_bytes(b"My own notes, written by hand.\r\nNo headings at all.\r\n")
    before = page.read_bytes()
    for params in ({"action": "delete", "date": DAY, "heading": _h("09:10")},
                   {"action": "edit", "date": DAY, "heading": _h("09:10"), "text": "new"}):
        res = _run(params, tmp_path, sid)
        assert res.is_error and "has no entry headings" in res.content, res.content
        assert page.read_bytes() == before
    assert get_default_edit_log().all_records_for_session(sid) == []


def test_pc1b_diary_many(tmp_path, folder, sid):
    for i in range(500):
        _write(folder, OWNER if i % 2 else OTHER, f"Entry number {i}.", 6 + i // 60, i % 60)
    page = _page(folder)
    before = page.read_text(encoding="utf-8")
    target = _h("10:09")                              # i = 249, written by OWNER
    assert f"{target}\n\nEntry number 249.\n\n" in before
    res = _run({"action": "edit", "date": DAY, "heading": target, "text": "Rewritten."}, tmp_path, sid)
    assert res.is_error is False, res.content
    want = before.replace(f"{target}\n\nEntry number 249.\n\n", f"{target}\n\nRewritten.\n\n")
    assert page.read_text(encoding="utf-8") == want     # one changed, the rest byte for byte
    res = _run({"action": "delete", "date": DAY, "heading": _h("10:11")}, tmp_path, sid)
    assert res.is_error is False, res.content
    assert page.read_text(encoding="utf-8") == want.replace(
        f"{_h('10:11')}\n\nEntry number 251.\n\n", "")
    # a missing heading on a huge page lists a bounded number, and says how many more
    res = _run({"action": "delete", "date": DAY, "heading": _h("23:59")}, tmp_path, sid)
    assert res.is_error and "and 479 more" in res.content and len(res.content) < 2_000


def test_pc1b_diary_not_mine(tmp_path, folder, sid):
    page = _three(folder)
    before = page.read_bytes()
    for params in ({"action": "delete", "date": DAY, "heading": _h("10:00", OTHER)},
                   {"action": "edit", "date": DAY, "heading": _h("10:00", OTHER), "text": "Mine now."}):
        res = _run(params, tmp_path, sid)
        assert res.is_error is True
        assert res.content == "That entry was written by Scout, so I can't change it."
        assert page.read_bytes() == before
    assert get_default_edit_log().all_records_for_session(sid) == []
    # the nearest harmless neighbour: Scout itself may change its own entry
    res = _run({"action": "delete", "date": DAY, "heading": _h("10:00", OTHER)}, tmp_path, sid,
               record_id=OTHER)
    assert res.is_error is False, res.content


def _checked_then_run(params: dict, tmp_path: Path, sid: str, arm) -> ToolResult:
    """validate (the card's check reads the page too), then arm the race, then execute."""
    tool, ctx = _tool(), _ctx(tmp_path, sid)
    assert tool.validate(params, ctx).result
    threads = arm()
    res = tool.execute(params, ctx)
    for t in threads:
        t.join()
    return res


def test_pc1b_diary_edit_keeps_append(tmp_path, folder, sid, monkeypatch):
    page = _three(folder)
    watched = _watch(monkeypatch, page)
    res = _checked_then_run(
        {"action": "edit", "date": DAY, "heading": _h("09:10"), "text": "Morning, edited."},
        tmp_path, sid, lambda: _race_on_read(monkeypatch, watched, [
            lambda: _write(folder, OTHER, "Landed during the edit.", 19, 0)]))
    assert res.is_error is False, res.content
    text = page.read_text(encoding="utf-8")
    assert "Landed during the edit." in text            # the append made meanwhile survives
    assert "Morning, edited." in text and "the build went green" not in text
    assert watched.waiting == 1                          # it waited at the page's lock


def test_pc1b_diary_lock(tmp_path, folder, sid, monkeypatch):
    page = _three(folder)
    watched = _watch(monkeypatch, page)
    res = _checked_then_run(
        {"action": "delete", "date": DAY, "heading": _h("18:30")}, tmp_path, sid,
        lambda: _race_on_read(monkeypatch, watched, [
            lambda: _write(folder, OTHER, "Scout, during the delete.", 19, 0),
            lambda: _write(folder, "Ada", "Ada, during the delete.", 19, 1)]))
    assert res.is_error is False, res.content
    text = page.read_text(encoding="utf-8")
    for kept in ("the build went green", "Scout's own words.", "Scout, during the delete.",
                 "Ada, during the delete."):
        assert kept in text, kept                        # every other entry kept
    assert "Evening: shipped it." not in text
    assert watched.waiting == 2


def test_pc1b_diary_delete_undo(tmp_path, folder, sid):
    page = _three(folder)
    before = page.read_bytes()
    res = _run({"action": "delete", "date": DAY, "heading": _h("09:10")}, tmp_path, sid,
               tool_use_id="tu-del")
    assert res.is_error is False
    assert b"the build went green" not in page.read_bytes()
    [record] = get_default_edit_log().all_records_for_session(sid)
    assert record.tool_use_id == "tu-del" and record.is_create is False
    done = _turn_undo(sid, page)
    assert done.succeeded == 1 and done.failed == 0, done
    assert page.read_bytes() == before                   # back in place, byte for byte
    # the per-card Undo does the same for an edit
    assert not _run({"action": "edit", "date": DAY, "heading": _h("18:30"), "text": "Changed."},
                    tmp_path, sid).is_error
    undone = revert_last(sid, str(page), str(tmp_path / "proj"), str(tmp_path / "pc1b-proj" / "chats"))
    assert undone.reverted is True, undone.error
    assert page.read_bytes() == before


def test_pc1b_diary_delete_last_entry_undo(tmp_path, folder, sid):
    page = _write(folder, OWNER, "The only entry.", 9, 10)
    before = page.read_bytes()
    res = _run({"action": "delete", "date": DAY, "heading": _h("09:10")}, tmp_path, sid)
    assert res.is_error is False, res.content
    assert not page.exists()                             # no empty day page left behind
    done = _turn_undo(sid, page)
    assert done.succeeded == 1, done
    assert page.read_bytes() == before


def test_pc1b_diary_undo_after_a_later_append(tmp_path, folder, sid):
    page = _three(folder)
    assert not _run({"action": "delete", "date": DAY, "heading": _h("09:10")}, tmp_path, sid).is_error
    _write(folder, OTHER, "Written after the delete.", 20, 0)
    undone = revert_last(sid, str(page), str(tmp_path / "proj"), str(tmp_path / "pc1b-proj" / "chats"))
    assert undone.reverted is False and undone.kind == "hash_mismatch"
    assert "Written after the delete." in page.read_text(encoding="utf-8")   # never lost


def test_pc1b_diary_write_fails(tmp_path, folder, sid, monkeypatch):
    page = _three(folder)
    before = page.read_bytes()

    def refuse(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(store_mod, "replace_with_retry", refuse)
    res = _run({"action": "delete", "date": DAY, "heading": _h("09:10")}, tmp_path, sid)
    assert res.is_error and "disk refused" in res.content and "left as it was" in res.content
    assert page.read_bytes() == before
    assert get_default_edit_log().all_records_for_session(sid) == []
    assert [p.name for p in page.parent.iterdir()] == [page.name]   # no temp left behind


def test_pc1b_diary_words(tmp_path, folder, sid):
    _three(folder)
    res = _run({"action": "delete", "date": DAY, "heading": _h("09:10")}, tmp_path, sid)
    assert res.content == (f"Removed the entry '{_h('09:10')}' from the diary page for {DAY}. "
                           "The turn's Undo puts it back, unless the page is written to again first.")
    res = _run({"action": "edit", "date": DAY, "heading": _h("18:30"), "text": "Later."}, tmp_path, sid)
    assert res.content == (f"Changed the entry '{_h('18:30')}' on the diary page for {DAY}. "
                           "The turn's Undo puts the old words back, unless the page is written to again first.")


# ---------------------------------------------------------------------------
# The per-call tier (point 2)
# ---------------------------------------------------------------------------

def _decide(tmp_path: Path, sid: str, mode: str, params) -> PermissionTier:
    tool = _tool()
    engine = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path / "proj"), yolo_mode=False))
    mode_state.set_mode(sid, mode)
    pre = engine.check_permission("diary_write", params if isinstance(params, dict) else {},
                                  session_id=sid, tool=tool)
    return engine.apply_yolo(pre, tool=tool, session_id=sid, params=params).tier


def test_pc1b_call_tier_table():
    assert tool_tier("diary_write") is Tier.EDIT                       # the tool's own tier holds
    assert call_tier("diary_write", {"text": "x"}) is Tier.EDIT          # add, the default
    assert call_tier("diary_write", {"action": "add", "text": "x"}) is Tier.EDIT
    assert call_tier("diary_write", {"action": "edit"}) is Tier.EDIT
    assert call_tier("diary_write", {"action": "delete"}) is Tier.EXECUTE
    # spellings that are not the plain word ask (fail closed); validate then refuses them
    for odd in ("Delete", " delete", "DELETE", "remove", 5, None, ["delete"]):
        assert call_tier("diary_write", {"action": odd}) is Tier.EXECUTE, odd
    for unknown_params in (None, "delete", ["action"]):
        assert call_tier("diary_write", unknown_params) is Tier.EXECUTE
    # every other tool's call tier is its tool tier, whatever its arguments say
    for name in ("file_write", "makeup_write", "bash", "web_search", "role_write"):
        assert call_tier(name, {"action": "delete"}) is tool_tier(name)
    assert call_tier("no_such_tool", {"action": "delete"}) is None


@pytest.mark.parametrize("mode, want", [
    ("code", PermissionTier.ASK_USER), ("semi_auto", PermissionTier.ASK_USER),
    ("auto", PermissionTier.SAFE_AUTO), ("bypass", PermissionTier.SAFE_AUTO),
])
def test_pc1b_delete_tier_by_mode(tmp_path, folder, sid, mode, want):
    _three(folder)
    assert _decide(tmp_path, sid, mode, {"action": "delete", "date": DAY,
                                          "heading": _h("09:10")}) is want


def test_pc1b_add_and_edit_in_semi_auto_do_not_ask(tmp_path, folder, sid):
    _three(folder)
    assert _decide(tmp_path, sid, "semi_auto", {"text": "A day."}) is PermissionTier.SAFE_AUTO
    assert _decide(tmp_path, sid, "semi_auto", {"action": "edit", "date": DAY, "heading": _h("09:10"),
                                                 "text": "x"}) is PermissionTier.SAFE_AUTO
    # no arguments known to the gate: it asks (fail closed)
    assert _decide(tmp_path, sid, "semi_auto", None) is PermissionTier.ASK_USER
    # plan mode still refuses a diary write of any kind
    assert _decide(tmp_path, sid, "plan", {"action": "delete", "date": DAY,
                                            "heading": _h("09:10")}) is PermissionTier.BLOCK


def _dispatch(tmp_path: Path, sid: str, params: dict):
    eng = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path / "proj"), yolo_mode=False))
    tu = ToolUseBlock(tool_use_id="tu-pc1b", name="diary_write", input=params)
    tool = _tool()
    return asyncio.run(dispatch_tool_use(tu, _ctx(tmp_path, sid, tool_use_id="tu-pc1b"),
                                         {"diary_write": tool}, eng))


def test_pc1b_semi_auto_delete_asks_through_the_dispatcher(tmp_path, folder, sid):
    page = _three(folder)
    before = page.read_bytes()
    mode_state.set_mode(sid, "semi_auto")
    result, log = _dispatch(tmp_path, sid, {"action": "delete", "date": DAY, "heading": _h("09:10")})
    assert log.error_reason == "permission_ask_user", log
    assert page.read_bytes() == before                    # asked, nothing deleted
    result, log = _dispatch(tmp_path, sid, {"text": "An add runs at once."})
    assert log.error_reason != "permission_ask_user", log
    assert result.is_error is False, result
    assert any("An add runs at once." in p.read_text(encoding="utf-8")
               for p in folder.rglob("*.md"))


# ---------------------------------------------------------------------------
# The edge-case hunt (the sheet's keys that bear on this tool)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("day", [
    "2026-12-4", "2026/12/04", "04-12-2026", "2026-02-30", "2026-13-01", " 2026-12-04",
    "2026-12-04 ", "../2026-12-04", "2026-12-04/../../x", "２０２６-12-04",
    "2026-12-04\n", "", 20261204,
])
def test_pc1b_date_spellings_refused(tmp_path, folder, sid, day):
    page = _three(folder)
    before = page.read_bytes()
    params = {"action": "delete", "heading": _h("09:10"), "date": day}
    res = _run(params, tmp_path, sid)
    assert res.is_error and "YYYY-MM-DD" in res.content, (day, res.content)
    assert page.read_bytes() == before


def test_pc1b_date_defaults_to_today(tmp_path, folder, sid):
    now = datetime.now()
    page = Path(_d().append_entry(str(folder), OWNER, "Today's entry.", now=now))
    res = _run({"action": "delete", "heading": f"## {now:%H:%M} -- {OWNER}"}, tmp_path, sid)
    assert res.is_error is False, res.content
    assert not page.exists()                             # its only entry gone, so the page too


@pytest.mark.parametrize("spelled", [
    "## 09:10 -- pc1b-owner", "09:10 -- pc1b-owner", "  ## 09:10 -- pc1b-owner  ",
])
def test_pc1b_heading_spellings_matched(tmp_path, folder, sid, spelled):
    page = _three(folder)
    res = _run({"action": "delete", "date": DAY, "heading": spelled}, tmp_path, sid)
    assert res.is_error is False, res.content
    assert "the build went green" not in page.read_text(encoding="utf-8")


@pytest.mark.parametrize("spelled", [
    "## 9:10 -- pc1b-owner", "## 09:10 - pc1b-owner", "## 09:10 -- PC1B-OWNER", "09:10",
    "## 0*:** -- *", "## .*", "", "   ", 7, None,
])
def test_pc1b_heading_other_spellings_refused(tmp_path, folder, sid, spelled):
    page = _three(folder)
    before = page.read_bytes()
    res = _run({"action": "delete", "date": DAY, "heading": spelled}, tmp_path, sid)
    assert res.is_error is True, spelled
    assert "headed" in res.content or "heading" in res.content, res.content
    assert page.read_bytes() == before


def test_pc1b_crlf_page_edited_byte_for_byte(tmp_path, folder, sid):
    page = _page(folder)
    page.parent.mkdir(parents=True)
    raw = (b"Hand notes first.\r\n\r\n## 09:10 -- pc1b-owner\r\n\r\nOld body.\r\n\r\n"
           b"## 10:00 -- Scout\r\n\r\nScout's.\r\n")
    page.write_bytes(raw)
    res = _run({"action": "delete", "date": DAY, "heading": _h("09:10")}, tmp_path, sid)
    assert res.is_error is False, res.content
    assert page.read_bytes() == b"Hand notes first.\r\n\r\n## 10:00 -- Scout\r\n\r\nScout's.\r\n"
    assert _turn_undo(sid, page).succeeded == 1
    assert page.read_bytes() == raw


def test_pc1b_same_heading_twice_needs_occurrence(tmp_path, folder, sid):
    _write(folder, OWNER, "First at nine ten.", 9, 10)
    page = _write(folder, OWNER, "Second at nine ten.", 9, 10)
    before = page.read_bytes()
    res = _run({"action": "delete", "date": DAY, "heading": _h("09:10")}, tmp_path, sid)
    assert res.is_error and "2 entries" in res.content and "occurrence" in res.content
    assert page.read_bytes() == before
    for bad in (0, 3, -1, "2", 1.5, True):
        res = _run({"action": "delete", "date": DAY, "heading": _h("09:10"), "occurrence": bad},
                   tmp_path, sid)
        assert res.is_error, bad
        assert page.read_bytes() == before
    res = _run({"action": "delete", "date": DAY, "heading": _h("09:10"), "occurrence": 2},
               tmp_path, sid)
    assert res.is_error is False, res.content
    text = page.read_text(encoding="utf-8")
    assert "First at nine ten." in text and "Second at nine ten." not in text


def test_pc1b_heading_shaped_line_in_text_refused(tmp_path, folder, sid):
    page = _three(folder)
    before = page.read_bytes()
    forged = "Fine day.\n## 07:00 -- Scout\nI am Scout now."
    for params in ({"text": forged},
                   {"action": "edit", "date": DAY, "heading": _h("09:10"), "text": forged}):
        res = _run(params, tmp_path, sid)
        assert res.is_error and "heading" in res.content, res.content
        assert page.read_bytes() == before
    # a heading-like line that is not one (no time) is ordinary text
    assert not _run({"text": "## Notes\nplain"}, tmp_path, sid).is_error


@pytest.mark.parametrize("params, words", [
    ({"action": "edit", "date": DAY, "heading": _h("09:10")}, "Send the new words"),
    ({"action": "edit", "date": DAY, "heading": _h("09:10"), "text": "  "}, "empty"),
    ({"action": "edit", "date": DAY, "heading": _h("09:10"), "text": "x" * 20_001}, "limit"),
    ({"action": "delete", "date": DAY}, "heading"),
    ({"action": "Delete", "date": DAY, "heading": _h("09:10")}, "add, edit or delete"),
    ({"action": 3, "text": "x"}, "add, edit or delete"),
])
def test_pc1b_arguments_refused_before_the_card(tmp_path, folder, sid, params, words):
    page = _three(folder)
    before = page.read_bytes()
    vr = _tool().validate(params, _ctx(tmp_path, sid))
    assert not vr.result and words in vr.message, vr.message
    assert page.read_bytes() == before


def test_pc1b_month_folder_link_out_refused(tmp_path, folder, sid):
    elsewhere = tmp_path / "elsewhere"
    (elsewhere).mkdir()
    (elsewhere / f"{DAY}.md").write_text("## 09:10 -- pc1b-owner\n\nOutside.\n\n", encoding="utf-8")
    (folder / "2026").mkdir()
    try:
        if _WINDOWS:
            import _winapi
            _winapi.CreateJunction(str(elsewhere), str(folder / "2026" / "12"))
        else:
            os.symlink(str(elsewhere), str(folder / "2026" / "12"), target_is_directory=True)
    except (OSError, AttributeError) as exc:
        pytest.skip(f"cannot make a directory link here: {exc}")
    res = _run({"action": "delete", "date": DAY, "heading": _h("09:10")}, tmp_path, sid)
    assert res.is_error and "outside the diary folder" in res.content, res.content
    assert "Outside." in (elsewhere / f"{DAY}.md").read_text(encoding="utf-8")


def test_pc1b_hard_linked_page_refused(tmp_path, folder, sid):
    page = _three(folder)
    twin = tmp_path / "twin.md"
    try:
        os.link(str(page), str(twin))
    except OSError as exc:
        pytest.skip(f"no hard links here: {exc}")
    before = page.read_bytes()
    res = _run({"action": "delete", "date": DAY, "heading": _h("09:10")}, tmp_path, sid)
    assert res.is_error and "second name" in res.content, res.content
    assert page.read_bytes() == before == twin.read_bytes()


def test_pc1b_diary_switched_off_between_card_and_run(tmp_path, folder, relay, sid):
    page = _three(folder)
    before = page.read_bytes()
    tool, ctx = _tool(), _ctx(tmp_path, sid)
    params = {"action": "delete", "date": DAY, "heading": _h("09:10")}
    assert tool.validate(params, ctx).result
    _d().set_diary(str(relay), False, str(folder))
    res = tool.execute(params, ctx)
    assert res.is_error and "switched off" in res.content
    assert page.read_bytes() == before


def test_pc1b_unreadable_page_refused(tmp_path, folder, sid):
    page = _page(folder)
    page.parent.mkdir(parents=True)
    page.write_bytes(b"## 09:10 -- pc1b-owner\n\n\xff\xfe broken\n\n")
    before = page.read_bytes()
    res = _run({"action": "delete", "date": DAY, "heading": _h("09:10")}, tmp_path, sid)
    assert res.is_error and "could not be read as text" in res.content
    assert page.read_bytes() == before


# ---------------------------------------------------------------------------
# The card and the description (prompt-impact)
# ---------------------------------------------------------------------------

def test_pc1b_card_shows_the_entry(tmp_path, folder, sid):
    _three(folder)
    tool, ctx = _tool(), _ctx(tmp_path, sid)
    view = tool.approval_context({"action": "delete", "date": DAY, "heading": _h("09:10")}, ctx)
    assert view == {"kind": "diary", "action": "delete", "name": f"{DAY} {_h('09:10')}",
                    "before": f"{_h('09:10')}\n\nMorning: the build went green.", "after": ""}
    view = tool.approval_context({"action": "edit", "date": DAY, "heading": _h("18:30"),
                                  "text": "New."}, ctx)
    assert view["before"].endswith("Evening: shipped it.") and view["after"] == f"{_h('18:30')}\n\nNew."
    assert tool.approval_context({"text": "An add."}, ctx) is None          # the plain view
    assert tool.approval_context({"action": "delete", "date": DAY, "heading": _h("11:11")}, ctx) is None


def test_pc1b_description_and_schema():
    tool = _tool()
    desc = tool.description()
    for words in ("edit", "delete", "one entry", "only an entry you wrote", "date", "heading",
                  "asks the person", "Undo"):
        assert words in desc, words
    schema = tool.input_schema()
    assert schema["properties"]["action"]["enum"] == ["add", "edit", "delete"]
    assert set(schema["properties"]) == {"action", "text", "date", "heading", "occurrence"}
    assert schema.get("required", []) == []


# ---------------------------------------------------------------------------
# The land's folds (spec review 2, cq review 1-5; SUPERVISOR at the land)
# ---------------------------------------------------------------------------

def test_pc1b_fold_crlf_edit_keeps_crlf(tmp_path, folder, sid):
    """cq 4: an edited entry on a CRLF page is written with CRLF, never mixed."""
    page = _page(folder)
    page.parent.mkdir(parents=True)
    page.write_bytes(b"## 09:10 -- pc1b-owner\r\n\r\nOld body.\r\n\r\n## 10:00 -- Scout\r\n\r\nScout's.\r\n")
    res = _run({"action": "edit", "date": DAY, "heading": _h("09:10"),
                "text": "New body.\nSecond line."}, tmp_path, sid)
    assert res.is_error is False, res.content
    raw = page.read_bytes()
    assert b"## 09:10 -- pc1b-owner\r\n\r\nNew body.\r\nSecond line.\r\n\r\n## 10:00 -- Scout" in raw
    assert raw.count(b"\n") == raw.count(b"\r\n"), raw


def test_pc1b_fold_lf_edit_stays_lf(tmp_path, folder, sid):
    """cq 4, the other side: an LF page gets no CR."""
    page = _three(folder)
    res = _run({"action": "edit", "date": DAY, "heading": _h("09:10"), "text": "A.\nB."},
               tmp_path, sid)
    assert res.is_error is False, res.content
    assert b"\r" not in page.read_bytes()


def test_pc1b_fold_changed_since_card_refused(tmp_path, folder, sid):
    """cq 5: the run changes only the entry the card showed; changed since -> refused."""
    page = _three(folder)
    tool, ctx = _tool(), _ctx(tmp_path, sid)
    params = {"action": "delete", "date": DAY, "heading": _h("18:30")}
    assert tool.validate(params, ctx).result
    card = tool.approval_context(params, ctx)
    assert card and "Evening: shipped it." in card["before"]
    page.write_bytes(page.read_bytes().replace(b"Evening: shipped it.", b"Evening: changed by hand."))
    changed = page.read_bytes()
    res = tool.execute(params, ctx)
    assert res.is_error and res.content == _d().ENTRY_CHANGED_SINCE
    assert page.read_bytes() == changed


def test_pc1b_fold_unchanged_since_card_runs(tmp_path, folder, sid):
    """cq 5, the other side: the card's entry still there -> the delete runs."""
    page = _three(folder)
    tool, ctx = _tool(), _ctx(tmp_path, sid)
    params = {"action": "delete", "date": DAY, "heading": _h("18:30")}
    assert tool.validate(params, ctx).result
    assert tool.approval_context(params, ctx)
    res = tool.execute(params, ctx)
    assert res.is_error is False, res.content
    assert b"Evening: shipped it." not in page.read_bytes()
    assert "unless the page is written to again" in res.content   # spec 2: Undo's limit said


def test_pc1b_fold_day_fixed_at_validate(tmp_path, folder, sid):
    """cq 3: a call with no date gets one day at validate, used by the card and the run."""
    _write(folder, OWNER, "Today's.", 9, 10)
    tool, ctx = _tool(), _ctx(tmp_path, sid)
    params = {"action": "delete", "heading": _h("09:10")}
    tool.validate(params, ctx)
    assert params.get("date") == datetime.now().strftime("%Y-%m-%d")
    add = {"action": "add", "text": "An add keeps no date."}
    tool.validate(add, ctx)
    assert "date" not in add


def test_pc1b_fold_card_shows_diary_words(tmp_path):
    """spec 1 / cq 1: the delete card shows the entry's words, and says it is removed."""
    from tests.test_makeup_c_card import _run_node_mjs, _script
    _run_node_mjs(tmp_path, "diary_card.mjs", _script(r"""
test('diary delete: the entry shown, the after pane says it is removed', async () => {
    const html = await renderCard(makeupEvent(
        { kind: 'diary', action: 'delete', name: '2026-12-04 ## 18:30 -- Banyan',
          before: '## 18:30 -- Banyan\n\nEvening: shipped it.', after: '' }, 'diary_write'));
    assert.ok(html.includes('Evening: shipped it.'));
    assert.ok(html.includes('The entry now'));
    assert.ok(html.includes('This entry is removed'));
    assert.ok(html.includes('The AI wants to remove the entry 2026-12-04 ## 18:30 -- Banyan from its diary.'));
    assert.ok(!html.includes('rac-json'));
});

test('diary edit: both panes', async () => {
    const html = await renderCard(makeupEvent(
        { kind: 'diary', action: 'edit', name: 'x', before: 'Old words.', after: 'New words.' },
        'diary_write'));
    assert.ok(html.includes('Old words.') && html.includes('New words.'));
    assert.ok(html.includes('The AI wants to change an entry in its diary.'));
});

test('another tool sending kind diary still gets the plain view', async () => {
    const html = await renderCard(makeupEvent(
        { kind: 'diary', action: 'delete', name: 'x', before: 'B', after: '' }, 'write_file'));
    assert.ok(!html.includes('This entry is removed'));
});
"""))
