# tests/test_sidecar_sweep.py
import os
from pathlib import Path
from server.engine_rebuild.sidecar_sweep import scan_orphan_sidecars

UUID_A = "a" * 32
UUID_B = "b" * 32
DAY = 86400


def _mk(d: Path, name: str, *, age_days: float, size: int = 10) -> Path:
    p = d / name
    p.write_bytes(b"x" * size)
    t = 1_000_000_000.0 - age_days * DAY  # mtime relative to a fixed NOW below
    os.utime(p, (t, t))
    return p


NOW = 1_000_000_000.0


def test_keeps_3_most_recent_per_chat_even_if_old(tmp_path):
    # 4 attributed sidecars for chat A, all older than 30d -> keep 3 newest, sweep 1
    for i, age in enumerate([40, 50, 60, 70]):
        _mk(tmp_path, f".fork-backup-{UUID_A}-{i}.json", age_days=age)
    res = scan_orphan_sidecars(str(tmp_path), keep_n=3, max_age_days=30, now=NOW)
    assert res["count"] == 1           # only the single oldest is swept
    swept = Path(res["candidates"][0].path).name
    assert swept == f".fork-backup-{UUID_A}-3.json"   # the 70-day one (oldest)


def test_keeps_young_sidecars_beyond_keep_n(tmp_path):
    # 5 attributed for chat B, all younger than 30d -> OR-keep means sweep NONE
    for i in range(5):
        _mk(tmp_path, f".fork-backup-{UUID_B}-{i}.json", age_days=5)
    res = scan_orphan_sidecars(str(tmp_path), keep_n=3, max_age_days=30, now=NOW)
    assert res["count"] == 0


def test_per_chat_grouping_is_independent(tmp_path):
    # chat A: 4 old -> sweep 1; chat B: 2 old -> sweep 0 (within keep_n)
    for i, age in enumerate([40, 50, 60, 70]):
        _mk(tmp_path, f".fork-backup-{UUID_A}-{i}.json", age_days=age)
    for i, age in enumerate([90, 99]):
        _mk(tmp_path, f".fork-backup-{UUID_B}-{i}.json", age_days=age)
    res = scan_orphan_sidecars(str(tmp_path), keep_n=3, max_age_days=30, now=NOW)
    assert res["count"] == 1
    assert Path(res["candidates"][0].path).name.startswith(f".fork-backup-{UUID_A}-")


def test_legacy_unattributable_judged_by_age_only(tmp_path):
    # legacy (no uuid): old -> candidate; young -> kept. No per-chat rank.
    _mk(tmp_path, ".fork-backup-old1.json", age_days=40)
    _mk(tmp_path, ".fork-backup-old2.json", age_days=99)
    _mk(tmp_path, ".fork-backup-young.json", age_days=5)
    res = scan_orphan_sidecars(str(tmp_path), keep_n=3, max_age_days=30, now=NOW)
    assert res["count"] == 2           # both old legacy ones; the young one kept
    names = {Path(c.path).name for c in res["candidates"]}
    assert names == {".fork-backup-old1.json", ".fork-backup-old2.json"}


def test_ignores_non_sidecar_files(tmp_path):
    (tmp_path / "realchat.json").write_text("{}")
    (tmp_path / ".fork-backup-notjson.txt").write_text("x")
    _mk(tmp_path, f".fork-backup-{UUID_A}-0.json", age_days=99)
    res = scan_orphan_sidecars(str(tmp_path), keep_n=0, max_age_days=30, now=NOW)
    assert res["count"] == 1           # only the real sidecar (keep_n=0 -> sweepable)
    assert res["storage_bytes"] == 10


def test_default_keep_n_is_5(tmp_path):
    # no keep_n arg -> _DEFAULT_KEEP_N (=5); 6 old attributed -> only the oldest swept
    for i, age in enumerate([40, 50, 60, 70, 80, 90]):
        _mk(tmp_path, f".fork-backup-{UUID_A}-{i}.json", age_days=age)
    res = scan_orphan_sidecars(str(tmp_path), now=NOW)   # default keep_n
    assert res["count"] == 1
    assert Path(res["candidates"][0].path).name == f".fork-backup-{UUID_A}-5.json"  # 90d oldest


def test_missing_dir_is_graceful(tmp_path):
    res = scan_orphan_sidecars(str(tmp_path / "nope"), now=NOW)
    assert res == {"candidates": [], "count": 0, "storage_bytes": 0}


from server.engine_rebuild.sidecar_sweep import delete_sidecars


def test_delete_removes_only_listed_sidecars(tmp_path):
    keep = _mk(tmp_path, f".fork-backup-{UUID_A}-keep.json", age_days=1)
    drop = _mk(tmp_path, f".fork-backup-{UUID_A}-drop.json", age_days=99, size=20)
    res = delete_sidecars([str(drop)])
    assert res == {"sidecars_removed": 1, "bytes_freed": 20}
    assert not Path(drop).exists()
    assert keep.exists()


def test_delete_REFUSES_a_non_sidecar_path(tmp_path):
    # defense-in-depth: a path that is not a .fork-backup-*.json is never unlinked
    victim = tmp_path / "realchat.json"
    victim.write_text("{}")
    res = delete_sidecars([str(victim)])
    assert res == {"sidecars_removed": 0, "bytes_freed": 0}
    assert victim.exists()             # untouched


def test_delete_missing_file_is_graceful(tmp_path):
    res = delete_sidecars([str(tmp_path / ".fork-backup-gone.json")])
    assert res == {"sidecars_removed": 0, "bytes_freed": 0}
