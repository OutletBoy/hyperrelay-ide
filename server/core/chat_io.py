"""chat_io.py -- The single chokepoint for chat-file filesystem I/O.

Every read of a chat file goes through load_chat_messages; every write through
save_chat_messages. This makes "tolerates/preserves the wrapped {chat_uuid,
messages} envelope" a STRUCTURAL invariant: a future reader/writer that
hand-rolls json.loads/json.dump on a chat path fails the two-sided exhaustiveness
grep (the S1b create-mint precondition).

Layering: this module owns FILE I/O + ENCODING + ATOMICITY + FAIL-SAFE; it imports
the PURE transforms from chat_envelope (read_chat_envelope / to_chat_payload),
which stay filesystem-free and unit-testable without temp files. Locking is the
CALLER's concern -- RMW writers wrap load+save in their existing chat-file lock
span; this module NEVER acquires a lock (no double-acquire).
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from server.core.chat_envelope import ensure_chat_uuid, read_chat_envelope, to_chat_payload
from server.core.file_replace import replace_waiting_for_readers

_log = logging.getLogger(__name__)

# Telemetry: number of flatten-blocks the F1 guard has fired this process.
# Incremented under _flatten_counter_lock: the caller's per-chat lock does not
# serialize CROSS-chat increments, and a bare += spans three bytecodes (CQ m2).
_flatten_blocks_total = 0
_flatten_counter_lock = threading.Lock()


def _is_envelope(value: Any) -> bool:
    """True iff value is a wrapped envelope (has a list ``messages``)."""
    return isinstance(value, dict) and isinstance(value.get("messages"), list)


def load_chat_messages(path, *, strict: bool = False) -> tuple[str | None, list]:
    """Read a chat file -> ``(chat_uuid | None, messages)``.

    Tolerates BOTH the legacy bare array and the wrapped ``{chat_uuid, messages}``
    envelope; ``utf-8-sig`` subsumes utf-8 + BOM.

    Fail-safe (``strict=False``, default): missing / empty / decode error /
    non-envelope -> ``(None, [])``; NEVER raises (a reader degrades, never crashes).

    ``strict=True``: a present, non-empty file whose top-level value is neither a
    list nor a valid envelope raises ``ValueError``. RMW writers that must REFUSE a
    destructive rewrite on a malformed chat (``chat_history_truncator``) pass
    ``strict=True``. A wrapped chat is a VALID envelope -> ``strict`` does NOT raise.
    """
    p = Path(path)
    if not p.exists():
        return None, []
    try:
        raw_text = p.read_text(encoding="utf-8-sig")
    except OSError:
        return None, []
    if not raw_text.strip():
        return None, []
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        if strict:
            raise ValueError(f"chat_io: {p.name} is not valid JSON")
        # Diagnostic parity (S1a.3 CQ M1): the pre-chokepoint handlers warned
        # before starting fresh over a corrupted chat; keep that operator
        # signal here so every caller inherits it.
        _log.warning("chat_io: %s is not valid JSON -- treating as empty", p.name)
        return None, []
    if strict and not (isinstance(parsed, list) or _is_envelope(parsed)):
        raise ValueError(
            f"chat_io: {p.name} top-level value is {type(parsed).__name__}, "
            f"expected a chat array or {{chat_uuid, messages}} envelope"
        )
    return read_chat_envelope(parsed)


def _guard_mode() -> str:
    """ADR-038 env-split, read at CALL time (a module-level read races conftest)."""
    return "raise" if os.environ.get("HYPERRELAY_GUARD_RAISE") == "1" else "preserve"


def _guard_read(p: Path) -> tuple[str | None, bool]:
    """The guard's disk re-read, RETRY-FIRST (ADR-038 m3): distinguishes
    'provably bare/absent' from 'could not prove anything'.

    Returns ``(disk_uuid, ok)``. ``ok=False`` ONLY on persistent read failure of
    an existing file -- absent or readable-bare returns ``(None, True)``.
    """
    if not p.exists():
        return None, True
    raw = ""                                     # bound for the type-checker; the loop always
                                                 # breaks (raw set) or returns before this is read
    for attempt in (1, 2):                       # transient sharing-violations clear on retry
        try:
            raw = p.read_text(encoding="utf-8-sig")
            break
        except OSError:
            if attempt == 2:
                return None, False
            time.sleep(0.005)                    # Helper refinement: a Windows sharing-violation
                                                 # persists a few ms; an instant re-read can hit
                                                 # the same window and false-trip to refuse
    if not raw.strip():
        return None, True
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None, False                       # present-but-unparseable: cannot prove bare
    uuid_val, _ = read_chat_envelope(parsed)
    return uuid_val, True


def save_chat_messages(path, chat_uuid: str | None, messages: list) -> None:
    """Write a chat file FORMAT-PRESERVING + ATOMICALLY.

    ``chat_uuid`` present -> wrapped; ``None`` -> bare list (``to_chat_payload``).
    Atomic: temp file in the SAME directory -> ``os.replace`` (same-filesystem
    atomic on POSIX + Windows). The CALLER owns locking.
    """
    p = Path(path)
    if chat_uuid is None:
        # Track-3 S1b create-mint + ADR-038 anti-flatten guard. uuid=None is the
        # ONLY flatten path; the guard's disk re-read sorts it into three cases.
        # PRIME INVARIANT: never silently flatten a wrapped chat, any environment.
        disk_uuid, read_ok = _guard_read(p)
        if not read_ok:
            # ADR-038 m3: never flatten on uncertainty. Dev/CI raises; prod refuses
            # THIS write like a disk failure (callers' OSError paths handle it).
            _log.error("chat_io: GUARD READ FAILED for %s -- refusing the write "
                       "rather than risk flattening a wrapped chat", p.name)
            if _guard_mode() == "raise":
                raise ValueError(f"chat_io: guard read failed for {p.name}")
            raise OSError(f"chat_io: refusing write to {p.name} (guard read failed)")
        if disk_uuid is not None:
            # Flatten attempt: a caller passed None over a wrapped chat.
            global _flatten_blocks_total
            with _flatten_counter_lock:
                _flatten_blocks_total += 1
            _log.error(
                "chat_io: FLATTEN BLOCKED for %s -- caller passed chat_uuid=None "
                "but the on-disk chat is wrapped; preserving uuid %s",
                p.name, disk_uuid,
            )
            if _guard_mode() == "raise":
                raise ValueError(f"chat_io: flatten attempt on {p.name} (ADR-038 dev/CI raise)")
            chat_uuid = disk_uuid
        else:
            # Genuinely bare or absent: MINT (S1b create-mint + lazy wrap-on-next-write).
            chat_uuid = ensure_chat_uuid(None)
    payload = to_chat_payload(chat_uuid, messages)
    fd, tmp_path = tempfile.mkstemp(dir=str(p.parent), suffix=".tmp", prefix=".chatio_")
    try:
        with os.fdopen(fd, "wb") as tmp_f:     # bytes: LF on every platform (M-5, C22)
            tmp_f.write(json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"))
        replace_waiting_for_readers(tmp_path, str(p))   # a reader holding the chat (Windows)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _path_under_dir(path, base) -> bool:
    """True iff *path* resolves to *base* itself or any path inside *base*."""
    if not base:
        return False
    try:
        p = Path(path).resolve()
        b = Path(base).resolve()
    except OSError:
        return False
    return p == b or b in p.parents


def chat_uuid_before_restore(path, chats_dir) -> str | None:
    """Capture a chat's on-disk uuid BEFORE a raw byte-restore (obligation 2).

    Returns the uuid ONLY for a path under *chats_dir* that currently carries one;
    ``None`` for non-chat paths, bare chats, or absent files -- i.e. nothing to
    protect. Pairs with :func:`reassert_chat_identity_after_restore` around a
    byte-restore call site.
    """
    if not _path_under_dir(path, chats_dir):
        return None
    return load_chat_messages(path)[0]


def reassert_chat_identity_after_restore(path, chats_dir, pre_uuid) -> bool:
    """Re-wrap a chat flattened by a raw byte-restore (obligation 2).

    A byte-restore replays CAPTURED bytes faithfully; a stale pre-mint (bare)
    capture replayed onto a chat that had a minted uuid would strip its identity.
    If *path* is under *chats_dir*, *pre_uuid* was set before the restore, and the
    restored bytes are now BARE, re-wrap with *pre_uuid* (the same fail-safe-toward-
    identity as the F1 guard). Restored-WRAPPED bytes (any uuid) win and stay
    byte-faithful. Non-chat paths and ``pre_uuid is None``: no-op. Returns ``True``
    iff a re-wrap was applied.
    """
    if pre_uuid is None or not _path_under_dir(path, chats_dir):
        return False
    disk_uuid, messages = load_chat_messages(path)
    if disk_uuid is not None:
        return False                       # restored bytes already carry identity -- byte-faithful
    save_chat_messages(path, pre_uuid, messages)
    return True
