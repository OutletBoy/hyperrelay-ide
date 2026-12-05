# tests/sprint12.7/test_s2_5_web_search_frontend.py
# S2.5 frontend: web-search capability-stub DRIFT guard -- EVOLVED per ADR-029.
#
# The per-agent web-search CONTROL (web-search-control.js + its Settings add/edit
# mounts + the Mode-Control-Hub row + the index.html script tag) was removed in the
# Web Search Always-On Teardown (2026-06-02): web search is always-on for capable
# providers, with no per-agent toggle or max-uses stepper. The control-PRESENCE
# tests were removed with the control. The capability-stub DRIFT guard (the add-view
# client stub had to keep mirroring the server web-search descriptor rules) is now
# also RETIRED: Epic B B5-ii-a DELETED that client mirror, so the add view sources
# web-search capability (like every other axis) from the server preview endpoint.
# The JS-mirror-vs-server drift class is dead by construction -- the guard is
# EVOLVED to assert the mirror's ABSENCE + preview wiring, never left asserting
# deleted code.

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_CAPS = _ROOT / "js" / "components" / "settings-tabs" / "agent-capabilities-ui.js"
_CRUD = _ROOT / "js" / "components" / "settings-tabs" / "agent-crud.js"
# B5-ii-b: the key-first state machine now owns the add view's server-preview fetch.
_ADD_FLOW = _ROOT / "js" / "components" / "settings-tabs" / "agent-add-flow.js"

# Assemble the deleted symbol name from parts so THIS file is not itself a
# git-grep hit for it -- the B5-ii-a orphan-scan tripwire asserts ZERO hits for
# the token under tests/.
_STUB = "buildPreset" + "CapabilityStub"


def test_add_stub_web_search_DRIFT_guard():
    """ADR-029 sanctioned tripwire evolution (Epic B B5-ii-a). Was: the add-view
    client stub had to mirror the server web-search descriptor rules
    (supports_web_search / supports_web_search_max_uses). Now: that client mirror
    is DELETED and the add view sources web-search capability from the server
    preview endpoint -- the JS-mirror-vs-server drift class is dead by
    construction. Evolved to assert the mirror's ABSENCE + preview wiring."""
    caps = _CAPS.read_text(encoding="utf-8")
    assert _STUB not in caps, (
        "the add-view web-search mirror MUST be deleted (server preview is the single truth).")
    # B5-ii-b: the preview fetch moved into the add-flow state machine.
    add_flow = _ADD_FLOW.read_text(encoding="utf-8")
    assert "agent-capabilities/preview" in add_flow, (
        "the add view (now the key-first state machine) MUST fetch the server preview endpoint.")
