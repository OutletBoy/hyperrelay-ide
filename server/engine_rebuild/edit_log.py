"""edit_log.py -- Process-scoped registry of committed file mutations per session.

The Rebuild engine surfaces a Time-Travel revert capability that lets a user
undo a previously committed file edit within their session. To support that
capability, every successful staging commit emits a FileEditRecord describing
the mutation that occurred -- the path it touched, the operation type, the
content that was overwritten (the revert payload), and SHA-256 hashes of the
before / after content for verification.

This module owns the registry that those records flow into.

HOTFIX 2026-05-22 (psi): the Wave 3d-beta-i in-memory-only design lost every
record on kill -9 / server crash, breaking revert after the Sprint 12.7
Incremental Persistence flow preserved the chat state. Records now persist
to disk at ``<storage_dir>/<session_id>.json`` via atomic tmp+rename writes,
with lazy load-from-disk on first access for each session. Stop button and
browser close (in-process) continued to work pre-HOTFIX because the singleton
survived in memory; kill -9 wiped it and the chat carried tool_use blocks
with no matching FileEditRecord, so the revert UI surfaced cards whose
backing records had vanished. Persistence closes the gap.

Concurrency model:
    A single threading.Lock guards every read and every write of the
    internal storage map. Read accessors return defensive copies so callers
    can iterate without holding the lock. The lock granularity is whole-log
    rather than per-session because contention on the registry is expected
    to be negligible -- one process records on the order of seconds-apart
    edits during normal interactive use; even the highest fan-out scenario
    (parallel agents committing concurrently) bottoms out at well under
    100 records/second, which a single uncontended Lock handles trivially.
    Disk writes happen inside the lock; the per-record persist payload is
    a few KB so the additional latency is dominated by fsync-class costs
    rather than serialization.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from server.engine_rebuild.edit_log_undone import UndoneStore, undone_path_for
# Track-3 S2: the glob (`glob`) + name-derivation (`sanitize_session_component`)
# that the old chat-stem partition key needed are GONE -- the EditLog is keyed on
# the chat's minted chat_uuid (exact-match via resolve_chat_uuid). _session_path
# does its own inline traversal-safety encoding; sanitize_session_component lives
# on in session_ids.py for the write-side _resolve_session_id fallback.

_log = logging.getLogger(__name__)

__all__ = [
    "FileEditRecord",
    "EditLog",
    "compute_content_hash",
    "get_default_edit_log",
    "newline_view",
]


# ---------------------------------------------------------------------------
# Hashing helper
# ---------------------------------------------------------------------------


def compute_content_hash(content: str) -> str:
    """Return the lowercase SHA-256 hex digest of the UTF-8 encoding of *content*.

    Returns the empty-string hash
    `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`
    when *content* is the empty string. Used by callers that capture
    pre/post mutation state so the revert route can verify the on-disk
    file has not drifted out-of-band before applying the revert.
    """
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def newline_view(text: str) -> str:
    """Return *text* with ``\\r\\n`` and lone ``\\r`` turned into ``\\n``.

    The exact translation ``Path.read_text`` applies. The undo record's post
    hash is taken over this view and both undo checks hash the file read
    through ``read_text``, so the two sides agree on "the same text": an
    editor flipping a file between LF and CRLF is not a change.
    """
    return text.replace("\r\n", "\n").replace("\r", "\n")


# ---------------------------------------------------------------------------
# Chat-UUID seam (Track-3 S2)
# ---------------------------------------------------------------------------


def resolve_chat_uuid(chat_file: str) -> str | None:
    """Resolve a chat filename to its minted chat_uuid by reading the chat file
    EXACTLY (state.chats_dir / basename) through the chat_io chokepoint -- never a
    glob. Reads state.chats_dir DYNAMICALLY at call time: chats_dir is
    workspace-scoped and changes on project switch, so it is NOT bound once -- the
    seam reads the same live value every route handler uses, which removes the
    wired-to-None binding blind spot entirely.

    Returns None GRACEFULLY (never raises) when: state/chats_dir is unavailable,
    the file is absent (deleted / re-minted chat -- the b227ad7 orphan-edge), or
    the chat is still a pre-mint BARE array (dual-read stays). None means 'no
    chat-scoped session' -> callers resolve to no records, never crash.
    """
    if not isinstance(chat_file, str) or not chat_file:
        return None
    try:
        from server.routes.shared_state import state
        from server.core.chat_io import load_chat_messages
        chats_dir = getattr(state, "chats_dir", None)
        if not chats_dir:
            return None
        name = os.path.basename(chat_file)
        if not name.endswith(".json"):
            name += ".json"
        uuid_val, _ = load_chat_messages(Path(chats_dir) / name)  # fail-safe (None,[]) on absent/bare
        return uuid_val
    except Exception:
        return None   # seam is total: any resolution failure -> no records, never a crash


# ---------------------------------------------------------------------------
# Record dataclass
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class FileEditRecord:
    """One committed file mutation in a session's edit timeline.

    Frozen so the recorded payload cannot drift between commit time and
    revert time: the revert path depends on `pre_content` being byte-for-byte
    the original on-disk content as it existed before the mutation. A
    mutation of the record after recording would silently corrupt that
    payload.
    """

    edit_id: str
    """Unique identifier for this record within the process lifetime.

    Generated as ``uuid.uuid4().hex`` -- 32 lowercase hex chars, no dashes.
    Stable across the lifetime of the EditLog instance.
    """

    session_id: str
    """The originating session this mutation belongs to.

    Records are partitioned by session at every read accessor. Two
    sessions that mutate the same path see no cross-talk.
    """

    timestamp_iso: str
    """Wall-clock UTC timestamp at record-creation time, ISO-8601 formatted.

    Used for ordering when ``all_records_for_session`` is called and for
    display surfaces in the revert UI.
    """

    path: str
    """Absolute path the mutation targeted.

    Callers normalize via ``str(Path(...).absolute())`` before recording so
    every record's ``path`` matches the key used elsewhere in the engine
    (FileReadTool's ``recently_read_paths`` recording convention).
    """

    operation: str
    """One of ``"edit"`` or ``"write"``.

    ``"edit"`` corresponds to a single-occurrence string replacement via
    FileEditTool / staging.stage_edit. ``"write"`` corresponds to a
    full-file write via FileWriteTool / staging.stage_write -- whether
    the write created a new file or overwrote an existing one is
    captured by ``is_create``.
    """

    pre_content: str
    """The file's full UTF-8 text content BEFORE this mutation.

    For creation operations (``is_create=True``) this is the empty string,
    which the revert path interprets as "delete the file to undo the
    creation." For edits and overwrites, this is the exact byte-equivalent
    text of the prior on-disk file -- the revert payload.
    """

    pre_content_hash: str
    """Lowercase SHA-256 hex digest of ``pre_content``.

    Stored alongside the content rather than recomputed on demand so a
    revert verifier can compare hashes without re-hashing potentially
    large content. For creates, this equals the SHA-256 of the empty
    string.
    """

    post_content_hash: str
    """Lowercase SHA-256 hex digest of the file content AFTER this mutation.

    The revert route uses this as the safety net: if the file's current
    on-disk SHA-256 does NOT match this value, the file was mutated
    out-of-band (by the user, an external tool, a concurrent process)
    and the revert is refused to avoid clobbering uncommitted work.
    """

    is_create: bool
    """True if this mutation created a new file that did not previously exist.

    When True, ``pre_content`` is the empty string and ``pre_content_hash``
    is the empty-string SHA-256. The revert path consumes this flag to
    decide between "restore prior content" and "delete the created file."
    """

    agent_id: str | None = None
    """Track-3 S2: which agent authored this mutation.

    With the EditLog now partitioned on ``chat_uuid`` (one file per chat,
    not per ``<chat>__<agent>`` pair), the agent is no longer encoded in the
    storage key. ``agent_id`` demotes it to a record FIELD so a chat-scoped
    (one-file) query can still distinguish which agent wrote each record.

    Optional, default ``None``: existing record-construction call sites that
    do not carry an agent in scope keep working unchanged (they record
    ``None``), and old on-disk records deserialized via ``FileEditRecord(**entry)``
    -- which predate the field -- default to ``None`` without migration. Per
    the S2 Q2 ruling this is FIELD-ONLY; threading the live write path
    (staging / bash recorders) to populate it is a deferred follow-up. Revert
    is chat-scoped and does not depend on this field.
    """

    path_portable: bool = False
    """Track-3 S4: True iff ``path`` is a PROJECT-RELATIVE (move-stable) key.

    False for outside-root edits (``path`` is absolute, non-portable) and for
    legacy/dual-read records that predate S4 (default). The revert resolver
    keys on this to choose relative-resolution vs in-place.
    """

    origin_project: str | None = None
    """Track-3 S4: the write-time project marker UUID, stamped ONLY on
    outside-root (non-portable) records, consulted ONLY for the refuse-after-move
    check (current project_uuid != origin_project -> refuse). None for in-root and
    legacy records (default; deserialized old records get None without migration).
    """

    tool_use_id: str = ""
    """cardrevert (C1): id of the tool_use block that produced this change.

    Persisted via dataclasses.asdict; older session JSONs without this key
    deserialize as "" via FileEditRecord(**entry).
    """


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


class EditLog:
    """Process-scoped registry of file edits per session.

    In-memory for Wave 3d-beta-i; persistence across process restart is
    out-of-scope (a later slice may add disk-backed persistence). Thread-safe
    via a single lock guarding every public method.

    Internal storage is a single ``dict[session_id -> list[FileEditRecord]]``
    holding records in insertion order. ``most_recent_for_path`` performs a
    reverse linear scan over the session's list -- O(n_session) but n is
    bounded in practice (interactive sessions accumulate on the order of
    tens of records, not thousands). The simpler shape was chosen over a
    nested ``dict[(session, path) -> list]`` because the cost of two parallel
    indexes is paid on every record() and every reset_session() and the
    benefit (constant-time path lookup) is irrelevant at the scale this
    registry actually operates at.
    """

    def __init__(self, storage_dir: Path | str | None = None) -> None:
        self._records: dict[str, list[FileEditRecord]] = {}
        self._undone = UndoneStore()
        self._undone_ids = self._undone.ids          # same objects; tests clear them
        self._undone_corrupt = self._undone.corrupt
        self._loaded_sessions: set[str] = set()
        self._lock = threading.Lock()
        self._storage_dir: Path | None = Path(storage_dir) if storage_dir else None

    def set_storage_dir(self, storage_dir: Path | str | None) -> None:
        """HOTFIX-psi: late-bind the disk storage directory.

        The process-level singleton is constructed at import time before
        ``state.relay_dir`` is resolved. ``get_default_edit_log`` calls this
        once state is known so persistence kicks in for the rest of the
        process lifetime. Calling with ``None`` reverts to in-memory only.
        """
        with self._lock:
            self._storage_dir = Path(storage_dir) if storage_dir else None

    def _session_path(self, session_id: str) -> Path | None:
        if self._storage_dir is None:
            return None
        # Encode session_id to avoid path-traversal / unsafe characters.
        # session_ids are project-managed UUIDs or "chat:<name>" sentinels;
        # the slashes / colons in the latter would break filesystem paths.
        safe = session_id.replace("/", "_").replace("\\", "_").replace(":", "_")
        return self._storage_dir / f"{safe}.json"

    def _undone_path(self, session_id: str) -> Path | None:
        return undone_path_for(self._session_path(session_id))

    def _resolve_session_ids(self, session_id: str) -> list[str]:
        """Resolve a session_id (or ``chat:<file>`` sentinel) to real session_ids.

        Track-3 S2: the sentinel resolves EXACTLY to the chat's minted
        ``chat_uuid`` (one file per chat now -- agent is a record field, not a
        key) via the one ``resolve_chat_uuid`` seam. No glob, no name-derivation,
        no over-match bleed. A real (non-sentinel) session_id passes through
        unchanged. An absent / bare / re-minted chat resolves to ``[]``
        (graceful -- the b227ad7 orphan-edge: callers see no records, never a
        crash).
        """
        if not isinstance(session_id, str) or not session_id.startswith("chat:"):
            return [session_id]
        chat_uuid = resolve_chat_uuid(session_id[len("chat:"):].strip())
        return [chat_uuid] if chat_uuid else []

    def _atomic_write(self, path: Path, payload: list[dict]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_fd, tmp_path = tempfile.mkstemp(
            dir=str(path.parent), suffix=".tmp", prefix=f".{path.stem}_",
        )
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, ensure_ascii=False)
            os.replace(tmp_path, str(path))
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    def _persist_session(self, session_id: str) -> None:
        """Atomic-write the session's full record list to disk.

        Called inside the lock from record() and remove_record(). Silently
        skipped when storage_dir is unset (in-memory mode).
        """
        path = self._session_path(session_id)
        if path is None:
            return
        if not self._undone.flush(session_id, self._undone_path(session_id), self._atomic_write):
            # S2: the file keeps every record until the undone ids it guards are on disk.
            _log.warning("EditLog session %s file kept as is until its undone ids save", session_id)
            return
        records = self._records.get(session_id, [])
        payload = [dataclasses.asdict(r) for r in records]
        try:
            self._atomic_write(path, payload)
        except Exception as exc:
            _log.warning("EditLog persist failed for session %s: %s", session_id, exc)

    def _load_matching_on_disk(self, needle: str, *, include_undone: bool = False) -> None:
        if not needle or self._storage_dir is None or not self._storage_dir.exists():
            return
        for pattern in (("*.json", "*.undone") if include_undone else ("*.json",)):
            for ses_file in self._storage_dir.glob(pattern):
                derived = ses_file.stem
                if derived in self._loaded_sessions:
                    continue
                try:
                    if needle in ses_file.read_text(encoding="utf-8"):
                        self._ensure_loaded(derived)
                except Exception:
                    continue

    def _ensure_loaded(self, session_id: str) -> None:
        """Lazy-load this session's records from disk on first access.

        Records persisted by a prior process (pre kill -9 server restart)
        are reconstructed into ``self._records`` so revert callers see
        the same record stream the prior process committed.
        """
        if session_id in self._loaded_sessions:
            return
        self._loaded_sessions.add(session_id)
        self._undone.load(session_id, self._undone_path(session_id))
        path = self._session_path(session_id)
        if path is None or not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            _log.warning("EditLog load failed for session %s: %s", session_id, exc)
            return
        if not isinstance(data, list):
            return
        rebuilt: list[FileEditRecord] = []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            try:
                rebuilt.append(FileEditRecord(**entry))
            except (TypeError, ValueError) as exc:
                _log.debug("EditLog skipping malformed record in %s: %s", session_id, exc)
        if rebuilt:
            # Append rather than replace in case record() raced with load;
            # in practice _ensure_loaded runs before any record/lookup for
            # the session, but the defensive merge keeps the invariant.
            existing = self._records.setdefault(session_id, [])
            existing.extend(rebuilt)

    def record(self, record: FileEditRecord) -> None:
        """Append *record* to its session's timeline.

        The append is the only writer of the session's list. Appending in
        insertion order is what gives ``all_records_for_session`` its
        oldest-first ordering and what makes ``most_recent_for_path``'s
        reverse scan return the latest entry.

        HOTFIX-psi: also writes the session's full list to disk so a
        subsequent process restart can resume reverting prior records.
        """
        with self._lock:
            self._ensure_loaded(record.session_id)
            self._records.setdefault(record.session_id, []).append(record)
            self._persist_session(record.session_id)

    def most_recent_for_path(
        self, session_id: str, path: str
    ) -> FileEditRecord | None:
        """Return the latest committed record for ``(session_id, path)``, or None.

        ``session_id`` may be a real session_id or the ``chat:<file>``
        sentinel; sentinels resolve to the union of all real sessions for
        that chat. The most recent record (by timestamp_iso) for the given
        path across all resolved sessions is returned. ``None`` if no
        matching records exist.
        """
        with self._lock:
            resolved_ids = self._resolve_session_ids(session_id)
            best: FileEditRecord | None = None
            for sid in resolved_ids:
                self._ensure_loaded(sid)
                session_records = self._records.get(sid)
                if not session_records:
                    continue
                for record in reversed(session_records):
                    if record.path == path:
                        if best is None or record.timestamp_iso > best.timestamp_iso:
                            best = record
                        break
            return best

    def _has_tool_use_id_locked(
        self, tool_use_id: str, exclude_sids: tuple[str, ...] | list[str] = ()
    ) -> bool:
        """True iff any session holds *tool_use_id* or another session undid it."""
        if not tool_use_id:
            return False
        self._load_matching_on_disk(tool_use_id, include_undone=True)
        for session_records in self._records.values():
            for rec in session_records:
                if rec.tool_use_id == tool_use_id:
                    return True
        return self._undone.undone_elsewhere(tool_use_id, exclude_sids)

    def find_for_revert(
        self, session_id: str, path: str, tool_use_id: str = ""
    ) -> tuple[FileEditRecord | None, bool]:
        """Resolve which record on ``(session_id, path)`` a revert request targets.

        Returns ``(record, blocked_by_later)``:
          - ``(None, False)`` when no matching record exists (``no_history``).
          - ``(record, True)`` when *tool_use_id* names an older record on *path*
            while a newer record on the same path still stands.
          - ``(record, False)`` when the target is the newest record on *path*
            (including when *tool_use_id* is ``""`` or targets a pre-cardrevert
            record whose ``tool_use_id`` is ``""``).
        """
        with self._lock:
            resolved_ids = self._resolve_session_ids(session_id)
            ordered: list[tuple[str, int, FileEditRecord]] = []
            for sid in resolved_ids:
                self._ensure_loaded(sid)
                session_records = self._records.get(sid)
                if not session_records:
                    continue
                for idx, rec in enumerate(session_records):
                    if rec.path == path:
                        ordered.append((rec.timestamp_iso, idx, rec))
            if not ordered:
                return None, False
            if len(resolved_ids) > 1:
                ordered.sort(key=lambda item: (item[0], item[1]))
            path_records = [item[2] for item in ordered]
            if not tool_use_id:
                return path_records[-1], False
            for idx in range(len(path_records) - 1, -1, -1):
                if path_records[idx].tool_use_id == tool_use_id:
                    return path_records[idx], idx < (len(path_records) - 1)
            if self._undone.refuses(resolved_ids, tool_use_id):
                return None, False
            if path_records[-1].tool_use_id == "" and not self._has_tool_use_id_locked(
                tool_use_id, exclude_sids=resolved_ids
            ):
                self._undone.claim(path_records[-1].edit_id, tool_use_id)  # S1
                return path_records[-1], False
            return None, False

    def all_records_for_session(self, session_id: str) -> list[FileEditRecord]:
        """Return a chronological list of every record for *session_id*.

        ``session_id`` may be a real session_id or the ``chat:<file>``
        sentinel; sentinels resolve to the union of records from all real
        sessions for that chat, sorted chronologically. Returns a defensive
        copy so the caller can iterate or reorder without affecting the
        registry. Empty list if no resolved session has records.
        """
        with self._lock:
            resolved_ids = self._resolve_session_ids(session_id)
            records: list[FileEditRecord] = []
            for sid in resolved_ids:
                self._ensure_loaded(sid)
                session_records = self._records.get(sid)
                if session_records:
                    records.extend(session_records)
            if len(resolved_ids) > 1:
                records.sort(key=lambda r: r.timestamp_iso)
            return records

    def later_change_matches(self, record: FileEditRecord, content_hash: str) -> bool:
        """True iff a NEWER record on ``record.path`` left the file at *content_hash*.

        Lazy-loads unloaded on-disk session files whose raw JSON contains
        *content_hash* (matching ``remove_record``), then scans every loaded
        session. Within one session's ordered timeline, a higher list index
        breaks a timestamp tie.
        """
        with self._lock:
            self._load_matching_on_disk(content_hash)
            for session_records in self._records.values():
                rec_idx = next(
                    (i for i, r in enumerate(session_records) if r.edit_id == record.edit_id),
                    None,
                )
                for idx, other in enumerate(session_records):
                    if other.path == record.path and other.post_content_hash == content_hash:
                        if other.timestamp_iso > record.timestamp_iso or (
                            rec_idx is not None and idx > rec_idx
                        ):
                            return True
            return False

    def remove_record(self, edit_id: str) -> bool:
        """Remove the record whose ``edit_id`` matches; return True iff removed.

        The revert route calls this after a successful revert so the
        record cannot be reverted twice (which would re-apply stale
        pre_content over the now-current state). Returns False if no
        record with that id exists in any session -- callers can use
        the return value to decide whether to surface a "no record found"
        error to the UI.

        HOTFIX-psi: re-persists the affected session's list to disk so the
        deletion survives process restart.
        """
        with self._lock:
            self._load_matching_on_disk(edit_id)
            for session_id, session_records in self._records.items():
                for index, record in enumerate(session_records):
                    if record.edit_id == edit_id:
                        del session_records[index]
                        self._undone.mark(session_id, record)
                        self._persist_session(session_id)
                        return True
            return False

    def reset_session(self, session_id: str) -> None:
        """Clear every record for *session_id*; leave other sessions intact.

        Idempotent: calling on a session with no records is a no-op.
        Used at session-end cleanup so a long-running process does not
        accumulate records from sessions that have terminated.

        HOTFIX-psi: also removes the on-disk session file so future
        ``_ensure_loaded`` calls do not re-hydrate cleared records.
        """
        with self._lock:
            dropped = self._records.pop(session_id, None) or []
            self._undone.forget(session_id, [r.edit_id for r in dropped])
            self._loaded_sessions.discard(session_id)
            for target_path in (self._session_path(session_id), self._undone_path(session_id)):
                if target_path is not None:
                    try:
                        target_path.unlink()
                    except FileNotFoundError:
                        pass
                    except OSError as exc:
                        _log.warning("EditLog reset_session unlink failed: %s", exc)


# ---------------------------------------------------------------------------
# Process-level singleton
# ---------------------------------------------------------------------------


_default_log: EditLog = EditLog()


def get_default_edit_log() -> EditLog:
    """Return the process-level singleton EditLog.

    Production code paths (T2 staging integration, T3 revert route) consume
    this singleton so every commit and every revert sees the same registry.
    Tests should construct fresh ``EditLog()`` instances rather than
    consuming the singleton -- the singleton's state outlives any individual
    test and would otherwise contaminate later tests.

    HOTFIX-psi: lazily binds the singleton's storage_dir to
    ``<state.relay_dir>/edits/`` on the first call once shared state has
    been initialized. Subsequent calls are no-ops because storage_dir is
    already set. This avoids requiring a separate init hook at server boot.
    """
    if _default_log._storage_dir is None:
        try:
            from server.routes.shared_state import state
            if state.relay_dir:
                _default_log.set_storage_dir(Path(state.relay_dir) / "edits")
        except Exception:
            # State not yet initialized (test imports, early bootstrap);
            # remain in-memory and retry next call.
            pass
    return _default_log


# Helper used internally by record-creation call sites; not exported because
# T2 and T3 will assemble FileEditRecord instances directly with their own
# resolved values rather than going through a factory. Kept as a documented
# pattern for new callers.
def _new_record_id() -> str:
    """Return a fresh hex-only UUID4 for use as a FileEditRecord ``edit_id``."""
    return uuid.uuid4().hex


def _now_iso_utc() -> str:
    """Return the current UTC time as an ISO-8601 string with timezone suffix.

    Mirror helper for record-creation call sites that need the canonical
    ``timestamp_iso`` shape consumed by ``FileEditRecord``.
    """
    return datetime.now(timezone.utc).isoformat()
