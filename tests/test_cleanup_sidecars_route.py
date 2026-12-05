# tests/test_cleanup_sidecars_route.py
"""Tier-A: the /api/cleanup scan+execute sidecar dimension, driven through the
real settings handlers via a minimal stub (mirror tests/test_fork_route.py)."""
import io
import json
import os
from pathlib import Path

import server.routes.settings as settings_mod
from server.engine_rebuild import sidecar_sweep

DAY = 86400
NOW = 1_000_000_000.0
UUID_A = "a" * 32


def _mk_sidecar(d: Path, name: str, age_days: float, size: int = 10):
    p = d / name
    p.write_bytes(b"x" * size)
    t = NOW - age_days * DAY
    os.utime(p, (t, t))
    return p


class _StubHandler:
    """Captures send_json_response output."""
    def __init__(self, body: bytes = b""):
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.headers = {"Content-Length": str(len(body))}
        self._status = None

    def send_response(self, code): self._status = code
    def send_header(self, *a, **k): pass
    def end_headers(self): pass


def _patch_now(monkeypatch):
    # freeze the sweep clock so age math is deterministic in the route test
    real = sidecar_sweep.scan_orphan_sidecars
    monkeypatch.setattr(
        sidecar_sweep, "scan_orphan_sidecars",
        lambda chats_dir, **kw: real(chats_dir, now=NOW, **{k: v for k, v in kw.items() if k != "now"}),
    )


def test_scan_reports_sidecar_dimension(tmp_path, monkeypatch):
    chats = tmp_path / "chats"; chats.mkdir()
    (chats / "c.json").write_text(json.dumps([{"id": "m1"}]))
    # 6 old attributed -> only the oldest is beyond keep-5 -> exactly 1 swept
    for i, age in enumerate([40, 50, 60, 70, 80, 90]):
        _mk_sidecar(chats, f".fork-backup-{UUID_A}-{i}.json", age)
    monkeypatch.setattr(settings_mod.state, "chats_dir", str(chats))
    _patch_now(monkeypatch)

    captured = {}
    monkeypatch.setattr(settings_mod, "send_json_response",
                        lambda h, payload: captured.update(payload))
    # checkpoint manager may be unavailable in the harness; tolerate via a stub
    class _CM:
        def get_all_message_ids(self): return []
        def get_stats(self): return {"total_checkpoints": 0, "total_size_estimate": 0}
    monkeypatch.setattr(settings_mod.state, "get_checkpoint_manager", lambda root: _CM())
    monkeypatch.setattr(settings_mod.state, "get_active_project_root", lambda: str(tmp_path))

    settings_mod._get_cleanup_scan(_StubHandler())
    assert "sidecars" in captured
    assert captured["sidecars"]["count"] == 1
    assert captured["sidecars"]["storage_bytes"] == 10


def test_execute_sidecars_flag_deletes_server_side(tmp_path, monkeypatch):
    chats = tmp_path / "chats"; chats.mkdir()
    young = _mk_sidecar(chats, f".fork-backup-{UUID_A}-0.json", 1)    # <30d -> always kept
    olds = [_mk_sidecar(chats, f".fork-backup-{UUID_A}-{i+1}.json", age)
            for i, age in enumerate([40, 50, 60, 70, 80])]            # 5 old; 6 sidecars total
    monkeypatch.setattr(settings_mod.state, "chats_dir", str(chats))
    _patch_now(monkeypatch)

    handler = _StubHandler(json.dumps({"sidecars": True}).encode())
    monkeypatch.setattr(settings_mod, "read_json_body", lambda h: {"sidecars": True})
    captured = {}
    monkeypatch.setattr(settings_mod, "send_json_response",
                        lambda h, payload: captured.update(payload))

    settings_mod._post_cleanup_execute(handler)
    # default keep_n=5: the 5 most-recent (young + 40/50/60/70) are kept; only the
    # 80d sidecar is beyond keep-5 AND >30d -> exactly 1 swept. (Young occupies a
    # recency slot -- this is why 1 young + 5 old, not 6 old, yields exactly 1.)
    assert captured["sidecars_removed"] == 1
    assert young.exists()              # young one survives
    survivors = [p for p in olds if Path(p).exists()]
    assert len(survivors) == 4         # 80d gone; 40/50/60/70 survive


def test_execute_without_sidecars_flag_touches_no_sidecars(tmp_path, monkeypatch):
    chats = tmp_path / "chats"; chats.mkdir()
    old = _mk_sidecar(chats, f".fork-backup-{UUID_A}-9.json", 99)
    monkeypatch.setattr(settings_mod.state, "chats_dir", str(chats))
    _patch_now(monkeypatch)
    monkeypatch.setattr(settings_mod, "read_json_body", lambda h: {"checkpoints": False})
    monkeypatch.setattr(settings_mod, "send_json_response", lambda h, payload: None)
    settings_mod._post_cleanup_execute(_StubHandler(b"{}"))
    assert Path(old).exists()          # no sidecar flag -> sidecar untouched
