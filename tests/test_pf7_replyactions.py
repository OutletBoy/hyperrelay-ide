"""pf7-replyactions -- rewind outcomes (decision 8 final, 13(i)) and chatsync (13(j)).

Plan: docs/PLANS/done/ide-phone/2026-09-18-pf7-phonelayout-actions-message-actions-visible-on-phone.md
(~2:3x PM amendment).
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from server.core.chat_io import load_chat_messages  # noqa: E402
from server.engine_rebuild.edit_log import (  # noqa: E402
    FileEditRecord,
    compute_content_hash,
    get_default_edit_log,
)
from server.routes import shared_state as _shared_state  # noqa: E402
from server.routes.engine_rebuild_revert import execute_revert_action  # noqa: E402


def _write_chat(chats_dir: Path, filename: str, messages: list) -> str:
    chats_dir.mkdir(parents=True, exist_ok=True)
    (chats_dir / filename).write_text(json.dumps(messages, indent=2), encoding="utf-8")
    return filename


def _ids(messages):
    return [m.get("id") for m in messages if m.get("role") in ("user", "assistant")]


@pytest.fixture
def isolated_session():
    sid = f"test-{uuid.uuid4().hex}"
    yield sid
    get_default_edit_log().reset_session(sid)


@pytest.fixture(autouse=True)
def _s4_couple_state(tmp_path: Path, monkeypatch):
    puid = os.path.basename(os.path.normpath(str(tmp_path)))
    monkeypatch.setattr(_shared_state.state, "project_uuid", puid, raising=False)
    monkeypatch.setattr(_shared_state.state, "active_project_root", str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "get_active_project_root", lambda: str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "chats_dir", os.path.join(str(tmp_path), "chats"), raising=False)
    yield


def _seed_relative(session_id: str, path: str, pre_content: str, post_content: str) -> None:
    from server.engine_rebuild.portable_revert_path import current_root_and_uuid, to_stored

    root, _ = current_root_and_uuid()
    stored, portable = to_stored(str(path), root)
    record = FileEditRecord(
        edit_id=uuid.uuid4().hex,
        session_id=session_id,
        timestamp_iso=datetime.now(timezone.utc).isoformat(),
        path=stored,
        path_portable=portable,
        origin_project=None,
        operation="edit",
        pre_content=pre_content,
        pre_content_hash=compute_content_hash(pre_content),
        post_content_hash=compute_content_hash(post_content),
        is_create=False,
    )
    get_default_edit_log().record(record)


def test_13i_rewind_from_a_direct_reply_keeps_the_preceding_user_message(
    isolated_session, tmp_path
):
    """Decision 8 final / 13(i) assertion 1: reply-rewind keeps the request."""
    chats_dir = tmp_path / "chats"
    workspace = tmp_path / "subdir"
    workspace.mkdir()
    scratch = workspace / "scratch.txt"
    scratch.write_text("post-content", encoding="utf-8")
    _seed_relative(isolated_session, str(scratch), "pre-content", "post-content")
    messages = [
        {"id": "user-1", "role": "user", "content": [{"type": "text", "text": "please edit"}]},
        {"id": "ai-1", "role": "assistant", "content": [{"type": "text", "text": "edited"}]},
        {"id": "user-2", "role": "user", "content": [{"type": "text", "text": "and more"}]},
        {"id": "ai-2", "role": "assistant", "content": [{"type": "text", "text": "done"}]},
    ]
    filename = _write_chat(chats_dir, "session.json", messages)
    outcome = execute_revert_action(
        scope="rewind",
        chat_file=filename,
        session_id=isolated_session,
        chats_dir=str(chats_dir),
        working_dir=str(tmp_path),
        at_message_index=1,
        anchor_message_id="ai-1",
    )
    assert outcome.status == "ok", outcome.error_message
    on_disk = load_chat_messages(chats_dir / filename)[1]
    assert "user-1" in _ids(on_disk), "reply-rewind removed the prompting user message"
    assert "ai-1" not in _ids(on_disk), "reply-rewind left the reply in place"
    assert "ai-2" not in _ids(on_disk), "reply-rewind left later messages in place"


def test_13i_rewind_from_the_user_message_removes_it_too(isolated_session, tmp_path):
    """Decision 8 final / 13(i) assertion 2: the two doors are different checkpoints."""
    chats_dir = tmp_path / "chats"
    workspace = tmp_path / "subdir"
    workspace.mkdir()
    scratch = workspace / "scratch.txt"
    scratch.write_text("post-content", encoding="utf-8")
    _seed_relative(isolated_session, str(scratch), "pre-content", "post-content")
    messages = [
        {"id": "user-1", "role": "user", "content": [{"type": "text", "text": "please edit"}]},
        {"id": "ai-1", "role": "assistant", "content": [{"type": "text", "text": "edited"}]},
    ]
    filename = _write_chat(chats_dir, "session.json", messages)
    outcome = execute_revert_action(
        scope="rewind",
        chat_file=filename,
        session_id=isolated_session,
        chats_dir=str(chats_dir),
        working_dir=str(tmp_path),
        at_message_index=0,
        anchor_message_id="user-1",
    )
    assert outcome.status == "ok", outcome.error_message
    on_disk = load_chat_messages(chats_dir / filename)[1]
    assert "user-1" not in _ids(on_disk), "user-message rewind left the user message in the chat"
    assert "ai-1" not in _ids(on_disk)


def test_13i_rewind_from_the_middle_of_a_three_reply_handoff_keeps_the_first(
    isolated_session, tmp_path
):
    """Decision 8 final / 13(i) assertion 3: mid-chain rewind keeps earlier chain members."""
    chats_dir = tmp_path / "chats"
    workspace = tmp_path / "subdir"
    workspace.mkdir()
    scratch = workspace / "scratch.txt"
    scratch.write_text("post-content", encoding="utf-8")
    _seed_relative(isolated_session, str(scratch), "pre-content", "post-content")
    messages = [
        {"id": "user-1", "role": "user", "content": [{"type": "text", "text": "go"}]},
        {"id": "ai-1", "role": "assistant", "content": [{"type": "text", "text": "first"}]},
        {"id": "ai-2", "role": "assistant", "content": [{"type": "text", "text": "middle"}]},
        {"id": "ai-3", "role": "assistant", "content": [{"type": "text", "text": "last"}]},
    ]
    filename = _write_chat(chats_dir, "session.json", messages)
    outcome = execute_revert_action(
        scope="rewind",
        chat_file=filename,
        session_id=isolated_session,
        chats_dir=str(chats_dir),
        working_dir=str(tmp_path),
        at_message_index=2,
        anchor_message_id="ai-2",
    )
    assert outcome.status == "ok", outcome.error_message
    on_disk = load_chat_messages(chats_dir / filename)[1]
    ids = _ids(on_disk)
    assert "ai-1" in ids, "mid-chain rewind removed the first reply"
    assert "user-1" in ids, "mid-chain rewind removed the prompting user message"
    assert "ai-2" not in ids, "mid-chain rewind left the middle reply"
    assert "ai-3" not in ids, "mid-chain rewind left the last reply"


def test_13j_revert_applied_converges_two_windows():
    """A rewind event applied in two ChatSync views yields the same remaining messages."""
    from server.chatsync import ChatSyncView

    msgs = [
        {"id": "user-1", "role": "user", "content": "go"},
        {"id": "ai-1", "role": "assistant", "content": "one"},
        {"id": "ai-2", "role": "assistant", "content": "two"},
    ]
    sender = ChatSyncView()
    watcher = ChatSyncView()
    sender.messages = [dict(m) for m in msgs]
    watcher.messages = [dict(m) for m in msgs]
    event = {
        "seq": 1,
        "type": "revert_applied",
        "payload": {"truncate_from": 1},
    }
    sender.apply(event)
    watcher.apply(event)
    assert [m["id"] for m in sender.messages] == ["user-1"]
    assert json.dumps(sender.messages, sort_keys=True) == json.dumps(
        watcher.messages, sort_keys=True
    )


def test_13j_NEGATIVE_unknown_type_does_not_truncate():
    """NEGATIVE for the revert_applied type operand of the apply guard."""
    from server.chatsync import ChatSyncView

    view = ChatSyncView()
    view.messages = [
        {"id": "user-1", "role": "user"},
        {"id": "ai-1", "role": "assistant"},
    ]
    view.apply({"seq": 1, "type": "title_changed", "payload": {"truncate_from": 1}})
    assert [m["id"] for m in view.messages] == ["user-1", "ai-1"]


def test_13j_NEGATIVE_missing_truncate_from_does_not_truncate():
    """NEGATIVE for the truncate_from operand of the revert_applied payload."""
    from server.chatsync import ChatSyncView

    view = ChatSyncView()
    view.messages = [
        {"id": "user-1", "role": "user"},
        {"id": "ai-1", "role": "assistant"},
    ]
    view.apply({"seq": 1, "type": "revert_applied", "payload": {}})
    assert [m["id"] for m in view.messages] == ["user-1", "ai-1"]


def test_13j_og_revert_records_revert_applied_on_the_event_log(
    isolated_session, tmp_path
):
    """The execute path must append revert_applied so the other window can fold it."""
    from server.chatsync import ChatEventLog

    ChatEventLog.reset_instance()
    log = ChatEventLog.get_instance(persist_dir=str(tmp_path / "sync"))
    chats_dir = tmp_path / "chats"
    workspace = tmp_path / "subdir"
    workspace.mkdir()
    scratch = workspace / "scratch.txt"
    scratch.write_text("post-content", encoding="utf-8")
    _seed_relative(isolated_session, str(scratch), "pre-content", "post-content")
    messages = [
        {"id": "user-1", "role": "user", "content": [{"type": "text", "text": "go"}]},
        {"id": "ai-1", "role": "assistant", "content": [{"type": "text", "text": "one"}]},
    ]
    filename = _write_chat(chats_dir, "session.json", messages)
    outcome = execute_revert_action(
        scope="rewind",
        chat_file=filename,
        session_id=isolated_session,
        chats_dir=str(chats_dir),
        working_dir=str(tmp_path),
        at_message_index=1,
        anchor_message_id="ai-1",
    )
    assert outcome.status == "ok", outcome.error_message
    types = [e["type"] for e in log.events_after(filename, 0)]
    assert "revert_applied" in types, (
        "og_revert execute did not record revert_applied; the other window "
        "cannot converge through the event log. got %s" % types
    )
    ChatEventLog.reset_instance()


# ---------------------------------------------------------------------------
# Decision 14 -- edge-case register (attempt 2)
# ---------------------------------------------------------------------------

SERVER_CHAT_ROLES = frozenset({
    "user", "assistant", "system", "tool", "model", "lead",
    "function", "error", "ide_event", "fork_provenance",
})

CHAT_ROLE_WRITERS = (
    "server/routes/chat_history_writer.py",
    "server/engine_rebuild/ide_event_persister.py",
    "server/engine_rebuild/fork_engine.py",
    "server/engine/chat_history.py",
    "server/engine_rebuild/openai_compat_history.py",
    "server/routes/engine_rebuild_stream.py",
)


def _classified_roles_from_registry():
    import re

    src = (REPO_ROOT / "js" / "components" / "message-actions-registry.js").read_text(
        encoding="utf-8"
    )
    block = re.search(r"CLASSIFIED_ROLES\s*=\s*\{([^}]+)\}", src)
    if not block:
        return set()
    return set(re.findall(r"([a-z_]+)\s*:", block.group(1)))


def _roles_written_by_server():
    import re

    found = set()
    for rel in CHAT_ROLE_WRITERS:
        path = REPO_ROOT / rel
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        found.update(re.findall(r'["\']role["\']\s*:\s*["\']([a-z_]+)["\']', text))
        found.update(re.findall(r'\brole\s*=\s*["\']([a-z_]+)["\']', text))
    return found


def test_14_every_server_chat_role_is_classified_in_the_registry():
    """ADR-072: a role the server can write that the registry does not name fails."""
    classified = _classified_roles_from_registry()
    missing = sorted(SERVER_CHAT_ROLES - classified)
    assert not missing, (
        "the action registry does not classify server chat roles %s -- "
        "a new role must be named before it ships (ADR-072)" % missing
    )
    written = _roles_written_by_server()
    extra = sorted((written & SERVER_CHAT_ROLES) - classified)
    assert not extra, "writer modules emit unclassified roles: %s" % extra


def test_14_NEGATIVE_an_unclassified_role_is_not_silently_accepted():
    """NEGATIVE for the classified-set operand of the enumeration guard."""
    classified = _classified_roles_from_registry()
    assert "narrator" not in classified


def test_14_hidden_records_do_not_shift_a_rewind_anchor(isolated_session, tmp_path):
    """Three hidden records between two replies still rewind at the right reply."""
    chats_dir = tmp_path / "chats"
    workspace = tmp_path / "subdir"
    workspace.mkdir()
    scratch = workspace / "scratch.txt"
    scratch.write_text("post-content", encoding="utf-8")
    _seed_relative(isolated_session, str(scratch), "pre-content", "post-content")
    messages = [
        {"id": "user-1", "role": "user", "content": [{"type": "text", "text": "go"}]},
        {"id": "ai-1", "role": "assistant", "content": [{"type": "text", "text": "one"}]},
        {"id": "evt-1", "role": "ide_event", "content": ""},
        {"id": "fork-1", "role": "fork_provenance", "content": ""},
        {"id": "evt-2", "role": "ide_event", "content": ""},
        {"id": "ai-2", "role": "assistant", "content": [{"type": "text", "text": "two"}]},
    ]
    filename = _write_chat(chats_dir, "hidden.json", messages)
    outcome = execute_revert_action(
        scope="rewind",
        chat_file=filename,
        session_id=isolated_session,
        chats_dir=str(chats_dir),
        working_dir=str(tmp_path),
        at_message_index=1,
        anchor_message_id="ai-2",
    )
    assert outcome.status == "ok", outcome.error_message
    _, kept = load_chat_messages(chats_dir / filename)
    ids = [m.get("id") for m in kept]
    assert "ai-1" in ids, "rewind at the second reply dropped the first reply"
    assert "ai-2" not in ids, "rewind at the second reply left that reply in place"
    assert "evt-1" in ids, "hidden records before the anchor must survive"
    assert "fork-1" in ids
    assert "evt-2" in ids


def test_14_rewind_archives_a_heartbeat_pin_on_the_removed_message(
    isolated_session, tmp_path
):
    """No orphan Heartbeat pin after a rewind that removes the pinned message."""
    from server.engine.heartbeat.paths import resolve_pins_path

    chats_dir = tmp_path / "chats"
    workspace = tmp_path / "subdir"
    workspace.mkdir()
    scratch = workspace / "scratch.txt"
    scratch.write_text("post-content", encoding="utf-8")
    _seed_relative(isolated_session, str(scratch), "pre-content", "post-content")
    messages = [
        {"id": "user-1", "role": "user", "content": [{"type": "text", "text": "go"}]},
        {
            "id": "ai-1",
            "role": "assistant",
            "content": [{"type": "text", "text": "pinned"}],
            "heartbeat_pin_refs": ["pin-1"],
        },
    ]
    filename = _write_chat(chats_dir, "pinned.json", messages)
    pins_path = resolve_pins_path(str(tmp_path))
    pins_path.parent.mkdir(parents=True, exist_ok=True)
    pins_path.write_text(
        json.dumps([
            {
                "pin_id": "pin-1",
                "source_message_id": "ai-1",
                "source_chat_file": filename,
                "archived_at": None,
            }
        ]),
        encoding="utf-8",
    )
    outcome = execute_revert_action(
        scope="rewind",
        chat_file=filename,
        session_id=isolated_session,
        chats_dir=str(chats_dir),
        working_dir=str(tmp_path),
        at_message_index=1,
        anchor_message_id="ai-1",
    )
    assert outcome.status == "ok", outcome.error_message
    leftover = json.loads(pins_path.read_text(encoding="utf-8"))
    live = [
        p for p in leftover
        if p.get("source_message_id") == "ai-1" and not p.get("archived_at")
    ]
    assert live == [], "rewind left an orphan Heartbeat pin: %s" % live


def test_14_fork_and_delete_are_event_log_mutations_two_windows_converge():
    """A fork or delete in one window is an event the other window folds."""
    from server.chatsync import MUTATION_TYPES, ChatSyncView

    assert "fork_applied" in MUTATION_TYPES, (
        "fork_applied is not a named mutation; the other window cannot converge"
    )
    assert "message_deleted" in MUTATION_TYPES, (
        "message_deleted is not a named mutation; the other window cannot converge"
    )
    msgs = [
        {"id": "user-1", "role": "user", "content": "go"},
        {"id": "ai-1", "role": "assistant", "content": "one"},
        {"id": "ai-2", "role": "assistant", "content": "two"},
    ]
    sender = ChatSyncView()
    watcher = ChatSyncView()
    sender.messages = [dict(m) for m in msgs]
    watcher.messages = [dict(m) for m in msgs]
    event = {
        "seq": 1,
        "type": "message_deleted",
        "payload": {"message_id": "ai-1"},
    }
    sender.apply(event)
    watcher.apply(event)
    assert [m["id"] for m in sender.messages] == ["user-1", "ai-2"]
    assert json.dumps(sender.messages, sort_keys=True) == json.dumps(
        watcher.messages, sort_keys=True
    )


def test_14_NEGATIVE_message_deleted_without_id_does_not_drop_messages():
    """NEGATIVE for the message_id operand of the delete-fold guard."""
    from server.chatsync import ChatSyncView

    view = ChatSyncView()
    view.messages = [
        {"id": "user-1", "role": "user"},
        {"id": "ai-1", "role": "assistant"},
    ]
    view.apply({"seq": 1, "type": "message_deleted", "payload": {}})
    assert [m["id"] for m in view.messages] == ["user-1", "ai-1"]


def test_14_delete_message_records_message_deleted():
    src = (
        REPO_ROOT / "server" / "routes" / "engine_rebuild_revert_chat.py"
    ).read_text(encoding="utf-8")
    assert "message_deleted" in src, (
        "delete-message does not record message_deleted; the other window cannot fold it"
    )
    src_fork = (
        REPO_ROOT / "server" / "routes" / "engine_rebuild_revert_fork.py"
    ).read_text(encoding="utf-8")
    assert "fork_applied" in src_fork, (
        "fork does not record fork_applied; the other window cannot fold it"
    )


def test_14_rewind_is_refused_while_turn_in_flight(isolated_session, tmp_path):
    """The TurnGate that disables the composer also refuses rewind."""
    from server.chatsync import TurnGate

    TurnGate.reset_instance()
    chats_dir = tmp_path / "chats"
    workspace = tmp_path / "subdir"
    workspace.mkdir()
    scratch = workspace / "scratch.txt"
    scratch.write_text("post-content", encoding="utf-8")
    _seed_relative(isolated_session, str(scratch), "pre-content", "post-content")
    messages = [
        {"id": "user-1", "role": "user", "content": [{"type": "text", "text": "go"}]},
        {"id": "ai-1", "role": "assistant", "content": [{"type": "text", "text": "one"}]},
    ]
    filename = _write_chat(chats_dir, "inflight.json", messages)
    accepted, _held = TurnGate.get_instance().try_begin(filename)
    assert accepted is True
    outcome = execute_revert_action(
        scope="rewind",
        chat_file=filename,
        session_id=isolated_session,
        chats_dir=str(chats_dir),
        working_dir=str(tmp_path),
        at_message_index=1,
        anchor_message_id="ai-1",
    )
    TurnGate.reset_instance()
    assert outcome.status != "ok", "rewind ran while turn_in_flight held the chat"
    assert "turn_in_flight" in (outcome.error_message or ""), (
        "rewind refusal did not name turn_in_flight; got %r" % outcome.error_message
    )


def test_14_NEGATIVE_rewind_runs_once_the_turn_ends(isolated_session, tmp_path):
    """NEGATIVE for the in-flight operand: after end(), rewind is allowed."""
    from server.chatsync import TurnGate

    TurnGate.reset_instance()
    chats_dir = tmp_path / "chats"
    workspace = tmp_path / "subdir"
    workspace.mkdir()
    scratch = workspace / "scratch.txt"
    scratch.write_text("post-content", encoding="utf-8")
    _seed_relative(isolated_session, str(scratch), "pre-content", "post-content")
    messages = [
        {"id": "user-1", "role": "user", "content": [{"type": "text", "text": "go"}]},
        {"id": "ai-1", "role": "assistant", "content": [{"type": "text", "text": "one"}]},
    ]
    filename = _write_chat(chats_dir, "ended.json", messages)
    gate = TurnGate.get_instance()
    gate.try_begin(filename)
    gate.end(filename)
    outcome = execute_revert_action(
        scope="rewind",
        chat_file=filename,
        session_id=isolated_session,
        chats_dir=str(chats_dir),
        working_dir=str(tmp_path),
        at_message_index=1,
        anchor_message_id="ai-1",
    )
    TurnGate.reset_instance()
    assert outcome.status == "ok", outcome.error_message
