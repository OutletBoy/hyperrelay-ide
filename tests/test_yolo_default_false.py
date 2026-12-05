"""
SB-1.5 -- yolo_mode default reversal tests.

Covers Lead Architect 2026-04-23 adjudication axis 2.2:
yolo_mode NEVER defaults True; user consent requires an explicit UI
action (chat-mode "Auto" dropdown) or a deliberate operator config entry.

Absorbs SB-3.25 anti-coverage fix per the G6 paired-commit rule.
The cited test name (test_parse_stream_request_respects_explicit_auto_approve_false)
did not exist in the tree; these tests are a fresh positive-assertion
write that satisfies the G6 spirit (the passing suite defends correct
behavior, not the defect).

Test matrix:
    (a) absent auto_approve + no config.json      -> yolo_mode=False
    (b) explicit auto_approve=True in request     -> yolo_mode=True
    (c) explicit auto_approve=False in request    -> yolo_mode=False
    (d) config agentic_auto_approve=True          -> yolo_mode=True  (operator override honored)
    (e) config missing + no request field         -> yolo_mode=False
"""

import sys
import tempfile
import json
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock

# ---------------------------------------------------------------------------
# Module-level fixture: load engine_rebuild_stream in isolation
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).parent.parent


class _FakeSessionPermConfig:
    """Stub for SessionPermConfig that records each instantiation."""
    _last_instance = None

    def __init__(self, working_dir: str = "", yolo_mode: bool = False, **kwargs):
        self.working_dir = working_dir
        self.yolo_mode = yolo_mode
        _FakeSessionPermConfig._last_instance = self

    def __repr__(self):
        return (
            f"_FakeSessionPermConfig("
            f"working_dir={self.working_dir!r}, yolo_mode={self.yolo_mode!r})"
        )


class _FakeAgentLoopConfig:
    """Flexible stub -- accepts every keyword arg parse_stream_request supplies."""
    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)


def _build_fake_state():
    state = MagicMock()
    state.relay_dir = None
    state.chats_dir = tempfile.mkdtemp()
    state.active_project_root = tempfile.mkdtemp()
    state.get_active_project_root = None
    am = MagicMock()
    am.get_active_agent.return_value = {
        "provider": "anthropic",
        "model": "claude-3-sonnet",
        "api_key": "test-key",
        "name": "Test Agent",
        "current_role_id": "default",
    }
    state.get_agent_manager.return_value = am
    return state


# ---------------------------------------------------------------------------
# Real-module import
#
# stream_request_parser / engine_rebuild_stream import standalone (their dep
# chain is intra-engine_rebuild), so the modules are imported directly. The
# fake config classes above are substituted per-call via patch.object in
# _parse(), which auto-restores -- nothing is written to sys.modules, so this
# module cannot leak stub state into any later test.
# ---------------------------------------------------------------------------

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from server.routes import stream_request_parser as _PARSER_MOD  # noqa: E402
from server.routes import engine_rebuild_stream as _STREAM_MOD  # noqa: E402

_parse_stream_request = _STREAM_MOD.parse_stream_request
_load_yolo_mode = _PARSER_MOD._load_yolo_mode  # lives in parser module after K2 decomposition


# ---------------------------------------------------------------------------
# Shared request fixture
# ---------------------------------------------------------------------------

_BASE_REQUEST = {
    "message": "ping",
    "provider": "anthropic",
    "model": "claude-3-sonnet",
    "api_key": "test-key",
}


def _parse(data: dict):
    """Call parse_stream_request with a fresh fake state patch.

    Patches state in both the stream module and the parser module because
    parse_stream_request and _load_yolo_mode live in stream_request_parser.py
    after the K2 decomposition -- patching only _STREAM_MOD.state would not
    reach the callable's own module namespace.
    """
    fake_state = _build_fake_state()
    with patch.object(_STREAM_MOD, "state", fake_state), \
         patch.object(_PARSER_MOD, "state", fake_state), \
         patch.object(_PARSER_MOD, "AgentLoopConfig", _FakeAgentLoopConfig), \
         patch.object(_PARSER_MOD, "SessionPermConfig", _FakeSessionPermConfig), \
         patch.object(_PARSER_MOD, "build_session_registry", lambda *a, **kw: {}):
        return _parse_stream_request(data), fake_state


def _last_yolo() -> bool:
    """Read yolo_mode from the most recently constructed SessionPermConfig."""
    inst = _FakeSessionPermConfig._last_instance
    assert inst is not None, "SessionPermConfig was never constructed"
    return inst.yolo_mode


# ---------------------------------------------------------------------------
# (a) absent auto_approve + no config.json -> yolo_mode=False
# ---------------------------------------------------------------------------

def test_absent_auto_approve_no_config_yields_false():
    """
    When no auto_approve field is present in the request and the relay config
    is absent, the session must hold yolo_mode=False.  Axis 2.2 binding.
    """
    _FakeSessionPermConfig._last_instance = None
    (cfg, _, err), state = _parse(dict(_BASE_REQUEST))
    assert err is None, f"parse_stream_request returned error: {err}"
    assert _last_yolo() is False


# ---------------------------------------------------------------------------
# (b) explicit auto_approve=True -> yolo_mode=True
# ---------------------------------------------------------------------------

def test_explicit_auto_approve_true_yields_true():
    """
    An explicit auto_approve=True in the request body (the UI stamping Auto mode)
    must be honored -- yolo_mode=True for that session.
    """
    _FakeSessionPermConfig._last_instance = None
    (cfg, _, err), state = _parse(dict(_BASE_REQUEST, auto_approve=True))
    assert err is None, f"parse_stream_request returned error: {err}"
    assert _last_yolo() is True


# ---------------------------------------------------------------------------
# (c) explicit auto_approve=False -> yolo_mode=False
# ---------------------------------------------------------------------------

def test_explicit_auto_approve_false_yields_false():
    """
    An explicit auto_approve=False in the request body must keep yolo_mode=False.
    This covers the case where the UI sends the field explicitly to disable auto.
    """
    _FakeSessionPermConfig._last_instance = None
    (cfg, _, err), state = _parse(dict(_BASE_REQUEST, auto_approve=False))
    assert err is None, f"parse_stream_request returned error: {err}"
    assert _last_yolo() is False


# ---------------------------------------------------------------------------
# (d) config.json agentic_auto_approve=true -> yolo_mode=True (operator override)
# ---------------------------------------------------------------------------

def test_config_agentic_auto_approve_true_yields_true():
    """
    When relay/config.json sets agentic_auto_approve=true, _load_yolo_mode must
    return True -- the operator override must be honored even though the default
    is now False.
    """
    with tempfile.TemporaryDirectory() as relay_dir:
        Path(relay_dir, "config.json").write_text(
            json.dumps({"feature_flags": {"agentic_auto_approve": True}})
        )
        fake_state = MagicMock()
        fake_state.relay_dir = relay_dir
        # _load_yolo_mode lives in stream_request_parser.py after K2 decomposition;
        # patch its own module's state, not engine_rebuild_stream.py's.
        with patch.object(_PARSER_MOD, "state", fake_state):
            result = _load_yolo_mode()
    assert result is True


# ---------------------------------------------------------------------------
# (e) config missing + no request field -> yolo_mode=False  (except-branch default)
# ---------------------------------------------------------------------------

def test_missing_config_and_no_request_field_yields_false():
    """
    When the relay config is inaccessible AND the request carries no auto_approve
    field, the except branch in _load_yolo_mode must return False.
    This is the axis 2.2 core assertion: the absent-config default is False.
    """
    fake_state = MagicMock()
    fake_state.relay_dir = "/nonexistent_relay_dir_sb15_test"
    # _load_yolo_mode lives in stream_request_parser.py after K2 decomposition;
    # patch its own module's state, not engine_rebuild_stream.py's.
    with patch.object(_PARSER_MOD, "state", fake_state):
        result = _load_yolo_mode()
    assert result is False
