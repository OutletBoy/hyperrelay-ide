"""
Rebuild Engine -- Cache Header Latch (compaction C62, header half)
==================================================================
Once the engine adds a beta header to a chat's Anthropic request, the chat
keeps sending it until its next compaction. A header that comes and goes
between turns (thinking switched off for one reply, say) would otherwise
change the request around a cached prefix; at a compaction the prefix is
rewritten anyway, so that is where the latch lets go (parity row B44,
compaction spec `## Parity`; the 1-hour lifetime half of C62 is cut by
D-LIFETIME).

What is latched is decided per header, never by default: ``LATCHED_HEADERS``
are the ones the engine adds on its own, and each of them is inert when its
feature is off (the beta opts in to a field or behaviour the request then
does not use). ``UNLATCHED_HEADERS`` carry their reason. A test proves every
registry header sits in exactly one of the two sets.

Scope of one latch: (chat session key, model). A model switch starts a fresh
latch -- the cache is per model, so nothing is saved by carrying the old
model's headers, and the new model was never checked against them.

HOME: the compaction spec puts header latches in ``compaction/state.py``
(slice C-1), persisted beside the chat file. C-1 had not merged when this
slice (C-10) ran, so the latch lives here, in memory: a server restart drops
it, which costs at most one cache write on the next turn. When C-1 lands this
state moves there and this module keeps only the policy.

``release_on_compaction`` is the compaction engine's call (C-4a): after a
compaction record is written, the chat's latch is released. It must be called
with the CHAT's session key, not the ``<session>:compaction`` anchor key.
"""

from __future__ import annotations

import threading
from collections import OrderedDict

from server.engine_rebuild.api_headers import (
    EXTENDED_OUTPUT_HEADER,
    FAST_MODE_HEADER,
    INTERLEAVED_THINKING_HEADER,
    THINKING_BINDING_CONTROLS_HEADER,
    THINKING_DISPLAY_UPDATES_HEADER,
    registered_beta_headers,
)

LATCHED_HEADERS: frozenset[str] = frozenset({
    # added whenever thinking is on for a pre-4.6 model; inert with it off
    INTERLEAVED_THINKING_HEADER,
    # added for a model whose notes arrive as progress updates; inert without
    # thinking.display="updates"
    THINKING_DISPLAY_UPDATES_HEADER,
    # added for a binding model whenever thinking is sent; inert without
    # thinking.block_binding
    THINKING_BINDING_CONTROLS_HEADER,
})

UNLATCHED_HEADERS: dict[str, str] = {
    FAST_MODE_HEADER: (
        "the user's own speed choice, which applies at once; the vendor's "
        "caching page lists a speed switch as a cache break in its own right, "
        "so holding the header would save nothing"
    ),
    EXTENDED_OUTPUT_HEADER: (
        "a Batch API output beta the streaming path never sets; latching it "
        "would only ever carry a header no turn asked for"
    ),
}

# Chats held at once. One entry is a model id and at most three short strings;
# past the cap the least recently used chat is dropped (its next turn re-sends
# only what it needs -- the same outcome as a restart).
MAX_LATCHED_CHATS: int = 1024

_LOCK = threading.Lock()
_STATE: "OrderedDict[str, tuple[str, frozenset[str]]]" = OrderedDict()


def latch_beta_headers(session_key: str | None, model: str, computed: list[str]) -> list[str]:
    """*computed* plus every header this chat has latched, in registry order.

    No session key -> *computed* unchanged and nothing stored.
    """
    if not session_key:
        return list(computed)
    wanted = [h for h in computed if h in LATCHED_HEADERS]
    with _LOCK:
        entry = _STATE.get(session_key)
        held = entry[1] if entry is not None and entry[0] == model else frozenset()
        held = held | frozenset(wanted)
        if held:
            _STATE[session_key] = (model, held)
            _STATE.move_to_end(session_key)
            while len(_STATE) > MAX_LATCHED_CHATS:
                _STATE.popitem(last=False)
        else:
            _STATE.pop(session_key, None)
    union = set(computed) | held
    order = registered_beta_headers()
    ordered = [h for h in order if h in union]
    # a header outside the registry (none today) keeps its computed position
    ordered += [h for h in computed if h not in order and h not in ordered]
    return ordered


def release_on_compaction(session_key: str | None) -> None:
    """Drop the chat's latch: its prefix has just been rewritten."""
    if not session_key:
        return
    with _LOCK:
        _STATE.pop(session_key, None)


def latched_chat_count() -> int:
    with _LOCK:
        return len(_STATE)


def reset_header_latch() -> None:
    """Clear every latch (tests, and a clean process state)."""
    with _LOCK:
        _STATE.clear()
