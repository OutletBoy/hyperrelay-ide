"""toolsfirst S2 shellrecord -- what a shell command changes can be undone safely, and a
secret file never enters the undo record.

Plan: docs/PLANS/ide-product/2026-12-02-toolsfirst-the-ides-tools-work-like-claude-codes.md
(S2 and its Inputs table; every test name below is a cell of that table, plus the
input-spelling keys of the dispatch's review). Workspaces are built in tmp_path; the secret
files here are made by the tests and hold nothing.
"""
from __future__ import annotations

import logging
import os
import shutil
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from server.engine_rebuild import ide_write_ledger, timeout_config
from server.engine_rebuild.edit_log import EditLog, get_default_edit_log
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools import bash_mutation_recorder as bmr
from server.engine_rebuild.tools import search_walk
from server.engine_rebuild.tools.bash_mutation_recorder import BashMutationRecorder
from server.engine_rebuild.tools.bash_tool import BashTool
from server.engine_rebuild.tools.powershell_tool import PowerShellTool, _pwsh_executable
from server.engine_rebuild.tools.repl_tool import ReplTool

SESSION = "s-shellrecord"
OLD = time.time() - 86_400          # a day ago: outside the recorder's "just written" window


def _old(path: Path) -> None:
    os.utime(path, (OLD, OLD))


def _write_old(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    _old(path)
    return path


def _recorder(root: Path, log: EditLog, **kw) -> BashMutationRecorder:
    rec = BashMutationRecorder(str(root), SESSION, edit_log=log, tool_use_id="tu-sr", **kw)
    rec.capture_pre()
    return rec


def _names(log: EditLog) -> list[str]:
    return [Path(r.path).name for r in log.all_records_for_session(SESSION)]


def _notes(rec: BashMutationRecorder) -> str:
    return "\n".join(rec.notes())


class _Reads:
    """Counts the recorder's file reads, by path name, from the moment it is armed."""

    def __init__(self, monkeypatch):
        self.names: list[str] = []
        self.armed = False
        real = bmr._read_bytes

        def spy(path):
            if self.armed:
                self.names.append(Path(path).name)
            return real(path)
        monkeypatch.setattr(bmr, "_read_bytes", spy)


class _Cancel:
    def __init__(self):
        self.cancelled = False


class _StopAfter:
    """Stop that turns on after *n* looks: pressed part-way through a walk."""

    def __init__(self, n: int):
        self.n = n

    @property
    def cancelled(self) -> bool:
        self.n -= 1
        return self.n < 0


def _ctx(root: Path, session: str, **kw) -> ToolContext:
    return ToolContext(session_id=session, agent_id="a1", working_dir=str(root), **kw)


@pytest.fixture
def default_log():
    log = get_default_edit_log()
    sessions = []

    def session(name: str) -> str:
        sid = f"sr-{name}-{os.getpid()}"
        log._records.pop(sid, None)
        sessions.append(sid)
        return sid
    yield log, session
    for sid in sessions:
        log._records.pop(sid, None)


def _link(link: Path, target: Path, *, folder: bool) -> None:
    """A symlink, or on Windows without the right a junction (folders only)."""
    try:
        os.symlink(target, link, target_is_directory=folder)
        return
    except (OSError, NotImplementedError):
        pass
    if folder and sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
        return
    pytest.skip("this machine can make neither a symlink nor a junction")


# ---------------------------------------------------------------------------
# The workspace walk around a shell call
# ---------------------------------------------------------------------------

def test_sr_walk_comes_from_search_walk(tmp_path, monkeypatch):
    _write_old(tmp_path / "a.txt", "a")
    calls = []
    real = search_walk.walk

    def spy(*a, **kw):
        calls.append(kw)
        return real(*a, **kw)
    monkeypatch.setattr(search_walk, "walk", spy)
    rec = _recorder(tmp_path, EditLog())
    rec.commit_post()
    assert len(calls) == 2, "both walks take their files from search_walk"
    assert all(kw.get("candidates") is not None and kw.get("confined") is True for kw in calls)


def test_sr_root_gone(tmp_path):
    work = tmp_path / "work"
    _write_old(work / "a.txt", "alpha")
    _write_old(work / "sub" / "b.txt", "beta")
    log = EditLog()
    rec = _recorder(work, log)
    shutil.rmtree(work)
    assert rec.commit_post() == 2
    records = log.all_records_for_session(SESSION)
    assert sorted(r.operation for r in records) == ["delete", "delete"]
    assert sorted(r.pre_content for r in records) == ["alpha", "beta"]


def test_sr_file_changing_while_hashed(tmp_path, monkeypatch):
    target = _write_old(tmp_path / "log.txt", "line 1\n")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    target.write_text("line 1\nline 2\n", encoding="utf-8")   # the command's write
    real = bmr._read_bytes

    def still_writing(path):
        data = real(path)
        if Path(path).name == "log.txt":          # another line lands while it is read
            with open(path, "a", encoding="utf-8") as fh:
                fh.write("line 3\n")
        return data
    monkeypatch.setattr(bmr, "_read_bytes", still_writing)
    rec.commit_post()
    assert "log.txt" not in _names(log), "no content is kept for a file read mid-change"
    assert "log.txt: it was still changing" in _notes(rec)


def test_sr_empty_workspace(tmp_path):
    log = EditLog()
    rec = _recorder(tmp_path, log)
    assert rec.commit_post() == 0
    assert rec.notes() == []


def test_sr_file_cap_says_partial(tmp_path, monkeypatch):
    monkeypatch.setattr(bmr, "_MAX_FILES", 3)
    for n in range(5):
        _write_old(tmp_path / f"f{n}.txt", f"v{n}")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    (tmp_path / "f0.txt").write_text("changed", encoding="utf-8")   # watched: recorded
    (tmp_path / "zz_new.txt").write_text("new", encoding="utf-8")   # past the cap: not a create
    rec.commit_post()
    assert _names(log) == ["f0.txt"]
    assert "only the first 3 files" in _notes(rec)


def test_sr_file_cap_unwatched_file_is_not_a_create(tmp_path, monkeypatch):
    # f0 goes, so f3 (never watched: past the cap the first time) slides inside the
    # cap on the second walk. Recording it as created would let undo delete it.
    monkeypatch.setattr(bmr, "_MAX_FILES", 3)
    for n in range(5):
        _write_old(tmp_path / f"f{n}.txt", f"v{n}")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    (tmp_path / "f0.txt").unlink()
    rec.commit_post()
    assert _names(log) == ["f0.txt"]
    assert (tmp_path / "f3.txt").read_text(encoding="utf-8") == "v3"


def test_sr_big_file_not_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(bmr, "_MAX_TRACKED_FILE_BYTES", 64)
    big = _write_old(tmp_path / "big.log", "x" * 100)
    log = EditLog()
    rec = _recorder(tmp_path, log)
    big.write_text("y" * 120, encoding="utf-8")
    rec.commit_post()
    assert log.all_records_for_session(SESSION) == []
    assert "big.log: over 5 MB, so its contents were not saved" in _notes(rec)


def test_sr_big_file_tracked_by_stat_only(tmp_path, monkeypatch):
    monkeypatch.setattr(bmr, "_MAX_TRACKED_FILE_BYTES", 64)
    _write_old(tmp_path / "big.log", "x" * 100)
    reads = _Reads(monkeypatch)
    reads.armed = True
    rec = _recorder(tmp_path, EditLog())
    rec.commit_post()
    assert "big.log" not in reads.names, "a file over the limit is never read"
    assert rec.notes() == []


def test_sr_symlink_out_skipped(tmp_path):
    work, outside = tmp_path / "work", tmp_path / "outside"
    _write_old(outside / "far.txt", "far")
    _write_old(work / "near.txt", "near")
    _link(work / "door", outside, folder=True)
    log = EditLog()
    rec = _recorder(work, log)
    assert not any("far.txt" in k for k in rec._pre_snapshot)
    (outside / "far.txt").write_text("changed far", encoding="utf-8")
    (outside / "made.txt").write_text("made", encoding="utf-8")
    rec.commit_post()
    assert log.all_records_for_session(SESSION) == []


def test_sr_pruned_files_never_enters_a_link(tmp_path):
    work, outside = tmp_path / "work", tmp_path / "outside"
    _write_old(outside / "far.txt", "far")
    _write_old(work / "near.txt", "near")
    _link(work / "door", outside, folder=True)
    names = [p.name for p in search_walk.pruned_files(work)]
    assert "near.txt" in names and "far.txt" not in names


def test_sr_walk_drops_a_candidate_outside(tmp_path, monkeypatch):
    # Should a candidate ever be spelled through a link to outside, the floor drops it.
    work, outside = tmp_path / "work", tmp_path / "outside"
    _write_old(outside / "far.txt", "far")
    work.mkdir()
    _link(work / "door", outside, folder=True)
    monkeypatch.setattr(search_walk, "pruned_files",
                        lambda root, skip=frozenset(), paths=frozenset(): iter([work / "door" / "far.txt"]))
    rec = _recorder(work, EditLog())
    assert rec._pre_snapshot == {} and rec._pre_other == {}


def test_sr_symlink_file_out_skipped(tmp_path):
    work, outside = tmp_path / "work", tmp_path / "outside"
    _write_old(outside / "far.txt", "far")
    work.mkdir()
    try:
        os.symlink(outside / "far.txt", work / "near-link.txt")
    except (OSError, NotImplementedError):
        pytest.skip("this machine cannot make a file symlink")
    log = EditLog()
    rec = _recorder(work, log)
    (outside / "far.txt").write_text("changed far", encoding="utf-8")
    rec.commit_post()
    assert log.all_records_for_session(SESSION) == []


def test_sr_worktrees_skipped(tmp_path):
    _write_old(tmp_path / ".hyperrelay-worktrees" / "s-1" / "copy.txt", "copy")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    assert rec._pre_snapshot == {}
    (tmp_path / ".hyperrelay-worktrees" / "s-1" / "copy.txt").write_text("x", encoding="utf-8")
    (tmp_path / ".hyperrelay-worktrees" / "s-1" / "new.txt").write_text("x", encoding="utf-8")
    rec.commit_post()
    assert log.all_records_for_session(SESSION) == []


def test_sr_stat_unchanged_not_hashed(tmp_path, monkeypatch):
    _write_old(tmp_path / "still.txt", "same")
    _write_old(tmp_path / "moved.txt", "v1")
    reads = _Reads(monkeypatch)
    log = EditLog()
    rec = _recorder(tmp_path, log)
    (tmp_path / "moved.txt").write_text("v2-longer", encoding="utf-8")
    reads.armed = True
    rec.commit_post()
    assert "still.txt" not in reads.names, "size and mtime unchanged: not read again"
    assert "moved.txt" in reads.names
    assert _names(log) == ["moved.txt"]


def test_sr_just_written_file_still_hashed(tmp_path):
    # A file written a moment before the first walk may be rewritten inside one tick of a
    # coarse file clock with the same size: its stat cannot be trusted, so it is read.
    target = tmp_path / "fresh.txt"
    target.write_text("v1", encoding="utf-8")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    before = os.stat(target)
    target.write_text("v2", encoding="utf-8")                      # same size
    os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))  # same mtime
    rec.commit_post()
    assert _names(log) == ["fresh.txt"]


def test_sr_ide_save_not_attributed(tmp_path):
    target = _write_old(tmp_path / "notes.md", "draft")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    with ide_write_ledger.writing(target):                         # the editor's save
        target.write_text("the person's words", encoding="utf-8")
    rec.commit_post()
    assert log.all_records_for_session(SESSION) == []
    assert rec.notes() == []


def test_sr_ide_edit_tool_write_not_attributed(tmp_path):
    from server.engine_rebuild.staging import StagingArea
    _write_old(tmp_path / "code.py", "x = 1\n")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    area = StagingArea(str(tmp_path))                              # an edit tool in another chat
    area.set_session_context(None)
    area.stage_write(str(tmp_path / "code.py"), b"x = 2\n")
    area.stage_write(str(tmp_path / "added.py"), b"y = 1\n")
    area.commit()
    rec.commit_post()
    assert log.all_records_for_session(SESSION) == []


def test_sr_ide_explorer_delete_not_attributed(tmp_path):
    _write_old(tmp_path / "folder" / "a.txt", "a")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    ide_write_ledger.note_tree(tmp_path / "folder")                # the file tree's delete
    shutil.rmtree(tmp_path / "folder")
    rec.commit_post()
    assert log.all_records_for_session(SESSION) == []


def test_sr_tree_note_does_not_cover_a_sibling_with_the_same_prefix(tmp_path):
    _write_old(tmp_path / "folder" / "a.txt", "a")
    sibling = _write_old(tmp_path / "folder2" / "b.txt", "b")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    ide_write_ledger.note_tree(tmp_path / "folder")
    sibling.write_text("the command's", encoding="utf-8")
    rec.commit_post()
    assert _names(log) == ["b.txt"]


def test_sr_ide_and_command_same_file_left_out(tmp_path):
    target = _write_old(tmp_path / "shared.txt", "v1")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    with ide_write_ledger.writing(target):
        target.write_text("ide", encoding="utf-8")
    target.write_text("ide then command", encoding="utf-8")       # the command, after
    rec.commit_post()
    assert log.all_records_for_session(SESSION) == []
    assert "shared.txt: the IDE also saved it while the command ran" in _notes(rec)


def _undo(log: EditLog, path: Path):
    from server.engine_rebuild.revert_engine_redux import classify_file, execute_revert
    record = [r for r in log.all_records_for_session(SESSION) if Path(r.path).name == path.name][0]
    diff = classify_file(str(path), record)
    return execute_revert([diff], SESSION, edit_log=log, working_dir=str(path.parent))


def test_sr_undo_restores_when_unchanged(tmp_path):
    target = _write_old(tmp_path / "conf.ini", "a=1\n")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    target.write_text("a=2\n", encoding="utf-8")
    rec.commit_post()
    result = _undo(log, target)
    assert result.skipped_drifted == []
    assert target.read_text(encoding="utf-8") == "a=1\n"


def test_sr_undo_refuses_changed_since(tmp_path):
    target = _write_old(tmp_path / "conf.ini", "a=1\n")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    target.write_text("a=2\n", encoding="utf-8")                   # the command
    rec.commit_post()
    target.write_text("a=2\nb=person\n", encoding="utf-8")        # an outside program, after
    result = _undo(log, target)
    assert [s.path for s in result.skipped_drifted] == [str(target)]
    assert target.read_text(encoding="utf-8") == "a=2\nb=person\n"


def test_sr_undo_refuses_deleting_a_created_file_changed_since(tmp_path):
    log = EditLog()
    rec = _recorder(tmp_path, log)
    made = tmp_path / "made.txt"
    made.write_text("by the command", encoding="utf-8")
    rec.commit_post()
    made.write_text("by the command, then the person", encoding="utf-8")
    result = _undo(log, made)
    assert len(result.skipped_drifted) == 1
    assert made.exists()


def test_sr_undo_words(tmp_path, monkeypatch):
    from server.engine_rebuild import portable_revert_path as prp
    monkeypatch.setattr(prp, "current_root_and_uuid", lambda: (str(tmp_path), "u"))
    words = prp.kept_words(str(tmp_path / "src" / "conf.ini"))
    assert words == "src/conf.ini changed after the AI changed it, so it was left as it is."
    outside = prp.kept_words(str(tmp_path.parent / "elsewhere.txt"))
    assert outside.startswith(str(tmp_path.parent / "elsewhere.txt"))


def test_sr_undo_words_ride_every_kept_list():
    # Every route that hands the page a kept list names each file in the words above.
    import inspect
    from server.routes import (engine_rebuild_revert_execute, engine_rebuild_revert_fork,
                               engine_rebuild_revert_regenerate)
    for module in (engine_rebuild_revert_execute, engine_rebuild_revert_fork,
                   engine_rebuild_revert_regenerate):
        source = inspect.getsource(module)
        lists = source.count('{"path": s.path, "reason": s.reason')
        assert lists >= 1
        assert source.count('"words": kept_words(s.path, s.reason)') == lists, module.__name__


def test_sr_stop_during_pre_walk(tmp_path, monkeypatch, default_log):
    log, session = default_log
    sid = session("prewalk")
    for n in range(30):
        _write_old(tmp_path / f"f{n:02}.txt", "x")
    reads = _Reads(monkeypatch)
    reads.armed = True
    stop = _StopAfter(3)
    result = BashTool().execute({"command": "echo ran > ran.txt"}, _ctx(tmp_path, sid, cancel=stop))
    assert not (tmp_path / "ran.txt").exists(), "the command never starts"
    assert len(reads.names) <= 3, "the walk ended at Stop"
    assert "did not run" in result.content
    assert log.all_records_for_session(sid) == []


def test_sr_stop_records_partial(tmp_path, default_log):
    log, session = default_log
    sid = session("stopmid")
    cancel = _Cancel()
    made = tmp_path / "made.txt"

    def press_stop():
        deadline = time.monotonic() + 30
        while not made.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        cancel.cancelled = True
    threading.Thread(target=press_stop, daemon=True).start()
    began = time.monotonic()
    result = BashTool().execute({"command": "echo made > made.txt; sleep 60"},
                                _ctx(tmp_path, sid, cancel=cancel))
    assert time.monotonic() - began < 45
    assert result.content.startswith("Stopped by the person")
    assert any(Path(r.path).name == "made.txt" and r.is_create
               for r in log.all_records_for_session(sid))


def test_sr_recorder_error_shell_runs(tmp_path, monkeypatch, default_log):
    _log, session = default_log
    sid = session("recerr")

    def boom(self):
        raise RuntimeError("recorder bookkeeping failed")
    monkeypatch.setattr(BashMutationRecorder, "capture_pre", boom)
    result = BashTool().execute({"command": "echo still-runs"}, _ctx(tmp_path, sid))
    assert "still-runs" in result.content and not result.is_error


def test_sr_recorder_post_error_shell_runs(tmp_path, monkeypatch, default_log):
    _log, session = default_log
    sid = session("recerr2")

    def boom(self):
        raise RuntimeError("recorder bookkeeping failed")
    monkeypatch.setattr(BashMutationRecorder, "commit_post", boom)
    result = BashTool().execute({"command": "echo still-runs"}, _ctx(tmp_path, sid))
    assert "still-runs" in result.content and not result.is_error


# ---------------------------------------------------------------------------
# A secret path the command touches
# ---------------------------------------------------------------------------

def test_sr_secret_floor_both_spellings(tmp_path, monkeypatch):
    _write_old(tmp_path / ".ENV", "A=1")                           # another letter case
    reads = _Reads(monkeypatch)
    reads.armed = True
    log = EditLog()
    rec = _recorder(tmp_path, log)
    (tmp_path / ".ENV").write_text("A=2", encoding="utf-8")
    rec.commit_post()
    assert ".ENV" not in reads.names, "a credential file is never read"
    assert log.all_records_for_session(SESSION) == []
    assert ".ENV: a protected file" in _notes(rec)


def test_sr_secret_floor_through_a_link(tmp_path, monkeypatch):
    keys = tmp_path / "keys"
    _write_old(keys / ".env", "A=1")
    work = tmp_path / "work"
    work.mkdir()
    _link(work / "settings", keys, folder=True)                    # innocent name, key file inside
    reads = _Reads(monkeypatch)
    reads.armed = True
    log = EditLog()
    rec = _recorder(work, log)
    (keys / ".env").write_text("A=2", encoding="utf-8")
    rec.commit_post()
    assert ".env" not in reads.names
    assert log.all_records_for_session(SESSION) == []


def test_sr_secret_created_no_content(tmp_path, monkeypatch):
    reads = _Reads(monkeypatch)
    reads.armed = True
    log = EditLog()
    rec = _recorder(tmp_path, log)
    (tmp_path / ".env").write_text("TOKEN=made-by-command", encoding="utf-8")
    (tmp_path / "server.pem").write_text("-----BEGIN-----", encoding="utf-8")
    rec.commit_post()
    assert log.all_records_for_session(SESSION) == []
    assert ".env" not in reads.names and "server.pem" not in reads.names
    notes = _notes(rec)
    assert ".env: a protected file" in notes and "server.pem: a protected file" in notes
    assert "made-by-command" not in notes


def test_sr_secret_words(tmp_path, default_log):
    log, session = default_log
    sid = session("secretwords")
    result = BashTool().execute({"command": "echo TOKEN=x > .env"}, _ctx(tmp_path, sid))
    assert "These files changed, but undo cannot restore them:" in result.content
    assert ".env: a protected file (named like a credential file), so its contents are never saved" \
        in result.content
    assert log.all_records_for_session(sid) == []


# ---------------------------------------------------------------------------
# The shell tool (bash, PowerShell, REPL)
# ---------------------------------------------------------------------------

def test_sr_no_workdir_off(tmp_path, monkeypatch, caplog, default_log):
    _log, session = default_log
    sid = session("noworkdir")
    walks = []
    monkeypatch.setattr(search_walk, "walk", lambda *a, **k: walks.append(1))
    ctx = ToolContext(session_id=sid, agent_id="a1", working_dir="")
    with caplog.at_level(logging.INFO, logger=bmr.__name__):
        assert bmr.open_recorder(ctx, "echo hi") is None
    assert walks == []
    assert len([r for r in caplog.records if r.name == bmr.__name__]) == 1


def test_sr_empty_command_no_walk(tmp_path, monkeypatch, default_log):
    _log, session = default_log
    sid = session("emptycmd")
    walks = []
    monkeypatch.setattr(search_walk, "walk", lambda *a, **k: walks.append(1))
    assert bmr.open_recorder(_ctx(tmp_path, sid), "   ") is None
    assert walks == []


def test_sr_shell_never_parallel():
    from server.engine_rebuild.tool_batch import partition_tool_batches
    from server.engine_rebuild.tools.file_read import FileReadTool
    from server.engine_rebuild.stream_events import ToolUseBlock
    registry = {"bash": BashTool(), "powershell": PowerShellTool(), "repl": ReplTool(),
                "read_file": FileReadTool()}

    def use(name, inp, n):
        return ToolUseBlock(tool_use_id=f"t{n}", name=name, input=inp)
    calls = [use("bash", {"command": "ls"}, 1), use("bash", {"command": "ls"}, 2),
             use("powershell", {"command": "dir"}, 3), use("repl", {"code": "1"}, 4),
             use("read_file", {"path": "a"}, 5), use("read_file", {"path": "b"}, 6)]
    batches = partition_tool_batches(calls, registry)
    for batch in batches:
        names = [tu.name for tu in batch]
        if any(n in ("bash", "powershell", "repl") for n in names):
            assert len(batch) == 1, f"a shell call shared a batch: {names}"
    assert [len(b) for b in batches][-1] == 2, "the reads still run together"


@pytest.mark.skipif(_pwsh_executable() is None, reason="no PowerShell on this machine")
def test_sr_powershell_records(tmp_path, default_log):
    log, session = default_log
    sid = session("pwsh")
    PowerShellTool().execute(
        {"command": "Set-Content -Path ps_made.txt -Value hi"}, _ctx(tmp_path, sid))
    assert (tmp_path / "ps_made.txt").exists()
    assert any(Path(r.path).name == "ps_made.txt" and r.is_create
               for r in log.all_records_for_session(sid))


def test_sr_repl_records(tmp_path, default_log):
    log, session = default_log
    sid = session("repl")
    _write_old(tmp_path / "data.txt", "old")
    ReplTool().execute({"code": "open('data.txt', 'w').write('new')"}, _ctx(tmp_path, sid))
    records = log.all_records_for_session(sid)
    assert [(Path(r.path).name, r.pre_content) for r in records] == [("data.txt", "old")]


def test_sr_repl_secret_words(tmp_path, default_log):
    _log, session = default_log
    sid = session("replsecret")
    result = ReplTool().execute({"code": "open('.env', 'w').write('K=1')"}, _ctx(tmp_path, sid))
    assert ".env: a protected file" in result.content


# ---------------------------------------------------------------------------
# The person's shell timeout in the tool descriptions
# ---------------------------------------------------------------------------

@pytest.fixture
def relay(tmp_path, monkeypatch):
    folder = tmp_path / "relay"
    folder.mkdir()
    monkeypatch.setattr(timeout_config, "_shared_state",
                        lambda: types.SimpleNamespace(relay_dir=str(folder)))
    monkeypatch.setattr(timeout_config, "_STATED", {})
    return folder


def _descriptions() -> dict:
    return {"bash": BashTool().description(), "powershell": PowerShellTool().description(),
            "repl": ReplTool().description()}


def test_sr_timeout_default_stated(relay):
    d = _descriptions()
    assert "180s as shipped" in d["bash"] and "180s as shipped" in d["powershell"]
    assert "300s as shipped" in d["repl"]


def test_sr_timeout_unreadable_settings_default(relay, caplog):
    (relay / "tool_timeouts.json").write_text("{not json", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        d = _descriptions()
    assert "180s as shipped" in d["bash"] and "300s as shipped" in d["repl"]


def test_sr_timeout_capped(relay):
    # Zero, negative and not-a-number are dropped by the one reader: the default stands.
    (relay / "tool_timeouts.json").write_text(
        '{"bash": 0, "powershell": -5, "repl": "soon"}', encoding="utf-8")
    d = _descriptions()
    assert "180s as shipped" in d["bash"] and "180s as shipped" in d["powershell"]
    assert "300s as shipped" in d["repl"]


def test_sr_timeout_huge_value_stated_as_set(relay):
    # No ceiling exists on a person's time limit (timeout_config: "999999999 stays
    # 999999999 and the run still ends"), so the description says the value they set.
    timeout_config.save_timeout_overrides(str(relay), {"bash": 999999999})
    assert "999999999s" in BashTool().description()


def test_sr_timeout_not_finite_is_garbage(relay):
    # JSON allows Infinity and NaN; neither is a time limit ("no limit" has its own token),
    # so both are dropped like zero, and the run and the description keep the default.
    (relay / "tool_timeouts.json").write_text('{"bash": Infinity, "repl": NaN}', encoding="utf-8")
    assert timeout_config.resolve_timeout("bash") == 180
    d = _descriptions()
    assert "180s as shipped" in d["bash"] and "300s as shipped" in d["repl"]


def test_sr_timeout_words(relay):
    timeout_config.save_timeout_overrides(
        str(relay), {"bash": 600, "powershell": 90, "repl": "none"})
    d = _descriptions()
    assert "applies: 600s, as the person set it in Settings" in d["bash"]
    assert "applies: 90s, as the person set it in Settings" in d["powershell"]
    assert "Python snippets run with no time limit: the person turned the limit off" in d["repl"]
    assert "300s" not in d["repl"]


def test_sr_timeout_read_once(relay, monkeypatch):
    reads = []
    real = timeout_config.resolve_timeout

    def counting(key, relay_dir=None):
        reads.append(key)
        return real(key, relay_dir)
    monkeypatch.setattr(timeout_config, "resolve_timeout", counting)
    first = BashTool().description()
    second = BashTool().description()
    assert first == second
    assert reads.count("bash") == 1, "the tools block is read once, never per request"
    timeout_config.save_timeout_overrides(str(relay), {"bash": 240})
    assert "240s" in BashTool().description(), "a change in Settings reaches the next request"


# ---------------------------------------------------------------------------
# The dispatch's input-spelling keys, where a recorder that diffs a folder meets them
# ---------------------------------------------------------------------------

def test_sr_folder_change_outside_not_recorded(tmp_path, default_log):
    log, session = default_log
    sid = session("cdout")
    work = tmp_path / "work"
    work.mkdir()
    BashTool().execute({"command": "cd .. && echo x > outside.txt && cd work && echo y > in.txt"},
                       _ctx(work, sid))
    assert (tmp_path / "outside.txt").exists()
    assert sorted(Path(r.path).name for r in log.all_records_for_session(sid)) == ["in.txt"]


def test_sr_wrapper_and_env_indirection_recorded(tmp_path, default_log):
    log, session = default_log
    sid = session("wrap")
    result = BashTool().execute(
        {"command": "F=via_env.txt; sh -c \"echo w > wrapped.txt\"; echo e > $F; T=.env; echo k > $T"},
        _ctx(tmp_path, sid))
    names = sorted(Path(r.path).name for r in log.all_records_for_session(sid))
    assert names == ["via_env.txt", "wrapped.txt"]
    assert ".env: a protected file" in result.content


def test_sr_spelled_path_keyed_by_place(tmp_path):
    _write_old(tmp_path / "sub" / "f.txt", "v1")
    log = EditLog()
    rec = _recorder(tmp_path / "sub" / ".." / "sub", log)
    (tmp_path / "sub" / "f.txt").write_text("v2", encoding="utf-8")
    rec.commit_post()
    [record] = log.all_records_for_session(SESSION)
    assert ".." not in record.path and record.path.endswith("f.txt")


def test_sr_archive_extracting_a_secret_not_saved(tmp_path, default_log):
    import zipfile
    with zipfile.ZipFile(tmp_path / "bundle.zip", "w") as zf:
        zf.writestr(".env", "K=from-archive")
        zf.writestr("readme.txt", "hello")
    _old(tmp_path / "bundle.zip")
    log, session = default_log
    sid = session("archive")
    result = ReplTool().execute(
        {"code": "import zipfile; zipfile.ZipFile('bundle.zip').extractall('out')"},
        _ctx(tmp_path, sid))
    names = [Path(r.path).name for r in log.all_records_for_session(sid)]
    assert names == ["readme.txt"]
    assert "from-archive" not in result.content and ".env: a protected file" in result.content


def test_sr_ancestor_of_a_key_folder(tmp_path, monkeypatch):
    # A working folder above a key folder (a home folder, say): files inside it are never read.
    _write_old(tmp_path / ".ssh" / "id_ed25519", "key")
    _write_old(tmp_path / "notes.txt", "n")
    reads = _Reads(monkeypatch)
    reads.armed = True
    log = EditLog()
    rec = _recorder(tmp_path, log)
    (tmp_path / ".ssh" / "id_ed25519").write_text("rotated", encoding="utf-8")
    rec.commit_post()
    assert "id_ed25519" not in reads.names
    assert log.all_records_for_session(SESSION) == []
    assert "id_ed25519: a protected file" in _notes(rec)


def test_sr_device_path_working_folder_runs_unrecorded(default_log, caplog):
    # A device path has no plain spelling: nothing is walked, and the shell is not broken.
    _log, session = default_log
    sid = session("device")
    ctx = ToolContext(session_id=sid, agent_id="a1", working_dir="\\\\.\\PhysicalDrive0")
    with caplog.at_level(logging.WARNING, logger=bmr.__name__):
        assert bmr.open_recorder(ctx, "echo hi") is None
    assert any("not recorded for undo" in r.getMessage() for r in caplog.records)


def test_sr_extended_length_working_folder(tmp_path):
    if sys.platform != "win32":
        pytest.skip("the \\\\?\\ spelling is Windows-only")
    _write_old(tmp_path / "f.txt", "v1")
    log = EditLog()
    rec = _recorder(Path("\\\\?\\" + str(tmp_path)), log)
    (tmp_path / "f.txt").write_text("v2", encoding="utf-8")
    rec.commit_post()
    assert [Path(r.path).name for r in log.all_records_for_session(SESSION)] == ["f.txt"]


# ---------------------------------------------------------------------------
# The S2 review round (fix-1, 2026-12-02): the plan's row "the S2 review round"
# ---------------------------------------------------------------------------

@pytest.fixture
def project(tmp_path, monkeypatch):
    """A workspace that is the active project, beside an outside folder."""
    from server.engine_rebuild import portable_revert_path as prp
    ws, outside = tmp_path / "ws", tmp_path / "outside"
    ws.mkdir()
    outside.mkdir()
    monkeypatch.setattr(prp, "current_root_and_uuid", lambda: (str(ws), "u-sr"))
    return ws, outside


def _swap_for_link(folder: Path, target: Path) -> None:
    """The command's `rm -r lib && ln -s <elsewhere> lib`."""
    shutil.rmtree(folder)
    _link(folder, target, folder=True)


def test_sr_link_swap_never_followed(project, monkeypatch):
    ws, outside = project
    _write_old(ws / "sub" / "a.txt", "inside v1\n")
    _write_old(ws / "sub" / "only.txt", "only inside\n")
    _write_old(outside / "a.txt", "outside v1\n")
    reads = _Reads(monkeypatch)
    log = EditLog()
    rec = _recorder(ws, log)
    _swap_for_link(ws / "sub", outside)
    reads.armed = True
    rec.commit_post()
    assert reads.names == [], "nothing is read through the new link"
    assert log.all_records_for_session(SESSION) == [], "no record undo could write through"
    notes = _notes(rec)
    assert "sub/a.txt: its folder now leads somewhere else" in notes
    assert "sub/only.txt: its folder now leads somewhere else" in notes
    assert (outside / "a.txt").read_text(encoding="utf-8") == "outside v1\n"
    assert not (outside / "only.txt").exists()


def test_sr_link_swap_into_protected_never_read(project, monkeypatch):
    ws, outside = project
    _write_old(ws / "keys" / "config.txt", "plain\n")
    _write_old(outside / ".ssh" / "config.txt", "Host secret-0xC0FFEE\n")
    reads = _Reads(monkeypatch)
    log = EditLog()
    rec = _recorder(ws, log)
    _swap_for_link(ws / "keys", outside / ".ssh")
    reads.armed = True
    rec.commit_post()
    assert reads.names == []
    assert log.all_records_for_session(SESSION) == []
    assert "secret-0xC0FFEE" not in _notes(rec)


def test_sr_link_swap_undo_never_writes_through(project):
    ws, outside = project
    target = _write_old(ws / "sub" / "a.txt", "v1\n")
    gone = _write_old(ws / "sub" / "gone.txt", "kept by undo\n")
    log = EditLog()
    rec = _recorder(ws, log)
    target.write_text("v2\n", encoding="utf-8")                    # the command
    gone.unlink()
    rec.commit_post()
    assert sorted(_names(log)) == ["a.txt", "gone.txt"]
    _write_old(outside / "a.txt", "v2\n")                          # what the command left
    _swap_for_link(ws / "sub", outside)                            # later, a link takes its place
    for name in ("a.txt", "gone.txt"):
        result = _undo_in(log, ws, ws / "sub" / name)
        assert result.succeeded == 0
        assert [s.reason for s in result.skipped_drifted] == ["leads_elsewhere"]
    assert (outside / "a.txt").read_text(encoding="utf-8") == "v2\n"
    assert not (outside / "gone.txt").exists()


def test_sr_link_swap_undo_words(project):
    from server.engine_rebuild import portable_revert_path as prp
    ws, _outside = project
    words = prp.kept_words(str(ws / "sub" / "a.txt"), "leads_elsewhere")
    assert words == LEADS_ELSEWHERE_WORDS
    assert prp.kept_words(str(ws / "a.txt")) == \
        "a.txt changed after the AI changed it, so it was left as it is."


def test_sr_undo_plain_files_still_restore(project):
    # The floor's other side: a plain restore and a plain recreate inside still work.
    ws, _outside = project
    target = _write_old(ws / "sub" / "a.txt", "v1\n")
    gone = _write_old(ws / "sub" / "gone.txt", "back\n")
    log = EditLog()
    rec = _recorder(ws, log)
    target.write_text("v2\n", encoding="utf-8")
    gone.unlink()
    rec.commit_post()
    for path in (target, gone):
        result = _undo_in(log, ws, path)
        assert result.succeeded == 1 and result.skipped_drifted == []
    assert target.read_text(encoding="utf-8") == "v1\n"
    assert gone.read_text(encoding="utf-8") == "back\n"


def _undo_in(log: EditLog, ws: Path, path: Path):
    from server.engine_rebuild.revert_engine_redux import classify_file, execute_revert
    record = [r for r in log.all_records_for_session(SESSION) if Path(r.path).name == path.name][0]
    diff = classify_file(str(path), record)
    return execute_revert([diff], SESSION, edit_log=log, working_dir=str(ws))


def test_sr_unreadable_first_look_never_deleted(tmp_path, monkeypatch):
    held = _write_old(tmp_path / "app.log", "before the command\n")
    real = bmr._read_bytes
    first = {"look": True}

    def locked(path):
        if first["look"] and Path(path).name == "app.log":
            raise PermissionError(13, "held open by another program")
        return real(path)
    monkeypatch.setattr(bmr, "_read_bytes", locked)
    log = EditLog()
    rec = _recorder(tmp_path, log)
    first["look"] = False
    with open(held, "a", encoding="utf-8") as fh:                  # the command appends
        fh.write("the command's line\n")
    rec.commit_post()
    assert log.all_records_for_session(SESSION) == [], "never recorded as created"
    assert "app.log: it could not be read before the command" in _notes(rec)
    assert held.exists()


def test_sr_unreadable_second_look_named(tmp_path, monkeypatch):
    target = _write_old(tmp_path / "data.txt", "v1")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    target.write_text("v2 longer", encoding="utf-8")

    def locked(path):
        raise PermissionError(13, "held open by another program")
    monkeypatch.setattr(bmr, "_read_bytes", locked)
    rec.commit_post()
    assert log.all_records_for_session(SESSION) == []
    assert "data.txt: it could not be read after the command" in _notes(rec)


def _window_recorder(root: Path, chat: str) -> tuple:
    log = EditLog()
    rec = BashMutationRecorder(str(root), chat, edit_log=log, tool_use_id=f"tu-{chat}")
    rec.capture_pre()
    return rec, log


@pytest.mark.parametrize("first", ["a", "b"])
def test_sr_overlapping_windows_never_undone(tmp_path, first):
    target = _write_old(tmp_path / "app.py", "v0\n")
    a, log_a = _window_recorder(tmp_path, "chat-a")                # a long test run in chat A
    b, log_b = _window_recorder(tmp_path, "chat-b")                # chat B's command meanwhile
    target.write_text("v1 by b\n", encoding="utf-8")
    (tmp_path / "new_by_b.py").write_text("b\n", encoding="utf-8")
    order = (a, b) if first == "a" else (b, a)
    for rec in order:
        rec.commit_post()
    assert log_a.all_records_for_session("chat-a") == []
    assert log_b.all_records_for_session("chat-b") == []
    for rec in (a, b):
        notes = _notes(rec)
        assert "app.py: a command in another chat was running at the same time" in notes
        assert "new_by_b.py: a command in another chat was running at the same time" in notes
    assert target.read_text(encoding="utf-8") == "v1 by b\n"


def test_sr_overlapping_windows_same_chat_words(tmp_path):
    target = _write_old(tmp_path / "app.py", "v0\n")
    a, _la = _window_recorder(tmp_path, "chat-a")
    b, _lb = _window_recorder(tmp_path, "chat-a")
    target.write_text("v1\n", encoding="utf-8")
    a.commit_post()
    b.commit_post()
    assert "app.py: another command in this chat was running at the same time" in _notes(a)


def test_sr_overlap_change_before_the_other_window_kept(tmp_path):
    # A change made in A's window before B opened is A's alone: still undoable.
    early = _write_old(tmp_path / "early.txt", "v0\n")
    late = _write_old(tmp_path / "late.txt", "v0\n")
    a, log_a = _window_recorder(tmp_path, "chat-a")
    a._window.start_ns -= 10_000_000_000                           # A began ten seconds ago
    early.write_text("v1 by a\n", encoding="utf-8")
    nine_ago = time.time_ns() - 9_000_000_000
    os.utime(early, ns=(nine_ago, nine_ago))                       # ... and changed early then
    b, _log_b = _window_recorder(tmp_path, "chat-b")
    late.write_text("v1\n", encoding="utf-8")                      # while both are open
    a.commit_post()
    b.commit_post()
    assert [Path(r.path).name for r in log_a.all_records_for_session("chat-a")] == ["early.txt"]
    assert "late.txt: a command in another chat" in _notes(a)
    assert "early.txt" not in _notes(a)


def test_sr_window_closed_after_stop_and_error(tmp_path, monkeypatch, default_log):
    # A window that never reaches its second look (Stop in the first look, a recorder
    # that fails) must not stay open: it would hold every later command's undo. Each
    # recorder is held here, so it is the explicit close that is proven, not collection.
    _log, session = default_log
    sid = session("winclose")
    for n in range(5):
        _write_old(tmp_path / f"f{n}.txt", "x")
    stopped = bmr.open_recorder(_ctx(tmp_path, sid, cancel=_StopAfter(1)), "echo hi")
    assert stopped is not None and stopped.stopped
    assert ide_write_ledger.open_windows() == []
    failing = _recorder(tmp_path, EditLog())
    monkeypatch.setattr(BashMutationRecorder, "_diff_against_current",
                        lambda self: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        failing.commit_post()
    assert ide_write_ledger.open_windows() == []
    assert failing._window.done, "its record will never come: no later window waits on it"
    BashTool().execute({"command": "echo hi"}, _ctx(tmp_path, sid))   # the shell still runs
    assert ide_write_ledger.open_windows() == []


def test_sr_window_closed_when_recorder_dropped(tmp_path):
    rec = _recorder(tmp_path, EditLog())
    window = rec._window
    assert window in ide_write_ledger.open_windows()
    del rec
    import gc
    gc.collect()
    assert window not in ide_write_ledger.open_windows() and window.done


class _Handler:
    """The route side of a request: a JSON body in, the status and JSON out."""

    def __init__(self, body: dict):
        import io
        import json
        raw = json.dumps(body).encode("utf-8")
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status = None

    def send_response(self, status):
        self.status = status

    def send_header(self, *_):
        pass

    def end_headers(self):
        pass


@pytest.fixture
def routes(tmp_path, monkeypatch):
    import contextlib
    from server import file_context
    from server.routes.shared_state import state
    root = str(tmp_path)
    monkeypatch.setattr(state, "get_active_project_root", lambda: root, raising=False)
    monkeypatch.setattr(state, "is_safe_path", file_context.is_safe_path, raising=False)
    monkeypatch.setattr(state, "memory_available", False, raising=False)
    monkeypatch.setattr(state, "file_lock_manager", types.SimpleNamespace(
        lock=lambda _p: contextlib.nullcontext()), raising=False)
    return tmp_path


def test_sr_ledger_route_editor_save(routes):
    from server.routes import files
    target = _write_old(routes / "notes.md", "draft\n")
    log = EditLog()
    rec = _recorder(routes, log)
    handler = _Handler({"filename": "notes.md", "content": "the person's words\n"})
    files._post_files_write(handler)
    assert handler.status == 200
    rec.commit_post()
    assert target.read_text(encoding="utf-8") == "the person's words\n"
    assert log.all_records_for_session(SESSION) == [] and rec.notes() == []


def test_sr_ledger_route_undo(routes):
    from server.routes import engine_rebuild_revert_core
    target = _write_old(routes / "conf.ini", "a=2\n")
    log = EditLog()
    rec = _recorder(routes, log)
    engine_rebuild_revert_core._atomic_replace(str(target), "a=1\n")   # undo's own write
    rec.commit_post()
    assert target.read_text(encoding="utf-8") == "a=1\n"
    assert log.all_records_for_session(SESSION) == [] and rec.notes() == []


def test_sr_ledger_route_explorer(routes):
    from server.routes import files_explorer
    _write_old(routes / "doomed" / "a.txt", "a\n")
    _write_old(routes / "src" / "b.txt", "b\n")
    _write_old(routes / "src" / "deep" / "c.txt", "c\n")
    log = EditLog()
    rec = _recorder(routes, log)
    deleting = _Handler({"path": "doomed", "permanent": True})
    files_explorer.post_files_delete(deleting)
    pasting = _Handler({"src": "src", "dest_dir": ""})
    files_explorer.post_files_copy(pasting)
    assert deleting.status == 200 and pasting.status == 200
    assert (routes / "src copy" / "deep" / "c.txt").exists() and not (routes / "doomed").exists()
    rec.commit_post()
    assert log.all_records_for_session(SESSION) == [] and rec.notes() == []


def test_sr_ledger_route_staging(tmp_path):
    from server.engine_rebuild.staging import StagingArea
    _write_old(tmp_path / "code.py", "x = 1\n")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    area = StagingArea(str(tmp_path))                              # an edit tool in another chat
    area.set_session_context(None)
    area.stage_write(str(tmp_path / "code.py"), b"x = 2\n")
    area.stage_write(str(tmp_path / "added.py"), b"y = 1\n")
    area.commit()
    rec.commit_post()
    assert log.all_records_for_session(SESSION) == []
    assert rec.notes() == [], "the state note says the IDE left them so: nothing to name"


def test_sr_ledger_route_checkpoint(routes):
    from server.checkpoint_engine import CheckpointManager
    target = _write_old(routes / "page.html", "<p>one</p>\n")
    made = routes / "made.html"
    manager = CheckpointManager(str(routes))
    manager.create_checkpoint("m-1", [("page.html", "<p>two</p>\n"), ("made.html", "<p>new</p>\n")])
    target.write_text("<p>two</p>\n", encoding="utf-8")            # the AI's change, checkpointed
    made.write_text("<p>new</p>\n", encoding="utf-8")
    _old(target)
    _old(made)
    log = EditLog()
    rec = _recorder(routes, log)
    ok, _msg, restored = manager.revert_and_remove_by_message_ids(["m-1"])   # the person's restore
    assert ok and restored == 2
    rec.commit_post()
    assert target.read_text(encoding="utf-8") == "<p>one</p>\n" and not made.exists()
    assert log.all_records_for_session(SESSION) == []
    assert rec.notes() == []


def test_sr_hard_link_to_secret_not_saved(tmp_path, monkeypatch):
    secret = _write_old(tmp_path / ".env", "A=SECRET-VALUE-0xC0FFEE\n")
    try:
        os.link(secret, tmp_path / "notes.txt")                    # an innocent name, same file
    except (OSError, NotImplementedError):
        pytest.skip("this machine cannot make a hard link")
    reads = _Reads(monkeypatch)
    reads.armed = True
    log = EditLog()
    rec = _recorder(tmp_path, log)
    with open(secret, "w", encoding="utf-8") as fh:                # the command rotates the key
        fh.write("A=ROTATED-0xBEEF\n")
    rec.commit_post()
    assert "notes.txt" not in reads.names and ".env" not in reads.names
    for r in log.all_records_for_session(SESSION):
        assert "SECRET" not in r.pre_content
    assert log.all_records_for_session(SESSION) == []
    assert "notes.txt: the same file as a protected one" in _notes(rec)


def test_sr_timeout_huge_int_no_overflow(relay):
    huge = "1" + "0" * 400
    (relay / "tool_timeouts.json").write_text('{"bash": %s}' % huge, encoding="utf-8")
    text = BashTool().description()                                # never raises
    assert huge + "s" in text, "stated as the person set it"


def test_sr_tree_note_names_change(tmp_path):
    _write_old(tmp_path / "folder" / "a.txt", "a\n")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    ide_write_ledger.note_tree(tmp_path / "folder")                # the person's paste or rename
    (tmp_path / "folder" / "by_command.txt").write_text("c\n", encoding="utf-8")
    (tmp_path / "folder" / "a.txt").unlink()                       # gone at the IDE's hand
    rec.commit_post()
    assert log.all_records_for_session(SESSION) == []
    notes = _notes(rec)
    assert "folder/by_command.txt: the IDE also changed its folder" in notes
    assert "folder/a.txt" not in notes, "a file gone under the IDE's folder change is the IDE's"


def test_sr_checkpoint_store_not_recorded(routes):
    store = _write_old(routes / ".pinpals" / "file_checkpoints" / "ledger.json", "[]\n")
    log = EditLog()
    rec = _recorder(routes, log)
    store.write_text('[{"m": 1}]\n', encoding="utf-8")
    (routes / ".pinpals" / "file_checkpoints" / "b.bak").write_text("x", encoding="utf-8")
    rec.commit_post()
    assert log.all_records_for_session(SESSION) == []


def test_sr_link_swap_undo_last_never_writes_through(project, default_log):
    from server.routes.engine_rebuild_revert_core import revert_last
    log, session = default_log
    sid = session("undolast")
    ws, outside = project
    target = _write_old(ws / "sub" / "a.txt", "v1\n")
    rec = BashMutationRecorder(str(ws), sid, edit_log=log, tool_use_id="")
    rec.capture_pre()
    target.write_text("v2\n", encoding="utf-8")
    rec.commit_post()
    _write_old(outside / "a.txt", "v2\n")
    _swap_for_link(ws / "sub", outside)
    chats = ws.parent / "relay" / "workspaces" / "u-sr" / "chats"
    result = revert_last(sid, "sub/a.txt", str(ws), str(chats))
    assert not result.reverted and result.kind == "hash_mismatch"
    assert result.error == LEADS_ELSEWHERE_WORDS
    assert (outside / "a.txt").read_text(encoding="utf-8") == "v2\n"


def test_sr_undo_floor_outside_project(project):
    # A file outside the project as spelled (a chat file) is judged only for protected places.
    from server.engine_rebuild import portable_revert_path as prp
    ws, outside = project
    plain = _write_old(outside / "chat.json", "{}")
    key = _write_old(outside / ".env", "A=1")
    assert prp.undo_leads_elsewhere(str(plain)) is False
    assert prp.undo_leads_elsewhere(str(key)) is True
    assert prp.undo_leads_elsewhere(str(ws / "new" / "file.txt")) is False


def test_sr_timeout_huge_int_run_ends(relay, tmp_path, default_log):
    # The same number as a run's limit: a limit past any clock is no limit, never a raise.
    _log, session = default_log
    sid = session("hugerun")
    (relay / "tool_timeouts.json").write_text('{"bash": 1%s}' % ("0" * 400), encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    result = BashTool().execute({"command": "echo ran-to-the-end"}, _ctx(work, sid))
    assert "ran-to-the-end" in result.content


# ---------------------------------------------------------------------------
# The S2 re-check round (fix-2, 2026-12-02): the plan's row "the S2 re-check round"
# ---------------------------------------------------------------------------

LEADS_ELSEWHERE_WORDS = ("sub/a.txt now leads somewhere else through a link, or to a protected "
                         "file, so undo left it as it is.")


def _vendored_then_linked(ws: Path, log: EditLog, session: str) -> tuple:
    """The command copies the source over a vendored copy (recorded); later the copy's
    folder is replaced by a link to the source folder, which holds the same text."""
    vendored = _write_old(ws / "sub" / "a.txt", "vendored copy v0\n")
    source = _write_old(ws / "other" / "a.txt", "original v1\n")
    _write_old(ws / "sub" / "b.txt", "b\n")
    _write_old(ws / "other" / "b.txt", "b\n")
    rec = BashMutationRecorder(str(ws), session, edit_log=log, tool_use_id="tu-sr")
    rec.capture_pre()
    vendored.write_text("original v1\n", encoding="utf-8")         # the command's cp
    rec.commit_post()
    assert [Path(r.path).name for r in log.all_records_for_session(session)] == ["a.txt"]
    _swap_for_link(ws / "sub", ws / "other")                       # later: an npm-link step
    return vendored, source


def test_sr_undo_inside_link_later_left_on_execute(project):
    ws, _outside = project
    log = EditLog()
    vendored, source = _vendored_then_linked(ws, log, SESSION)
    result = _undo_in(log, ws, vendored)
    assert result.succeeded == 0
    assert [s.reason for s in result.skipped_drifted] == ["leads_elsewhere"]
    from server.engine_rebuild import portable_revert_path as prp
    assert prp.kept_words(str(vendored), "leads_elsewhere") == LEADS_ELSEWHERE_WORDS
    assert source.read_text(encoding="utf-8") == "original v1\n", "the source is never written"
    assert (ws / "other" / "b.txt").read_text(encoding="utf-8") == "b\n"


def test_sr_undo_inside_link_later_left_on_revert_last(project, default_log):
    from server.routes.engine_rebuild_revert_core import revert_last
    log, session = default_log
    sid = session("insidelink")
    ws, _outside = project
    _vendored, source = _vendored_then_linked(ws, log, sid)
    chats = ws.parent / "relay" / "workspaces" / "u-sr" / "chats"
    result = revert_last(sid, "sub/a.txt", str(ws), str(chats))
    assert not result.reverted and result.kind == "hash_mismatch"
    assert result.error == LEADS_ELSEWHERE_WORDS
    assert source.read_text(encoding="utf-8") == "original v1\n"
    assert (ws / "other" / "b.txt").read_text(encoding="utf-8") == "b\n"


class _Owner:
    """Something a window can belong to (a recorder, in the product)."""


def test_sr_overlap_survives_clock_step(tmp_path, monkeypatch):
    real = time.time_ns
    a = ide_write_ledger.open_window(owner_a := _Owner(), "chat-a", str(tmp_path))
    stepped = types.SimpleNamespace(time_ns=lambda: real() - 3_600_000_000_000,
                                    monotonic=time.monotonic, monotonic_ns=time.monotonic_ns)
    monkeypatch.setattr(ide_write_ledger, "time", stepped)        # the wall clock steps back 1 h
    b = ide_write_ledger.open_window(owner_b := _Owner(), "chat-b", str(tmp_path))
    try:
        assert b in ide_write_ledger.overlapping(a)
        assert a in ide_write_ledger.overlapping(b)
    finally:
        ide_write_ledger.close_window(a, done=True)
        ide_write_ledger.close_window(b, done=True)
    del owner_a, owner_b


def test_sr_overlap_measured_to_settle(tmp_path):
    # Chat B's command starts while chat A's second look runs and changes a file A's
    # look then sees: A cannot tell it apart, so it is withheld, never A's.
    _write_old(tmp_path / "app.py", "v0\n")
    a, log_a = _window_recorder(tmp_path, "chat-a")
    real_walk = a._walk
    held = {}

    def second_look(stop):
        if stop is None and "b" not in held:
            held["b"] = _window_recorder(tmp_path, "chat-b")
            (tmp_path / "app.py").write_text("v1 by b\n", encoding="utf-8")
        return real_walk(stop)
    a._walk = second_look
    a.commit_post()
    assert log_a.all_records_for_session("chat-a") == []
    assert "app.py: a command in another chat was running at the same time" in _notes(a)
    held["b"][0].commit_post()


def test_sr_windows_keyed_by_folder(tmp_path):
    one, two = tmp_path / "project-one", tmp_path / "project-two"
    target = _write_old(one / "app.py", "v0\n")
    _write_old(two / "x.py", "x\n")
    a, log_a = _window_recorder(one, "chat-a")
    b, _log_b = _window_recorder(two, "chat-b")                    # another project's command
    target.write_text("v1 by a\n", encoding="utf-8")
    a.commit_post()
    b.commit_post()
    assert [Path(r.path).name for r in log_a.all_records_for_session("chat-a")] == ["app.py"]
    assert "another chat" not in _notes(a)
    # The other side: a window on a folder that contains this one still overlaps.
    c, log_c = _window_recorder(one, "chat-c")
    d, _log_d = _window_recorder(tmp_path, "chat-d")
    target.write_text("v2\n", encoding="utf-8")
    c.commit_post()
    d.commit_post()
    assert log_c.all_records_for_session("chat-c") == []
    assert "app.py: a command in another chat was running at the same time" in _notes(c)


def test_sr_hard_link_words_say_same_file(tmp_path, monkeypatch):
    secret = _write_old(tmp_path / ".env", "A=SECRET-VALUE-0xC0FFEE\n")
    try:
        os.link(secret, tmp_path / "notes.txt")
    except (OSError, NotImplementedError):
        pytest.skip("this machine cannot make a hard link")
    log = EditLog()
    rec = _recorder(tmp_path, log)
    with open(secret, "w", encoding="utf-8") as fh:
        fh.write("A=ROTATED-0xBEEF\n")
    rec.commit_post()
    notes = _notes(rec)
    assert "notes.txt: the same file as a protected one" in notes
    assert "notes.txt: a protected file (named like a credential file)" not in notes
    assert ".env: a protected file (named like a credential file)" in notes
    assert "ROTATED" not in notes and "SECRET" not in notes


def test_sr_undo_through_a_link_that_was_there_is_left_not_written(project):
    # The R1 floor's cost, fail closed: a path spelled through a link that ALREADY led
    # elsewhere inside the project (an edit tool's record keeps no note of where it led)
    # is left with the same words, never written blind.
    from server.engine_rebuild import portable_revert_path as prp
    ws, _outside = project
    real = _write_old(ws / "packages" / "lib" / "a.txt", "v1\n")
    _link(ws / "lib", ws / "packages" / "lib", folder=True)
    assert prp.undo_leads_elsewhere(str(ws / "lib" / "a.txt")) is True
    assert prp.undo_leads_elsewhere(str(real)) is False, "its own spelling still restores"


def test_sr_window_folder_unresolvable_meets_every_window(tmp_path, monkeypatch):
    # Fail closed: a window whose folder cannot be resolved meets windows on any folder.
    a = ide_write_ledger.open_window(owner_a := _Owner(), "chat-a", str(tmp_path / "one"))

    def broken(path):
        raise OSError("cannot resolve")
    monkeypatch.setattr(ide_write_ledger, "key_of", broken)
    b = ide_write_ledger.open_window(owner_b := _Owner(), "chat-b", str(tmp_path / "two"))
    try:
        assert b.folder == ""
        assert b in ide_write_ledger.overlapping(a) and a in ide_write_ledger.overlapping(b)
    finally:
        ide_write_ledger.close_window(a, done=True)
        ide_write_ledger.close_window(b, done=True)
    del owner_a, owner_b
