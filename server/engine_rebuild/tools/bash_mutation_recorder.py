"""BashMutationRecorder -- what a shell command changed in the working folder, for undo.

Sprint 12.6 Slice 12c; rebuilt by toolsfirst S2 shellrecord (plan:
docs/PLANS/ide-product/2026-12-02-toolsfirst-the-ides-tools-work-like-claude-codes.md;
guide: docs/Master-Project-Guide/rebuild/backend/tools/bash-tool.md).

A shell command (bash, PowerShell, a REPL snippet) writes files without the
staging area, so no FileEditRecord would exist for what it changed and undo
could not put it back. The recorder looks at the working folder before the
command and after it, and writes one record per file the command created,
changed or deleted into the same EditLog the edit tools use. ``record_around``
is the one wrapper the three shell tools run their command inside.

What it promises:

* Its files come from ``search_walk`` (the search tools' walker): the secret
  floor on the resolved AND the spelled path, Stop between files, a file cap.
  A folder in ``_EXCLUDED_DIRS`` (the worktrees folder included), the IDE's own
  checkpoint store (``_EXCLUDED_PATHS``) and any link or junction folder are
  never entered; a file link leading outside the folder is dropped by the floor.
* The second look judges every file it looks at again through the same floor,
  at that moment: a file whose folder the command turned into a link or a
  junction now leads somewhere else, so it is never read and gets no record
  (undo would write through the link); the result names it. A hard link to a
  protected file is protected too.
* A protected file (one named like a credential) is never read and never
  saved: its change is told in plain words, in the tool result, and undo will
  not restore it. So is a file over 5 MB, a file that is not text, and a file
  that was still changing while it was read.
* The second look reads only files whose stat changed (size, modified time,
  file id, and on POSIX the change time); a file written moments before the
  first look is read anyway, as a coarse file clock cannot vouch for it.
* A file the first look could not read is never recorded as created (undo
  would delete it): the result names it if it changed.
* A change the IDE made itself in the window (``ide_write_ledger``) is not the
  command's. Nor is one made while another shell window on this folder, or one
  inside or around it, was open (another chat's command; a window lasts until
  its second look ends): it is named in both results and undone by neither. A
  change by an outside program cannot be told apart by any stat:
  undo restores a shell change only while the file still holds what the
  command left (``revert_engine_redux``'s drift gate), and otherwise leaves it.
* A Stop during the first look keeps the command from starting; a Stop during
  the command still gets the second look. A recorder failure never breaks the
  shell: the command runs unrecorded.
"""
from __future__ import annotations

import dataclasses
import hashlib
import logging
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from server.engine_rebuild import ide_write_ledger
from server.engine_rebuild.confinement.path_spelling import resolve_plain
from server.engine_rebuild.edit_log import (
    EditLog,
    FileEditRecord,
    compute_content_hash,
    get_default_edit_log,
    newline_view,
)
from server.engine_rebuild.tools import search_walk

__all__ = ["BashMutationRecorder", "open_recorder", "record_around"]

_log = logging.getLogger(__name__)

_EXCLUDED_DIRS = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
    ".hyperrelay-worktrees",   # the IDE's own worktree copies (worktree_manager.py)
})
#: The IDE's own stores inside a project, by place: what the IDE writes there
#: (a checkpoint, its ledger) is never a command's change to undo.
_EXCLUDED_PATHS = (".pinpals/file_checkpoints", ".hyperrelay/checkpoints")
_MAX_TRACKED_FILE_BYTES = 5 * 1024 * 1024  # 5 MB ceiling per saved file
_MAX_FILES = search_walk.MAX_FILES
#: A file modified this close before the first look is read again whatever its
#: stat says: a same-size rewrite inside one tick of a coarse clock (FAT's two
#: seconds) leaves size and modified time unchanged.
_RACY_NS = 2_000_000_000
_MAX_NOTE_LINES = 10

#: Why a change cannot be undone, in the words the tool result uses.
_WHY = {
    "protected": "a protected file (named like a credential file), so its contents are never saved",
    "protected_link": ("the same file as a protected one (a hard link to it), so its contents are "
                       "never saved"),
    "big": "over 5 MB, so its contents were not saved",
    "binary": "not a text file, so its contents were not saved",
    "unsteady": "it was still changing while it was read, so its contents were not saved",
    "ide": "the IDE also saved it while the command ran, so this change was left out",
    "ide_tree": ("the IDE also changed its folder (a paste, delete, create or rename) while the "
                 "command ran, so this change was left out"),
    "unreadable": "it could not be read before the command, so undo cannot restore it",
    "locked": "it could not be read after the command, so its change was not saved",
    "elsewhere": ("its folder now leads somewhere else (a link, a junction or a folder took "
                  "its place), so it was not read and undo will leave it"),
    "overlap_other": ("a command in another chat was running at the same time, so undo cannot "
                      "tell which one changed it"),
    "overlap_same": ("another command in this chat was running at the same time, so undo cannot "
                     "tell which one changed it"),
}
#: The reasons a file is protected: by its name, or as a hard link to such a file.
_PROTECTED = frozenset({"protected", "protected_link"})


@dataclasses.dataclass(frozen=True)
class _FileSnapshot:
    """A text file as the first look saw it. ``stat_sig`` is what its stat said;
    the text itself sits in the recorder's ``_snapshot_text_cache``."""

    path: str
    size: int
    content_hash: str
    stat_sig: tuple = ()


def _compute_hash(content_bytes: bytes) -> str:
    return hashlib.sha256(content_bytes).hexdigest()


def _read_bytes(path: str) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def _stat(path: str) -> Optional[os.stat_result]:
    try:
        return os.stat(path)
    except OSError:
        return None


def _sig(st: Optional[os.stat_result]) -> Optional[tuple]:
    """What a stat says about a file's content: size, modified time, file id and,
    on POSIX, the change time (which a write moves even when mtime is put back)."""
    if st is None:
        return None
    changed = st.st_ctime_ns if os.name != "nt" else 0
    return (st.st_size, st.st_mtime_ns, st.st_ino, changed)


def _caller_tool_use_id(session_id: str) -> str:
    """Return ``ctx.tool_use_id`` when constructed from a tool's ``execute(..., ctx)``."""
    try:
        from server.engine_rebuild.tool_base import ToolContext
        ctx = sys._getframe(2).f_locals.get("ctx")
        if isinstance(ctx, ToolContext) and ctx.session_id == session_id:
            return ctx.tool_use_id or ""
    except Exception:
        pass
    return ""


class BashMutationRecorder:
    """One recording window around one shell call.

    ``capture_pre()`` before the command starts, ``commit_post()`` after it ends
    (in a ``finally``, so a failed or stopped command still records), then
    ``notes()`` for the plain lines the tool result carries."""

    def __init__(self, working_dir, session_id, *, edit_log=None, tool_use_id: str | None = None,
                 stop: Optional[Callable[[], bool]] = None):
        self._working_dir = os.fspath(working_dir)
        self._session_id = session_id
        self._edit_log = edit_log
        self._tool_use_id = (
            tool_use_id if isinstance(tool_use_id, str) else _caller_tool_use_id(session_id)
        )
        self._stop = stop
        self._pre_snapshot: dict[str, _FileSnapshot] = {}
        self._snapshot_text_cache: dict[str, str] = {}
        self._pre_other: dict[str, tuple] = {}   # key -> (stat sig, sha or None, why)
        self._pre_captured = False
        self._mark = 0.0
        self._start_ns = 0
        self._cap = _MAX_FILES
        self._real_root: Optional[Path] = None
        self._unsaved: dict[str, str] = {}       # key -> why undo cannot restore it
        self._protected_ids: set = set()         # (st_dev, st_ino) of every protected file seen
        self._window: Optional[ide_write_ledger.Window] = None
        self.stopped = False
        self.partial = False

    # -- the two looks ------------------------------------------------------

    def _walk(self, stop):
        root = str(self._real_root)
        stores = frozenset(os.path.normcase(os.path.join(root, *rel.split("/")))
                           for rel in _EXCLUDED_PATHS)
        return search_walk.walk(
            root, None, confined=True, stop=stop, max_files=self._cap,
            candidates=search_walk.pruned_files(root, _EXCLUDED_DIRS, stores))

    def _note_protected(self, hits) -> None:
        for hit in hits:
            st = _stat(str(hit.resolved))
            if st is not None:
                self._protected_ids.add((st.st_dev, st.st_ino))

    def _hard_linked_to_protected(self, st: Optional[os.stat_result]) -> bool:
        """A hard link is the same file under another name: no path check sees it."""
        return (st is not None and st.st_nlink > 1
                and (st.st_dev, st.st_ino) in self._protected_ids)

    def capture_pre(self) -> None:
        """The first look: stat every file, save the text of each one undo can restore.

        The folder is walked by its one plain, resolved spelling (a ``\\\\?\\``
        prefix or a link names the same place); a device path with no plain
        spelling raises, and ``open_recorder`` then runs the command unrecorded."""
        self._mark = ide_write_ledger.mark()
        self._start_ns = time.time_ns()
        self._window = ide_write_ledger.open_window(self, self._session_id, self._working_dir)
        try:
            self._cap = _MAX_FILES
            self._real_root = resolve_plain(self._working_dir)
            walked = self._walk(self._stop)
            self.stopped = walked.stopped
            self.partial = walked.capped
            if not self.stopped:
                self._note_protected(walked.skipped_secret)
                for hit in walked.skipped_secret:
                    sig = _sig(_stat(str(hit.resolved)))
                    if sig is not None:
                        self._pre_other[str(hit.resolved)] = (sig, None, "protected")
                for hit in walked.paths:
                    self._look_first(str(hit.resolved))
        except BaseException:
            ide_write_ledger.close_window(self._window, done=True)
            raise
        if self.stopped:                 # the command never starts: nothing to wait for
            ide_write_ledger.close_window(self._window, done=True)
        self._pre_captured = True

    def _look_first(self, key: str) -> None:
        st = _stat(key)
        sig = _sig(st)
        if sig is None:                  # listed, then not even a stat: never a create
            self._pre_other[key] = (None, None, "unreadable")
            return
        if self._hard_linked_to_protected(st):
            self._pre_other[key] = (sig, None, "protected_link")
            return
        if sig[0] > _MAX_TRACKED_FILE_BYTES:
            self._pre_other[key] = (sig, None, "big")
            return
        try:
            data = _read_bytes(key)
        except OSError:                  # held open, or no right to read: never a create
            self._pre_other[key] = (sig, None, "unreadable")
            return
        after = _sig(_stat(key))
        if after != sig:
            self._pre_other[key] = (after or sig, None, "unsteady")
            return
        sha = _compute_hash(data)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            self._pre_other[key] = (sig, sha, "binary")
            return
        self._pre_snapshot[key] = _FileSnapshot(path=key, size=sig[0], content_hash=sha,
                                                stat_sig=sig)
        self._snapshot_text_cache[key] = text

    def _racy(self, sig: tuple) -> bool:
        edge = self._start_ns - _RACY_NS
        return sig[1] >= edge or (sig[3] != 0 and sig[3] >= edge)

    def _diff_against_current(self) -> list[dict]:
        """The second look. Returns the changes undo can restore, oldest view first;
        fills ``_unsaved`` with the ones it cannot. Never honours Stop: the
        person's Stop must not cost them the record of what already changed."""
        if not self._pre_captured or self.stopped:
            return []
        found: list[tuple] = []          # (key, kind, payload)
        walked = self._walk(None)
        if walked.capped:
            self.partial = True
        self._note_protected(walked.skipped_secret)
        visited: set[str] = set()
        for hit in walked.skipped_secret:
            key = str(hit.resolved)
            if key not in visited:
                visited.add(key)
                self._look_again_protected(key, found)
        for hit in walked.paths:
            key = str(hit.resolved)
            if key not in visited:
                visited.add(key)
                self._look_again(key, found)
        leftover = [k for k in list(self._pre_snapshot) + list(self._pre_other) if k not in visited]
        self._look_again_leftover(leftover, found)
        return self._settle(found)

    def _look_again_leftover(self, keys: list, found: list) -> None:
        """The first look's files the second walk did not reach: deleted, past the
        cap this time, or below a folder the command turned into a link. Each is
        judged by the floor NOW, before any stat or read; one that no longer
        resolves to the very place the first look saw leads somewhere else."""
        if not keys:
            return
        verdicts = search_walk.places(keys, str(self._real_root), confined=True)
        for key in keys:
            verdict, resolved = verdicts.get(key, ("outside", None))
            same = resolved is not None and os.path.normcase(str(resolved)) == os.path.normcase(key)
            if not same or verdict not in ("ok", "protected", "gone"):
                found.append((key, "unsaved", "elsewhere", None))   # never stat or read it
                continue
            if verdict == "protected" or self._pre_other.get(key, (0, 0, ""))[2] in _PROTECTED:
                self._look_again_protected(key, found)
            else:
                self._look_again(key, found)

    def _look_again_protected(self, key: str, found: list) -> None:
        sig = _sig(_stat(key))
        prior = self._pre_other.get(key)
        if prior is None:
            if sig is not None and not self.partial:
                found.append((key, "unsaved", "protected", sig))
        elif sig != prior[0]:
            why = prior[2] if prior[2] in _PROTECTED else "protected"
            found.append((key, "unsaved", why, sig))

    def _look_again(self, key: str, found: list) -> None:
        prior = self._pre_snapshot.get(key)
        other = self._pre_other.get(key)
        st = _stat(key)
        sig = _sig(st)
        if prior is None and other is None and self.partial:
            return                   # unwatched, or new: past the cap it cannot be told
        if sig is None:
            self._gone(key, prior, other, found)
            return
        before = prior.stat_sig if prior is not None else (other[0] if other else None)
        if before is not None and sig == before and not self._racy(before):
            return                   # stat unchanged: not read again
        if self._hard_linked_to_protected(st):
            found.append((key, "unsaved", "protected_link", sig))
            return
        if sig[0] > _MAX_TRACKED_FILE_BYTES:
            found.append((key, "unsaved", "big", sig))
            return
        try:
            data = _read_bytes(key)
        except OSError:
            if _stat(key) is None:
                self._gone(key, prior, other, found)
            else:
                found.append((key, "unsaved", "locked", sig))
            return
        if _sig(_stat(key)) != sig:
            found.append((key, "unsaved", "unsteady", sig))
            return
        sha = _compute_hash(data)
        if prior is not None and sha == prior.content_hash:
            return
        if other is not None and other[1] is not None and sha == other[1]:
            return
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            found.append((key, "unsaved", "binary", sig))
            return
        if prior is not None:
            found.append((key, "modified", (self._snapshot_text_cache.get(key), text), sig))
        elif other is not None:
            found.append((key, "unsaved", other[2], sig))   # its first state was never saved
        else:
            found.append((key, "created", (None, text), sig))

    def _gone(self, key, prior, other, found) -> None:
        if prior is not None:
            found.append((key, "deleted", (self._snapshot_text_cache.get(key), None), None))
        elif other is not None:
            found.append((key, "unsaved", other[2], None))

    def _settle(self, found: list) -> list[dict]:
        """Leave out what the IDE itself wrote in the window. The ledger is read
        once, after the whole second look, so a write that landed during the look
        is already noted."""
        notes = ide_write_ledger.since(self._mark) if found else []
        others = ide_write_ledger.overlapping(self._window) if found and self._window else []
        mutations: list[dict] = []
        for key, kind, payload, sig in found:
            if notes and payload != "elsewhere":
                st = _stat(key)
                verdict = ide_write_ledger.judge(
                    notes, ide_write_ledger.key_of(key), ide_write_ledger.file_state(st))
                if verdict == "ide":
                    continue
                if verdict in ("both", "tree"):
                    self._unsaved[key] = "ide" if verdict == "both" else "ide_tree"
                    continue
            if kind != "unsaved" and self._overlapped(sig, others):
                same = all(w.chat == self._window.chat for w in others)
                self._unsaved[key] = "overlap_same" if same else "overlap_other"
                continue
            if kind == "unsaved":
                self._unsaved[key] = payload
                continue
            pre_text, post_text = payload
            if kind != "created" and pre_text is None:
                continue
            mutations.append({"kind": kind, "path": key, "pre_content": pre_text,
                              "post_content": post_text})
        return mutations

    def _overlapped(self, sig: Optional[tuple], others: list) -> bool:
        """Whether a change may have been made while another window was open.
        Its time is the file's modified time (on POSIX the change time too,
        which no program can set); a deletion has none, and a time outside this
        window cannot be trusted (an archive or a copy keeps the old one), so
        both count as overlapped. A coarse file clock's tick is allowed either
        side."""
        if not others:
            return False
        if sig is None:
            return True
        when = max(sig[1], sig[3])
        own_end = self._window.end_ns if self._window.end_ns is not None else time.time_ns()
        if when < self._window.start_ns - _RACY_NS or when > own_end + _RACY_NS:
            return True
        now = time.time_ns()
        return any(w.start_ns - _RACY_NS <= when <= (w.end_ns if w.end_ns is not None else now)
                   + _RACY_NS for w in others)

    # -- the record and the words --------------------------------------------

    def commit_post(self) -> int:
        """Diff and emit FileEditRecord entries; return count emitted."""
        if not self._pre_captured:
            return 0
        if self._window is not None:
            ide_write_ledger.close_window(self._window)      # the command has ended
        try:
            return self._commit_records()
        finally:
            if self._window is not None:
                ide_write_ledger.close_window(self._window, done=True)

    def _commit_records(self) -> int:
        log = self._edit_log if self._edit_log is not None else get_default_edit_log()
        from server.engine_rebuild.portable_revert_path import (
            to_stored, current_root_and_uuid,
        )
        _root, _puid = current_root_and_uuid()
        mutations = self._diff_against_current()
        emitted = 0
        for mut in mutations:
            if mut["kind"] == "deleted":
                pre_content, post_content, is_create, operation = mut["pre_content"], "", False, "delete"
            elif mut["kind"] == "created":
                pre_content, post_content, is_create, operation = "", mut["post_content"], True, "write"
            else:  # modified
                pre_content, post_content, is_create, operation = (
                    mut["pre_content"], mut["post_content"], False, "write")
            try:
                _stored, _portable = to_stored(os.path.abspath(mut["path"]), _root)
                record = FileEditRecord(
                    edit_id=uuid.uuid4().hex,
                    session_id=self._session_id,
                    timestamp_iso=datetime.now(timezone.utc).isoformat(),
                    path=_stored,
                    path_portable=_portable,
                    origin_project=None if _portable else (_puid or None),
                    operation=operation,
                    pre_content=pre_content,
                    pre_content_hash=compute_content_hash(pre_content),
                    post_content_hash=compute_content_hash(newline_view(post_content)),
                    is_create=is_create,
                    tool_use_id=self._tool_use_id,
                )
                log.record(record)
                emitted += 1
            except Exception:
                # The command already changed the disk; a bookkeeping failure
                # must not turn its result into an error.
                continue
        return emitted

    def _shown(self, key: str) -> str:
        root = self._real_root or Path(self._working_dir)
        return search_walk.display(Path(key), root).replace("\\", "/")

    def notes(self) -> list[str]:
        """The plain lines the tool result ends with: what changed that undo
        cannot restore, and whether the record is partial. Empty when there is
        nothing to say."""
        lines: list[str] = []
        if self.partial:
            lines.append(f"Undo watched only the first {self._cap} files in this folder, so a "
                         "change to any other file cannot be undone.")
        if self._unsaved:
            lines.append("These files changed, but undo cannot restore them:")
            items = list(self._unsaved.items())
            for key, why in items[:_MAX_NOTE_LINES]:
                lines.append(f"- {self._shown(key)}: {_WHY[why]}")
            if len(items) > _MAX_NOTE_LINES:
                lines.append(f"- and {len(items) - _MAX_NOTE_LINES} more")
        return lines


# ---------------------------------------------------------------------------
# The one wrapper the shell tools run inside
# ---------------------------------------------------------------------------

def open_recorder(ctx, command) -> Optional[BashMutationRecorder]:
    """Start a recording window for one shell call, or None when there is none
    to keep: no chat, an empty command, no working folder, or a recorder that
    could not start (the command then runs unrecorded)."""
    if not getattr(ctx, "session_id", ""):
        return None
    if not isinstance(command, str) or not command.strip():
        return None
    if not getattr(ctx, "working_dir", ""):
        _log.info("shell changes are not recorded for undo: the call has no working folder")
        return None
    from server.engine_rebuild.tools.stoppable import stop_requested
    cancel = getattr(ctx, "cancel", None)
    try:
        recorder = BashMutationRecorder(
            ctx.working_dir, ctx.session_id, tool_use_id=getattr(ctx, "tool_use_id", "") or "",
            stop=(lambda: stop_requested(cancel)) if cancel is not None else None)
        recorder.capture_pre()
        return recorder
    except Exception:  # noqa: BLE001 -- the shell must run whatever the recorder does
        _log.warning("shell changes are not recorded for undo: the recorder could not start",
                     exc_info=True)
        return None


def record_around(ctx, command, start, *, what: str):
    """Run ``start()`` (the shell call, returning its ToolResult) inside a
    recording window, and end its result with the recorder's plain lines.

    A Stop during the first look returns the not-started result without
    running anything. The second look runs whatever ``start`` did, a raise
    included."""
    recorder = open_recorder(ctx, command)
    if recorder is not None and recorder.stopped:
        from server.engine_rebuild.tools.stoppable import CommandRun, command_result
        return command_result(CommandRun(stopped=True, started=False), what=what, timeout=None)
    result = None
    try:
        result = start()
    finally:
        lines: list[str] = []
        if recorder is not None:
            try:
                recorder.commit_post()
                lines = recorder.notes()
            except Exception:  # noqa: BLE001
                _log.warning("shell changes were not recorded for undo: the recorder failed",
                             exc_info=True)
    if lines and result is not None:
        result = dataclasses.replace(result, content=result.content + "\n\n" + "\n".join(lines))
    return result
