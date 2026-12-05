"""reasonday-d3 fix 2 -- the live Agent panel (js/components/cognitive-params.js)
offers exactly the reasoning controls and levels each model's resolved profile
names, and the dead cortex-panel.js template is retired.

Plan: docs/PLANS/rebuild-engine/2026-11-17-reasonday-d3-the-agent-panel-shows-reasoning-controls-from-the-profile.md
      (section "Revision 2026-11-18 06:13 (fix round 2, from the whole-job spec review)")

A missing node is a FAILURE, never a skip.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from server.engine_rebuild.agent_capabilities import get_agent_capabilities, preview_capabilities
from server.engine_rebuild.capabilities.resolver import resolve

ROOT = Path(__file__).resolve().parents[1]
UI_TEST = ROOT / "tests" / "test_reasonday_panel_ui.js"
MANIFEST = ROOT / "server" / "engine_rebuild" / "capabilities" / "manifest_data.json"
PROVIDERS = ("anthropic", "openai", "xai", "google", "deepseek")

INVENTED = (
    ("anthropic", "claude-opus-6"),
    ("openai", "gpt-6"),
    ("xai", "grok-5"),
    ("google", "gemini-5"),
    ("vertex", "publishers/google/models/gemini-5"),
)
NO_ROW = tuple(
    (p, m)
    for p in ("anthropic", "openai", "xai", "google", "vertex", "deepseek", "")
    for m in ("zz-unknown-1", "")
)


class _OneAgentMgr:
    def __init__(self, record: dict):
        self._rec = record

    def get_agent(self, agent_id: str) -> dict | None:
        return self._rec if agent_id == self._rec["id"] else None


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(tmp_path / "relay"))
    for name in (
        "HYPERRELAY_EFFORT_LEVEL",
        "HYPERRELAY_ALWAYS_ENABLE_EFFORT",
        "HYPERRELAY_MAX_THINKING_TOKENS",
        "HYPERRELAY_DISABLE_THINKING",
    ):
        monkeypatch.delenv(name, raising=False)
    logging.disable(logging.INFO)
    yield
    logging.disable(logging.NOTSET)


def _manifest_rows() -> list[dict]:
    keys = json.loads(MANIFEST.read_text(encoding="utf-8"))["entries"].keys()
    rows = []
    for key in keys:
        if key == "default":
            continue
        family = resolve(key, {}).capability_family
        if family in PROVIDERS:
            rows.append({"provider": family, "model": key, "cap": preview_capabilities(family, key)})
    return rows


def _override_cap(provider: str, model: str, tiers: list[str]) -> dict:
    rec = {
        "id": "ovr",
        "provider": provider,
        "model": model,
        "capability_overrides": {"effort_tiers": tiers},
    }
    return get_agent_capabilities("ovr", _OneAgentMgr(rec))


def _fixture() -> dict:
    return {
        "rows": _manifest_rows(),
        "invented": [{"provider": p, "model": m, "cap": preview_capabilities(p, m)} for p, m in INVENTED],
        "norow": [{"provider": p, "model": m, "cap": preview_capabilities(p, m)} for p, m in NO_ROW],
        "no_knob_overrides": [
            _override_cap("openai", "gpt-5", ["none"]),
            _override_cap("openai", "gpt-5", []),
            _override_cap("anthropic", "claude-opus-5-5", ["none"]),
            _override_cap("anthropic", "claude-opus-5-5", []),
        ],
        "narrowed_override": _override_cap("anthropic", "claude-opus-5-5", ["low", "medium"]),
    }


@pytest.fixture
def fixture_file(tmp_path) -> Path:
    path = tmp_path / "reasonday_panel_fixture.json"
    path.write_text(json.dumps(_fixture()), encoding="utf-8")
    return path


def _node() -> str:
    node = shutil.which("node")
    assert node, "node is not on PATH, so the panel side of reasonday-d3 is never run. Not a skip."
    return node


def _run_node_test(fixture_path: Path, name: str) -> None:
    assert UI_TEST.exists(), UI_TEST
    env = dict(os.environ, REASONDAY_PANEL_FIXTURE=str(fixture_path))
    done = subprocess.run(
        [_node(), "--test", f"--test-name-pattern=^{name}$", str(UI_TEST)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        cwd=str(ROOT),
        env=env,
    )
    out = done.stdout + done.stderr
    failing = re.findall(r"^not ok \d+ - (.*)$", out, flags=re.M)
    assert done.returncode == 0, f"node --test {name} failed: {failing}\n{out[-3000:]}"
    passed = re.search(r"^# pass (\d+)$", out, flags=re.M)
    assert passed and int(passed.group(1)) == 1, f"expected 1 node test to run for {name}:\n{out[-1500:]}"
    assert re.search(r"^# fail 0$", out, flags=re.M) and re.search(r"^# skipped 0$", out, flags=re.M)


def test_dead_cortex_panel_is_retired():
    """D3: js/components/cortex-panel.js and its guide are deleted, and no
    import or comment reference remains in app.js, bootstrap.js or the b5 test."""
    assert not (ROOT / "js" / "components" / "cortex-panel.js").exists()
    assert not (ROOT / "docs" / "Master-Project-Guide" / "rebuild" / "frontend" / "cortex-panel.md").exists()
    for rel in (
        "js/app.js",
        "js/bootstrap.js",
        "tests/sprint_epic_b/test_b5_iii_b1_two_tier_switcher.py",
    ):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "cortex-panel.js" not in src, f"{rel} still mentions cortex-panel.js"


def test_every_manifest_row_matches_its_profile_controls(fixture_file):
    fx = json.loads(fixture_file.read_text(encoding="utf-8"))
    assert {r["provider"] for r in fx["rows"]} == set(PROVIDERS)
    for r in fx["rows"] + fx["invented"] + fx["norow"]:
        for key in (
            "provider",
            "supports_reasoning_effort",
            "effort_levels",
            "effort_default",
            "supports_extended_thinking",
            "supports_thinking_config",
            "thinking_levels",
            "thinking_level_default",
            "is_max_effort_capable",
        ):
            assert key in r["cap"], (r["model"], key)
    _run_node_test(fixture_file, "test_every_manifest_row_matches_its_profile_controls")


def test_late_profile_fills_levels(fixture_file):
    _run_node_test(fixture_file, "test_late_profile_fills_levels")


def test_unknown_level_shown_plainly(fixture_file):
    _run_node_test(fixture_file, "test_unknown_level_shown_plainly")


def test_no_knob_shows_no_control(fixture_file):
    _run_node_test(fixture_file, "test_no_knob_shows_no_control")


def test_override_levels_respected(fixture_file):
    _run_node_test(fixture_file, "test_override_levels_respected")


def test_stale_saved_level_falls_back(fixture_file):
    _run_node_test(fixture_file, "test_stale_saved_level_falls_back")


def test_two_agents_own_levels(fixture_file):
    _run_node_test(fixture_file, "test_two_agents_own_levels")


def test_capability_failure_shows_no_control(fixture_file):
    _run_node_test(fixture_file, "test_capability_failure_shows_no_control")


def test_levels_named_plainly(fixture_file):
    _run_node_test(fixture_file, "test_levels_named_plainly")


def test_unknown_model_gets_floor(fixture_file):
    _run_node_test(fixture_file, "test_unknown_model_gets_floor")
