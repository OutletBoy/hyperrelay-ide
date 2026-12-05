"""C2 Slice F3 -- /api/engine-rebuild/set-mode BYPASS consent-field tripwires.

Oracle: docs/superpowers/plans/2026-07-03-c2-slice-f3-bypass.md sec.0 point 4 +
the spec (2026-06-27-c2-mode-system-design.md) sec.6 honest-framing note.

Contract: a POST to /set-mode with interaction_mode == 'bypass' MUST carry an
explicit consent field whose value is the typed confirm word ('bypass'); absent
or mismatched -> 400 with a NAMED error and the mode is NOT set. EVERY other mode
is unchanged (no consent field required). HONEST FRAMING (binding for docs +
review): this is API-contract EXPLICITNESS on a single-user local app -- NOT a
security wall against the user's own curl (the user can always send the word).
It mirrors the per-entry consent modal the UI shows and is disclosed like the
egress speed-bump + the repl OS-FS residual: honest, never papered over.

Subject: server.routes.engine_rebuild._apply_set_mode -- the pure validator
extracted from _post_set_mode (mirrors compile_and_serialize) so the tripwires run
without an HTTP handler.
"""
import pytest

from server.engine_rebuild import mode_state
from server.routes.engine_rebuild import _apply_set_mode


@pytest.fixture(autouse=True)
def _reset_mode_state():
    mode_state._reset_for_tests()
    yield
    mode_state._reset_for_tests()


def test_bypass_without_consent_is_rejected():
    status, body = _apply_set_mode({"session_id": "s1", "interaction_mode": "bypass"})
    assert status == 400, f"bypass with NO consent field MUST be rejected (400); got {status} {body}."
    assert body.get("error"), "the 400 MUST carry a named error field."
    assert mode_state.get_mode("s1") != "bypass", "a rejected bypass MUST NOT set the mode."


def test_bypass_with_mismatched_consent_is_rejected():
    status, body = _apply_set_mode(
        {"session_id": "s1", "interaction_mode": "bypass", "consent": "yes"})
    assert status == 400, f"bypass with a MISMATCHED consent word MUST be rejected; got {status}."
    assert body.get("error"), "the 400 MUST carry a named error field."
    assert mode_state.get_mode("s1") != "bypass"


def test_bypass_with_correct_consent_is_accepted():
    status, body = _apply_set_mode(
        {"session_id": "s1", "interaction_mode": "bypass", "consent": "bypass"})
    assert status == 200, f"bypass WITH the typed consent word MUST be accepted; got {status} {body}."
    assert body.get("mode") == "bypass", "the accepted response MUST echo the canonical mode."
    assert mode_state.get_mode("s1") == "bypass", "the accepted bypass MUST be set in mode_state."


def test_bypass_consent_is_case_sensitive_exact():
    ok_status, _ = _apply_set_mode(
        {"session_id": "s2", "interaction_mode": "bypass", "consent": "bypass"})
    bad_status, _ = _apply_set_mode(
        {"session_id": "s3", "interaction_mode": "bypass", "consent": "BYPASS"})
    assert ok_status == 200, "the exact confirm word 'bypass' MUST be accepted."
    assert bad_status == 400, "a case-mismatched consent ('BYPASS') MUST be rejected (exact match)."


def test_other_modes_need_no_consent():
    for mode in ["code", "auto", "chat", "plan"]:
        mode_state._reset_for_tests()
        status, body = _apply_set_mode({"session_id": "s1", "interaction_mode": mode})
        assert status == 200, f"{mode} MUST NOT require a consent field; got {status} {body}."
        assert body.get("mode"), f"{mode} set-mode MUST return the canonical mode."
        assert body.get("error") is None, f"{mode} MUST NOT error on a consent-less set-mode."
