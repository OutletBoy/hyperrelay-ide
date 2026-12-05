"""S2.5-b Slice 1a -- Responses capability gate + api_client routing.

Two concerns live here:

* ``model_web_search_capable`` (Task 1) -- the single per-model gate that
  (Slice 1a) ROUTES web-search-capable models to the OpenAI-compatible
  Responses API, and (Slice 1b) will additionally drive tool-offering
  (ADR-026 single-source-of-truth). Slice 1a wires xAI only; the CC-legacy
  ``gpt-5-search-api`` must NOT match (spec Sec 9), and OpenAI as a whole is
  Slice 2 -> False here.
* ``stream_api_call`` dispatch (Task 6) -- a capable xAI model routes to
  ``stream_responses``; a non-capable xAI model stays on the untouched
  ``stream_xai`` Chat-Completions path (the dominant-risk regression guard).

NOTE on the gate's scope: ``model_web_search_capable`` means "does native
web search VIA THE RESPONSES API". Anthropic and Google DO native web
search, but through their own native handlers -- never the Responses API --
so they return False here. The gate is Responses-API-specific by design.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

# B3.5-iii (ADR-029 tripwire evolution): the private ``_resolve_web_search`` /
# ``_resolve_web_search_max_uses`` resolvers were DELETED. Re-pointed to the
# surviving public surfaces, preserving each assertion's oracle values:
#   - ``_resolve_web_search`` (XAI/OPENAI) delegated to ``model_web_search_capable``
#     in the old code, so those assertions read that view directly (identical).
#   - ``_resolve_web_search_max_uses`` -> ``get_model_config(...).supports_web_search_max_uses``.
from server.engine_rebuild.model_router import (
    get_model_config,
    model_web_search_capable,
    Provider,
)
from server.engine_rebuild.agent_capabilities import model_supports_web_search
from server.engine_rebuild.stream_events import TextDelta


# ---------------------------------------------------------------------------
# Task 1 -- per-model Responses capability gate
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "model_id,expected",
    [
        ("grok-4", True),
        ("grok-4-1-fast-reasoning", True),
        ("grok-code", True),
        # modelsense-floor: an id with no row of its own runs at the floor,
        # which never offers search (the plan's "Astra review amendment")
        ("grok-code-fast", False),
        ("grok-3", False),
        ("grok-3-mini", False),
        ("grok-2", False),
    ],
)
def test_xai_grok4_family_is_capable(model_id, expected):
    assert model_web_search_capable(model_id, Provider.XAI) is expected


def test_gate_is_case_insensitive():
    assert model_web_search_capable("GROK-4", Provider.XAI) is True
    assert model_web_search_capable("Grok-Code", Provider.XAI) is True


def test_empty_model_id_is_not_capable():
    assert model_web_search_capable("", Provider.XAI) is False


def test_non_xai_is_not_capable_in_slice1a():
    # gpt-5.2 is Responses-capable since Slice 2 (its own row offers it).
    assert model_web_search_capable("gpt-5.2", Provider.OPENAI) is True
    # modelsense-floor: gpt-5.5 is capable through its OWN row (added from
    # the OpenAI page verified 2026-07-10), never gpt-5's row by prefix.
    assert model_web_search_capable("gpt-5.5", Provider.OPENAI) is True
    # newmodels N1: a newer release is assumed from gpt-5.5's row ...
    assert model_web_search_capable("gpt-5.9", Provider.OPENAI) is True
    # ... while an in-between release continues no line and runs at the floor
    # (the OpenAI route gives tools only), which never offers it
    assert model_web_search_capable("gpt-5.3", Provider.OPENAI) is False
    # The CC-legacy dedicated search model must NEVER route to /v1/responses
    # (spec Sec 9): routing a Chat-Completions search model there breaks it.
    assert model_web_search_capable("gpt-5-search-api", Provider.OPENAI) is False


def test_responses_gate_is_responses_api_specific_not_generic_search():
    # Anthropic + Google DO native web search, but NOT via the Responses API.
    # They must return False here so they are never routed to /v1/responses.
    assert model_web_search_capable("claude-sonnet-4-6", Provider.ANTHROPIC) is False
    assert model_web_search_capable("gemini-3-flash", Provider.GOOGLE) is False


# ---------------------------------------------------------------------------
# Task 6 -- api_client dispatch (capable xAI -> Responses; grok-3 -> CC)
# ---------------------------------------------------------------------------


def _make_xai_context(model_id: str):
    from server.engine_rebuild.model_router import ModelConfig
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext

    model_config = ModelConfig(
        model_id=model_id,
        provider=Provider.XAI,
        max_output_tokens=8192,
        supports_thinking=True,
        supports_vision=True,
        supports_effort=False,
        context_window=256_000,
    )
    return TurnContext(
        messages=({"role": "user", "content": "hi"},),
        system_blocks=("S",),
        enabled_tools=(),
        model_config=model_config,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
        effort_level=None,
        api_key="test-key",
    )


async def _sentinel_responses(context):
    yield TextDelta(text="ROUTED_TO_RESPONSES")


async def _sentinel_xai(context):
    yield TextDelta(text="ROUTED_TO_XAI")


@pytest.mark.asyncio
async def test_capable_xai_routes_to_responses():
    from server.engine_rebuild import api_client

    ctx = _make_xai_context("grok-4")
    with patch("server.engine_rebuild.responses_stream.stream_responses", _sentinel_responses), \
         patch("server.engine_rebuild.xai_stream.stream_xai", _sentinel_xai):
        texts = [e.text async for e in api_client.stream_api_call(ctx) if isinstance(e, TextDelta)]

    assert "ROUTED_TO_RESPONSES" in texts
    assert "ROUTED_TO_XAI" not in texts


@pytest.mark.asyncio
async def test_non_capable_xai_stays_on_chat_completions():
    """Regression guard (dominant risk): grok-3 MUST NOT migrate to Responses."""
    from server.engine_rebuild import api_client

    ctx = _make_xai_context("grok-3")
    with patch("server.engine_rebuild.responses_stream.stream_responses", _sentinel_responses), \
         patch("server.engine_rebuild.xai_stream.stream_xai", _sentinel_xai):
        texts = [e.text async for e in api_client.stream_api_call(ctx) if isinstance(e, TextDelta)]

    assert "ROUTED_TO_XAI" in texts
    assert "ROUTED_TO_RESPONSES" not in texts


@pytest.mark.asyncio
async def test_capable_xai_dispatched_through_retry_wrapper():
    """Retry parity (spec Sec 3.1): the Responses fn is invoked via _retry_on_transient."""
    from server.engine_rebuild import api_client

    seen: dict = {}
    orig = api_client._retry_on_transient

    async def _spy(fn, context, *args, **kwargs):
        seen["fn"] = fn
        async for event in orig(fn, context, *args, **kwargs):
            yield event

    ctx = _make_xai_context("grok-4")
    with patch("server.engine_rebuild.responses_stream.stream_responses", _sentinel_responses), \
         patch("server.engine_rebuild.api_client._retry_on_transient", _spy):
        _ = [e async for e in api_client.stream_api_call(ctx)]

    assert seen.get("fn") is _sentinel_responses


@pytest.mark.asyncio
async def test_non_capable_xai_dispatched_through_retry_wrapper():
    from server.engine_rebuild import api_client

    seen: dict = {}
    orig = api_client._retry_on_transient

    async def _spy(fn, context, *args, **kwargs):
        seen["fn"] = fn
        async for event in orig(fn, context, *args, **kwargs):
            yield event

    ctx = _make_xai_context("grok-3")
    with patch("server.engine_rebuild.xai_stream.stream_xai", _sentinel_xai), \
         patch("server.engine_rebuild.api_client._retry_on_transient", _spy):
        _ = [e async for e in api_client.stream_api_call(ctx)]

    assert seen.get("fn") is _sentinel_xai


# ---------------------------------------------------------------------------
# Task 1b -- xAI offering flip (S2.5-b Slice 1b-core)
#
# The OFFERING gate fed model_supports_web_search (the strip site). The ROUTING
# gate is model_web_search_capable (Responses-API-specific). ADR-026 SSoT: the
# xAI offering read the SAME per-model resolution as routing -- in the old code
# the xAI branch of _resolve_web_search delegated to model_web_search_capable.
# B3.5-iii deleted _resolve_web_search + the _XAI_RESPONSES_SEARCH_PREFIXES
# tuple; this assertion now reads that surviving routing view directly (the
# values are identical for the XAI branch, which was a pure delegation).
# ---------------------------------------------------------------------------


# Routing-view flip proof (parametrized)
@pytest.mark.parametrize("model_id,expected", [
    ("grok-4", True),
    ("grok-4-1-fast-reasoning", True),
    ("grok-code", True),
    ("grok-code-fast", False),      # modelsense-floor: no row of its own
    ("grok-3", False),
    ("grok-3-mini", False),
])
def test_xai_search_offering_follows_responses_capability(model_id, expected):
    """xAI offering == the Responses routing view (old _resolve_web_search
    delegated to model_web_search_capable; B3.5-iii re-point)."""
    assert model_web_search_capable(model_id, Provider.XAI) is expected


# TRIPWIRE 1 -- offering-LEVEL cross-provider regression (the real landmine).
# These assert at model_supports_web_search (the OFFERING STRIP SITE), NOT at
# the resolver. Anthropic + Google must remain offered after the xAI flip.
def test_anthropic_and_google_still_offered_after_xai_flip():
    assert model_supports_web_search("claude-opus-4-8", {"provider": "anthropic"}) is True
    assert model_supports_web_search("gemini-3-pro",    {"provider": "google"})    is True


def test_grok4_offering_flips_end_to_end():
    """Capable grok-4 is offered web_search at the OFFERING STRIP SITE."""
    assert model_supports_web_search("grok-4", {"provider": "xai"}) is True


# TRIPWIRE 2 -- max_uses stays False for xAI (no per-request cap on Responses
# search; a stepper would be a fake control -- spec §1). Anthropic unchanged.
def test_xai_max_uses_stays_false_after_search_flip():
    # B3.5-iii: _resolve_web_search_max_uses deleted -> read the surviving view.
    assert get_model_config("grok-4").supports_web_search_max_uses is False
    assert get_model_config("claude-opus-4-8").supports_web_search_max_uses is True


# ---------------------------------------------------------------------------
# Slice 2 -- OpenAI Responses search gate + offering + routing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("model_id,expected", [
    ("gpt-5", True),
    ("gpt-5.1", True),
    ("gpt-5.2", True),
    ("gpt-4.1", True),
    ("gpt-5-search-api", False),   # CC-legacy dedicated search model (spec sec.9)
    ("gpt-4", False),
    ("gpt-4o", False),             # not Responses-search models
])
def test_openai_responses_search_gate(model_id, expected):
    assert model_web_search_capable(model_id, Provider.OPENAI) is expected


def test_openai_offering_follows_responses_capability():
    # offering (sec.3.2) reads the SAME per-model resolution as routing (ADR-026
    # SSoT). B3.5-iii: the old _resolve_web_search OPENAI branch delegated to
    # model_web_search_capable, so read that surviving view directly (identical).
    assert model_web_search_capable("gpt-5.1", Provider.OPENAI) is True
    assert model_web_search_capable("gpt-5-search-api", Provider.OPENAI) is False
    assert model_web_search_capable("gpt-4o", Provider.OPENAI) is False


def test_openai_gate_flips_offering_end_to_end():
    assert model_supports_web_search("gpt-5.1", {"provider": "openai"}) is True
    assert model_supports_web_search("gpt-5-search-api", {"provider": "openai"}) is False


# Cross-provider regression: xAI + Anthropic/Google offering UNCHANGED by the OpenAI flip
def test_xai_and_native_handlers_still_offered_after_openai_flip():
    assert model_web_search_capable("grok-4", Provider.XAI) is True
    assert model_supports_web_search("claude-opus-4-8", {"provider": "anthropic"}) is True
    assert model_supports_web_search("gemini-3-pro", {"provider": "google"}) is True
