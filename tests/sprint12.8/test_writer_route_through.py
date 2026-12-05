"""Track-3 S1a.2b -- NON-LIVE RMW writer route-through tests.

Each migrated writer must, on a WRAPPED ``{chat_uuid, messages}`` fixture,
preserve the uuid (write back wrapped, never flatten). On a BARE fixture, the
writer's next write now MINTS the wrapped envelope (Track-3 S1b create-mint +
lazy-wrap-on-next-write convergence; the S1a "stays bare" assertions were
flipped to assert mint when create-mint went live).

Writers exercised directly here (callable without an HTTP handler):
  4a -- chat_history_writer (_upsert_assistant_entry / _persist_error_entry /
        _delete_error_entry / _recovery_scan_at_boot)
  4b -- chat_history_truncator.truncate (wrapped-preservation; bare-stays-bare)
  4f -- fork_engine.create_fork (bare provenance shape preserved)

The HTTP-handler writers (4c chat_mutation_*, 4d chat.py / external_ai_nonstream,
4e engine_rebuild_revert) are exercised in test_writer_route_through_handlers.py.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from server.core.chat_io import load_chat_messages, save_chat_messages


# ---------------------------------------------------------------------------
# 4a -- chat_history_writer (already format-preserving in S1a; route-through
# refactor for the grep invariant -- these are regression guards: GREEN both
# before and after migration).
# ---------------------------------------------------------------------------

from server.routes import chat_history_writer as chw


def test_upsert_preserves_wrapped_uuid(tmp_path):
    p = tmp_path / "c.json"
    save_chat_messages(p, "u1", [{"id": "m1", "role": "user"}])
    chw._upsert_assistant_entry(
        p, "a1", "Claude", "claude",
        [{"type": "text", "text": "hi"}], completed=True,
    )
    uuid, msgs = load_chat_messages(p)
    assert uuid == "u1"
    assert [m["id"] for m in msgs] == ["m1", "a1"]


def test_upsert_mints_then_preserves(tmp_path):
    # S1b convergence: the bare create now MINTS; the upsert reads the minted
    # uuid and preserves it (was: bare-stays-bare). Intent preserved -- the
    # writer loses no data and now carries identity.
    p = tmp_path / "c.json"
    save_chat_messages(p, None, [{"id": "m1", "role": "user"}])
    uuid, _ = load_chat_messages(p)
    assert isinstance(uuid, str) and len(uuid) == 32
    chw._upsert_assistant_entry(
        p, "a1", "Claude", "claude",
        [{"type": "text", "text": "hi"}], completed=True,
    )
    u2, msgs = load_chat_messages(p)
    assert u2 == uuid                                   # identity preserved across the upsert
    assert [m["id"] for m in msgs] == ["m1", "a1"]


def test_persist_error_entry_preserves_wrapped_uuid(tmp_path):
    p = tmp_path / "c.json"
    save_chat_messages(p, "u2", [{"id": "m1", "role": "user"}])
    chw._persist_error_entry(p, "Claude", "claude", {"message": "boom"})
    uuid, msgs = load_chat_messages(p)
    assert uuid == "u2"
    assert msgs[-1]["role"] == "error"


def test_delete_error_entry_preserves_wrapped_uuid(tmp_path):
    p = tmp_path / "c.json"
    save_chat_messages(p, "u3", [{"id": "m1", "role": "user"}])
    err = chw._persist_error_entry(p, "Claude", "claude", {"message": "boom"})
    assert chw._delete_error_entry(p, err["id"]) is True
    uuid, msgs = load_chat_messages(p)
    assert uuid == "u3"
    assert all(m.get("role") != "error" for m in msgs)


def test_recovery_scan_preserves_wrapped_uuid(tmp_path):
    chats_dir = tmp_path / "chats"
    chats_dir.mkdir()
    p = chats_dir / "c.json"
    save_chat_messages(p, "u4", [
        {"id": "m1", "role": "assistant", "completed": False,
         "content": [{"type": "text", "text": "partial"}]},
    ])
    chw._recovery_scan_at_boot(tmp_path)
    uuid, msgs = load_chat_messages(p)
    assert uuid == "u4"
    assert msgs[0]["interrupted"] is True


# ---------------------------------------------------------------------------
# 4b -- chat_history_truncator.truncate
# ---------------------------------------------------------------------------

from server.engine_rebuild.chat_history_truncator import truncate


def _wrapped_chat(tmp_path: Path, uuid: str, count: int) -> Path:
    p = tmp_path / "session.json"
    save_chat_messages(p, uuid, [
        {"id": f"msg_{i:03d}", "role": "user" if i % 2 == 0 else "assistant",
         "content": [{"type": "text", "text": f"m{i}"}]}
        for i in range(count)
    ])
    return p


def test_truncate_wrapped_preserves_uuid(tmp_path):
    """RED pre-migration: today the truncator raises ValueError on a wrapped
    chat (top-level dict is not a list). After routing through
    load_chat_messages(strict=True) it truncates and stays wrapped."""
    p = _wrapped_chat(tmp_path, "u1", 10)
    result = truncate(str(p), retain_through_index=4)
    assert result["retained_count"] == 5
    uuid, msgs = load_chat_messages(p)
    assert uuid == "u1"
    assert len(msgs) == 5
    assert msgs[-1]["id"] == "msg_004"


def test_truncate_mints_then_stays_wrapped(tmp_path):
    # S1b convergence: the bare create now MINTS; truncate preserves the minted
    # identity (was: bare-stays-bare).
    p = tmp_path / "session.json"
    save_chat_messages(p, None, [
        {"id": f"msg_{i:03d}", "content": [{"type": "text", "text": f"m{i}"}]}
        for i in range(6)
    ])
    uuid, _ = load_chat_messages(p)
    assert isinstance(uuid, str) and len(uuid) == 32
    truncate(str(p), retain_through_index=2)
    u2, msgs = load_chat_messages(p)
    assert u2 == uuid
    assert len(msgs) == 3


def test_truncate_wrapped_malformed_still_raises(tmp_path):
    """A genuinely-malformed chat (dict that is neither a list nor a valid
    envelope) still REFUSES the destructive rewrite (strict=True)."""
    p = tmp_path / "bad.json"
    p.write_text(json.dumps({"role": "not a chat"}), encoding="utf-8")
    with pytest.raises(ValueError):
        truncate(str(p), retain_through_index=0)


# ---------------------------------------------------------------------------
# 4f -- fork_engine.create_fork (bare provenance shape preserved; route-through)
# ---------------------------------------------------------------------------

from server.engine_rebuild.fork_engine import create_fork


def test_fork_mints_own_uuid(tmp_path):
    # S1b obligation 1 (fork-mint): a NEW fork file MINTS its OWN fresh uuid via
    # the chokepoint (create_fork writes chat_uuid=None on an absent file -> mint;
    # ZERO site edits in fork_engine). The provenance sentinel + carried messages
    # are unchanged; the fork's uuid is distinct from the parent's.
    chats_dir = tmp_path
    parent = chats_dir / "Parent.json"
    save_chat_messages(parent, None, [
        {"id": "u1", "role": "user", "content": [{"type": "text", "text": "hi"}]},
        {"id": "a1", "role": "assistant", "content": [{"type": "text", "text": "yo"}]},
        {"id": "u2", "role": "user", "content": [{"type": "text", "text": "more"}]},
    ])
    parent_uuid, _ = load_chat_messages(parent)
    result = create_fork("Parent.json", "u2", chats_dir=str(chats_dir))
    fork_uuid, fork_msgs = load_chat_messages(Path(result.fork_chat_path))
    assert isinstance(fork_uuid, str) and len(fork_uuid) == 32   # fork minted
    assert fork_uuid != parent_uuid                              # its OWN identity
    assert fork_msgs[0]["role"] == "fork_provenance"
    assert fork_msgs[0]["metadata"]["parent_chat_id"] == "Parent.json"
    assert [m["id"] for m in fork_msgs[1:]] == ["u1", "a1"]
