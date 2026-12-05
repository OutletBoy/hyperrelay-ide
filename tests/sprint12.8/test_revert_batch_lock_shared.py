"""Shared batch-lock tripwire for the revert decompose (Sprint 12.8).

The revert engine was split into engine_rebuild_revert_{core,execute,regenerate,
fork}. ``_REVERT_BATCH_LOCK`` is defined ONCE in ``_core`` and imported by the
three leaves. It is the data-loss guard: it serializes the EXECUTE batch across
EVERY revert axis (execute / regenerate / fork-and-rewind) so two concurrent
batches cannot interleave their cross-record sequences and corrupt the
revert ledger / chat files.

================================ MUTANT PROOF (ADR-019 / CLAUDE.md §17.1) ======
- **Bug class:** lock fragmentation across the decomposed modules -- a leaf
  re-declaring ``_REVERT_BATCH_LOCK = threading.Lock()`` instead of importing it
  from ``_core``.
- **Oracle (ADR-022):** the original (pre-decompose) module held ONE module-level
  ``_REVERT_BATCH_LOCK`` shared by execute + OG-revert + regenerate-execute +
  fork-and-rewind (CLAUDE.md / the decompose plan FACT 1). The decompose must
  preserve that single shared mutex -- intent, not current code.
- **Broken variant:** any leaf binds its own ``threading.Lock()``. The four
  module bindings become DISTINCT objects -> no cross-module mutual exclusion ->
  ``execute_revert_action`` and ``_handle_fork_and_rewind`` (and
  ``_handle_regenerate_execute``) can hold their separate locks SIMULTANEOUSLY
  -> interleaved revert/truncate axes -> DATA LOSS.
- **Distinguishing assertions:**
  * ``test_batch_lock_is_one_shared_object`` -- the four module bindings are the
    SAME object (``is``). The mutant makes them distinct -> FAILS.
  * ``test_three_axes_serialize_on_one_lock`` -- driving the three real
    lock-holding functions concurrently, the peak number of threads inside the
    batch-lock region is exactly 1. The mutant (distinct underlyings) lets two
    threads hold their locks at once -> peak >= 2 -> FAILS.
- **Adversarial-sampling execution proof (ADR-023):** verified by the implementer
  by temporarily re-declaring ``_REVERT_BATCH_LOCK = threading.Lock()`` in
  ``engine_rebuild_revert_fork`` -> BOTH tests FAIL (identity: distinct objects;
  serialization: peak == 2); reverting the mutant -> BOTH PASS. Result recorded
  in the Task-6 handback.
================================================================================
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from io import BytesIO
from pathlib import Path
from unittest import mock

import pytest

from server.core.chat_io import save_chat_messages
from server.engine_rebuild.edit_log import get_default_edit_log
from server.routes import (
    engine_rebuild_revert_core as _core,
    engine_rebuild_revert_execute as _execute,
    engine_rebuild_revert_fork as _fork,
    engine_rebuild_revert_regenerate as _regenerate,
)
from server.routes.revert_confirm_token import issue_confirm_token


# ---------------------------------------------------------------------------
# Test 1 -- structural: the four bindings are ONE object.
# ---------------------------------------------------------------------------


def test_batch_lock_is_one_shared_object():
    """All four module-level _REVERT_BATCH_LOCK names bind the SAME lock object.

    MUTANT PROOF: a leaf re-declaring `_REVERT_BATCH_LOCK = threading.Lock()`
    makes its binding a DISTINCT object -> this `is` chain breaks -> FAIL.
    """
    lock = _core._REVERT_BATCH_LOCK
    assert _execute._REVERT_BATCH_LOCK is lock
    assert _regenerate._REVERT_BATCH_LOCK is lock
    assert _fork._REVERT_BATCH_LOCK is lock


# ---------------------------------------------------------------------------
# Test 2 -- behavioral: the three real axes serialize on the one lock.
# ---------------------------------------------------------------------------


class _CountingLock:
    """Context-manager proxy over a real lock that records peak concurrent holders.

    Wraps whatever lock its leaf currently references. Under the STAR wiring all
    three leaves reference the SAME underlying lock, so the underlying mutex
    serializes the three threads and the peak holder count stays at 1. Under the
    duplicated-lock MUTANT the leaves reference DISTINCT underlyings, so two
    threads enter their (different) locks at once and the peak reaches 2+.
    """

    def __init__(self, underlying, state: dict, meta: threading.Lock):
        self._underlying = underlying
        self._state = state
        self._meta = meta

    def __enter__(self):
        self._underlying.acquire()
        with self._meta:
            self._state["current"] += 1
            if self._state["current"] > self._state["peak"]:
                self._state["peak"] = self._state["current"]
        # Widen the held window so a distinct-lock mutant reliably overlaps.
        time.sleep(0.05)
        return self

    def __exit__(self, *exc):
        with self._meta:
            self._state["current"] -= 1
        self._underlying.release()
        return False


class _StubHandler:
    """Minimal HTTP handler stand-in for the route dispatchers."""

    def __init__(self, payload: dict):
        body = json.dumps(payload).encode("utf-8")
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = BytesIO(body)
        self.wfile = BytesIO()
        self.status = None

    def send_response(self, status):
        self.status = status

    def send_header(self, *a):
        pass

    def end_headers(self):
        pass


def _seed_chat(chats_dir: Path, name: str, n: int = 3) -> str:
    msgs = [
        {"id": f"{name}-m{i}", "role": "user" if i % 2 == 0 else "assistant",
         "content": [{"type": "text", "text": f"m{i}"}]}
        for i in range(n)
    ]
    save_chat_messages(chats_dir / name, None, msgs)
    return name


def test_three_axes_serialize_on_one_lock(tmp_path):
    """execute + regenerate-execute + fork-and-rewind serialize on ONE lock.

    Drives the three REAL lock-holding functions concurrently against distinct
    chat files (so the ONLY shared serialization point is _REVERT_BATCH_LOCK,
    not the per-chat-file lock). A CountingLock proxy over each leaf's current
    lock records the peak concurrent holders.

    MUTANT PROOF: re-declaring _REVERT_BATCH_LOCK per leaf makes the proxies wrap
    DISTINCT underlyings -> the three threads hold separate locks at once ->
    peak >= 2 -> this assertion FAILS. The star wiring keeps peak == 1.
    """
    chats_dir = tmp_path / "chats"
    chats_dir.mkdir()
    sid_exec = f"lockshare-exec-{uuid.uuid4().hex}"
    sid_regen = f"lockshare-regen-{uuid.uuid4().hex}"
    sid_fork = f"lockshare-fork-{uuid.uuid4().hex}"
    # Empty EditLog windows -> the revert axes do no file work; the batch lock
    # is still acquired by every path, which is exactly what we are testing.
    log = get_default_edit_log()
    for sid in (sid_exec, sid_regen, sid_fork):
        log.reset_session(sid)

    exec_chat = _seed_chat(chats_dir, "exec.json")
    regen_chat = _seed_chat(chats_dir, "regen.json")
    fork_chat = _seed_chat(chats_dir, "forkparent.json")
    fork_anchor_id = "forkparent.json-m1"

    state = {"current": 0, "peak": 0}
    meta = threading.Lock()
    underlying = _core._REVERT_BATCH_LOCK  # star: all leaves share this object

    # Issue the confirm tokens the two HTTP handlers consume.
    regen_token = issue_confirm_token(
        {"scope": "regenerate", "chat_file": regen_chat, "session_id": sid_regen,
         "ai_message_index": 1, "ai_message_id": ""},
        sid_regen,
    )
    fnr_token = issue_confirm_token(
        {"scope": "fork_and_rewind", "chat_file": fork_chat,
         "session_id": sid_fork, "at_message_index": 1},
        sid_fork,
    )

    barrier = threading.Barrier(3)
    errors: list = []

    def _run_execute():
        try:
            barrier.wait()
            _execute.execute_revert_action(
                scope="fork", chat_file=exec_chat, session_id=sid_exec,
                chats_dir=str(chats_dir), working_dir=str(tmp_path),
                at_message_index=1,
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(("execute", exc))

    def _run_regenerate():
        try:
            barrier.wait()
            h = _StubHandler({"session_id": sid_regen, "chat_file": regen_chat,
                              "ai_message_index": 1, "confirm_token": regen_token})
            _regenerate._handle_regenerate_execute(h)
        except Exception as exc:  # noqa: BLE001
            errors.append(("regenerate", exc))

    def _run_fork_and_rewind():
        try:
            barrier.wait()
            h = _StubHandler({"parent_chat_id": fork_chat,
                              "anchor_message_id": fork_anchor_id,
                              "session_id": sid_fork, "chat_file": fork_chat,
                              "at_message_index": 1, "confirm_token": fnr_token})
            _fork._handle_fork_and_rewind(h)
        except Exception as exc:  # noqa: BLE001
            errors.append(("fork_and_rewind", exc))

    # Wrap each leaf's CURRENT lock in a proxy sharing one peak counter. Under
    # the star wiring all three wrap the same underlying object; under the
    # mutant they wrap distinct objects (which is what the test detects).
    with mock.patch.object(_execute, "_REVERT_BATCH_LOCK",
                           _CountingLock(_execute._REVERT_BATCH_LOCK, state, meta)), \
         mock.patch.object(_regenerate, "_REVERT_BATCH_LOCK",
                           _CountingLock(_regenerate._REVERT_BATCH_LOCK, state, meta)), \
         mock.patch.object(_fork, "_REVERT_BATCH_LOCK",
                           _CountingLock(_fork._REVERT_BATCH_LOCK, state, meta)):
        threads = [
            threading.Thread(target=_run_execute),
            threading.Thread(target=_run_regenerate),
            threading.Thread(target=_run_fork_and_rewind),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

    assert not errors, f"a revert axis raised under concurrency: {errors}"
    assert state["peak"] == 1, (
        f"batch-lock serialization broken: {state['peak']} threads held the "
        f"revert batch lock at once (expected 1). A leaf re-declared "
        f"_REVERT_BATCH_LOCK instead of importing it from _core."
    )
