"""Direct unit coverage for the converged atomic restore-write primitive
(Track-3 S5). These are the FIRST durability/atomicity assertions on the
revert spine's atomic-write policy -- none existed before this slice."""
from __future__ import annotations

import os
import stat
from unittest.mock import patch

import pytest

from server.engine_rebuild.atomic_io import atomic_write_bytes


def test_round_trip_overwrites_existing(tmp_path):
    target = tmp_path / "f.txt"
    target.write_text("old", encoding="utf-8")
    atomic_write_bytes(str(target), b"new bytes")
    assert target.read_bytes() == b"new bytes"


def test_creates_file_when_absent_but_parent_exists(tmp_path):
    target = tmp_path / "fresh.txt"
    atomic_write_bytes(str(target), b"data")
    assert target.read_bytes() == b"data"


def test_raises_when_parent_missing_and_does_not_create_dir(tmp_path):
    target = tmp_path / "nope" / "f.txt"  # parent 'nope' does not exist
    with pytest.raises(FileNotFoundError):
        atomic_write_bytes(str(target), b"data")
    assert not (tmp_path / "nope").exists()  # did NOT create the dir


def test_fsync_is_called(tmp_path):
    """Durability tripwire: removing the fsync turns this test red."""
    target = tmp_path / "f.txt"
    with patch("server.engine_rebuild.atomic_io.os.fsync") as mock_fsync:
        atomic_write_bytes(str(target), b"data")
    mock_fsync.assert_called()


def test_crash_before_replace_leaves_original_intact(tmp_path):
    """Atomicity mutant: if os.replace fails mid-operation, the target keeps
    its original content and no temp debris is left behind."""
    target = tmp_path / "f.txt"
    target.write_text("ORIGINAL", encoding="utf-8")
    with patch("server.engine_rebuild.atomic_io.os.replace", side_effect=OSError("boom")):
        with pytest.raises(OSError):
            atomic_write_bytes(str(target), b"NEW")
    assert target.read_text(encoding="utf-8") == "ORIGINAL"
    assert [p.name for p in tmp_path.iterdir()] == ["f.txt"]  # no .tmp debris


@pytest.mark.skipif(os.name != "posix",
                    reason="POSIX mode bits; Windows chmod only toggles read-only")
def test_preserves_mode_bits_posix(tmp_path):
    target = tmp_path / "f.txt"
    target.write_text("old", encoding="utf-8")
    os.chmod(target, 0o640)
    atomic_write_bytes(str(target), b"new")
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o640


def test_core_atomic_replace_delegates_to_shared_primitive(tmp_path):
    """The core str-wrapper encodes UTF-8 and routes through the shared
    ``atomic_write_bytes`` primitive (so it inherits fsync/mode-preserve).

    True delegation discriminator: patches the boundary symbol bound in the
    core module namespace. Pre-rewire that symbol does not exist (import added
    in Task 2 Step 3) -> patch errors RED; post-rewire it resolves and the call
    is asserted with the UTF-8-encoded payload. (The plan's original
    ``patch(atomic_io.os.fsync)`` form is non-discriminating: atomic_io and
    core share the same ``os`` module singleton, so it patches os.fsync
    globally and intercepts core's own pre-rewire fsync too -- it can never go
    red. Strengthened per universal-tdd; flagged in handback.)"""
    from server.routes.engine_rebuild_revert_core import _atomic_replace
    target = tmp_path / "c.py"
    with patch("server.routes.engine_rebuild_revert_core.atomic_write_bytes") as mock_awb:
        _atomic_replace(str(target), "after\n")
    mock_awb.assert_called_once_with(str(target), b"after\n")


def test_core_atomic_replace_writes_and_fsyncs(tmp_path):
    """Integration regression guard: the rewired core wrapper produces the
    correct on-disk content and the durable write path fsyncs."""
    from server.routes.engine_rebuild_revert_core import _atomic_replace
    target = tmp_path / "c.py"
    target.write_text("before", encoding="utf-8")
    with patch("server.engine_rebuild.atomic_io.os.fsync") as mock_fsync:
        _atomic_replace(str(target), "after\n")
    assert target.read_text(encoding="utf-8") == "after\n"
    mock_fsync.assert_called()
