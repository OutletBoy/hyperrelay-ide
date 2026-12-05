"""Epic B Slice B5-ii-a -- third-capability-truth deletion tripwires.

The add view used to build a CLIENT-SIDE capability mirror
(``buildPreset``+``CapabilityStub``) that re-implemented the server's capability
rules in JS -- the THIRD capability truth (server descriptor / edit-view fetch /
this JS mirror). B5-i shipped the record-less server preview endpoint; B5-ii-a
re-points the add view to it and DELETES the mirror, leaving the server layer as
the SINGLE capability truth.

These are source-introspection tripwires (the house pattern -- Python reading the
JS as text; no JS runner). They lock the deletion so the mirror cannot creep
back, and enforce that no test is left orphaned asserting the deleted symbol.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CAPABILITIES_UI_JS = REPO / "js" / "components" / "settings-tabs" / "agent-capabilities-ui.js"
CRUD_JS = REPO / "js" / "components" / "settings-tabs" / "agent-crud.js"

# Assemble the deleted symbol from parts so THIS file is not itself a git-grep
# hit for the token -- the orphan-scan below asserts ZERO hits under tests/, and
# a literal here would false-positive as an orphaned assertion of deleted code.
_STUB = "buildPreset" + "CapabilityStub"


def test_capability_mirror_function_deleted():
    """The client capability mirror function is gone from its home module -- the
    definition and its name in the export list are both removed."""
    caps = CAPABILITIES_UI_JS.read_text(encoding="utf-8")
    assert _STUB not in caps, (
        "the client capability mirror MUST be deleted from agent-capabilities-ui.js "
        "(the server preview endpoint is now the single capability truth).")
    # updateCapabilitiesUI stays exported (it is still used by the add + edit views).
    assert "updateCapabilitiesUI" in caps, (
        "updateCapabilitiesUI must remain -- only the capability mirror was deleted.")


def test_add_view_repointed_to_server_preview():
    """The add view resolves capabilities from the record-less server preview
    endpoint (single truth, no client mirror).

    EVOLVED (ADR-029) for B5-ii-b: the key-first add state machine
    (agent-add-flow.js) RELOCATED the preview fetch out of agent-crud.js's
    now-deleted loadPresetData. The invariant is unchanged -- the add view still
    fetches the record-less preview and references no client mirror -- only its
    home moved from agent-crud.js into the state-machine component. agent-crud
    must still not reference the deleted mirror; the preview fetch now lives in
    the add flow."""
    crud = CRUD_JS.read_text(encoding="utf-8")
    assert _STUB not in crud, (
        "agent-crud.js MUST NOT reference the deleted capability mirror (import or call).")
    add_flow = (REPO / "js" / "components" / "settings-tabs" / "agent-add-flow.js").read_text(
        encoding="utf-8")
    assert "agent-capabilities/preview" in add_flow, (
        "the add view (now the B5-ii-b key-first state machine) MUST fetch GET "
        "/api/engine-rebuild/agent-capabilities/preview for its capability descriptor.")


def test_no_test_orphaned_asserting_deleted_symbol():
    """No file under tests/ may still reference the deleted symbol by literal --
    the old DRIFT-guard tests were EVOLVED (ADR-029) to assert the mirror's
    absence + preview wiring, never left asserting deleted code. Enforced with
    ``git grep`` for zero hits (this file and the evolved guards assemble the
    token from parts, so they are not hits)."""
    proc = subprocess.run(
        ["git", "grep", "-l", _STUB, "--", "tests/"],
        capture_output=True, text=True, cwd=str(REPO),
    )
    hits = proc.stdout.strip()
    assert hits == "", (
        "these tests/ files still reference the deleted capability-mirror symbol -- "
        "evolve them to assert its absence, do not leave them asserting deleted code:\n"
        + hits)
