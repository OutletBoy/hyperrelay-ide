"""
Rebuild Engine -- Anthropic Prompt-Cache Markers
=================================================
Everything that decides WHERE a ``cache_control`` marker goes on an assembled
Anthropic request, and enforces that no request carries more than the provider
allows.  Extracted verbatim from ``anthropic_stream`` (C2-T): the normalizer's
job is turning SDK events into typed ``StreamEvent``s, and marker placement is
a separate concern that had grown to roughly half the file.

C2 -- spec 2026-07-24 rev 3 Sec 2.3/2.4/2.5.

The provider allows FOUR breakpoints per request, counted TOGETHER across
`tools` + `system` + `messages` -- one global pool, not per-array (audit
2026-07-25 SecA-1).  The ratified allocation (spec Sec 2.3):

  BP1  end of product-static   |  from the assembler, via
  BP2  end of session-static   |  TurnContext.cache_breakpoints
  BP3  trailing history anchor -- the PREVIOUS request's tail position
  BP4  moving history tail

NO marker goes on the tools array (spec Sec 3.3): tools are first on the wire
and a system marker closes a prefix that already includes them, so a tools
marker buys coverage we already have and costs a slot the anchor needs.
NO top-level automatic `cache_control` either (spec Sec 2.3, RATIFIED
rejection): with four explicit slots it returns 400 by construction.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

# Per-request budget, mirrored from cache_policy so the wire seam enforces the
# same number the build-time gate does.
from server.engine_rebuild.cache_policy import MAX_CACHE_BREAKPOINTS
from server.engine_rebuild.turn_handler import TurnContext

_log = logging.getLogger(__name__)

_CACHE_TTL = "5m"

# Anchor store: session key -> (tail_index, fingerprint of the prefix it closed).
#
# WHY STATE AND NOT A STRUCTURAL DERIVATION.  The anchor must sit where the
# PREVIOUS request actually wrote an entry.  That position is a fact about what
# happened, and inferring it from the current array's shape (e.g. "walk back
# over the trailing tool_use/tool_result run") is a guess about the caller's
# append pattern that fails silently when the pattern differs.  Recording it is
# exact.
#
# The fingerprint is what makes the record SAFE rather than merely remembered:
# C1-R measured and pinned that the alternation merge REWRITES the trailing
# history entry when two user-class entries adjoin (a peer-agent turn or an IDE
# event landing after a user turn) -- see
# tests/sprint_cache/test_c1r_history_byte_stability.py::
# test_c2_documented_limit_consecutive_user_class_entries_merge.  On those turns
# the remembered index points at bytes that CHANGED, and a marker there would
# anchor on a prefix no entry exists for.  Re-checking the fingerprint demotes
# the anchor to "absent" on exactly those turns instead, so the mechanism is
# correct on the irregular cadence and not only the ordinary one.
_ANCHOR_STATE: dict[str, tuple[int, str]] = {}

# Bound on the store.  Sessions are unbounded over a long-lived relay process;
# an unbounded dict here would be a slow leak.  Oldest insertion is evicted --
# losing an anchor costs one sub-optimal turn, never correctness.
_ANCHOR_STATE_MAX = 512


def reset_cache_anchor_state() -> None:
    """Clear the per-session anchor store.

    Test seam: without it, one test's recorded anchor satisfies or defeats the
    next and the suite's verdict depends on execution order.
    """
    _ANCHOR_STATE.clear()


def _session_key(context: TurnContext) -> str:
    """A non-None partition key for *context*.

    ``TurnContext.session_id`` is ``str | None``.  A None key cannot address a
    per-session record at all, so an unkeyed turn simply gets no anchor rather
    than sharing one bucket with every other unkeyed turn -- which would let one
    session's fingerprint invalidate another's and produce anchors that are
    wrong rather than merely absent.
    """
    return context.session_id or ""


def _without_markers(node: Any) -> Any:
    """*node* with every ``cache_control`` key removed, recursively."""
    if isinstance(node, dict):
        return {
            key: _without_markers(value)
            for key, value in node.items()
            if key != "cache_control"
        }
    if isinstance(node, list):
        return [_without_markers(item) for item in node]
    return node


def _prefix_fingerprint(messages: list[dict[str, Any]], upto: int) -> str:
    """Hash of ``messages[0..upto]`` as a prefix cache would key on them.

    ``sort_keys`` removes key-order noise; the record separator makes a prefix
    relation on the digest input equivalent to a whole-message prefix relation,
    so a truncated message cannot masquerade as a matching prefix.

    MARKERS ARE EXCLUDED, and that is a correctness requirement, not a
    convenience.  The provider's own 20-block lookback proves a marker is
    metadata rather than content: a read finds an entry a PREVIOUS request wrote
    at a position the CURRENT request does not mark, which is only possible if a
    marker's presence or absence leaves the prefix's identity unchanged.  A
    position is therefore recorded once with a marker (it was the tail) and
    re-checked later without one (it is now merely an anchor candidate) -- hash
    the marker and every anchor is dropped on the very next turn.
    """
    hasher = hashlib.sha256()
    for message in messages[: upto + 1]:
        hasher.update(
            json.dumps(
                _without_markers(message), sort_keys=True, ensure_ascii=False,
            ).encode("utf-8", errors="replace"),
        )
        hasher.update(b"\x1e")
    return hasher.hexdigest()


def normalize_message_content(
    messages: tuple[dict[str, Any], ...],
) -> list[dict[str, Any]]:
    """Render every message's content as a list of content blocks.

    WHY UNIFORMLY, AND NOT ONLY WHERE A MARKER LANDS.  A ``cache_control``
    marker attaches to a content BLOCK, so marking a string-content message
    requires block form -- and the persisted history builder emits string
    content for every entry (``stream_request_parser._load_chat_history``
    concatenates strings on merge).  Converting only the marked messages is
    provably unstable: turn N marks index 10 and converts it; two turns later
    the anchor has moved past 10, index 10 reverts to string form, and the
    prefix through it no longer matches what was cached -- a guaranteed miss on
    the very mechanism this code exists to create.  Converting every message on
    every turn makes the representation a deterministic function of content, so
    the prefix is byte-stable turn over turn.

    It also makes an UNDOCUMENTED question irrelevant rather than guessed
    (CLAUDE.md Sec 25): the provider accepts both forms, but whether its cache
    hashes before or after normalizing string content is not documented.  Under
    uniform conversion the wire only ever carries one of the two forms, so the
    answer cannot affect us.

    An empty or whitespace-only string is left untouched and is never marked --
    an empty text block is not a shape worth risking on a rejection, and it
    carries nothing to cache.
    """
    normalized: list[dict[str, Any]] = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            message = {**message, "content": [{"type": "text", "text": content}]}
        normalized.append(message)
    return normalized


def _markable(message: dict[str, Any]) -> bool:
    """True when *message* has a content block a marker can attach to."""
    content = message.get("content")
    return isinstance(content, list) and bool(content) and isinstance(
        content[-1], dict,
    )


def _with_marker(message: dict[str, Any]) -> dict[str, Any]:
    """Copy *message* with a cache marker on its LAST content block.

    Copies at every level it touches: ``context.messages`` is the caller's
    conversation history, and mutating it here would write wire concerns back
    into the history the next turn reloads.
    """
    content = list(message["content"])
    content[-1] = {**content[-1], "cache_control": _marker()}
    return {**message, "content": content}


def _marker() -> dict[str, str]:
    """A fresh 5m ephemeral marker.

    Fresh per call so no two blocks share one mutable dict.  5m on ALL markers
    is the spec Sec 2.5 RATIFIED ruling: the 1h tier's 2x write premium is a
    certain cost on every cold turn while the idle-gap miss is a conjectured
    frequency, so C2 buys the measurement (Task D telemetry) before paying it.
    """
    return {"type": "ephemeral", "ttl": _CACHE_TTL}


def _resolve_history_breakpoints(
    context: TurnContext,
    messages: list[dict[str, Any]],
    slots_left: int,
) -> tuple[int, ...]:
    """Indices in *messages* that should carry a marker, tail first.

    Returns at most two: the moving tail (BP4) and the trailing anchor (BP3).

    ORDER OF PRIORITY when only one slot remains: the TAIL.  Reads can find an
    entry a previous request wrote by walking back (the 20-block lookback), but
    only a breakpoint WRITES one -- so without the tail marker no history entry
    is ever created and the anchor would point at nothing.  The anchor is the
    remedy for the lookback running out (audit SecB-1); the tail is what makes
    there be anything to look back to.

    FLOOR GATE, WITHOUT A SECOND TOKEN COUNT.  A marker below the model's
    minimum cacheable size is accepted and SILENTLY ignored -- it burns one of
    four slots and nothing reports a failure.  A history marker's prefix is
    ``tools + system + messages[0..i]``, a strict superset of the prefix the
    assembler's own gate already measured against the per-model floor plus its
    margin.  So: if the assembler emitted at least one system breakpoint, the
    prefix here clears the floor BY CONSTRUCTION and no re-count is needed.  If
    it emitted none, this code cannot know whether the floor is cleared, and it
    forfeits the marker rather than spending a slot on a guess.
    """
    if slots_left <= 0 or not messages or not context.cache_breakpoints:
        return ()

    tail = len(messages) - 1
    while tail >= 0 and not _markable(messages[tail]):
        tail -= 1
    if tail < 0:
        return ()

    chosen = [tail]
    if slots_left > 1:
        anchor = _lookup_anchor(context, messages, tail)
        if anchor is not None:
            chosen.append(anchor)
    return tuple(chosen)


def _lookup_anchor(
    context: TurnContext,
    messages: list[dict[str, Any]],
    tail: int,
) -> int | None:
    """The previous request's tail position, if it is still a valid prefix."""
    key = _session_key(context)
    if not key:
        return None
    remembered = _ANCHOR_STATE.get(key)
    if remembered is None:
        return None

    index, fingerprint = remembered
    if index >= tail:
        # Same array as last time (a within-turn auto-continue iteration re-uses
        # the frozen message tuple) -- the anchor would land on the tail and the
        # two markers would collapse to one.  Nothing to add.
        return None
    if not _markable(messages[index]):
        return None
    if _prefix_fingerprint(messages, index) != fingerprint:
        # The C1-R trailing-entry rewrite: the remembered position's bytes
        # changed, so no entry exists for this prefix and a marker here would
        # anchor on nothing.  Absent beats wrong.
        _log.debug(
            "cache anchor dropped for session %r: prefix through index %d no "
            "longer matches the recorded fingerprint (trailing-entry rewrite)",
            key, index,
        )
        return None
    return index


def _record_anchor(
    context: TurnContext,
    messages: list[dict[str, Any]],
    tail: int,
) -> None:
    """Remember *tail* as the position this request wrote an entry at."""
    key = _session_key(context)
    if not key:
        return
    if key not in _ANCHOR_STATE and len(_ANCHOR_STATE) >= _ANCHOR_STATE_MAX:
        _ANCHOR_STATE.pop(next(iter(_ANCHOR_STATE)))
    _ANCHOR_STATE[key] = (tail, _prefix_fingerprint(messages, tail))


def count_cache_markers(params: dict[str, Any]) -> int:
    """Count every ``cache_control`` marker the assembled *params* carry.

    ``api_headers.has_cache_breakpoints`` answers the boolean form of this
    question and stays the project's named detector; the budget is a COUNT, and
    the provider counts across all three arrays together (audit SecA-1), so it
    is counted the same way here.  A test pins the two consistent.
    """
    total = 0
    for block in params.get("system", []):
        if isinstance(block, dict) and "cache_control" in block:
            total += 1
    for tool in params.get("tools", []):
        if isinstance(tool, dict) and "cache_control" in tool:
            total += 1
    for message in params.get("messages", []):
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, list):
            total += sum(
                1 for part in content
                if isinstance(part, dict) and "cache_control" in part
            )
    return total


def apply_cache_markers(context: TurnContext, params: dict[str, Any]) -> int:
    """Attach every cache marker this request is entitled to, in place.

    Runs AFTER the rest of ``params`` is assembled so the budget check sees the
    real wire shape rather than an intention.

    Returns the number of markers PLACED -- the count the telemetry record
    reports as ``markers_emitted`` (C2-R).  The return value is accumulated
    from the two placement decisions below (system breakpoints + resolved
    history markers), NEVER from ``count_cache_markers``: that scan is the
    independent verification oracle (it doubles as the budget net at the end
    of this function), and a report derived from it would let a placement bug
    and its own verification agree with each other.
    """
    breakpoints = tuple(context.cache_breakpoints)
    if len(breakpoints) > MAX_CACHE_BREAKPOINTS:
        raise ValueError(
            f"cache breakpoint budget exceeded before the wire: "
            f"{len(breakpoints)} system breakpoints requested, "
            f"{MAX_CACHE_BREAKPOINTS} allowed per request (counted across "
            f"tools + system + messages). Breakpoints: {breakpoints}"
        )

    system = params["system"]
    for index in breakpoints:
        if not 0 <= index < len(system):
            raise ValueError(
                f"cache breakpoint index {index} is outside the assembled "
                f"system array (len={len(system)}). The partition metadata and "
                f"the blocks it indexes came from different builds; a marker "
                f"dropped here would cache nothing while reading as wired."
            )
        system[index] = {**system[index], "cache_control": _marker()}

    messages = params["messages"]
    history = _resolve_history_breakpoints(
        context, messages, MAX_CACHE_BREAKPOINTS - len(breakpoints),
    )
    for index in history:
        messages[index] = _with_marker(messages[index])

    if history:
        # history[0] is the tail by construction -- the position an entry was
        # just written at, and therefore the position next turn's anchor wants.
        _record_anchor(context, messages, history[0])

    total = count_cache_markers(params)
    if total > MAX_CACHE_BREAKPOINTS:
        raise ValueError(
            f"cache breakpoint budget exceeded: {total} markers on the "
            f"assembled request, {MAX_CACHE_BREAKPOINTS} allowed (counted "
            f"across tools + system + messages)."
        )

    # Accumulated from the placement decisions above -- deliberately NOT the
    # scan's `total` sitting two lines up.  The scan is the independent
    # oracle the C2-R equality test compares this return against; deriving
    # the report from it would make that proof compare a value to itself.
    return len(breakpoints) + len(history)
