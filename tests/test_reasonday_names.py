"""reasonday-c (A4) -- no model NAME decides a reasoning field; the profile does.

Plan: docs/PLANS/rebuild-engine/2026-11-17-reasonday-c-no-name-gates-and-the-loop-words.md
(parent: 2026-11-17-reasonday-every-model-gets-its-reasoning-level-the-day-it-ships.md,
rule A4; CLAUDE.md sec-4.6).

Three gates read the model's name to decide reasoning: the OpenAI
chat-completions bridge sent ``reasoning_effort`` only to ids starting o1 /
o3 / o4 / gpt-5 (minus ``o1-mini``), the effort resolver sent ``minimal``
only to ``gpt-5*`` ids, and the old non-streaming route chose Gemini's
level or budget by ``"gemini-3"`` / ``"gemini-2"`` in the id. A ``gpt-6``
or a Gemini 5 got nothing. Each now reads the resolved capability profile.

The engine's real request parser and real body builders; fake keys only;
no network, no model call.
"""
from __future__ import annotations

import dataclasses
import inspect
import json
from pathlib import Path

import pytest

from server.engine_rebuild import openai_stream, profile_reasoning, responses_stream
from server.engine_rebuild.agent_loop import _build_turn_context
from server.engine_rebuild.effort_system import EffortLevel, resolve_effort_for_provider
from server.engine_rebuild.model_router import get_model_config
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.routes import external_ai_nonstream

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "server/engine_rebuild/capabilities/manifest_data.json")
                      .read_text(encoding="utf-8"))["entries"]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    """No operator overrides, and an empty learned file and live cache."""
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(tmp_path / "relay"))
    for name in ("HYPERRELAY_EFFORT_LEVEL", "HYPERRELAY_ALWAYS_ENABLE_EFFORT",
                 "HYPERRELAY_MAX_THINKING_TOKENS", "HYPERRELAY_DISABLE_THINKING"):
        monkeypatch.delenv(name, raising=False)


def _context(monkeypatch, **fields):
    import server.routes.stream_request_parser as parser_mod
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda data: None)
    body = {"message": "hi", "api_key": "sk-test-fake"}
    body.update(fields)
    config, api_key, err = parser_mod.parse_stream_request(body)
    assert err is None, err
    return _build_turn_context(dataclasses.replace(config, api_key=api_key),
                               system_blocks=())


def _chat(monkeypatch, model, ask="high", provider="openai", **extra):
    return openai_stream._build_payload(
        _context(monkeypatch, provider=provider, model=model, effort_level=ask, **extra))


def _responses_effort(monkeypatch, model, ask="high"):
    body = responses_stream._build_responses_payload(
        _context(monkeypatch, provider="openai", model=model, effort_level=ask))
    reasoning = body.get("reasoning")
    return reasoning.get("effort") if isinstance(reasoning, dict) else None


def _with(model, **axes):
    """*model*'s resolved settings with *axes* replaced -- a profile, no name."""
    return dataclasses.replace(get_model_config(model), **axes)


# ===========================================================================
# OpenAI reasoning_effort: chat completions and Responses
# ===========================================================================

@pytest.mark.parametrize("model", ["gpt-6", "gpt-9-neverseen"])
@pytest.mark.parametrize("ask", ["low", "medium", "high"])
def test_gpt_6_gets_reasoning_effort(monkeypatch, model, ask):
    """A model OpenAI ships tomorrow -- a successor of a known line, or a name
    no row has -- is sent the asked level on both OpenAI wires."""
    assert _chat(monkeypatch, model, ask)["reasoning_effort"] == ask
    assert _responses_effort(monkeypatch, model, ask) == ask


def test_gpt_6_gets_reasoning_effort_from_the_budget_when_no_level_is_asked(monkeypatch):
    body = _chat(monkeypatch, "gpt-6", ask=None)
    assert body["reasoning_effort"] in ("low", "medium", "high")
    assert "max_tokens" not in body


def test_a_reasoning_profile_with_any_name_gets_reasoning_effort():
    """The name is never read: an invented id whose profile reasons and lists
    levels is sent the field; the same profile under a gpt-5 name with the
    reasoning switched off is not."""
    takes = profile_reasoning.takes_reasoning_effort
    assert takes(_with("gpt-5", model_id="acme-reasoner-1"))
    assert takes(_with("o3", model_id="zz-thinker"))
    assert not takes(_with("gpt-5", supports_thinking=False))
    assert not takes(_with("gpt-4o", model_id="gpt-5-renamed"))


def test_an_old_preview_the_profile_denies_gets_none(monkeypatch):
    """o1-mini refused reasoning_effort; its row now says so
    (effort_tiers ["none"]), so neither wire sends it -- and any model whose
    profile declares only "none" is treated alike, whatever its name."""
    assert MANIFEST["o1-mini"]["axes"]["effort_tiers"] == ["none"]
    for ask in ("low", "high", None):
        assert "reasoning_effort" not in _chat(monkeypatch, "o1-mini", ask)
    assert _responses_effort(monkeypatch, "o1-mini", "high") is None
    denied = _with("o3", model_id="o3-preview-old", effort_tiers=("none",))
    assert not profile_reasoning.takes_reasoning_effort(denied)
    # the rest of the o-series still takes it
    for model in ("o1", "o3", "o3-mini", "o4-mini"):
        assert _chat(monkeypatch, model, "medium")["reasoning_effort"] == "medium", model


def test_a_model_that_does_not_reason_gets_no_field(monkeypatch):
    for model in ("gpt-4o", "gpt-4.1"):
        body = _chat(monkeypatch, model, "high")
        assert "reasoning_effort" not in body, model


def test_a_local_thinking_model_keeps_max_tokens_and_no_field():
    """A local server's thinking model (probe says it thinks) states no level
    knob, and its route states none: no reasoning_effort, max_tokens kept."""
    cfg = _with("gpt-4o", model_id="qwen3:0.6b", provider=_provider("ollama"),
                supports_thinking=True, effort_tiers=(), supports_effort=False)
    assert not profile_reasoning.takes_reasoning_effort(cfg)
    ctx = _bare_context(cfg)
    body = openai_stream._build_payload(ctx)
    assert "reasoning_effort" not in body and "max_completion_tokens" not in body


def test_a_custom_endpoint_follows_the_models_own_profile(monkeypatch):
    """openai_compat states no route knob: an invented id there is the floor
    (no field, today's behaviour); a known reasoning row served through a
    compatible endpoint is still sent the field (its own row says it reasons,
    and its provider's knob is reasoning_effort). The value there is the
    budget's, as before: the compatible wire has no level resolver."""
    base = {"base_url": "https://compat.example.invalid/v1"}
    assert "reasoning_effort" not in _chat(
        monkeypatch, "acme-9-neverseen", "high", provider="openai_compat", **base)
    for model in ("gpt-5", "gpt-5-mini", "o3"):
        body = _chat(monkeypatch, model, "medium", provider="openai_compat", **base)
        assert body.get("reasoning_effort") in ("low", "medium", "high"), model


@pytest.mark.parametrize("provider,model", [
    ("ollama", "gpt-oss:20b"), ("lmstudio", "gpt-oss-20b"),
    ("openai_compat", "gpt-oss-20b"), ("openai_compat", "gpt-9-neverseen")])
def test_a_cloud_shaped_name_on_a_route_with_no_knob_gets_no_field(monkeypatch, provider, model):
    """The parser resolves an id by its name, so a local gpt-oss is handed
    the OpenAI route's knob; the serving route states none, so the field
    is not sent (and a local server keeps max_tokens)."""
    extra = {"base_url": "https://compat.example.invalid/v1"} if provider == "openai_compat" else {}
    ctx = _context(monkeypatch, provider=provider, model=model, effort_level="high", **extra)
    assert ctx.model_config.supports_thinking is True      # the lent knob is there ...
    body = openai_stream._build_payload(ctx)
    assert "reasoning_effort" not in body                  # ... and is not used
    if provider != "openai_compat":
        assert "max_completion_tokens" not in body


def test_a_successor_behind_a_compatible_endpoint_keeps_its_line(monkeypatch):
    """gpt-6 is assumed from gpt-5.5 (the model's own line, not a route), so a
    compatible endpoint serving it is sent the field."""
    body = _chat(monkeypatch, "gpt-6", "high", provider="openai_compat",
                 base_url="https://compat.example.invalid/v1")
    assert body.get("reasoning_effort") in ("low", "medium", "high")


def test_the_name_helpers_are_gone():
    for name in ("_is_reasoning_model", "_accepts_reasoning_effort"):
        assert not hasattr(openai_stream, name), name


# ===========================================================================
# minimal: the profile's tiers, never the gpt-5 prefix
# ===========================================================================

def _minimal(cfg):
    return resolve_effort_for_provider(EffortLevel.MINIMAL, cfg)


def test_minimal_follows_the_profile_not_the_name():
    # gpt-5's row lists minimal: sent
    assert _minimal(get_model_config("gpt-5")) == {"reasoning_effort": "minimal"}
    # gpt-5.1's row does not (none / low / medium / high): not sent, though
    # the name starts with gpt-5
    assert "minimal" not in get_model_config("gpt-5.1").effort_tiers
    assert _minimal(get_model_config("gpt-5.1")) == {}
    # an invented id whose profile lists minimal: sent
    tiers = ("minimal", "low", "medium", "high")
    assert _minimal(_with("gpt-5", model_id="acme-reasoner-1", effort_tiers=tiers)) \
        == {"reasoning_effort": "minimal"}
    # a gpt-5 name whose profile does not list it: not sent
    assert _minimal(_with("gpt-5", effort_tiers=("low", "medium", "high"))) == {}
    # every other level is unchanged
    assert resolve_effort_for_provider(EffortLevel.LOW, get_model_config("gpt-5.1")) \
        == {"reasoning_effort": "low"}


# ===========================================================================
# The old non-streaming route: Gemini level or budget from thinking_control
# ===========================================================================

@pytest.mark.parametrize("model,expected", [
    ("gemini-5-neverseen", {"thinking_level": "HIGH"}),     # route knob: levels
    ("gemini-4-argon", {"thinking_level": "HIGH"}),         # a level row
    ("gemini-3.5-flash", {"thinking_level": "HIGH"}),       # a level row
    ("gemini-2.5-flash", {"thinking_budget_token_count": -1}),  # a budget row
    ("gemini-2.0-flash", {}),                               # does not think
])
def test_the_nonstream_gemini_gate_reads_the_profile(model, expected):
    assert profile_reasoning.gemini_thinking_fields(model, "high") == expected


def test_the_nonstream_gemini_level_is_one_the_model_declares():
    # a word the model does not list goes to the nearest declared level below
    # (gemini_thinking_level.level_word), never sent as typed
    word = profile_reasoning.gemini_thinking_fields("gemini-4-argon", "xhigh")
    assert word == {"thinking_level": "HIGH"}
    assert profile_reasoning.gemini_thinking_fields("gemini-4-argon", "low") \
        == {"thinking_level": "LOW"}
    for junk in (None, "", 7):
        fields = profile_reasoning.gemini_thinking_fields("gemini-4-argon", junk)
        assert set(fields) == {"thinking_level"}, junk


def test_the_nonstream_gemini_gate_is_not_the_name():
    """A Gemini-3-named id whose profile has no knob gets none; a budget
    row's id carrying "gemini-3" is still a budget."""
    off = _with("gemini-3.5-flash", thinking_levels=(), thinking_budget_control=False)
    assert profile_reasoning.gemini_fields_for(off, "high") == {}
    budget = _with("gemini-2.5-flash", model_id="gemini-3-budget-era")
    assert profile_reasoning.gemini_fields_for(budget, "high") == \
        {"thinking_budget_token_count": -1}


def test_the_nonstream_route_calls_the_profile_gate():
    src = inspect.getsource(external_ai_nonstream.handle_external_ai_nonstream)
    # reasonday-d2: through request_shape, whose one function both old routes share
    assert "request_shape.gemini_thinking_config(" in src
    assert "gemini_thinking_fields(" in inspect.getsource(
        external_ai_nonstream.request_shape.gemini_thinking_config)
    for literal in ('"gemini-3"', "'gemini-3'", "'gemini-2'", "'gemini-2.5'"):
        assert literal not in src, literal


# -- helpers -----------------------------------------------------------------

def _provider(value):
    from server.engine_rebuild.model_router import Provider
    return Provider(value)


def _bare_context(cfg):
    from server.engine_rebuild.turn_handler import TurnContext
    return TurnContext(
        messages=({"role": "user", "content": "hi"},), system_blocks=(),
        enabled_tools=(), model_config=cfg,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=8_000),
        effort_level=EffortLevel.HIGH, api_key="")
