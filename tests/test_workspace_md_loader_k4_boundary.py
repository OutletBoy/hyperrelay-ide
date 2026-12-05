"""
Tests for workspace_md_loader -- K4 boundary axis.

Coverage targets
----------------
T1-14  Binary-file detection (~3 tests):

  1. test_binary_file_silently_dropped       -- a file with NUL bytes is dropped;
                                               "binary-content" appears in a DEBUG
                                               log record; the file does not appear
                                               in the returned entries.
  2. test_utf8_non_ascii_loads_normally      -- a file with valid non-ASCII UTF-8
                                               content (emoji, accented characters)
                                               loads without triggering binary
                                               detection (no false positive).
  3. test_empty_file_not_binary              -- an empty file contains no NUL byte
                                               and must not be dropped by the
                                               binary-content gate; it loads as
                                               empty content.

T1-15  External-include approval gate (~4 tests):

  4. test_external_include_denied_by_default -- an @include in workspace that
                                               resolves outside the workspace root
                                               is silently dropped; the
                                               "external-include-denied" log reason
                                               is emitted; no exception raised.
  5. test_external_include_approved_allowlist -- supplying a SessionPermConfig with
                                               the external path in
                                               external_include_allowlist causes the
                                               external include to load normally.
  6. test_in_workspace_include_not_gated     -- a normal @include whose target is
                                               inside the workspace root is NOT
                                               gated by the external-include check;
                                               it loads normally with no
                                               "external-include-denied" record.
  7. test_worktree_boundary_fires_before_external -- a file inside a nested worktree
                                               is dropped at Gate 3 (worktree-boundary
                                               log), not at Gate 10a; the
                                               "external-include-denied" log must NOT
                                               appear for this drop path.

T1-11 PARTIAL  Cycle spanning a worktree boundary (~1 test):

  8. test_cross_boundary_cycle_no_infinite_loop -- file A in workspace @includes
                                               file B in a nested worktree; file B
                                               @includes file A back.  Verify:
                                               (a) no infinite loop (test terminates),
                                               (b) A loads exactly once,
                                               (c) B is dropped (worktree-boundary log
                                                   present),
                                               (d) cycle-dedup gate did NOT fire
                                                   (no "cycle-dedup" record -- the
                                                   boundary drop short-circuits before
                                                   B is added to the processed set).

Isolation notes
---------------
All tests use tmp_path (pytest built-in) for filesystem isolation.
caplog fixture is used with ``caplog.at_level(logging.DEBUG, logger=LOGGER_NAME)``
to capture DEBUG records from this module only.
_under_ws and _load_ws helpers follow the K1/K2/K3 pattern.
SessionPermConfig is imported directly for allowlist tests.
"""

from __future__ import annotations

import logging
import pytest
from pathlib import Path

import server.engine_rebuild.workspace_md_loader as _loader_mod
from server.engine_rebuild.workspace_md_loader import (
    MemoryEntry,
    invalidate_cache,
    load_workspace_md,
)
from server.engine_rebuild.permission_engine import SessionPermConfig

LOGGER_NAME = "server.engine_rebuild.workspace_md_loader"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write(path: Path, text: str) -> Path:
    """Write *text* to *path*, creating parent directories as needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_bytes(path: Path, data: bytes) -> Path:
    """Write raw *data* to *path*, creating parent directories as needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _under_ws(entries: list[MemoryEntry], workspace: Path) -> list[MemoryEntry]:
    """Return only entries whose source file sits under *workspace*."""
    ws_str = str(workspace.resolve())
    return [
        e for e in entries
        if (
            e.path.startswith(ws_str + "\\")
            or e.path.startswith(ws_str + "/")
            or e.path == ws_str
        )
    ]


def _load_ws(
    ws: Path,
    session_perm_config: SessionPermConfig | None = None,
) -> list[MemoryEntry]:
    """Convenience: load with fake DI roots to avoid real home/etc traversal."""
    invalidate_cache()
    return load_workspace_md(
        str(ws),
        user_home_override=str(ws / "fake_home"),
        managed_etc_override=str(ws / "fake_etc"),
        session_perm_config=session_perm_config,
    )


def _has_debug_record_containing(records: list, *fragments: str) -> bool:
    """Return True if any DEBUG-level record's message contains all *fragments*."""
    for rec in records:
        if rec.levelno == logging.DEBUG:
            msg = rec.getMessage()
            if all(frag in msg for frag in fragments):
                return True
    return False


# ---------------------------------------------------------------------------
# T1-14 -- Binary-file detection
# ---------------------------------------------------------------------------

class TestBinaryFileDetection:
    """Tests for the binary-content gate (_is_binary_file + Gate 5a)."""

    def test_binary_file_silently_dropped(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A file containing NUL bytes is dropped with a 'binary-content' DEBUG log.

        The binary-content gate probes the first ~512 bytes for a NUL byte
        (\\x00).  A file with such bytes is silently dropped; it must not
        appear in the returned entries and must not raise any exception.
        """
        ws = tmp_path / "proj"
        ws.mkdir()
        # Write a file that looks like binary: NUL bytes in the head section.
        _write_bytes(ws / "pinpals.md", b"\x00\x01\x02# binary content\n")

        with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
            entries = _load_ws(ws)

        ws_entries = _under_ws(entries, ws)
        assert ws_entries == [], "binary file must not appear in entries"
        assert _has_debug_record_containing(caplog.records, "binary-content"), (
            f"Expected 'binary-content' in a DEBUG record; "
            f"got: {[r.getMessage() for r in caplog.records]}"
        )

    def test_utf8_non_ascii_loads_normally(self, tmp_path: Path) -> None:
        """A file with valid non-ASCII UTF-8 content is not misidentified as binary.

        Emoji, accented characters, and other multi-byte UTF-8 sequences contain
        no NUL bytes and must pass the binary-content gate without issue.
        """
        ws = tmp_path / "proj"
        ws.mkdir()
        # Mix of ASCII and multi-byte UTF-8 sequences; no NUL byte present.
        content = "# project rules\nUse camelCase for variables.\nCafé \U0001f600\n"
        _write(ws / "pinpals.md", content)

        entries = _load_ws(ws)
        ws_entries = _under_ws(entries, ws)
        assert len(ws_entries) == 1, "UTF-8 non-ASCII file must load normally"
        assert "project rules" in ws_entries[0].content

    def test_empty_file_not_binary(self, tmp_path: Path) -> None:
        """An empty file contains no NUL byte and must not be dropped by the binary gate.

        The probe reads up to 512 bytes; an empty file returns an empty bytes
        object which contains no NUL, so the gate treats it as non-binary.
        The file loads as an entry with empty content.
        """
        ws = tmp_path / "proj"
        ws.mkdir()
        _write_bytes(ws / "pinpals.md", b"")

        entries = _load_ws(ws)
        ws_entries = _under_ws(entries, ws)
        assert len(ws_entries) == 1, "Empty file must not be dropped by binary-content gate"
        assert ws_entries[0].content == ""


# ---------------------------------------------------------------------------
# T1-15 -- External-include approval gate
# ---------------------------------------------------------------------------

class TestExternalIncludeGate:
    """Tests for the external-include approval check in Gate 10a."""

    def test_external_include_denied_by_default(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """An @include resolving outside workspace_root is denied by default.

        With no session_perm_config supplied (default deny), an @include
        whose resolved path falls outside the workspace root must be silently
        dropped.  The 'external-include-denied' log reason must appear; the
        external file must not appear in entries.
        """
        ws = tmp_path / "proj"
        ws.mkdir()
        # External file sits at tmp_path level, above ws.
        external = _write(tmp_path / "external_rules.md", "# external rules\n")
        # The workspace instruction file @includes the external path.
        _write(ws / "pinpals.md", f"@{external}\n# main content\n")

        with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
            entries = _load_ws(ws)  # no session_perm_config = default deny

        external_entries = [e for e in entries if "external_rules" in e.path]
        assert external_entries == [], "external include must be denied by default"
        assert _has_debug_record_containing(caplog.records, "external-include-denied"), (
            f"Expected 'external-include-denied' in a DEBUG record; "
            f"got: {[r.getMessage() for r in caplog.records]}"
        )

    def test_external_include_approved_allowlist(self, tmp_path: Path) -> None:
        """An external include is approved when the path is in external_include_allowlist.

        Supplying a SessionPermConfig with the resolved external path in
        external_include_allowlist causes the external include to load normally.
        """
        ws = tmp_path / "proj"
        ws.mkdir()
        external = _write(tmp_path / "shared_rules.md", "# shared org rules\n")
        _write(ws / "pinpals.md", f"@{external}\n# main content\n")

        resolved_external = str(external.resolve())
        cfg = SessionPermConfig(
            working_dir=str(ws),
            external_include_allowlist=(resolved_external,),
        )

        entries = _load_ws(ws, session_perm_config=cfg)
        external_entries = [e for e in entries if "shared_rules" in e.path]
        assert len(external_entries) == 1, (
            "External include in allowlist must load normally"
        )
        assert "shared org rules" in external_entries[0].content

    def test_in_workspace_include_not_gated(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A normal in-workspace @include is not subject to the external-include gate.

        When the include target resolves to a path inside workspace_root, Gate 10a
        does not fire; the file loads normally with no 'external-include-denied' record.
        """
        ws = tmp_path / "proj"
        ws.mkdir()
        _write(ws / "shared.md", "# shared in-workspace rules\n")
        _write(ws / "pinpals.md", "@shared.md\n# main content\n")

        with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
            entries = _load_ws(ws)

        shared_entries = [e for e in entries if "shared.md" in e.path]
        assert len(shared_entries) == 1, "In-workspace include must load normally"
        assert not _has_debug_record_containing(caplog.records, "external-include-denied"), (
            "No 'external-include-denied' record expected for an in-workspace include"
        )

    def test_worktree_boundary_fires_before_external(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Gate 3 (worktree-boundary) fires for nested-worktree files, not Gate 10a.

        A file inside a nested worktree is dropped at Gate 3 with the
        'worktree-boundary' log reason.  Gate 10a (external-include-denied) must
        NOT appear for this drop path, confirming the two gates are distinct and
        ordered correctly (Gate 3 fires on the file itself before Gate 10a fires
        on its @include target).

        Note: the nested worktree directory IS inside workspace_root, so from
        T1-15's perspective its files could also be considered external includes
        (their path is inside ws_root but the directory is a nested worktree).
        However, Gate 3 fires first and short-circuits the load before Gate 10a
        is reached on the file itself.  When the parent file @includes the nested
        file, Gate 3 fires on the recursive call for the nested file.
        """
        ws = tmp_path / "proj"
        ws.mkdir()
        # Create a nested worktree inside the workspace.
        nested = ws / "feature"
        nested.mkdir()
        (nested / ".git").mkdir()  # marks nested worktree boundary
        _write(nested / "extra.md", "# nested content\n")
        # Main instruction file @includes the nested file.
        _write(ws / "pinpals.md", "@feature/extra.md\n# main content\n")

        with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
            entries = _load_ws(ws)

        nested_entries = [e for e in entries if "extra.md" in e.path]
        assert nested_entries == [], "nested-worktree file must not load"

        assert _has_debug_record_containing(caplog.records, "worktree-boundary"), (
            "Expected 'worktree-boundary' in a DEBUG record"
        )
        assert not _has_debug_record_containing(caplog.records, "external-include-denied"), (
            "Gate 3 (worktree-boundary) fires first; 'external-include-denied' must not appear"
        )


# ---------------------------------------------------------------------------
# T1-11 PARTIAL -- Cycle spanning a worktree boundary
# ---------------------------------------------------------------------------

class TestCrossWorktreeCycle:
    """Regression test for T1-11 PARTIAL: cycles spanning worktree boundaries."""

    def test_cross_boundary_cycle_no_infinite_loop(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A cycle spanning a worktree boundary terminates without infinite recursion.

        Layout:
          ws/pinpals.md        -- @includes ws/feature/rules.md (nested worktree)
          ws/feature/rules.md  -- @includes ws/pinpals.md (would cycle back)

        Expected outcomes:
          (a) The test terminates (no infinite loop or recursion error).
          (b) pinpals.md loads exactly once.
          (c) feature/rules.md is dropped at Gate 3 (worktree-boundary) before
              its @include of pinpals.md can fire.
          (d) The cycle-dedup gate does NOT fire ('cycle-dedup' absent from log),
              confirming the boundary drop short-circuits before the processed set
              is consulted for the cycling path.

        Closure attestation (T1-11 PARTIAL):
          Cycles spanning worktree boundaries are closed transitively via T1-12
          (worktree-boundary drops the cycling file before its @include can fire)
          and T1-15 (external @includes are denied by default).  The cycle-dedup
          processed set still guards in-workspace cycles.  No new cycle-dedup
          logic was required.
        """
        ws = tmp_path / "proj"
        ws.mkdir()

        # Create the nested worktree boundary.
        nested = ws / "feature"
        nested.mkdir()
        (nested / ".git").mkdir()

        # File B (in nested worktree) @includes file A (back in workspace root).
        pinpals_abs = str((ws / "pinpals.md").resolve())
        _write(nested / "rules.md", f"@{pinpals_abs}\n# nested rules\n")

        # File A @includes file B (in nested worktree).
        _write(ws / "pinpals.md", "@feature/rules.md\n# main content\n")

        with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
            entries = _load_ws(ws)

        # (a) The test reaches this line -- no infinite loop.

        # (b) pinpals.md loads exactly once.
        pinpals_entries = [e for e in entries if "pinpals.md" in e.path]
        assert len(pinpals_entries) == 1, (
            f"pinpals.md must load exactly once; got {len(pinpals_entries)} entries"
        )

        # (c) feature/rules.md is NOT in entries (dropped at worktree boundary).
        nested_entries = [e for e in entries if "rules.md" in e.path]
        assert nested_entries == [], "nested worktree file must be dropped at Gate 3"

        assert _has_debug_record_containing(caplog.records, "worktree-boundary"), (
            "Expected 'worktree-boundary' log for nested file"
        )

        # (d) cycle-dedup must NOT have fired -- boundary gate pre-empts it.
        assert not _has_debug_record_containing(caplog.records, "cycle-dedup"), (
            "cycle-dedup must not fire when the boundary gate short-circuits first"
        )
