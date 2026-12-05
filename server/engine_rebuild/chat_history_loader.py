"""
Rebuild Engine -- Chat History Loader
=====================================
Single-point reader for chat-history JSON files. Used by the stream-
request parser (and any future LLM-context-construction caller) to
load conversation history with the role='error' filter applied.

The ``exclude_errors`` flag (default ``True``) filters out
``role='error'`` entries so LLM-call failures persisted by the
Sprint 12.7 Failure-Persistence path are NOT echoed back into the
conversation history sent to the next LLM call. LA verbatim
2026-05-22: *"user visual ONLY"* / *"not sent to llms chat"*.

Frontend-facing reads (chat-history rendering in poll-history.js /
history-poller.js + the HTTP `/api/history` endpoint) intentionally
fetch via a separate path that keeps role='error' entries visible
to the user. This module's filter only applies to LLM-context
construction.

Legacy entries (chat files persisted before Sprint 12.7) do not
carry a ``role`` field on every entry. Absence of the field is
treated as non-error (backwards compat preserved on existing chats);
only entries with ``role == 'error'`` are filtered.

opus55bridge-d: the same filter drops entries flagged
``context_excluded`` -- a refused ask and its refusal card
(``server/routes/stream_refusal.py``). The vendor requires the context be
reset after a refusal; the person still sees both on screen.

compact-record (C-2): the LLM-facing read (``exclude_errors=True``) returns
the compaction projection (``compaction.record.project``): a compacted range
is replaced by its summary message and the ``role: "compaction"`` record
itself is never sent. The frontend-facing read (``exclude_errors=False``)
returns the raw entries, so the transcript keeps every original.

This is the **canonical single point of filter** for LLM-context
reads. Per-provider history translators (``google_stream``,
``vertex_stream``, ``openai_compat_history``, ``anthropic_stream``,
``xai_stream``, ``deepseek_stream``) receive ``context.messages``
that has already passed through this loader, so the filter is
symmetric across all providers without per-provider edits.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from server.core.chat_io import load_chat_messages
from server.engine_rebuild.compaction.record import project

_log = logging.getLogger(__name__)


def load_chat_history(
    chat_path: Path | str,
    exclude_errors: bool = True,
) -> list[dict[str, Any]]:
    """Read a chat-history JSON file with optional role='error' filter.

    Args:
        chat_path: path to the chat-history JSON file.
        exclude_errors: when True (default), filter out entries where
            ``role == 'error'``. Used by LLM context construction.
            Set False for frontend-facing reads.

    Returns:
        list of chat-history entries. Empty list when the file is
        missing, empty, malformed JSON, or not a JSON array.

    Notes:
        Legacy entries without a ``role`` field pass through
        unchanged regardless of ``exclude_errors``. Only entries
        whose ``role`` field equals the string ``'error'`` are
        filtered when ``exclude_errors`` is True.
    """
    # Route through the chat_io chokepoint: tolerates bare-array + wrapped
    # {chat_uuid, messages}; fail-safe (missing / corrupt / non-envelope -> []).
    _uuid, entries = load_chat_messages(chat_path)

    if exclude_errors:
        # Project first: a record's range is located in the raw file, then
        # the error / excluded filter runs over what would be sent.
        return [
            entry for entry in project(entries)
            if not (isinstance(entry, dict) and (
                entry.get("role") == "error"
                or entry.get("context_excluded") is True
            ))
        ]
    return entries
