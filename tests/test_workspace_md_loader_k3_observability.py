"""
Tests for workspace_md_loader -- K3 observability axis.

Coverage targets
----------------
T1-17  Per-gate DEBUG logging (9 drop-site tests + 1 success test + 2 level-discipline tests):

  Successful load:
  1. test_log_loaded_on_success          -- loading a file produces a DEBUG record
                                           containing "loaded" and the resolved path.

  Drop gates (one per drop site):
  2. test_log_depth_cap                  -- @include chain exceeding _MAX_INCLUDE_DEPTH
                                           emits "depth-cap" at DEBUG level.
  3. test_log_path_exclude               -- path matching _PATH_EXCLUDE_PATTERNS
                                           emits "path-exclude" at DEBUG level.
  4. test_log_worktree_boundary          -- file inside a nested worktree emits
                                           "worktree-boundary" at DEBUG level.
  5. test_log_cycle_dedup                -- self-include cycle emits "cycle-dedup"
                                           at DEBUG level.
  6. test_log_missing_target             -- @include pointing to a nonexistent path
                                           emits "missing-target" at DEBUG level.
 6b. test_log_read_failure               -- non-UTF-8 file content fails _safe_read
                                           and emits "read-failure" at DEBUG level.
  7. test_log_safelist_drop              -- file matching no _CONTENT_SAFELIST pattern
                                           emits "safelist" at DEBUG level.
  8. test_log_frontmatter_mismatch       -- file with applies_to that does not match
                                           workspace root emits "frontmatter-mismatch"
                                           at DEBUG level.

  Level discipline:
  9. test_no_warning_or_above_on_load    -- normal load produces zero records at
                                           WARNING level or above via caplog.
 10. test_debug_silent_at_info_level     -- with caplog set to INFO, a normal load
                                           produces no records (DEBUG is below INFO).

Isolation note
--------------
All tests use tmp_path (pytest built-in) for filesystem isolation.
caplog fixture is used with ``caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)``
to capture DEBUG records from this module only.  The _loader_mod alias is used
for monkeypatching module-level constants following the K1/K2 pattern.

Logger name
-----------
LOGGER_NAME = "server.engine_rebuild.workspace_md_loader"
This is the __name__ of the module being tested.
"""

from __future__ import annotations

import logging
import re
import pytest
from pathlib import Path

import server.engine_rebuild.workspace_md_loader as _loader_mod
from server.engine_rebuild.workspace_md_loader import (
    invalidate_cache,
    load_workspace_md,
    _load_file_with_includes,
    _MAX_INCLUDE_DEPTH,
)

LOGGER_NAME = "server.engine_rebuild.workspace_md_loader"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write(path: Path, text: str) -> Path:
    """Write *text* to *path*, creating parent directories as needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _has_debug_record_containing(records: list, *fragments: str) -> bool:
    """Return True if any DEBUG-level record's message contains all *fragments*."""
    for rec in records:
        if rec.levelno == logging.DEBUG:
            msg = rec.getMessage()
            if all(frag in msg for frag in fragments):
                return True
    return False


# ---------------------------------------------------------------------------
# Test 1: successful load emits a DEBUG record
# ---------------------------------------------------------------------------

def test_log_loaded_on_success(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Loading a file emits a DEBUG record containing 'loaded' and the file path."""
    ws = tmp_path / "proj"
    ws.mkdir()
    target = _write(ws / "pinpals.md", "# instructions\n")

    invalidate_cache()
    with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
        entries = load_workspace_md(
            str(ws),
            user_home_override=str(tmp_path / "home"),
            managed_etc_override=str(tmp_path / "etc"),
        )

    ws_entries = [e for e in entries if str(ws) in e.path]
    assert ws_entries, "expected at least one entry from the workspace"

    resolved_str = str(target.resolve())
    assert _has_debug_record_containing(caplog.records, "loaded", resolved_str), (
        f"Expected a DEBUG record with 'loaded' and '{resolved_str}'; "
        f"records: {[r.getMessage() for r in caplog.records]}"
    )


# ---------------------------------------------------------------------------
# Test 2: depth-cap drop emits "depth-cap"
# ---------------------------------------------------------------------------

def test_log_depth_cap(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A recursive @include that exceeds _MAX_INCLUDE_DEPTH emits 'depth-cap'."""
    # Call the private function directly with a depth beyond the cap.
    too_deep_path = tmp_path / "never_read.md"
    accumulator: list = []
    processed: set = set()

    with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
        _load_file_with_includes(
            too_deep_path,
            tier=3,
            processed=processed,
            accumulator=accumulator,
            depth=_MAX_INCLUDE_DEPTH + 1,
        )

    assert accumulator == [], "over-depth file must not be appended"
    assert _has_debug_record_containing(caplog.records, "depth-cap"), (
        f"Expected 'depth-cap' in a DEBUG record; got: {[r.getMessage() for r in caplog.records]}"
    )


# ---------------------------------------------------------------------------
# Test 3: path-exclude drop emits "path-exclude"
# ---------------------------------------------------------------------------

def test_log_path_exclude(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A path matching _PATH_EXCLUDE_PATTERNS emits 'path-exclude'."""
    ws = tmp_path / "proj"
    ws.mkdir()
    pinpals = _write(ws / "pinpals.md", "# instructions\n")

    exclude_pattern = str(pinpals)  # exact match pattern
    monkeypatch.setattr(_loader_mod, "_PATH_EXCLUDE_PATTERNS", (exclude_pattern,))

    invalidate_cache()
    with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
        entries = load_workspace_md(
            str(ws),
            user_home_override=str(tmp_path / "home"),
            managed_etc_override=str(tmp_path / "etc"),
        )

    ws_entries = [e for e in entries if str(ws) in e.path]
    assert ws_entries == [], "excluded path must not appear in entries"
    assert _has_debug_record_containing(caplog.records, "path-exclude"), (
        f"Expected 'path-exclude' in a DEBUG record; got: {[r.getMessage() for r in caplog.records]}"
    )


# ---------------------------------------------------------------------------
# Test 4: worktree-boundary drop emits "worktree-boundary"
# ---------------------------------------------------------------------------

def test_log_worktree_boundary(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A file inside a nested worktree boundary emits 'worktree-boundary'.

    The worktree gate fires when _load_file_with_includes is called for a path
    that sits inside a nested git worktree.  This happens during @include
    resolution when the including file pulls in a target that lives inside a
    nested worktree sub-directory.  The test exercises this via an @include
    directive so the full call path (workspace_root plumbed into the recursive
    call) is exercised.
    """
    ws = tmp_path / "proj"
    ws.mkdir()
    # Create a nested worktree inside the workspace.
    nested = ws / "sub"
    nested.mkdir()
    (nested / ".git").mkdir()  # marks nested worktree boundary
    _write(nested / "rules.md", "# nested rules\n")
    # The main instruction file @includes the nested file.
    _write(ws / "pinpals.md", "@sub/rules.md\n# main content\n")

    invalidate_cache()
    with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
        entries = load_workspace_md(
            str(ws),
            user_home_override=str(tmp_path / "home"),
            managed_etc_override=str(tmp_path / "etc"),
        )

    nested_entries = [e for e in entries if "rules.md" in e.path]
    assert nested_entries == [], "file inside nested worktree must not appear in entries"
    assert _has_debug_record_containing(caplog.records, "worktree-boundary"), (
        f"Expected 'worktree-boundary' in a DEBUG record; got: {[r.getMessage() for r in caplog.records]}"
    )


# ---------------------------------------------------------------------------
# Test 5: cycle-dedup drop emits "cycle-dedup"
# ---------------------------------------------------------------------------

def test_log_cycle_dedup(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A self-include cycle emits 'cycle-dedup' at DEBUG level."""
    ws = tmp_path / "proj"
    ws.mkdir()
    # File that @includes itself -- cycle detection must fire on the second visit.
    target = _write(ws / "pinpals.md", "@pinpals.md\n# body\n")

    invalidate_cache()
    with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
        entries = load_workspace_md(
            str(ws),
            user_home_override=str(tmp_path / "home"),
            managed_etc_override=str(tmp_path / "etc"),
        )

    ws_entries = [e for e in entries if str(ws) in e.path]
    assert len(ws_entries) == 1, "self-include must yield exactly one entry (not infinite)"
    assert _has_debug_record_containing(caplog.records, "cycle-dedup"), (
        f"Expected 'cycle-dedup' in a DEBUG record; got: {[r.getMessage() for r in caplog.records]}"
    )


# ---------------------------------------------------------------------------
# Test 6: missing-target drop emits "missing-target"
# ---------------------------------------------------------------------------

def test_log_missing_target(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """An @include pointing to a nonexistent file emits 'missing-target'."""
    ws = tmp_path / "proj"
    ws.mkdir()
    # pinpals.md @includes a file that does not exist — gate 5 fires.
    _write(ws / "pinpals.md", "@does_not_exist.md\n# body\n")

    invalidate_cache()
    with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
        load_workspace_md(
            str(ws),
            user_home_override=str(tmp_path / "home"),
            managed_etc_override=str(tmp_path / "etc"),
        )

    assert _has_debug_record_containing(caplog.records, "missing-target"), (
        f"Expected 'missing-target' in a DEBUG record; got: {[r.getMessage() for r in caplog.records]}"
    )


# ---------------------------------------------------------------------------
# Test 6b: read-failure drop emits "read-failure"
# ---------------------------------------------------------------------------

def test_log_read_failure(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A file that fails UTF-8 decode emits 'read-failure' at DEBUG level.

    _safe_read returns None on UnicodeDecodeError (per the loader's tolerant
    I/O posture); Gate 6 then logs the drop.  Writing raw non-UTF-8 bytes to
    pinpals.md is the simplest way to trigger this path without touching
    filesystem permissions.
    """
    ws = tmp_path / "proj"
    ws.mkdir()
    # 0xff is invalid as the first byte of a UTF-8 sequence; decode will fail.
    (ws / "pinpals.md").write_bytes(b"\xff\xfe# not valid utf-8\n")

    invalidate_cache()
    with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
        load_workspace_md(
            str(ws),
            user_home_override=str(tmp_path / "home"),
            managed_etc_override=str(tmp_path / "etc"),
        )

    assert _has_debug_record_containing(caplog.records, "read-failure"), (
        f"Expected 'read-failure' in a DEBUG record; got: {[r.getMessage() for r in caplog.records]}"
    )


# ---------------------------------------------------------------------------
# Test 7: safelist drop emits "safelist"
# ---------------------------------------------------------------------------

def test_log_safelist_drop(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A file matching no _CONTENT_SAFELIST pattern emits 'safelist'."""
    ws = tmp_path / "proj"
    ws.mkdir()
    _write(ws / "pinpals.md", "# instructions without the required token\n")

    # Inject a safelist that cannot match the file content.
    monkeypatch.setattr(
        _loader_mod,
        "_CONTENT_SAFELIST",
        (re.compile(r"REQUIRED_TOKEN_XYZ_999"),),
    )

    invalidate_cache()
    with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
        entries = load_workspace_md(
            str(ws),
            user_home_override=str(tmp_path / "home"),
            managed_etc_override=str(tmp_path / "etc"),
        )

    ws_entries = [e for e in entries if str(ws) in e.path]
    assert ws_entries == [], "safelist-failing file must not appear in entries"
    assert _has_debug_record_containing(caplog.records, "safelist"), (
        f"Expected 'safelist' in a DEBUG record; got: {[r.getMessage() for r in caplog.records]}"
    )


# ---------------------------------------------------------------------------
# Test 8: frontmatter-mismatch drop emits "frontmatter-mismatch"
# ---------------------------------------------------------------------------

def test_log_frontmatter_mismatch(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A file with non-matching applies_to emits 'frontmatter-mismatch'."""
    ws = tmp_path / "proj"
    ws.mkdir()
    fm_content = "---\napplies_to: /no/match/path/here/*\n---\n# instructions\n"
    _write(ws / "pinpals.md", fm_content)

    invalidate_cache()
    with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
        entries = load_workspace_md(
            str(ws),
            user_home_override=str(tmp_path / "home"),
            managed_etc_override=str(tmp_path / "etc"),
        )

    ws_entries = [e for e in entries if str(ws) in e.path]
    assert ws_entries == [], "applies_to-mismatching file must not appear in entries"
    assert _has_debug_record_containing(caplog.records, "frontmatter-mismatch"), (
        f"Expected 'frontmatter-mismatch' in a DEBUG record; got: {[r.getMessage() for r in caplog.records]}"
    )


# ---------------------------------------------------------------------------
# Test 9: no WARNING or above records during normal operation
# ---------------------------------------------------------------------------

def test_no_warning_or_above_on_load(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Normal workspace load produces zero log records at WARNING level or above."""
    ws = tmp_path / "proj"
    ws.mkdir()
    _write(ws / "pinpals.md", "# standard instructions\n")

    invalidate_cache()
    with caplog.at_level(logging.DEBUG, logger=LOGGER_NAME):
        load_workspace_md(
            str(ws),
            user_home_override=str(tmp_path / "home"),
            managed_etc_override=str(tmp_path / "etc"),
        )

    elevated = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert elevated == [], (
        f"Expected zero WARNING+ records from this module; got: {[r.getMessage() for r in elevated]}"
    )


# ---------------------------------------------------------------------------
# Test 10: DEBUG records are silent when log level is INFO
# ---------------------------------------------------------------------------

def test_debug_silent_at_info_level(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """With caplog at INFO level, a normal load produces no records at all."""
    ws = tmp_path / "proj"
    ws.mkdir()
    _write(ws / "pinpals.md", "# standard instructions\n")

    invalidate_cache()
    with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
        load_workspace_md(
            str(ws),
            user_home_override=str(tmp_path / "home"),
            managed_etc_override=str(tmp_path / "etc"),
        )

    module_records = [r for r in caplog.records if r.name == LOGGER_NAME]
    assert module_records == [], (
        f"Expected no records at INFO threshold; got: {[r.getMessage() for r in module_records]}"
    )
