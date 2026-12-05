"""C2 Tasks D + F -- the cache telemetry record, and the floor self-check that
consumes it.

ORACLE (ADR-022 -- current code is NEVER its own oracle):
  * ``docs/superpowers/specs/2026-07-27-unified-caching-chain.md``
      Sec 4 -- the normalized, provider-generic record
        ``{provider, model, cache_written_tokens, cache_read_tokens,
        uncached_input_tokens, source_fields}``, plus "context dimensions on
        every record: agent_id, mode, session/window key, and whether this turn
        followed an agent-switch or mode-switch"; and the window key as "a
        day-one schema decision made cheap on purpose... collected data cannot
        be re-keyed";
      Sec 3 P-2 -- the floor self-check: "markers were emitted AND
        cache_creation_input_tokens == 0 AND cache_read_input_tokens == 0...
        surfaced as a logged warning + dashboard flag, never silent";
      Sec 3 P-2 discriminator rider -- "an invalidation MISS is a WRITE... the
        floor-suspect signature requires creation == 0 -- the provider
        DECLINING to cache despite markers";
      acceptance (g), (h) and (k).
  * ``docs/superpowers/audits/2026-07-25-anthropic-caching-audit.md`` SecA-6 --
    the field names, their presence in streaming ``message_start``, and the
    rider that ``input_tokens`` counts only tokens AFTER the last breakpoint so
    a hit must NEVER be inferred from a drop in it.

WHY TELEMETRY IS DEFINITION-OF-DONE AND NOT A FOLLOW-UP.  Before this slice
neither cache field appeared anywhere in the live tree, so the chain would have
shipped unverifiable: markers attached, nothing able to say whether they ever
produced a read.
"""
from __future__ import annotations

import logging

import pytest


@pytest.fixture(autouse=True)
def _fresh_telemetry():
    from server.engine_rebuild import cache_telemetry as ct

    ct.reset_cache_telemetry()
    yield
    ct.reset_cache_telemetry()


def _record(**overrides):
    """A record for an ordinary WARM turn (markers emitted, a read landed)."""
    from server.engine_rebuild.cache_telemetry import record_cache_usage

    kwargs = dict(
        provider="anthropic",
        model="claude-opus-5",
        session_id="tele-session",
        agent_id="agent-alpha",
        mode="code",
        markers_emitted=3,
        cache_written_tokens=0,
        cache_read_tokens=41_000,
        uncached_input_tokens=120,
        source_fields=(
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
            "input_tokens",
        ),
    )
    kwargs.update(overrides)
    return record_cache_usage(**kwargs)


# ===========================================================================
# TASK D -- the provider-generic event
# ===========================================================================

def test_a_provider_generic_cache_event_exists_beside_the_token_events():
    """Spec Sec 3 P-3: explicit markers are the Anthropic-shaped EXCEPTION, but
    the usage receipt is universal -- OpenAI, DeepSeek and Gemini all report
    cache usage under their own field names.  A provider-specific event would
    force a second event type per provider; a generic one makes a future
    provider exactly one mapping entry (P-4b)."""
    from server.engine_rebuild.stream_events import CacheTokensUsed, StreamEvent

    event = CacheTokensUsed(
        cache_written_tokens=1,
        cache_read_tokens=2,
        uncached_input_tokens=3,
        source_fields=("a", "b", "c"),
    )
    assert event.cache_written_tokens == 1
    assert event.cache_read_tokens == 2
    assert event.uncached_input_tokens == 3
    assert CacheTokensUsed in StreamEvent.__args__, (
        "CacheTokensUsed is not in the StreamEvent union -- consumers that "
        "exhaustively match on the union will not see it"
    )


def test_the_event_names_the_source_fields_it_was_mapped_from():
    """Spec Sec 4 requires ``source_fields`` on the record.  It is what makes a
    provider mapping AUDITABLE under the SS14 chain: a reviewer can see which
    wire field produced which normalized number without reading the bridge."""
    from server.engine_rebuild.stream_events import CacheTokensUsed

    event = CacheTokensUsed(
        cache_written_tokens=0, cache_read_tokens=0, uncached_input_tokens=0,
        source_fields=("cache_creation_input_tokens", "cache_read_input_tokens"),
    )
    assert "cache_read_input_tokens" in event.source_fields


class _Usage:
    def __init__(self, **kw):
        for key, value in kw.items():
            setattr(self, key, value)


def _message_start(usage):
    class _Msg:
        pass

    msg = _Msg()
    msg.usage = usage
    event = _Msg()
    event.type = "message_start"
    event.message = msg
    return event


def test_anthropic_emits_the_cache_event_from_the_message_start_usage_read():
    """The same event that already yields InputTokensUsed (audit SecA-6: the
    fields live in ``message_start.message.usage`` for streaming)."""
    from server.engine_rebuild.anthropic_stream import _process_event
    from server.engine_rebuild.stream_events import CacheTokensUsed

    events = _process_event(
        _message_start(_Usage(
            input_tokens=120,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=41_000,
        )),
        {}, {}, {},
    )

    cache_events = [e for e in events if isinstance(e, CacheTokensUsed)]
    assert len(cache_events) == 1, (
        f"expected exactly one CacheTokensUsed from message_start; got "
        f"{len(cache_events)}"
    )
    assert cache_events[0].cache_read_tokens == 41_000
    assert cache_events[0].cache_written_tokens == 0
    assert cache_events[0].uncached_input_tokens == 120


def test_a_cold_write_turn_reports_creation_and_no_read():
    from server.engine_rebuild.anthropic_stream import _process_event
    from server.engine_rebuild.stream_events import CacheTokensUsed

    events = _process_event(
        _message_start(_Usage(
            input_tokens=200,
            cache_creation_input_tokens=41_000,
            cache_read_input_tokens=0,
        )),
        {}, {}, {},
    )
    event = next(e for e in events if isinstance(e, CacheTokensUsed))
    assert (event.cache_written_tokens, event.cache_read_tokens) == (41_000, 0)


def test_no_cache_event_when_the_provider_reports_no_cache_fields():
    """An honest capability gap.  A provider or model that reports no cache
    fields gets NO event -- fabricating zeros would be indistinguishable from a
    real 'declined to cache' reading and would poison the floor self-check."""
    from server.engine_rebuild.anthropic_stream import _process_event
    from server.engine_rebuild.stream_events import CacheTokensUsed

    events = _process_event(_message_start(_Usage(input_tokens=200)), {}, {}, {})
    assert not [e for e in events if isinstance(e, CacheTokensUsed)]


def test_the_input_tokens_ban_is_stated_in_the_code_that_could_violate_it():
    """RIDER (BAN).  ``input_tokens`` counts only tokens AFTER the last
    breakpoint hit, so it EXCLUDES cache reads by definition -- and a sub-floor
    (declined) request has a perfectly normal ``input_tokens``.  Inferring a hit
    from a drop in it is therefore wrong in BOTH directions.

    This is a Tier-B static tripwire on purpose: the ban is a rule about code
    that must never be written, so there is no behavior to exercise.  It pins
    the warning next to the two modules where the violation would be natural.
    """
    from pathlib import Path

    for module in ("cache_telemetry.py", "anthropic_stream.py"):
        text = Path("server/engine_rebuild", module).read_text(encoding="utf-8")
        assert "input_tokens" in text and "NEVER" in text, (
            f"{module} no longer states the input_tokens inference ban"
        )


# ===========================================================================
# TASK D -- the normalized record and its context dimensions
# ===========================================================================

def test_the_record_carries_every_field_the_spec_names():
    record = _record()

    for field in (
        "provider", "model", "cache_written_tokens", "cache_read_tokens",
        "uncached_input_tokens", "source_fields",
    ):
        assert hasattr(record, field), f"record is missing {field}"
    for dimension in (
        "agent_id", "mode", "window_key",
        "followed_agent_switch", "followed_mode_switch",
    ):
        assert hasattr(record, dimension), f"record is missing {dimension}"


def test_the_window_key_is_populated_not_merely_present():
    """RIDER.  ``TurnContext.session_id`` is ``str | None``.  A None partition
    key silently degrades to 'unknown' and CANNOT be re-keyed after the fact --
    every measurement taken without it is retroactively uninterpretable."""
    record = _record(session_id="real-session-42")
    assert record.window_key == "real-session-42"
    assert record.window_key, "the window key is empty on a keyed turn"


def test_a_sessionless_turn_gets_an_explicit_sentinel_never_none():
    """The honest form of the same rider: where a path legitimately has no
    session, the record says so in a value that can be filtered and counted --
    not a None that reads as missing data."""
    from server.engine_rebuild.cache_telemetry import NO_SESSION_KEY

    record = _record(session_id=None)
    assert record.window_key is not None
    assert record.window_key == NO_SESSION_KEY
    assert isinstance(NO_SESSION_KEY, str) and NO_SESSION_KEY


def test_the_first_turn_of_a_session_is_not_reported_as_a_switch():
    """There is no previous turn to have switched FROM.  Reporting the first
    turn as a switch would inflate the switch rate that Sec 2 exists to
    measure."""
    record = _record(session_id="s1", agent_id="a", mode="code")
    assert record.followed_agent_switch is False
    assert record.followed_mode_switch is False


def test_an_agent_switch_is_detected_on_the_turn_that_follows_it():
    _record(session_id="s2", agent_id="alpha", mode="code")
    record = _record(session_id="s2", agent_id="beta", mode="code")

    assert record.followed_agent_switch is True
    assert record.followed_mode_switch is False, (
        "the mode did not change; conflating the two axes makes the hit-ratio "
        "split by switch type meaningless"
    )


def test_a_mode_switch_is_detected_on_the_turn_that_follows_it():
    _record(session_id="s3", agent_id="alpha", mode="code")
    record = _record(session_id="s3", agent_id="alpha", mode="plan")

    assert record.followed_mode_switch is True
    assert record.followed_agent_switch is False


def test_switch_detection_is_scoped_per_session():
    """Two sessions running different agents concurrently must not read as a
    continuous switch storm."""
    _record(session_id="sA", agent_id="alpha", mode="code")
    _record(session_id="sB", agent_id="beta", mode="code")
    record = _record(session_id="sA", agent_id="alpha", mode="code")

    assert record.followed_agent_switch is False, (
        "session sB's agent leaked into session sA's switch detection"
    )


def test_a_steady_turn_reports_no_switch():
    _record(session_id="s4", agent_id="alpha", mode="code")
    record = _record(session_id="s4", agent_id="alpha", mode="code")

    assert record.followed_agent_switch is False
    assert record.followed_mode_switch is False


# ===========================================================================
# TASK F -- the floor self-check  (spec Sec 3 P-2, ADR-022-shaped)
# ===========================================================================

def test_markers_emitted_with_no_creation_and_no_read_is_flagged_as_floor_suspect(
    caplog,
):
    """The signature the check exists for: the provider was ASKED to cache and
    reports having done neither.  Documented behaviour for a sub-floor request
    is 'processed without caching, and no error is returned' -- so this reading
    is the only signal that a model's real floor is above the one assumed."""
    with caplog.at_level(logging.WARNING):
        record = _record(
            model="claude-newmodel-1",
            markers_emitted=3,
            cache_written_tokens=0,
            cache_read_tokens=0,
        )

    assert record.floor_suspect is True
    assert "floor suspect" in caplog.text.lower(), (
        "the floor-suspect condition was not SURFACED -- spec Sec 3 P-2 requires "
        "a logged warning, never silent"
    )
    assert "claude-newmodel-1" in caplog.text, (
        "the warning does not name the model, so it cannot be acted on"
    )


def test_no_flag_when_no_markers_were_emitted(caplog):
    """No markers means nothing was ASKED of the cache; zeros are the correct
    and expected reading, not evidence of a floor problem."""
    with caplog.at_level(logging.WARNING):
        record = _record(
            markers_emitted=0, cache_written_tokens=0, cache_read_tokens=0,
        )

    assert record.floor_suspect is False
    assert "floor suspect" not in caplog.text.lower()


def test_no_flag_on_a_warm_read():
    assert _record(cache_written_tokens=0, cache_read_tokens=41_000).floor_suspect is False


def test_no_flag_on_a_cold_write():
    assert _record(cache_written_tokens=41_000, cache_read_tokens=0).floor_suspect is False


# ---------------------------------------------------------------------------
# ACCEPTANCE (k) -- THE BINDING NEGATIVE PROOF
# ---------------------------------------------------------------------------
# "A mode switch and an agent switch must NOT raise the floor-suspect flag."
#
# This is NOT a restatement of the implementation.  It kills a specific, very
# natural WRONG implementation: one that keys the flag on "markers emitted and
# nothing was READ".  An invalidation (mode switch, agent switch, deploy change)
# produces exactly that reading -- read == 0 -- on a completely healthy turn,
# because the provider re-caches the new prefix instead of reading the old one.
# The discriminator is that an invalidation is a WRITE (creation > 0) while a
# declined-to-cache request writes NOTHING.
#
# A warning that fires during healthy operation is one you train yourself to
# ignore, which is how the single signal carrying the whole future-proofing
# story gets lost.

def test_k_a_mode_switch_must_not_raise_the_floor_suspect_flag(caplog):
    """Acceptance (k), first half.  A mode switch changes the tool array, which
    invalidates tools + system + messages -- the provider re-writes the whole
    prefix.  ``creation > 0``, ``read == 0``: healthy, and NOT suspect."""
    _record(session_id="k1", mode="code")

    with caplog.at_level(logging.WARNING):
        record = _record(
            session_id="k1",
            mode="plan",
            markers_emitted=3,
            cache_written_tokens=52_000,
            cache_read_tokens=0,
        )

    assert record.followed_mode_switch is True, "the fixture did not switch mode"
    assert record.floor_suspect is False, (
        "a mode switch raised the floor-suspect flag -- the check is keyed on "
        "read == 0 instead of creation == 0, and will now fire on every "
        "healthy mode toggle"
    )
    assert "floor suspect" not in caplog.text.lower()


def test_k_an_agent_switch_must_not_raise_the_floor_suspect_flag(caplog):
    """Acceptance (k), second half.  An incoming agent's first turn is a full
    history write at the write premium (the Team Protocol renders the same
    conversation differently per agent).  A write is not a decline."""
    _record(session_id="k2", agent_id="alpha")

    with caplog.at_level(logging.WARNING):
        record = _record(
            session_id="k2",
            agent_id="beta",
            markers_emitted=3,
            cache_written_tokens=48_000,
            cache_read_tokens=0,
        )

    assert record.followed_agent_switch is True, (
        "the fixture did not switch agent"
    )
    assert record.floor_suspect is False, (
        "an agent switch raised the floor-suspect flag"
    )
    assert "floor suspect" not in caplog.text.lower()


def test_k_the_flag_still_fires_for_a_declined_turn_that_followed_a_switch():
    """The other side of (k), so the negative proof cannot be satisfied by
    simply suppressing the flag whenever a switch happened.

    A switch and a sub-floor decline are independent facts: a mode switch on a
    model whose real floor is above the assumed one produces markers, NO write
    and NO read -- and that turn must still be flagged.  Suppressing by
    switch-flag would hide exactly the case P-2 exists to catch.
    """
    _record(session_id="k3", mode="code")
    record = _record(
        session_id="k3",
        mode="plan",
        markers_emitted=3,
        cache_written_tokens=0,
        cache_read_tokens=0,
    )

    assert record.followed_mode_switch is True
    assert record.floor_suspect is True, (
        "the flag was suppressed because a switch occurred -- the switch flags "
        "must not gate the check; only creation and read may"
    )


# ---------------------------------------------------------------------------
# The read side C3 consumes
# ---------------------------------------------------------------------------

def test_records_are_retained_for_the_dashboard_read_side():
    """Sec 4: the cost dashboard becomes the read side in C3.  The records must
    survive the turn that produced them or C3 has nothing to read."""
    from server.engine_rebuild.cache_telemetry import recent_cache_records

    _record(session_id="ret", cache_read_tokens=10)
    _record(session_id="ret", cache_read_tokens=20)

    retained = recent_cache_records()
    assert [r.cache_read_tokens for r in retained[-2:]] == [10, 20]


def test_the_retention_buffer_is_bounded():
    """A relay process is long-lived; an unbounded telemetry list is a leak."""
    from server.engine_rebuild.cache_telemetry import (
        MAX_RETAINED_RECORDS,
        recent_cache_records,
    )

    for i in range(MAX_RETAINED_RECORDS + 25):
        _record(session_id="bound", cache_read_tokens=i)

    assert len(recent_cache_records()) == MAX_RETAINED_RECORDS


# ===========================================================================
# ACCEPTANCE (g) -- the record is emitted on a REAL turn, carrying the key
# ===========================================================================
# A record type nothing constructs is the same shipping failure as no record at
# all. These run the actual agent loop, so the wiring -- not just the schema --
# is what is asserted.

def _loop_config(*, session_id, agent_id="agent-alpha", mode="code"):
    from server.engine_rebuild.agent_loop import AgentLoopConfig
    from server.engine_rebuild.assembler import PromptCompilationConfig
    from server.engine_rebuild.model_router import ModelConfig, Provider
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.token_budget import TokenBudget
    from server.engine_rebuild.workload import WorkloadKind

    return AgentLoopConfig(
        compilation_config=PromptCompilationConfig(
            agent_name="alpha",
            agent_id=agent_id,
            provider="anthropic",
            model="claude-opus-5",
            project_root=".",
            relay_dir="relay",
            enabled_tools=("file_read",),
            session_context={"is_interactive": True},
            interaction_mode=mode,
        ),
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
        messages=({"role": "user", "content": "start"},),
        enabled_tools=(),
        token_budget=TokenBudget(target_tokens=1_000_000, current_output=0),
        session_id=session_id,
        max_turns=1,
    )


async def _run_turn(config, cache_event):
    """Run one loop turn whose bridge reports *cache_event*."""
    from unittest.mock import MagicMock, patch

    from server.engine_rebuild import agent_loop as al
    from server.engine_rebuild.stream_events import TurnComplete, TurnResult
    from server.engine_rebuild.workload import WorkloadKind

    async def _fake_stream_turn(ctx, stream_fn):
        if cache_event is not None:
            yield cache_event
        yield TurnComplete(result=TurnResult(
            response_text="ok", thinking_text="", tool_calls=(),
            input_tokens=1, output_tokens=1, stop_reason="end_turn",
            workload_kind=WorkloadKind.INTERACTIVE,
        ))

    seen = []
    with patch.object(al, "stream_turn", _fake_stream_turn):
        async for event in al.run_agent_loop(config, stream_fn=MagicMock()):
            seen.append(event)
    return seen


@pytest.mark.asyncio
async def test_g_a_real_turn_emits_a_record_carrying_the_window_key():
    """Acceptance (g).  The window key is the field that CANNOT be repaired
    later: collected data cannot be re-keyed, so a turn that records without it
    is a measurement that is retroactively uninterpretable."""
    from server.engine_rebuild.cache_telemetry import recent_cache_records
    from server.engine_rebuild.stream_events import CacheTokensUsed

    await _run_turn(
        _loop_config(session_id="live-window-7"),
        CacheTokensUsed(
            cache_written_tokens=0,
            cache_read_tokens=39_400,
            uncached_input_tokens=486,
            source_fields=("cache_creation_input_tokens",
                           "cache_read_input_tokens", "input_tokens"),
        ),
    )

    records = recent_cache_records()
    assert len(records) == 1, (
        f"expected exactly one record from one turn; got {len(records)}"
    )
    record = records[0]
    assert record.window_key == "live-window-7", (
        "the record did not carry the session/window key from the loop config"
    )
    assert record.agent_id == "agent-alpha"
    assert record.mode == "code"
    assert record.provider == "anthropic"
    assert record.model == "claude-opus-5"
    assert record.cache_read_tokens == 39_400
    assert record.uncached_input_tokens == 486
    assert "cache_read_input_tokens" in record.source_fields


@pytest.mark.asyncio
async def test_g_the_record_knows_how_many_markers_the_request_carried():
    """The floor self-check's precondition still comes from the REQUEST side --
    the provider never reports how many markers it was sent -- but the number
    is the BRIDGE's placed count, stamped on the cache event (C2-R).  The
    loop's old ``len(ctx.cache_breakpoints)`` was wrong in both directions:
    it over-counted every provider whose bridge places nothing (flagging
    healthy cold turns floor-suspect) and under-counted Anthropic's own
    bridge-side history markers (warm turns reported 2 while the wire
    carried 4).  The loop's whole job here is to pass the bridge's truth
    through untouched; a record that always claimed zero markers would still
    silently disable P-2, which is what the exact-equality below guards."""
    from server.engine_rebuild.cache_telemetry import recent_cache_records
    from server.engine_rebuild.stream_events import CacheTokensUsed

    await _run_turn(_loop_config(session_id="marker-count"), CacheTokensUsed(
        cache_written_tokens=41_000, cache_read_tokens=0,
        uncached_input_tokens=486, source_fields=("x",),
        markers_emitted=4,
    ))

    assert recent_cache_records()[0].markers_emitted == 4, (
        "the record does not carry the bridge's placed count; either the loop "
        "re-derived it from assembler metadata or dropped it -- both disable "
        "or misarm the floor self-check"
    )


@pytest.mark.asyncio
async def test_no_record_is_invented_when_the_bridge_reports_no_cache_usage():
    """A turn on a provider that reports no cache fields must leave NO record.
    An invented all-zero record is indistinguishable from a real declined-cache
    reading and would fire the floor self-check on a provider that has no cache
    to decline."""
    from server.engine_rebuild.cache_telemetry import recent_cache_records

    await _run_turn(_loop_config(session_id="silent"), None)

    assert recent_cache_records() == (), (
        "a telemetry record was fabricated for a turn with no cache usage"
    )


@pytest.mark.asyncio
async def test_the_cache_event_is_consumed_by_the_loop_and_never_reaches_the_wire():
    """The cache event is TELEMETRY, not a wire event -- and forwarding it would
    break the live stream.

    ``agent_runner`` ends its pump with an unconditional ``yield event``, so
    every event escaping ``run_agent_loop`` is handed to ``format_sse_event``,
    which raises ``UnregisteredWireEvent`` for any type absent from the wire
    catalog (a deliberate design: it refuses to emit a phantom ``unknown``
    frame). ``CacheTokensUsed`` is intentionally NOT in that catalog -- this
    slice adds no frontend surface; the cost dashboard is C3's scope, and the
    catalog and serializer are outside this slice's territory.

    So the loop CONSUMES the event: it records the telemetry and stops there.
    The next test proves the recording still happened, so "consumed" cannot
    decay into "dropped".
    """
    from server.engine_rebuild.stream_events import CacheTokensUsed

    event = CacheTokensUsed(
        cache_written_tokens=1, cache_read_tokens=2, uncached_input_tokens=3,
        source_fields=("x",),
    )
    seen = await _run_turn(_loop_config(session_id="passthrough"), event)

    assert not any(isinstance(e, CacheTokensUsed) for e in seen), (
        "the cache event escaped run_agent_loop; agent_runner forwards it to "
        "format_sse_event, which raises UnregisteredWireEvent and kills the "
        "stream mid-turn"
    )


@pytest.mark.asyncio
async def test_consuming_the_event_did_not_also_drop_the_telemetry():
    """The discriminator for the test above.  Deleting the emission entirely
    would satisfy 'it never reaches the wire' while silently removing the whole
    point of Task D."""
    from server.engine_rebuild.cache_telemetry import recent_cache_records
    from server.engine_rebuild.stream_events import CacheTokensUsed

    await _run_turn(
        _loop_config(session_id="consumed"),
        CacheTokensUsed(
            cache_written_tokens=0, cache_read_tokens=777,
            uncached_input_tokens=3, source_fields=("x",),
        ),
    )

    assert [r.cache_read_tokens for r in recent_cache_records()] == [777], (
        "the event was swallowed without being recorded"
    )


@pytest.mark.asyncio
async def test_every_event_the_loop_yields_is_registered_on_the_wire():
    """The general invariant, so the next telemetry-shaped event cannot repeat
    this.  An event type reaching the pump without a catalog entry raises at
    emission time -- mid-stream, on a live turn, far from the code that added
    it."""
    from server.engine_rebuild.sse_event_catalog import (
        UnregisteredWireEvent,
        WireEventCatalog,
    )
    from server.engine_rebuild.stream_events import CacheTokensUsed

    seen = await _run_turn(
        _loop_config(session_id="wire-check"),
        CacheTokensUsed(
            cache_written_tokens=0, cache_read_tokens=1,
            uncached_input_tokens=2, source_fields=("x",),
        ),
    )
    assert seen, "the loop yielded nothing; the assertion is vacuous"

    for event in seen:
        try:
            WireEventCatalog.wire_name_for(type(event))
        except UnregisteredWireEvent:  # pragma: no cover - the failure path
            pytest.fail(
                f"{type(event).__name__} escaped run_agent_loop without a wire "
                f"catalog entry; format_sse_event will raise on a live turn"
            )
