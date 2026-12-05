"""Epic-B fix slice -- OpenAI reasoning over the Rebuild Responses path.

Root cause (diagnosed + live-verified 2026-07-06): web-search-capable OpenAI
models (gpt-5.x / gpt-4.1) run their ENTIRE turn on the Responses path, but
``_build_responses_payload`` sent NO request-side ``reasoning`` field (it was
deferred at the "Slice 2" comment). With no reasoning request the API never
emits ``response.reasoning_summary_text.delta`` events, so the parser's
ThinkingDelta branch never fires -> no thought bubble.

These tripwires assert the REQUEST-SIDE contract of the fix (the parser is
already complete and is NOT touched):

  1. OpenAI + ENABLED  -> ``payload["reasoning"] == {"effort": <from budget>,
     "summary": "auto"}`` (summary=auto is load-bearing: without it the API
     never emits the reasoning-summary deltas the parser needs).
  2. OpenAI + DISABLED -> no ``reasoning`` key.
  3. xAI + ENABLED     -> no ``reasoning`` key (provider gate: grok-4/grok-code
     auto-reason server-side and must NEVER receive an OpenAI reasoning object;
     sending one would be a §14 cross-provider regression).
  4. Chat-Completions parity (regression tripwire, ADR-019): the request-side
     fix touches ONLY the Responses path -- ``openai_stream._build_payload``
     STILL emits ``reasoning_effort`` on the chat-completions path, bit-for-bit.

§14 shape verified 2026-07-07 against current official OpenAI docs:
platform.openai.com/docs/guides/reasoning (301 -> developers.openai.com/api/
docs/guides/reasoning). ``reasoning`` is a top-level request object with
``effort`` (low/medium/high accepted -- matches ``_effort_from_budget``) and
``summary`` ("auto" accepted); requesting a summary is what makes the Responses
API stream ``response.reasoning_summary_text.delta`` events.
"""

from __future__ import annotations


# ---------------------------------------------------------------------------
# Fixture -- mirrors tests/sprint12.7/test_responses_stream.py::_make_turn_context
# (do NOT invent a new context builder, per the plan) with an added reasoning
# knob so ENABLED/DISABLED can be exercised.
# ---------------------------------------------------------------------------


def _make_turn_context(
    *,
    model_id: str,
    provider: str | None = None,
    thinking_mode=None,
    budget: int | None = None,
    system: str = "S",
    user: str = "hi",
    api_key: str = "test-key",
):
    """Build a minimal TurnContext for the payload-builder reasoning tests.

    ``provider`` overrides the inferred provider (e.g. ``"openai"``);
    ``thinking_mode`` / ``budget`` drive the ThinkingSpec so a single test can
    request ENABLED-with-budget or DISABLED reasoning. When ``thinking_mode`` is
    omitted the spec defaults to DISABLED (the sprint12.7 fixture default).
    """
    from server.engine_rebuild.model_router import ModelConfig, Provider, detect_provider
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext

    _provider = Provider(provider) if provider is not None else detect_provider(model_id)
    _mode = thinking_mode if thinking_mode is not None else ThinkingMode.DISABLED
    model_config = ModelConfig(
        model_id=model_id,
        provider=_provider,
        max_output_tokens=16_384,
        supports_thinking=True,
        supports_vision=True,
        supports_effort=True,
        context_window=256_000,
    )
    return TurnContext(
        messages=({"role": "user", "content": user},),
        system_blocks=(system,) if system else (),
        enabled_tools=(),
        model_config=model_config,
        thinking_spec=ThinkingSpec(mode=_mode, budget_tokens=budget),
        effort_level=None,
        api_key=api_key,
    )


# ===========================================================================
# 1 -- OpenAI + ENABLED reasoning -> request-side reasoning object
# ===========================================================================


def test_openai_reasoning_included_when_enabled():
    """gpt-5.x + ENABLED -> reasoning object with effort from budget + summary:auto."""
    from server.engine_rebuild import responses_stream as rs
    from server.engine_rebuild.openai_stream import _effort_from_budget
    from server.engine_rebuild.thinking_config import ThinkingMode

    budget = 16_383
    ctx = _make_turn_context(
        model_id="gpt-5.1", provider="openai",
        thinking_mode=ThinkingMode.ENABLED, budget=budget,
    )
    payload = rs._build_responses_payload(ctx)

    assert "reasoning" in payload, "ENABLED OpenAI turn must carry a request-side reasoning object"
    assert payload["reasoning"] == {
        "effort": _effort_from_budget(budget),
        "summary": "auto",
    }
    # Concrete-value guard against a regression that hardcodes or drops the
    # budget->effort wiring (16_383 >= 12_000 -> "high").
    assert payload["reasoning"]["effort"] == "high"
    # summary:auto is the load-bearing trigger for reasoning_summary_text.delta.
    assert payload["reasoning"]["summary"] == "auto"


# ===========================================================================
# 2 -- OpenAI + DISABLED reasoning -> no reasoning object
# ===========================================================================


def test_openai_reasoning_absent_when_disabled():
    """A non-reasoning OpenAI turn (mode DISABLED) must NOT carry a reasoning object."""
    from server.engine_rebuild import responses_stream as rs
    from server.engine_rebuild.thinking_config import ThinkingMode

    ctx = _make_turn_context(
        model_id="gpt-5.1", provider="openai",
        thinking_mode=ThinkingMode.DISABLED, budget=None,
    )
    payload = rs._build_responses_payload(ctx)

    assert "reasoning" not in payload


# ===========================================================================
# 3 -- xAI never receives an OpenAI reasoning object (provider gate, §14)
# ===========================================================================


def test_xai_never_gets_openai_reasoning_object():
    """grok-4 auto-reasons server-side; even with ENABLED it must get NO reasoning
    object -- an OpenAI reasoning object on the xAI Responses request is a §14
    cross-provider regression."""
    from server.engine_rebuild import responses_stream as rs
    from server.engine_rebuild.thinking_config import ThinkingMode

    ctx = _make_turn_context(
        model_id="grok-4", provider="xai",
        thinking_mode=ThinkingMode.ENABLED, budget=16_383,
    )
    payload = rs._build_responses_payload(ctx)

    assert "reasoning" not in payload


# ===========================================================================
# 4 -- Chat-Completions parity unchanged (regression tripwire, ADR-019)
# ===========================================================================


def test_chat_completions_reasoning_parity_unchanged():
    """The Responses-path fix must NOT perturb the chat-completions path:
    ``openai_stream._build_payload`` for a gpt-5.x ENABLED turn STILL sets
    ``reasoning_effort`` (the frozen parity baseline)."""
    from server.engine_rebuild import openai_stream as os
    from server.engine_rebuild.openai_stream import _effort_from_budget
    from server.engine_rebuild.thinking_config import ThinkingMode

    budget = 16_383
    ctx = _make_turn_context(
        model_id="gpt-5.1", provider="openai",
        thinking_mode=ThinkingMode.ENABLED, budget=budget,
    )
    body = os._build_payload(ctx)

    # Chat-completions uses the flat ``reasoning_effort`` STRING (NOT a reasoning
    # object) -- this is the frozen contract the fix must leave untouched.
    assert body["reasoning_effort"] == _effort_from_budget(budget)
    assert "reasoning" not in body, "chat-completions path must never grow a reasoning OBJECT"
