"""Fork persistence service for the Rebuild engine.

Sprint 12.6 Slice 3 -- Phase A backend foundation.

Creates a new chat file that branches from a parent chat at an anchor
message, persisting the fork as an independent chat with collision-aware
auto-naming.  The caller (Slice 10 route) is responsible for any file
revert composition (Fork+Rewind); this module is chat-side only.

Public API
----------
create_fork(parent_chat_id, anchor_message_id, *, chats_dir=None) -> ForkResult

The function is the single entry point.  It is the backend primitive
behind the per-message "Fork conversation" action in the spec (§7).
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from uuid import uuid4

from server.core.chat_io import load_chat_messages, save_chat_messages
from server.engine_rebuild.chat_file_lock import acquire as _acquire_chat_lock

_log = logging.getLogger(__name__)

__all__ = ["ForkResult", "create_fork"]


# ---------------------------------------------------------------------------
# Public data structure
# ---------------------------------------------------------------------------


@dataclass
class ForkResult:
    """Outcome of a successful fork creation.

    Attributes
    ----------
    fork_chat_id:
        Filename of the new fork chat (e.g. ``"My Chat FORK.json"``).
    fork_chat_name:
        Display name without the ``.json`` extension (e.g. ``"My Chat FORK"``).
    fork_chat_path:
        Absolute path of the new fork chat file on disk.
    parent_chat_id:
        Filename of the parent chat the fork originated from.
    anchor_text:
        Text content of a user-message anchor (text parts only; attachments
        excluded per spec §11.3 v1 scope). Empty string when the anchor is
        not a user message.
    message_count:
        Number of conversation messages copied into the fork (excludes the
        fork_provenance sentinel prepended by this module).
    """

    fork_chat_id: str
    fork_chat_name: str
    fork_chat_path: str
    parent_chat_id: str
    anchor_text: str
    message_count: int


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _resolve_chats_dir(chats_dir: Optional[str]) -> str:
    """Return the resolved chats directory path.

    When *chats_dir* is None the function falls back to ``state.chats_dir``
    via a deferred import so the module can be loaded without a running server
    (test isolation).
    """
    if chats_dir is not None:
        return chats_dir
    from server.routes.shared_state import state  # deferred to avoid circular import
    return state.chats_dir


def _chat_name_from_id(chat_id: str) -> str:
    """Strip the ``.json`` extension from a chat filename to get the display name."""
    return chat_id[:-5] if chat_id.endswith(".json") else chat_id


def _extract_anchor_text(message: dict) -> str:
    """Extract the text-only body of a message for anchor_text population.

    Iterates over content parts and concatenates all ``type == "text"`` parts.
    Non-text parts (image, tool_use, tool_result, etc.) are skipped per §11.3.
    If ``content`` is a plain string (legacy format) it is returned as-is.

    HOTFIX 2026-05-22 (chi): existing user messages in real-world chats use
    the legacy schema with a ``message`` string field and NO ``content`` field
    (see relay/workspaces/<hash>/chats/*.json). The original implementation
    only consulted ``content`` and returned "" for these, breaking fork-anchor
    auto-paste into the prompt input. Now falls back to ``message`` when
    ``content`` is absent or yields no text.
    """
    content = message.get("content")
    if isinstance(content, str) and content:
        return content
    if isinstance(content, list):
        parts = [
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        ]
        joined = "".join(parts)
        if joined:
            return joined
    # Legacy schema fallback: user messages and pre-rebuild assistant
    # messages carry a plain "message" string instead of a structured
    # content array.
    legacy = message.get("message")
    if isinstance(legacy, str):
        return legacy
    return ""


def _fork_slice(raw, anchor_index, anchor_message):
    """Return ``(messages_to_copy, anchor_text)`` for a fork at *anchor_message*.

    A user-message anchor is exclusive: copy everything before it and seed
    the composer with its text so the user can re-send an edited prompt
    (Sprint 12.7). Any other role (assistant, model, lead, handoff) is
    inclusive: copy through the reply and leave the composer empty
    (PF-7 decision 10).
    """
    role = ""
    if isinstance(anchor_message, dict):
        role = anchor_message.get("role") or ""
    if role == "user":
        return raw[:anchor_index], _extract_anchor_text(anchor_message)
    return raw[:anchor_index + 1], ""


def _occupied_fork_slots(parent_name: str, chats_dir: str) -> set[int]:
    """Return the set of fork slot numbers already in use for *parent_name*.

    Slot 1 corresponds to ``"{parent_name} FORK"`` (no numeric suffix).
    Slot N >= 2 corresponds to ``"{parent_name} FORK{N}"``.
    """
    # Escape the parent name for use in a regex literal
    escaped = re.escape(parent_name)
    pattern = re.compile(rf"^{escaped} FORK(\d*)\.json$")

    occupied: set[int] = set()
    try:
        entries = os.listdir(chats_dir)
    except OSError:
        return occupied

    for entry in entries:
        m = pattern.match(entry)
        if m is None:
            continue
        suffix = m.group(1)
        occupied.add(1 if suffix == "" else int(suffix))

    return occupied


def _choose_fork_name(parent_name: str, chats_dir: str) -> str:
    """Return the next available fork display name for *parent_name*.

    Scans ``chats_dir`` for existing ``{parent_name} FORK{N?}.json`` files,
    builds the occupied-slot set, and returns the name for the lowest unused
    slot.  Slot 1 = ``"{parent_name} FORK"``; slot N >= 2 = ``"{parent_name}
    FORK{N}"``.
    """
    occupied = _occupied_fork_slots(parent_name, chats_dir)
    slot = 1
    while slot in occupied:
        slot += 1
    return parent_name + " FORK" if slot == 1 else f"{parent_name} FORK{slot}"


def _build_provenance_sentinel(parent_chat_id: str) -> dict:
    """Create the fork_provenance sentinel message for the fork file header."""
    return {
        "id": f"fork_meta_{uuid4().hex[:12]}",
        "role": "fork_provenance",
        "content": [],
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "turn_id": 0,
        "metadata": {"parent_chat_id": parent_chat_id},
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def create_fork(
    parent_chat_id: str,
    anchor_message_id: str,
    *,
    chats_dir: Optional[str] = None,
) -> ForkResult:
    """Create a new chat file that branches from *parent_chat_id* at *anchor_message_id*.

    The fork contains the parent's conversation through the anchor when the
    anchor is not a user message (PF-7 decision 10: copy THROUGH this reply).
    A user-message anchor stays exclusive: messages before it are copied and
    the anchor's text is returned as ``anchor_text`` so the caller can seed
    the new chat's prompt input (Sprint 12.7 / spec §11). Non-user anchors
    return ``anchor_text=""``.

    The new chat file is named with the next available ``{parent_name} FORK{N?}``
    suffix (spec §7.1) and is written to the same directory as the parent
    (flat structure, spec Domain 6.4).  A ``fork_provenance`` sentinel is
    prepended to the fork's message array so callers can recover
    ``parent_chat_id`` from the file directly (spec §5.2 provenance pill).

    Parameters
    ----------
    parent_chat_id:
        Filename of the parent chat (e.g. ``"My Chat.json"``).  Must exist
        in *chats_dir*.
    anchor_message_id:
        ``id`` field of the message that acts as the fork point.  User
        anchors copy messages before this one (exclusive). Any other role
        copies through this message (inclusive); later turns are excluded.
    chats_dir:
        Absolute path to the directory holding chat JSON files.  Defaults to
        ``state.chats_dir`` when omitted.

    Returns
    -------
    ``ForkResult`` describing the newly created fork.

    Raises
    ------
    FileNotFoundError
        When the parent chat file does not exist.
    ValueError
        When *anchor_message_id* is not found in the parent chat.
    json.JSONDecodeError
        When the parent chat file cannot be parsed as JSON.
    OSError
        When the fork file cannot be written to disk.
    """
    resolved_dir = _resolve_chats_dir(chats_dir)
    parent_path = Path(resolved_dir) / parent_chat_id

    if not parent_path.exists():
        raise FileNotFoundError(
            f"fork_engine: parent chat not found: {parent_path}"
        )

    # Load parent messages via the chat_io chokepoint (tolerates bare + wrapped).
    _parent_uuid, raw = load_chat_messages(parent_path)
    if not raw:
        raise ValueError(
            f"fork_engine: parent chat {parent_chat_id} has no messages"
        )

    # Locate anchor message index
    anchor_index: Optional[int] = None
    anchor_message: Optional[dict] = None
    for idx, msg in enumerate(raw):
        if isinstance(msg, dict) and msg.get("id") == anchor_message_id:
            anchor_index = idx
            anchor_message = msg
            break

    if anchor_index is None:
        raise ValueError(
            f"fork_engine: anchor message '{anchor_message_id}' not found in {parent_chat_id}"
        )

    messages_to_copy, anchor_text = _fork_slice(raw, anchor_index, anchor_message)

    # Choose a collision-aware fork name
    parent_name = _chat_name_from_id(parent_chat_id)
    fork_name = _choose_fork_name(parent_name, resolved_dir)
    fork_chat_id = fork_name + ".json"
    fork_path = Path(resolved_dir) / fork_chat_id

    # Build fork message array: provenance sentinel + deep-copied conversation prefix
    import copy
    provenance = _build_provenance_sentinel(parent_chat_id)
    fork_messages = [provenance] + copy.deepcopy(messages_to_copy)

    # Atomic, format-preserving write via the chat_io chokepoint. A fork is a
    # NEW chat file written BARE today (chat_uuid=None); it receives its own
    # uuid at S1b mint. The F1 guard no-ops on a fresh create, so this is
    # byte-equivalent to the prior fork-local atomic writer. The write takes the
    # chat lock (registry A) on the fork path so it serializes with any other
    # writer to that file; the collision-aware name makes contention rare.
    with _acquire_chat_lock(str(fork_path)):
        save_chat_messages(fork_path, None, fork_messages)

    _log.info(
        "fork_engine: created fork %s from %s at anchor %s (%d messages copied)",
        fork_chat_id,
        parent_chat_id,
        anchor_message_id,
        len(messages_to_copy),
    )

    return ForkResult(
        fork_chat_id=fork_chat_id,
        fork_chat_name=fork_name,
        fork_chat_path=str(fork_path),
        parent_chat_id=parent_chat_id,
        anchor_text=anchor_text,
        message_count=len(messages_to_copy),
    )
