"""Slice 12c regression -- bash-created files are deleted on OG Revert (Bug D).

Reproduces the LA hands-on test (2026-05-15) where a file created via bash
in turn N and modified via write_file in turn N+1 survived OG Revert with
empty content instead of being deleted. Fix: BashTool logs CREATE records so
the revert engine sees the bash creation; _execute_og_revert honors the
oldest record per path within the revert window.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from server.engine_rebuild.edit_log import get_default_edit_log
from server.engine_rebuild.staging import StagingArea
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools.bash_tool import BashTool
from server.routes import shared_state as _shared_state


@pytest.fixture(autouse=True)
def _s4_couple_state(tmp_path: Path, monkeypatch):
    """Track-3 S4: couple shared state so the og_revert guard passes AND the
    live bash/staging recorders resolve their relative keys against tmp_path.

    chats_dir is passed as str(tmp_path), so the guard's
    basename(dirname(chats_dir)) is the tmp_path PARENT segment; project_uuid
    is set to match."""
    puid = os.path.basename(os.path.dirname(os.path.normpath(str(tmp_path))))
    monkeypatch.setattr(_shared_state.state, "project_uuid", puid, raising=False)
    monkeypatch.setattr(_shared_state.state, "active_project_root", str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "get_active_project_root", lambda: str(tmp_path), raising=False)
    yield


def _make_ctx(working_dir: str, session_id: str) -> ToolContext:
    return ToolContext(session_id=session_id, agent_id="a1", working_dir=working_dir)


def test_bash_create_then_staging_modify_then_revert_deletes_file(tmp_path: Path):
    """The user's reproduction. End-to-end: bash CREATE + staging MODIFY +
       OG Revert anchored before the turn must delete a.py from disk.

       Pre-Slice-12c: a.py survived with empty content because (a) bash
       didn't log a CREATE record so EditLog only saw the staging MODIFY,
       and (b) even when bash did log CREATE, _execute_og_revert ignored
       it via most_recent_for_path lookup.

       Post-Slice-12c: both halves fixed; a.py disappears.
    """
    import json

    log = get_default_edit_log()
    session = "test-slice12c-e2e-bash-then-staging"
    log._records.pop(session, None)

    # Synthetic chat file: one user message at index 0 with a known timestamp
    # used as the revert anchor.
    user_ts = "2026-05-15T00:00:00+00:00"
    chat = [{
        "id": "u1", "sender": "User", "message": "trigger turn",
        "timestamp": user_ts, "turn_id": 1,
    }]
    chat_file = "e2e_chat.json"
    (tmp_path / chat_file).write_text(json.dumps(chat))

    target = tmp_path / "a.py"
    abs_target = str(target.resolve())
    # Track-3 S4: the live bash/staging recorders persist the move-stable
    # RELATIVE key, so records for a.py carry the stored relative form.
    from server.engine_rebuild.portable_revert_path import to_stored
    rel_target, _ = to_stored(abs_target, str(tmp_path))

    # Step 1: BashTool creates a.py via 'echo'. Slice 12c logs CREATE.
    BashTool().execute(
        {"command": "echo initial > a.py"}, _make_ctx(str(tmp_path), session)
    )
    assert target.exists(), "bash should create a.py"

    # Step 2: simulate write_file via real StagingArea. stage_write captures
    # the on-disk bash content as backup; commit() writes new content and
    # emits a MODIFY record with pre_content="initial" (the bash content).
    staging = StagingArea(str(tmp_path))
    staging.set_session_context(session)
    staging.stage_write(
        str(target),
        "def first(): pass\ndef second(): pass\ndef third(): pass\n",
    )
    staging.commit()
    assert target.read_text().startswith("def first"), "staging should overwrite a.py"

    # EditLog now has 2 records for a.py: bash CREATE + staging MODIFY.
    records = log.all_records_for_session(session)
    a_records = [r for r in records if r.path == rel_target]
    assert any(r.is_create for r in a_records), (
        "bash CREATE record missing -- Slice 12c Task A regressed"
    )
    assert any(not r.is_create for r in a_records), (
        "staging MODIFY record missing -- test setup error"
    )

    # Step 3: OG Revert anchored at the user message (index 0).
    from server.routes.engine_rebuild_revert import _execute_og_revert
    outcome = _execute_og_revert(
        chat_file=chat_file,
        session_id=session,
        chats_dir=str(tmp_path),
        at_message_index=0,
        anchor_message_id=None,
    )
    assert outcome.status == "ok", f"revert failed: {outcome.error_message}"

    # The acceptance criterion: a.py is gone from disk.
    assert not target.exists(), (
        "Bug D is back. a.py survived OG Revert. Either Task A's CREATE "
        "record is missing, or Task B's oldest_by_path classification "
        "regressed to most_recent_for_path."
    )

    log._records.pop(session, None)
