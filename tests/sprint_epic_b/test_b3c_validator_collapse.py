"""B3c tripwires -- the save-time validator reads the capability layer.

The drift this kills (verified 2026-07-01, re-confirmed at HEAD 2026-07-10):
``AgentManager._validate_parameters`` clamped temperature to a FIXED 2.0
(agent_manager.py:489) while the capability layer carries per-model
temperature_max (1.0 anthropic; deepseek-reasoner temperature_supported=False).
This baked a WRONG per-model capability value into the persisted+wired
parameters -- the "second capability truth" Epic B collapses.

Honest gate (ADR-026 / ADR-054 pt-5): the strip signal is
``temperature_supported`` (deepseek-reasoner resolves temperature_max=2.0 floor
default WITH temperature_supported=False -- NOT None), mirroring the SEALED B3a
view (model_router.get_model_config:287
``temperature_max = p.temperature_max if p.temperature_supported else None``).

The reasoning_effort / thinking value-sanity branches are DELIBERATELY left
unchanged (they validate the allowed value-set, not a persisted capability
claim; the SEALED B3b surface established profile.effort_supported is NOT the
correct gate -- agent_capabilities.py:219-220). The two guard tests below lock
that no-regression in.
"""
from __future__ import annotations

import json

from server.agent_manager import AgentManager


def _mgr(tmp_path):
    relay = tmp_path / "relay"
    relay.mkdir()
    (relay / "roster.json").write_text(json.dumps({"agents": []}), encoding="utf-8")
    return AgentManager(str(relay))


# --- the load-bearing drift-kill ------------------------------------------

def test_temperature_clamps_to_model_max_not_fixed_two(tmp_path):
    mgr = _mgr(tmp_path)
    validated = mgr._validate_parameters(
        {"temperature": 1.8}, "anthropic", "claude-opus-4-6")
    assert validated["temperature"] == 1.0  # anthropic max, NOT the old fixed 2.0


def test_temperature_stripped_when_model_ignores_it(tmp_path):
    mgr = _mgr(tmp_path)
    validated = mgr._validate_parameters(
        {"temperature": 0.7}, "deepseek", "deepseek-reasoner")
    assert "temperature" not in validated  # temperature_supported=False -> honest strip


def test_openai_full_range_preserved(tmp_path):
    mgr = _mgr(tmp_path)
    validated = mgr._validate_parameters({"temperature": 1.8}, "openai", "gpt-5")
    assert validated["temperature"] == 1.8  # max 2.0 -> untouched


# --- extra coverage on the temperature gate -------------------------------

def test_temperature_below_max_untouched(tmp_path):
    """A value already under the model max is not raised or altered."""
    mgr = _mgr(tmp_path)
    validated = mgr._validate_parameters(
        {"temperature": 0.5}, "anthropic", "claude-opus-4-6")
    assert validated["temperature"] == 0.5


# --- no-regression guards on the DELIBERATELY-kept value-sanity branches ---
# These lock in that B3c did NOT naively re-point reasoning_effort to
# profile.effort_supported (gpt-5 resolves effort_supported=False -- a naive
# gate would strip it = silent §14 downgrade; see the module docstring + the
# SEALED B3b precedent). If a future change re-points these, these tests fail
# loudly instead of shipping a silent capability drop.

def test_openai_reasoning_effort_still_accepted(tmp_path):
    mgr = _mgr(tmp_path)
    validated = mgr._validate_parameters(
        {"reasoning_effort": "high"}, "openai", "gpt-5")
    assert validated["reasoning_effort"] == "high"


def test_anthropic_thinking_params_still_accepted(tmp_path):
    mgr = _mgr(tmp_path)
    validated = mgr._validate_parameters(
        {"thinking": True, "budget_tokens": 4096}, "anthropic", "claude-opus-4-6")
    assert validated["thinking"] is True
    assert validated["budget_tokens"] == 4096
