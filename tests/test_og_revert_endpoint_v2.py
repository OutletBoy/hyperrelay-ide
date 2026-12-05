"""Integration tests for the Sprint 12.6 OG Revert (scope='rewind') backend
path in ``server/routes/engine_rebuild_revert.py``.

The Sprint 12.6 redesign (Slice 8) replaces the per-record ``revert_last``
loop on the ``rewind`` scope with the redux engine's diff/execute pair AND
adds chat-history truncation at the anchor. The ``ide_event`` row written
post-execute now carries ``event_type='og_revert'`` and a metadata payload
that lets a chat renderer rebuild the in-chat pill from persisted state.

Covers:
  * File revert applies the backup content via the redux engine.
  * Chat is truncated at the anchor (messages below the anchor discarded).
  * The ``ide_event`` row appended at the end carries
    ``ide_event_type='og_revert'`` plus the pill-metadata payload
    (anchor_message_index, reverted_count, timestamp_iso).
  * Multi-file revert succeeds best-effort (one per-file failure does not
    block the rest).
  * Negative ``at_message_index`` is rejected as validation.
  * Empty EditLog still truncates the chat and emits the event row with
    reverted_count == 0.

Tests use the per-process singleton ``EditLog`` (via ``_seed_record``) so
the route-level ``_anchor_timestamp_at_message`` /
``_affected_files_for_session`` helpers can find the seeded records the
same way they would for production traffic.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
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
from server.routes import engine_rebuild_revert_execute
from server.routes.engine_rebuild_revert import (
    EXECUTE_PATH,
    PREVIEW_PATH,
    execute_revert_action,
)


# ---------------------------------------------------------------------------
# Helpers (mirror tests/test_rebuild_revert_route.py for consistency)
# ---------------------------------------------------------------------------


def _seed_record(
    *,
    session_id: str,
    path: str,
    pre_content: str,
    post_content: str,
    is_create: bool = False,
) -> FileEditRecord:
    """Append a FileEditRecord to the singleton EditLog and return it."""
    record = FileEditRecord(
        edit_id=uuid.uuid4().hex,
        session_id=session_id,
        timestamp_iso=datetime.now(timezone.utc).isoformat(),
        path=path,
        operation="write" if is_create else "edit",
        pre_content=pre_content,
        pre_content_hash=compute_content_hash(pre_content),
        post_content_hash=compute_content_hash(post_content),
        is_create=is_create,
    )
    get_default_edit_log().record(record)
    return record


from server.routes import shared_state as _shared_state


@pytest.fixture(autouse=True)
def _s4_couple_state(tmp_path: Path, monkeypatch):
    """Track-3 S4: couple shared state so the og_revert coupling guard passes.

    Records here are seeded absolute and resolve in-place via to_target; the
    guard only needs project_uuid to equal the chats_dir workspace segment
    (basename(dirname(chats_dir)) where chats_dir == tmp_path/chats)."""
    puid = os.path.basename(os.path.normpath(str(tmp_path)))
    monkeypatch.setattr(_shared_state.state, "project_uuid", puid, raising=False)
    monkeypatch.setattr(_shared_state.state, "active_project_root", str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "get_active_project_root", lambda: str(tmp_path), raising=False)
    monkeypatch.setattr(_shared_state.state, "chats_dir", os.path.join(str(tmp_path), "chats"), raising=False)
    yield


@pytest.fixture
def isolated_session():
    sid = f"og-revert-{uuid.uuid4().hex}"
    yield sid
    get_default_edit_log().reset_session(sid)


@pytest.fixture
def chat_workspace(tmp_path: Path):
    """Yield (chats_dir, chat_filename, anchor_timestamp_iso). The chat
    file carries four messages -- two user/assistant pairs -- with the
    second user message (index 2) tagged with an anchor timestamp that
    bounds the EditLog scope for OG Revert."""
    chat_dir = tmp_path / "chats"
    chat_dir.mkdir()
    chat_filename = "session.json"
    anchor_ts = datetime.now(timezone.utc).isoformat()
    messages = [
        {"id": "m1", "role": "user",
         "content": [{"type": "text", "text": "draft a function"}],
         "timestamp": "2020-01-01T00:00:00+00:00"},
        {"id": "m2", "role": "assistant",
         "content": [{"type": "text", "text": "function drafted"}],
         "timestamp": "2020-01-01T00:00:01+00:00"},
        {"id": "m3", "role": "user",
         "content": [{"type": "text", "text": "now refactor it"}],
         "timestamp": anchor_ts},
        {"id": "m4", "role": "assistant",
         "content": [{"type": "text", "text": "refactor complete"}],
         "timestamp": datetime.now(timezone.utc).isoformat()},
    ]
    (chat_dir / chat_filename).write_text(
        json.dumps(messages, indent=2), encoding="utf-8"
    )
    return str(chat_dir), chat_filename, anchor_ts


@pytest.fixture
def workspace_file(tmp_path: Path):
    target = tmp_path / "code" / "service.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("post-content\n", encoding="utf-8")
    return target


# ---------------------------------------------------------------------------
# Sprint 12.6 OG Revert (scope='rewind') -- end-to-end contract
# ---------------------------------------------------------------------------


def test_og_revert_reverts_file_and_truncates_chat(
    isolated_session: str, workspace_file: Path, chat_workspace
) -> None:
    """OG Revert applies the redux-engine restore AND truncates the chat
    from the anchor onward. Per spec section 2 row 2 the anchor row itself
    is DISCARDED -- its text is auto-populated into the prompt input
    (section 11) so the row leaves chat history. On-disk shape after a
    revert at index 2: messages [m1, m2] retained, anchor m3 and trailing
    m4 discarded, ide_event row appended last."""
    chats_dir, chat_filename, _ = chat_workspace
    _seed_record(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="pre-content\n",
        post_content="post-content\n",
    )

    outcome = execute_revert_action(
        scope="rewind",
        chat_file=chat_filename,
        session_id=isolated_session,
        chats_dir=chats_dir,
        working_dir=str(workspace_file.parent.parent),
        at_message_index=2,
    )

    assert outcome.status == "ok"
    assert outcome.reverted_count == 1
    assert outcome.error_kind is None
    # Redux engine restored the backup content to disk.
    assert workspace_file.read_text(encoding="utf-8") == "pre-content\n"

    on_disk = load_chat_messages(Path(chats_dir) / chat_filename)[1]
    # Retained messages [m1, m2]; anchor m3 + trailing m4 discarded;
    # ide_event row appended last. Total rows = 3, retained_count = 2.
    assert len(on_disk) == 3
    assert outcome.new_history_length == 2
    assert on_disk[0]["id"] == "m1"
    assert on_disk[1]["id"] == "m2"
    # Anchor m3 must NOT survive the truncation.
    assert all(msg.get("id") != "m3" for msg in on_disk)

    event = on_disk[-1]
    assert event["role"] == "ide_event"
    assert event["ide_event_type"] == "og_revert"
    assert event["metadata"]["scope"] == "rewind"
    assert event["metadata"]["anchor_message_index"] == 2
    assert event["metadata"]["reverted_count"] == 1
    assert isinstance(event["metadata"]["timestamp_iso"], str)


def test_og_revert_multi_file_best_effort(
    isolated_session: str, tmp_path: Path, chat_workspace
) -> None:
    """Two files in scope: both restore. reverted_count reflects success
    count from the redux engine (per-file best-effort)."""
    chats_dir, chat_filename, _ = chat_workspace
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    file_a = work_dir / "alpha.py"
    file_b = work_dir / "beta.py"
    file_a.write_text("alpha-post\n", encoding="utf-8")
    file_b.write_text("beta-post\n", encoding="utf-8")

    _seed_record(
        session_id=isolated_session, path=str(file_a),
        pre_content="alpha-pre\n", post_content="alpha-post\n",
    )
    _seed_record(
        session_id=isolated_session, path=str(file_b),
        pre_content="beta-pre\n", post_content="beta-post\n",
    )

    outcome = execute_revert_action(
        scope="rewind",
        chat_file=chat_filename,
        session_id=isolated_session,
        chats_dir=chats_dir,
        working_dir=str(work_dir),
        at_message_index=2,
    )

    assert outcome.status == "ok"
    assert outcome.reverted_count == 2
    assert file_a.read_text(encoding="utf-8") == "alpha-pre\n"
    assert file_b.read_text(encoding="utf-8") == "beta-pre\n"


def test_og_revert_with_no_records_still_truncates(
    isolated_session: str, chat_workspace
) -> None:
    """No EditLog records for the session -- the file axis is a no-op but
    the chat axis still truncates and the ide_event row still lands. This
    is the "user clicked OG Revert on a turn that recorded zero file
    changes" path."""
    chats_dir, chat_filename, _ = chat_workspace

    outcome = execute_revert_action(
        scope="rewind",
        chat_file=chat_filename,
        session_id=isolated_session,
        chats_dir=chats_dir,
        working_dir=chats_dir,
        at_message_index=2,
    )

    assert outcome.status == "ok"
    assert outcome.reverted_count == 0
    # Anchor m3 + trailing m4 discarded; retained = [m1, m2].
    assert outcome.new_history_length == 2

    on_disk = load_chat_messages(Path(chats_dir) / chat_filename)[1]
    # 2 retained messages + 1 appended ide_event row.
    assert len(on_disk) == 3
    assert on_disk[-1]["ide_event_type"] == "og_revert"
    assert on_disk[-1]["metadata"]["reverted_count"] == 0


def test_og_revert_at_first_message_clears_entire_chat(
    isolated_session: str, chat_workspace
) -> None:
    """at_message_index=0: the anchor IS the first message, so OG Revert
    discards the entire chat history. Per BUG-3 fix the truncator's
    non-negative retain_through_index constraint is honored by clearing
    the file directly under the same per-file lock. The trailing ide_event
    row is appended last so the chat ends with exactly one row."""
    chats_dir, chat_filename, _ = chat_workspace

    outcome = execute_revert_action(
        scope="rewind",
        chat_file=chat_filename,
        session_id=isolated_session,
        chats_dir=chats_dir,
        working_dir=chats_dir,
        at_message_index=0,
    )

    assert outcome.status == "ok"
    assert outcome.new_history_length == 0

    on_disk = load_chat_messages(Path(chats_dir) / chat_filename)[1]
    # Original 4-message chat fully discarded; only the ide_event survives.
    assert len(on_disk) == 1
    assert on_disk[0]["ide_event_type"] == "og_revert"
    assert on_disk[0]["metadata"]["anchor_message_index"] == 0


def test_og_revert_rejects_negative_anchor_index(
    isolated_session: str, chat_workspace
) -> None:
    """``at_message_index=-1`` fails the validation gate before any disk
    or chat mutation. Status='error', kind='validation'."""
    chats_dir, chat_filename, _ = chat_workspace

    outcome = execute_revert_action(
        scope="rewind",
        chat_file=chat_filename,
        session_id=isolated_session,
        chats_dir=chats_dir,
        working_dir=chats_dir,
        at_message_index=-1,
    )

    assert outcome.status == "error"
    assert outcome.error_kind == "validation"
    assert outcome.reverted_count == 0


def test_og_revert_metadata_anchor_index_round_trips(
    isolated_session: str, workspace_file: Path, chat_workspace
) -> None:
    """The ide_event metadata records the exact anchor index the caller
    passed so a future chat renderer can pin the OG Revert pill to the
    correct anchor on reload."""
    chats_dir, chat_filename, _ = chat_workspace
    _seed_record(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="pre-content\n",
        post_content="post-content\n",
    )

    outcome = execute_revert_action(
        scope="rewind",
        chat_file=chat_filename,
        session_id=isolated_session,
        chats_dir=chats_dir,
        working_dir=str(workspace_file.parent.parent),
        at_message_index=2,
    )
    assert outcome.status == "ok"

    on_disk = load_chat_messages(Path(chats_dir) / chat_filename)[1]
    metadata = on_disk[-1]["metadata"]
    assert metadata["anchor_message_index"] == 2


def test_og_revert_collates_duplicate_paths(
    isolated_session: str, workspace_file: Path, chat_workspace
) -> None:
    """Two records for the same path collate to ONE disk action that lands
    on the OLDEST pre_content within the revert window (spec section 12.2).

    The path-dedup gate inside ``_execute_og_revert`` ensures the redux
    engine only classifies each path once even when the EditLog contains
    several mutations for the file within the revert window. The reverted
    backup content is the OLDEST record's pre_content -- the "backup state
    at target" the user time-travels back to.

    Multi-mutation strict-time-travel (corrected 2026-05-29)
    --------------------------------------------------------
    Per spec section 12.2 the conceptual "backup state at target" is the
    OLDEST pre_content within the revert window. ``_execute_og_revert``
    selects the oldest record per path (``oldest_by_path``) and
    ``classify_file`` carries that record's ``pre_content`` forward via
    ``FileRevertRecord.backup_content``, which ``_execute_file`` writes to
    disk. Earlier (Slice 8 v1) the execute path re-fetched
    ``most_recent_for_path`` and landed on the LATEST pre_content -- a
    documented limitation that under-reverted multi-mutation paths (e.g.
    three role creates in one chat would leave the first two behind). This
    is the Slice 12 follow-up that the original limitation note tracked.
    For a single mutation in the window the two semantics coincide.
    """
    chats_dir, chat_filename, _ = chat_workspace
    _seed_record(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="rev1-pre\n",
        post_content="rev1-post\n",
    )
    _seed_record(
        session_id=isolated_session,
        path=str(workspace_file),
        pre_content="rev2-pre\n",
        post_content="post-content\n",
    )

    outcome = execute_revert_action(
        scope="rewind",
        chat_file=chat_filename,
        session_id=isolated_session,
        chats_dir=chats_dir,
        working_dir=str(workspace_file.parent.parent),
        at_message_index=2,
    )

    assert outcome.status == "ok"
    assert outcome.reverted_count == 1
    # Disk lands on the OLDEST backup in the window (spec section 12.2):
    # the time-travel target is the state BEFORE the first mutation, so a
    # rewind spanning both records undoes BOTH, landing on "rev1-pre\n".
    # (Pre-2026-05-29 this landed on "rev2-pre\n" -- the documented v1
    # most_recent_for_path limitation, now corrected.)
    assert workspace_file.read_text(encoding="utf-8") == "rev1-pre\n"


# ---------------------------------------------------------------------------
# BUG-3-prime: anchor_message_id resolution (filtered-vs-raw index fix)
# ---------------------------------------------------------------------------


@pytest.fixture
def interleaved_chat_workspace(tmp_path: Path):
    """Chat with an ide_event row interleaved between real messages.

    Raw layout (indices):
      0: m1  role=user
      1: ev1 role=ide_event  (filtered from DOM; invisible to frontend index)
      2: m2  role=assistant
      3: m3  role=user       <- BUG-3-prime anchor target
      4: m4  role=assistant

    Frontend filtered DOM positions: m1=0, m2=1, m3=2, m4=3.
    Old code sends at_message_index=2 for m3 -> raw index 2 = m2 (wrong).
    Fixed code sends anchor_message_id="m3" -> raw index 3 (correct).
    """
    chat_dir = tmp_path / "chats"
    chat_dir.mkdir()
    chat_filename = "interleaved.json"
    anchor_ts = datetime.now(timezone.utc).isoformat()
    messages = [
        {"id": "m1", "role": "user",
         "content": [{"type": "text", "text": "first message"}],
         "timestamp": "2020-01-01T00:00:00+00:00"},
        {"id": "ev1", "role": "ide_event", "ide_event_type": "og_revert",
         "content": [{"type": "text", "text": "og_revert event row"}],
         "timestamp": "2020-01-01T00:00:01+00:00"},
        {"id": "m2", "role": "assistant",
         "content": [{"type": "text", "text": "first AI response"}],
         "timestamp": "2020-01-01T00:00:02+00:00"},
        {"id": "m3", "role": "user",
         "content": [{"type": "text", "text": "second message"}],
         "timestamp": anchor_ts},
        {"id": "m4", "role": "assistant",
         "content": [{"type": "text", "text": "second AI response"}],
         "timestamp": datetime.now(timezone.utc).isoformat()},
    ]
    (chat_dir / chat_filename).write_text(
        json.dumps(messages, indent=2), encoding="utf-8"
    )
    return str(chat_dir), chat_filename, anchor_ts


def test_og_revert_anchor_by_message_id_skips_interleaved_ide_events(
    isolated_session: str, interleaved_chat_workspace
) -> None:
    """BUG-3-prime: anchor_message_id resolves to the correct raw index
    even when ide_event rows are interleaved before the anchor.

    Raw indices: m1=0, ev1=1, m2=2, m3=3, m4=4.
    anchor_message_id="m3" must resolve to raw index 3, retaining
    [m1, ev1, m2]. Sending at_message_index=2 (the stale filtered-DOM
    position) would instead truncate at raw index 2, incorrectly
    discarding m2.
    """
    chats_dir, chat_filename, _ = interleaved_chat_workspace

    outcome = execute_revert_action(
        scope="rewind",
        chat_file=chat_filename,
        session_id=isolated_session,
        chats_dir=chats_dir,
        working_dir=chats_dir,
        anchor_message_id="m3",
    )

    assert outcome.status == "ok"
    assert outcome.new_history_length == 3  # m1, ev1, m2 retained

    on_disk = load_chat_messages(Path(chats_dir) / chat_filename)[1]
    # m1, ev1, m2 retained; m3 (anchor) + m4 discarded; ide_event appended.
    assert len(on_disk) == 4
    assert on_disk[0]["id"] == "m1"
    assert on_disk[1]["id"] == "ev1"
    assert on_disk[2]["id"] == "m2"
    assert all(msg.get("id") not in ("m3", "m4") for msg in on_disk)
    assert on_disk[-1]["role"] == "ide_event"
    assert on_disk[-1]["ide_event_type"] == "og_revert"
    assert on_disk[-1]["metadata"]["anchor_message_index"] == 3


def test_og_revert_anchor_by_message_id_clear_all_with_leading_event(
    isolated_session: str, interleaved_chat_workspace
) -> None:
    """anchor_message_id="m1" resolves to raw index 0 -- the clear-all path.

    Even with ev1 present at index 0 in an alternative layout, this
    fixture's m1 IS at index 0, so retain_through = -1 clears the
    entire history. The single ide_event row is the only on-disk survivor.
    """
    chats_dir, chat_filename, _ = interleaved_chat_workspace

    outcome = execute_revert_action(
        scope="rewind",
        chat_file=chat_filename,
        session_id=isolated_session,
        chats_dir=chats_dir,
        working_dir=chats_dir,
        anchor_message_id="m1",
    )

    assert outcome.status == "ok"
    assert outcome.new_history_length == 0

    on_disk = load_chat_messages(Path(chats_dir) / chat_filename)[1]
    assert len(on_disk) == 1
    assert on_disk[0]["role"] == "ide_event"
    assert on_disk[0]["ide_event_type"] == "og_revert"
    assert on_disk[0]["metadata"]["anchor_message_index"] == 0


def test_og_revert_unknown_anchor_message_id_returns_validation_error(
    isolated_session: str, chat_workspace
) -> None:
    """anchor_message_id that matches no chat message fails with validation error.

    No at_message_index fallback provided, so _execute_og_revert returns
    a validation outcome without mutating disk or chat history.
    """
    chats_dir, chat_filename, _ = chat_workspace

    outcome = execute_revert_action(
        scope="rewind",
        chat_file=chat_filename,
        session_id=isolated_session,
        chats_dir=chats_dir,
        working_dir=chats_dir,
        anchor_message_id="nonexistent_message_id",
    )

    assert outcome.status == "error"
    assert outcome.error_kind == "validation"
    assert outcome.reverted_count == 0


# ---------------------------------------------------------------------------
# BUG-3-triple-prime: route-level anchor_message_id forwarding
#
# Tests below exercise _handle_execute via handle_post (HTTP route layer) so
# the forwarding gap is visible. The 10 tests above call execute_revert_action
# directly and would pass even without the route-level fix.
# ---------------------------------------------------------------------------


class _StubHandler:
    """Minimal HTTP handler stand-in for route dispatch tests.

    Mirrors the surface consumed by handler_utils.send_json_response and
    read_json_body so tests can assert against status + body without
    spinning up a real server.
    """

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


@pytest.fixture
def isolated_chats_dir(tmp_path: Path):
    target = tmp_path / "chats"
    target.mkdir()
    # Preview/execute handlers resolve _resolve_chats_dir in the _execute leaf
    # (Sprint 12.8 decompose); patch where the handler looks the name up.
    with mock.patch.object(
        engine_rebuild_revert_execute, "_resolve_chats_dir", return_value=str(target)
    ):
        yield target


@pytest.fixture
def isolated_working_dir(tmp_path: Path):
    target = tmp_path / "workspace"
    target.mkdir()
    with mock.patch.object(
        engine_rebuild_revert_execute, "_resolve_working_dir", return_value=str(target)
    ):
        yield target


def _issue_rewind_preview_token(
    chat_filename: str,
    session_id: str,
    *,
    anchor_message_id: str | None = None,
    at_message_index: int | None = None,
) -> str:
    """Call the preview endpoint and return the issued confirm_token."""
    body: dict = {
        "scope": "rewind",
        "chat_file": chat_filename,
        "session_id": session_id,
    }
    if anchor_message_id is not None:
        body["anchor_message_id"] = anchor_message_id
    if at_message_index is not None:
        body["at_message_index"] = at_message_index
    handler = _make_handler(body)
    engine_rebuild_revert.handle_post(handler, PREVIEW_PATH)
    assert handler.status == 200, (
        f"preview returned {handler.status}: {handler.body}"
    )
    return handler.body["confirm_token"]


def _write_chat(chats_dir: Path, filename: str, messages: list) -> None:
    (chats_dir / filename).write_text(
        json.dumps(messages, indent=2, ensure_ascii=False), encoding="utf-8"
    )


# BUG-3-triple-prime primary defect signature test (STEP 2 -- must fail at HEAD 12e1340)

def test_execute_route_forwards_anchor_message_id_to_action(
    isolated_session: str,
    isolated_chats_dir: Path,
) -> None:
    """BUG-3-triple-prime: _handle_execute must forward anchor_message_id to
    execute_revert_action. At HEAD 12e1340 the field is dropped and the route
    returns HTTP 500 'OG Revert requires a non-negative at_message_index'.

    Fixed route returns HTTP 200; chat is truncated at the anchor row and an
    ide_event is appended. No EditLog records are seeded so reverted_count=0.
    """
    anchor_id = "msg_test_abc"
    anchor_ts = datetime.now(timezone.utc).isoformat()
    messages = [
        {"id": "m1", "role": "user",
         "content": [{"type": "text", "text": "first"}],
         "timestamp": "2020-01-01T00:00:00+00:00"},
        {"id": "m2", "role": "assistant",
         "content": [{"type": "text", "text": "response"}],
         "timestamp": "2020-01-01T00:00:01+00:00"},
        {"id": anchor_id, "role": "user",
         "content": [{"type": "text", "text": "anchor turn"}],
         "timestamp": anchor_ts},
        {"id": "m4", "role": "assistant",
         "content": [{"type": "text", "text": "after anchor"}],
         "timestamp": datetime.now(timezone.utc).isoformat()},
    ]
    chat_filename = "bug3triple.json"
    _write_chat(isolated_chats_dir, chat_filename, messages)

    token = _issue_rewind_preview_token(
        chat_filename, isolated_session, anchor_message_id=anchor_id,
    )

    handler = _make_handler({
        "scope": "rewind",
        "chat_file": chat_filename,
        "session_id": isolated_session,
        "anchor_message_id": anchor_id,
        "at_message_index": None,
        "confirm_token": token,
    })
    engine_rebuild_revert.handle_post(handler, EXECUTE_PATH)

    assert handler.status == 200
    body = handler.body
    assert body["ok"] is True
    assert body["reverted_count"] == 0

    on_disk = load_chat_messages(isolated_chats_dir / chat_filename)[1]
    # m1 + m2 retained; anchor (msg_test_abc) + m4 discarded; ide_event appended.
    assert len(on_disk) == 3
    assert on_disk[0]["id"] == "m1"
    assert on_disk[1]["id"] == "m2"
    assert on_disk[-1]["role"] == "ide_event"
    assert on_disk[-1]["ide_event_type"] == "og_revert"
    assert on_disk[-1]["metadata"]["anchor_message_index"] == 2


# Supporting integration tests (STEP 6) -- REVERT-D2, REVERT-D3, token-replay

def test_execute_route_anchor_at_index_zero_clears_chat_via_msg_id(
    isolated_session: str,
    isolated_chats_dir: Path,
) -> None:
    """REVERT-D2: anchor_message_id resolves to raw index 0 -- the clear-all
    path. The execute route must forward anchor_message_id so the at-zero
    branch triggers correctly (at_message_index=None from the frontend)."""
    anchor_id = "msg_zero"
    messages = [
        {"id": anchor_id, "role": "user",
         "content": [{"type": "text", "text": "very first"}],
         "timestamp": datetime.now(timezone.utc).isoformat()},
        {"id": "m2", "role": "assistant",
         "content": [{"type": "text", "text": "response to very first"}],
         "timestamp": datetime.now(timezone.utc).isoformat()},
    ]
    chat_filename = "revert_d2.json"
    _write_chat(isolated_chats_dir, chat_filename, messages)

    token = _issue_rewind_preview_token(
        chat_filename, isolated_session, anchor_message_id=anchor_id,
    )
    handler = _make_handler({
        "scope": "rewind",
        "chat_file": chat_filename,
        "session_id": isolated_session,
        "anchor_message_id": anchor_id,
        "at_message_index": None,
        "confirm_token": token,
    })
    engine_rebuild_revert.handle_post(handler, EXECUTE_PATH)

    assert handler.status == 200
    body = handler.body
    assert body["ok"] is True
    # at_message_index=0 clears the entire history; only the ide_event survives.
    assert body["new_history_length"] == 0

    on_disk = load_chat_messages(isolated_chats_dir / chat_filename)[1]
    assert len(on_disk) == 1
    assert on_disk[0]["role"] == "ide_event"
    assert on_disk[0]["ide_event_type"] == "og_revert"
    assert on_disk[0]["metadata"]["anchor_message_index"] == 0


def test_execute_route_anchor_resolves_past_interleaved_ide_events(
    isolated_session: str,
    isolated_chats_dir: Path,
) -> None:
    """REVERT-D3: anchor_message_id='m3' in a chat with an interleaved
    ide_event row resolves to raw index 3 (not filtered-DOM index 2).

    Raw layout: 0=m1 user, 1=ev1 ide_event, 2=m2 assistant, 3=m3 user, 4=m4.
    The execute route must forward anchor_message_id so id-based resolution
    fires and the truncation boundary is raw index 3, retaining [m1, ev1, m2].
    """
    anchor_ts = datetime.now(timezone.utc).isoformat()
    messages = [
        {"id": "m1", "role": "user",
         "content": [{"type": "text", "text": "first message"}],
         "timestamp": "2020-01-01T00:00:00+00:00"},
        {"id": "ev1", "role": "ide_event", "ide_event_type": "og_revert",
         "content": [{"type": "text", "text": "prior og_revert event"}],
         "timestamp": "2020-01-01T00:00:01+00:00"},
        {"id": "m2", "role": "assistant",
         "content": [{"type": "text", "text": "first response"}],
         "timestamp": "2020-01-01T00:00:02+00:00"},
        {"id": "m3", "role": "user",
         "content": [{"type": "text", "text": "anchor turn"}],
         "timestamp": anchor_ts},
        {"id": "m4", "role": "assistant",
         "content": [{"type": "text", "text": "anchor response"}],
         "timestamp": datetime.now(timezone.utc).isoformat()},
    ]
    chat_filename = "revert_d3.json"
    _write_chat(isolated_chats_dir, chat_filename, messages)

    token = _issue_rewind_preview_token(
        chat_filename, isolated_session, anchor_message_id="m3",
    )
    handler = _make_handler({
        "scope": "rewind",
        "chat_file": chat_filename,
        "session_id": isolated_session,
        "anchor_message_id": "m3",
        "at_message_index": None,
        "confirm_token": token,
    })
    engine_rebuild_revert.handle_post(handler, EXECUTE_PATH)

    assert handler.status == 200
    body = handler.body
    assert body["ok"] is True
    # raw index 3 retained_through=2; [m1, ev1, m2] survive; anchor m3 + m4 discarded.
    assert body["new_history_length"] == 3

    on_disk = load_chat_messages(isolated_chats_dir / chat_filename)[1]
    # m1, ev1, m2 retained; m3 (anchor) and m4 discarded; ide_event appended last.
    assert len(on_disk) == 4
    assert on_disk[0]["id"] == "m1"
    assert on_disk[1]["id"] == "ev1"
    assert on_disk[2]["id"] == "m2"
    assert all(msg.get("id") not in ("m3", "m4") for msg in on_disk)
    assert on_disk[-1]["role"] == "ide_event"
    assert on_disk[-1]["metadata"]["anchor_message_index"] == 3


def test_execute_route_rejects_token_replay_across_different_anchor_ids(
    isolated_session: str,
    isolated_chats_dir: Path,
) -> None:
    """Secondary fix: the confirm_token is bound to anchor_message_id so a
    token issued for anchor 'msg_A' cannot be replayed against anchor 'msg_B'.

    Before the secondary fix (line 1065 + preview token-payload update) the
    stale-token check omits anchor_message_id and the replay succeeds (wrong).
    After the fix the check returns HTTP 409 stale_confirm_token.
    """
    messages = [
        {"id": "msg_A", "role": "user",
         "content": [{"type": "text", "text": "turn A"}],
         "timestamp": "2020-01-01T00:00:00+00:00"},
        {"id": "msg_B", "role": "user",
         "content": [{"type": "text", "text": "turn B"}],
         "timestamp": datetime.now(timezone.utc).isoformat()},
    ]
    chat_filename = "replay_test.json"
    _write_chat(isolated_chats_dir, chat_filename, messages)

    # Issue a token bound to anchor msg_A.
    token_for_a = _issue_rewind_preview_token(
        chat_filename, isolated_session, anchor_message_id="msg_A",
    )

    # Attempt to replay the token against a different anchor (msg_B).
    handler = _make_handler({
        "scope": "rewind",
        "chat_file": chat_filename,
        "session_id": isolated_session,
        "anchor_message_id": "msg_B",
        "at_message_index": None,
        "confirm_token": token_for_a,
    })
    engine_rebuild_revert.handle_post(handler, EXECUTE_PATH)

    assert handler.status == 409
    assert handler.body["code"] == "stale_confirm_token"
