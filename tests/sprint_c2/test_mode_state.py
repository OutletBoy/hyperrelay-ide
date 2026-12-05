"""Slice A -- mode_state live broker. Structural clone of plan_mode_state."""
import pytest

from server.engine_rebuild import mode_state


@pytest.fixture(autouse=True)
def _clean():
    mode_state._reset_for_tests()
    yield
    mode_state._reset_for_tests()


def test_get_mode_defaults_to_code_when_unset():
    assert mode_state.get_mode("sess-never-set") == "code"


def test_set_then_get_roundtrips():
    mode_state.set_mode("s1", "bypass")
    assert mode_state.get_mode("s1") == "bypass"


def test_set_normalizes_legacy_token():
    returned = mode_state.set_mode("s1", "semiauto")
    assert returned == "semi_auto"
    assert mode_state.get_mode("s1") == "semi_auto"


def test_set_unknown_token_stores_safe_default():
    mode_state.set_mode("s1", "bogus")
    assert mode_state.get_mode("s1") == "code"


def test_sessions_are_independent():
    mode_state.set_mode("a", "strict_chat")
    mode_state.set_mode("b", "bypass")
    assert mode_state.get_mode("a") == "strict_chat"
    assert mode_state.get_mode("b") == "bypass"


def test_clear_removes_only_that_session():
    mode_state.set_mode("a", "chat")
    mode_state.set_mode("b", "code")
    assert mode_state.clear("a") is True
    assert mode_state.get_mode("a") == "code"   # back to default
    assert mode_state.get_mode("b") == "code"   # untouched
    assert mode_state.clear("a") is False       # already gone


def test_set_overwrites_live():
    mode_state.set_mode("s1", "strict_chat")
    mode_state.set_mode("s1", "bypass")          # live mid-stream change
    assert mode_state.get_mode("s1") == "bypass"
