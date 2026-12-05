"""Tavily built-in removal tripwires (DURABLE).

The confusing built-in Settings -> Tools Tavily surface (API key + the global
'Enable Web Search' toggle, aiConfig.tools.web_search_enabled) is removed now that
native per-provider web search (S2.5) ships. The MCP-Tavily marketplace server STAYS.
(The per-agent native toggle these tripwires once protected was itself removed in the
2026-06-02 always-on teardown; the assertions below still hold -- the global Tavily
surfaces carry no per-agent web-search write.)
"""
from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_SETTINGS_UI = _ROOT / "js" / "components" / "settings-tabs" / "settings-ui.js"
_SETTINGS_MODAL = _ROOT / "js" / "components" / "settings-modal.js"


def test_settings_ui_has_no_tavily():
    src = _SETTINGS_UI.read_text(encoding="utf-8")
    assert "tools-tavily-key" not in src, "the Tavily API Key input must be removed"
    assert "tools-web-enabled" not in src, "the global Tavily 'Enable Web Search' toggle must be removed"
    assert "tavily" not in src.lower(), "no Tavily reference may survive in settings-ui.js"


def test_settings_ui_keeps_terminal_tool():
    """The Tools section survives -- the Enable Terminal Tool is NOT Tavily; keep it."""
    src = _SETTINGS_UI.read_text(encoding="utf-8")
    assert "tools-terminal-enabled" in src
    assert "Enable Terminal Tool" in src


def test_settings_modal_has_no_tavily_saves():
    src = _SETTINGS_MODAL.read_text(encoding="utf-8")
    assert "tavily_api_key" not in src, "the Tavily key save must be removed"
    assert "tools-tavily-key" not in src and "tools-web-enabled" not in src
    # the global Tavily web_search_enabled save is removed...
    assert "aiConfig.tools.web_search_enabled" not in src
    # ...but the terminal tool save STAYS
    assert "aiConfig.tools.terminal_enabled" in src


def test_per_agent_native_toggle_untouched():
    """Invariant: the global Tavily-removal surfaces (settings-ui / settings-modal)
    carry no per-agent web-search write. (Originally protected the then-kept per-agent
    toggle; that toggle was removed in the 2026-06-02 always-on teardown, so this now
    simply guards that the per-agent param never bled into the global settings files.)"""
    for p in (_SETTINGS_UI, _SETTINGS_MODAL):
        src = p.read_text(encoding="utf-8")
        assert "parameters.web_search_enabled" not in src
        assert "parameters['web_search_enabled']" not in src
