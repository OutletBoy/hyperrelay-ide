"""Unit tests for the revert_confirm_token registry module.

Coverage axes:
  - issue_confirm_token returns a non-empty unique string and stores an entry
  - consume_confirm_token returns the original payload and removes the entry
  - replay (consume twice on the same token) returns None on the second call
  - cross-session replay (issue under session A, consume with session B) returns None
  - TTL expiry purges entries older than CONFIRM_TOKEN_TTL_SECONDS
  - lazy GC fires on issue and on consume
  - payload is shallow-copied at issue time (caller mutation does not bleed)
  - registry isolation across diagnostic _clear_registry calls

These tests pin time.time when TTL behavior is asserted so the suite stays
deterministic. The module's two diagnostic helpers (_clear_registry and
_registry_size) are exercised directly because they participate in the
between-test fixture used by the broader revert route suite.
"""

from __future__ import annotations

import pytest

from server.routes import revert_confirm_token as rct
from server.routes.revert_confirm_token import (
    CONFIRM_TOKEN_TTL_SECONDS,
    _clear_registry,
    _registry_size,
    consume_confirm_token,
    issue_confirm_token,
)


@pytest.fixture(autouse=True)
def _reset_registry():
    """Empty the registry around every test; the module is process-singleton state."""
    _clear_registry()
    yield
    _clear_registry()


# ---------------------------------------------------------------------------
# Issuance + lookup
# ---------------------------------------------------------------------------


class TestIssueConfirmToken:
    def test_returns_non_empty_string(self):
        token = issue_confirm_token({"scope": "card"}, "session-A")
        assert isinstance(token, str)
        assert token  # non-empty

    def test_two_issues_return_distinct_tokens(self):
        a = issue_confirm_token({"scope": "card"}, "session-A")
        b = issue_confirm_token({"scope": "card"}, "session-A")
        assert a != b

    def test_registry_grows_on_issue(self):
        assert _registry_size() == 0
        issue_confirm_token({"scope": "card"}, "session-A")
        assert _registry_size() == 1
        issue_confirm_token({"scope": "fork"}, "session-A")
        assert _registry_size() == 2

    def test_payload_shallow_copied_at_issue(self):
        """Mutating the caller's payload after issue must not alter the stored copy."""
        payload = {"scope": "card", "card_op_id": "op-1"}
        token = issue_confirm_token(payload, "session-A")
        payload["scope"] = "fork"  # caller mutates after issue
        recovered = consume_confirm_token(token, "session-A")
        assert recovered == {"scope": "card", "card_op_id": "op-1"}


# ---------------------------------------------------------------------------
# Consumption semantics: single-use, session-scoped, body-bound
# ---------------------------------------------------------------------------


class TestConsumeConfirmToken:
    def test_consume_returns_payload_and_removes_entry(self):
        token = issue_confirm_token({"scope": "rewind", "at_message_index": 3}, "session-A")
        payload = consume_confirm_token(token, "session-A")
        assert payload == {"scope": "rewind", "at_message_index": 3}
        assert _registry_size() == 0

    def test_consume_twice_returns_none_second_time(self):
        token = issue_confirm_token({"scope": "card"}, "session-A")
        first = consume_confirm_token(token, "session-A")
        second = consume_confirm_token(token, "session-A")
        assert first is not None
        assert second is None

    def test_unknown_token_returns_none(self):
        result = consume_confirm_token("not-a-real-token", "session-A")
        assert result is None

    def test_session_mismatch_returns_none_and_does_not_leak_payload(self):
        token = issue_confirm_token({"scope": "card"}, "session-A")
        wrong = consume_confirm_token(token, "session-B")
        assert wrong is None

    def test_session_mismatch_pops_entry(self):
        """Defense-in-depth: a wrong-session consume removes the entry to prevent
        a subsequent right-session consume from succeeding (the original semantics
        of the token-keyed dict pop-then-validate ordering)."""
        token = issue_confirm_token({"scope": "card"}, "session-A")
        consume_confirm_token(token, "session-B")  # pops + rejects
        retry = consume_confirm_token(token, "session-A")
        assert retry is None


# ---------------------------------------------------------------------------
# TTL expiry + lazy GC
# ---------------------------------------------------------------------------


class TestTokenTTL:
    def test_token_within_ttl_window_consumes_normally(self, monkeypatch):
        """A token issued at T=100 and consumed at T=120 (TTL=30) is still valid."""
        clock = {"now": 100.0}
        monkeypatch.setattr(rct.time, "time", lambda: clock["now"])
        token = issue_confirm_token({"scope": "card"}, "session-A")
        clock["now"] = 100.0 + CONFIRM_TOKEN_TTL_SECONDS - 1
        payload = consume_confirm_token(token, "session-A")
        assert payload == {"scope": "card"}

    def test_token_past_ttl_window_is_purged(self, monkeypatch):
        """A token issued at T=100 and consumed at T=131 (TTL=30) is gone."""
        clock = {"now": 100.0}
        monkeypatch.setattr(rct.time, "time", lambda: clock["now"])
        token = issue_confirm_token({"scope": "card"}, "session-A")
        clock["now"] = 100.0 + CONFIRM_TOKEN_TTL_SECONDS + 1
        payload = consume_confirm_token(token, "session-A")
        assert payload is None

    def test_lazy_gc_fires_on_issue(self, monkeypatch):
        """Issuing a fresh token should sweep stale entries from the registry."""
        clock = {"now": 100.0}
        monkeypatch.setattr(rct.time, "time", lambda: clock["now"])
        stale = issue_confirm_token({"scope": "card"}, "session-A")
        assert _registry_size() == 1
        clock["now"] = 100.0 + CONFIRM_TOKEN_TTL_SECONDS + 5
        # Issuing a new token at a time past the stale token's TTL should purge it.
        fresh = issue_confirm_token({"scope": "fork"}, "session-A")
        assert _registry_size() == 1  # stale evicted, fresh present
        # Confirm the fresh token still works and the stale is gone.
        assert consume_confirm_token(stale, "session-A") is None
        assert consume_confirm_token(fresh, "session-A") == {"scope": "fork"}

    def test_lazy_gc_fires_on_consume(self, monkeypatch):
        """Consuming any token should sweep stale entries first."""
        clock = {"now": 100.0}
        monkeypatch.setattr(rct.time, "time", lambda: clock["now"])
        token_a = issue_confirm_token({"scope": "card"}, "session-A")
        clock["now"] = 100.0 + 5
        token_b = issue_confirm_token({"scope": "fork"}, "session-A")
        assert _registry_size() == 2
        clock["now"] = 100.0 + CONFIRM_TOKEN_TTL_SECONDS + 1  # past TTL for A, not B
        # Consuming token_b should sweep token_a as a side effect.
        result = consume_confirm_token(token_b, "session-A")
        assert result == {"scope": "fork"}
        # token_a is now both purged AND would be invalid anyway.
        assert _registry_size() == 0


# ---------------------------------------------------------------------------
# Multi-session isolation
# ---------------------------------------------------------------------------


class TestMultiSessionIsolation:
    def test_two_sessions_can_hold_distinct_tokens_simultaneously(self):
        token_a = issue_confirm_token({"scope": "card"}, "session-A")
        token_b = issue_confirm_token({"scope": "fork"}, "session-B")
        assert _registry_size() == 2
        # Each session can consume its own token; cross-session consume returns None.
        assert consume_confirm_token(token_a, "session-B") is None
        assert consume_confirm_token(token_b, "session-A") is None
        # After cross-session attempts both entries are gone (pop-then-validate).
        assert _registry_size() == 0
