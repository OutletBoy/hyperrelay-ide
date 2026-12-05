"""C2 Slice E1 source-introspection tripwires for the Rebuild approval card.
No JS test runner exists; these lock the load-bearing JS contract at the source
level -- especially the tool_name (NOT name) field-read trap and the verified
action mapping (Yes=accept / No=deny / Other=steer)."""
from pathlib import Path
import pytest

_ROOT = Path(__file__).resolve().parents[2]
_CARD = _ROOT / "js" / "components" / "rebuild-approval-card.js"


def _src():
    return _CARD.read_text(encoding="utf-8")


def test_card_file_exists():
    assert _CARD.is_file(), "rebuild-approval-card.js must exist"


def test_reads_tool_name_not_name():
    s = _src()
    assert "tool_name" in s, "card must read the tool_name field"
    # the bare `.name` read is the documented trap (tool_use keys it `name`,
    # approval_request keys it `tool_name`); forbid the bare data.name read.
    assert "data.name" not in s and ".name ??" not in s, "must NOT read data.name (field-name trap)"


def test_reads_payload_pinned_input():
    assert "input" in _src(), "card must read the real payload-pinned input"


def test_posts_three_actions_to_approve_endpoint():
    s = _src()
    assert "/api/engine-rebuild/approve" in s, "must POST to the approve route"
    for action in ("'accept'", "'deny'", "'steer'"):
        assert action in s, f"card must wire action {action}"
    # No-button is deny, NOT cancel and NOT /stop (verified turn semantics).
    assert "'cancel'" not in s, "No must map to deny, not cancel"
    assert "/api/engine-rebuild/stop" not in s, "an approval action must never hit /stop"


def test_steer_carries_steer_text():
    assert "steer_text" in _src(), "the steer (Other) action must carry steer_text"


def test_renders_steer_input():
    assert "rac-steer" in _src(), "Other must reveal a steer text input"


def test_no_stable_approve_helper():
    # The card must own its own POST to the REBUILD route. The Stable helper
    # (agentService / window.handleApprove -> /api/agent/v1/approve) posts a
    # DIFFERENT body shape {approved, reason} with NO `action` key; routed to the
    # Rebuild /approve it defaults to DENY (engine_rebuild.py:268), so a "Yes"
    # via the Stable helper would silently DENY. Forbid any Stable-helper route.
    s = _src()
    assert "/api/agent/v1/approve" not in s, "must not use the Stable approve route"
    assert "agentService" not in s, "must not use the Stable agent service"
    assert "handleApprove" not in s, "must not use the Stable approve helper"


def test_gates_dismissal_on_resolved_true():
    # /approve returns 200 {resolved: bool}; resolved:false means nothing was
    # pending (stale/double-resolve/wrong id) -- the card must NOT silently vanish
    # as success while the agent stays paused. Dismissal gates on the resolved flag.
    assert "resolved" in _src(), "card must gate dismissal on the resolved flag"


# -- C2 Slice E2a polish tripwires (CQ notes N1 + N4) ----------------------

def test_steer_reveals_send_affordance():
    # N1: revealing the steer input relabels the "Other" button to "Send" so the
    # second action reads as a submit, not a re-open.
    assert "'Send'" in _src(), "Other must relabel to Send when the steer input is revealed"


def test_empty_steer_is_guarded_no_post():
    # N1: an empty (trimmed) steer must NEVER POST -- the submit path guards
    # empty input and bails before _racResolve, keeping the card open.
    s = _src()
    assert "if (!text)" in s, "steer submit must guard empty (trimmed) input before posting"


def test_steer_input_carries_aria_label():
    # N4: the free-text steer input is labeled for assistive tech.
    #
    # The label was rewritten by FIX D3 (7e687ea3, 2026-07-24) when the control
    # became a refusal-with-instructions rather than a generic note field, and
    # this assertion was not updated -- it had been red ever since, asserting a
    # string no longer in the source. Pinning the SHIPPED label keeps the test
    # honest about what assistive tech actually announces.
    assert (
        'aria-label="The tool won\'t run. Tell the AI what to do instead."'
        in _src()
    ), "steer input must carry an explicit aria-label"


def test_card_root_is_labeled_group_with_expanded_toggle():
    # N4: the card root is an ARIA group; the steer toggle exposes aria-expanded.
    s = _src()
    assert 'role="group"' in s, "card root must be an ARIA group"
    # realauto-b (914c7859a): the label is the card's title -- "Tool approval"
    # unless an auto-mode pause names its own heading.
    assert 'role="group" aria-label="${_esc(cardTitle)}"' in s, \
        "card root group must be labeled with its title"
    assert ": 'Tool approval';" in s, "the default card title is Tool approval"
    assert "aria-expanded" in s, "the Other/Send toggle must expose aria-expanded"


_HANDLER = _ROOT / "js" / "features" / "streaming" / "handlers" / "approval.js"


def test_handler_is_thin_no_frontend_mode_gating():
    s = _HANDLER.read_text(encoding="utf-8")
    # The legacy handler decided auto/semi-auto approval in JS; C2 moves that to
    # the backend. The thin handler must delegate to the card, not gate.
    assert "renderApprovalCard" in s, "handler must delegate to the card component"
    assert "'semiauto'" not in s and "=== 'auto'" not in s, "frontend mode-gating must be gone (backend owns gating)"
