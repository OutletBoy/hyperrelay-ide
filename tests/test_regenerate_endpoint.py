"""Unit tests for the Rebuild engine /regenerate-{preview,execute} routes (Sprint 12.6 Slice 7).

Covers the Regenerate end-to-end backend surface that pairs with the MRT pill
click on the last AI message:

  * /api/engine-rebuild/revert/regenerate-preview
      - happy-path returns 200 with records + aggregate + confirm_token.
      - validation rejects missing session_id / chat_file / ai_message_index.
      - ai_message_index out-of-range returns 400.
      - chat file missing returns 400.

  * /api/engine-rebuild/revert/regenerate-execute
      - happy-path reverts files + truncates the chat to drop the AI turn,
        returns 200 with reverted_count + new_history_length.
      - validation rejects missing confirm_token.
      - stale or absent token returns 409 stale_confirm_token.
      - token issued for a non-regenerate scope returns 409.
      - body/payload mismatch returns 409.

Tests follow the pattern in test_fork_route.py + test_rebuild_revert_route.py
(raw _StubHandler dispatch against engine_rebuild_revert.handle_post). Each
test runs against the process-singleton EditLog under an isolated session_id
that tears down via reset_session on exit.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from unittest import mock

import pytest

from server.engine_rebuild.edit_log import (
    FileEditRecord,
    compute_content_hash,
    get_default_edit_log,
)
from server.core.chat_io import load_chat_messages
from server.routes import engine_rebuild_revert
from server.routes import engine_rebuild_revert_core
from server.routes import engine_rebuild_revert_regenerate
from server.routes.engine_rebuild_revert import (
    REGENERATE_EXECUTE_PATH,
    REGENERATE_PREVIEW_PATH,
)


# ---------------------------------------------------------------------------
# Test helpers (mirror tests/test_fork_route.py + test_rebuild_revert_route.py)
# ---------------------------------------------------------------------------


class _StubHandler:
    """Minimal stand-in for the HTTP handler the route dispatcher hands us."""

    def __init__(self, body: bytes) -> None:
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = BytesIO(body)
        self.wfile = BytesIO()
        self.status: int | None = None
        self._sent_headers: list[tuple[str, str]] = []
        self._headers_ended = False

    def send_response(self, status: int) -> None:
        self.status = status

    def send_header(self, name: str, value: str) -> None:
        self._sent_headers.append((name, value))

    def end_headers(self) -> None:
        self._headers_ended = True

    @property
    def body(self) -> dict:
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _make_handler(payload: dict) -> _StubHandler:
    return _StubHandler(json.dumps(payload).encode("utf-8"))


def _write_chat(chats_dir: Path, filename: str, messages: list) -> Path:
    path = chats_dir / filename
    path.write_text(json.dumps(messages, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def _make_message(
    *, role: str, text: str, msg_index: int, when: datetime,
) -> dict:
    return {
        "id": f"msg_{msg_index:06d}",
        "role": role,
        "content": [{"type": "text", "text": text}],
        "timestamp": when.isoformat(),
        "turn_id": msg_index,
    }


def _seed_edit_record(
    *,
    session_id: str,
    path: str,
    pre_content: str,
    post_content: str,
    when: datetime,
    is_create: bool = False,
) -> FileEditRecord:
    record = FileEditRecord(
        edit_id=uuid.uuid4().hex,
        session_id=session_id,
        timestamp_iso=when.isoformat(),
        path=path,
        operation="edit" if not is_create else "write",
        pre_content=pre_content,
        pre_content_hash=compute_content_hash(pre_content),
        post_content_hash=compute_content_hash(post_content),
        is_create=is_create,
    )
    get_default_edit_log().record(record)
    return record


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def isolated_session() -> str:
    sid = f"slice7-regen-{uuid.uuid4().hex}"
    yield sid
    get_default_edit_log().reset_session(sid)


@pytest.fixture
def isolated_chats_dir(tmp_path: Path):
    target = tmp_path / "chats"
    target.mkdir()
    # Regenerate handlers resolve _resolve_chats_dir in the _regenerate leaf
    # (Sprint 12.8 decompose); patch where the handler looks the name up.
    with mock.patch.object(
        engine_rebuild_revert_regenerate, "_resolve_chats_dir", return_value=str(target)
    ):
        yield target


@pytest.fixture
def isolated_working_dir(tmp_path: Path):
    target = tmp_path / "workspace"
    target.mkdir()
    # _resolve_working_dir is not consumed by the Regenerate handlers (only by
    # _handle_execute in the _execute leaf); this fixture's patch is inert for
    # regenerate flows. Patch the definition home (_core) so the attribute
    # exists and the patch stays globally inert.
    with mock.patch.object(
        engine_rebuild_revert_core, "_resolve_working_dir", return_value=str(target)
    ):
        yield target


# ---------------------------------------------------------------------------
# Happy path: preview + execute together
# ---------------------------------------------------------------------------


def test_regenerate_preview_returns_records_and_token(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
    tmp_path: Path,
) -> None:
    """Preview classifies the AI-turn files and issues a confirm_token."""
    # Chat: user (t0) -> assistant (t1). Regenerate targets the assistant
    # message at index 1; only records with timestamp >= t1 are in scope.
    t0 = datetime(2026, 5, 14, 12, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(seconds=2)
    messages = [
        _make_message(role="user", text="please write foo.py", msg_index=0, when=t0),
        _make_message(role="assistant", text="here is foo.py", msg_index=1, when=t1),
    ]
    _write_chat(isolated_chats_dir, "chat-a.json", messages)

    # File: pre-existing, modified by the AI turn at t1+0.5s.
    target_file = isolated_working_dir / "foo.py"
    target_file.write_text("AI-written content\n", encoding="utf-8")
    _seed_edit_record(
        session_id=isolated_session,
        path=str(target_file),
        pre_content="pre-edit baseline\n",
        post_content="AI-written content\n",
        when=t1 + timedelta(milliseconds=500),
    )

    handler = _make_handler({
        "session_id": isolated_session,
        "chat_file": "chat-a.json",
        "ai_message_index": 1,
    })

    handled = engine_rebuild_revert.handle_post(handler, REGENERATE_PREVIEW_PATH)
    assert handled is True
    assert handler.status == 200
    body = handler.body
    assert body["ok"] is True
    assert body["ai_message_index"] == 1
    assert isinstance(body["confirm_token"], str) and body["confirm_token"]
    assert isinstance(body["records"], list)
    assert isinstance(body["aggregate"], dict)
    # The single in-scope file is classified as revertable.
    assert len(body["records"]) == 1
    rec = body["records"][0]
    assert rec["path"] == str(target_file)
    assert rec["status"] == "revertable"
    assert rec["action"] == "restore"
    assert isinstance(rec["diff_stats"], dict)


def test_regenerate_execute_reverts_files_and_truncates_chat(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """End-to-end: preview -> execute reverts disk + truncates chat at AI msg."""
    t0 = datetime(2026, 5, 14, 12, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(seconds=2)
    messages = [
        _make_message(role="user", text="please update bar.py", msg_index=0, when=t0),
        _make_message(role="assistant", text="updated bar.py", msg_index=1, when=t1),
    ]
    chat_path = _write_chat(isolated_chats_dir, "chat-b.json", messages)

    target_file = isolated_working_dir / "bar.py"
    target_file.write_text("AI-modified version\n", encoding="utf-8")
    _seed_edit_record(
        session_id=isolated_session,
        path=str(target_file),
        pre_content="original version\n",
        post_content="AI-modified version\n",
        when=t1 + timedelta(milliseconds=500),
    )

    preview_handler = _make_handler({
        "session_id": isolated_session,
        "chat_file": "chat-b.json",
        "ai_message_index": 1,
    })
    engine_rebuild_revert.handle_post(preview_handler, REGENERATE_PREVIEW_PATH)
    assert preview_handler.status == 200
    confirm_token = preview_handler.body["confirm_token"]

    execute_handler = _make_handler({
        "session_id": isolated_session,
        "chat_file": "chat-b.json",
        "ai_message_index": 1,
        "confirm_token": confirm_token,
    })
    handled = engine_rebuild_revert.handle_post(execute_handler, REGENERATE_EXECUTE_PATH)
    assert handled is True
    assert execute_handler.status == 200
    body = execute_handler.body
    assert body["ok"] is True
    assert body["reverted_count"] == 1
    assert body["failed_count"] == 0
    # Chat truncated to retain only the user message (index 0).
    assert body["new_history_length"] == 1
    assert body["ai_message_index"] == 1

    # File rolled back to the recorded pre_content.
    assert target_file.read_text(encoding="utf-8") == "original version\n"
    # Chat file on disk: the assistant message at index 1 was truncated
    # away and a composite ide_event row was appended at the tail, so the
    # persisted shape is [user_msg, regenerate_ide_event]. The returned
    # new_history_length tracks the post-truncate retained count (1), not
    # the post-append on-disk count (2). The ide_event row carries
    # ide_event_type="regenerate" so consumers can distinguish it from
    # the discarded assistant turn.
    persisted = load_chat_messages(chat_path)[1]
    assert isinstance(persisted, list)
    assert len(persisted) == 2
    assert persisted[0]["role"] == "user"
    assert persisted[1].get("ide_event_type") == "regenerate"


def test_regenerate_execute_drift_skips_and_reports(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """Track-3 S6b: a file the user edited out-of-band DRIFTS -> skipped (NOT
    clobbered) + reported in skipped_drifted; reverted_count excludes it and
    failed_count is 0 (protection, not failure). Mutant: the old folded model
    returned failed_count == 1."""
    t0 = datetime(2026, 6, 20, 12, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(seconds=2)
    messages = [
        _make_message(role="user", text="please update bar.py", msg_index=0, when=t0),
        _make_message(role="assistant", text="updated bar.py", msg_index=1, when=t1),
    ]
    _write_chat(isolated_chats_dir, "chat-drift.json", messages)

    target_file = isolated_working_dir / "bar.py"
    _seed_edit_record(
        session_id=isolated_session,
        path=str(target_file),
        pre_content="original version\n",
        post_content="ai version\n",
        when=t1 + timedelta(milliseconds=500),
    )
    # USER edits out-of-band: on-disk != post_content -> DRIFT.
    target_file.write_text("user hand-edit\n", encoding="utf-8")

    preview_handler = _make_handler({
        "session_id": isolated_session,
        "chat_file": "chat-drift.json",
        "ai_message_index": 1,
    })
    engine_rebuild_revert.handle_post(preview_handler, REGENERATE_PREVIEW_PATH)
    assert preview_handler.status == 200
    confirm_token = preview_handler.body["confirm_token"]

    execute_handler = _make_handler({
        "session_id": isolated_session,
        "chat_file": "chat-drift.json",
        "ai_message_index": 1,
        "confirm_token": confirm_token,
    })
    engine_rebuild_revert.handle_post(execute_handler, REGENERATE_EXECUTE_PATH)
    assert execute_handler.status == 200
    body = execute_handler.body
    assert body["ok"] is True
    assert body["reverted_count"] == 0
    assert body["failed_count"] == 0                 # MUTANT: old folded model -> 1
    assert body["skipped_drifted_count"] == 1
    assert len(body["skipped_drifted"]) == 1
    assert body["skipped_drifted"][0]["path"].endswith("bar.py")
    assert body["skipped_drifted"][0]["reason"] == "skipped_drifted"
    # No clobber: the user's hand-edit survives on disk.
    assert target_file.read_text(encoding="utf-8") == "user hand-edit\n"


# ---------------------------------------------------------------------------
# Track-3 S6c: chokepoint B -- regenerate PREVIEW drift annotation
# ---------------------------------------------------------------------------


def test_serialize_includes_skip_fields() -> None:
    """The serializer threads will_skip / skip_reason onto the wire dict."""
    from server.routes.engine_rebuild_revert_regenerate import (
        _serialize_regenerate_records,
    )
    from server.engine_rebuild.revert_engine_redux import FileRevertRecord

    r = FileRevertRecord(
        path="x.py", status="revertable", action="restore",
        label=None, diff_stats={"added": 1, "removed": 0},
    )
    r.will_skip = True
    r.skip_reason = "user_edited"
    out = _serialize_regenerate_records([r])
    assert out[0]["will_skip"] is True
    assert out[0]["skip_reason"] == "user_edited"


def test_regenerate_preview_annotates_drifted_file_will_skip(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """A file the user edited out-of-band shows will_skip=True / 'user_edited'
    in the regenerate PREVIEW (advisory; baseline = the most-recent rec's
    post_content_hash -- no oldest-vs-newest hazard at chokepoint B)."""
    t0 = datetime(2026, 6, 21, 12, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(seconds=2)
    messages = [
        _make_message(role="user", text="please update bar.py", msg_index=0, when=t0),
        _make_message(role="assistant", text="updated bar.py", msg_index=1, when=t1),
    ]
    _write_chat(isolated_chats_dir, "chat-b-drift.json", messages)

    target_file = isolated_working_dir / "bar.py"
    # The AI LEFT "ai version\n" -- that hash is the drift baseline.
    _seed_edit_record(
        session_id=isolated_session,
        path=str(target_file),
        pre_content="original version\n",
        post_content="ai version\n",
        when=t1 + timedelta(milliseconds=500),
    )
    # The USER hand-edited the file on disk to DIFFERENT content (out-of-band).
    target_file.write_text("user hand-edit\n", encoding="utf-8")

    handler = _make_handler({
        "session_id": isolated_session,
        "chat_file": "chat-b-drift.json",
        "ai_message_index": 1,
    })
    handled = engine_rebuild_revert.handle_post(handler, REGENERATE_PREVIEW_PATH)
    assert handled is True
    assert handler.status == 200
    records = handler.body["records"]
    rec = next(r for r in records if r["path"] == str(target_file))
    assert rec["will_skip"] is True
    assert rec["skip_reason"] == "user_edited"
    # Drift-protected files do not count toward revert_count.
    assert handler.body["aggregate"]["keep_count"] == 1
    assert handler.body["aggregate"]["revert_count"] == 0


def test_regenerate_preview_clean_file_not_skipped(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """A clean file (disk == the AI's last-left) is NOT skipped: will_skip=False,
    skip_reason=None, and it counts toward revert_count."""
    t0 = datetime(2026, 6, 21, 12, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(seconds=2)
    messages = [
        _make_message(role="user", text="please write foo.py", msg_index=0, when=t0),
        _make_message(role="assistant", text="here is foo.py", msg_index=1, when=t1),
    ]
    _write_chat(isolated_chats_dir, "chat-b-clean.json", messages)

    target_file = isolated_working_dir / "foo.py"
    # On-disk EQUALS the AI's last-left content -> no drift.
    target_file.write_text("AI-written content\n", encoding="utf-8")
    _seed_edit_record(
        session_id=isolated_session,
        path=str(target_file),
        pre_content="pre-edit baseline\n",
        post_content="AI-written content\n",
        when=t1 + timedelta(milliseconds=500),
    )

    handler = _make_handler({
        "session_id": isolated_session,
        "chat_file": "chat-b-clean.json",
        "ai_message_index": 1,
    })
    engine_rebuild_revert.handle_post(handler, REGENERATE_PREVIEW_PATH)
    assert handler.status == 200
    rec = next(r for r in handler.body["records"] if r["path"] == str(target_file))
    assert rec["will_skip"] is False
    assert rec["skip_reason"] is None
    assert handler.body["aggregate"]["keep_count"] == 0
    assert handler.body["aggregate"]["revert_count"] == 1


def test_regenerate_execute_consumes_token_single_use(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """A confirm_token is single-use; a second execute returns 409."""
    t0 = datetime(2026, 5, 14, 12, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(seconds=2)
    messages = [
        _make_message(role="user", text="ping", msg_index=0, when=t0),
        _make_message(role="assistant", text="pong", msg_index=1, when=t1),
    ]
    _write_chat(isolated_chats_dir, "chat-c.json", messages)

    target_file = isolated_working_dir / "x.txt"
    target_file.write_text("post\n", encoding="utf-8")
    _seed_edit_record(
        session_id=isolated_session, path=str(target_file),
        pre_content="pre\n", post_content="post\n",
        when=t1 + timedelta(milliseconds=500),
    )

    preview_handler = _make_handler({
        "session_id": isolated_session, "chat_file": "chat-c.json",
        "ai_message_index": 1,
    })
    engine_rebuild_revert.handle_post(preview_handler, REGENERATE_PREVIEW_PATH)
    confirm_token = preview_handler.body["confirm_token"]

    first = _make_handler({
        "session_id": isolated_session, "chat_file": "chat-c.json",
        "ai_message_index": 1, "confirm_token": confirm_token,
    })
    engine_rebuild_revert.handle_post(first, REGENERATE_EXECUTE_PATH)
    assert first.status == 200

    # Second execute with the SAME token must be refused -- the token was
    # consumed on the first call.
    second = _make_handler({
        "session_id": isolated_session, "chat_file": "chat-c.json",
        "ai_message_index": 1, "confirm_token": confirm_token,
    })
    engine_rebuild_revert.handle_post(second, REGENERATE_EXECUTE_PATH)
    assert second.status == 409
    assert second.body["code"] == "stale_confirm_token"


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_regenerate_preview_missing_session_id_returns_400(
    isolated_chats_dir: Path,
) -> None:
    handler = _make_handler({
        "chat_file": "chat.json",
        "ai_message_index": 1,
    })
    engine_rebuild_revert.handle_post(handler, REGENERATE_PREVIEW_PATH)
    assert handler.status == 400
    assert handler.body["code"] == "validation"
    assert "session_id" in handler.body["error"]


def test_regenerate_preview_missing_chat_file_returns_400(
    isolated_chats_dir: Path,
) -> None:
    handler = _make_handler({
        "session_id": "any",
        "ai_message_index": 1,
    })
    engine_rebuild_revert.handle_post(handler, REGENERATE_PREVIEW_PATH)
    assert handler.status == 400
    assert handler.body["code"] == "validation"
    assert "chat_file" in handler.body["error"]


def test_regenerate_preview_invalid_ai_message_index_returns_400(
    isolated_chats_dir: Path,
) -> None:
    handler = _make_handler({
        "session_id": "any",
        "chat_file": "chat.json",
        "ai_message_index": -1,
    })
    engine_rebuild_revert.handle_post(handler, REGENERATE_PREVIEW_PATH)
    assert handler.status == 400
    assert handler.body["code"] == "validation"
    assert "ai_message_index" in handler.body["error"]


def test_regenerate_preview_ai_message_index_out_of_range_returns_400(
    isolated_session: str,
    isolated_chats_dir: Path,
) -> None:
    t0 = datetime(2026, 5, 14, 12, 0, 0, tzinfo=timezone.utc)
    messages = [_make_message(role="user", text="solo", msg_index=0, when=t0)]
    _write_chat(isolated_chats_dir, "tiny.json", messages)

    handler = _make_handler({
        "session_id": isolated_session,
        "chat_file": "tiny.json",
        "ai_message_index": 99,
    })
    engine_rebuild_revert.handle_post(handler, REGENERATE_PREVIEW_PATH)
    assert handler.status == 400
    assert handler.body["code"] == "ai_message_index_out_of_range"


def test_regenerate_preview_missing_chat_file_on_disk_returns_400(
    isolated_session: str,
    isolated_chats_dir: Path,
) -> None:
    handler = _make_handler({
        "session_id": isolated_session,
        "chat_file": "ghost-chat.json",
        "ai_message_index": 1,
    })
    engine_rebuild_revert.handle_post(handler, REGENERATE_PREVIEW_PATH)
    assert handler.status == 400
    assert handler.body["code"] == "chat_missing"


def test_regenerate_execute_missing_token_returns_400(
    isolated_chats_dir: Path,
) -> None:
    handler = _make_handler({
        "session_id": "any",
        "chat_file": "chat.json",
        "ai_message_index": 1,
    })
    engine_rebuild_revert.handle_post(handler, REGENERATE_EXECUTE_PATH)
    assert handler.status == 400
    assert handler.body["code"] == "validation"
    assert "confirm_token" in handler.body["error"]


def test_regenerate_execute_unknown_token_returns_409(
    isolated_chats_dir: Path,
) -> None:
    handler = _make_handler({
        "session_id": "any",
        "chat_file": "chat.json",
        "ai_message_index": 1,
        "confirm_token": "definitely-not-a-real-token",
    })
    engine_rebuild_revert.handle_post(handler, REGENERATE_EXECUTE_PATH)
    assert handler.status == 409
    assert handler.body["code"] == "stale_confirm_token"


def test_regenerate_execute_rejects_non_regenerate_scope_token(
    isolated_session: str,
    isolated_chats_dir: Path,
) -> None:
    """A token issued via /revert/preview (scope=rewind) cannot redeem a regenerate."""
    t0 = datetime(2026, 5, 14, 12, 0, 0, tzinfo=timezone.utc)
    messages = [
        _make_message(role="user", text="u", msg_index=0, when=t0),
        _make_message(role="assistant", text="a", msg_index=1,
                      when=t0 + timedelta(seconds=1)),
    ]
    _write_chat(isolated_chats_dir, "scope-test.json", messages)

    # Issue a rewind-scoped token via the legacy /revert/preview surface.
    rewind_handler = _make_handler({
        "scope": "rewind",
        "chat_file": "scope-test.json",
        "session_id": isolated_session,
        "at_message_index": 0,
    })
    engine_rebuild_revert.handle_post(rewind_handler, "/api/engine-rebuild/revert/preview")
    assert rewind_handler.status == 200
    rewind_token = rewind_handler.body["confirm_token"]

    # Attempt to redeem the rewind token against the regenerate execute route.
    execute_handler = _make_handler({
        "session_id": isolated_session,
        "chat_file": "scope-test.json",
        "ai_message_index": 1,
        "confirm_token": rewind_token,
    })
    engine_rebuild_revert.handle_post(execute_handler, REGENERATE_EXECUTE_PATH)
    assert execute_handler.status == 409
    assert execute_handler.body["code"] == "stale_confirm_token"


def test_regenerate_execute_rejects_body_payload_mismatch(
    isolated_session: str,
    isolated_chats_dir: Path,
    isolated_working_dir: Path,
) -> None:
    """Execute body fields must match the payload the preview approved."""
    t0 = datetime(2026, 5, 14, 12, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(seconds=2)
    messages = [
        _make_message(role="user", text="u1", msg_index=0, when=t0),
        _make_message(role="assistant", text="a1", msg_index=1, when=t1),
        _make_message(role="user", text="u2", msg_index=2,
                      when=t1 + timedelta(seconds=1)),
        _make_message(role="assistant", text="a2", msg_index=3,
                      when=t1 + timedelta(seconds=2)),
    ]
    _write_chat(isolated_chats_dir, "twin.json", messages)

    preview_handler = _make_handler({
        "session_id": isolated_session,
        "chat_file": "twin.json",
        "ai_message_index": 1,
    })
    engine_rebuild_revert.handle_post(preview_handler, REGENERATE_PREVIEW_PATH)
    assert preview_handler.status == 200
    token = preview_handler.body["confirm_token"]

    # Reuse the token but submit a different ai_message_index. The route
    # must refuse with 409 stale_confirm_token rather than execute against
    # the unapproved target.
    mismatched = _make_handler({
        "session_id": isolated_session,
        "chat_file": "twin.json",
        "ai_message_index": 3,
        "confirm_token": token,
    })
    engine_rebuild_revert.handle_post(mismatched, REGENERATE_EXECUTE_PATH)
    assert mismatched.status == 409
    assert mismatched.body["code"] == "stale_confirm_token"


# ---------------------------------------------------------------------------
# Routing fall-through
# ---------------------------------------------------------------------------


def test_unmatched_path_under_revert_prefix_falls_through() -> None:
    """A made-up path that shares the /revert/ prefix must return False."""
    handler = _make_handler({})
    handled = engine_rebuild_revert.handle_post(
        handler, "/api/engine-rebuild/revert/does-not-exist"
    )
    assert handled is False


# ---------------------------------------------------------------------------
# Track-3 S4 data-loss tripwire: regenerate-execute resolves RELATIVE records
# ---------------------------------------------------------------------------


def test_regenerate_execute_relative_record_reverts_at_root_no_cwd_litter(
    isolated_session: str,
    isolated_chats_dir: Path,
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Track-3 S4 data-loss tripwire (oracle = spec/intent, ADR-022).

    Post-S4 the recorder persists in-root edits PROJECT-RELATIVE. Regenerate-
    execute must resolve that relative key against the active project root
    (via to_target) before classify/disk. EXECUTED MUTANT: with the
    _resolve_regenerate_diff fix reverted, classify_file + execute_revert
    resolve "svc.py" against the server CWD -> the project-root file is NOT
    reverted AND a stray svc.py is written under CWD (the HyperRelay tree).
    With the fix: the file is reverted AT THE PROJECT ROOT and nothing is
    written under CWD.
    """
    import server.engine_rebuild.portable_revert_path as _P
    from server.engine_rebuild.portable_revert_path import to_stored

    proj_root = tmp_path / "proj"
    proj_root.mkdir()
    target = proj_root / "svc.py"
    target.write_text("AI-modified\n", encoding="utf-8")

    # Record stores the move-stable RELATIVE key the live recorder now persists.
    stored, portable = to_stored(str(target), str(proj_root))
    assert stored == "svc.py" and portable is True

    t0 = datetime(2026, 5, 14, 12, 0, 0, tzinfo=timezone.utc)
    t1 = t0 + timedelta(seconds=2)
    messages = [
        _make_message(role="user", text="update svc", msg_index=0, when=t0),
        _make_message(role="assistant", text="updated svc", msg_index=1, when=t1),
    ]
    _write_chat(isolated_chats_dir, "chat-rel.json", messages)
    get_default_edit_log().record(FileEditRecord(
        edit_id=uuid.uuid4().hex,
        session_id=isolated_session,
        timestamp_iso=(t1 + timedelta(milliseconds=500)).isoformat(),
        path=stored,
        path_portable=portable,
        origin_project=None,
        operation="edit",
        pre_content="original\n",
        pre_content_hash=compute_content_hash("original\n"),
        post_content_hash=compute_content_hash("AI-modified\n"),
        is_create=False,
    ))

    # Couple: the relative key resolves against proj_root.
    monkeypatch.setattr(_P, "current_root_and_uuid", lambda: (str(proj_root), "PUID-regen"))

    # Guard surface: a stray svc.py must NEVER appear under the launch CWD.
    cwd_litter = Path.cwd() / "svc.py"
    assert not cwd_litter.exists(), "pre-condition: CWD must be clean of svc.py"

    try:
        preview = _make_handler({
            "session_id": isolated_session,
            "chat_file": "chat-rel.json",
            "ai_message_index": 1,
        })
        engine_rebuild_revert.handle_post(preview, REGENERATE_PREVIEW_PATH)
        assert preview.status == 200
        # Preview resolves the relative key to the CURRENT-ABSOLUTE target.
        assert preview.body["records"][0]["path"] == str(target)
        token = preview.body["confirm_token"]

        ex = _make_handler({
            "session_id": isolated_session,
            "chat_file": "chat-rel.json",
            "ai_message_index": 1,
            "confirm_token": token,
        })
        engine_rebuild_revert.handle_post(ex, REGENERATE_EXECUTE_PATH)
        assert ex.status == 200
        assert ex.body["reverted_count"] == 1

        # Reverted AT THE PROJECT ROOT (disk-verified).
        assert target.read_text(encoding="utf-8") == "original\n"
        # NOTHING written under the launch CWD.
        assert not cwd_litter.exists(), (
            "regenerate wrote the revert payload under CWD instead of the "
            "project root -- relative record.path was not resolved via to_target"
        )
    finally:
        # Defensive: if a mutated build littered CWD, do not leave the repo dirty.
        if cwd_litter.exists():
            cwd_litter.unlink()
