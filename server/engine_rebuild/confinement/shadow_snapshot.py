"""Batch-scoped shadow snapshot + staged-delete trash (spec §6.6 recoverability).

Captures the pre-mutation RAW BYTES of every target in a staged batch before
Phase 2 swaps run, using the StagedOperation.backup bytes the staging area
already holds for its own rollback (staging.py:279-290). Binary-safe -- covers
the non-UTF-8 files EditLog's str-only records skip (staging.py:610-620).
Staged DELETE victims land under deleted/ inside the batch dir: every staged
delete is recoverable post-commit. NOT covered (honest boundary): shell-tool
deletes (rm / Remove-Item bypass staging entirely) -- those close at T1/T2.

NEVER touches git (binding: the workers-never-stash rule is a design input here
-- recovery must not collide with user git state). Plain files only.

Lifecycle (lens 2): GROWS one dir per batch; BOUNDED per session by max_batches
+ max_age_days (PRUNED oldest-first on every capture), and BOUNDED across the
whole store by a one-time base-dir orphan sweep at first capture (max_age_days
reap of every OTHER session's stale batches + a max_sessions total-session cap)
-- the fix for abandoned sessions whose lazy per-session prune never fires again.
The ACTIVE session is EXCLUDED from both reapers unconditionally (a resumed
dormant session carries an OLD dir mtime until its capture writes). All
user-purgeable (plain files).
Failure (lens 6): capture is best-effort -- a snapshot error logs loudly and the
commit proceeds; per-op errors are recorded in the manifest, never raised. The
orphan sweep and prune are best-effort + logged; neither ever blocks capture.

Path representation (Design Decision): manifest original_path is normalised via
Path.as_posix() so the recovery manifest is separator-consistent and portable
across the store's lifetime. Forward-slash paths remain restorable on Windows
(pathlib accepts them). See the module guide's Design Decisions section.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

_MAX_BATCHES_DEFAULT = 20
_MAX_AGE_DAYS_DEFAULT = 7
_MAX_SESSIONS_DEFAULT = 30   # total-session cap enforced by the one-time orphan sweep


class ShadowSnapshotStore:
    def __init__(
        self,
        base_dir: Path,
        *,
        max_batches: int = _MAX_BATCHES_DEFAULT,
        max_age_days: int = _MAX_AGE_DAYS_DEFAULT,
        max_sessions: int = _MAX_SESSIONS_DEFAULT,
    ) -> None:
        self._base = Path(base_dir)
        self._max_batches = max_batches
        self._max_age_secs = max_age_days * 86400
        self._max_sessions = max_sessions
        self._lock = threading.Lock()
        self._seq = 0
        self._swept_orphans = False   # one-time base-dir sweep guard (per process)

    def capture(self, session_id: str, ops) -> Path:
        """Serialize every op's backup bytes into a new batch dir; returns it.

        `ops` is any iterable of objects with .path / .op_type / .backup --
        the live StagedOperation satisfies this; tests use a stand-in.
        """
        safe_session = re.sub(r"[^A-Za-z0-9_-]", "_", session_id) or "_"
        with self._lock:
            # One-time base-dir orphan reclamation, BEFORE this batch is created so a
            # resumed dormant session's dir is observed with its true (old) mtime and
            # the name-based active-session exclusion is genuinely load-bearing.
            self._sweep_orphans_once(safe_session)
            self._seq += 1
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            batch = self._base / safe_session / f"{stamp}-{self._seq:04d}"
            batch.mkdir(parents=True, exist_ok=True)

            manifest_ops = []
            file_idx = 0
            for op in ops:
                raw_path = getattr(op, "path", "")
                original_path = Path(raw_path).as_posix() if raw_path else ""
                entry = {
                    "original_path": original_path,
                    "op_type": getattr(op, "op_type", "?"),
                    "saved_as": None,
                    "error": None,
                }
                try:
                    backup = op.backup
                    if backup is not None:
                        file_idx += 1
                        subdir = "deleted" if entry["op_type"] == "delete" else "modified"
                        rel = f"{subdir}/{file_idx:04d}-{Path(original_path).name}"
                        target = batch / rel
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(backup)
                        entry["saved_as"] = rel
                except Exception as exc:  # per-op containment (lens 6)
                    entry["error"] = repr(exc)
                    logger.warning("shadow snapshot: op capture failed for %s: %r",
                                   entry["original_path"], exc)
                manifest_ops.append(entry)

            (batch / "manifest.json").write_text(
                json.dumps({"session_id": session_id,
                            "captured_at": datetime.now(timezone.utc).isoformat(),
                            "ops": manifest_ops},
                           ensure_ascii=True, indent=1),
                encoding="utf-8",
            )
            self._prune(safe_session)
            return batch

    def _prune(self, safe_session: str) -> None:
        try:
            session_dir = self._base / safe_session
            batches = sorted(
                (p for p in session_dir.iterdir() if p.is_dir()),
                key=lambda p: p.stat().st_mtime,
            )
            now = time.time()
            for b in list(batches):
                if now - b.stat().st_mtime > self._max_age_secs:
                    shutil.rmtree(b, ignore_errors=True)
                    batches.remove(b)
            while len(batches) > self._max_batches:
                shutil.rmtree(batches.pop(0), ignore_errors=True)
        except OSError as exc:
            # pruning is best-effort, but the BOUNDED guarantee depends on it --
            # leave a forensic trail rather than swallow silently (P4-CQ LOW).
            logger.warning("shadow snapshot: prune failed for %s: %r", safe_session, exc)

    def _sweep_orphans_once(self, active_session: str) -> None:
        """One-time (per-process) base-dir reclamation of ABANDONED sessions.

        Per-session `_prune` is lazy -- it only fires when THAT session captures
        again, so a session the user walked away from keeps its batches forever
        (unbounded plaintext growth over a machine's lifetime). This sweep runs
        once, on the first capture, under the caller's lock:
          1. AGE reap: rmtree any batch older than max_age_days across every
             OTHER session dir.
          2. TOTAL-SESSION cap: keep the newest `max_sessions` session dirs by
             mtime (the active session always counts as one kept slot); rmtree the
             oldest surplus DEAD session dirs entirely.
        The ACTIVE session is EXCLUDED from BOTH reapers unconditionally: a
        RESUMED dormant session carries an OLD dir mtime until its capture writes,
        and this sweep runs first -- without the exclusion the reaper could rmtree
        the live session's dir and destroy the undo history of the session in use.
        The active session's own aging stays covered by its per-capture `_prune`,
        so the exclusion loses nothing. Best-effort + logged; never raises.
        """
        if self._swept_orphans:
            return
        self._swept_orphans = True
        try:
            if not self._base.exists():
                return
            now = time.time()
            # (1) AGE reap across OTHER sessions (active excluded by name).
            for sess in self._base.iterdir():
                if not sess.is_dir() or sess.name == active_session:
                    continue
                try:
                    for b in sess.iterdir():
                        if b.is_dir() and now - b.stat().st_mtime > self._max_age_secs:
                            shutil.rmtree(b, ignore_errors=True)
                            logger.info("shadow snapshot: reaped aged orphan batch %s", b)
                except OSError as exc:
                    logger.warning("shadow snapshot: age sweep failed for %s: %r", sess, exc)
            # (2) TOTAL-SESSION cap. The active dir is never a delete candidate but
            # occupies one kept slot, so surplus = (other dirs) + 1 - max_sessions.
            others = [
                p for p in self._base.iterdir()
                if p.is_dir() and p.name != active_session
            ]
            others.sort(key=lambda p: p.stat().st_mtime)   # oldest first
            surplus = len(others) + 1 - self._max_sessions
            for sess in others[:max(0, surplus)]:
                shutil.rmtree(sess, ignore_errors=True)
                logger.info("shadow snapshot: reaped over-cap orphan session %s", sess)
        except OSError as exc:
            logger.warning("shadow snapshot: orphan sweep failed: %r", exc)
