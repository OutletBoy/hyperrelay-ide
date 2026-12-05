"""LA live-caught 2026-07-12: a VERTEX agent's Gemini thinking_level was
silently dropped at save -- saved as High, edit re-opened as Medium (the
default). Root cause: the vertex-family gate was missed on BOTH ends of the
stack (the fourth instance of the vertex->google family-mapping class this
epic, after known_models, the publishers/ chat routing, and the cross-feed):

  1. server: AgentManager._validate_parameters had NO vertex arm at all --
     every Google-family param (thinking_level, thinking_enabled, ...) was
     stripped for provider-'vertex' records (the LA's record carried only
     temperature + max_tokens).
  2. client: getCognitiveParamsValues harvested the thinking select only for
     data-cog-provider === 'google'.

ORACLE (ADR-022): spec Sec 8 -- vertex serves the SAME Gemini family; a
Google-family param valid for provider google is valid for provider vertex.
"""
import json

from server.agent_manager import AgentManager

from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _mgr(tmp_path):
    relay = tmp_path / "relay"
    relay.mkdir()
    (relay / "roster.json").write_text(json.dumps({"agents": []}), encoding="utf-8")
    return AgentManager(str(relay))


def test_vertex_agent_keeps_thinking_level(tmp_path):
    """The mutant: remove the validator's vertex arm and this fails."""
    mgr = _mgr(tmp_path)
    validated = mgr._validate_parameters(
        {"thinking_level": "high"}, "vertex",
        "publishers/google/models/gemini-3.5-flash")
    assert validated.get("thinking_level") == "high"


def test_vertex_invalid_thinking_level_clamps_like_google(tmp_path):
    mgr = _mgr(tmp_path)
    validated = mgr._validate_parameters(
        {"thinking_level": "ultra-mega"}, "vertex",
        "publishers/google/models/gemini-3.5-flash")
    assert validated.get("thinking_level") == "high"   # the google-branch clamp


def test_google_branch_unchanged(tmp_path):
    mgr = _mgr(tmp_path)
    validated = mgr._validate_parameters(
        {"thinking_level": "medium"}, "google", "gemini-3-flash-preview")
    assert validated.get("thinking_level") == "medium"


def test_collector_family_gate_is_source_pinned():
    """Client-side tripwire: the collector must accept the google FAMILY
    (google OR vertex) -- the 'google'-only strict-equality form is banned."""
    src = (REPO / "js" / "components" / "cognitive-params.js").read_text(encoding="utf-8")
    assert "['google', 'vertex'].indexOf(root.getAttribute('data-cog-provider'))" in src, (
        "the thinking-config collector must gate on the google FAMILY")
    assert "=== 'google') {" not in src.split("data-cog-thinking-config")[1][:400], (
        "the strict google-only gate must be gone from the thinking-config collect")
