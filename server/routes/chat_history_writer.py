"""
Sprint 12.7 Incremental Persistence -- Chat-History Writer
==========================================================
Atomic-write helpers for chat-history JSON files. All write paths
into relay/chats/*.json MUST go through this module to guarantee
crash-safety (process killed mid-write leaves the file at either
the pre-write or post-write state, never partial).

Key helpers:
  (Atomic, format-preserving chat-file I/O is delegated to the
   server.core.chat_io chokepoint -- load_chat_messages / save_chat_messages --
   so the wrapped {chat_uuid, messages} envelope is tolerated on read and
   preserved on write, and these writers stay inside the two-sided
   exhaustiveness grep. Locking stays at the caller, unchanged.)
  _upsert_assistant_entry(chat_path, entry_id, ...) -- find existing
    assistant entry by id; update in place; append if not present.
  _persist_error_entry(chat_path, sender, target, error_payload) --
    Sprint 12.7 Failure-Persistence; append an LLM-call failure as a
    role='error' chat-history entry. Rendered by history-poller.js as
    an .eh-error-card; filtered out of LLM context by the chat-history
    loader (LA verbatim 2026-05-22: "user visual ONLY").
  _delete_error_entry(chat_path, entry_id) -- Sprint 12.7 Failure-
    Persistence dismiss-button backing. Remove a role='error' entry
    from chat-history JSON by id so the post-error pollHistory rebuild
    does not re-mount the dismissed card. Only deletes entries where
    role == 'error' -- safety guard prevents this surface from being
    repurposed for arbitrary entry deletion.
  _recovery_scan_at_boot(relay_dir) -- scan all chat files at server
    boot for entries with completed=False; append the [interrupted]
    marker idempotently if missing. Handles the rare case of server
    killed mid-stream before run_sse_loop's disconnect handler ran.
    A Continue's claimed reply (keypool-c1d) is put back to paused instead.
  _claim_paused_reply / _release_paused_claim -- keypool-c1d Continue: the
    locked check-and-mark of the paused reply a Continue writes on, and
    putting it back to paused when the Continue ended unsaved.
  _clear_continue_notices -- keypool-c1g: a clean Continue removes this
    agent's earlier Continue error notices under its reply.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from server.engine_rebuild.chat_file_lock import acquire as _acquire_chat_lock
from server.core.chat_io import load_chat_messages, save_chat_messages
# The Continue refusal table and its status map live in continue_refusals
# (keypool-c1g item 6, sec-9); re-exported, so every caller reads them here too.
from server.routes.continue_refusals import (  # noqa: F401 -- re-exported
    CONTINUE_REFUSAL_STATUS, CONTINUE_REFUSALS, continue_refusal, refusal_status,
)

_log = logging.getLogger(__name__)

INTERRUPTED_MARKER = "\n\n[interrupted]"

#: keypool-c1c/c1d: the paused reply's stop reason, its card's part type, and
#: where a Continue keeps the card while it writes the entry.
POOL_PAUSED = "pool_paused"
POOL_CARD = "key_pool_paused"
PAUSED_CARD = "paused_card"


def _upsert_assistant_entry(
    chat_path: Path,
    entry_id: str,
    sender: str,
    target: str,
    content: list[dict[str, Any]],
    completed: bool,
    allow_create: bool = True,
    interrupted: bool = False,
    stop_reason: str | None = None,
    model_tag: dict[str, str] | None = None,
    continued_in: str | None = None,
) -> dict[str, Any] | None:
    """Create or update an assistant entry in chat-history JSON.

    Finds the entry by id; updates its content + completed fields in place.
    Appends a new entry if not present AND allow_create is True.
    Atomic, format-preserving write via the server.core.chat_io chokepoint.
    Acquires per-chat-file lock for the read-modify-write cycle.

    When allow_create is False and the entry is not found, returns None
    without writing. This prevents the streaming finalizer from re-
    appending an entry that was removed by a concurrent OG Revert
    truncation (the orphaned-response race condition).

    HOTFIX 2026-05-22: schema aligned with history-poller.js (parts under
    "content", role:"assistant" + author + agent_id aliases). modelname:
    ``model_tag`` ({"model", "model_name"}: the model that answered) is
    written once, when the entry is created; an update never changes it.

    interrupt-path-fix (Epic A): the ``interrupted`` flag is persisted on the
    entry as the SINGLE SOURCE OF TRUTH for the interrupt outcome. The UI
    marker, the next-turn history, and the boot recovery scan all read this
    flag rather than sniffing the rendered ``[interrupted]`` text. Defaults
    False so the incremental mid-stream upserts (which never set it) leave a
    partial entry un-flagged until the finalize seals the outcome.

    keypool-c1c: ``stop_reason`` records how a finished reply ended where a
    reload (and Continue) must tell it apart -- today only ``"pool_paused"``
    (every key resting; the keys-paused card is its last part). None leaves
    the entry's field as it is (absent on every other entry, so an entry
    written by an older build reads the same); ``""`` removes it.

    keypool-c1d: a write that decides the stop reason (not None) also ends a
    Continue's claim -- the entry's ``paused_card`` is removed (it lives only
    while a Continue writes the entry, ``_claim_paused_reply``). Draft
    upserts pass None and keep it.

    Returns the upserted entry dict (includes turn_id on create), or None
    when allow_create is False and the entry was not found.
    """
    chat_path = Path(chat_path)

    with _acquire_chat_lock(str(chat_path)):
        chat_uuid, entries = load_chat_messages(chat_path)

        # Update in place if found
        for entry in entries:
            if entry.get("id") == entry_id:
                entry["content"] = content
                entry["completed"] = completed
                entry["interrupted"] = interrupted
                _set_stop_reason(entry, stop_reason)
                if continued_in:            # toolsfirst S4: where a sealed part goes on
                    entry["continued_in"] = continued_in
                save_chat_messages(chat_path, chat_uuid, entries)
                return entry

        if not allow_create:
            return None

        # Not found -- compute turn_id and append
        last_turn = 0
        for msg in reversed(entries):
            if "turn_id" in msg:
                last_turn = msg["turn_id"]
                break

        new_entry: dict[str, Any] = {
            "id": entry_id,
            "role": "assistant",
            "sender": sender,
            "author": sender,
            "agent_id": target, "target": target,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "content": content,
            "completed": completed,
            "interrupted": interrupted,
            "turn_id": last_turn + 1,
            **(model_tag or {}),
        }
        _set_stop_reason(new_entry, stop_reason)
        entries.append(new_entry)
        save_chat_messages(chat_path, chat_uuid, entries)
        return new_entry


def _set_stop_reason(entry: dict[str, Any], stop_reason: str | None) -> None:
    """None: leave it; "": remove it; any other text: record it. Not None
    also ends a Continue's claim (keypool-c1d): ``paused_card`` goes."""
    if stop_reason is None:
        return
    entry.pop(PAUSED_CARD, None)
    if stop_reason:
        entry["stop_reason"] = stop_reason
    else:
        entry.pop("stop_reason", None)


def _persist_error_entry(
    chat_path: Path,
    sender: str,
    target: str,
    error_payload: dict[str, Any],
    replaces_after: str = "",
) -> dict[str, Any]:
    """Append an LLM-call failure as a role='error' chat-history entry.

    Sprint 12.7 Failure-Persistence. The entry is rendered by the frontend as an
    .eh-error-card via history-poller.js + ErrorHandler; the chat-history loader filters
    role='error' entries OUT of LLM conversation context so the failure stays user-visible
    without being echoed back to the next LLM call. LA verbatim 2026-05-22:
    "user visual ONLY" / "not sent to llms chat".

    The entry is APPENDED to the chat file -- never overwrites or tombstones a preceding
    partial assistant entry. The Sprint 12.7 Incremental Persistence chain (HOTFIX-tau)
    writes partial assistant entries with their tool_use blocks intact during the stream;
    this helper appends the error entry AFTER that partial, preserving the revert-affordance
    contract (LA verbatim 2026-05-22: "revertability if changes were made must function in
    case users choose to revert").

    Reuses the chat_io chokepoint (save_chat_messages) and the per-chat-file mutex
    (chat_file_lock.acquire) so all chat-history writers share one read-modify-write
    semantics surface.

    Args:
        chat_path: path to the chat-history JSON file
        sender: agent display name (matches assistant-entry convention)
        target: agent id (matches assistant-entry convention)
        error_payload: dict carrying the classified-error shape that
            ErrorHandler.renderErrorCard expects. Fields: code (str),
            status (int|None), message (str), severity (str), retryable
            (bool), classified_at (str ISO-8601).
        replaces_after: a Continue's reply id (keypool-c1f-fix minor 9) -- this agent's error
            notices right after it (an earlier failed Continue's) go first: one, never a stack.

    Returns the newly-created entry dict (includes turn_id).
    """
    chat_path = Path(chat_path)

    payload_message = "Unknown error"
    if isinstance(error_payload, dict):
        candidate = error_payload.get("message")
        if isinstance(candidate, str) and candidate:
            payload_message = candidate

    with _acquire_chat_lock(str(chat_path)):
        chat_uuid, entries = load_chat_messages(chat_path)
        _drop_notices_after(entries, replaces_after, target)

        last_turn = 0
        for msg in reversed(entries):
            if isinstance(msg, dict) and "turn_id" in msg:
                last_turn = msg["turn_id"]
                break

        new_entry: dict[str, Any] = {
            "id": f"msg_{uuid.uuid4().hex[:12]}",
            "role": "error",
            "sender": sender,
            "author": sender,
            "agent_id": target,
            "target": target,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "message": payload_message,
            "error_payload": error_payload if isinstance(error_payload, dict) else {},
            "turn_id": last_turn + 1,
        }
        entries.append(new_entry)
        save_chat_messages(chat_path, chat_uuid, entries)
        return new_entry


def _drop_notices_after(entries: list, reply_id: str, target: str) -> bool:
    """Remove ``target``'s error notices right after the entry ``reply_id``
    (keypool-c1f-fix minor 9, keypool-c1g item 4), in place. True when one went."""
    at = next((i for i, m in enumerate(entries) if reply_id and isinstance(m, dict)
               and m.get("id") == reply_id), None)
    if at is None:
        return False
    end = at + 1
    while end < len(entries) and isinstance(entries[end], dict) \
            and entries[end].get("role") == "error" and entries[end].get("target") == target:
        end += 1
    del entries[at + 1:end]
    return end > at + 1


def _clear_continue_notices(chat_path: "Path | None", reply_id: str, target: str) -> bool:
    """keypool-c1g item 4: a Continue that finished cleanly removes this
    agent's notices of its earlier failed Continues under that reply (another
    agent's stay). A failure to save is logged, never raised: the reply is
    already shown. True when the file changed."""
    if chat_path is None or not reply_id or not Path(chat_path).exists():
        return False
    try:
        with _acquire_chat_lock(str(chat_path)):
            chat_uuid, entries = load_chat_messages(Path(chat_path))
            if not _drop_notices_after(entries, reply_id, target):
                return False
            save_chat_messages(Path(chat_path), chat_uuid, entries)
            return True
    except Exception:  # noqa: BLE001 -- a stale notice is not worth failing the reply
        _log.warning("could not clear the Continue notices after %s", reply_id, exc_info=True)
        return False


def _append_user_entries(chat_path: Path, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Append the person's messages, in order, as ordinary user entries.

    phonesend-3: a steer message the running turn has just read. Same entry
    shape as ``/api/send`` (sender "User", message, turn_id) so every reader
    of the chat -- the history renderer, the next turn's history builder,
    revert -- treats it as the person's message; ``steer`` records how it was
    delivered. Each item is ``{"id", "text", "timestamp"}``; the entry keeps
    the item's id (the page's action id) so the page can match it. Appended
    AFTER whatever is in the file, including the running turn's partial entry.
    """
    chat_path = Path(chat_path)
    added: list[dict[str, Any]] = []
    with _acquire_chat_lock(str(chat_path)):
        chat_uuid, entries = load_chat_messages(chat_path)
        last_turn = 0
        for msg in reversed(entries):
            if isinstance(msg, dict) and "turn_id" in msg:
                last_turn = msg["turn_id"]
                break
        for item in items:
            last_turn += 1
            entry = {
                "id": item.get("id") or f"msg_{uuid.uuid4().hex[:12]}",
                "sender": "User",
                "message": item.get("text", ""),
                "timestamp": item.get("timestamp") or datetime.now(timezone.utc).isoformat(),
                "turn_id": last_turn,
                "steer": True,
            }
            entries.append(entry)
            added.append(entry)
        if added:
            save_chat_messages(chat_path, chat_uuid, entries)
    return added


def _seal_answer_part(
    chat_path: "Path | None",
    entry_id: str,
    parts: list[dict[str, Any]],
    sender: str,
    target: str,
) -> str:
    """Close the running answer's entry where a steer message was read, and
    return the id the rest of the answer is saved under.

    phonesend-3: the steer message was just appended AFTER this entry
    (``_append_user_entries``); the answer continues in a NEW entry after it,
    so the saved order -- answer part 1 (its tool calls and results where
    they were), the person's words, answer part 2 -- is the order the model
    read them in, and the next turn's history is built the same way. An
    answer with nothing saved yet keeps its id (it starts after the words).
    Never re-creates an entry a revert removed (allow_create=False).
    """
    if not parts:
        return entry_id
    next_id = f"msg_{uuid.uuid4().hex[:12]}"
    if chat_path is not None:
        # keypool-c1d plan check fold 5: a reply being continued is closed
        # as a finished one -- no stop reason, no saved card. toolsfirst S4:
        # ``continued_in`` names the entry it goes on in, so the page draws a
        # note-split answer as one (js/features/history-join.js).
        _upsert_assistant_entry(chat_path=chat_path, entry_id=entry_id, sender=sender,
                                target=target, content=list(parts), completed=True,
                                allow_create=False, stop_reason="", continued_in=next_id)
    return next_id


def _drop_unfinished_entry(chat_path: Path, entry_id: str) -> bool:
    """Remove the streaming reply's own draft: the assistant entry ``entry_id``
    while it is unfinished (keypool-c1a: a dropped attempt left nothing to
    keep). A finished entry, or any other role, is never removed. True when
    removed; False when absent (no file, a revert took it) or kept."""
    chat_path = Path(chat_path)
    if not chat_path.exists():
        return False
    with _acquire_chat_lock(str(chat_path)):
        chat_uuid, entries = load_chat_messages(chat_path)
        kept = [e for e in entries
                if not (isinstance(e, dict) and e.get("id") == entry_id
                        and e.get("role") == "assistant" and e.get("completed") is not True)]
        if len(kept) == len(entries):
            return False
        save_chat_messages(chat_path, chat_uuid, kept)
        return True


# ---------------------------------------------------------------------------
# Continue (keypool-c1d): the paused reply a Continue writes on
# ---------------------------------------------------------------------------

def _check_paused(entries: list, entry_id: Any, agent_id: str) -> tuple[int, str, str]:
    """``(index, the person's question, "")`` when ``entry_id`` is a reply
    Continue may write on, else ``(-1, "", reason)``. Only the chat's last
    entry that is not an error notice, written by ``agent_id``, finished on
    the keys-paused card. Tool calls are rebuilt (keypool-c1f), so a reply
    that used tools is checked by the parser, against the agent as it is."""
    index = next((i for i, e in enumerate(entries) if isinstance(e, dict)
                  and isinstance(entry_id, str) and entry_id and e.get("id") == entry_id), -1)
    if index < 0:
        return -1, "", "not_found"
    entry = entries[index]
    if entry.get("role") == "error":
        return -1, "", "error_entry"
    if entry.get("role") != "assistant":
        return -1, "", "not_found"
    later = [e for e in entries[index + 1:] if not (isinstance(e, dict) and e.get("role") == "error")]
    if later:
        return -1, "", "not_last"
    if entry.get("agent_id") != agent_id:
        return -1, "", "other_agent"
    if entry.get("completed") is not True:
        return -1, "", "busy" if isinstance(entry.get(PAUSED_CARD), dict) else "unfinished"
    content = entry.get("content")
    if (entry.get("stop_reason") != POOL_PAUSED or not isinstance(content, list) or not content
            or not isinstance(content[-1], dict) or content[-1].get("type") != POOL_CARD):
        return -1, "", "finished"
    question = _question_of(entries, index)
    if question is None:
        return -1, "", "no_question"
    return index, question["message"], ""


def _question_of(entries: list, index: int) -> "dict[str, Any] | None":
    """The person's message the reply at ``index`` answers: the last user
    entry before it with words in it."""
    return next((e for e in reversed(entries[:index]) if isinstance(e, dict)
                 and e.get("sender") == "User" and isinstance(e.get("message"), str)
                 and e.get("message").strip()), None)


def _paused_reply_read(chat_path: Path, entry_id: Any,
                       agent_id: str) -> tuple[dict[str, Any] | None, str]:
    """Read-only (the parser's check): ``({"entry", "question",
    "question_entry"}, "")`` -- copies -- or ``(None, reason)``."""
    try:
        _uuid, entries = load_chat_messages(Path(chat_path))
    except Exception:  # noqa: BLE001 -- an unreadable chat file has no reply to continue
        return None, "not_found"
    entries = list(entries or [])
    index, asked, reason = _check_paused(entries, entry_id, agent_id)
    if reason:
        return None, reason
    return {"entry": dict(entries[index]), "question": asked,
            "question_entry": dict(_question_of(entries, index) or {})}, ""


def _paused_reply_check(chat_path: Path, entry_id: Any, agent_id: str) -> tuple[str, str]:
    """Read-only: ``(the person's question, "")`` or ``("", reason)``."""
    read, reason = _paused_reply_read(chat_path, entry_id, agent_id)
    return (read["question"], "") if read else ("", reason)


def _claim_paused_reply(chat_path: Path, entry_id: Any,
                        agent_id: str) -> tuple[dict[str, Any] | None, str]:
    """The check and the mark, as ONE locked step on the chat file (plan
    item 6): two devices, or a Continue during a new send -- the second is
    refused. The mark: the entry is unfinished, its card moved into
    ``paused_card`` (plan check fold 3); the file is written here, never
    through ``_upsert_assistant_entry`` (the lock is not reentrant, fold 7).
    ``({"entry": copy, "question": text}, "")`` or ``(None, reason)``."""
    chat_path = Path(chat_path)
    if not chat_path.exists():
        return None, "not_found"
    with _acquire_chat_lock(str(chat_path)):
        chat_uuid, entries = load_chat_messages(chat_path)
        index, asked, reason = _check_paused(entries, entry_id, agent_id)
        if reason:
            return None, reason
        entry = entries[index]
        content = list(entry["content"])
        entry.update(content=content[:-1], completed=False, interrupted=False)
        entry[PAUSED_CARD] = content[-1]
        save_chat_messages(chat_path, chat_uuid, entries)
        return {"entry": dict(entry, content=list(entry["content"])), "question": asked}, ""


def _restore_paused(entry: Any) -> bool:
    """A Continue's claim left behind (a restart, a failed save): the entry
    goes back to paused -- what the continuation added kept, the card put
    back last, finished. True when it changed. Any other entry: False."""
    if not (isinstance(entry, dict) and entry.get("completed") is not True
            and entry.get("stop_reason") == POOL_PAUSED and isinstance(entry.get(PAUSED_CARD), dict)):
        return False
    card = entry.pop(PAUSED_CARD)
    content = [p for p in (entry.get("content") if isinstance(entry.get("content"), list) else [])]
    if not (content and isinstance(content[-1], dict) and content[-1].get("type") == POOL_CARD):
        content.append(card)     # a newer card (it paused again) stays the one shown
    entry.update(content=content, completed=True, interrupted=False)
    return True


def _release_paused_claim(chat_path: "Path | None", entry_id: str) -> bool:
    """Put a claimed entry back to paused when the Continue ended before its
    final save did (``_restore_paused``). Idempotent: a saved entry is left."""
    if chat_path is None or not Path(chat_path).exists():
        return False
    with _acquire_chat_lock(str(chat_path)):
        chat_uuid, entries = load_chat_messages(Path(chat_path))
        entry = next((e for e in entries if isinstance(e, dict) and e.get("id") == entry_id), None)
        if not _restore_paused(entry):
            return False
        save_chat_messages(Path(chat_path), chat_uuid, entries)
        return True


def _delete_error_entry(chat_path: Path, entry_id: str) -> bool:
    """Remove a role='error' entry from chat-history JSON by id.

    Sprint 12.7 Failure-Persistence dismiss-button backing. When the
    user clicks Dismiss on a persisted error card, the frontend calls
    this helper (via the /api/chat/dismiss-error POST route) to remove
    the entry from disk so subsequent pollHistory rebuilds do not
    re-mount the dismissed card. Without this delete-on-dismiss step,
    the error entry survives the dismiss + page reload cycle and the
    card re-appears on every poll.

    Safety: only entries where role == 'error' AND id == entry_id are
    removed. Entries with the same id but a different role (or no
    role field) are left untouched. This makes the dismiss surface
    safe to expose to the frontend; it cannot be repurposed for
    arbitrary entry deletion (which would surface separately as a
    chat-mutation route subject to revert / preview discipline).

    Idempotent: re-calling with an entry_id that has already been
    deleted returns False without writing the file. No-op if the
    chat file does not exist.

    Args:
        chat_path: path to the chat-history JSON file
        entry_id: the entry's id field (msg_<12-hex> per the helper
                  convention; matches the value `_persist_error_entry`
                  assigned at creation time)

    Returns:
        True if the entry was found and removed; False if not present
        (already deleted, never existed, or id matched a non-error
        entry that was preserved).
    """
    chat_path = Path(chat_path)
    if not chat_path.exists():
        return False

    with _acquire_chat_lock(str(chat_path)):
        chat_uuid, entries = load_chat_messages(chat_path)

        kept: list[dict[str, Any]] = []
        removed = False
        for entry in entries:
            if (
                isinstance(entry, dict)
                and entry.get("id") == entry_id
                and entry.get("role") == "error"
            ):
                removed = True
                continue
            kept.append(entry)

        if not removed:
            return False

        save_chat_messages(chat_path, chat_uuid, kept)
        return True


def _mark_interrupted(entry: dict[str, Any]) -> bool:
    """The boot scan's rule for one entry (moved out of
    ``_recovery_scan_at_boot`` unchanged, keypool-c1d sec-9): flag an
    interrupted entry and give it the ``[interrupted]`` marker once. True
    when the entry changed.

    interrupt-path-fix: the ``interrupted`` FLAG is the source of truth, not
    the rendered marker text. An entry is interrupted when it carries
    interrupted=True, OR (legacy entries persisted before the flag existed)
    completed=False."""
    if not (entry.get("interrupted") is True or entry.get("completed") is False):
        return False
    changed = False
    # Backfill the flag on legacy completed=False entries so every reader
    # downstream can rely on the flag alone.
    if entry.get("interrupted") is not True:
        entry["interrupted"] = True
        changed = True
    content = entry.get("content")
    if not isinstance(content, list):
        # No content list to render into -- the flag is still set above,
        # which is the recognition that matters.
        return changed
    # Idempotency: a marker present ANYWHERE means already handled.
    if any(isinstance(p, dict) and p.get("type") == "text" and "[interrupted]" in p.get("text", "")
           for p in content):
        return changed
    # DROP the prior no-text skip (Critical Pre-Condition 3): a no-text
    # interrupted entry MUST still surface an indicator.
    last_text_idx = None
    for i in range(len(content) - 1, -1, -1):
        if isinstance(content[i], dict) and content[i].get("type") == "text":
            last_text_idx = i
            break
    if last_text_idx is not None:
        last_text = content[last_text_idx].get("text", "")
        content[last_text_idx]["text"] = last_text + INTERRUPTED_MARKER
    else:
        # Synthetic minimal indicator for a no-text interrupted turn.
        content.append({"type": "text", "text": INTERRUPTED_MARKER.lstrip("\n")})
    return True


def _recovery_scan_at_boot(relay_dir: Path) -> None:
    """Scan all chat-history JSON files at boot; idempotently flag + mark any
    interrupted entry that does not already carry the indicator.

    Handles the case of server killed mid-stream BEFORE run_sse_loop's
    disconnect handler ran (the in-progress entry was written with
    completed=False but no marker). Typical case: run_sse_loop's caught
    BrokenPipeError already appends the marker before the final upsert,
    so most entries need no fix.

    interrupt-path-fix (Epic A): interrupted-ness is decided by the
    ``interrupted`` FLAG (with completed=False as the legacy fallback for
    pre-flag entries), NOT by sniffing the rendered ``[interrupted]`` text.
    The flag is backfilled on legacy completed=False entries. The prior
    "skip entries with no text part" rule (Critical Pre-Condition 3) is
    DROPPED: a no-text interrupted turn now gets a synthetic minimal
    ``[interrupted]`` text part so it is recognizable in the UI and in the
    next-turn history.

    HOTFIX 2026-05-22: reads "content" field (aligned with the persisted
    schema) instead of the prior "parts" naming. See _upsert_assistant_entry
    for the matching write-side rename.

    HOTFIX 2026-05-22 (omicron): scans BOTH the legacy single-workspace
    chats dir (relay/chats/) AND every per-workspace chats dir under
    relay/workspaces/<hash>/chats/. The active store has been workspace-
    sharded since the session-manager refactor; the recovery scan was
    only looking at the legacy path and silently missed every real chat
    file after a kill-9 server crash. See session_manager.py:260 for the
    workspace_candidate path resolution.

    Idempotent: running twice produces the same result.
    """
    relay_dir = Path(relay_dir)
    candidate_dirs: list[Path] = []

    # Legacy single chats dir (kept for backward compatibility with any
    # pre-workspace chat files that may still exist at the relay root).
    legacy_chats_dir = relay_dir / "chats"
    if legacy_chats_dir.exists():
        candidate_dirs.append(legacy_chats_dir)

    # Workspace-sharded chats dirs (current production layout).
    workspaces_root = relay_dir / "workspaces"
    if workspaces_root.exists():
        try:
            for workspace_dir in workspaces_root.iterdir():
                if not workspace_dir.is_dir():
                    continue
                ws_chats_dir = workspace_dir / "chats"
                if ws_chats_dir.exists():
                    candidate_dirs.append(ws_chats_dir)
        except OSError as exc:
            _log.warning(
                "Recovery scan: could not enumerate workspaces under %s: %s",
                workspaces_root, exc,
            )

    if not candidate_dirs:
        return

    chat_files: list[Path] = []
    for chats_dir in candidate_dirs:
        # Dotfiles excluded: pathlib.glob (unlike the glob module) matches
        # hidden files, and the .fork-backup-*.json truncator sidecars must
        # never be rewritten by this scan (they are safety backups).
        chat_files.extend(
            p for p in chats_dir.glob("*.json") if not p.name.startswith(".")
        )

    for chat_path in chat_files:
        try:
            with _acquire_chat_lock(str(chat_path)):
                chat_uuid, entries = load_chat_messages(chat_path)

                modified = False
                for entry in entries:
                    if _restore_paused(entry):
                        # keypool-c1d plan check fold 3: a Continue cut by
                        # the restart goes back to paused, never interrupted.
                        modified = True
                        continue
                    if _mark_interrupted(entry):
                        modified = True

                if modified:
                    save_chat_messages(chat_path, chat_uuid, entries)
                    _log.info(
                        "Recovery scan: appended [interrupted] marker to %s",
                        chat_path.name,
                    )
        except Exception as exc:
            _log.warning(
                "Recovery scan: skipping %s due to error: %s",
                chat_path.name, exc,
            )
