"""cap-parity writer-reader schema-mirror tripwire.

The load-bearing check (feedback_handback_schema_compatibility): the Settings
Gemini thinking select must persist under the SAME key the backend validator
accepts. Unit tests passing in isolation do not prove the writer-reader contract;
this static cross-file check does.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def test_settings_select_writes_validator_accepted_key():
    """Writer-reader schema check: the Settings Gemini thinking select MUST persist
    'thinking_level' (the validator's google-branch key, agent_manager.py:551) -- NOT
    'thinking_config', which the validator silently DROPS (the no-op-on-save class)."""
    cog = (REPO / "js/components/cognitive-params.js").read_text(encoding="utf-8")
    val = (REPO / "server/agent_manager.py").read_text(encoding="utf-8")
    assert "out.thinking_level" in cog, "the select MUST write out.thinking_level (validator key)."
    assert "out.thinking_config" not in cog, "the dropped thinking_config write MUST be removed (dead key)."
    assert 'valid["thinking_level"]' in val, "validator google branch MUST accept thinking_level (reader side)."


def test_forwarders_converged_to_thinking_level():
    """Static guard on BOTH forwarder files (Python can't execute the JS -- runtime proof is the
    reopen-shows-saved-value live-smoke). Each save forwarder MUST write parameters.thinking_level
    (the validator key) and NOT the dropped parameters.thinking_config; the reopen SEED reads
    params.thinking_level. Asserts the specific param-key forms (NOT bare 'thinking_config'), so the
    legitimate supports_thinking_config capability flag in agent-crud.js is not matched."""
    edit = (REPO / "js/components/settings-tabs/agent-edit.js").read_text(encoding="utf-8")
    crud = (REPO / "js/components/settings-tabs/agent-crud.js").read_text(encoding="utf-8")
    for name, src in (("agent-edit.js", edit), ("agent-crud.js", crud)):
        assert "parameters.thinking_level = cogValues.thinking_level" in src, \
            f"{name} save forwarder MUST write parameters.thinking_level."
        assert "parameters.thinking_config" not in src, \
            f"{name} MUST NOT write the dropped parameters.thinking_config (no-op-on-save)."
        assert "cogValues.thinking_config" not in src, \
            f"{name} MUST NOT read the dead cogValues.thinking_config."
    assert "params.thinking_level" in edit, "agent-edit.js reopen SEED MUST read params.thinking_level."
