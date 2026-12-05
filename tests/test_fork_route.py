"""Unit tests for the Rebuild engine /fork route (Sprint 12.6 Slice 9).

Covers:
    * happy-path POST /fork returns 200 with {new_chat_id, new_chat_name,
      anchor_text, parent_chat_id}; the fork file is written to disk;
      the fork_provenance sentinel is the first message in the fork file.
    * validation rejects missing parent_chat_id with 400.
    * validation rejects missing anchor_message_id with 400.
    * parent chat file missing returns 404.
    * anchor message id not present in parent returns 422.
    * unmatched path falls through (returns False from handle_post).

The route uses the raw handler pattern shared with the /revert/* endpoints
in the same module; tests reuse the _StubHandler shape from
``test_rebuild_revert_route`` so the assertion surface stays consistent.
"""
from __future__ import annotations

import json
import os
from io import BytesIO
from pathlib import Path
from unittest import mock

import pytest

from server.core.chat_io import load_chat_messages
from server.engine_rebuild import fork_engine
from server.engine_rebuild import portable_revert_path
from server.engine_rebuild.edit_log import EditLog, FileEditRecord, compute_content_hash
from server.engine_rebuild.fork_engine import create_fork  # noqa: F401 -- imported to surface load errors at collection time
from server.routes import engine_rebuild_revert
from server.routes import engine_rebuild_revert_fork
from server.routes import revert_confirm_token
from server.routes.engine_rebuild_revert import FORK_AND_REWIND_PATH, FORK_PATH


# ---------------------------------------------------------------------------
# Test helpers (mirror tests/test_rebuild_revert_route.py)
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
    """Write a chat JSON file and return its path."""
    path = chats_dir / filename
    path.write_text(json.dumps(messages, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def _make_messages(*texts: str) -> list:
    """Build a minimal message list with sequential ids and text content."""
    msgs = []
    for i, text in enumerate(texts):
        msgs.append({
            "id": f"msg_{i:06d}",
            "role": "user" if i % 2 == 0 else "assistant",
            "content": [{"type": "text", "text": text}],
            "timestamp": f"2026-05-14T00:00:0{i}.000000+00:00",
            "turn_id": i,
        })
    return msgs


@pytest.fixture
def isolated_chats_dir(tmp_path: Path):
    """Override _resolve_chats_dir for the test.

    _handle_fork resolves the name in the _fork leaf (Sprint 12.8 decompose);
    patch where the handler looks it up.
    """
    target = tmp_path / "chats"
    target.mkdir()
    with mock.patch.object(
        engine_rebuild_revert_fork, "_resolve_chats_dir", return_value=str(target)
    ):
        yield target


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_fork_happy_path_returns_200_with_envelope(
    isolated_chats_dir: Path,
) -> None:
    """Fork at the third message anchor produces fork file + correct envelope."""
    messages = _make_messages("first user", "first AI response", "anchor message text")
    _write_chat(isolated_chats_dir, "My Chat.json", messages)
    handler = _make_handler({
        "parent_chat_id": "My Chat.json",
        "anchor_message_id": "msg_000002",
    })

    handled = engine_rebuild_revert.handle_post(handler, FORK_PATH)

    assert handled is True
    assert handler.status == 200
    body = handler.body
    assert body["ok"] is True
    assert body["new_chat_id"] == "My Chat FORK.json"
    assert body["new_chat_name"] == "My Chat FORK"
    assert body["anchor_text"] == "anchor message text"
    assert body["parent_chat_id"] == "My Chat.json"

    # Fork file landed on disk + fork_provenance sentinel is first.
    fork_path = isolated_chats_dir / "My Chat FORK.json"
    assert fork_path.exists()
    fork_messages = load_chat_messages(fork_path)[1]
    assert isinstance(fork_messages, list)
    assert len(fork_messages) >= 1
    sentinel = fork_messages[0]
    assert sentinel["role"] == "fork_provenance"
    assert sentinel["metadata"]["parent_chat_id"] == "My Chat.json"


def test_fork_anchor_text_excludes_attachments(
    isolated_chats_dir: Path,
) -> None:
    """Mixed content (text + image) parts: only text body is returned."""
    messages = [
        {
            "id": "msg_000000",
            "role": "user",
            "content": [{"type": "text", "text": "background"}],
            "timestamp": "2026-05-14T00:00:00.000000+00:00",
            "turn_id": 0,
        },
        {
            "id": "msg_000001",
            "role": "user",
            "content": [
                {"type": "text", "text": "anchor body line"},
                {"type": "image", "source": {"type": "url", "url": "http://x"}},
            ],
            "timestamp": "2026-05-14T00:00:01.000000+00:00",
            "turn_id": 1,
        },
    ]
    _write_chat(isolated_chats_dir, "Mixed.json", messages)

    handler = _make_handler({
        "parent_chat_id": "Mixed.json",
        "anchor_message_id": "msg_000001",
    })
    handled = engine_rebuild_revert.handle_post(handler, FORK_PATH)

    assert handled is True
    assert handler.status == 200
    assert handler.body["anchor_text"] == "anchor body line"


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_fork_missing_parent_chat_id_returns_400() -> None:
    handler = _make_handler({"anchor_message_id": "msg_000000"})
    handled = engine_rebuild_revert.handle_post(handler, FORK_PATH)
    assert handled is True
    assert handler.status == 400
    assert handler.body["ok"] is False
    assert handler.body["code"] == "validation"
    assert "parent_chat_id" in handler.body["error"]


def test_fork_empty_parent_chat_id_returns_400() -> None:
    handler = _make_handler({"parent_chat_id": "", "anchor_message_id": "msg_000000"})
    handled = engine_rebuild_revert.handle_post(handler, FORK_PATH)
    assert handled is True
    assert handler.status == 400
    assert handler.body["code"] == "validation"


def test_fork_missing_anchor_message_id_returns_400() -> None:
    handler = _make_handler({"parent_chat_id": "My Chat.json"})
    handled = engine_rebuild_revert.handle_post(handler, FORK_PATH)
    assert handled is True
    assert handler.status == 400
    assert handler.body["code"] == "validation"
    assert "anchor_message_id" in handler.body["error"]


# ---------------------------------------------------------------------------
# Engine-surfaced error mapping
# ---------------------------------------------------------------------------


def test_fork_parent_chat_not_found_returns_404(
    isolated_chats_dir: Path,
) -> None:
    """No parent file on disk -> 404 parent_chat_not_found."""
    handler = _make_handler({
        "parent_chat_id": "Does Not Exist.json",
        "anchor_message_id": "msg_000000",
    })
    handled = engine_rebuild_revert.handle_post(handler, FORK_PATH)
    assert handled is True
    assert handler.status == 404
    assert handler.body["ok"] is False
    assert handler.body["code"] == "parent_chat_not_found"


def test_fork_anchor_not_in_parent_returns_422(
    isolated_chats_dir: Path,
) -> None:
    """Anchor id absent from parent -> 422 anchor_not_found."""
    messages = _make_messages("only one", "AI reply")
    _write_chat(isolated_chats_dir, "Tiny.json", messages)
    handler = _make_handler({
        "parent_chat_id": "Tiny.json",
        "anchor_message_id": "msg_zzzzzz",
    })
    handled = engine_rebuild_revert.handle_post(handler, FORK_PATH)
    assert handled is True
    assert handler.status == 422
    assert handler.body["ok"] is False
    assert handler.body["code"] == "anchor_not_found"


# ---------------------------------------------------------------------------
# Dispatcher behavior
# ---------------------------------------------------------------------------


def test_fork_unmatched_path_falls_through() -> None:
    """handle_post returns False for an unrelated path (dispatch contract)."""
    handler = _make_handler({})
    handled = engine_rebuild_revert.handle_post(
        handler, "/api/engine-rebuild/something-else"
    )
    assert handled is False


# ---------------------------------------------------------------------------
# Fork-and-rewind partial_state -- skipped_drifted LIST (Track-3 S6c, AC7)
# ---------------------------------------------------------------------------
#
# The three partial_state error responses (fork creation fails AFTER the revert
# axis succeeds) must carry the full ``skipped_drifted`` LIST, not just the
# scalar ``skipped_drifted_count`` -- so the UI can surface which files were
# kept even when the fork axis failed. The success envelope already carries the
# list; AC7 closes the partial_state gap.
#
# The fixture below drives a REAL drift-skip through the redux engine (a file
# the AI left as "AI-LEFT" that the user hand-edited to "USER-EDIT" out-of-band)
# so ``execute_result.skipped_drifted`` is genuinely populated, then forces the
# fork axis to raise -- exercising each of the three partial_state branches.


def _drift_record(session: str = "s1") -> FileEditRecord:
    """A portable modify-record whose AI-left baseline is ``AI-LEFT``."""
    return FileEditRecord(
        edit_id=os.urandom(8).hex(),
        session_id=session,
        timestamp_iso="2026-06-20T00:00:00+00:00",
        path="drifted.txt",
        path_portable=True,
        origin_project=None,
        operation="edit",
        pre_content="ORIG",
        pre_content_hash=compute_content_hash("ORIG"),
        post_content_hash=compute_content_hash("AI-LEFT"),
        is_create=False,
    )


@pytest.mark.parametrize(
    "raised, expected_fork_failed",
    [
        (FileNotFoundError("parent gone after revert"), "parent_chat_not_found"),
        (ValueError("anchor gone after revert"), "anchor_not_found"),
        (RuntimeError("create_fork blew up"), "internal"),
    ],
)
def test_fork_and_rewind_partial_state_drift_carries_skipped_drifted_list(
    isolated_chats_dir: Path,
    tmp_path: Path,
    raised: Exception,
    expected_fork_failed: str,
) -> None:
    """AC7: each partial_state response carries the skipped_drifted LIST.

    Revert axis SUCCEEDS with >=1 drift-skip; fork creation FAILS -> 500
    partial_state. The body must include both the scalar count AND the list.
    """
    session_id = "s1"
    chat_file = "My Chat.json"

    # A real drifted file on disk under the project root (tmp_path): the AI
    # left "AI-LEFT" but the user hand-edited it -> the redux drift gate skips
    # it and reports it in skipped_drifted (never clobbered).
    (tmp_path / "drifted.txt").write_text("USER-EDIT", encoding="utf-8")
    rec = _drift_record(session_id)

    # Seed a fresh EditLog so most_recent_for_path("drifted.txt") yields the
    # AI-LEFT baseline (genuine drift, not a can't-verify skip).
    edit_log = EditLog(storage_dir=str(tmp_path / "editlog"))
    edit_log.record(rec)

    # The parent chat (one message at index 0) so anchor resolution succeeds.
    messages = _make_messages("anchor message text")
    _write_chat(isolated_chats_dir, chat_file, messages)

    # A real single-use confirm token bound to this session + previewed shape.
    revert_confirm_token._clear_registry()
    token = revert_confirm_token.issue_confirm_token(
        {"scope": "fork_and_rewind", "chat_file": chat_file, "at_message_index": 0},
        session_id,
    )

    handler = _make_handler({
        "parent_chat_id": chat_file,
        "anchor_message_id": "msg_000000",
        "session_id": session_id,
        "chat_file": chat_file,
        "at_message_index": 0,
        "confirm_token": token,
    })

    with mock.patch.object(
        portable_revert_path, "coupling_ok", return_value=True
    ), mock.patch.object(
        portable_revert_path, "current_root_and_uuid",
        return_value=(str(tmp_path), "puid"),
    ), mock.patch.object(
        engine_rebuild_revert_fork, "_affected_files_for_session",
        return_value=[rec],
    ), mock.patch.object(
        engine_rebuild_revert_fork, "get_default_edit_log",
        return_value=edit_log,
    ), mock.patch.object(
        fork_engine, "create_fork", side_effect=raised,
    ):
        handled = engine_rebuild_revert.handle_post(handler, FORK_AND_REWIND_PATH)

    assert handled is True
    assert handler.status == 500
    body = handler.body
    assert body["ok"] is False
    assert body["code"] == "partial_state"
    assert body["fork_failed"] == expected_fork_failed
    assert body["revert_succeeded"] is True

    # AC7: the LIST is present alongside the existing scalar count, and the two
    # agree. The revert axis really drift-skipped one file.
    assert "skipped_drifted" in body
    assert isinstance(body["skipped_drifted"], list)
    assert body["skipped_drifted_count"] == len(body["skipped_drifted"])
    assert len(body["skipped_drifted"]) == 1
    assert body["skipped_drifted"][0]["path"].endswith("drifted.txt")
