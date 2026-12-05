"""Cross-registry lost-update tripwire (Track-3 S1a.2c).

Two writers RMW the same chat file. PRE-unify, one writes under registry **A**
(`chat_file_lock`, the streaming-writer shape) and one under registry **B**
(`FileLockManager`, the route shape this slice switches): the two registries key
their dicts differently (`realpath` vs `abspath().lower()`) so they do NOT
serialize -> concurrent read-modify-write appends clobber one another and updates
are lost. POST-unify (every chat RMW on registry A) a single shared lock
serializes all writers -> zero lost appends.

`test_unified_registry_loses_no_appends` is the PERMANENT tripwire: three writers,
all on registry A, must lose nothing.

Failing-first provenance (recorded 2026-06-12, BEFORE the Task-2 registry switch):
a transient `test_cross_registry_loses_appends_RED` ran writer A on registry A and
writer B on registry B (`FileLockManager`) directly. PRE-unify it observed lost
updates -- `assert 50 == 100` (half the appends clobbered) plus a Windows
`os.replace` `[WinError 5]` collision (two un-serialized writers racing the atomic
rename). The unified test below passed cleanly in the same run (150 appends, zero
loss). That RED proof drove the two registries directly, so the route edits could
not make it pass; it was deleted once it recorded the slice's reason-to-exist. See
the S1a.2c handback for the verbatim output.
"""
import threading
import time
from pathlib import Path

from server.core.chat_io import load_chat_messages, save_chat_messages
from server.engine_rebuild.chat_file_lock import acquire as _acquire_chat_lock

_NONSTREAM_SRC = (
    Path(__file__).resolve().parents[2]
    / "server" / "routes" / "external_ai_nonstream.py"
)


def _rmw_append(path, lock_cm, tag, n, *, settle=0.001):
    """One writer: ``n`` read-modify-write appends, each under ``lock_cm(path)``.

    A tiny ``settle`` sleep between the read and the write widens the RMW window
    so an UN-serialized peer (a writer holding a *different* registry's lock)
    reliably reads the same base and clobbers this writer's append. Under a SHARED
    registry the lock serializes the whole span, so the window is harmless.
    """
    for i in range(n):
        with lock_cm(path):
            uuid, msgs = load_chat_messages(path)
            time.sleep(settle)
            msgs.append({"id": f"{tag}-{i}"})
            save_chat_messages(path, uuid, msgs)


def test_unified_registry_loses_no_appends(tmp_path):
    """Three writers all on registry A -> a single shared lock serializes every
    RMW -> all 150 appends land (zero lost updates)."""
    p = tmp_path / "c.json"
    save_chat_messages(p, None, [])
    threads = [
        threading.Thread(target=_rmw_append, args=(p, _acquire_chat_lock, t, 50))
        for t in ("a", "b", "c")
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    _, msgs = load_chat_messages(p)
    assert len(msgs) == 150


# ---------------------------------------------------------------------------
# Task 3e -- the non-stream handler's re-read-before-append restructure.
#
# `handle_external_ai_nonstream` reads chat history (feeds the prompt) -> makes a
# multi-second PROVIDER call -> appends the AI turn -> saves. Saving the stale
# pre-call snapshot clobbers any turn persisted DURING the provider call. The fix:
# at save time, take the chat lock and RE-READ before appending, so concurrent
# turns survive (and no lock is held across the network call). The handler itself
# is untestable as a unit (provider network I/O + on-disk config), so the bug is
# proven via (1) a behavioral oracle on the block's logic and (2) a Tier-B source
# tripwire that binds the shipped handler to the re-read-under-lock shape.
# ---------------------------------------------------------------------------


def test_stale_read_loses_concurrent_write_reread_survives(tmp_path):
    """Oracle (function-of-the-block): a STALE-snapshot save clobbers a turn that
    landed during the provider call; a RE-READ-under-lock save preserves it.

    S1b: the create mints, and writers thread the minted uuid forward (passing
    None over a wrapped chat would be a flatten attempt -> raises under dev/CI).
    The bug being demonstrated is about MESSAGE content, not identity."""
    # STALE-read path (the pre-3e bug)
    p1 = tmp_path / "stale.json"
    save_chat_messages(p1, None, [{"id": "user"}])                     # create -> mint
    uuid1, stale_history = load_chat_messages(p1)                      # feeds the prompt
    save_chat_messages(p1, uuid1, [{"id": "user"}, {"id": "fast_follow"}])  # turn lands mid-call
    stale_history.append({"id": "ai"})                                # append to STALE snapshot
    save_chat_messages(p1, uuid1, stale_history)
    _u, got = load_chat_messages(p1)
    assert [m["id"] for m in got] == ["user", "ai"]                   # fast_follow LOST (the bug)

    # RE-READ-under-lock path (the 3e fix)
    p2 = tmp_path / "fixed.json"
    save_chat_messages(p2, None, [{"id": "user"}])                    # create -> mint
    uuid2, _prompt_history = load_chat_messages(p2)                   # feeds the prompt (discarded at save)
    save_chat_messages(p2, uuid2, [{"id": "user"}, {"id": "fast_follow"}])  # turn lands mid-call
    new_message = {"id": "ai"}
    with _acquire_chat_lock(str(p2)):
        chat_uuid, history = load_chat_messages(p2)                   # RE-READ under lock
        history.append(new_message)
        save_chat_messages(p2, chat_uuid, history)
    _u2, got2 = load_chat_messages(p2)
    assert [m["id"] for m in got2] == ["user", "fast_follow", "ai"]   # both survive


def test_nonstream_rereads_under_lock_before_append():
    """Tier-B tripwire: the shipped handler re-reads the chat UNDER the lock and
    BEFORE appending the AI turn, and the lock span contains no provider call."""
    src = _NONSTREAM_SRC.read_text(encoding="utf-8")
    lock_marker = "with _acquire_chat_lock(chat_path):"
    assert lock_marker in src, "nonstream handler must lock the AI-append save"
    after = src[src.index(lock_marker):]
    reread_i = after.index("load_chat_messages(chat_path)")
    append_i = after.index("history.append(new_message)")
    save_i = after.index("save_chat_messages(chat_path, chat_uuid, history)")
    # re-read happens inside the lock, before the append; save follows the append.
    assert reread_i < append_i < save_i
    # the provider call must NOT be inside the lock span (load->append->save only).
    lock_span = after[:save_i]
    assert "urlopen" not in lock_span, "no provider/network call may sit inside the lock"
