"""C1-R -- history byte-stability tripwires: clauses C1, C2, C6 + the static
prefix half.  These are the chain's SEAL GATE class: without them, caching
ships but silently never hits (07-07 spec Sec 3, Helper-ratified).

Oracle (ADR-022 -- the code is NEVER its own oracle):
  * docs/superpowers/specs/2026-07-07-prompt-caching-design.md Sec 3 --
      C1 "within one agent-loop run, iteration N's request must be a byte-prefix
         of iteration N+1's up to the new content";
      C2 "``_load_chat_history(chat, agent)`` twice on the same file ->
         byte-identical arrays; and turn N's reloaded array must be a prefix of
         turn N+1's ... for a fixed agent";
      C6 "agent switch / mode switch / compaction are ACCEPTED full-miss events,
         asserted as such ... any OTHER observed miss is a defect".
  * docs/superpowers/specs/2026-07-27-unified-caching-chain.md Sec 2 event 1
    (per-agent history rendering is inherent to the Sec 3 Team Protocol) and
    acceptance (j) -- "history byte-stability tripwire green across a 3-turn
    same-agent session and correctly RED across an agent switch (proving the
    per-agent rendering is SEEN, not assumed)".

WHY BYTES AND NOT EQUALITY.  Provider prefix caches key on exact bytes.  A
Python ``==`` on two message tuples is satisfied by two dicts with different key
order that serialize differently, so every comparison here goes through
``_wire_bytes`` -- one canonical, key-sorted encoding with a record separator
between messages, so a byte-prefix relation implies a whole-message prefix
relation and cannot be satisfied by half a message.
"""
from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from server.engine_rebuild.assembler import PromptCompilationConfig, assemble


# ---------------------------------------------------------------------------
# Canonical wire encoding (the unit every assertion below compares)
# ---------------------------------------------------------------------------

_RECORD_SEP = b"\x1e"


def _wire_bytes(messages) -> bytes:
    """Encode a message sequence to the bytes a prefix-cache would key on.

    ``sort_keys`` removes key-order noise (that axis is clause C5's, tested in
    the sibling file); the record separator makes a byte-prefix relation
    equivalent to a message-prefix relation -- without it, a truncated message
    could masquerade as a valid prefix.
    """
    return b"".join(
        json.dumps(m, sort_keys=True, ensure_ascii=False).encode("utf-8")
        + _RECORD_SEP
        for m in messages
    )


def _is_strict_prefix(shorter: bytes, longer: bytes) -> bool:
    return longer.startswith(shorter) and len(longer) > len(shorter)


def test_wire_encoding_separator_blocks_a_partial_message_false_prefix():
    """Guard on the guard.  Without the record separator, ``[{"a": 1}]`` and
    ``[{"a": 12}]`` would satisfy ``startswith`` and the prefix assertions below
    would accept a message whose content changed."""
    a = _wire_bytes([{"role": "user", "content": "hi"}])
    b = _wire_bytes([{"role": "user", "content": "hi there"}])
    assert not b.startswith(a), (
        "the canonical encoding lets a MUTATED message pass as a prefix -- "
        "every prefix assertion in this file would be unsound"
    )


# ===========================================================================
# A2 / A3 -- clause C2 (deterministic reload) and clause C6 (named busts),
#            against the real per-agent history builder.
# ===========================================================================

_AGENT_A = "agent-alpha"
_AGENT_B = "agent-beta"


def _assistant(agent_id: str, author: str, text: str) -> dict[str, Any]:
    return {
        "role": "assistant",
        "agent_id": agent_id,
        "author": author,
        "content": [{"type": "text", "text": text}],
    }


def _user(text: str) -> dict[str, Any]:
    return {"sender": "User", "message": text}


def _turns(n: int) -> list[dict[str, Any]]:
    """``n`` complete user/assistant exchanges with a fixed target agent, plus
    one peer-agent turn early on so the Team Protocol re-attribution is
    exercised rather than assumed."""
    raw: list[dict[str, Any]] = [
        _user("turn 1 question"),
        _assistant(_AGENT_A, "Alpha", "turn 1 answer"),
        _user("turn 2 question"),
        _assistant(_AGENT_B, "Beta", "peer opinion"),
        _assistant(_AGENT_A, "Alpha", "turn 2 answer"),
    ]
    for i in range(3, n + 1):
        raw.append(_user(f"turn {i} question"))
        raw.append(_assistant(_AGENT_A, "Alpha", f"turn {i} answer"))
    return raw


@pytest.fixture
def chat_dir(tmp_path, monkeypatch):
    """Point the parser's chat root at a temp dir and hand back a writer."""
    from server.routes import stream_request_parser as srp

    monkeypatch.setattr(srp.state, "chats_dir", str(tmp_path))

    def _write(name: str, entries: list[dict[str, Any]]) -> str:
        (tmp_path / name).write_text(
            json.dumps(entries, ensure_ascii=False), encoding="utf-8"
        )
        return name

    return _write


def _load(name: str, agent_id: str):
    from server.routes.stream_request_parser import _load_chat_history

    return _load_chat_history(name, agent_id)


def test_c2_reloading_the_same_file_twice_is_byte_identical(chat_dir):
    """Clause C2, first half.  Cross-turn caching rests entirely on this: the
    array is rebuilt from disk on EVERY request, so a build that is not
    reproducible is a guaranteed miss on every turn."""
    name = chat_dir("c2_determinism.json", _turns(3))

    first = _wire_bytes(_load(name, _AGENT_A))
    second = _wire_bytes(_load(name, _AGENT_A))

    assert first == second, (
        "two builds of the same chat file for the same agent produced "
        "different bytes -- cross-turn prefix caching cannot hit"
    )
    assert first, "fixture produced an empty history; the assertion is vacuous"


def test_c2_turn_n_history_is_a_strict_prefix_of_turn_n_plus_one(chat_dir):
    """Clause C2, second half -- append-only growth of the FLATTENED view.

    The flattened view is lossy and merge-folded, so 'the file grows' does not
    by itself imply 'the built array grows append-only'.  This asserts the
    property that actually matters at the wire.
    """
    name = "c2_growth.json"
    chat_dir(name, _turns(2))
    at_turn_2 = _wire_bytes(_load(name, _AGENT_A))

    chat_dir(name, _turns(3))
    at_turn_3 = _wire_bytes(_load(name, _AGENT_A))

    assert _is_strict_prefix(at_turn_2, at_turn_3), (
        "turn N's rendered history is not a strict byte-prefix of turn N+1's; "
        "the whole conversation re-writes the cache every turn.\n"
        f"  N   = {at_turn_2!r}\n  N+1 = {at_turn_3!r}"
    )


def test_c2_growth_holds_across_three_consecutive_turns(chat_dir):
    """Acceptance (j)'s '3-turn same-agent session', asserted as a chain rather
    than a single pair -- one good pair does not prove monotonic growth."""
    name = "c2_chain.json"
    snapshots = []
    for n in (2, 3, 4):
        chat_dir(name, _turns(n))
        snapshots.append(_wire_bytes(_load(name, _AGENT_A)))

    for earlier, later in zip(snapshots, snapshots[1:]):
        assert _is_strict_prefix(earlier, later), (
            f"prefix chain broken:\n  earlier={earlier!r}\n  later={later!r}"
        )


def test_c6_agent_switch_changes_the_bytes_and_is_an_accepted_bust(chat_dir):
    """Clause C6 + acceptance (j)'s second half.  The Team Protocol renders the
    SAME conversation differently per target agent (own turns -> assistant,
    peers -> user with a ``[Team -- name]`` prefix, then same-role merge), so an
    agent switch is a full history miss BY DESIGN.

    Asserting the difference is the point: it proves the per-agent rendering is
    SEEN by the test rather than assumed, so C2's determinism claim above can
    never be silently reinterpreted as 'history is agent-independent'.
    """
    name = chat_dir("c6_switch.json", _turns(3))

    as_a = _wire_bytes(_load(name, _AGENT_A))
    as_b = _wire_bytes(_load(name, _AGENT_B))

    assert as_a != as_b, (
        "the two agents render the same conversation identically -- either the "
        "Team Protocol attribution is not applied, or this fixture no longer "
        "contains a peer-authored turn, and C6's accepted-bust accounting is "
        "measuring nothing"
    )
    assert not as_b.startswith(as_a) and not as_a.startswith(as_b), (
        "one agent's rendering is a prefix of the other's -- the switch would "
        "be a partial rather than full miss, which the cost model does not price"
    )


def test_c6_same_agent_rebuild_after_a_switch_is_unchanged(chat_dir):
    """The other half of the named-bust contract: the bust is confined to the
    switch.  Switching away and back must not perturb the original agent's
    rendering, or the 'one-time full miss per switch' pricing is wrong."""
    name = chat_dir("c6_return.json", _turns(3))

    before = _wire_bytes(_load(name, _AGENT_A))
    _load(name, _AGENT_B)
    after = _wire_bytes(_load(name, _AGENT_A))

    assert before == after, (
        "rendering for agent A changed after a B build ran in between -- the "
        "builder is carrying state across calls"
    )


def test_c2_documented_limit_consecutive_user_class_entries_merge(chat_dir):
    """C1-R FINDING, pinned rather than assumed.

    ``_load_chat_history`` merges consecutive same-role entries for API
    alternation.  Peer-agent turns and IDE events both classify to role='user',
    so when the last entry of turn N is user-class and turn N+1 opens with
    another user-class entry, the merge REWRITES that trailing entry instead of
    appending a new one -- and turn N's array is then NOT a byte-prefix of turn
    N+1's.

    This is a real, bounded limit of the flattened view at HEAD, not a defect
    this slice introduces or can fix from its territory (``_load_chat_history``
    is outside it, and changing the merge is a history-semantics change far
    beyond C1-R).  It is pinned here so the boundary is a measured fact for C2's
    cost model: the prefix guarantee above holds for the ordinary
    user/assistant cadence and lapses exactly at a trailing user-class run.
    """
    name = "c2_merge_limit.json"
    base = [_user("q1"), _assistant(_AGENT_A, "Alpha", "a1"), _user("q2")]
    chat_dir(name, base)
    before = _wire_bytes(_load(name, _AGENT_A))

    # A peer agent speaks next -- user-class, adjacent to the trailing user turn.
    chat_dir(name, base + [_assistant(_AGENT_B, "Beta", "peer note")])
    after = _wire_bytes(_load(name, _AGENT_A))

    assert not _is_strict_prefix(before, after), (
        "the trailing-user-class merge no longer rewrites the last entry -- "
        "the documented C2 limit has changed and C2's cost model must be "
        "re-derived (this is good news, but it must be a deliberate update)"
    )


def _steered_turn(split: bool) -> list[dict[str, Any]]:
    """phonesend-3 B1: an answer that read a steer message at its second step.
    ``split`` is the saved layout since the fix (answer part 1, the steer
    message, answer part 2); otherwise the old one (the whole answer, then the
    steer message after it)."""
    steer = {"sender": "User", "message": "use bullet points", "steer": True}
    part1 = {"role": "assistant", "agent_id": _AGENT_A, "author": "Alpha", "content": [
        {"type": "text", "text": "Looking."},
        {"type": "tool_use", "id": "t1", "name": "glob", "input": {"pattern": "*"}},
        {"type": "tool_result", "tool_use_id": "t1", "content": "a.md", "is_error": False}]}
    part2 = _assistant(_AGENT_A, "Alpha", "Here they are.")
    if split:
        return [_user("list the files"), part1, steer, part2]
    whole = dict(part1, content=part1["content"] + part2["content"])
    return [_user("list the files"), whole, steer]


def test_c2_a_steered_answer_saved_in_parts_reloads_identically_and_grows_append_only(chat_dir):
    """The steered turn keeps C2: two reloads agree byte for byte, and the next
    exchange only appends (the steer message is answered by part 2, so the
    next question opens a new user message instead of rewriting it)."""
    name = "c2_steer.json"
    chat_dir(name, _steered_turn(split=True))
    first = _wire_bytes(_load(name, _AGENT_A))
    assert first == _wire_bytes(_load(name, _AGENT_A))
    chat_dir(name, _steered_turn(split=True) + [
        _user("next question"), _assistant(_AGENT_A, "Alpha", "next answer")])
    assert _is_strict_prefix(first, _wire_bytes(_load(name, _AGENT_A))), (
        "a steered turn broke append-only growth of the reloaded history")


def test_c2_negative_a_steer_saved_after_the_whole_answer_is_rewritten_next_turn(chat_dir):
    """Negative polarity: the pre-fix layout left the steer message trailing,
    so the next question merged into it -- a full rewrite of that message
    (a cache miss) and the steer read as part of a new, unanswered request."""
    name = "c2_steer_old.json"
    chat_dir(name, _steered_turn(split=False))
    before = _wire_bytes(_load(name, _AGENT_A))
    chat_dir(name, _steered_turn(split=False) + [_user("next question")])
    after = _load(name, _AGENT_A)
    assert not _is_strict_prefix(before, _wire_bytes(after))
    assert after[-1]["content"] == "use bullet points\n\nnext question"


# ===========================================================================
# A1 -- clause C1: within-turn append-only across agent-loop iterations
# ===========================================================================

def _loop_config(messages: tuple[dict, ...]):
    """An AgentLoopConfig wired for a budget-driven auto-continue."""
    from server.engine_rebuild.agent_loop import AgentLoopConfig
    from server.engine_rebuild.effort_system import EffortLevel  # noqa: F401
    from server.engine_rebuild.model_router import ModelConfig, Provider
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.token_budget import TokenBudget
    from server.engine_rebuild.workload import WorkloadKind

    compilation = PromptCompilationConfig(
        agent_name="alpha",
        agent_id=_AGENT_A,
        provider="anthropic",
        model="claude-opus-5",
        project_root=".",
        relay_dir="relay",
        enabled_tools=("file_read", "bash"),
        session_context={"is_interactive": True, "skills_available": True},
    )
    return AgentLoopConfig(
        compilation_config=compilation,
        model_config=ModelConfig(
            model_id="claude-opus-5",
            provider=Provider.ANTHROPIC,
            max_output_tokens=4096,
            supports_thinking=True,
            supports_vision=True,
            supports_effort=True,
            context_window=200_000,
        ),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
        effort_level=None,
        workload_kind=WorkloadKind.INTERACTIVE,
        messages=messages,
        enabled_tools=(),
        token_budget=TokenBudget(target_tokens=1_000_000, current_output=0),
        session_id="c1r-session",
        max_turns=3,
    )


async def _collect_contexts(config) -> list:
    """Run the loop with a recording stub in place of ``stream_turn`` and
    return the ``TurnContext`` handed to each iteration."""
    from server.engine_rebuild import agent_loop as al
    from server.engine_rebuild.stream_events import TurnComplete, TurnResult
    from server.engine_rebuild.workload import WorkloadKind

    seen: list = []

    async def _fake_stream_turn(ctx, stream_fn):
        seen.append(ctx)
        yield TurnComplete(result=TurnResult(
            response_text="ok",
            thinking_text="",
            tool_calls=(),
            input_tokens=10,
            output_tokens=5,
            stop_reason="end_turn",
            workload_kind=WorkloadKind.INTERACTIVE,
        ))

    with patch.object(al, "stream_turn", _fake_stream_turn):
        async for _event in al.run_agent_loop(config, stream_fn=MagicMock()):
            pass
    return seen


def _last_breakpoint_prefix(ctx, breakpoints) -> bytes:
    """The system bytes a marker at the last breakpoint would close."""
    if not breakpoints:
        return b""
    last = max(breakpoints)
    return _wire_bytes(list(ctx.system_blocks[: last + 1]))


@pytest.mark.asyncio
async def test_c1_consecutive_loop_iterations_share_a_byte_identical_prefix():
    """Clause C1.  ``assemble()`` re-runs on EVERY agent-loop iteration
    (agent_loop.py:198), so the cached prefix is recompiled from scratch each
    time.  If any of it churns per call, the largest single win for agentic
    turns -- the within-turn re-send -- never lands.
    """
    config = _loop_config(({"role": "user", "content": "start"},))
    contexts = await _collect_contexts(config)

    assert len(contexts) >= 2, (
        f"expected the loop to auto-continue at least twice; got "
        f"{len(contexts)} iteration(s) -- the assertion below is vacuous"
    )

    payload = assemble(config.compilation_config)
    assert payload.cache_breakpoints, (
        "no breakpoint on this config -- the prefix under test is empty"
    )

    prefixes = [
        _last_breakpoint_prefix(c, payload.cache_breakpoints) for c in contexts
    ]
    assert all(p == prefixes[0] for p in prefixes), (
        "the cached system prefix changed between agent-loop iterations within "
        "a single turn"
    )
    assert prefixes[0], "the compared prefix is empty; nothing was asserted"


@pytest.mark.asyncio
async def test_c1_messages_are_identical_across_iterations_of_one_run():
    """The message array is frozen for the duration of one ``run_agent_loop``
    (``AgentLoopConfig`` is frozen); growth happens between caller re-entries,
    which the next test covers.  Pinned so a future mid-loop mutation of the
    history -- compaction is the live candidate, 07-07 Sec 7 -- cannot land
    silently: it is a NAMED bust and must be declared, not discovered."""
    config = _loop_config(({"role": "user", "content": "start"},))
    contexts = await _collect_contexts(config)

    wire = [_wire_bytes(c.messages) for c in contexts]
    assert all(w == wire[0] for w in wire), (
        "the message array mutated between iterations of one loop run"
    )


@pytest.mark.asyncio
async def test_c1_caller_re_entry_appends_and_keeps_the_earlier_request_a_prefix():
    """The real agentic cadence: the loop RETURNS on tool_use, the caller
    executes tools, appends the result, and re-enters.  Iteration N's request
    content must survive as a byte-prefix of iteration N+1's, with only new
    blocks after it."""
    first_messages = ({"role": "user", "content": "start"},)
    second_messages = first_messages + (
        {
            "role": "assistant",
            "content": [{"type": "tool_use", "id": "call_1",
                         "name": "file_read", "input": {"path": "a.py"}}],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "call_1",
                         "content": "file body"}],
        },
    )

    first = await _collect_contexts(_loop_config(first_messages))
    second = await _collect_contexts(_loop_config(second_messages))

    before = _wire_bytes(first[0].messages)
    after = _wire_bytes(second[0].messages)
    assert _is_strict_prefix(before, after), (
        "the re-entered request is not an append of the previous one:\n"
        f"  before={before!r}\n  after={after!r}"
    )

    payload = assemble(_loop_config(first_messages).compilation_config)
    assert payload.cache_breakpoints
    assert (
        _last_breakpoint_prefix(first[0], payload.cache_breakpoints)
        == _last_breakpoint_prefix(second[0], payload.cache_breakpoints)
    ), "the system prefix moved between the tool call and the tool result"


# ===========================================================================
# A4 -- static prefix double-assemble (the system-prompt half of stability)
# ===========================================================================

def _cfg(**overrides) -> PromptCompilationConfig:
    defaults = dict(
        agent_name="alpha",
        agent_id=_AGENT_A,
        provider="anthropic",
        model="claude-opus-5",
        project_root=".",
        relay_dir="relay",
        enabled_tools=("file_read", "bash", "web_search"),
        session_context={"is_interactive": True, "skills_available": True},
    )
    defaults.update(overrides)
    return PromptCompilationConfig(**defaults)


def test_a4_two_assembles_agree_byte_for_byte_up_to_the_last_breakpoint():
    """The cached region must be reproducible across calls in one session.

    Deliberately NOT clock-frozen: the date/time block is post-breakpoint by
    construction, so this assertion is immune to a minute rolling over between
    the two calls -- and that immunity is itself part of what it proves.
    """
    config = _cfg()
    first = assemble(config)
    second = assemble(config)

    assert first.cache_breakpoints == second.cache_breakpoints, (
        f"breakpoint placement moved between two assembles: "
        f"{first.cache_breakpoints} vs {second.cache_breakpoints}"
    )
    assert first.cache_breakpoints, "no breakpoint emitted; nothing to compare"

    last = max(first.cache_breakpoints)
    assert _wire_bytes(first.segments[: last + 1]) == _wire_bytes(
        second.segments[: last + 1]
    ), "the cached system prefix is not reproducible within one session"


def test_a4_only_the_date_block_may_differ_between_two_assembles():
    """With the one minute-resolution block frozen, the ENTIRE payload must be
    byte-identical -- so any other per-call churn (a timestamp, a counter, a set
    iteration order) is caught here rather than surviving behind the
    breakpoint-prefix assertion above."""
    from server.engine_rebuild import assembler as asm

    with patch.object(
        asm, "_build_date_orientation_block", return_value="FROZEN DATE BLOCK"
    ):
        first = assemble(_cfg())
        second = assemble(_cfg())

    assert _wire_bytes(first.segments) == _wire_bytes(second.segments), (
        "a segment other than the date block changed between two assembles in "
        "one session -- something in the prompt churns per call"
    )
    assert first.diagnostics.content_hash == second.diagnostics.content_hash


def test_a4_the_date_block_is_the_last_segment_and_sits_after_every_breakpoint():
    """The structural precondition the test above relies on.  If the date block
    ever moved ahead of a breakpoint, the cached prefix would churn every
    minute and the double-assemble assertion would start failing for the right
    reason -- this states the precondition so the diagnosis is immediate."""
    payload = assemble(_cfg())
    names = [fp.section_name for fp in payload.diagnostics.section_fingerprints]

    assert names[-1] == "date_orientation"
    if payload.cache_breakpoints:
        assert max(payload.cache_breakpoints) < len(names) - 1, (
            "a breakpoint closes a prefix that includes the date/time block"
        )
