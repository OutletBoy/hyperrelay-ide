"""test_interrupt_outcome.py -- Epic A / interrupt-path-fix Tasks 2 & 3.

The `interrupted` metadata FLAG is the SINGLE SOURCE OF TRUTH for the interrupt
outcome: the persisted entry carries it, the UI marker + next-turn history are
its rendering, and the boot recovery scan reads it (not the text). Task 3 backs
this with dangling-tool_use pairing so the persisted turn is well-formed.

Includes the LA-required Mutant Proof (universal-test-discipline sec.17): a
no-text interrupted turn STILL gets a renderable indicator -- which FAILS under
the pre-fix text-conditional path and PASSES under the fix.
"""
import json

import pytest

from server.core.chat_io import load_chat_messages
from server.routes.chat_history_writer import (
    INTERRUPTED_MARKER,
    _upsert_assistant_entry,
    _recovery_scan_at_boot,
)
from server.routes.engine_rebuild_stream import (
    _apply_interrupt_marker,
    _pair_dangling_tool_use,
)


# ===========================================================================
# Task 2a -- the persisted `interrupted` flag
# ===========================================================================

def test_upsert_persists_interrupted_flag_true(tmp_path):
    chat = tmp_path / "chat.json"
    entry = _upsert_assistant_entry(
        chat_path=chat,
        entry_id="m1",
        sender="Claude",
        target="claude",
        content=[{"type": "text", "text": "partial"}],
        completed=False,
        interrupted=True,
    )
    assert entry["interrupted"] is True
    assert entry["completed"] is False
    on_disk = load_chat_messages(chat)[1]
    assert on_disk[0]["interrupted"] is True


def test_upsert_interrupted_defaults_false_on_completed_turn(tmp_path):
    """A normal completed turn is NOT interrupted -- no regression."""
    chat = tmp_path / "chat.json"
    entry = _upsert_assistant_entry(
        chat_path=chat,
        entry_id="m1",
        sender="Claude",
        target="claude",
        content=[{"type": "text", "text": "done"}],
        completed=True,
    )
    assert entry["interrupted"] is False
    assert entry["completed"] is True


def test_upsert_update_in_place_sets_interrupted(tmp_path):
    """The finalize upsert (update path) flips a mid-stream partial entry to
    interrupted=True without re-appending a duplicate entry.
    """
    chat = tmp_path / "chat.json"
    # mid-stream partial (incremental upsert): interrupted defaults False
    _upsert_assistant_entry(
        chat_path=chat, entry_id="m1", sender="Claude", target="claude",
        content=[{"type": "text", "text": "streaming"}], completed=False,
    )
    # finalize on Stop: completed=False + interrupted=True
    _upsert_assistant_entry(
        chat_path=chat, entry_id="m1", sender="Claude", target="claude",
        content=[{"type": "text", "text": "streaming[interrupted]"}],
        completed=False, interrupted=True, allow_create=False,
    )
    on_disk = load_chat_messages(chat)[1]
    assert len(on_disk) == 1  # upsert, not append
    assert on_disk[0]["interrupted"] is True
    assert on_disk[0]["completed"] is False


# ===========================================================================
# Task 2b -- the [interrupted] marker (flag-driven, no-text turn supported)
#            + the LA-required MUTANT PROOF
# ===========================================================================

def _has_interrupted_indicator(parts) -> bool:
    return any(
        isinstance(p, dict)
        and p.get("type") == "text"
        and "[interrupted]" in p.get("text", "")
        for p in parts
    )


def _broken_text_conditional_marker(parts):
    """MUTANT (the pre-fix bug): only marks when a text part already exists; a
    no-text interrupted turn gets NOTHING.

    Fault-Realism Check: this is exactly the behavior the old Critical
    Pre-Condition (3) skip produced -- it preserves the success envelope for a
    turn that HAS text (the marker still lands) and changes only the no-text
    case (the data axis under test). A plausible real regression, not a strawman.
    """
    if not parts:
        return parts
    last_text_idx = None
    for i in range(len(parts) - 1, -1, -1):
        if isinstance(parts[i], dict) and parts[i].get("type") == "text":
            last_text_idx = i
            break
    if last_text_idx is None:
        return parts  # THE BUG: no indicator on a no-text turn
    parts[last_text_idx] = dict(parts[last_text_idx])
    parts[last_text_idx]["text"] += INTERRUPTED_MARKER
    return parts


def test_no_text_interrupted_turn_gets_indicator_MUTANT_PROOF():
    """LA-required broken->FAIL proof.

    Geometry: a no-text interrupted turn (interrupted mid-tool: parts has a
    tool_use, no text part).

    Assertion Truth Table:
      assertion(correct) -> PASS  (the fix appends a synthetic [interrupted] part)
      assertion(broken)  -> FAIL  (the pre-fix text-conditional path appends nothing)
    """
    no_text_parts = [{"type": "tool_use", "id": "t1", "name": "read_file", "input": {}}]

    correct = _apply_interrupt_marker([dict(p) for p in no_text_parts])
    assert _has_interrupted_indicator(correct), "fix MUST surface an indicator on a no-text turn"

    broken = _broken_text_conditional_marker([dict(p) for p in no_text_parts])
    assert not _has_interrupted_indicator(broken), (
        "the mutant (pre-fix text-conditional path) MUST fail to mark a no-text turn -- "
        "if this passes the proof is not distinguishing"
    )


def test_marker_appends_to_existing_text_part():
    parts = [{"type": "text", "text": "Hello world"}]
    out = _apply_interrupt_marker(parts)
    text_parts = [p for p in out if p.get("type") == "text"]
    assert text_parts[-1]["text"].endswith("[interrupted]")
    assert text_parts[-1]["text"].startswith("Hello world")


def test_marker_is_idempotent():
    parts = [{"type": "text", "text": "Hello[interrupted]"}]
    out = _apply_interrupt_marker(parts)
    joined = "".join(p.get("text", "") for p in out if p.get("type") == "text")
    assert joined.count("[interrupted]") == 1  # not doubled


def test_empty_parts_interrupt_gets_synthetic_indicator():
    out = _apply_interrupt_marker([])
    assert _has_interrupted_indicator(out)
    assert len(out) == 1


# ===========================================================================
# Task 2c -- recovery scan reads the FLAG, not the text
# ===========================================================================

def _write_chat(relay_dir, entries):
    chats = relay_dir / "chats"
    chats.mkdir(parents=True, exist_ok=True)
    path = chats / "test.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def test_recovery_scan_flags_no_text_interrupted_entry(tmp_path):
    """A no-text completed=False entry (e.g. interrupted mid-tool) MUST be
    recognized: the flag is set AND a synthetic indicator is rendered. Under the
    pre-fix no-text skip it got neither.
    """
    path = _write_chat(tmp_path, [
        {"id": "m1", "role": "assistant", "completed": False,
         "content": [{"type": "tool_use", "id": "t1", "name": "read_file", "input": {}}]},
    ])
    _recovery_scan_at_boot(tmp_path)
    entry = load_chat_messages(path)[1][0]
    assert entry.get("interrupted") is True
    assert _has_interrupted_indicator(entry["content"])


def test_recovery_scan_reads_flag_even_when_completed_missing(tmp_path):
    """An entry with interrupted=True but no completed=False legacy signal is
    still handled flag-first (the flag is the source of truth).
    """
    path = _write_chat(tmp_path, [
        {"id": "m1", "role": "assistant", "interrupted": True,
         "content": [{"type": "text", "text": "half a thought"}]},
    ])
    _recovery_scan_at_boot(tmp_path)
    entry = load_chat_messages(path)[1][0]
    assert entry["content"][0]["text"].endswith("[interrupted]")


def test_recovery_scan_backfills_flag_on_legacy_completed_false(tmp_path):
    """Legacy entries (completed=False, no interrupted field) get the flag
    backfilled so downstream readers can rely on the flag alone.
    """
    path = _write_chat(tmp_path, [
        {"id": "m1", "role": "assistant", "completed": False,
         "content": [{"type": "text", "text": "partial"}]},
    ])
    _recovery_scan_at_boot(tmp_path)
    entry = load_chat_messages(path)[1][0]
    assert entry.get("interrupted") is True
    assert entry["content"][0]["text"].endswith("[interrupted]")


def test_recovery_scan_idempotent(tmp_path):
    path = _write_chat(tmp_path, [
        {"id": "m1", "role": "assistant", "completed": False,
         "content": [{"type": "text", "text": "partial"}]},
    ])
    _recovery_scan_at_boot(tmp_path)
    first = path.read_text(encoding="utf-8")
    _recovery_scan_at_boot(tmp_path)
    second = path.read_text(encoding="utf-8")
    assert first == second
    entry = load_chat_messages(path)[1][0]
    assert entry["content"][0]["text"].count("[interrupted]") == 1


def test_recovery_scan_leaves_completed_entries_untouched(tmp_path):
    """NO REGRESSION: a normal completed turn is not flagged or marked."""
    original = [
        {"id": "m1", "role": "assistant", "completed": True, "interrupted": False,
         "content": [{"type": "text", "text": "all done"}]},
    ]
    path = _write_chat(tmp_path, [dict(e) for e in original])
    _recovery_scan_at_boot(tmp_path)
    entry = load_chat_messages(path)[1][0]
    assert entry["completed"] is True
    assert entry.get("interrupted") is False
    assert "[interrupted]" not in entry["content"][0]["text"]


# ===========================================================================
# Task 3 -- dangling tool_use pairing
# ===========================================================================

def test_pair_dangling_tool_use_synthesizes_not_run_result():
    parts = [
        {"type": "text", "text": "let me read"},
        {"type": "tool_use", "id": "t1", "name": "read_file", "input": {}},
    ]
    paired = _pair_dangling_tool_use(parts)
    results = [p for p in paired if p.get("type") == "tool_result"]
    assert len(results) == 1
    assert results[0]["tool_use_id"] == "t1"
    assert results[0]["is_error"] is True
    assert "interrupted" in results[0]["content"].lower()
    # ordering: the synthesized result immediately follows its tool_use
    idx_use = next(i for i, p in enumerate(paired) if p.get("type") == "tool_use")
    assert paired[idx_use + 1].get("type") == "tool_result"


def test_pair_dangling_leaves_no_unanswered_tool_use():
    parts = [
        {"type": "tool_use", "id": "t1", "name": "read_file", "input": {}},
        {"type": "tool_use", "id": "t2", "name": "edit_file", "input": {}},
    ]
    paired = _pair_dangling_tool_use(parts)
    answered = {p["tool_use_id"] for p in paired if p.get("type") == "tool_result"}
    uses = {p["id"] for p in paired if p.get("type") == "tool_use"}
    assert uses <= answered  # every tool_use is now answered


def test_pair_dangling_leaves_already_answered_tool_use_alone():
    """NO REGRESSION: a tool_use already paired with a real result is untouched
    (no duplicate synthesized result, original content preserved).
    """
    parts = [
        {"type": "tool_use", "id": "t1", "name": "read_file", "input": {}},
        {"type": "tool_result", "tool_use_id": "t1", "content": "file body", "is_error": False},
    ]
    paired = _pair_dangling_tool_use(parts)
    results = [p for p in paired if p.get("type") == "tool_result"]
    assert len(results) == 1
    assert results[0]["content"] == "file body"
    assert results[0]["is_error"] is False
