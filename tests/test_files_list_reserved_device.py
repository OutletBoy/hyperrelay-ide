"""Regression: /api/files/list must survive a Windows reserved-device-name path.

Bug (2026-06-05): a path named `nul` (or con/aux/prn/com#/lpt#) in the active
project root made os.path.relpath raise
    ValueError: path is on mount '\\.\nul', start on mount 'C:'
which aborted the ENTIRE file walk -> HTTP 500 -> the explorer's buildFileTree
called .forEach on the 500 error body -> "files.forEach is not a function".

Tripwire: list_project_files MUST skip the un-relpath-able entry and return the
rest. Remove the try/except in files.list_project_files and this test FAILS
(the ValueError propagates out).
"""
import os

from server.routes import files as files_mod


def test_list_project_files_skips_unrelpathable_entry(tmp_path, monkeypatch):
    # A small real tree: two normal files in two dirs.
    (tmp_path / "good1.txt").write_text("a", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "good2.txt").write_text("b", encoding="utf-8")

    real_relpath = os.path.relpath

    def fake_relpath(path, start):
        # Simulate the reserved-device-name path: relpath blows up on exactly
        # one entry, exactly as ntpath does for `nul` (different mount).
        if os.path.basename(str(path)) == "good2.txt":
            raise ValueError("path is on mount '\\\\.\\nul', start on mount 'C:'")
        return real_relpath(path, start)

    monkeypatch.setattr(files_mod.os.path, "relpath", fake_relpath)

    # Must NOT raise; must return the surviving file and omit the bad one.
    result = files_mod.list_project_files(str(tmp_path))

    assert "good1.txt" in result
    assert not any("good2.txt" in entry for entry in result)


def test_list_project_files_returns_plain_relative_paths(tmp_path):
    # Happy path stays intact: forward-slash relative paths, no exception.
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    nested = tmp_path / "dir"
    nested.mkdir()
    (nested / "b.txt").write_text("y", encoding="utf-8")

    result = files_mod.list_project_files(str(tmp_path))

    assert "a.txt" in result
    assert "dir/b.txt" in result
    assert all("\\" not in entry for entry in result)  # forward slashes only
