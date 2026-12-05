"""responseseffort: the asked reasoning level reaches the OpenAI Responses wire.

Plan: docs/PLANS/loop-cost-and-ops/2026-09-24-effsprint-cut-the-loops-usage-in-half.md
section "responseseffort". Evidence: the azuresafe BLOCKED handback (branch
azuresafe, docs/superpowers/handbacks/2026-09-25-azuresafe-implement-handback.md)
-- the Responses payload builder wrote ``reasoning.effort`` only from the
budget-derived thinking setting and never read the request's effort level.

Accepted values are per model (OpenAI reasoning guide and model pages, read
2026-09-25: developers.openai.com/api/docs/guides/reasoning -- "Supported
values are model-dependent and can include none, minimal, low, medium, high,
xhigh, and max"; developers.openai.com/api/docs/models/gpt-5 -- minimal, low,
medium, high; /gpt-5.1 -- none, low, medium, high; /gpt-5.2 -- none, low,
medium, high, xhigh).

Every test drives the REAL parser and the REAL payload builder with a fake key.
No test makes a network call: the one end-to-end test replaces httpx's client.
"""
from __future__ import annotations

import dataclasses
import json
import logging
from pathlib import Path

import pytest

from server.engine_rebuild.agent_loop import _build_turn_context
from server.engine_rebuild.effort_system import (
    OPENAI_REASONING_EFFORTS,
    EffortLevel,
    nearest_openai_effort,
    resolve_effort_for_provider,
)
from server.engine_rebuild.model_router import Provider, get_model_config
from server.engine_rebuild.openai_stream import (
    _EFFORT_CEILING,
    _EFFORT_THRESHOLDS,
    _build_payload as _build_chat_payload,
    _effort_from_budget,
)
from server.engine_rebuild.responses_stream import (
    _build_responses_payload,
    reasoning_decision,
)

_AZURE_V1 = "https://example.invalid/openai/v1"
_DEPLOYMENT = "azure-reviewer-1"
_MANIFEST = (
    Path(__file__).resolve().parents[1]
    / "server" / "engine_rebuild" / "capabilities" / "manifest_data.json"
)
_TOOL = {
    "name": "read_file",
    "description": "Read a file.",
    "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in (
        "HYPERRELAY_EFFORT_LEVEL",
        "HYPERRELAY_DISABLE_THINKING",
        "HYPERRELAY_ALWAYS_ENABLE_EFFORT",
        "HYPERRELAY_MAX_THINKING_TOKENS",
    ):
        monkeypatch.delenv(var, raising=False)


def _parse(monkeypatch, record=None, **fields):
    """Real parse_stream_request; roster lookup replaced by *record*."""
    import server.routes.stream_request_parser as parser_mod

    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda data: record)
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m, *_a: False)
    body = {"message": "hi", "api_key": "sk-test-fake"}
    body.update(fields)
    return parser_mod.parse_stream_request(body)


def _context(monkeypatch, record=None, tools=(), **fields):
    config, api_key, err = _parse(monkeypatch, record=record, **fields)
    assert err is None, err
    bound = dataclasses.replace(config, api_key=api_key, enabled_tools=tuple(tools))
    return _build_turn_context(bound, system_blocks=())


def _payload(monkeypatch, record=None, tools=(), **fields):
    return _build_responses_payload(_context(monkeypatch, record, tools, **fields))


# ---------------------------------------------------------------------------
# The azuresafe RED, reproduced: asked level vs built payload
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("asked", ["low", "medium", "high"])
def test_named_gpt5_model_sends_the_asked_level(monkeypatch, asked):
    """Before the fix gpt-5.2 asked low/medium was sent 'high' (budget-derived)."""
    payload = _payload(monkeypatch, provider="openai", model="gpt-5.2", effort_level=asked)
    assert payload["reasoning"] == {"effort": asked, "summary": "auto"}


@pytest.mark.parametrize("asked", ["low", "medium", "high"])
def test_declared_azure_deployment_sends_the_asked_level(monkeypatch, asked):
    """Before the fix the deployment sent no reasoning field at all."""
    payload = _payload(
        monkeypatch, provider="openai", model=_DEPLOYMENT, base_url=_AZURE_V1,
        effort_level=asked,
        capability_overrides={"effort_tiers": ["low", "medium", "high"]},
    )
    assert payload["reasoning"] == {"effort": asked, "summary": "auto"}


def test_declaration_on_the_agent_record_is_read(monkeypatch):
    record = {
        "provider": "openai", "model": _DEPLOYMENT, "base_url": _AZURE_V1,
        "api_key": "sk-test-fake",
        "capability_overrides": {"effort_tiers": ["low", "medium", "high"]},
    }
    ctx = _context(monkeypatch, record=record, effort_level="medium")
    assert ctx.model_config.effort_tiers == ("low", "medium", "high")
    assert _build_responses_payload(ctx)["reasoning"]["effort"] == "medium"


# ---------------------------------------------------------------------------
# No level asked: today's behaviour kept
# ---------------------------------------------------------------------------

def test_no_level_asked_keeps_the_budget_derived_value(monkeypatch):
    ctx = _context(monkeypatch, provider="openai", model="gpt-5.2")
    assert ctx.effort_level is None
    expected = _effort_from_budget(ctx.thinking_spec.budget_tokens)
    assert _build_responses_payload(ctx)["reasoning"] == {"effort": expected, "summary": "auto"}
    decision = reasoning_decision(ctx)
    assert decision.asked is None and decision.note == ""


def test_no_level_asked_on_a_deployment_sends_nothing_and_says_nothing(monkeypatch):
    ctx = _context(monkeypatch, provider="openai", model=_DEPLOYMENT, base_url=_AZURE_V1)
    assert "reasoning" not in _build_responses_payload(ctx)
    assert reasoning_decision(ctx).note == ""


def test_non_reasoning_model_without_a_level_is_unchanged(monkeypatch):
    assert "reasoning" not in _payload(monkeypatch, provider="openai", model="gpt-4.1")


# ---------------------------------------------------------------------------
# Unknown deployment: the safe floor, and the run says so
# ---------------------------------------------------------------------------

def test_undeclared_deployment_gets_no_reasoning_field_and_a_note(monkeypatch, caplog):
    ctx = _context(
        monkeypatch, provider="openai", model=_DEPLOYMENT, base_url=_AZURE_V1,
        effort_level="low",
    )
    assert ctx.model_config.effort_tiers == ()
    with caplog.at_level(logging.WARNING):
        payload = _build_responses_payload(ctx)
    assert "reasoning" not in payload
    decision = reasoning_decision(ctx)
    assert decision.effort is None and decision.asked == "low"
    assert "was not sent" in decision.note and _DEPLOYMENT in decision.note
    assert any("was not sent" in r.getMessage() for r in caplog.records)


def test_non_reasoning_model_asked_a_level_sends_nothing(monkeypatch):
    ctx = _context(monkeypatch, provider="openai", model="gpt-4.1", effort_level="high")
    assert "reasoning" not in _build_responses_payload(ctx)
    assert "was not sent" in reasoning_decision(ctx).note


def test_declaration_is_ignored_on_the_public_endpoint(monkeypatch):
    """Without a custom endpoint the manifest is the authority: a declaration
    cannot widen a public model (gpt-4.1 stays without a reasoning field)."""
    ctx = _context(
        monkeypatch, provider="openai", model="gpt-4.1", effort_level="high",
        capability_overrides={"effort_tiers": ["low", "medium", "high"]},
    )
    assert ctx.model_config.effort_tiers == ()
    assert "reasoning" not in _build_responses_payload(ctx)


def test_record_declaration_for_a_different_model_is_ignored(monkeypatch):
    """The parser falls back to the ACTIVE agent when no agent_id is sent; a
    declaration written for another model must not leak onto this request."""
    record = {
        "provider": "openai", "model": "some-other-deployment",
        "capability_overrides": {"effort_tiers": ["low", "medium", "high"]},
    }
    ctx = _context(
        monkeypatch, record=record, provider="openai", model=_DEPLOYMENT,
        base_url=_AZURE_V1, effort_level="low",
    )
    assert ctx.model_config.effort_tiers == ()
    assert "reasoning" not in _build_responses_payload(ctx)


def test_request_declaration_wins_over_the_record(monkeypatch):
    record = {
        "provider": "openai", "model": _DEPLOYMENT,
        "capability_overrides": {"effort_tiers": ["high"]},
    }
    ctx = _context(
        monkeypatch, record=record, provider="openai", model=_DEPLOYMENT,
        base_url=_AZURE_V1, effort_level="low",
        capability_overrides={"effort_tiers": ["low"]},
    )
    assert ctx.model_config.effort_tiers == ("low",)


def test_malformed_request_declaration_is_refused(monkeypatch):
    config, _key, err = _parse(
        monkeypatch, provider="openai", model=_DEPLOYMENT, base_url=_AZURE_V1,
        capability_overrides={"effort_tiers": "low"},
    )
    assert config is None
    assert err["field"] == "capability_overrides"


def test_unknown_declared_values_are_dropped_not_sent(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING):
        ctx = _context(
            monkeypatch, provider="openai", model=_DEPLOYMENT, base_url=_AZURE_V1,
            effort_level="high",
            capability_overrides={"effort_tiers": ["hgh", "medium"]},
        )
    assert ctx.model_config.effort_tiers == ("medium",)
    assert any("hgh" in r.getMessage() for r in caplog.records)
    assert _build_responses_payload(ctx)["reasoning"]["effort"] == "medium"


def test_declaration_of_only_none_means_no_reasoning(monkeypatch):
    ctx = _context(
        monkeypatch, provider="openai", model=_DEPLOYMENT, base_url=_AZURE_V1,
        effort_level="low", capability_overrides={"effort_tiers": ["none"]},
    )
    assert "reasoning" not in _build_responses_payload(ctx)
    assert "was not sent" in reasoning_decision(ctx).note


def test_empty_declaration_means_no_reasoning(monkeypatch):
    ctx = _context(
        monkeypatch, provider="openai", model=_DEPLOYMENT, base_url=_AZURE_V1,
        effort_level="low", capability_overrides={"effort_tiers": []},
    )
    assert ctx.model_config.effort_tiers == ("none",)
    assert "reasoning" not in _build_responses_payload(ctx)
    assert "was not sent" in reasoning_decision(ctx).note


def test_no_declaration_leaves_the_resolved_config_untouched(monkeypatch):
    """recordprovider's pin: with no declaration the deployment's config is
    exactly the record-less floor with only the provider corrected."""
    config, _k, err = _parse(
        monkeypatch, provider="openai", model=_DEPLOYMENT, base_url=_AZURE_V1,
    )
    assert err is None
    assert config.model_config == dataclasses.replace(
        get_model_config(_DEPLOYMENT), provider=Provider.OPENAI,
    )


# ---------------------------------------------------------------------------
# A level the model does not accept: nearest accepted, recorded -- through the
# REAL parser (addendum F2: no dataclasses.replace of the asked level)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("model,asked,sent", [
    ("gpt-5", "minimal", "minimal"),
    ("gpt-5", "none", "minimal"),     # one step up: allowed, noted
    ("gpt-5", "xhigh", "high"),
    ("gpt-5", "max", "high"),
    ("gpt-5.1", "none", "none"),
    ("gpt-5.1", "minimal", "low"),    # one step up; an ask for reasoning never gets 'none'
    ("gpt-5.1", "xhigh", "high"),
    ("gpt-5.2", "xhigh", "xhigh"),
    ("gpt-5.2", "max", "xhigh"),
    ("gpt-5.2", "minimal", "low"),
])
def test_level_not_accepted_maps_to_nearest(monkeypatch, model, asked, sent):
    ctx = _context(monkeypatch, provider="openai", model=model, effort_level=asked)
    assert _build_responses_payload(ctx)["reasoning"]["effort"] == sent
    decision = reasoning_decision(ctx)
    assert decision.asked == asked and not decision.refused
    if sent == asked:
        assert decision.note == ""
    else:
        assert f"'{asked}'" in decision.note and f"'{sent}'" in decision.note


@pytest.mark.parametrize("asked,sent", [("low", "low"), ("minimal", "low"), ("max", "high")])
def test_undeclared_reasoning_model_uses_the_budget_path_levels(monkeypatch, asked, sent):
    """o3 has no per-model list on its page; the levels the budget path has
    always sent it (low / medium / high) are the set."""
    ctx = _context(monkeypatch, provider="openai", model="o3", effort_level=asked)
    assert ctx.model_config.effort_tiers == ()
    assert _build_responses_payload(ctx)["reasoning"]["effort"] == sent


def test_prefix_inherited_levels_are_not_used(monkeypatch):
    """gpt-5.3 matches the gpt-5 row by prefix only; gpt-5's list (which has
    'minimal') is a guess about another model and must not reach the wire.
    An in-between release continues no line (newmodels N1, which replaced
    modelsense-floor and now assumes gpt-5.9 from gpt-5.5, the newest row), so
    nothing is taken from a row: its levels are the OpenAI route's knob
    (reasonday-a, copied from gpt-5.5, which has no 'minimal')."""
    from server.engine_rebuild.capabilities import resolve
    from server.engine_rebuild.capabilities.profile import Layer
    p = resolve("gpt-5.3", {"provider": "openai", "model": "gpt-5.3"})
    assert p.provenance["effort_tiers"] is Layer.ROUTE
    assert get_model_config("gpt-5.3").effort_tiers == get_model_config("gpt-5.5").effort_tiers
    assert "minimal" not in get_model_config("gpt-5.3").effort_tiers
    ctx = _context(monkeypatch, provider="openai", model="gpt-5.3", effort_level="minimal")
    assert _build_responses_payload(ctx)["reasoning"]["effort"] != "minimal"


def test_gpt_5_5_sends_its_own_documented_levels(monkeypatch):
    """gpt-5.5 has its own row since modelsense-floor attempt 2 (vendor page
    read 2026-09-27): a level it lists is sent as asked; 'minimal', which it
    does not list, is never sent."""
    assert "minimal" not in get_model_config("gpt-5.5").effort_tiers
    ctx = _context(monkeypatch, provider="openai", model="gpt-5.5", effort_level="high")
    assert _build_responses_payload(ctx)["reasoning"]["effort"] == "high"
    ctx = _context(monkeypatch, provider="openai", model="gpt-5.5", effort_level="minimal")
    assert _build_responses_payload(ctx).get("reasoning", {}).get("effort") != "minimal"


@pytest.mark.parametrize("asked,accepted,expected", [
    ("minimal", ("none", "low"), "low"),
    ("medium", ("low", "high"), "high"),
    ("max", ("low",), "low"),
    ("low", ("none",), None),
    ("none", ("none", "low"), "none"),
    ("none", ("minimal", "low"), "minimal"),
    ("low", (), None),
    ("low", ("bogus",), None),
    ("bogus", ("low",), None),
])
def test_nearest_openai_effort(asked, accepted, expected):
    assert nearest_openai_effort(asked, accepted) == expected


# ---------------------------------------------------------------------------
# Addendum F1/F2: every asked word is decided from the profile, through the
# parser -- xhigh and minimal included, a typo recorded
# ---------------------------------------------------------------------------

def test_parser_xhigh_on_gpt_5_2_reaches_the_wire(monkeypatch):
    """RED at fb3cfe9ea: resolve_request_effort dropped xhigh (a Claude
    model-name list), so the budget value 'high' went out with no note."""
    ctx = _context(monkeypatch, provider="openai", model="gpt-5.2", effort_level="xhigh")
    assert _build_responses_payload(ctx)["reasoning"]["effort"] == "xhigh"
    assert reasoning_decision(ctx).asked == "xhigh"


def test_parser_xhigh_on_a_declared_deployment_reaches_the_wire(monkeypatch):
    ctx = _context(
        monkeypatch, provider="openai", model=_DEPLOYMENT, base_url=_AZURE_V1,
        effort_level="xhigh",
        capability_overrides={"effort_tiers": ["low", "medium", "high", "xhigh"]},
    )
    assert _build_responses_payload(ctx)["reasoning"]["effort"] == "xhigh"


def test_parser_minimal_on_gpt_5_reaches_the_wire(monkeypatch):
    """RED at fb3cfe9ea: EFFORT_LABELS has no 'minimal'; the ask vanished."""
    ctx = _context(monkeypatch, provider="openai", model="gpt-5", effort_level="minimal")
    assert _build_responses_payload(ctx)["reasoning"]["effort"] == "minimal"


def test_parser_typo_is_recorded_with_a_note_and_a_log_line(monkeypatch, caplog):
    """RED at fb3cfe9ea: a typo arrived as 'no level asked' -- no note."""
    ctx = _context(monkeypatch, provider="openai", model="gpt-5.2", effort_level="hgih")
    with caplog.at_level(logging.WARNING):
        payload = _build_responses_payload(ctx)
    decision = reasoning_decision(ctx)
    assert decision.asked == "hgih"
    assert "'hgih'" in decision.note and "not a reasoning level" in decision.note
    assert any("hgih" in r.getMessage() for r in caplog.records)
    # the run goes on exactly as if nothing were asked -- and says so
    expected = _effort_from_budget(ctx.thinking_spec.budget_tokens)
    assert payload["reasoning"]["effort"] == expected
    assert f"'{expected}'" in decision.note


@pytest.mark.parametrize("raw,asked", [
    ("  HIGH ", "high"), ("xhigh", "xhigh"), ("minimal", "minimal"),
    ("none", "none"), ("max", "max"), ("turbo", "turbo"), (5, "5"),
])
def test_every_request_body_word_is_recorded_as_asked(monkeypatch, raw, asked):
    ctx = _context(monkeypatch, provider="openai", model="gpt-5.2", effort_level=raw)
    decision = reasoning_decision(ctx)
    assert decision.asked == asked
    if decision.effort != asked:
        assert decision.note, (raw, decision)


def test_a_changed_or_dropped_level_always_has_a_note(monkeypatch):
    """The fail-closed contract azuresafe relies on: effort != asked => note."""
    cases = [
        dict(model="gpt-5.2", effort_level=w) for w in
        ("none", "minimal", "low", "medium", "high", "xhigh", "max", "hgih")
    ] + [
        dict(model="gpt-5", effort_level=w) for w in ("none", "xhigh", "max")
    ] + [
        dict(model=_DEPLOYMENT, base_url=_AZURE_V1, effort_level="low"),
        dict(model="gpt-4.1", effort_level="high"),
    ]
    for fields in cases:
        ctx = _context(monkeypatch, provider="openai", **fields)
        d = reasoning_decision(ctx)
        assert d.asked is not None
        assert d.effort == d.asked or d.note, fields


def test_claude_request_carries_no_responses_ask(monkeypatch):
    """Claude keeps its own path: the raw ask is recorded for OpenAI only and
    resolve_request_effort is unchanged (xhigh still gated for Claude)."""
    ctx = _context(
        monkeypatch, provider="anthropic", model="claude-sonnet-4-6", effort_level="xhigh",
    )
    assert ctx.model_config.effort_asked == ""
    assert ctx.effort_level is None
    assert reasoning_decision(ctx).effort is None


# ---------------------------------------------------------------------------
# Addendum F3: an explicit empty or ["none"] declaration is honoured
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("declared", [[], ["none"]])
def test_explicit_no_reasoning_declaration_wins_over_an_enabled_budget(monkeypatch, declared):
    """gpt-5.2 behind a custom endpoint has an ENABLED budget spec; the
    operator's 'this deployment takes no reasoning level' still wins."""
    ctx = _context(
        monkeypatch, provider="openai", model="gpt-5.2", base_url=_AZURE_V1,
        capability_overrides={"effort_tiers": declared},
    )
    assert ctx.thinking_spec.mode.value == "enabled"
    assert "reasoning" not in _build_responses_payload(ctx)
    assert reasoning_decision(ctx).note == ""


@pytest.mark.parametrize("declared", [[], ["none"]])
def test_explicit_no_reasoning_declaration_with_an_ask(monkeypatch, declared):
    ctx = _context(
        monkeypatch, provider="openai", model="o3", base_url=_AZURE_V1,
        effort_level="high", capability_overrides={"effort_tiers": declared},
    )
    assert "reasoning" not in _build_responses_payload(ctx)
    d = reasoning_decision(ctx)
    assert d.asked == "high" and "was not sent" in d.note and not d.refused


def test_no_ask_default_not_in_the_declared_list_is_snapped(monkeypatch):
    """A declaration binds the default too: gpt-5.2's budget default is not
    sent to a deployment that says it takes only medium."""
    ctx = _context(
        monkeypatch, provider="openai", model="gpt-5.2", base_url=_AZURE_V1,
        capability_overrides={"effort_tiers": ["medium"]},
    )
    legacy = _effort_from_budget(ctx.thinking_spec.budget_tokens)
    assert legacy == "high"
    assert _build_responses_payload(ctx)["reasoning"]["effort"] == "medium"
    assert "'high'" in reasoning_decision(ctx).note


def test_only_unknown_declared_words_are_nothing_declared(monkeypatch, caplog):
    with caplog.at_level(logging.WARNING):
        ctx = _context(
            monkeypatch, provider="openai", model=_DEPLOYMENT, base_url=_AZURE_V1,
            effort_level="low", capability_overrides={"effort_tiers": ["turbo"]},
        )
    assert ctx.model_config.effort_tiers == ()
    assert any("turbo" in r.getMessage() for r in caplog.records)
    assert "does not declare" in reasoning_decision(ctx).note


# ---------------------------------------------------------------------------
# Addendum F4: a hand-edited record never crashes the turn
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [5, "low", {"x": 1}, None, True])
def test_malformed_record_declaration_is_a_clear_refusal_not_a_crash(monkeypatch, bad):
    record = {
        "provider": "openai", "model": _DEPLOYMENT, "base_url": _AZURE_V1,
        "api_key": "sk-test-fake", "capability_overrides": {"effort_tiers": bad},
    }
    config, _key, err = _parse(monkeypatch, record=record, effort_level="low")
    assert config is None
    assert err["error"] == "invalid_field"
    assert err["field"] == "agent.capability_overrides.effort_tiers"
    assert "saved" in err["message"]


def test_non_dict_record_overrides_are_not_read_by_this_path():
    """Unit-level on purpose: the full parse of such a record already fails
    at base in agent_capabilities.model_supports_web_search (resolver
    ``dict(...)`` of the string) -- outside this slice, reported in the
    handback. This path itself neither crashes nor reads it."""
    from server.engine_rebuild.effort_system import apply_request_reasoning

    record = {"provider": "openai", "model": _DEPLOYMENT, "capability_overrides": "oops"}
    cfg = dataclasses.replace(get_model_config(_DEPLOYMENT), provider=Provider.OPENAI)
    out, err = apply_request_reasoning({"effort_level": "low"}, record, cfg, _AZURE_V1)
    assert err is None and out.effort_tiers == () and out.effort_asked == "low"


# ---------------------------------------------------------------------------
# Addendum F5: an upward snap of more than one step is refused for this run
# ---------------------------------------------------------------------------

def test_upward_snap_of_two_steps_refuses_the_run_before_any_call(monkeypatch):
    from server.engine_rebuild.stream_events import TurnError

    ctx = _context(
        monkeypatch, provider="openai", model=_DEPLOYMENT, base_url=_AZURE_V1,
        effort_level="low", capability_overrides={"effort_tiers": ["high"]},
    )
    d = reasoning_decision(ctx)
    assert d.refused and d.effort is None and d.asked == "low"
    assert "'low'" in d.note and "'high'" in d.note
    with pytest.raises(TurnError) as exc:
        _build_responses_payload(ctx)
    assert exc.value.code == "reasoning_level_refused" and not exc.value.retriable
    assert "'high'" in exc.value.message


def test_upward_snap_of_one_step_is_allowed_and_noted(monkeypatch):
    ctx = _context(
        monkeypatch, provider="openai", model=_DEPLOYMENT, base_url=_AZURE_V1,
        effort_level="medium", capability_overrides={"effort_tiers": ["high"]},
    )
    assert _build_responses_payload(ctx)["reasoning"]["effort"] == "high"
    d = reasoning_decision(ctx)
    assert not d.refused and "'medium'" in d.note and "'high'" in d.note


def test_downward_snap_of_many_steps_is_allowed(monkeypatch):
    """Cheaper than asked is never refused (max -> low is sent, noted)."""
    ctx = _context(
        monkeypatch, provider="openai", model=_DEPLOYMENT, base_url=_AZURE_V1,
        effort_level="max", capability_overrides={"effort_tiers": ["low"]},
    )
    assert _build_responses_payload(ctx)["reasoning"]["effort"] == "low"
    assert not reasoning_decision(ctx).refused


@pytest.mark.asyncio
async def test_refused_run_makes_no_call(monkeypatch):
    import server.engine_rebuild.responses_stream as responses_stream
    from server.engine_rebuild.stream_events import TurnError

    calls: list = []

    class _Client:
        def __init__(self, *a, **k):
            calls.append(1)

    monkeypatch.setattr(responses_stream.httpx, "AsyncClient", _Client)
    ctx = _context(
        monkeypatch, provider="openai", model=_DEPLOYMENT, base_url=_AZURE_V1,
        effort_level="low", capability_overrides={"effort_tiers": ["high"]},
    )
    with pytest.raises(TurnError):
        [e async for e in responses_stream.stream_responses(ctx)]
    assert calls == []


# ---------------------------------------------------------------------------
# Operator switches
# ---------------------------------------------------------------------------

def test_env_level_override_applies_on_this_path(monkeypatch):
    monkeypatch.setenv("HYPERRELAY_EFFORT_LEVEL", "low")
    ctx = _context(monkeypatch, provider="openai", model="gpt-5.2", effort_level="high")
    assert _build_responses_payload(ctx)["reasoning"]["effort"] == "low"
    d = reasoning_decision(ctx)
    assert d.asked == "high" and "HYPERRELAY_EFFORT_LEVEL" in d.note


def test_disable_thinking_switch_wins_over_an_asked_level(monkeypatch):
    monkeypatch.setenv("HYPERRELAY_DISABLE_THINKING", "1")
    ctx = _context(monkeypatch, provider="openai", model="gpt-5.2", effort_level="high")
    assert "reasoning" not in _build_responses_payload(ctx)
    assert "HYPERRELAY_DISABLE_THINKING" in reasoning_decision(ctx).note


# ---------------------------------------------------------------------------
# Reasoning plus function tools on the Responses route
# ---------------------------------------------------------------------------

def test_reasoning_and_function_tools_travel_together(monkeypatch):
    payload = _payload(
        monkeypatch, tools=(_TOOL,), provider="openai", model=_DEPLOYMENT,
        base_url=_AZURE_V1, effort_level="medium",
        capability_overrides={"effort_tiers": ["low", "medium", "high"]},
    )
    assert payload["reasoning"] == {"effort": "medium", "summary": "auto"}
    names = [t.get("name") for t in payload["tools"] if t.get("type") == "function"]
    assert names == ["read_file"]


@pytest.mark.asyncio
async def test_the_wire_carries_the_level_end_to_end(monkeypatch):
    """stream_responses POSTs the built payload; no network (client faked)."""
    import server.engine_rebuild.responses_stream as responses_stream

    posted: list[dict] = []

    class _Resp:
        status_code = 200

        async def aread(self):
            return b""

        async def aiter_lines(self):
            yield 'data: {"type": "response.completed", "response": {}}'

    class _CM:
        async def __aenter__(self):
            return _Resp()

        async def __aexit__(self, *a):
            return False

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, method, url, json=None, headers=None):
            posted.append({"url": url, "json": json})
            return _CM()

    monkeypatch.setattr(responses_stream.httpx, "AsyncClient", _Client)
    ctx = _context(
        monkeypatch, tools=(_TOOL,), provider="openai", model=_DEPLOYMENT,
        base_url=_AZURE_V1, effort_level="low",
        capability_overrides={"effort_tiers": ["low", "medium", "high"]},
    )
    [e async for e in responses_stream.stream_responses(ctx)]
    assert posted[0]["url"] == f"{_AZURE_V1}/responses"
    assert posted[0]["json"]["reasoning"]["effort"] == "low"


# ---------------------------------------------------------------------------
# Other paths unchanged
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("asked", ["low", "medium", "high"])
def test_chat_completions_path_unchanged(monkeypatch, asked):
    """openai_stream still resolves through resolve_effort_for_provider."""
    ctx = _context(monkeypatch, provider="openai", model="gpt-5.2", effort_level=asked)
    body = _build_chat_payload(ctx)
    expected = resolve_effort_for_provider(ctx.effort_level, ctx.model_config)
    assert body["reasoning_effort"] == expected["reasoning_effort"]


def test_chat_completions_path_ignores_a_deployment_declaration(monkeypatch):
    ctx = _context(
        monkeypatch, provider="openai", model=_DEPLOYMENT, base_url=_AZURE_V1,
        effort_level="low",
        capability_overrides={"effort_tiers": ["low", "medium", "high"]},
    )
    assert "reasoning_effort" not in _build_chat_payload(ctx)


def test_xai_on_the_responses_route_gets_no_openai_reasoning_object(monkeypatch):
    ctx = _context(monkeypatch, provider="xai", model="grok-4", effort_level="high")
    assert "reasoning" not in _build_responses_payload(ctx)


def test_xai_declaration_is_not_read_on_this_path(monkeypatch):
    ctx = _context(
        monkeypatch, provider="xai", model="grok-4", effort_level="high",
        base_url="https://example.invalid/v1",
        capability_overrides={"effort_tiers": ["low", "medium", "high"]},
    )
    assert "reasoning" not in _build_responses_payload(ctx)


def test_anthropic_config_is_unchanged_by_the_new_fields():
    """The new ModelConfig fields are trailing and defaulted; an Anthropic view
    still resolves (its effort path is output_config, not this one)."""
    cfg = get_model_config("claude-opus-5-5")
    assert cfg.provider is Provider.ANTHROPIC
    assert isinstance(cfg.effort_tiers, tuple) and cfg.effort_asked == ""


def test_reasoning_decision_stays_importable_from_the_bridge():
    """azuresafe's fail-closed check calls responses_stream.reasoning_decision."""
    import server.engine_rebuild.effort_system as es
    import server.engine_rebuild.responses_stream as rs

    assert rs.reasoning_decision is es.reasoning_decision


# ---------------------------------------------------------------------------
# Closed-set enforcers (ADR-072)
# ---------------------------------------------------------------------------

def test_every_effort_level_is_in_the_openai_vocabulary():
    assert {lv.value for lv in EffortLevel} <= set(OPENAI_REASONING_EFFORTS)


def test_every_manifest_openai_tier_is_in_the_vocabulary():
    entries = json.loads(_MANIFEST.read_text(encoding="utf-8"))["entries"]
    seen = 0
    for key, entry in entries.items():
        tiers = entry.get("axes", {}).get("effort_tiers")
        if tiers is None or key.startswith("claude"):
            continue
        seen += 1
        assert set(tiers) <= set(OPENAI_REASONING_EFFORTS), key
    assert seen >= 3


def test_manifest_rows_match_the_model_pages():
    assert get_model_config("gpt-5").effort_tiers == ("minimal", "low", "medium", "high")
    assert get_model_config("gpt-5.1").effort_tiers == ("none", "low", "medium", "high")
    assert get_model_config("gpt-5.2").effort_tiers == (
        "none", "low", "medium", "high", "xhigh",
    )


def test_budget_path_levels_are_in_the_vocabulary():
    levels = {lv for _, lv in _EFFORT_THRESHOLDS} | {_EFFORT_CEILING}
    assert levels <= set(OPENAI_REASONING_EFFORTS)
    from server.engine_rebuild.effort_system import budget_path_levels

    assert set(budget_path_levels()) == levels
