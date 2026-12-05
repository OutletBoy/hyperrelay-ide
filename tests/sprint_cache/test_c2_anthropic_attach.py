"""C2 -- Anthropic cache_control attach: system markers, the two history
breakpoints, the <=4 structural invariant, and the SS14 leak inversion.

ORACLE (ADR-022 -- current code is NEVER its own oracle).  Every assertion below
derives from a document that predates the implementation:

  * ``docs/superpowers/specs/2026-07-24-prompt-cache-partition-design.md`` rev 3
      Sec 2.3 the RATIFIED allocation table (BP1 product-static tail, BP2
        session-static tail, BP3 trailing anchor, BP4 moving tail) and the
        "explicit markers <= 4, enforced at BUILD time, never a wire 400";
      Sec 2.4 the two-breakpoint history pattern and WHY the anchor exists
        (the 20-block read lookback);
      Sec 2.5 the 5m TTL ruling;
      Sec 3.3 NO marker on the tools array (a system marker's prefix already
        includes tools).
  * ``docs/superpowers/audits/2026-07-25-anthropic-caching-audit.md``
      SecA-1 four breakpoints per request counted TOGETHER across
        tools + system + messages;
      SecA-2 prefix order tools -> system -> messages;
      SecB-1 the 20-block lookback and its documented remedy ("Add a second
        explicit breakpoint").
  * ``docs/superpowers/specs/2026-07-27-unified-caching-chain.md``
      Sec 3 P-3 (ordering is the universal layer; explicit markers are the
        Anthropic-shaped exception -- so NO other provider may carry one).
  * The C0 audit's own forbidden list: "emitting a ``cache_control`` key on any
    non-Anthropic payload".

THE SS14 GUARD INVERTS HERE.  In C1/C1-R a ``cache_control`` key anywhere was an
automatic fail.  From C2 the rule is: it must appear in EXACTLY ONE provider
path and NOWHERE ELSE.  A provider that hard-errors on an unknown key is the
LUCKY case; one that silently ignores it ships broken and invisible.
"""
from __future__ import annotations

import json
from typing import Any

import pytest

from server.engine_rebuild.model_router import ModelConfig, Provider
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext
from server.engine_rebuild.workload import WorkloadKind


# ---------------------------------------------------------------------------
# Shape-agnostic leak detector
# ---------------------------------------------------------------------------
# ``api_headers.has_cache_breakpoints`` is the project's named detector, but it
# walks the ANTHROPIC payload shape specifically (`system` / `tools` /
# `messages[*].content[*]`).  Google and Vertex build a different envelope
# (`contents` / `systemInstruction`), so that helper is structurally BLIND to a
# leak there and would return False for a genuinely leaking payload -- a
# vacuous pass, which is the one thing a tripwire may never be.
#
# So the leak assertions use a recursive scan that cannot be evaded by shape,
# and ``test_the_named_detector_agrees_with_the_deep_scan`` pins the two
# together on the Anthropic shape so the project keeps ONE meaning of "carries
# a marker" while the tripwire keeps real teeth on every shape.

_MARKER_KEY = "cache_control"


def deep_marker_count(node: Any) -> int:
    """Count every ``cache_control`` key anywhere in a nested payload."""
    if isinstance(node, dict):
        return sum(
            (1 if key == _MARKER_KEY else 0) + deep_marker_count(value)
            for key, value in node.items()
        )
    if isinstance(node, (list, tuple)):
        return sum(deep_marker_count(item) for item in node)
    return 0


def _wire_bytes(messages) -> bytes:
    """The canonical key-sorted encoding a prefix cache would key on.

    Mirrors ``test_c1r_history_byte_stability._wire_bytes`` deliberately: the
    two files assert the same byte-stability property at different layers, and
    a divergent encoding would let one pass while the other fails.
    """
    return b"".join(
        json.dumps(m, sort_keys=True, ensure_ascii=False).encode("utf-8") + b"\x1e"
        for m in messages
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _model(model_id: str = "claude-opus-5", provider: Provider = Provider.ANTHROPIC):
    return ModelConfig(
        model_id=model_id,
        provider=provider,
        max_output_tokens=4096,
        supports_thinking=True,
        supports_vision=True,
        supports_effort=True,
        context_window=200_000,
    )


def ctx(
    *,
    system_blocks: tuple[str, ...] = ("product static", "session static", "per turn"),
    cache_breakpoints: tuple[int, ...] = (0, 1),
    messages: tuple[dict, ...] = (),
    session_id: str | None = "c2-session",
    model_id: str = "claude-opus-5",
    provider: Provider = Provider.ANTHROPIC,
    enabled_tools: tuple[dict, ...] = (),
) -> TurnContext:
    """A TurnContext that CARRIES breakpoints.

    Every leak assertion depends on this: a context with no breakpoints would
    make "no marker leaked" true by construction and prove nothing.
    """
    if not messages:
        messages = ({"role": "user", "content": "hello"},)
    return TurnContext(
        messages=messages,
        system_blocks=system_blocks,
        enabled_tools=enabled_tools,
        model_config=_model(model_id, provider),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
        effort_level=None,
        workload_kind=WorkloadKind.INTERACTIVE,
        session_id=session_id,
        api_key="test-key",
        cache_breakpoints=cache_breakpoints,
    )


@pytest.fixture(autouse=True)
def _fresh_anchor_state():
    """Every test starts from a clean per-session anchor store.

    Without this the anchor carried by a prior test would satisfy or defeat the
    next one, and the pass/fail signal would depend on test ORDER.
    """
    from server.engine_rebuild import anthropic_stream as bridge

    bridge.reset_cache_anchor_state()
    yield
    bridge.reset_cache_anchor_state()


def build(context: TurnContext) -> dict[str, Any]:
    from server.engine_rebuild.anthropic_stream import _build_request_params

    return _build_request_params(context)


# ===========================================================================
# TASK A -- the metadata reaches the bridge
# ===========================================================================

def test_turn_context_carries_cache_breakpoints_and_defaults_to_empty():
    """Task A.  The field is DEFAULTED so every existing constructor keeps
    working -- the api_key / base_url precedent.  A required field here would
    break every call site in the tree at once."""
    from dataclasses import fields

    names = {f.name for f in fields(TurnContext)}
    assert "cache_breakpoints" in names, (
        "TurnContext has no cache_breakpoints field -- the assembler's "
        "partition metadata cannot reach the wire seam"
    )

    bare = TurnContext(
        messages=(),
        system_blocks=(),
        enabled_tools=(),
        model_config=_model(),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
    )
    assert bare.cache_breakpoints == (), (
        "cache_breakpoints is not defaulted; pre-C2 constructors break"
    )


@pytest.mark.asyncio
async def test_agent_loop_threads_the_payloads_breakpoints_onto_the_context():
    """Task A, the half that actually matters.  A field nobody populates is
    worse than no field: it reads as wired and caches nothing.

    This asserts the LOOP hands the assembler's own indices to the bridge --
    not that the field merely exists.
    """
    from unittest.mock import MagicMock, patch

    from server.engine_rebuild import agent_loop as al
    from server.engine_rebuild.assembler import PromptCompilationConfig, assemble
    from server.engine_rebuild.stream_events import TurnComplete, TurnResult
    from server.engine_rebuild.token_budget import TokenBudget

    compilation = PromptCompilationConfig(
        agent_name="alpha",
        agent_id="agent-alpha",
        provider="anthropic",
        model="claude-opus-5",
        project_root=".",
        relay_dir="relay",
        enabled_tools=("file_read",),
        session_context={"is_interactive": True, "skills_available": True},
    )
    config = al.AgentLoopConfig(
        compilation_config=compilation,
        model_config=_model(),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
        effort_level=None,
        workload_kind=WorkloadKind.INTERACTIVE,
        messages=({"role": "user", "content": "start"},),
        enabled_tools=(),
        token_budget=TokenBudget(target_tokens=1_000_000, current_output=0),
        session_id="thread-session",
        max_turns=1,
    )

    seen: list[TurnContext] = []

    async def _fake_stream_turn(c, stream_fn):
        seen.append(c)
        yield TurnComplete(result=TurnResult(
            response_text="ok", thinking_text="", tool_calls=(),
            input_tokens=1, output_tokens=1, stop_reason="end_turn",
            workload_kind=WorkloadKind.INTERACTIVE,
        ))

    with patch.object(al, "stream_turn", _fake_stream_turn):
        async for _e in al.run_agent_loop(config, stream_fn=MagicMock()):
            pass

    expected = assemble(compilation).cache_breakpoints
    assert expected, "this config yields no breakpoints; the assertion is vacuous"
    assert seen and seen[0].cache_breakpoints == expected, (
        f"the loop did not thread the payload's breakpoints onto TurnContext: "
        f"context={seen[0].cache_breakpoints if seen else None} vs "
        f"payload={expected}"
    )


# ===========================================================================
# TASK B -- attach on the system blocks, Anthropic only
# ===========================================================================

def test_system_blocks_carry_a_marker_at_exactly_the_breakpoint_indices():
    """Spec Sec 2.3.  The indices come FROM the payload; the bridge does not
    recompute placement -- so this pins position, not policy."""
    params = build(ctx(
        system_blocks=("a", "b", "c", "d"), cache_breakpoints=(1, 2),
    ))

    marked = [
        i for i, block in enumerate(params["system"]) if _MARKER_KEY in block
    ]
    assert marked == [1, 2], (
        f"markers landed at {marked}, expected [1, 2] -- a marker on the wrong "
        f"block is a silent zero-hit, the exact failure this pins"
    )
    for i, block in enumerate(params["system"]):
        assert block["text"] == ("a", "b", "c", "d")[i], (
            "attaching a marker altered the block's text"
        )


def test_every_marker_is_ephemeral_with_the_ratified_5m_ttl():
    """Spec Sec 2.5, the ratified TTL ruling: C2 ships 5m on ALL markers and
    buys the miss-rate data before paying the 1h tier's 2x write premium."""
    params = build(ctx(system_blocks=("a", "b", "c"), cache_breakpoints=(0, 1)))

    markers = [b[_MARKER_KEY] for b in params["system"] if _MARKER_KEY in b]
    assert markers, "no marker emitted; nothing asserted"
    for marker in markers:
        assert marker == {"type": "ephemeral", "ttl": "5m"}, (
            f"marker is {marker!r}; spec Sec 2.5 ratified 5m ephemeral on every "
            f"marker for C2"
        )


def test_the_tools_array_never_carries_a_marker():
    """Spec Sec 3.3 + audit SecA-2.  Tools are FIRST on the wire and a system
    marker closes a prefix that already includes them, so a tools marker buys
    coverage we already have and burns one of only four slots."""
    tools = ({"name": "file_read", "description": "d", "input_schema": {}},)
    params = build(ctx(
        system_blocks=("a", "b"), cache_breakpoints=(0, 1), enabled_tools=tools,
    ))

    assert deep_marker_count(params.get("tools", [])) == 0, (
        "a marker landed on the tools array -- spec Sec 3.3 forbids it; it is "
        "redundant for coverage and costs a slot the history anchor needs"
    )


def test_no_top_level_automatic_cache_control_key():
    """Spec Sec 2.3, the RATIFIED rejection of automatic caching.  With all four
    slots spent explicitly a top-level ``cache_control`` returns 400 BY
    CONSTRUCTION -- so its absence is a correctness property, not a preference."""
    params = build(ctx(system_blocks=("a", "b"), cache_breakpoints=(0, 1)))
    assert _MARKER_KEY not in params, (
        "a top-level cache_control was emitted; with four explicit slots the "
        "provider returns 400 by construction (spec Sec 2.3, audit SecB-2)"
    )


def test_a_breakpoint_index_past_the_last_system_block_is_a_build_error():
    """Metadata that disagrees with the payload it indexes is a broken thread,
    and a marker silently dropped here caches NOTHING while reading as wired.
    It fails at the seam that can name the cause."""
    with pytest.raises(ValueError, match="cache breakpoint"):
        build(ctx(system_blocks=("a", "b"), cache_breakpoints=(0, 7)))


def test_more_than_four_markers_is_a_build_error_not_a_wire_400():
    """Spec Sec 2.3: the <=4 budget is counted TOGETHER across tools + system +
    messages (audit SecA-1) and is enforced BEFORE the params leave the
    function.  A 400 discovered on the wire surfaces as a broken turn far from
    the code that caused it."""
    with pytest.raises(ValueError, match="budget"):
        build(ctx(
            system_blocks=("a", "b", "c", "d", "e"),
            cache_breakpoints=(0, 1, 2, 3, 4),
        ))


def test_the_total_marker_count_never_exceeds_four_on_a_realistic_turn():
    """The invariant asserted on the assembled params rather than on the
    inputs -- system markers AND the history pair are counted together, which
    is the only counting the provider actually does."""
    messages = tuple(
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"}
        for i in range(12)
    )
    params = build(ctx(
        system_blocks=("a", "b", "c"), cache_breakpoints=(0, 1), messages=messages,
    ))
    assert deep_marker_count(params) <= 4, (
        f"{deep_marker_count(params)} markers on the wire; the provider allows "
        f"4 across tools + system + messages"
    )


def test_the_named_detector_agrees_with_the_deep_scan_on_the_anthropic_shape():
    """Keeps ONE project meaning of 'carries a marker'.

    The leak assertions below use the shape-agnostic deep scan because
    ``has_cache_breakpoints`` cannot see a Google-shaped envelope.  This pins
    the two together where both are applicable, so the deep scan is a strictly
    wider detector rather than a second, divergent definition.
    """
    from server.engine_rebuild.api_headers import has_cache_breakpoints

    marked = build(ctx(system_blocks=("a", "b"), cache_breakpoints=(0,)))
    assert has_cache_breakpoints(marked) is True
    assert deep_marker_count(marked) > 0

    unmarked = build(ctx(system_blocks=("a", "b"), cache_breakpoints=()))
    assert has_cache_breakpoints(unmarked) is False
    assert deep_marker_count(unmarked) == 0
