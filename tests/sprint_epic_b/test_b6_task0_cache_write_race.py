"""B6 Task 0 -- capability-cache write race (Helper-caught live, 2026-07-13).

Oracle = the b1 smoke incident + the B6 plan Task 0 (ADR-022): settings fires one
refresh-capabilities per agent card; two concurrent ``write_models`` calls collide
on the atomic ``os.replace`` and Windows raises PermissionError (WinError 5) --
one request died with ERR_EMPTY_RESPONSE (the cache file itself stayed valid;
rename atomicity held). The fix is a bounded retry on the TRANSIENT PermissionError;
a permanent one (e.g. a genuinely locked destination) still raises after the
attempts are exhausted.

Deterministic mock tests are the tripwire; a light 2-thread stress pass proves the
end-to-end path absorbs real collisions.
"""
from __future__ import annotations

import json
import threading

import pytest

from server.engine_rebuild.capabilities import cache_writer
from server.engine_rebuild.capabilities.adapters import DiscoveredModel


def _read_cache(relay_dir):
    from server.engine_rebuild.capabilities.live_cache import _cache_path
    return json.loads(_cache_path(str(relay_dir)).read_text(encoding="utf-8"))


def test_atomic_write_retries_transient_permission_error(tmp_path, monkeypatch):
    """MUTANT: remove the retry -> a single transient WinError-5 kills the write.
    Two failures then success must persist the model with no raise."""
    real_replace = cache_writer.os.replace
    calls = {"n": 0}

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError(5, "Access is denied (transient collision)")
        return real_replace(src, dst)

    monkeypatch.setattr(cache_writer.os, "replace", flaky_replace)
    cache_writer.write_models(
        [DiscoveredModel("local-x", "Local X", {})],
        relay_dir=str(tmp_path), fetched_at="2026-07-13T00:00:00+00:00",
    )
    assert calls["n"] == 3, "the write must have retried through the transient errors"
    assert "local-x" in _read_cache(tmp_path)["models"]


def test_permanent_permission_error_still_raises(tmp_path, monkeypatch):
    """The retry is bounded -- a NON-transient lock must still surface, never an
    infinite loop or a silent swallow (write-on-success is not write-maybe)."""
    def always_denied(src, dst):
        raise PermissionError(5, "Access is denied (permanent)")

    monkeypatch.setattr(cache_writer.os, "replace", always_denied)
    with pytest.raises(PermissionError):
        cache_writer.write_models(
            [DiscoveredModel("local-y", "Local Y", {})],
            relay_dir=str(tmp_path), fetched_at="",
        )


def test_concurrent_write_models_no_crash_and_valid_cache(tmp_path):
    """The live incident's shape: N writers racing the same cache file. With the
    retry, every writer completes and the final file is valid JSON carrying
    entries from the LAST completed read-modify-write at minimum (the lost-update
    window between distinct refreshes is accepted -- the next refresh restores;
    the CRASH is the defect under test)."""
    errors: list[BaseException] = []

    def writer(i: int) -> None:
        try:
            for j in range(10):
                cache_writer.write_models(
                    [DiscoveredModel(f"m-{i}-{j}", f"M {i} {j}", {})],
                    relay_dir=str(tmp_path), fetched_at="",
                )
        except BaseException as exc:  # noqa: BLE001 -- the assertion surface
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [], f"concurrent writers must not crash: {errors!r}"
    root = _read_cache(tmp_path)  # parses -> file never left half-written
    assert isinstance(root.get("models"), dict) and root["models"]
