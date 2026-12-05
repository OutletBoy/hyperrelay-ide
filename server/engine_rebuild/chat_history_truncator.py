"""Chat history truncation primitive for the Rebuild engine.

A pure-function module that atomically truncates a chat JSON file at a
caller-chosen message index, preserving the discarded suffix as a forensic
sidecar. The function is the backend primitive behind the per-message
"Fork conversation" and "Fork and rewind" actions defined in the
2026-05-07 turn-and-chat-revert spec.

The module is deliberately leaf-level: no SSE coupling, no event-persister
coupling. The caller (typically `execute_revert_action` in
`server/routes/engine_rebuild_revert.py`) holds the EditLog lock and is
responsible for emitting any composite `ide_event` after this function
returns.

Atomicity guarantees:
  - Backup sidecar is written first, then the truncated chat file.
  - Both writes use the tempfile-then-rename pattern; partial writes can
    never corrupt either target.
  - Idempotent on the retain_through_index value.

Concurrency: the read-modify-write cycle (load chat -> compute slice ->
write backup -> rewrite chat) acquires the per-chat-file lock from
``server.engine_rebuild.chat_file_lock`` so a concurrent streaming-side
writer (``stream_persistence._persist_assistant_response``) or a
concurrent ide-event append (``ide_event_persister.persist_ide_event``)
cannot interleave its rename between this module's read and rewrite,
which would otherwise produce a lost-update on the truncated prefix.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from server.engine_rebuild.chat_file_lock import acquire as _acquire_chat_lock
from server.core.chat_io import load_chat_messages, save_chat_messages

_log = logging.getLogger(__name__)


def truncate(chat_file: str, retain_through_index: int) -> dict:
    """Truncate a chat file in place, preserving the discarded suffix as a sidecar.

    Reads the chat JSON (a list of message dicts), retains messages
    `[0..retain_through_index]` inclusive, writes the discarded suffix to
    a `.fork-backup-<ISO8601-timestamp>.json` file in the chat's parent
    directory, then atomically rewrites the chat file with the retained
    prefix.

    Parameters
    ----------
    chat_file:
        Absolute path to the chat JSON file to truncate. Must point at an
        existing readable file containing a JSON array of message dicts.
    retain_through_index:
        Zero-based index of the last message to retain. The message at this
        index AND all messages before it are kept; everything after is
        discarded into the backup sidecar. Must be a non-negative integer
        within the chat's bounds; negative values are rejected (negative
        indexing is intentionally not supported -- callers must pass an
        explicit positive index).

    Returns
    -------
    dict
        ``{"retained_count": int, "discarded_count": int, "backup_path": str}``.
        ``backup_path`` is the absolute path of the sidecar file when one was
        written, or the empty string when ``discarded_count`` is zero (no-op
        truncation produces no backup).

    Raises
    ------
    IndexError
        When ``retain_through_index`` is negative, or is greater than or equal
        to the number of messages in the chat. The chat file is left
        untouched.
    FileNotFoundError
        When ``chat_file`` does not exist.
    ValueError
        When the chat file is unreadable as JSON, or its top-level value is
        neither a chat array nor a ``{chat_uuid, messages}`` envelope
        (``chat_io`` strict mode converts ``json.JSONDecodeError`` -- itself
        a ``ValueError`` subclass -- to ``ValueError``).
    OSError
        When the backup write or atomic rename fails. If the backup write
        fails, the chat file is untouched. If the truncated-chat write fails
        after a successful backup write, the backup sidecar is orphaned but
        no chat data is lost (preservation favored over cleanliness).
    """
    chat_path = Path(chat_file)

    # Preserve the historical FileNotFoundError contract on a missing chat
    # (the chokepoint fail-safes missing -> (None, []), which would otherwise
    # surface here as an out-of-range IndexError instead).
    if not chat_path.exists():
        raise FileNotFoundError(
            f"chat_history_truncator: chat file not found: {chat_path}"
        )

    # Serialize the read-modify-write cycle against any concurrent
    # writer for the same chat file. The acquire span covers the load,
    # the index validation, the backup-sidecar write, and the truncated-
    # chat rewrite -- a streaming-side persist or an ide-event append
    # that lands between our read and our final rename would otherwise
    # be lost when our rewrite clobbers the file.
    with _acquire_chat_lock(str(chat_path)):
        # strict=True via the chat_io chokepoint: tolerates the wrapped
        # {chat_uuid, messages} envelope (truncates + preserves its uuid) but
        # still REFUSES a genuinely-malformed chat (raises ValueError) so a
        # corrupt file is never silently truncated to an empty list. ``raw`` is
        # always a list here.
        chat_uuid, raw = load_chat_messages(chat_path, strict=True)

        total = len(raw)

        if retain_through_index < 0:
            raise IndexError(
                f"chat_history_truncator: retain_through_index must be non-negative "
                f"(got {retain_through_index}); negative indexing is not supported"
            )
        if retain_through_index >= total:
            raise IndexError(
                f"chat_history_truncator: retain_through_index {retain_through_index} "
                f"out of range for chat of length {total}"
            )

        retained = raw[: retain_through_index + 1]
        discarded = raw[retain_through_index + 1 :]
        retained_count = len(retained)
        discarded_count = len(discarded)

        # No-op truncation: caller asked to retain through the last message,
        # so nothing is discarded. Skip the sidecar write and the chat rewrite.
        # This makes repeat calls with the same index naturally idempotent.
        if discarded_count == 0:
            _log.info(
                "chat_history_truncator: no-op truncation on %s (index %d == last)",
                chat_path.name,
                retain_through_index,
            )
            return {
                "retained_count": retained_count,
                "discarded_count": 0,
                "backup_path": "",
            }

        # Step 1: write the discarded suffix to a sidecar in the chat's directory.
        # The sidecar is timestamped to disambiguate multiple truncations on the
        # same chat file. Filename starts with `.` so default OS file listings
        # hide it, and the entire chat directory is gitignored under relay/.
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        # Embed the IMMUTABLE chat_uuid (already loaded at the strict read above) so a
        # later chat rename never orphans the attribution, and chat-deletion GC can match
        # by prefix-glob `.fork-backup-<chat_uuid>-*`. Pre-mint bare chats (chat_uuid is
        # None) fall back to the legacy timestamp-only name -- unattributable, reclaimed by
        # the S7b orphan sweep. Leading '.' is preserved either way (lister-safe).
        if chat_uuid:
            backup_filename = f".fork-backup-{chat_uuid}-{timestamp}.json"
        else:
            backup_filename = f".fork-backup-{timestamp}.json"
        backup_path = chat_path.parent / backup_filename

        _atomic_write_json(backup_path, discarded)

        # Step 2: rewrite the chat file with only the retained prefix, via the
        # chat_io chokepoint (atomic temp+rename; preserves the envelope uuid).
        # If this step fails, the backup sidecar is orphaned (no data lost) and
        # the original chat file remains intact (atomic rename guarantee).
        save_chat_messages(chat_path, chat_uuid, retained)

        _log.info(
            "chat_history_truncator: truncated %s -- retained %d, discarded %d, backup=%s",
            chat_path.name,
            retained_count,
            discarded_count,
            backup_filename,
        )

        return {
            "retained_count": retained_count,
            "discarded_count": discarded_count,
            "backup_path": str(backup_path),
        }


def _atomic_write_json(target: Path, payload: list) -> None:
    """Write ``payload`` as JSON to ``target`` via tempfile + os.replace.

    Mirrors the atomic-write pattern used elsewhere in the engine
    (cf. `ide_event_persister.persist_ide_event` and
    ``server/routes/engine_rebuild_revert.py::_atomic_replace``). The temp
    file is created in the target's parent directory so the final rename is
    a same-filesystem operation -- atomic on POSIX, near-atomic on Windows.

    Cleanup scope: the cleanup branch catches ``BaseException`` rather than
    only ``OSError`` so that ``KeyboardInterrupt``, ``SystemExit``, and
    ``TypeError`` from a non-serializable payload do not leak the temp file.
    The original exception is re-raised after best-effort cleanup; the
    inner cleanup ``unlink`` keeps a narrow ``except OSError`` so secondary
    cleanup failures cannot mask the primary error.

    Permission preservation: when ``target`` already exists, its mode bits
    are captured before the swap and reapplied to the temp file so chmod
    state survives the ``os.replace``. The chmod is best-effort -- platforms
    with restricted permission semantics are tolerated. When ``target`` does
    not yet exist (e.g., the backup-sidecar path), preservation is skipped.
    """
    # Capture original mode bits if the target exists, so we can preserve
    # them across the swap.
    original_mode: int | None = None
    try:
        original_mode = os.stat(target).st_mode & 0o777
    except FileNotFoundError:
        original_mode = None

    fd, tmp_path = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=".cht_trunc_",
        suffix=".tmp",
    )
    try:
        with os.fdopen(fd, "wb") as tmp_f:     # bytes: LF on every platform (M-5, C22)
            tmp_f.write(json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"))

        if original_mode is not None:
            try:
                os.chmod(tmp_path, original_mode)
            except OSError:
                # Best-effort: mode preservation should not block the
                # write on platforms where chmod semantics differ.
                _log.debug("chmod preserve failed for %s", tmp_path)

        os.replace(tmp_path, str(target))
    except BaseException:
        # Best-effort cleanup of the temp file when the rename fails, the
        # write itself raises, or the caller is interrupted (KeyboardInterrupt,
        # SystemExit). Inner cleanup keeps narrow OSError suppression so
        # secondary failures cannot mask the original exception.
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
