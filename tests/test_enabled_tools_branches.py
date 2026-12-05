"""
SB-3.26 -- enabled_tools absent-branch test.

Covers Cluster 8 V2 finding A-V2-3: Branch (4) of parse_stream_request's
enabled_tools handling -- request body omits the field entirely -- had zero
direct test coverage before this SB.

The four logical branches for enabled_tools inside parse_stream_request are:

    (1) populated list  -- explicit non-empty list of tool names present
    (2) mixed list      -- list with valid and invalid tool names present
    (3) empty list []   -- explicit "no tools this turn" present
    (4) field absent    -- 'enabled_tools' key not present in request body  <-- THIS SB

Branches (1)-(3) share the same source line (``tuple(data["enabled_tools"])``).
Branch (4) hits the else path (``tuple(registry.keys())``).  Only branch (4)
is in scope for SB-3.26; branches (1)-(3) are out of scope -- if they lack
coverage, that is a separate Open Item logged in the handback.

Architectural binding (chi defect, closed 2026-04-23 by Lead Architect
adjudication, running-todo lines 1066-1080):

    Default-to-all-tools (``enabled_tools = tuple(registry.keys())`` when the
    frontend omits the key) is ENDORSED architectural intent, not a security
    drift.  Security posture is owned by the permission_engine approval tier,
    not by withholding tool schemas.  The absent-branch default SHALL be full
    registered-tool capability.

This test exercises parse_stream_request end-to-end through the real
stream_request_parser module load (no source-string grep; real callable,
real branch traversal) and asserts on the actually-constructed
compilation_config kwargs -- the same anti-coverage discipline as
tests/test_yolo_default_false.py, whose harness this file mirrors.

Assertion design -- Option B (populated registry):
    A registry stub with two named fake tools (``alpha``, ``beta``) is
    substituted via patch so that the absent-branch produces
    ``tuple({"alpha": ..., "beta": ...}.keys()) == ("alpha", "beta")``.
    The test asserts ``set(cfg.compilation_config.enabled_tools) == {"alpha", "beta"}``,
    confirming that the endorsed full-capability default is reached for both
    tools.  Using set comparison avoids dict insertion-order dependence while
    still verifying both names are present.
"""

import sys
import tempfile
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock

# ---------------------------------------------------------------------------
# Module-level harness: mirrors test_yolo_default_false.py pattern exactly
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).parent.parent


class _FakeSessionPermConfig:
    """Stub for SessionPermConfig -- records each instantiation."""
    _last_instance = None

    def __init__(self, working_dir: str = "", yolo_mode: bool = False, **kwargs):
        self.working_dir = working_dir
        self.yolo_mode = yolo_mode
        _FakeSessionPermConfig._last_instance = self


class _FakePromptCompilationConfig:
    """Stub for PromptCompilationConfig -- captures every constructor kwarg as an attr.

    The real PromptCompilationConfig is a dataclass; the stub must expose the same
    attribute surface so assertions on compilation_config.enabled_tools work correctly.
    Using MagicMock() for the class would NOT work: MagicMock captures kwargs in
    .call_args but does NOT expose them as attributes on the returned instance.
    """
    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)


class _FakeAgentLoopConfig:
    """Flexible stub -- captures every keyword arg parse_stream_request supplies."""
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

# ---------------------------------------------------------------------------
# Stub tool factory for Option B populated-registry tests
# ---------------------------------------------------------------------------

class _FakeTool:
    """Minimal tool stub satisfying the _tool_to_schema interface.

    _tool_to_schema accesses:
        - tool.name          (attribute, must be a string)
        - tool.description() (method, must return a string)
        - tool.input_schema()(method, must return a dict)
    """
    def __init__(self, name: str):
        self.name = name

    def description(self) -> str:
        return f"Stub tool {self.name}"

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}


def _make_populated_registry(*names: str) -> dict:
    """Return a registry dict keyed by tool name, values are _FakeTool instances."""
    return {name: _FakeTool(name) for name in names}


# ---------------------------------------------------------------------------
# Shared base request fixture
# ---------------------------------------------------------------------------

_BASE_REQUEST = {
    "message": "ping",
    "provider": "anthropic",
    "model": "claude-3-sonnet",
    "api_key": "test-key",
}


def _parse(data: dict, registry: dict | None = None):
    """Call parse_stream_request with optional registry override.

    Patches state in both modules (stream + parser) so that both the
    parse_stream_request callable and _load_yolo_mode reach the same fake state.
    Optionally patches build_session_registry on the parser module to inject a
    custom registry for tests that need a populated tool set.
    """
    fake_state = _build_fake_state()
    _registry = registry if registry is not None else {}
    with patch.object(_STREAM_MOD, "state", fake_state), \
         patch.object(_PARSER_MOD, "state", fake_state), \
         patch.object(_PARSER_MOD, "AgentLoopConfig", _FakeAgentLoopConfig), \
         patch.object(_PARSER_MOD, "PromptCompilationConfig", _FakePromptCompilationConfig), \
         patch.object(_PARSER_MOD, "SessionPermConfig", _FakeSessionPermConfig), \
         patch.object(_PARSER_MOD, "build_session_registry", lambda *a, **kw: _registry):
        result = _parse_stream_request(data)
    return result, fake_state


# ---------------------------------------------------------------------------
# Branch (4) -- field absent: default to tuple(registry.keys())
# ---------------------------------------------------------------------------

def test_parse_stream_request_defaults_enabled_tools_to_registry_keys_when_field_absent():
    """
    Branch (4): when the request body omits ``enabled_tools`` entirely,
    parse_stream_request sets compilation_config.enabled_tools to the full
    set of keys in the session registry -- tuple(registry.keys()).

    LA-ratified architectural intent (chi defect closed 2026-04-23, running-todo
    lines 1066-1080): the absent-branch default IS full registered-tool
    capability.  Security gating lives in the permission_engine approval tier,
    not in the tool-registration layer.  This test pins that endorsed semantic
    with a populated registry so the assertion is meaningful beyond a trivial
    empty-tuple match.

    Assertion design: Option B (populated registry).
    Registry stub provides two named fake tools ("alpha", "beta").  Branch (4)
    executes ``enabled_tool_names = tuple(registry.keys())``, yielding a
    2-element tuple.  The test asserts
    ``set(compilation_config.enabled_tools) == {"alpha", "beta"}``
    to confirm both names are present without depending on dict insertion order.

    This test exercises parse_stream_request end-to-end via a real module load
    (not a source-string grep, not a stub-only mock return).  The assertion
    target is the actually-constructed compilation_config object captured through
    the _FakeAgentLoopConfig.compilation_config attribute chain.

    Anti-coverage discipline mirrors tests/test_yolo_default_false.py.
    SB-3.26 -- Cluster 8 V2 finding A-V2-3.
    """
    populated_registry = _make_populated_registry("alpha", "beta")
    request_without_enabled_tools = dict(_BASE_REQUEST)
    # Deliberately omit 'enabled_tools' key to exercise branch (4).
    assert "enabled_tools" not in request_without_enabled_tools

    (loop_cfg, _, err), _ = _parse(
        request_without_enabled_tools,
        registry=populated_registry,
    )

    assert err is None, f"parse_stream_request returned unexpected error: {err}"

    # compilation_config is captured as a kwarg on the _FakeAgentLoopConfig.
    # Its enabled_tools attribute holds the names tuple assigned by branch (4).
    compilation_config = loop_cfg.compilation_config
    assert compilation_config is not None, (
        "loop_config.compilation_config was not set -- harness wiring issue"
    )

    actual_names = compilation_config.enabled_tools
    assert set(actual_names) == {"alpha", "beta"}, (
        f"Branch (4) absent-field default should resolve to all registry keys. "
        f"Expected {{'alpha', 'beta'}}, got {set(actual_names)!r}. "
        f"Endorsed chi behavior: tuple(registry.keys()) when field is absent."
    )
    # Also confirm the tuple length matches the registry size exactly.
    assert len(actual_names) == 2, (
        f"Expected exactly 2 tool names (one per registry entry), got {len(actual_names)}"
    )
