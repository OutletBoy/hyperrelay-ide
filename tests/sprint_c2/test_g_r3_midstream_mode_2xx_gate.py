"""C2-RCA (2026-07-20) -- the mode chip must never show a mode the server did
not ACK. Static source-introspection tripwires locking the 2xx-gate in
js/services/interaction-mode.js at the source level (no JS test runner exists
in this project; mirrors the tests/sprint_c2/test_g_r2_mode_push_funnel.py
convention).

Root cause + fix: see
tests/sprint_c2/test_g_r3_midstream_mode_id_unification.py and
docs/superpowers/handbacks/2026-07-20-midstream-mode-switch-fix-handback.md.

Before the fix, commitInteractionMode() applied window.interactionMode / the
persisted mode / _applyModeVisuals(mode) / the toast SYNCHRONOUSLY, fire-and-
forgetting the /set-mode POST with no regard for its outcome -- exactly how
the LA's repro carded the picker as 'bypass' while the audit log kept
recording mode 'auto' for the entire turn. These tripwires FAIL against that
pre-fix source.
"""
import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_MODE_JS = _ROOT / "js" / "services" / "interaction-mode.js"


def _src():
    return _MODE_JS.read_text(encoding="utf-8")


def _commit_fn_body():
    # Scope every check to commitInteractionMode's own body (not the whole
    # file) so a match elsewhere (e.g. setInteractionMode's cancel branches)
    # can't make a check pass for the wrong reason.
    src = _src()
    start = src.index("async function commitInteractionMode")
    end = src.index("async function setInteractionMode")
    assert start < end, "commitInteractionMode must precede setInteractionMode in the file"
    return src[start:end]


def test_mode_js_exists():
    assert _MODE_JS.is_file(), "interaction-mode.js must exist"


def test_setmode_push_is_awaited():
    # The commit funnel must await the /set-mode POST's outcome, not
    # fire-and-forget it, before it can gate the local visuals on the result.
    assert re.search(r"await\s+rebuildStreamClient\.setMode\s*\(", _commit_fn_body()), (
        "commitInteractionMode must await rebuildStreamClient.setMode(...) so it can "
        "gate the local mode commit on the server's ACK"
    )


def test_new_mode_visuals_commit_is_ordered_after_the_awaited_push():
    # The NEW mode's _applyModeVisuals(mode) call (applying the JUST-REQUESTED
    # mode, not the revert-to-prior-mode repaint) must occur textually AFTER
    # the awaited setMode call, so it cannot run before the server has answered.
    body = _commit_fn_body()
    push_idx = body.find("await rebuildStreamClient.setMode(")
    commit_idx = body.find("_applyModeVisuals(_shown)")  # toolsfirst S5: the commit paints the open chat's shown mode (a followed plan mode, else the pick)
    assert push_idx != -1, "the awaited setMode call must exist in commitInteractionMode"
    assert commit_idx != -1, "the new-mode visuals commit _applyModeVisuals(mode) must exist"
    assert push_idx < commit_idx, (
        "_applyModeVisuals(mode) (the new-mode commit) must be ordered AFTER the awaited "
        "setMode push -- ordered before it, the chip can flip before the server has "
        "ACKed (or rejected) the change, which is the exact defect the repro proved"
    )


def test_failed_push_reverts_visuals_and_does_not_reach_the_new_mode_commit():
    # On a failed/absent ACK, the funnel must repaint the mode STILL in effect
    # and return before ever reaching the new-mode commit line.
    body = _commit_fn_body()
    assert re.search(r"_applyModeVisuals\(\s*window\.interactionMode\s*\)", body), (
        "a failed push must repaint the mode still actually in effect "
        "(_applyModeVisuals(window.interactionMode)) inside commitInteractionMode"
    )
    revert_idx = body.find("_applyModeVisuals(window.interactionMode)")
    return_idx = body.find("return false;", revert_idx)
    commit_idx = body.find("_applyModeVisuals(_shown)")  # toolsfirst S5: the commit paints the open chat's shown mode (a followed plan mode, else the pick)
    assert revert_idx != -1 and return_idx != -1 and commit_idx != -1
    assert revert_idx < return_idx < commit_idx, (
        "a failed push must revert-repaint and RETURN before the new-mode commit line "
        "-- it must never fall through to _applyModeVisuals(mode) after reverting"
    )


def test_failed_push_surfaces_a_visible_error_not_a_silent_flip():
    body = _commit_fn_body()
    assert re.search(r"showToast\([^)]*'error'\)", body), (
        "a failed push must surface a VISIBLE error toast inside commitInteractionMode "
        "-- never a silent local flip (the exact defect: the picker showed 'bypass' "
        "while the server kept running 'auto', with no visible sign of the mismatch)"
    )


def test_gate_is_scoped_to_an_actually_live_turn():
    # A mode switch with no active turn (state.isStreaming false) has no
    # server-side mode to diverge from and must not be blocked on a network
    # round trip -- the gate must be conditioned on state.isStreaming, not
    # unconditional (an unconditional gate would regress idle mode-switch UX).
    body = _commit_fn_body()
    assert "state.isStreaming" in body, (
        "the 2xx-gate must be scoped to an ACTUALLY-live turn (state.isStreaming) -- "
        "an idle mode switch has nothing to ACK against and must commit as before"
    )
