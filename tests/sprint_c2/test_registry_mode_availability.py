"""Slice C -- AXIS-1 mode-aware tool availability. Asserts the filter effect on the core,
always-enabled tier tools (file_read=READ, bash=EXECUTE, web_search=NET_READ, web_fetch=NET_EGRESS).
Relay + benign passthrough is guaranteed structurally by is_tool_available (covered in Slice A's
test_is_tool_available_fail_closed); the registry just calls it."""
import tempfile

from server.engine_rebuild.tool_registry import build_session_registry
from server.engine_rebuild.permission_engine import SessionPermConfig


def _names(mode=None):
    cfg = SessionPermConfig(working_dir=tempfile.mkdtemp(), yolo_mode=False)
    reg = (build_session_registry(cfg) if mode is None
           else build_session_registry(cfg, mode=mode))
    return set(reg.keys())


def test_strict_chat_excludes_all_tier_tools():
    n = _names("strict_chat")
    for tool in ("file_read", "glob", "grep", "bash", "powershell", "repl",
                 "web_search", "web_fetch", "file_write", "file_edit"):
        assert tool not in n, tool


def test_chat_has_read_and_net_read_not_edit_or_execute():
    n = _names("chat")
    assert "file_read" in n and "grep" in n and "web_search" in n
    assert "bash" not in n and "file_write" not in n and "web_fetch" not in n  # web_fetch=NET_EGRESS


def test_web_chat_has_web_search_only_among_the_core():
    n = _names("web_chat")
    assert "web_search" in n
    assert "file_read" not in n and "bash" not in n and "web_fetch" not in n


def test_code_has_every_core_tier_tool():
    n = _names("code")
    for tool in ("file_read", "bash", "web_search", "web_fetch", "file_write"):
        assert tool in n, tool


def test_default_mode_is_code_full_availability():
    # Legacy callers pass no mode -> full availability (non-breaking).
    assert _names(None) == _names("code")


def test_unknown_mode_normalizes_to_code():
    assert _names("bogus") == _names("code")
