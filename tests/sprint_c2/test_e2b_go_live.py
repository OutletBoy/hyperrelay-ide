"""C2 Slice E2b source-introspection tripwires for the go-live flip. No JS test
runner; these lock the frontend force-stamp removal + the backend registry mode-wiring."""
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_DISPATCHER = _ROOT / "js" / "services" / "engine_dispatcher.js"
_CONTROLLER = _ROOT / "js" / "features" / "streaming" / "stream-controller.js"
_STREAM = _ROOT / "server" / "routes" / "engine_rebuild_stream.py"
_PARSER = _ROOT / "server" / "routes" / "stream_request_parser.py"


def test_dispatcher_no_force_stamp():
    s = _DISPATCHER.read_text(encoding="utf-8")
    # The unconditional Rebuild force-stamp is gone; the backend decides approval per mode now.
    assert "auto_approve = true" not in s, "force-stamp must be removed"


def test_controller_does_not_send_auto_approve():
    s = _CONTROLLER.read_text(encoding="utf-8")
    assert "auto_approve:" not in s, "frontend must not derive/send auto_approve (backend owns it)"
    assert "interaction_mode:" in s, "interaction_mode must still be sent"


def test_both_registries_pass_live_mode():
    stream = _STREAM.read_text(encoding="utf-8")
    parser = _PARSER.read_text(encoding="utf-8")
    # Execution-side: the seeded canonical mode flows into the registry.
    assert "mode=seeded_mode" in stream, "execution registry must pass the seeded mode"
    # Offered-side: the normalized request mode flows into the registry.
    assert "mode=offered_mode" in parser, "offered registry must pass the normalized mode"
