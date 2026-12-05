"""C2 Task E -- the SS14 guard, INVERTED.

In C1 and C1-R a ``cache_control`` key anywhere in the tree was an automatic
fail: nothing attached markers yet, so any occurrence was a leak.  C2 attaches
them for real, so the guard cannot simply lapse -- it inverts:

    ``cache_control`` must appear in EXACTLY ONE provider path and NOWHERE ELSE.

ORACLE (ADR-022 -- current code is NEVER its own oracle):
  * ``docs/superpowers/audits/2026-07-25-anthropic-caching-audit.md`` SecF names
    "emitting a ``cache_control`` key on any non-Anthropic payload" in its own
    forbidden list for the SS14 capability row.
  * ``docs/superpowers/specs/2026-07-24-prompt-cache-partition-design.md`` Sec 3
    item 4 -- "Every other provider: ignores the field.  No ``cache_control`` key
    may appear in any non-Anthropic payload (SS14 tripwire)."
  * ``docs/superpowers/specs/2026-07-27-unified-caching-chain.md`` Sec 3 P-3 --
    "the assembler emits neutral ``cache_breakpoints`` metadata; each provider
    bridge decides what its wire does with it (Anthropic: ``cache_control``;
    everyone else today: nothing)."

WHY THIS IS THE SS14 BRIGHT LINE AND NOT HOUSEKEEPING.  A provider that
hard-errors on an unknown key is the LUCKY case -- the failure is loud and
immediate.  A provider that silently ignores unknown keys ships a payload that
is wrong and invisible: no error, no test redness, and a capability that
degrades only for that provider's users.  That asymmetry is why the assertion
runs per-path rather than once.

EVERY CONTEXT BELOW CARRIES BREAKPOINTS.  A context with an empty
``cache_breakpoints`` tuple would make "no marker leaked" true by construction
and prove nothing -- the tests would pass against a bridge that leaks markers on
every turn.  ``ctx()`` defaults to ``(0, 1)`` for exactly this reason.
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.model_router import Provider

from sprint_cache.test_c2_anthropic_attach import (
    build,
    ctx,
    deep_marker_count,
)
from sprint_cache.test_c2_anthropic_attach import (  # noqa: F401
    _fresh_anchor_state,
)


_SYSTEM = ("product static block", "session static block", "per turn block")
_MESSAGES = (
    {"role": "user", "content": "q1"},
    {"role": "assistant", "content": "a1"},
    {"role": "user", "content": "q2"},
)


def _leaky_context(provider: Provider, model_id: str):
    """A TurnContext that CARRIES breakpoints, aimed at *provider*."""
    return ctx(
        system_blocks=_SYSTEM,
        cache_breakpoints=(0, 1),
        messages=_MESSAGES,
        session_id="leak-probe",
        model_id=model_id,
        provider=provider,
    )


# ---------------------------------------------------------------------------
# The one path that MUST carry markers
# ---------------------------------------------------------------------------

def test_the_anthropic_payload_does_carry_markers_at_the_expected_indices():
    """The positive half of the inversion.

    Without it, every leak assertion below is satisfied by a bridge that
    attaches nothing anywhere -- "no marker leaked" would be true and the whole
    file would be measuring the absence of a feature rather than its
    confinement.
    """
    params = build(_leaky_context(Provider.ANTHROPIC, "claude-opus-5"))

    marked_system = [
        i for i, block in enumerate(params["system"]) if "cache_control" in block
    ]
    assert marked_system == [0, 1], (
        f"the Anthropic payload marked {marked_system}, expected [0, 1]"
    )
    assert deep_marker_count(params) >= 1


# ---------------------------------------------------------------------------
# Every other path: one assertion each, named
# ---------------------------------------------------------------------------

def test_openai_chat_completions_payload_carries_no_marker():
    from server.engine_rebuild.openai_stream import _build_payload

    payload = _build_payload(_leaky_context(Provider.OPENAI, "gpt-5.2"))
    assert deep_marker_count(payload) == 0, (
        "a cache_control key reached the OpenAI /v1/chat/completions body"
    )


def test_openai_responses_payload_carries_no_marker():
    from server.engine_rebuild.responses_stream import _build_responses_payload

    payload = _build_responses_payload(
        _leaky_context(Provider.OPENAI, "gpt-5.2"),
    )
    assert deep_marker_count(payload) == 0, (
        "a cache_control key reached the OpenAI Responses payload"
    )


def test_google_request_params_carry_no_marker():
    from server.engine_rebuild.google_stream import _build_request_params

    params = _build_request_params(
        _leaky_context(Provider.GOOGLE, "gemini-3-pro"),
    )
    assert deep_marker_count(params) == 0, (
        "a cache_control key reached the Google GenAI request params"
    )


def test_vertex_request_body_carries_no_marker():
    from server.engine_rebuild.vertex_stream import _build_request_body

    body = _build_request_body(_leaky_context(Provider.VERTEX, "gemini-3-pro"))
    assert deep_marker_count(body) == 0, (
        "a cache_control key reached the Vertex :streamGenerateContent body"
    )


def test_deepseek_payload_carries_no_marker():
    from server.engine_rebuild.deepseek_stream import _build_payload

    payload = _build_payload(
        _leaky_context(Provider.DEEPSEEK, "deepseek-reasoner"),
    )
    assert deep_marker_count(payload) == 0, (
        "a cache_control key reached the DeepSeek payload"
    )


def test_xai_payload_carries_no_marker():
    from server.engine_rebuild.xai_stream import _build_payload

    payload = _build_payload(_leaky_context(Provider.XAI, "grok-4.3"))
    assert deep_marker_count(payload) == 0, (
        "a cache_control key reached the xAI payload"
    )


def test_the_openai_compat_history_path_carries_no_marker():
    """The shared translator behind every OpenAI-compatible bridge (OpenAI,
    DeepSeek, xAI, and the keyless/local endpoints).  It is asserted directly as
    well as through its callers: one leak here would surface on four wires at
    once, and a future compat bridge would inherit it before anyone wrote a test
    for that bridge."""
    from server.engine_rebuild.openai_compat_history import translate_messages

    rows = translate_messages(_SYSTEM, _MESSAGES)
    assert deep_marker_count(rows) == 0, (
        "a cache_control key reached the shared OpenAI-compat history rows"
    )


# ---------------------------------------------------------------------------
# The guard on the guard
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "module_name, builder_name",
    [
        ("server.engine_rebuild.openai_stream", "_build_payload"),
        ("server.engine_rebuild.responses_stream", "_build_responses_payload"),
        ("server.engine_rebuild.google_stream", "_build_request_params"),
        ("server.engine_rebuild.vertex_stream", "_build_request_body"),
        ("server.engine_rebuild.deepseek_stream", "_build_payload"),
        ("server.engine_rebuild.xai_stream", "_build_payload"),
    ],
)
def test_each_non_anthropic_builder_actually_produced_a_payload(
    module_name: str, builder_name: str,
):
    """A builder that raised, or returned an empty dict, would satisfy every
    leak assertion above for the wrong reason.  This pins that each one really
    ran and really produced content, so a zero marker count means "clean"
    rather than "nothing was built"."""
    import importlib

    provider_by_module = {
        "server.engine_rebuild.openai_stream": (Provider.OPENAI, "gpt-5.2"),
        "server.engine_rebuild.responses_stream": (Provider.OPENAI, "gpt-5.2"),
        "server.engine_rebuild.google_stream": (Provider.GOOGLE, "gemini-3-pro"),
        "server.engine_rebuild.vertex_stream": (Provider.VERTEX, "gemini-3-pro"),
        "server.engine_rebuild.deepseek_stream": (
            Provider.DEEPSEEK, "deepseek-reasoner",
        ),
        "server.engine_rebuild.xai_stream": (Provider.XAI, "grok-4.3"),
    }
    provider, model_id = provider_by_module[module_name]
    builder = getattr(importlib.import_module(module_name), builder_name)

    payload = builder(_leaky_context(provider, model_id))

    assert isinstance(payload, dict) and payload, (
        f"{module_name}.{builder_name} returned no payload; its leak assertion "
        f"is vacuous"
    )


def test_the_deep_scan_can_actually_see_a_planted_marker():
    """Guard on the detector itself.  Every assertion in this file is a
    zero-count, so a detector that always returned 0 would make the entire file
    pass while markers leaked on every provider.  This plants one in each shape
    the scan must reach."""
    assert deep_marker_count({"system": [{"cache_control": {}}]}) == 1
    assert deep_marker_count({"contents": [{"parts": [{"cache_control": {}}]}]}) == 1
    assert deep_marker_count([{"a": [{"b": {"cache_control": {}}}]}]) == 1
    assert deep_marker_count({"messages": ({"cache_control": {}},)}) == 1
    assert deep_marker_count({"clean": [{"text": "no marker here"}]}) == 0
