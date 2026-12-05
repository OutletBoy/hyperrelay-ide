"""Compaction slice C-1 (compact-budget): per-chat persisted state beside the
chat file. Spec: docs/superpowers/audits/2026-09-23/compaction/spec.md,
## Architecture (state.py) and ## Slices C-1."""
from __future__ import annotations

import json
import os
import threading

import pytest

from server.engine_rebuild.compaction import state as cstate
from server.engine_rebuild.compaction.budget import ProviderAnchor
from server.engine_rebuild.compaction.state import CompactionState


@pytest.fixture
def chats(tmp_path):
    d = tmp_path / "chats"
    d.mkdir()
    for name in ("alpha.json", "beta.json"):
        (d / name).write_bytes(b"[]")
    return d


def test_state_round_trips_and_is_per_chat(chats):
    a, b = chats / "alpha.json", chats / "beta.json"
    assert cstate.load_state(a) == CompactionState()          # absent -> defaults
    s = CompactionState(
        pause_reason="usage limit reached", consecutive_auto_failures=2,
        turns_since_compaction=7, native_selector="own",
        header_latches={"anthropic-beta": "compact-2026-09-04"},
        cache_notice_fingerprint="abc",
    ).with_provider_usage(prompt_tokens=123_456, message_count=40,
                          fixed_tokens=9_000, model_id="claude-fable-5-1")
    cstate.save_state(a, s)
    assert cstate.load_state(a) == s
    # per chat: beta is untouched
    assert cstate.load_state(b) == CompactionState()
    assert not cstate.state_path(b).exists()
    # the file is a dotfile beside the chat, so the chat list never shows it
    p = cstate.state_path(a)
    assert p.parent == a.parent and p.name == ".alpha.compaction.json"
    listed = [f for f in os.listdir(chats) if f.endswith(".json") and not f.startswith(".")]
    assert sorted(listed) == ["alpha.json", "beta.json"]
    # bytes with LF only, never CRLF (M-5)
    raw = p.read_bytes()
    assert b"\r\n" not in raw and raw.endswith(b"\n")
    # no temp file left behind
    assert [f for f in os.listdir(chats) if f.endswith(".tmp")] == []


def test_provider_anchor_and_stale_flag():
    s = CompactionState()
    assert s.anchor() is None
    s = s.with_provider_usage(prompt_tokens=500_000, message_count=10,
                              fixed_tokens=4_000, model_id="claude-fable-5-1")
    assert s.anchor() == ProviderAnchor(500_000, 10, 4_000, "claude-fable-5-1", False)
    c = s.mark_compacted()
    assert c.provider_stale and c.anchor().stale and c.turns_since_compaction == 0
    # the next real response clears it
    assert not c.with_provider_usage(20_000, 3, 4_000, "claude-fable-5-1").provider_stale


def test_update_state_is_serialised_per_chat(chats):
    a = chats / "alpha.json"

    def bump():
        for _ in range(25):
            cstate.update_state(a, lambda s: s.replace(
                turns_since_compaction=s.turns_since_compaction + 1))

    threads = [threading.Thread(target=bump) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert cstate.load_state(a).turns_since_compaction == 100


def test_corrupt_or_foreign_state_loads_defaults_and_keeps_unknown_keys(chats, caplog):
    a = chats / "alpha.json"
    p = cstate.state_path(a)
    p.write_bytes(b"{not json")
    with caplog.at_level("WARNING", logger=cstate.__name__):
        assert cstate.load_state(a) == CompactionState()
    assert any("unreadable" in r.getMessage() for r in caplog.records)
    # wrong types fall back per field; a future version's keys survive a save
    p.write_bytes(json.dumps({
        "schema": 9, "consecutive_auto_failures": -3, "turns_since_compaction": "x",
        "pause_reason": 42, "provider_prompt_tokens": True, "future_field": {"k": 1},
        "header_latches": {"ok": "v", "bad": 5},
    }).encode())
    s = cstate.load_state(a)
    assert s.consecutive_auto_failures == 0 and s.turns_since_compaction == 0
    assert s.pause_reason is None and s.provider_prompt_tokens is None
    assert s.header_latches == {"ok": "v"}
    cstate.save_state(a, s.replace(turns_since_compaction=1))
    on_disk = json.loads(p.read_bytes())
    assert on_disk["future_field"] == {"k": 1} and on_disk["turns_since_compaction"] == 1
    # a BOM-prefixed file (an editor on Windows) still reads
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps({"turns_since_compaction": 4}).encode())
    assert cstate.load_state(a).turns_since_compaction == 4


def test_state_file_deleted_with_chat(chats):
    a = chats / "alpha.json"
    cstate.save_state(a, CompactionState(turns_since_compaction=3))
    assert cstate.delete_state(a) is True
    assert not cstate.state_path(a).exists()
    assert cstate.delete_state(a) is False                     # idempotent
    assert (chats / "alpha.json").exists()                     # never the chat itself


def test_save_retries_a_briefly_locked_target(chats, monkeypatch):
    """Windows: os.replace fails while another process holds the file open."""
    a = chats / "alpha.json"
    real = os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError("in use")
        return real(src, dst)

    monkeypatch.setattr(cstate.os, "replace", flaky)
    cstate.save_state(a, CompactionState(turns_since_compaction=5))
    assert cstate.load_state(a).turns_since_compaction == 5
    assert [f for f in os.listdir(chats) if f.endswith(".tmp")] == []


def test_save_failure_leaves_old_state_and_no_temp(chats, monkeypatch):
    a = chats / "alpha.json"
    cstate.save_state(a, CompactionState(turns_since_compaction=1))

    def always(src, dst):
        raise PermissionError("in use")

    monkeypatch.setattr(cstate.os, "replace", always)
    with pytest.raises(PermissionError):
        cstate.save_state(a, CompactionState(turns_since_compaction=2))
    monkeypatch.undo()
    assert cstate.load_state(a).turns_since_compaction == 1
    assert [f for f in os.listdir(chats) if f.endswith(".tmp")] == []


def test_state_rejects_invalid_values_at_construction():
    with pytest.raises(ValueError):
        CompactionState(consecutive_auto_failures=-1)
    with pytest.raises(ValueError):
        CompactionState(native_selector="sometimes")
