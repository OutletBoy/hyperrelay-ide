"""opus55bridge-a D2 -- an Opus 5.5 request always carries the roster's effort.

Plan: docs/PLANS/rebuild-engine/2026-09-22-opus55bridge-the-engine-meets-opus-5-5s-breaking-changes.md

Vendor fact (overview page, read 2026-09-22): Opus 5.5 thinking is "Adaptive
(always on)", depth is set by ``output_config.effort``, and its DEFAULT effort
is ``medium`` -- Opus 5's was ``high``. The roster shows every Anthropic
thinking model an Effort knob whose default reads "High". Before this slice
two links were broken, so the knob changed nothing on an Opus 5.5 request
and the model ran at medium while the user's screen said High:

1. the Rebuild request parser read only a request-body ``effort_level`` that
   no frontend file sends -- never the agent record's
   ``parameters.reasoning_effort``;
2. the bridge's effort gate was a hard-coded id-prefix list
   (``claude-opus-4`` / ``claude-sonnet-4``) that dropped ``output_config``
   for every Claude 5.x id.

The class this covers: Anthropic models that are adaptive-only (no manual
thinking budget) and declare effort control -- for them effort IS the depth
control. Extended-budget models keep their old path (pinned below).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from server.engine_rebuild.effort_system import EffortLevel
from server.engine_rebuild.model_router import get_model_config
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext
from server.engine_rebuild.workload import WorkloadKind

OPUS_55 = "claude-opus-5-5"
NO_EFFORT_MODEL = "claude-3-haiku"       # manifest: effort_supported false
EXTENDED_MODEL = "claude-opus-4.5"       # manifest: thinking_budget_control true

REPO = Path(__file__).resolve().parents[1]


def _params(model_id: str, level: EffortLevel | None) -> dict:
    from server.engine_rebuild.anthropic_stream import _build_request_params

    ctx = TurnContext(
        messages=({"role": "user", "content": "hello"},),
        system_blocks=("system",),
        enabled_tools=(),
        model_config=get_model_config(model_id),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.ADAPTIVE),
        effort_level=level,
        workload_kind=WorkloadKind.INTERACTIVE,
        session_id="opus55-effort",
        api_key="test-key",
        cache_breakpoints=(),
    )
    return _build_request_params(ctx)


# ---------------------------------------------------------------------------
# The bridge: an effort level reaches the wire for Opus 5.5
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("level", list(EffortLevel))
def test_opus_55_wire_carries_output_config_effort(level, monkeypatch):
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    if level is EffortLevel.MINIMAL:
        pytest.skip("MINIMAL is not a roster value and not an Anthropic effort")
    params = _params(OPUS_55, level)
    assert params.get("output_config") == {"effort": level.value}
    # adaptive-only: the effort path must never smuggle in a manual budget
    assert params.get("thinking", {}).get("type") != "enabled"


def test_negative_model_without_effort_control_gets_no_output_config():
    assert get_model_config(NO_EFFORT_MODEL).supports_effort is False
    params = _params(NO_EFFORT_MODEL, EffortLevel.HIGH)
    assert "output_config" not in params


def test_negative_no_effort_level_means_no_output_config_at_the_bridge():
    """The bridge sends what it is handed; supplying the level is the
    parser's job (below). No level, no invented one here."""
    assert "output_config" not in _params(OPUS_55, None)


# ---------------------------------------------------------------------------
# The parser: the roster's knob becomes the request's effort level
# ---------------------------------------------------------------------------

def _parse(monkeypatch, model: str, parameters: dict | None, body_extra: dict | None = None):
    import server.routes.stream_request_parser as parser_mod

    record = {"provider": "anthropic", "model": model, "api_key": "sk-test"}
    if parameters is not None:
        record["parameters"] = parameters
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda data: record)
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m, *_a: False)
    body = {"message": "hi"}
    body.update(body_extra or {})
    config, _key, err = parser_mod.parse_stream_request(body)
    assert err is None, err
    return config


@pytest.mark.parametrize("value,expected", [
    ("low", EffortLevel.LOW),
    ("medium", EffortLevel.MEDIUM),
    ("high", EffortLevel.HIGH),
    ("max", EffortLevel.MAX),
])
def test_opus_55_takes_the_roster_effort(monkeypatch, value, expected):
    config = _parse(monkeypatch, OPUS_55, {"reasoning_effort": value})
    assert config.effort_level is expected


def test_opus_55_unset_roster_sends_the_default_the_roster_shows(monkeypatch):
    """The value the roster MARKS as the default when nothing is saved --
    since settingslift S5 that is the vendor's documented Opus 5.5 default,
    medium, and the request still says it explicitly (never left to the
    provider)."""
    assert _parse(monkeypatch, OPUS_55, None).effort_level is EffortLevel.MEDIUM
    assert _parse(monkeypatch, OPUS_55, {}).effort_level is EffortLevel.MEDIUM


def test_opus_55_invalid_roster_value_falls_back_to_the_shown_default(monkeypatch):
    config = _parse(monkeypatch, OPUS_55, {"reasoning_effort": "xhigh-typo"})
    assert config.effort_level is EffortLevel.MEDIUM


def test_request_body_effort_still_wins_over_the_roster(monkeypatch):
    config = _parse(monkeypatch, OPUS_55, {"reasoning_effort": "low"},
                    {"effort_level": "max"})
    assert config.effort_level is EffortLevel.MAX


def test_negative_model_without_effort_control_gets_no_effort_level(monkeypatch):
    config = _parse(monkeypatch, NO_EFFORT_MODEL, {"reasoning_effort": "high"})
    assert config.effort_level is None


def test_negative_extended_budget_model_path_is_unchanged(monkeypatch):
    """Scope pin: models steered by a manual thinking budget are not in this
    class; their roster effort is not newly wired by this slice."""
    config = _parse(monkeypatch, EXTENDED_MODEL, {"reasoning_effort": "high"})
    assert config.effort_level is None


def test_end_to_end_roster_effort_reaches_the_wire(monkeypatch):
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    config = _parse(monkeypatch, OPUS_55, {"reasoning_effort": "max"})
    params = _params(OPUS_55, config.effort_level)
    assert params["output_config"] == {"effort": "max"}


# ---------------------------------------------------------------------------
# ADR-072 enforcer: the server's fallback IS the roster's displayed default
# ---------------------------------------------------------------------------

def test_server_default_matches_the_roster_knob_default():
    """Since settingslift S5 the page carries no copy of the default: the
    roster reads it from the server (``roster-defaults`` route), and the
    request resolves the same function. Pinned both ways: the page names the
    route and hard-codes no effort default, and the request's fallback IS the
    default the roster marks."""
    from server.engine_rebuild.effort_system import resolve_request_effort, roster_effort_options

    js = (REPO / "js/components/settings/roster-defaults.js").read_text(encoding="utf-8")
    assert "agent-capabilities/roster-defaults" in js
    knobs = (REPO / "js/components/settings/roster-knobs.js").read_text(encoding="utf-8")
    hard_coded = re.search(r"defaultValue:\s*'[a-z]+',\s*path:\s*'reasoning_effort'", knobs)
    assert not hard_coded, "roster-knobs.js hard-codes an effort default again"
    for model in (OPUS_55, "claude-fable-5-1", "claude-sonnet-5"):
        config = get_model_config(model)
        shown = roster_effort_options(config)["default"]
        assert resolve_request_effort("", None, config).value == shown


# ---------------------------------------------------------------------------
# ADDENDUM 1 -- no claude-3* model is ever sent output_config
# ---------------------------------------------------------------------------
# Neither Claude 3.5 nor 3.7 accepts ``output_config.effort``. Before the
# addendum the 3.5 / 3.7 ids fell to the ``claude-`` catch-all, resolved as
# the depth-control class, and would have been sent it. The id set is the
# manifest's own claude-3 keys (derived, ADR-072) plus the dated API ids.

def _claude_3_ids() -> list[str]:
    from server.engine_rebuild.capabilities.manifest import load_manifest

    keys = [k for k in load_manifest().entries if k.startswith("claude-3")]
    dated = [
        "claude-3-5-sonnet-20241022", "claude-3-5-sonnet-20240620",
        "claude-3-7-sonnet-20250219", "claude-3-5-haiku-20241022",
        "claude-3-opus-20240229", "claude-3-sonnet-20240229",
        "claude-3-haiku-20240307",
    ]
    return sorted(set(keys + dated))


@pytest.mark.parametrize("model_id", _claude_3_ids())
def test_negative_claude_3_never_gets_output_config(model_id, monkeypatch):
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    from server.engine_rebuild.effort_system import effort_is_depth_control

    assert effort_is_depth_control(get_model_config(model_id)) is False
    assert "output_config" not in _params(model_id, EffortLevel.HIGH)
    assert _parse(monkeypatch, model_id, {"reasoning_effort": "high"}).effort_level is None
