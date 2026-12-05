# tests/sprint12.8/test_web_search_delegate_offering.py
"""Route-level offering tripwire. webfinish H3: every seat that can call a tool is
offered web_search, delegate or not; a claude_code seat is offered none of ours."""
from server.engine_rebuild.web_search_gate import strip_disabled_web_search
from server.engine_rebuild.web_search_delegate import should_offer_web_search


TOOLS = ("file_read", "web_search", "bash")


def _offered(record, can_call_tools=True):
    return strip_disabled_web_search(
        TOOLS, should_offer_web_search(record, can_call_tools)
    )


def test_capable_keeps_web_search():
    assert "web_search" in _offered({"provider": "anthropic"})


def test_incapable_no_delegate_keeps_web_search():
    assert "web_search" in _offered({"provider": "deepseek"})


def test_claude_code_seat_strips_web_search():
    assert "web_search" not in _offered({"provider": "claude_code"})


def test_cannot_call_tools_strips_web_search():
    assert "web_search" not in _offered({"provider": "deepseek"}, False)
