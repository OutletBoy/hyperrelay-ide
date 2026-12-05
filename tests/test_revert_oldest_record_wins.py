"""Slice 12c Task B -- _execute_og_revert honors oldest record per path.

Regression for the second half of Bug D: when a file has a CREATE record
followed by a MODIFY record within the revert window, the revert engine must
pick the CREATE (oldest) as the revert target, not the MODIFY (most-recent).
Otherwise CREATE-then-MODIFY files survive revert because they get
"restored" to their pre-MODIFY content instead of deleted.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from server.engine_rebuild.edit_log import (
    FileEditRecord,
    compute_content_hash,
    get_default_edit_log,
)
from server.routes import shared_state as _shared_state
from server.routes.engine_rebuild_revert import _execute_og_revert


@pytest.fixture(autouse=True)
def _s4_couple_state(tmp_path: Path, monkeypatch):
    """Track-3 S4: couple shared state so the og_revert coupling guard passes.

    These tests pass chats_dir=str(tmp_path), so the guard's
    basename(dirname(chats_dir)) is the tmp_path PARENT segment; project_uuid
    is set to match. Records are absolute and resolve in-place via to_target."""
    puid = os.path.basename(os.path.dirname(os.path.normpath(str(tmp_path))))
    monkeypatch.setattr(_shared_state.state, "project_uuid", puid, raising=False)
    monkeypatch.setattr(_shared_state.state, "active_project_root", str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "get_active_project_root", lambda: str(tmp_path), raising=False)
    yield


def _build_chat_file(tmp_path: Path, user_msg_ts: str) -> str:
    chat = [
        {
            "id": "u1",
            "sender": "User",
            "message": "trigger turn",
            "timestamp": user_msg_ts,
            "turn_id": 1,
        },
    ]
    chat_file = "test_chat.json"
    (tmp_path / chat_file).write_text(json.dumps(chat))
    return chat_file


def test_oldest_create_wins_over_later_modify(tmp_path: Path):
    """The user's reproduction: CREATE-then-MODIFY -> file deleted."""
    log = get_default_edit_log()
    session = "test-slice12c-taskb-oldest-wins"
    log._records.pop(session, None)

    user_ts = "2026-05-15T00:00:00+00:00"
    chat_file = _build_chat_file(tmp_path, user_ts)

    target = tmp_path / "a.py"
    target.write_text("modified content")
    abs_target = str(target.resolve())

    log.record(FileEditRecord(
        edit_id="rec-create",
        session_id=session,
        timestamp_iso="2026-05-15T00:00:01+00:00",
        path=abs_target,
        operation="write",
        pre_content="",
        pre_content_hash=compute_content_hash(""),
        post_content_hash=compute_content_hash("initial"),
        is_create=True,
    ))
    log.record(FileEditRecord(
        edit_id="rec-modify",
        session_id=session,
        timestamp_iso="2026-05-15T00:00:02+00:00",
        path=abs_target,
        operation="write",
        pre_content="initial",
        pre_content_hash=compute_content_hash("initial"),
        post_content_hash=compute_content_hash("modified content"),
        is_create=False,
    ))

    outcome = _execute_og_revert(
        chat_file=chat_file,
        session_id=session,
        chats_dir=str(tmp_path),
        at_message_index=0,
        anchor_message_id=None,
    )
    assert outcome.status == "ok", f"revert failed: {outcome.error_message}"
    assert not target.exists(), (
        "a.py must be deleted. Survival means _execute_og_revert is still "
        "using most_recent_for_path instead of the oldest record per path."
    )
    log._records.pop(session, None)


def test_modify_only_within_window_still_restores(tmp_path: Path):
    """Backward compat: file with ONLY a MODIFY record gets restored, not deleted."""
    log = get_default_edit_log()
    session = "test-slice12c-taskb-modify-only"
    log._records.pop(session, None)

    user_ts = "2026-05-15T00:00:00+00:00"
    chat_file = _build_chat_file(tmp_path, user_ts)

    target = tmp_path / "existing.py"
    target.write_text("modified")
    abs_target = str(target.resolve())

    log.record(FileEditRecord(
        edit_id="rec-modify-only",
        session_id=session,
        timestamp_iso="2026-05-15T00:00:01+00:00",
        path=abs_target,
        operation="write",
        pre_content="original",
        pre_content_hash=compute_content_hash("original"),
        post_content_hash=compute_content_hash("modified"),
        is_create=False,
    ))

    outcome = _execute_og_revert(
        chat_file=chat_file,
        session_id=session,
        chats_dir=str(tmp_path),
        at_message_index=0,
        anchor_message_id=None,
    )
    assert outcome.status == "ok"
    assert target.exists(), "file with MODIFY-only history must stay on disk"
    assert target.read_text() == "original", "must be restored to MODIFY's pre_content"
    log._records.pop(session, None)
