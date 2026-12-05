"""C2-R -- ``markers_emitted`` is the count of markers the bridge actually
PLACED, not the assembler's neutral metadata.

THE DEFECT THIS SUITE PINS (found twice independently: the C3 worker's
finding 1 and the Spec review's finding 2 on the C2 seal).  ``agent_loop``
used to report ``markers_emitted=len(ctx.cache_breakpoints)`` -- the
assembler's provider-agnostic partition metadata, which every provider
receives and almost no provider acts on.  That number is wrong in BOTH
directions:

* OVER-COUNT, every non-Anthropic provider: the metadata exists, no bridge
  places a wire marker, and five of the six non-Anthropic surfaces document
  no cache-write field -- so a healthy cold Gemini/DeepSeek/xAI/OpenAI turn
  carries ``markers > 0, written == 0, read == 0``: exactly the P-2
  floor-suspect signature.  A warning that fires on healthy turns is a
  warning the operator learns to ignore, which un-arms the check.
* UNDER-COUNT, Anthropic: the count froze BEFORE the bridge resolved its
  history markers (BP3/BP4), so a warm turn reported 2 while the wire
  carried 4.

THE CONTRACT (adjudicated 2026-07-28): the BRIDGE reports what it actually
placed, stamped on the ``CacheTokensUsed`` receipt it forwards; the loop
passes that through untouched; a bridge that places nothing reports 0 by
construction (the field defaults to 0 and only placement code sets it).

TWO DERIVATIONS, ONE ASSERTION (the anti-tautology rule).  The bridge's
count is accumulated from its own placement DECISIONS; this suite's oracle
is an independent SCAN of the assembled wire params
(``count_cache_markers``).  The scan already runs on the live path as the
budget net INSIDE ``apply_cache_markers`` -- exactly where the fix lives --
so "just reuse the scan's result" is the single most tempting wrong
implementation.  A report derived from the scan would let a placement bug
and its own verification agree with each other; the independence tripwire
below fails that implementation by construction.
"""
from __future__ import annotations

import pytest


# ---------------------------------------------------------------------------
# Shared state hygiene
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _fresh_state():
    """Anchor store + telemetry buffer reset per test.  Both are
    process-global; leakage would let one test's warm anchor satisfy or
    defeat another's cold assertion depending on execution ORDER."""
    from server.engine_rebuild import anthropic_stream as bridge
    from server.engine_rebuild import cache_telemetry as ct

    bridge.reset_cache_anchor_state()
    ct.reset_cache_telemetry()
    yield
    bridge.reset_cache_anchor_state()
    ct.reset_cache_telemetry()


# ---------------------------------------------------------------------------
# Fixture builders (self-contained -- tests/ is not an importable package)
# ---------------------------------------------------------------------------

def _msg(role: str, text: str) -> dict:
    """A message in normalized (list-content) form so a marker can attach."""
    return {"role": role, "content": [{"type": "text", "text": text}]}


def _ctx(*, messages, session_id, breakpoints=(0, 1)):
    """A TurnContext that CARRIES breakpoints -- a context without them would
    make every 'placed' number 0 and the assertions vacuously agreeable."""
    from server.engine_rebuild.model_router import ModelConfig, Provider
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext
    from server.engine_rebuild.workload import WorkloadKind

    return TurnContext(
        messages=tuple(messages),
        system_blocks=("product static", "session static", "per turn"),
        enabled_tools=(),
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
        session_id=session_id,
        api_key="test-key",
        cache_breakpoints=tuple(breakpoints),
    )


def _wire_params(messages) -> dict:
    """Params shaped the way ``_build_request_params`` hands them to
    ``apply_cache_markers``: system blocks as dicts, messages normalized."""
    return {
        "system": [
            {"type": "text", "text": "product static"},
            {"type": "text", "text": "session static"},
            {"type": "text", "text": "per turn"},
        ],
        "messages": [dict(m) for m in messages],
    }


def _loop_config(*, session_id, provider="anthropic", model_id="claude-opus-5"):
    from server.engine_rebuild.agent_loop import AgentLoopConfig
    from server.engine_rebuild.assembler import PromptCompilationConfig
    from server.engine_rebuild.model_router import ModelConfig, Provider
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.token_budget import TokenBudget
    from server.engine_rebuild.workload import WorkloadKind

    return AgentLoopConfig(
        compilation_config=PromptCompilationConfig(
            agent_name="alpha",
            agent_id="agent-alpha",
            provider=provider,
            model=model_id,
            project_root=".",
            relay_dir="relay",
            enabled_tools=("file_read",),
            session_context={"is_interactive": True},
            interaction_mode="code",
        ),
        model_config=ModelConfig(
            model_id=model_id,
            provider=(
                Provider.ANTHROPIC if provider == "anthropic" else Provider.GOOGLE
            ),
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
    """One loop turn whose bridge reports *cache_event* (the C2 harness)."""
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


# ===========================================================================
# 1 -- The equality proof: placed count vs an independent scan of the wire
# ===========================================================================

def test_placed_count_equals_an_independent_scan_of_the_wire():
    """Two derivations, one assertion.  The return is accumulated from the
    placement decisions (input side); the oracle scans the params those
    decisions produced (output side).  A marker that is decided but never
    lands -- or lands twice -- makes them DISAGREE, so equality is evidence,
    not tautology."""
    from server.engine_rebuild.anthropic_cache_markers import (
        apply_cache_markers,
        count_cache_markers,
    )

    # Cold turn: 2 system markers + the history TAIL.  The tail is a
    # BRIDGE-side marker beyond the assembler metadata -- the fixture rule:
    # with no bridge-side marker, every assertion here would also pass for
    # the ctx-metadata mutant this suite exists to kill.
    cold = [_msg("user", "hello")]
    ctx1 = _ctx(messages=cold, session_id="c2r-eq")
    params1 = _wire_params(cold)
    placed1 = apply_cache_markers(ctx1, params1)

    assert placed1 == count_cache_markers(params1), (
        "the bridge's placed count disagrees with an independent scan of the "
        "params it just marked"
    )
    assert placed1 > len(ctx1.cache_breakpoints), (
        "no bridge-side marker in the fixture; the equality above would hold "
        "for the old ctx-metadata count too"
    )
    assert placed1 == 3  # 2 system breakpoints + the history tail

    # Warm turn, same session, grown history: the previous request's tail
    # joins as the anchor -> the full BP3+BP4 bridge-side shape.
    warm = [
        _msg("user", "hello"),
        _msg("assistant", "hi there"),
        _msg("user", "and now?"),
    ]
    ctx2 = _ctx(messages=warm, session_id="c2r-eq")
    params2 = _wire_params(warm)
    placed2 = apply_cache_markers(ctx2, params2)

    assert placed2 == count_cache_markers(params2)
    assert placed2 == 4, (
        "warm turn should carry 2 system + tail + anchor; the old metadata "
        "count under-reported exactly this shape (2 reported, 4 on the wire)"
    )


# ===========================================================================
# 2 -- The independence tripwire: the report must not derive from the scan
# ===========================================================================

def test_placed_count_survives_a_lobotomized_scan(monkeypatch):
    """The anti-tautology rule, made structural.  ``count_cache_markers``
    already runs INSIDE ``apply_cache_markers`` as the budget net -- the same
    function whose return value is the placed count -- so reusing the scan's
    result is the most tempting implementation, and it would make the
    equality test above compare a value to itself.

    With the scan patched to a wrong value: an implementation that derives
    its report from the scan reports the wrong value; one that accumulates
    its own placement decisions is unaffected."""
    from server.engine_rebuild import anthropic_cache_markers as markers

    real_scan = markers.count_cache_markers
    monkeypatch.setattr(markers, "count_cache_markers", lambda params: 0)

    msgs = [_msg("user", "hello")]
    params = _wire_params(msgs)
    placed = markers.apply_cache_markers(
        _ctx(messages=msgs, session_id="c2r-indep"), params,
    )

    assert placed == 3, (
        "the placed count moved when the scan was patched: it is being "
        "DERIVED from count_cache_markers instead of accumulated from the "
        "placement decisions -- the tautology the two-derivations rule forbids"
    )
    assert real_scan(params) == 3, (
        "the unpatched oracle disagrees with reality; the fixture is broken"
    )


# ===========================================================================
# 3 -- The bridge stamps its placed count onto the receipt it forwards
# ===========================================================================

@pytest.mark.asyncio
async def test_the_bridge_stamps_its_placed_count_onto_the_cache_receipt(
    monkeypatch,
):
    """Full-path proof through ``stream_anthropic``: the ``CacheTokensUsed``
    event out of the bridge carries the placed count for the params that
    actually went to the (faked) SDK -- asserted against an independent scan
    of those CAPTURED params, never against a hand-fed literal."""
    from types import SimpleNamespace

    import anthropic as anthropic_pkg

    from server.engine_rebuild.anthropic_cache_markers import count_cache_markers
    from server.engine_rebuild.anthropic_stream import stream_anthropic
    from server.engine_rebuild.stream_events import CacheTokensUsed

    captured: dict = {}
    sdk_events = [
        SimpleNamespace(
            type="message_start",
            message=SimpleNamespace(usage=SimpleNamespace(
                input_tokens=486,
                cache_creation_input_tokens=41_000,
                cache_read_input_tokens=0,
            )),
        ),
    ]

    class _FakeStreamCM:
        async def __aenter__(self):
            async def _gen():
                for e in sdk_events:
                    yield e
            return _gen()

        async def __aexit__(self, *exc):
            return False

    class _FakeClient:
        def __init__(self, **kwargs):
            self.messages = SimpleNamespace(stream=self._stream)

        def _stream(self, **params):
            captured["params"] = params
            return _FakeStreamCM()

    monkeypatch.setattr(anthropic_pkg, "AsyncAnthropic", _FakeClient)

    events = []
    async for ev in stream_anthropic(
        _ctx(messages=[_msg("user", "hello")], session_id="c2r-stamp"),
    ):
        events.append(ev)

    cache_events = [e for e in events if isinstance(e, CacheTokensUsed)]
    assert len(cache_events) == 1, (
        "the faked usage block produced no cache receipt; the stamp assertion "
        "below would be vacuous"
    )

    independent = count_cache_markers(captured["params"])
    assert independent > 2, (
        "the captured wire carries no bridge-side marker; agreement below "
        "would also hold for the ctx-metadata mutant"
    )
    assert cache_events[0].markers_emitted == independent, (
        "the receipt's markers_emitted disagrees with an independent scan of "
        "the params the bridge actually sent"
    )


# ===========================================================================
# 4 -- The loop passes the bridge's count through untouched
# ===========================================================================

@pytest.mark.asyncio
async def test_the_loop_reports_the_bridge_count_not_ctx_metadata():
    """The record must carry the number stamped by the bridge -- 7 here, a
    value no assembler partition can produce (the wire budget caps at 4), so
    agreement cannot be a coincidence of the fixture."""
    from server.engine_rebuild.cache_telemetry import recent_cache_records
    from server.engine_rebuild.stream_events import CacheTokensUsed

    await _run_turn(
        _loop_config(session_id="c2r-passthrough"),
        CacheTokensUsed(
            cache_written_tokens=41_000, cache_read_tokens=0,
            uncached_input_tokens=486, source_fields=("x",),
            markers_emitted=7,
        ),
    )

    assert recent_cache_records()[0].markers_emitted == 7, (
        "the loop re-derived markers_emitted instead of passing through the "
        "bridge's placed count"
    )


# ===========================================================================
# 5 -- THE reproduced defect, as a permanent tripwire (C3 finding 1 /
#      Spec finding 2): no markers placed => not floor-suspect
# ===========================================================================

@pytest.mark.asyncio
async def test_cold_turn_on_a_bridge_that_places_no_markers_is_not_floor_suspect():
    """A healthy cold turn on a provider whose bridge places no wire markers
    -- every non-Anthropic bridge -- must NOT trip the P-2 floor self-check.
    Five of six such surfaces document no cache-write field at all, so under
    the old ctx-metadata count this fired on MOST cold turns: a warning
    trained to be ignored.  No markers placed => a missing write receipt is
    not suspicious."""
    from server.engine_rebuild.cache_telemetry import recent_cache_records
    from server.engine_rebuild.stream_events import CacheTokensUsed

    await _run_turn(
        _loop_config(
            session_id="c2r-google-cold",
            provider="google",
            model_id="gemini-3.5-flash",
        ),
        CacheTokensUsed(
            cache_written_tokens=0, cache_read_tokens=0,
            uncached_input_tokens=5_000,
            source_fields=("cached_content_token_count", "total_token_count"),
        ),
    )

    record = recent_cache_records()[0]
    assert record.markers_emitted == 0, (
        "the loop re-derived the marker count from assembler metadata; every "
        "provider whose bridge places nothing inherits a phantom count"
    )
    assert record.floor_suspect is False, (
        "healthy cold turn flagged floor-suspect: the P-2 warning fires "
        "during normal operation and will be ignored when it matters"
    )
