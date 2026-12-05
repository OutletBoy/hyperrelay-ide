"""Track-3 S1b-m -- chokepoint create-mint + ADR-038 env-split guard.

Every chat converges to the wrapped {chat_uuid, messages} envelope via the
SINGLE edit in save_chat_messages: mint on create (absent/bare) + lazy
wrap-on-next-write. ADR-038 guard policy: dev/CI (HYPERRELAY_GUARD_RAISE=1,
set globally in conftest.py) RAISES on a flatten attempt; prod (unset)
PRESERVES + observes. PRIME INVARIANT: never silently flatten, anywhere.

Note (plan-internal correction, universal-test-discipline §9): the conftest
sets raise-mode for EVERY test, so any test exercising the preserve path
(careless None over a wrapped chat) MUST delenv to reach prod mode. The plan's
M1 Step 4 named two such tests; test_mint_is_stable_not_recomputed is a third
(it asserts preserve-stability) and delenvs here.
"""
import json

import pytest

from server.core.chat_io import load_chat_messages, save_chat_messages


def test_mint_on_create(tmp_path):
    p = tmp_path / "new.json"
    save_chat_messages(p, None, [{"id": "m1"}])          # create: file absent
    uuid, msgs = load_chat_messages(p)
    assert isinstance(uuid, str) and len(uuid) == 32     # minted uuid4 hex
    assert msgs == [{"id": "m1"}]


def test_wrap_on_next_write_converges_bare(tmp_path):
    p = tmp_path / "old.json"
    p.write_text(json.dumps([{"id": "m1"}]), encoding="utf-8")   # pre-flip bare chat
    save_chat_messages(p, None, [{"id": "m1"}, {"id": "m2"}])    # its next write
    uuid, msgs = load_chat_messages(p)
    assert isinstance(uuid, str) and len(uuid) == 32     # lazily wrapped
    assert len(msgs) == 2


def test_mint_is_stable_not_recomputed(tmp_path, monkeypatch):
    # Plan-internal correction (universal-test-discipline §9): this exercises the
    # PRESERVE path (careless None over a wrapped chat), so it must run in prod
    # mode -- under the conftest's global raise-mode it would raise instead.
    monkeypatch.delenv("HYPERRELAY_GUARD_RAISE", raising=False)
    p = tmp_path / "c.json"
    save_chat_messages(p, None, [])
    first, _ = load_chat_messages(p)
    save_chat_messages(p, None, [{"id": "m1"}])          # careless None again
    second, _ = load_chat_messages(p)
    assert first == second                               # guard preserves; never re-mints


def test_guard_raises_in_dev_ci_on_flatten_attempt(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPERRELAY_GUARD_RAISE", "1")
    p = tmp_path / "c.json"
    save_chat_messages(p, "u-keep", [{"id": "m1"}])
    with pytest.raises(ValueError):                      # ADR-038: dev/CI = fail-fast
        save_chat_messages(p, None, [{"id": "m1"}, {"id": "m2"}])
    assert load_chat_messages(p)[0] == "u-keep"          # and nothing flattened


def test_guard_preserves_in_prod_mode(tmp_path, monkeypatch):
    monkeypatch.delenv("HYPERRELAY_GUARD_RAISE", raising=False)
    p = tmp_path / "c.json"
    save_chat_messages(p, "u-keep", [{"id": "m1"}])
    save_chat_messages(p, None, [{"id": "m1"}, {"id": "m2"}])    # prod: preserve+observe
    assert load_chat_messages(p) == ("u-keep", [{"id": "m1"}, {"id": "m2"}])


def test_unreadable_guard_read_refuses_never_flattens(tmp_path, monkeypatch):
    # ADR-038 m3: persistent guard-read failure -> prod REFUSES the write.
    monkeypatch.delenv("HYPERRELAY_GUARD_RAISE", raising=False)
    p = tmp_path / "c.json"
    save_chat_messages(p, "u-keep", [{"id": "m1"}])
    import server.core.chat_io as cio
    real = cio._guard_read
    monkeypatch.setattr(cio, "_guard_read", lambda path: (None, False))  # simulate persistent failure
    with pytest.raises(OSError):                          # refused like any disk failure
        save_chat_messages(p, None, [{"id": "m2"}])
    monkeypatch.setattr(cio, "_guard_read", real)
    assert load_chat_messages(p) == ("u-keep", [{"id": "m1"}])           # untouched


# --- M2 convergence: create hooks + fork-mint route through the single chokepoint ---

def test_create_hook_init_json_file_mints(tmp_path):
    # M2a: the chat-file create hook routes [] through the chokepoint -> MINT
    # (zero site edits in chat_helpers; the chokepoint mints on an absent file).
    from server.routes.chat_helpers import init_json_file
    p = tmp_path / "fresh.json"
    init_json_file(str(p), [])
    uuid, msgs = load_chat_messages(p)
    assert isinstance(uuid, str) and len(uuid) == 32
    assert msgs == []


def test_fork_mints_fresh_uuid_distinct_from_parent(tmp_path):
    # M2b / obligation 1 (F6a read-back): a fork of a wrapped parent mints its OWN
    # fresh uuid via the chokepoint (create_fork writes chat_uuid=None on an absent
    # file -> mint), distinct from the parent's. Verified via load_chat_messages.
    from pathlib import Path
    from server.engine_rebuild.fork_engine import create_fork
    parent = tmp_path / "Parent.json"
    save_chat_messages(parent, None, [
        {"id": "u1", "role": "user", "content": [{"type": "text", "text": "hi"}]},
        {"id": "a1", "role": "assistant", "content": [{"type": "text", "text": "yo"}]},
        {"id": "u2", "role": "user", "content": [{"type": "text", "text": "more"}]},
    ])
    parent_uuid, _ = load_chat_messages(parent)
    result = create_fork("Parent.json", "u2", chats_dir=str(tmp_path))
    fork_uuid, fork_msgs = load_chat_messages(Path(result.fork_chat_path))
    assert isinstance(fork_uuid, str) and len(fork_uuid) == 32
    assert fork_uuid != parent_uuid                              # fork's OWN identity
    assert [m["id"] for m in fork_msgs[1:]] == ["u1", "a1"]


# --- M3 byte-restore identity re-assert (obligation 2) ---

def test_reassert_rewraps_bare_restore_under_chats_dir(tmp_path):
    from server.core.chat_io import (
        chat_uuid_before_restore,
        reassert_chat_identity_after_restore,
    )
    chats = tmp_path / "chats"; chats.mkdir()
    p = chats / "c.json"
    save_chat_messages(p, None, [{"id": "m1"}])              # mint -> wrapped (live uuid)
    pre = chat_uuid_before_restore(p, str(chats))
    assert isinstance(pre, str) and len(pre) == 32
    # Simulate a stale BARE byte-restore replaying pre-mint captured bytes.
    p.write_text(json.dumps([{"id": "m1"}, {"id": "m2"}]), encoding="utf-8")
    rewrapped = reassert_chat_identity_after_restore(p, str(chats), pre)
    assert rewrapped is True
    uuid, msgs = load_chat_messages(p)
    assert uuid == pre and len(msgs) == 2                    # identity restored, bytes kept


def test_reassert_noop_when_restore_already_wrapped(tmp_path):
    from server.core.chat_io import (
        chat_uuid_before_restore,
        reassert_chat_identity_after_restore,
    )
    chats = tmp_path / "chats"; chats.mkdir()
    p = chats / "c.json"
    save_chat_messages(p, None, [{"id": "m1"}])
    pre = chat_uuid_before_restore(p, str(chats))
    # Restored bytes carry their OWN legitimately-captured identity -> byte-faithful.
    p.write_text(json.dumps({"chat_uuid": "u-captured", "messages": [{"id": "x"}]}), encoding="utf-8")
    assert reassert_chat_identity_after_restore(p, str(chats), pre) is False
    assert load_chat_messages(p) == ("u-captured", [{"id": "x"}])


def test_reassert_noop_for_non_chat_path(tmp_path):
    from server.core.chat_io import (
        chat_uuid_before_restore,
        reassert_chat_identity_after_restore,
    )
    chats = tmp_path / "chats"; chats.mkdir()
    src = tmp_path / "src"; src.mkdir()
    f = src / "code.py"
    f.write_text("print('hi')", encoding="utf-8")
    pre = chat_uuid_before_restore(f, str(chats))            # not under chats -> None
    assert pre is None
    assert reassert_chat_identity_after_restore(f, str(chats), pre) is False
    assert f.read_text(encoding="utf-8") == "print('hi')"   # untouched byte-restore


def test_revert_last_rewraps_chat_flattened_by_bare_restore(tmp_path, monkeypatch):
    # Obligation 2 end-to-end: a wrapped live chat whose EditLog pre_content is a
    # stale BARE capture is reverted -> the bytes restore AND the live uuid is
    # re-asserted (not flattened).
    import uuid as _uuid
    from datetime import datetime, timezone
    from server.engine_rebuild.edit_log import (
        FileEditRecord, compute_content_hash, get_default_edit_log,
    )
    from server.routes import engine_rebuild_revert
    from server.routes.engine_rebuild_revert import revert_last

    chats = tmp_path / "chats"; chats.mkdir()
    monkeypatch.setattr(engine_rebuild_revert.state, "chats_dir", str(chats))
    p = chats / "c.json"
    save_chat_messages(p, "u-live", [{"id": "m1"}])         # wrapped live chat
    current = p.read_text(encoding="utf-8")                 # the on-disk post-state
    sid = f"test-{_uuid.uuid4().hex}"
    stale_bare = json.dumps([{"id": "m1"}])                 # pre-mint (bare) capture
    get_default_edit_log().record(FileEditRecord(
        edit_id=_uuid.uuid4().hex, session_id=sid,
        timestamp_iso=datetime.now(timezone.utc).isoformat(),
        path=str(p), operation="edit",
        pre_content=stale_bare, pre_content_hash=compute_content_hash(stale_bare),
        post_content_hash=compute_content_hash(current), is_create=False,
    ))
    try:
        result = revert_last(sid, str(p), chats_dir=str(chats))
        assert result.reverted is True
        uuid_after, msgs = load_chat_messages(p)
        assert uuid_after == "u-live"                       # identity re-asserted, not flattened
        assert msgs == [{"id": "m1"}]
    finally:
        get_default_edit_log().reset_session(sid)


# --- M5 mint single-call invariant (flips the S1a zero-call rule) ---

@pytest.mark.gate
def test_ensure_chat_uuid_minted_only_by_the_chokepoint():
    # S1b invariant: ensure_chat_uuid is now CALLED but from EXACTLY ONE site --
    # inside save_chat_messages (chat_io.py). Any other call site = a second mint
    # path = DEFECT. One-line greppable source census.
    from pathlib import Path
    call_sites = [
        f"{p.as_posix()}:{i}"
        for p in Path("server").rglob("*.py")
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if "ensure_chat_uuid(" in line
        and not line.lstrip().startswith("def ensure_chat_uuid")
    ]
    assert len(call_sites) == 1, f"mint must have EXACTLY ONE call site, got {call_sites}"
    assert call_sites[0].startswith("server/core/chat_io.py:"), call_sites
