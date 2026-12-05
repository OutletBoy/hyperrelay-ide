"""Slice D -- mode transport (pure plumbing, inert). Seeds mode_state from the request;
adds /set-mode. No gating is activated (force-stamp + registry untouched)."""
from pathlib import Path

import pytest

from server.engine_rebuild import mode_state
from server.routes.stream_request_parser import _seed_session_mode, _resolve_session_id

_ROOT = Path(__file__).resolve().parents[2]
_CLIENT_JS = _ROOT / "js" / "services" / "rebuild_stream_client.js"


@pytest.fixture(autouse=True)
def _clean():
    mode_state._reset_for_tests()
    yield
    mode_state._reset_for_tests()


def test_seed_reads_interaction_mode_and_normalizes():
    data = {"session_id": "s1", "interaction_mode": "semiauto"}
    returned = _seed_session_mode(data)
    sid = _resolve_session_id(data)
    assert returned == "semi_auto"                  # normalized (Slice A)
    assert mode_state.get_mode(sid) == "semi_auto"


def test_seed_absent_mode_defaults_to_code():
    data = {"session_id": "s2"}                      # no interaction_mode
    assert _seed_session_mode(data) == "code"
    assert mode_state.get_mode(_resolve_session_id(data)) == "code"


def test_seed_keys_on_resolve_session_id():
    # The seed must use the SAME id the dispatcher + /set-mode + /stop resolve.
    data = {"session_id": "abc", "interaction_mode": "strict_chat"}
    _seed_session_mode(data)
    assert mode_state.get_mode(_resolve_session_id(data)) == "strict_chat"


# ---------------------------------------------------------------------------
# Task 2: /api/engine-rebuild/set-mode route (live changes)
# ---------------------------------------------------------------------------

def test_set_mode_route_updates_broker(monkeypatch):
    # Mirror the existing engine_rebuild route test's fake handler + read_json_body seam.
    # The load-bearing behavior: _post_set_mode resolves the session id the same way /stop does
    # and writes the normalized mode into the broker.
    # C2 F3 evolution (ADR-029): 'bypass' now REQUIRES an explicit consent field
    # (_apply_set_mode), so this generic broker-update tripwire uses 'auto' -- a mode with
    # no consent precondition -- to keep proving the generic path. The bypass-consent
    # contract itself is covered by tests/sprint_c2/test_f3_route_consent.py. The mock also
    # gains the status kwarg the route now always passes to send_json_response.
    import server.routes.engine_rebuild as er
    body = {"session_id": "live1", "interaction_mode": "auto"}
    captured = {}
    monkeypatch.setattr(er, "read_json_body", lambda h: body)
    monkeypatch.setattr(er, "send_json_response", lambda h, payload, status=200: captured.update(payload))
    er._post_set_mode(handler=object())
    sid = _resolve_session_id(body)
    assert mode_state.get_mode(sid) == "auto"
    assert captured == {"mode": "auto"}


# ---------------------------------------------------------------------------
# Task 3: frontend client setMode + endpoint (static tripwire -- no JS runner)
# ---------------------------------------------------------------------------

def test_client_defines_set_mode_endpoint_and_method():
    """Static guard: rebuild_stream_client.js must define the /set-mode endpoint constant
    and a setMode(...) method that POSTs interaction_mode. Mirrors the project's static-JS
    DRIFT-guard convention (no JS test runner). If the endpoint string or the client method
    is renamed, this and the server route must move in lockstep."""
    src = _CLIENT_JS.read_text(encoding="utf-8")
    assert "REBUILD_SET_MODE_ENDPOINT = '/api/engine-rebuild/set-mode'" in src
    assert "setMode(" in src, "the client must expose a setMode method"
    assert "interaction_mode" in src, "setMode must POST the interaction_mode field"


# ---------------------------------------------------------------------------
# Task 4: live-mode governs even under yolo_mode (force-stamp ELIMINATED, ADR-065)
# ---------------------------------------------------------------------------

def test_seeded_mode_gates_even_with_yolo_mode_config():
    # ADR-065 (2026-07-20): the yolo_mode force-stamp short-circuit is ELIMINATED. The former
    # "inertness contract" (yolo_mode=True blanket-promotes, mode_state ignored) is INVERTED: even
    # with the yolo_mode config set, apply_yolo now consults the LIVE mode, so a normally-carded
    # EXECUTE tool CARDS in strict_chat. This is the documented Slice-D endpoint -- the frontend
    # force-stamp was already removed; this removes the engine's last blanket-promote path.
    import tempfile
    from server.engine_rebuild.permission_engine import (
        PermissionEngine, SessionPermConfig, PermissionDecision, PermissionTier,
    )
    class _Fake:
        name = "bash"; requires_approval = False
        def is_read_only(self, p): return False
    eng = PermissionEngine(SessionPermConfig(working_dir=tempfile.mkdtemp(), yolo_mode=True))
    mode_state.set_mode("s", "strict_chat")                  # most restrictive
    out = eng.apply_yolo(PermissionDecision(PermissionTier.ASK_USER, "x"),
                         tool=_Fake(), session_id="s")
    assert out.tier is PermissionTier.ASK_USER             # live mode gates -> the stamp is inert now
