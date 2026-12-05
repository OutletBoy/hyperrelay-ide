"""session_ids.py -- Single source of truth for session-id character sanitization.

The Rebuild engine builds a synthetic session id "{chat_stem}__{agent_id}" when
the caller omits an explicit session_id (server/routes/stream_request_parser.py
:_resolve_session_id) and persists every EditLog record under a file named for
that id (server/engine_rebuild/edit_log.py :_session_path / _persist_session). A
chat named "more test" therefore lives on disk as "more_test__<agent>.json".

Any reader that locates those files by chat name MUST apply the SAME character
transform to the chat stem before globbing. Before 2026-06-08 the readers used
glob.escape on the RAW stem -- the WRONG transform: escape preserves characters
to match them LITERALLY, but the on-disk name was produced by SANITIZE (every
[^A-Za-z0-9_-] replaced with "_"), so the original characters are not literally
present to match. The result was a guaranteed glob miss for any chat name the
sanitizer altered (spaces, brackets, dots) -- the revert "No files affected"
data-safety bug. Centralizing the transform here makes the read and write sides
incapable of drifting again.

LOSSY by design: distinct inputs can collapse to the same output ("more test"
and "more_test" both -> "more_test"), and the readers' "__*" glob boundary
additionally unions stems that are prefix-compatible up to the delimiter (a
search for "more" matches "more_"'s "more___agent.json"). Those collisions are
intrinsic to the character-class sanitizer + the delimiter glob and are
intentionally NOT resolved here (a non-lossy encoding would be a separate,
larger change). Documented as a known rare residual.
"""
from __future__ import annotations

import re

# Characters permitted verbatim in a storage-safe session id. Every other
# character -- space, ".", ":", "/", "\\", "[", "]", "*", "?", ... -- collapses
# to "_". MUST stay identical to the historical inline regex the writer used
# (server/routes/stream_request_parser.py) so existing on-disk EditLog file
# names continue to resolve.
_UNSAFE_SESSION_CHARS = re.compile(r"[^A-Za-z0-9_-]")


def sanitize_session_component(text: str) -> str:
    """Collapse every character outside ``[A-Za-z0-9_-]`` in *text* to ``_``.

    The shared normalization used by BOTH the synthetic-session-id writer and
    every chat-stem reader that locates the resulting on-disk EditLog files.
    Applied per-character, so ``sanitize(f"{stem}__{agent}")`` equals
    ``sanitize(stem) + "__" + sanitize(agent)`` -- which is what lets a reader
    reproduce the writer's stem from the chat name alone. Idempotent on
    already-sanitized input. Returns a plain ``str``; callers needing a
    non-empty fallback (the writer's ``or "default"``) apply it themselves.
    """
    return _UNSAFE_SESSION_CHARS.sub("_", str(text))
