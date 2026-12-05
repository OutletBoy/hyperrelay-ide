"""chat_envelope.py -- Single source of truth for the chat-file on-disk format.

A chat file is EITHER the legacy bare array of message dicts ``[ {...}, ... ]``
OR the wrapped envelope ``{ "chat_uuid": "<uuid4>", "messages": [ {...}, ... ] }``.
Track-3 introduces the wrapped form so a chat carries a stable opaque id that
survives rename (the id is IN the content, not the filename). EVERY reader of a
chat file MUST go through ``read_chat_envelope`` so a wrapped chat is never
misread as empty; EVERY writer through ``to_chat_payload`` so an existing chat's
format (and its uuid, if any) is preserved.

This module is NEUTRAL on purpose: both engines (server/engine, server/engine_rebuild)
and the routes layer read/write chat files, so the helper lives in server/core and
imports nothing engine-specific (avoids an engine->engine dependency).

S1a contract: this module is ADDITIVE. ``ensure_chat_uuid`` is defined for S1b but
is NOT CALLED in S1a -- S1a produces zero wrapped chats; it only makes readers
TOLERATE them. The wrapped branch of ``to_chat_payload`` is therefore dormant in
S1a (every call passes ``chat_uuid=None`` -> bare output = unchanged behavior).
"""
from __future__ import annotations

import uuid
from typing import Any

_CHAT_UUID_KEY = "chat_uuid"
_MESSAGES_KEY = "messages"


def read_chat_envelope(raw: Any) -> tuple[str | None, list]:
    """Normalize already-parsed chat JSON to ``(chat_uuid | None, messages)``.

    - Wrapped dict ``{chat_uuid, messages}`` -> ``(uuid, messages-list)``.
    - Legacy bare list ``[...]``            -> ``(None, the-list)``.
    - Anything else (None, str, malformed)  -> ``(None, [])`` (fail-safe: a
      reader never crashes and never invents messages).

    Takes ALREADY-PARSED json (callers own file I/O + their own decode-error
    handling, which differs per call site); pure + total.
    """
    if isinstance(raw, list):
        return None, raw
    if isinstance(raw, dict):
        messages = raw.get(_MESSAGES_KEY)
        chat_uuid = raw.get(_CHAT_UUID_KEY)
        cu = chat_uuid if isinstance(chat_uuid, str) and chat_uuid else None
        return (cu, messages) if isinstance(messages, list) else (cu, [])
    return None, []


def to_chat_payload(chat_uuid: str | None, messages: list) -> Any:
    """Serialize back to the on-disk shape, FORMAT-PRESERVING.

    ``chat_uuid`` present -> wrapped ``{chat_uuid, messages}``; ``None`` -> bare
    list. In S1a every caller passes ``None`` -> always bare = behavior unchanged.
    """
    if chat_uuid:
        return {_CHAT_UUID_KEY: chat_uuid, _MESSAGES_KEY: messages}
    return messages


def ensure_chat_uuid(chat_uuid: str | None) -> str:
    """Return *chat_uuid* if present, else mint a fresh uuid4 hex.

    DEFINED FOR S1b -- NOT CALLED IN S1a. S1a produces zero wrapped chats; the
    create-mint enablement that calls this lands in S1b only after the full read
    fabric (backend + frontend) is confirmed.
    """
    return chat_uuid if (isinstance(chat_uuid, str) and chat_uuid) else uuid.uuid4().hex
