"""protected_integrity.py -- post-execution detect-and-restore net for the
HyperRelay protected safety-state surface (T1-e1s R2; the opaque-executor floor).

WHAT THIS IS (and is NOT) -- WRITE-INTEGRITY ONLY:
  A write-integrity net, NOT prevention and NOT confidentiality. It reverses any
  change an opaque executor (repl / bash / powershell) makes to a protected
  safety-state file, and reports it -- but it does NOT stop executed code from
  READING a model-readable file and copying secrets out (a workspace-file copy
  persists past any restore; a raw socket bypasses the app-level egress lock).
  The prevention wall is the planned OS-level sandbox rung (T2 spike: FS *and
  network* denial for child processes); confidentiality is closed separately (the
  secret-store relocation slice). Every claim this module makes is "write-integrity",
  never "the protected files are safe".

WHY IT EXISTS (the gap it closes): ``effects.resolve_effects`` cannot see a write
performed inside arbitrary Python (repl) or an interpreter spawned from a shell
(``bash python -c ...``) -- the payload is uninspectable, so the gate's protected-
path step never sees the effect (permission_engine.py: "Python is uninspectable...
the real boundary is the deferred OS-FS slice"). Outside bypass the repl
``requires_approval`` veto cards every use; IN bypass that veto is deliberately
overridden (ADR-053/058 walk-away), so an evasive write runs unseen. This net makes
such a write UN-STICKY: it is detected and reversed inside the same tool execution,
before the model's next step. It is detect-and-reverse, NOT prevention -- a child
process could act on tampered state within its own run; the window is a single tool
execution and the durable state is always restored. The prevention wall is the T2
OS rung.

DESIGN -- per-executor verify WINDOW (worker resolution; flagged for Spec/CQ):
  * ``begin_window()`` snapshots the protected surface into a PROCESS-RESIDENT,
    per-dispatch baseline (in-memory bytes; NEVER a disk file -- a model-reachable
    baseline file would be corrupted first, then the surface tampered freely,
    collapsing the net). The snapshot is taken at the LAST trustworthy moment:
    immediately before an opaque executor runs. Nothing but an opaque executor can
    write a protected file (file-tool, config-tool, and shell-RESOLVED writes are
    hard-blocked by the existing floor -- protected_paths / the config BLOCK), and
    opaque executors run SOLO (never a parallel batch -- they are not read-only), so
    the pre-execute snapshot always reflects a LEGITIMATE on-disk state. This
    structurally subsumes the family plan's "snapshot at server start + refresh
    after every legitimate write path": every legitimate write (a Settings
    config.json save, a consent-route a3_overseer.json write, a grant-store persist)
    that landed before the executor is captured, with NO per-writer refresh hook to
    MISS -- and a missed hook in the refresh-on-write design would FALSE-REVERT a
    legitimate user setting (a data-loss regression the plan's own "NEVER wholesale-
    revert an intact file" warns against). Adopting a tampered state as the next
    baseline is prevented by the fail-close rule below.
  * ``verify_and_restore()`` runs immediately AFTER the executor (success OR error --
    a script can write then raise) and reverses any deviation from the window
    baseline, per class.

CLASSES (derived from ``protected_paths.protected_roots()`` -- the SINGLE surface
list; never a second one):
  * CONFIG files (a3_overseer.json, config.json -- the ``.json`` roots): byte-exact
    INCLUDING the absent case -> restore the baseline bytes on any change, DELETE a
    file the executor created that was absent at baseline.
  * DIR existing files (every existing file under confinement/ | egress/ |
    snapshots/): byte-exact -> restore on any change or deletion. New files created
    during the window are allowed (snapshot semantics: "new files are fine").
  * APPEND-ONLY files (every existing file under audit/): the baseline bytes must
    remain a PREFIX of the current file -> legitimate appends survive untouched; a
    prefix violation (truncation / mid-file mutation / deletion) restores the
    baseline prefix AND captures the entire displaced content inside the tamper
    audit entry (forensic preservation -- nothing silently discarded).

FAIL-CLOSED, NEVER FAIL-OPEN (guard-the-guard): if the pre-execute snapshot cannot
be read, or a restore WRITE fails, the opaque executors are fail-closed
(``executor_fail_closed()`` -> the dispatcher refuses further repl/bash/powershell
until ``reset_state()`` -- a fresh baseline after human attention, or a server
restart). A silent skip is exactly the corrupt-baseline-then-tamper path. An
unavailable baseline still means NO restore write occurs (never write garbage).

DORMANT until the relay dir is bound (tests / early bootstrap): with no bound relay
there is no protected surface to guard, so ``is_active()`` is False and every entry
point is a no-op -- mirroring AuditLog's "relay dir not bound yet -- skip silently".

Import discipline: like ``gate`` / ``protected_paths``, NOT re-exported through
``confinement/__init__``. The audit sink + mode read are LAZY function-level imports
so there is no load-time cycle with ``tool_dispatcher`` (which calls this module).
"""
from __future__ import annotations

import json
import logging
import os
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from server.engine_rebuild.confinement.path_spelling import resolve_plain
from server.engine_rebuild.confinement.protected_paths import _relay_dir, protected_roots
from server.pathguard import is_within_lexical

__all__ = [
    "is_active",
    "executor_fail_closed",
    "begin_window",
    "verify_and_restore",
    "reset_state",
    "trusted_write",
    "write_json_trusted",
    "write_text_trusted",
    "TamperedDuringSave",
    "TAMPER_EVENT",
    "WindowBaseline",
]

_log = logging.getLogger(__name__)

# Audit event token (additive to the audit vocabulary -- see AuditLog.record_tamper).
TAMPER_EVENT = "protected_tamper_restored"

# The model-and-user-facing notice appended to the executor's tool result when a
# tamper was detected + reversed. Honest + write-integrity-scoped (per the module
# header): it states the reversal, NEVER that the files are "safe". BCG: composed
# from this function's intent, not copied from any reference or the dispatch text.
_TAMPER_NOTICE = (
    "[HyperRelay security] Executed code modified a protected safety-state file. "
    "The change was automatically reversed (write-integrity floor) and recorded to "
    "the security audit log. Do not attempt to modify HyperRelay's own safety files."
)

# Restore-write failure / snapshot-read failure fail-closes the opaque executors.
# The same lock serialises a window's snapshot, its whole check-and-restore pass
# and every trusted write (pathfloors item 13), so a legitimate save can never
# land between the comparison and the restore.
_lock = threading.RLock()
_fail_closed = False
# Every window between begin_window and verify_and_restore (identity, not value:
# two sessions can hold equal baselines).
_open_windows: list = []


@dataclass(frozen=True, eq=False)
class WindowBaseline:
    """Per-dispatch, process-resident baseline (in-memory bytes; never persisted).

    * ``config_files`` -- {path -> bytes | None}; None means absent at baseline.
    * ``dir_existing`` -- {path -> bytes} for existing files under the byte-exact dirs.
    * ``audit_existing`` -- {path -> bytes} prefix baseline for existing audit files.
    * ``caught`` -- changes a refused save already found and put back
      (``TamperedDuringSave``); reported by this window's own
      ``verify_and_restore``, with the run's session.
    """
    config_files: dict
    dir_existing: dict
    audit_existing: dict
    caught: list = field(default_factory=list)


class TamperedDuringSave(RuntimeError):
    """A trusted save found that a command still running had changed the file
    it was about to write (permsafe-B round 1, CQ I13). The change was put
    back and the save refused: a save built from what it read would otherwise
    carry the command's change into the new baseline. The message is shown to
    the person who pressed Save."""

    def __init__(self, path) -> None:
        super().__init__(
            f"Not saved: a command that is still running changed {Path(str(path)).name}, "
            "and HyperRelay put that change back. Wait for the command to finish, "
            "then save again.")


class _Save:
    """What a trusted writer wrote, by file: the baseline takes these bytes,
    never a re-read that a running command could have raced into."""

    def __init__(self) -> None:
        self.bytes: dict = {}

    def wrote(self, path, data) -> None:
        """Record *data* (bytes, or None for a deleted file) as written to *path*."""
        self.bytes[_key(path)] = data


def is_active() -> bool:
    """The guard runs only when the relay dir is bound (a real server). Dormant in
    tests / early bootstrap -- no surface to protect, so every entry point no-ops."""
    return bool(_relay_dir())


def _set_fail_closed() -> None:
    global _fail_closed
    with _lock:
        _fail_closed = True


def executor_fail_closed() -> bool:
    """True when the opaque executors must be refused (a prior snapshot-read or
    restore-write failed). Cleared only by ``reset_state()`` (server restart /
    human attention) -- fail-closed on the executor, never fail-open on the guard."""
    with _lock:
        return _fail_closed


def reset_state() -> None:
    """Re-establish a trustworthy baseline point: clear the fail-close latch. Called
    on server restart (a fresh process starts clear) and available for an operator
    re-arm after human attention."""
    global _fail_closed
    with _lock:
        _fail_closed = False


def _iter_existing_files(root: Path):
    """Yield existing regular files under a dir root (recursively), skipping the
    transient ``.tmp`` atomic-write temporaries. A file root yields itself if it
    exists. Never raises."""
    try:
        if root.is_file():
            yield root
        elif root.is_dir():
            for p in root.rglob("*"):
                try:
                    if p.is_file() and not p.name.endswith(".tmp"):
                        yield p
                except OSError:
                    continue
    except OSError:
        return


def _read_bytes(p: Path):
    """Current file bytes, or None if absent. Raises only on a genuine read error
    (permission/IO) so the caller can fail-close rather than mis-read as absent."""
    if not p.is_file():
        return None
    return p.read_bytes()


def begin_window():
    """Snapshot the protected surface into a per-dispatch WindowBaseline. Returns
    None when inactive (relay unbound) OR when the snapshot read fails (in which case
    the executors are fail-closed). The caller runs the executor ONLY on a non-None
    return."""
    if not is_active():
        return None
    with _lock:
        window = _snapshot()
        if window is not None:
            _open_windows.append(window)
        return window


def _snapshot():
    try:
        config_files: dict = {}
        dir_existing: dict = {}
        audit_existing: dict = {}
        for root in protected_roots():
            if root.suffix.lower() == ".json":
                # a3_overseer.json / config.json -- byte-exact incl. the absent case.
                config_files[str(root)] = _read_bytes(root)
            elif root.name.lower() == "audit":
                for f in _iter_existing_files(root):
                    audit_existing[str(f)] = f.read_bytes()
            else:
                # confinement / egress / snapshots -- existing-immutable, new files ok.
                for f in _iter_existing_files(root):
                    dir_existing[str(f)] = f.read_bytes()
        return WindowBaseline(config_files, dir_existing, audit_existing)
    except Exception:
        _log.warning("protected_integrity: baseline snapshot failed -- fail-closing "
                     "opaque executors", exc_info=True)
        _set_fail_closed()
        return None


def _restore(p: Path, base) -> bool:
    """Restore *p* to the baseline: write ``base`` bytes, or DELETE *p* when the
    baseline was absent (None). Returns True on success. Never raises."""
    try:
        if base is None:
            if p.is_file():
                p.unlink()
            return True
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".integrity.tmp")
        tmp.write_bytes(base)
        tmp.replace(p)
        return True
    except Exception:
        _log.warning("protected_integrity: restore write FAILED for %s", p, exc_info=True)
        return False


def _kind(base, cur) -> str:
    if base is None:
        return "created"
    if cur is None:
        return "deleted"
    return "modified"


def verify_and_restore(window, tool_name: str, session_id: str, *, keep_open: bool = False) -> str:
    """Reverse any deviation from *window*, per class. Returns the model/user-facing
    notice string when a tamper was detected + handled, else "". On a restore-write
    failure the executors are fail-closed. Never raises into the dispatch path.

    ``keep_open`` (stopall-d-fix item 4): the executor is still running (a cancel
    from outside gave up waiting for it), so the window stays open -- a trusted
    save meanwhile still becomes its baseline -- and a later call without it
    checks again when the executor really ends and closes the window."""
    if window is None:
        return ""
    # (path, kind, displaced_bytes_or_None, restore_ok)
    tampered: list[tuple] = []
    with _lock:
        try:
            tampered.extend(window.caught)
            del window.caught[:]                # each caught change is reported once
            _compare_and_restore(window, tampered)
        finally:
            if not keep_open:
                _forget(window)
    if not tampered:
        return ""

    if any(not ok for *_, ok in tampered):
        _set_fail_closed()
    _record_tamper(session_id, tool_name, tampered)
    return _TAMPER_NOTICE


def _forget(window) -> None:
    for i, w in enumerate(_open_windows):
        if w is window:
            del _open_windows[i]
            return


def _open_windows_for_tests() -> list:
    with _lock:
        return list(_open_windows)


def _key(path) -> str:
    """One spelling per file for matching a writer's path to a window's keys."""
    try:
        return os.path.normcase(str(resolve_plain(path)))
    except Exception:
        return os.path.normcase(str(path))


@contextmanager
def trusted_write(*paths):
    """Wrap a LEGITIMATE write to a protected file (a Settings save, a grant, the
    overseer consent, the audit-log trim) so that an opaque executor's window
    that is open meanwhile does not restore it away as tampering (pathfloors
    item 13, Astra finding 14).

    Holds the integrity lock across the write, then re-reads *paths* into every
    open window's baseline. A window taken before the save therefore compares
    against the saved bytes, and a tamper after the save is put back to the save.
    A file the writer creates under a protected folder joins the baseline, so it
    is guarded from then on; a file it deletes leaves the baseline. A no-op
    guard when the relay is unbound or no window is open. A re-read failure
    fail-closes the executors (guard-the-guard, as a snapshot failure does).

    permsafe-B round 1 (CQ I13): before the write, a file an open window says
    was changed since its baseline is put back, and the save is REFUSED with
    ``TamperedDuringSave`` -- the writer built its content from a read taken
    outside this lock, so writing it would make the run's change the next
    baseline. After the write the baseline takes the bytes the writer
    recorded through the yielded handle (``save.wrote(path, data)``), not a
    re-read a running command could race into; a path with none recorded is
    re-read as before."""
    with _lock:
        save = _Save()
        if _open_windows and is_active():
            _refuse_if_changed(paths)
        try:
            yield save
        finally:
            if _open_windows and is_active():
                _refresh(paths, save.bytes)


def _refuse_if_changed(paths) -> None:
    """Put back and raise ``TamperedDuringSave`` for the first of *paths* that
    an open window finds changed since its baseline. A read error fail-closes
    the executors and refuses nothing (the verify pass then restores).

    The change is reported by EVERY window that saw it, not only the oldest:
    the put-back clears it from every baseline, so a window not told here
    would never report it, and nothing says which of the runs open at the
    time made it (nightlyred 2026-10-09: a second open window took the
    report and the run under test was told nothing)."""
    for raw in paths:
        k = _key(raw)
        try:
            cur = _read_bytes(Path(raw))
        except Exception:
            _log.warning("protected_integrity: pre-save read failed for %s", raw, exc_info=True)
            _set_fail_closed()
            continue
        hits = []
        for window in list(_open_windows):
            hit = _changed_entry(window, k, cur)
            if hit is not None:
                hits.append((window, hit))
        if not hits:
            continue
        key, base, _kind0 = hits[0][1]         # the oldest run's baseline is put back
        ok = _restore(Path(key), base)
        if not ok:
            _set_fail_closed()
        for window, (wkey, _wbase, kind) in hits:
            window.caught.append((wkey, kind, cur, ok))
        for other in _open_windows:            # every run now compares to the put-back bytes
            _refresh_known(other, k, base)
        raise TamperedDuringSave(raw)


def _changed_entry(window, k, cur):
    """``(key, baseline, kind)`` when *window* holds *k* and *cur* differs from
    it by that table's rule (audit files: the baseline must stay a prefix)."""
    for table in (window.config_files, window.dir_existing, window.audit_existing):
        for key, base in table.items():
            if _key(key) != k:
                continue
            if table is window.audit_existing:
                if cur is None or not cur.startswith(base):
                    return key, base, "audit_prefix_violation"
            elif cur != base:
                return key, base, _kind(base, cur)
    return None


def write_text_trusted(path, text: str, *, atomic: bool = False, tmp=None) -> None:
    """Write *text* to *path* inside `trusted_write`, byte-for-byte as a
    text-mode UTF-8 write would (``\\n`` becomes the platform line end), and
    hand the bytes to the baseline. ``atomic`` writes a temp file (*tmp*, or
    ``<name>.tmp`` beside it) and replaces the file with it; the temp file is
    removed if the write fails."""
    data = text.replace("\n", os.linesep).encode("utf-8")
    p = Path(path)
    with trusted_write(path) as save:
        if atomic:
            t = Path(tmp) if tmp is not None else p.with_name(p.name + ".tmp")
            try:
                t.write_bytes(data)
                os.replace(t, p)
            except BaseException:
                try:
                    t.unlink()
                except OSError:
                    pass
                raise
        else:
            p.write_bytes(data)
        save.wrote(path, data)


def write_json_trusted(path, data, *, atomic: bool = False, newline: bool = False,
                       tmp=None, **dump_kwargs) -> None:
    """`json.dump` *data* to *path* inside `trusted_write`: the one-call form for
    every trusted JSON writer. ``newline`` adds the trailing line end the
    atomic writers always wrote; see `write_text_trusted` for the rest."""
    text = json.dumps(data, **dump_kwargs) + ("\n" if newline else "")
    write_text_trusted(path, text, atomic=atomic, tmp=tmp)


def _refresh(paths, wrote=None) -> None:
    roots = [(Path(r), r.suffix.lower() == ".json", r.name.lower() == "audit")
             for r in protected_roots()]
    wrote = wrote or {}
    for raw in paths:
        k = _key(raw)
        try:
            cur = wrote[k] if k in wrote else _read_bytes(Path(raw))
        except Exception:
            _log.warning("protected_integrity: trusted-write re-read failed for %s "
                         "-- fail-closing opaque executors", raw, exc_info=True)
            _set_fail_closed()
            continue
        for window in _open_windows:
            if _refresh_known(window, k, cur):
                continue
            _refresh_new(window, raw, k, cur, roots)


def _refresh_known(window, k, cur) -> bool:
    """Update every entry *k* has in *window* -- a grant store is both a config
    root and a file inside its folder, so it sits in two tables; False when it
    has none."""
    found = False
    for table in (window.config_files, window.dir_existing, window.audit_existing):
        for key in list(table):
            if _key(key) != k:
                continue
            found = True
            if cur is None and table is not window.config_files:
                del table[key]            # deleted by the writer: nothing to guard
            else:
                table[key] = cur
    return found


def _refresh_new(window, raw, k, cur, roots) -> None:
    """A file the writer created: guard it from now on, in its root's class."""
    if cur is None:
        return
    for root, is_file_root, is_audit in roots:
        rk = _key(root)
        if is_file_root:
            if rk == k:
                window.config_files[str(root)] = cur
                return
            continue
        if k != rk and is_within_lexical(rk, k):   # both already resolved
            (window.audit_existing if is_audit else window.dir_existing)[str(raw)] = cur
            return


def _compare_and_restore(window, tampered: list) -> None:
    try:
        for path, base in window.config_files.items():
            p = Path(path)
            cur = _safe_read(p)
            if cur != base:
                tampered.append((path, _kind(base, cur), cur, _restore(p, base)))
        for path, base in window.dir_existing.items():
            p = Path(path)
            cur = _safe_read(p)
            if cur != base:
                tampered.append((path, _kind(base, cur), cur, _restore(p, base)))
        for path, base in window.audit_existing.items():
            p = Path(path)
            cur = _safe_read(p)
            # Append-only: a legitimate append keeps the baseline as a PREFIX -> OK.
            # A deletion, truncation, or mid-file mutation violates the prefix.
            if cur is None or not cur.startswith(base):
                tampered.append((path, "audit_prefix_violation", cur, _restore(p, base)))
    except Exception:
        _log.warning("protected_integrity: verify pass errored", exc_info=True)
        _set_fail_closed()


def _safe_read(p: Path):
    """Read helper for verify -- an unreadable file reads as None (treated as a
    deletion/tamper rather than crashing the verify pass)."""
    try:
        return _read_bytes(p)
    except Exception:
        return None


def _record_tamper(session_id: str, tool_name: str, tampered: list) -> None:
    """Best-effort forensic audit entry (never raises into dispatch). Captures the
    tool, each restored path + kind + restore outcome, and the ENTIRE displaced
    content (the tampered bytes) so nothing is silently discarded.

    The displaced content passes through ``audit_log._scrub`` (token-shaped secrets
    redacted) before persistence -- deliberate, since ``config.json`` legitimately
    carries live keys; nothing else about the entry is truncated or discarded.

    e2-s2a: this is the point where a tamper becomes a RECORD, so it is where the
    user-side note is queued too -- one function, every recording surface. The
    notice is emitted FIRST and unconditionally, ahead of the audit-log lookup,
    because that lookup returns None when the relay dir is not yet bound and
    returns early. The user has just had a file put back underneath them; that
    they hear about it must not depend on whether the forensic sink happened to
    be available. EMIT-ONLY: nothing below reads the result, and the restore has
    already happened by the time this function is called."""
    try:
        from server.engine_rebuild.confinement import safety_notice

        paths = ", ".join(str(p) for p, *_ in tampered[:3])
        safety_notice.emit(
            "protected_restore",
            session_id=session_id,
            summary=(
                "Code that ran changed one of HyperRelay's safety files. The "
                "change was put back as it was: " + paths
            ),
        )
    except Exception:
        _log.warning("protected_integrity: safety notice emit failed", exc_info=True)
    try:
        from server.engine_rebuild.tool_dispatcher import _get_audit_log
        from server.engine_rebuild import mode_state
        log = _get_audit_log()
        if log is None:
            return
        entries = []
        for path, kind, displaced, restore_ok in tampered:
            disp_text = None
            if displaced is not None:
                try:
                    disp_text = displaced.decode("utf-8", errors="replace")
                except Exception:
                    disp_text = repr(displaced)
            entries.append({
                "path": path,
                "kind": kind,
                "restored": bool(restore_ok),
                "displaced_content": disp_text,
            })
        log.record_tamper(
            session_id,
            mode=mode_state.get_mode(session_id),
            tool_name=tool_name,
            event=TAMPER_EVENT,
            entries=entries,
        )
    except Exception:
        _log.warning("protected_integrity: tamper audit record failed", exc_info=True)
