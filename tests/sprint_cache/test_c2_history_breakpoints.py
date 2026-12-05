"""C2 Task C -- the TWO history breakpoints, and the content normalization they
rest on.

ORACLE (ADR-022 -- current code is NEVER its own oracle):
  * ``docs/superpowers/specs/2026-07-24-prompt-cache-partition-design.md`` rev 3
    Sec 2.4 -- "a moving breakpoint at the tail of the prior turns (BP4) PLUS a
    trailing anchor at the previous request's tail position (BP3)... Without the
    anchor, any >20-block turn silently re-writes the entire history at full
    price while looking correct."
  * ``docs/superpowers/audits/2026-07-25-anthropic-caching-audit.md`` SecB-1 --
    "The lookback window is 20 blocks... If the system finds no matching entry
    in that window, checking stops (or resumes from the next explicit
    breakpoint, if any)."  The anchor IS that next explicit breakpoint.
  * ``tests/sprint_cache/test_c1r_history_byte_stability.py``::
    ``test_c2_documented_limit_consecutive_user_class_entries_merge`` -- the
    MEASURED limit this slice's anchor derivation must survive: the alternation
    merge rewrites the trailing history entry when two user-class entries
    adjoin, so a remembered tail index can point at bytes that changed.

WHY THESE TESTS AND NOT A LIVE HIT COUNT.  A dead anchor is INVISIBLE to the
obvious test: every small turn hits via BP4 alone and passes.  The properties
below (exact marker positions, prefix content stability, anchor-absent on a
rewrite) are what distinguish a live anchor from a decorative one without an
API key.  The live >20-block receipt remains the Phase-2 gate and is not
replaced by any of this.
"""
from __future__ import annotations

from typing import Any

import pytest

from sprint_cache.test_c2_anthropic_attach import (
    _MARKER_KEY,
    _wire_bytes,
    build,
    ctx,
    deep_marker_count,
)

# Re-export the autouse fixture so this module gets the same clean anchor store.
from sprint_cache.test_c2_anthropic_attach import (  # noqa: F401
    _fresh_anchor_state,
)


def _u(text: str) -> dict[str, Any]:
    return {"role": "user", "content": text}


def _a(text: str) -> dict[str, Any]:
    return {"role": "assistant", "content": text}


def _marked_message_indices(params: dict[str, Any]) -> list[int]:
    return [i for i, m in enumerate(params["messages"]) if deep_marker_count(m)]


def _strip_markers(node: Any) -> Any:
    """*node* with every ``cache_control`` key removed, recursively.

    The marker is METADATA, not content.  The provider's own 20-block lookback
    proves it: a read finds an entry a PREVIOUS request wrote at a position the
    CURRENT request does not mark, which is only possible if a marker's
    presence or absence does not change the prefix's identity.  So the property
    these assertions must test is that the CONTENT through the marked position
    is unchanged -- comparing raw bytes would fail for the one reason that does
    not matter.
    """
    if isinstance(node, dict):
        return {k: _strip_markers(v) for k, v in node.items() if k != _MARKER_KEY}
    if isinstance(node, list):
        return [_strip_markers(item) for item in node]
    return node


# ===========================================================================
# The pair: BP4 moving tail + BP3 trailing anchor
# ===========================================================================

def test_the_first_turn_marks_the_tail_and_has_no_anchor_yet():
    """BP4 alone on a cold session.  There is no previous request, so there is
    no position an entry was written at -- inventing one anchors on nothing."""
    params = build(ctx(messages=(_u("q1"), _a("a1"), _u("q2")), session_id="cold"))

    assert _marked_message_indices(params) == [2], (
        f"expected the tail (index 2) marked and nothing else; got "
        f"{_marked_message_indices(params)}"
    )


def test_the_second_turn_anchors_at_the_previous_tail_and_moves_the_new_tail():
    """The pair.  The anchor must land exactly where the previous request wrote
    an entry -- not one earlier, not one later, or the resume point the lookback
    falls back to holds no entry."""
    first = (_u("q1"), _a("a1"), _u("q2"))
    build(ctx(messages=first, session_id="warm"))

    params = build(ctx(messages=first + (_a("a2"), _u("q3")), session_id="warm"))

    assert _marked_message_indices(params) == [2, 4], (
        f"expected the anchor at the previous tail (2) and the new tail (4); "
        f"got {_marked_message_indices(params)} -- a misplaced anchor is a "
        f"silently dead lookback"
    )


def test_the_anchored_prefix_content_is_byte_identical_across_three_turns():
    """THE proof the mechanism rests on.

    A prefix cache keys on exact bytes.  If the representation of any message at
    or before the marked position changes between turns, the entry written last
    turn is unreachable this turn -- caching ships and silently never hits.
    Three turns, because one good pair does not prove stability.
    """
    turns = [
        (_u("q1"), _a("a1"), _u("q2")),
        (_u("q1"), _a("a1"), _u("q2"), _a("a2"), _u("q3")),
        (_u("q1"), _a("a1"), _u("q2"), _a("a2"), _u("q3"), _a("a3"), _u("q4")),
    ]
    prefixes = [
        _wire_bytes(
            _strip_markers(build(ctx(messages=m, session_id="stable"))["messages"][:3])
        )
        for m in turns
    ]

    assert all(p == prefixes[0] for p in prefixes), (
        "the rendered content of the first three messages changed between "
        "turns -- every entry written for that prefix is unreachable and the "
        "cache can never hit"
    )
    assert prefixes[0], "the compared prefix is empty; nothing was asserted"


def test_a_rewritten_trailing_entry_drops_the_anchor_rather_than_misplacing_it():
    """THE RIDER.  C1-R measured and pinned that the alternation merge REWRITES
    the trailing history entry when two user-class entries adjoin -- a peer-agent
    turn or an IDE event landing after a user turn.

    On those turns the remembered tail index points at bytes that CHANGED, so no
    entry exists for that prefix.  The anchor must be ABSENT, not placed: a
    marker there anchors on nothing and costs a slot while doing it.
    """
    build(ctx(messages=(_u("q1"), _a("a1"), _u("q2")), session_id="rewrite"))

    # The peer's turn merged into the trailing user entry (index 2's bytes
    # changed), and the conversation then grew normally.
    second = (
        _u("q1"), _a("a1"), _u("q2\n\n[Team -- Beta]:\npeer note"),
        _a("a2"), _u("q3"),
    )
    params = build(ctx(messages=second, session_id="rewrite"))

    assert _marked_message_indices(params) == [4], (
        f"expected the tail alone (index 4) after a trailing-entry rewrite; got "
        f"{_marked_message_indices(params)} -- an anchor at a rewritten "
        f"position holds no entry"
    )


def test_the_control_case_without_a_rewrite_does_produce_the_anchor():
    """The discriminator for the test above.  Same shape, same length, same
    growth -- ONLY the trailing-entry rewrite differs.  Without this pair, an
    implementation that simply never anchors would pass the rider test."""
    first = (_u("q1"), _a("a1"), _u("q2"))
    build(ctx(messages=first, session_id="control"))

    params = build(ctx(messages=first + (_a("a2"), _u("q3")), session_id="control"))

    assert _marked_message_indices(params) == [2, 4], (
        "the unrewritten control did not anchor -- the rider test above would "
        "pass against an implementation that never anchors at all"
    )


def test_a_within_turn_rebuild_does_not_emit_two_markers_at_one_position():
    """AgentLoopConfig is frozen, so an auto-continue iteration re-builds the
    request from the SAME message tuple.  The remembered tail then equals the
    current tail; two markers at one position waste a slot and cache one prefix
    twice."""
    messages = (_u("q1"), _a("a1"), _u("q2"))
    build(ctx(messages=messages, session_id="reentry"))
    params = build(ctx(messages=messages, session_id="reentry"))

    assert _marked_message_indices(params) == [2], (
        "a second build of the identical array produced a duplicate or "
        "misplaced history marker"
    )


def test_the_anchor_is_scoped_to_its_session():
    """Anchors are per-session facts.  One session's recorded tail applied to
    another's array marks a position that session never wrote."""
    build(ctx(messages=(_u("q1"), _a("a1"), _u("q2")), session_id="alpha"))
    params = build(ctx(
        messages=(_u("x1"), _a("y1"), _u("x2"), _a("y2"), _u("x3")),
        session_id="beta",
    ))

    assert _marked_message_indices(params) == [4], (
        "session beta inherited alpha's anchor"
    )


def test_an_unkeyed_session_gets_a_tail_but_never_an_anchor():
    """TurnContext.session_id is ``str | None``.  An unkeyed turn cannot address
    a per-session record, and bucketing every unkeyed turn together would let
    one conversation's fingerprint decide another's anchor -- wrong rather than
    merely absent."""
    first = (_u("q1"), _a("a1"), _u("q2"))
    build(ctx(messages=first, session_id=None))
    params = build(ctx(messages=first + (_a("a2"), _u("q3")), session_id=None))

    assert _marked_message_indices(params) == [4], (
        "an unkeyed turn produced an anchor; the store cannot be addressed "
        "without a session key"
    )


def test_no_history_marker_when_the_assembler_cleared_no_system_breakpoint():
    """The floor gate, without a second token count.

    A marker below the model's minimum cacheable size is accepted and SILENTLY
    ignored -- it burns one of four slots and nothing reports a failure.  A
    history marker's prefix strictly contains the system prefix the assembler
    already measured against the per-model floor plus margin, so an emitted
    system breakpoint proves the floor is cleared.  None emitted means this code
    cannot know, and forfeiting beats spending a slot on a guess.
    """
    params = build(ctx(
        messages=(_u("q1"), _a("a1"), _u("q2")), cache_breakpoints=(),
    ))

    assert _marked_message_indices(params) == [], (
        "a history marker was emitted with no system breakpoint to prove the "
        "prefix clears the per-model floor"
    )


# ===========================================================================
# Content normalization -- the precondition every assertion above rests on
# ===========================================================================

def test_string_content_is_rendered_as_blocks_on_every_message_not_only_marked_ones():
    """A marker attaches to a content BLOCK, and the history builder emits
    STRING content for every persisted entry
    (``stream_request_parser._load_chat_history`` concatenates strings).

    Converting only the marked messages is provably unstable: turn N marks index
    10 and converts it; two turns later the anchor has moved past 10, index 10
    reverts to string form, and the prefix through it no longer matches what was
    cached.  Uniform conversion makes the representation a function of content
    alone.
    """
    messages = (_u("q1"), _a("a1"), _u("q2"), _a("a2"), _u("q3"))
    params = build(ctx(messages=messages, session_id="norm"))

    for i, message in enumerate(params["messages"]):
        assert isinstance(message["content"], list), (
            f"message {i} still carries string content; the representation now "
            f"depends on WHERE the markers landed, which moves every turn"
        )
        assert message["content"][0]["type"] == "text"


def test_normalization_preserves_the_text_and_every_other_key():
    params = build(ctx(
        messages=({"role": "user", "content": "hello", "name": "u1"},),
        session_id="keys",
    ))
    message = params["messages"][0]

    assert message["role"] == "user"
    assert message["name"] == "u1", "normalization dropped a non-content key"
    assert message["content"][0]["text"] == "hello"


def test_building_a_request_never_mutates_the_callers_history():
    """``context.messages`` is the conversation the NEXT turn reloads.  Writing
    wire concerns back into it would make the history itself churn."""
    original = (
        {"role": "user", "content": "q1"},
        {"role": "assistant", "content": [{"type": "text", "text": "a1"}]},
    )
    snapshot = _wire_bytes(original)

    build(ctx(messages=original, session_id="nomutate"))

    assert _wire_bytes(original) == snapshot, (
        "the caller's message objects were mutated during request assembly"
    )


def test_an_empty_string_message_is_left_alone_and_the_marker_falls_back():
    """An empty text block is a shape not worth risking a rejection on, and it
    carries nothing to cache -- so it is neither converted nor marked, and the
    marker falls back to the nearest markable message."""
    params = build(ctx(
        messages=(_u("q1"), _a("a1"), _u("   ")), session_id="empty",
    ))

    assert params["messages"][2]["content"] == "   "
    assert _marked_message_indices(params) == [1], (
        "the marker did not fall back to the nearest markable message"
    )


def test_a_history_marker_lands_on_the_last_content_block_of_its_message():
    """Anthropic marks a BLOCK, and the prefix runs 'up to and including' it, so
    a marker on an earlier block of a multi-block message would silently exclude
    the rest of that message from the cached prefix."""
    messages = (
        _u("q1"),
        {"role": "assistant", "content": [
            {"type": "text", "text": "thinking out loud"},
            {"type": "tool_use", "id": "c1", "name": "file_read", "input": {}},
        ]},
    )
    params = build(ctx(messages=messages, session_id="lastblock"))

    content = params["messages"][1]["content"]
    assert _MARKER_KEY not in content[0], "marker landed on a non-final block"
    assert _MARKER_KEY in content[1], (
        "marker did not land on the message's LAST content block"
    )


@pytest.mark.parametrize("turn_count", [3, 5, 8])
def test_the_tail_marker_tracks_the_growing_array_every_turn(turn_count: int):
    """BP4 is the MOVING tail.  A tail marker that stops tracking growth freezes
    the cached prefix and every later turn re-writes everything after it."""
    messages: tuple[dict[str, Any], ...] = ()
    params = None
    for i in range(turn_count):
        messages = messages + (_u(f"q{i}"), _a(f"a{i}"))
        params = build(ctx(messages=messages, session_id=f"grow-{turn_count}"))

    assert max(_marked_message_indices(params)) == len(messages) - 1, (
        "the tail marker did not track the array's growth"
    )
