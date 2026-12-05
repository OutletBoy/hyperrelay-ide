"""Sprint 12.7 Failure-Persistence backend tripwires.

Covers the three backend surfaces:

  Task 1: _persist_error_entry helper schema + append-not-overwrite contract.
  Task 3: chat_history_loader.load_chat_history filter contract.
  Task 5: per-provider _translate_messages translators do not leak role='error'
          entries into the outbound LLM conversation context.

Run with:
    py -m pytest tests/sprint12.7/test_failure_persistence_backend.py -v
"""
from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

import pytest

from server.core.chat_io import load_chat_messages


# ---------------------------------------------------------------------------
# Task 1: _persist_error_entry helper
# ---------------------------------------------------------------------------

def test_persist_error_entry_writes_role_error_shape():
    """An LLM-call failure persists as a chat-history JSON entry with
    role='error' + error_payload. The message field carries a
    human-readable summary. id/timestamp/sender follow the existing
    schema conventions used by assistant entries.
    """
    from server.routes.chat_history_writer import _persist_error_entry

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "test_chat.json"
        chat_path.write_text(json.dumps([
            {
                "id": "msg_user_001",
                "sender": "User",
                "message": "Hi",
                "timestamp": "2026-05-22T12:00:00.000Z",
                "target": "gemini-3-flash-test",
            }
        ]), encoding="utf-8")

        error_payload = {
            "code": "HTTP_403",
            "status": 403,
            "message": "API_KEY_SERVICE_BLOCKED",
            "severity": "persistent",
            "retryable": False,
            "classified_at": "2026-05-22T12:00:01.500Z",
        }

        _persist_error_entry(
            chat_path=chat_path,
            sender="Gemini 3 Flash Test",
            target="gemini-3-flash-test",
            error_payload=error_payload,
        )

        entries = load_chat_messages(chat_path)[1]
        assert len(entries) == 2, "expected user msg + error entry"
        err_entry = entries[1]
        assert err_entry["role"] == "error"
        assert err_entry["error_payload"] == error_payload
        assert err_entry["sender"] == "Gemini 3 Flash Test"
        assert err_entry["target"] == "gemini-3-flash-test"
        assert err_entry["id"].startswith("msg_")
        assert "timestamp" in err_entry
        assert "API_KEY_SERVICE_BLOCKED" in err_entry["message"]


def test_persist_error_entry_preserves_partial_assistant_entry():
    """Critical Pre-Condition 3: when a partial assistant entry already
    exists (HOTFIX-tau per-chunk incremental persistence), the error
    entry MUST be APPENDED AFTER it, not overwrite or tombstone it.
    Revert affordances depend on the partial entry's tool_use blocks
    remaining intact (LA verbatim 2026-05-22).
    """
    from server.routes.chat_history_writer import _persist_error_entry

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "partial_chat.json"
        chat_path.write_text(json.dumps([
            {
                "id": "msg_user_001",
                "sender": "User",
                "message": "Edit foo.py",
                "target": "claude-sonnet-4-6-test",
                "turn_id": 1,
            },
            {
                "id": "msg_partial_002",
                "role": "assistant",
                "sender": "Claude",
                "author": "Claude",
                "agent_id": "claude-sonnet-4-6-test",
                "target": "claude-sonnet-4-6-test",
                "content": [
                    {"type": "text", "text": "Editing foo.py..."},
                    {"type": "tool_use", "id": "toolu_abc", "name": "Edit",
                     "input": {"path": "foo.py", "old": "x", "new": "y"}},
                ],
                "completed": False,
                "turn_id": 2,
            },
        ]), encoding="utf-8")

        _persist_error_entry(
            chat_path=chat_path,
            sender="Claude",
            target="claude-sonnet-4-6-test",
            error_payload={
                "code": "STREAM_DISCONNECT",
                "status": None,
                "message": "stream interrupted mid-response",
                "severity": "transient",
                "retryable": True,
                "classified_at": "2026-05-22T12:00:05.000Z",
            },
        )

        entries = load_chat_messages(chat_path)[1]
        assert len(entries) == 3, "user + partial assistant + error -- partial preserved"
        assert entries[1]["id"] == "msg_partial_002"
        assert entries[1]["role"] == "assistant"
        assert entries[1]["completed"] is False
        # tool_use intact for the revert affordance
        tool_uses = [p for p in entries[1]["content"] if p.get("type") == "tool_use"]
        assert len(tool_uses) == 1
        assert tool_uses[0]["id"] == "toolu_abc"
        # error entry appended AFTER the partial
        assert entries[2]["role"] == "error"
        assert entries[2]["turn_id"] == 3, "error entry advances turn_id past the partial"


def test_delete_error_entry_removes_role_error_by_id():
    """The Dismiss-button backing: _delete_error_entry strips the
    matching role='error' entry from the chat file so subsequent
    pollHistory rebuilds do not re-mount the dismissed card.
    """
    from server.routes.chat_history_writer import (
        _delete_error_entry,
        _persist_error_entry,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "delete_test.json"
        chat_path.write_text(json.dumps([
            {"id": "msg_user", "sender": "User", "message": "Hi",
             "role": "user", "turn_id": 1},
        ]), encoding="utf-8")

        error_entry = _persist_error_entry(
            chat_path=chat_path,
            sender="Gemini",
            target="gemini-3-flash",
            error_payload={
                "code": "CLIENT_ERROR", "status": 403,
                "message": "blocked", "severity": "persistent",
                "retryable": False, "classified_at": "2026-05-22T00:00:00Z",
            },
        )
        assert error_entry["role"] == "error"
        err_id = error_entry["id"]

        # Pre-delete: file has user + error
        entries_before = load_chat_messages(chat_path)[1]
        assert len(entries_before) == 2
        assert any(e.get("role") == "error" for e in entries_before)

        # Delete: returns True (found + removed)
        assert _delete_error_entry(chat_path, err_id) is True

        # Post-delete: only the user entry remains
        entries_after = load_chat_messages(chat_path)[1]
        assert len(entries_after) == 1
        assert entries_after[0]["id"] == "msg_user"
        assert not any(e.get("role") == "error" for e in entries_after)


def test_delete_error_entry_only_removes_role_error_entries():
    """Safety guard: _delete_error_entry MUST NOT remove entries that
    happen to share an id but are NOT role='error'. Without this guard,
    the /api/chat/dismiss-error surface could be repurposed to delete
    arbitrary chat entries (user / assistant / ide_event) which would
    bypass the revert + preview discipline that chat_mutations owns.
    """
    from server.routes.chat_history_writer import _delete_error_entry

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "safety_test.json"
        chat_path.write_text(json.dumps([
            {"id": "msg_user", "sender": "User", "message": "Hi",
             "role": "user", "turn_id": 1},
            {"id": "msg_assistant", "role": "assistant", "sender": "Gemini",
             "content": [{"type": "text", "text": "Hello"}],
             "completed": True, "turn_id": 2},
        ]), encoding="utf-8")

        # Attempt to delete the assistant entry via the error-dismiss path
        assert _delete_error_entry(chat_path, "msg_assistant") is False
        # Attempt to delete the user entry
        assert _delete_error_entry(chat_path, "msg_user") is False

        # File unchanged
        entries = load_chat_messages(chat_path)[1]
        assert len(entries) == 2
        assert entries[0]["id"] == "msg_user"
        assert entries[1]["id"] == "msg_assistant"


def test_delete_error_entry_idempotent():
    """Re-dismissing an already-deleted entry is a no-op (returns False)."""
    from server.routes.chat_history_writer import (
        _delete_error_entry,
        _persist_error_entry,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "idempotent_test.json"
        chat_path.write_text(json.dumps([]), encoding="utf-8")

        err = _persist_error_entry(
            chat_path=chat_path,
            sender="Gemini",
            target="gemini-3-flash",
            error_payload={"code": "CLIENT_ERROR", "status": 403,
                           "message": "x", "severity": "persistent",
                           "retryable": False, "classified_at": "z"},
        )
        err_id = err["id"]

        assert _delete_error_entry(chat_path, err_id) is True
        # Second call: entry already gone -> False, no exception
        assert _delete_error_entry(chat_path, err_id) is False
        assert _delete_error_entry(chat_path, "msg_nonexistent_id") is False


def test_dismiss_error_route_registered_in_chat_handler():
    """Tier B static-text tripwire: the POST handler dispatch in
    chat.py routes /api/chat/dismiss-error to _post_dismiss_error.
    """
    src = Path("server/routes/chat.py").read_text(encoding="utf-8")
    assert "/api/chat/dismiss-error" in src, (
        "expected /api/chat/dismiss-error route path in chat.py"
    )
    assert "_post_dismiss_error" in src, (
        "expected _post_dismiss_error handler function in chat.py"
    )
    # The handler must call _delete_error_entry (the only legal way
    # to mutate the chat file from this surface).
    assert "_delete_error_entry" in src


def test_persist_error_entry_creates_chat_when_missing():
    """No prior chat file (Case A: error on first chunk; key rejected
    immediately): _persist_error_entry creates the file with a single
    error entry. Atomic write semantics preserved.
    """
    from server.routes.chat_history_writer import _persist_error_entry

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "fresh_chat.json"
        assert not chat_path.exists()

        _persist_error_entry(
            chat_path=chat_path,
            sender="Gemini 3 Flash",
            target="gemini-3-flash",
            error_payload={
                "code": "CLIENT_ERROR",
                "status": 401,
                "message": "Invalid API key",
                "severity": "persistent",
                "retryable": False,
                "classified_at": "2026-05-22T12:01:00.000Z",
            },
        )

        assert chat_path.exists()
        entries = load_chat_messages(chat_path)[1]
        assert len(entries) == 1
        assert entries[0]["role"] == "error"
        assert entries[0]["turn_id"] == 1


# ---------------------------------------------------------------------------
# Task 2: error classification + wire-up tripwires
# ---------------------------------------------------------------------------

def test_classify_error_payload_extracts_http_403():
    """A provider error carrying status_code=403 classifies as
    CLIENT_ERROR / persistent / not retryable per the frontend
    classifyError schema.
    """
    from server.routes.engine_rebuild_stream import _classify_error_payload

    class _MockResponse:
        status_code = 403

    class _ProviderError(Exception):
        def __init__(self, msg: str) -> None:
            super().__init__(msg)
            self.response = _MockResponse()

    payload = _classify_error_payload(_ProviderError("API_KEY_SERVICE_BLOCKED"))

    assert payload["code"] == "CLIENT_ERROR"
    assert payload["status"] == 403
    assert payload["severity"] == "persistent"
    assert payload["retryable"] is False
    assert "API_KEY_SERVICE_BLOCKED" in payload["message"]
    assert "classified_at" in payload


def test_classify_error_payload_classifies_429_rate_limit():
    """HTTP 429 maps to RATE_LIMIT / transient / retryable."""
    from server.routes.engine_rebuild_stream import _classify_error_payload

    class _RateLimit(Exception):
        status_code = 429

    payload = _classify_error_payload(_RateLimit("Rate limit hit"))

    assert payload["code"] == "RATE_LIMIT"
    assert payload["severity"] == "transient"
    assert payload["retryable"] is True
    assert payload["status"] == 429


def test_classify_error_payload_falls_back_for_network_errors():
    """Errors with no HTTP status but with network-flavored messages
    classify as NETWORK_TIMEOUT / transient / retryable.
    """
    from server.routes.engine_rebuild_stream import _classify_error_payload

    payload = _classify_error_payload(
        ConnectionError("Connection timed out after 30s")
    )

    assert payload["code"] == "NETWORK_TIMEOUT"
    assert payload["severity"] == "transient"
    assert payload["retryable"] is True
    assert payload["status"] is None


def test_engine_rebuild_stream_imports_persist_error_entry():
    """Tier B static-text tripwire: confirm the wire-up is present in
    engine_rebuild_stream.py. The except branch must reach
    _persist_error_entry with classified error_payload.
    """
    src = Path("server/routes/engine_rebuild_stream.py").read_text(
        encoding="utf-8"
    )
    assert "_persist_error_entry" in src, (
        "engine_rebuild_stream.py must import _persist_error_entry"
    )
    assert "_classify_error_payload" in src, (
        "engine_rebuild_stream.py must define + use _classify_error_payload"
    )
    # The wire-up must live inside the Exception catch branch in
    # handle_stream. Verify the marker is present near the catch.
    assert "_persist_error_entry(" in src
    assert "error_payload=" in src


def test_run_sse_loop_persists_on_turn_error_yield():
    """ROOT-CAUSE FIX (live smoke 2026-05-22): agent_runner yields
    TurnError events (it does NOT raise them; see agent_runner.py
    lines 103-105 + 116 + 171 + 205 + vertex_stream.py 237/274/305 +
    turn_handler.py 179-181 which catches+yields). The persistence
    hook MUST live in run_sse_loop's event-dispatch loop where the
    TurnError event is encountered, not in handle_stream's
    `except Exception` backstop (which only catches RAISED
    exceptions). Tier B static-text tripwire on the run_sse_loop
    TurnError branch.
    """
    src = Path("server/routes/engine_rebuild_stream.py").read_text(
        encoding="utf-8"
    )
    # TurnError must be imported alongside the other stream_events.
    assert "TurnError" in src, "engine_rebuild_stream must import TurnError"
    # The run_sse_loop event-dispatch chain must include a TurnError
    # branch that calls _persist_error_entry -- since keypool-c1f item 8
    # (pin moved on purpose: run_sse_loop shrank) through the one helper
    # _persist_error, which both failure paths share.
    pattern = re.compile(
        r"isinstance\(event,\s*TurnError\)[\s\S]{0,400}?_persist_error\("
    )
    assert pattern.search(src), (
        "run_sse_loop must persist via _persist_error_entry when it "
        "encounters a yielded TurnError event (the live failure path)"
    )
    helper = re.search(r"def _persist_error\([\s\S]{0,1500}?_persist_error_entry\(", src)
    assert helper, "_persist_error must save through _persist_error_entry"


def test_classify_error_payload_handles_turn_error_429():
    """A TurnError carrying a 429-bearing message classifies as
    RATE_LIMIT / transient / retriable per the TurnError-aware
    classification branch.
    """
    from server.engine_rebuild.stream_events import TurnError
    from server.routes.engine_rebuild_stream import _classify_error_payload

    turn_err = TurnError(
        code="client_error",
        message="429 Too Many Requests -- daily quota exceeded",
        retriable=True,
    )
    payload = _classify_error_payload(turn_err)

    assert payload["code"] == "RATE_LIMIT"
    assert payload["severity"] == "transient"
    assert payload["retryable"] is True
    assert payload["status"] == 429
    assert "429" in payload["message"]


def test_classify_error_payload_handles_turn_error_server_error():
    """TurnError with code='server_error' maps to SERVER_ERROR /
    transient regardless of whether an HTTP status is extractable.
    """
    from server.engine_rebuild.stream_events import TurnError
    from server.routes.engine_rebuild_stream import _classify_error_payload

    turn_err = TurnError(
        code="server_error",
        message="Internal server error",
        retriable=True,
    )
    payload = _classify_error_payload(turn_err)

    assert payload["code"] == "SERVER_ERROR"
    assert payload["severity"] == "transient"
    assert payload["retryable"] is True


# ---------------------------------------------------------------------------
# Task 3: chat_history_loader filter
# ---------------------------------------------------------------------------

def test_loader_filters_error_entries_by_default():
    """The loader returns ONLY non-error entries by default. role='error'
    entries are present in the JSON file but filtered out of the
    list returned for LLM context construction.
    """
    from server.engine_rebuild.chat_history_loader import load_chat_history

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "test_chat.json"
        chat_path.write_text(json.dumps([
            {"id": "msg_1", "sender": "User", "message": "Hi", "role": "user"},
            {"id": "msg_2", "sender": "Gemini", "message": "Hello", "role": "assistant"},
            {"id": "msg_3", "sender": "Gemini", "message": "ERROR",
             "role": "error", "error_payload": {"code": "HTTP_403"}},
            {"id": "msg_4", "sender": "User", "message": "Try again", "role": "user"},
        ]), encoding="utf-8")

        entries = load_chat_history(chat_path)

        ids = [e["id"] for e in entries]
        assert ids == ["msg_1", "msg_2", "msg_4"], (
            "loader must exclude role='error' entries from LLM context"
        )


def test_loader_includes_errors_when_requested():
    """When exclude_errors=False, the loader returns ALL entries,
    including role='error'. Used by frontend-facing reads that need
    error cards to render in the chat UI.
    """
    from server.engine_rebuild.chat_history_loader import load_chat_history

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "test_chat.json"
        chat_path.write_text(json.dumps([
            {"id": "msg_1", "sender": "User", "message": "Hi", "role": "user"},
            {"id": "msg_2", "sender": "Gemini", "message": "ERROR",
             "role": "error", "error_payload": {"code": "HTTP_403"}},
        ]), encoding="utf-8")

        entries = load_chat_history(chat_path, exclude_errors=False)

        assert len(entries) == 2
        assert entries[1]["role"] == "error"


def test_loader_legacy_entries_without_role_pass_through():
    """Pre-Sprint-12.7-Failure-Persistence chat files do NOT have a
    role field on every entry. The loader treats absent-role as
    non-error (preserves backwards compat with existing chats).
    """
    from server.engine_rebuild.chat_history_loader import load_chat_history

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "legacy_chat.json"
        chat_path.write_text(json.dumps([
            {"id": "msg_1", "sender": "User", "message": "Hi"},
            {"id": "msg_2", "sender": "Gemini", "message": "Hello"},
        ]), encoding="utf-8")

        entries = load_chat_history(chat_path)
        assert len(entries) == 2, (
            "legacy entries without 'role' must pass through "
            "(no role field is NOT 'role == error')"
        )


def test_loader_returns_empty_list_for_missing_file():
    """Missing chat file is a clean empty-history case, not an error."""
    from server.engine_rebuild.chat_history_loader import load_chat_history

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "does_not_exist.json"
        entries = load_chat_history(chat_path)
        assert entries == []


# ---------------------------------------------------------------------------
# Task 5: section14 multi-provider filter audit (per-provider tripwires)
# ---------------------------------------------------------------------------
# Audit finding: ``server/routes/stream_request_parser._load_chat_history``
# (the single LLM-context entry point) routes through
# ``chat_history_loader.load_chat_history(..., exclude_errors=True)``. All
# 6 active provider stream modules receive ``context.messages`` from that
# loader, so the single-point-of-filter contract is satisfied symmetrically.
#
# The tripwires below exercise the loader -> translator pipeline for each
# provider's history-translator surface, asserting that by the time the
# per-provider translator runs, role='error' entries are absent. This
# matches the production contract; the standalone-translator behavior on
# an unfiltered mixed list is out of scope because production never feeds
# unfiltered history to a translator.


def _seed_mixed_chat(chat_path: Path) -> None:
    """Write a chat file with user / assistant / error / user entries.

    Used by every per-provider pipeline tripwire so the seeded JSON
    matches the production schema (sender + role + content fields).
    """
    chat_path.write_text(json.dumps([
        {"id": "m1", "sender": "User", "message": "Hi",
         "role": "user", "content": "Hi"},
        {"id": "m2", "sender": "Gemini", "author": "Gemini",
         "agent_id": "gemini-3-flash-test",
         "role": "assistant", "content": "Hello"},
        {"id": "m3", "sender": "Gemini", "role": "error",
         "message": "ERROR",
         "error_payload": {"code": "HTTP_403"},
         "content": "ERROR"},
        {"id": "m4", "sender": "User", "message": "Retry",
         "role": "user", "content": "Retry"},
    ]), encoding="utf-8")


def test_google_stream_pipeline_excludes_role_error():
    """End-to-end: chat_history_loader -> google_stream._translate_messages.
    The Gemini contents[] payload must contain no role='error' entries
    after the loader's exclude_errors=True filter runs.
    """
    from server.engine_rebuild.chat_history_loader import load_chat_history
    from server.engine_rebuild.google_stream import _translate_messages

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "pipeline.json"
        _seed_mixed_chat(chat_path)

        loaded = load_chat_history(chat_path)
        contents = _translate_messages(tuple(loaded))

        assert not any(
            e.get("role") == "error" for e in loaded
        ), "loader must strip role='error' before the translator"
        roles = [getattr(c, "role", None) for c in contents]
        assert all(r in ("user", "model") for r in roles), (
            f"google_stream contents must be user/model only: {roles}"
        )
        # user + assistant + user; error filtered out by the loader
        assert len(contents) == 3


def test_vertex_stream_pipeline_excludes_role_error():
    """End-to-end: chat_history_loader -> vertex_stream._translate_messages.
    Mirrors the google_stream contract on the Vertex AI deployment path.
    """
    from server.engine_rebuild.chat_history_loader import load_chat_history
    from server.engine_rebuild.vertex_stream import _translate_messages

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "pipeline.json"
        _seed_mixed_chat(chat_path)

        loaded = load_chat_history(chat_path)
        contents = _translate_messages(tuple(loaded))

        # vertex_stream emits dicts with 'role' keys (REST shape) vs
        # google_stream's Content objects (SDK shape). Handle both.
        for entry in contents:
            if isinstance(entry, dict):
                assert entry.get("role") != "error"
            else:
                assert getattr(entry, "role", None) != "error"


def test_anthropic_stream_pipeline_excludes_role_error():
    """End-to-end: chat_history_loader -> anthropic stream input.
    anthropic_stream passes context.messages directly to the SDK
    (no _translate_messages function). The loader filter is the
    only required defense.
    """
    from server.engine_rebuild.chat_history_loader import load_chat_history

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "pipeline.json"
        _seed_mixed_chat(chat_path)

        loaded = load_chat_history(chat_path)
        for msg in loaded:
            assert msg.get("role") != "error", (
                "anthropic_stream sees the loader's output directly; "
                "role='error' must never reach the Messages API"
            )


def test_openai_stream_pipeline_excludes_role_error():
    """End-to-end: chat_history_loader -> openai_compat_history surface.
    openai_compat_history powers openai / deepseek / xai. The loader
    filter blocks role='error' before any provider-specific translator
    in the openai-compat family.
    """
    from server.engine_rebuild.chat_history_loader import load_chat_history

    with tempfile.TemporaryDirectory() as tmpdir:
        chat_path = Path(tmpdir) / "pipeline.json"
        _seed_mixed_chat(chat_path)

        loaded = load_chat_history(chat_path)
        # No role='error' reaches the openai-compat translator.
        assert not any(msg.get("role") == "error" for msg in loaded)


def test_stream_request_parser_routes_through_loader():
    """The canonical LLM-context entry point
    ``stream_request_parser._load_chat_history`` MUST route raw reads
    through ``chat_history_loader.load_chat_history`` so the single-
    point-of-filter contract holds symmetrically across all providers.

    Tier B static-text tripwire: verify the import + call exist.
    """
    src = Path("server/routes/stream_request_parser.py").read_text(
        encoding="utf-8"
    )
    assert "from server.engine_rebuild.chat_history_loader import load_chat_history" in src, (
        "stream_request_parser must import load_chat_history "
        "from chat_history_loader"
    )
    assert "load_chat_history(chat_path" in src, (
        "stream_request_parser._load_chat_history must call the loader"
    )
