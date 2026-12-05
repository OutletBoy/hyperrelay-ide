"""
Tests for workspace_md_loader -- dual-scan precedence, rename, and backward-compat.

Coverage targets
----------------
1.  pinpals.md primary: only pinpals.md present at workspace root -> loaded.
2.  CLAUDE.md fallback: only CLAUDE.md present -> loaded.
3.  Both-present precedence: pinpals.md wins; CLAUDE.md is skipped.
4.  Neither present: empty result (from within-workspace scope).
5.  .claude/ subdir pinpals wins: .claude/pinpals.md takes precedence.
6.  .claude/ subdir fallback: .claude/CLAUDE.md loads when pinpals absent.
7.  Multi-ancestor walk: each ancestor independently picks its primary file.
8.  @include resolution: directive expands relative paths correctly.
9.  Fenced-block suppression: @include inside triple-backtick block is ignored.
10. Cycle detection: file that includes itself does not recurse infinitely.
11. format_memory_block empty: returns "" (not a heading).
12. format_memory_block attribution comment format.
13. Tier 4 backward-compat: CLAUDE.local.md still loads.
14. Tier 4 ordering: CLAUDE.local.md appears after Tier 3 entries.
15. Tier 1 backward-compat: hardcoded managed CLAUDE.md loads via override.
16. Tier 2 backward-compat: hardcoded user CLAUDE.md loads via override.
17. invalidate_cache targeted eviction.
18. WORKSPACE_INSTRUCTION_FILES constant shape.

Design note on ancestor-walk isolation
---------------------------------------
The ancestor walk in _walk_project_ancestry climbs from the filesystem root
down to the workspace.  When tests use tmp_path (under C:/Users/.../AppData),
the walk may pick up real CLAUDE.md or pinpals.md files from ancestor
directories (e.g. C:/Users/user/.claude/CLAUDE.md).  To isolate tests, the
helper functions below filter entries by whether their path is under the test
workspace root (_under_ws).  Tests that specifically verify dual-scan
precedence within a single directory use this filter to eliminate ambient
ancestor entries from assertions.
"""

from __future__ import annotations

import pytest
from pathlib import Path

from server.engine_rebuild.workspace_md_loader import (
    WORKSPACE_INSTRUCTION_FILES,
    MemoryEntry,
    format_memory_block,
    invalidate_cache,
    load_workspace_md,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write(path: Path, text: str) -> Path:
    """Write *text* to *path*, creating parent directories as needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _under_ws(entries: list[MemoryEntry], workspace: Path) -> list[MemoryEntry]:
    """Return only entries whose source file sits under *workspace*."""
    ws_str = str(workspace.resolve())
    return [
        e for e in entries
        if e.path.startswith(ws_str + "\\") or e.path.startswith(ws_str + "/") or e.path == ws_str
    ]


# ---------------------------------------------------------------------------
# 1. pinpals.md primary -- only pinpals.md present
# ---------------------------------------------------------------------------

def test_pinpals_primary_only(tmp_path: Path) -> None:
    """When only pinpals.md exists at workspace root, it is loaded.

    Uses _under_ws filter to exclude any real CLAUDE.md that the ancestor
    walk may pick up from directories above tmp_path (e.g. ~/.claude/CLAUDE.md).
    The assertion verifies workspace-local dual-scan behaviour only.
    """
    _write(tmp_path / "pinpals.md", "# pinpals instructions")
    invalidate_cache()
    all_entries = load_workspace_md(
        str(tmp_path),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    ws_entries = _under_ws(all_entries, tmp_path)
    names = [Path(e.path).name for e in ws_entries]
    assert "pinpals.md" in names
    # Within the workspace, CLAUDE.md must not appear (pinpals.md won).
    assert "CLAUDE.md" not in names


# ---------------------------------------------------------------------------
# 2. CLAUDE.md fallback -- only CLAUDE.md present
# ---------------------------------------------------------------------------

def test_claude_md_fallback(tmp_path: Path) -> None:
    """When only CLAUDE.md exists at workspace root, it is loaded as fallback."""
    _write(tmp_path / "CLAUDE.md", "# claude fallback")
    invalidate_cache()
    all_entries = load_workspace_md(
        str(tmp_path),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    ws_entries = _under_ws(all_entries, tmp_path)
    names = [Path(e.path).name for e in ws_entries]
    assert "CLAUDE.md" in names
    assert "pinpals.md" not in names


# ---------------------------------------------------------------------------
# 3. Both present: pinpals.md wins, CLAUDE.md skipped
# ---------------------------------------------------------------------------

def test_both_present_pinpals_wins(tmp_path: Path) -> None:
    """When both pinpals.md and CLAUDE.md exist, only pinpals.md is loaded
    from the workspace root directory.
    """
    _write(tmp_path / "pinpals.md", "# pinpals content")
    _write(tmp_path / "CLAUDE.md", "# claude content")
    invalidate_cache()
    all_entries = load_workspace_md(
        str(tmp_path),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    ws_entries = _under_ws(all_entries, tmp_path)
    names = [Path(e.path).name for e in ws_entries]
    assert "pinpals.md" in names
    # CLAUDE.md must not appear within this workspace (pinpals.md won the race).
    assert "CLAUDE.md" not in names


# ---------------------------------------------------------------------------
# 4. Neither present: workspace contributes nothing
# ---------------------------------------------------------------------------

def test_neither_present_empty(tmp_path: Path) -> None:
    """With no instruction files in the workspace itself, _under_ws returns [].

    Ambient ancestor entries (from the real machine) may exist in the full
    result but are excluded by the _under_ws filter, confirming the workspace
    contributes nothing when neither pinpals.md nor CLAUDE.md is present.
    """
    invalidate_cache()
    all_entries = load_workspace_md(
        str(tmp_path),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    ws_entries = _under_ws(all_entries, tmp_path)
    assert ws_entries == []


# ---------------------------------------------------------------------------
# 5. .claude/ subdirectory dual-scan
# ---------------------------------------------------------------------------

def test_claude_subdir_pinpals_wins(tmp_path: Path) -> None:
    """In .claude/, pinpals.md takes precedence over CLAUDE.md."""
    _write(tmp_path / ".claude" / "pinpals.md", "# subdir pinpals")
    _write(tmp_path / ".claude" / "CLAUDE.md", "# subdir claude fallback")
    invalidate_cache()
    all_entries = load_workspace_md(
        str(tmp_path),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    ws_entries = _under_ws(all_entries, tmp_path)
    names = [Path(e.path).name for e in ws_entries]
    assert "pinpals.md" in names
    assert "CLAUDE.md" not in names


def test_claude_subdir_fallback(tmp_path: Path) -> None:
    """In .claude/, CLAUDE.md is loaded when pinpals.md is absent."""
    _write(tmp_path / ".claude" / "CLAUDE.md", "# subdir claude")
    invalidate_cache()
    all_entries = load_workspace_md(
        str(tmp_path),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    ws_entries = _under_ws(all_entries, tmp_path)
    names = [Path(e.path).name for e in ws_entries]
    assert "CLAUDE.md" in names
    # Confirm the loaded CLAUDE.md actually came from the .claude/ subdir,
    # not from the workspace root (otherwise an ancestor real CLAUDE.md
    # could vacuously satisfy the assertion above).
    claude_md_entries = [
        e for e in ws_entries if Path(e.path).name == "CLAUDE.md"
    ]
    assert any(".claude" in Path(e.path).parts for e in claude_md_entries)


# ---------------------------------------------------------------------------
# 6. Multi-ancestor walk: each ancestor independently picks its primary
# ---------------------------------------------------------------------------

def test_multi_ancestor_independent_selection(tmp_path: Path) -> None:
    """Each ancestor picks its own primary independently.

    Layout:
      tmp_path/parent/  -- has CLAUDE.md only
      tmp_path/parent/child/  -- workspace root; has pinpals.md only

    Both should appear in the result; pinpals.md from child, CLAUDE.md from parent.
    """
    parent = tmp_path / "parent"
    child = parent / "child"
    _write(parent / "CLAUDE.md", "# parent instructions")
    _write(child / "pinpals.md", "# child instructions")
    invalidate_cache()
    entries = load_workspace_md(
        str(child),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    names = [Path(e.path).name for e in entries]
    assert "CLAUDE.md" in names   # parent contributes its fallback
    assert "pinpals.md" in names  # child contributes its primary
    # pinpals.md from child should appear AFTER parent's CLAUDE.md (higher priority)
    claude_idx = next(i for i, e in enumerate(entries) if Path(e.path).name == "CLAUDE.md")
    pinpals_idx = next(i for i, e in enumerate(entries) if Path(e.path).name == "pinpals.md")
    assert pinpals_idx > claude_idx


# ---------------------------------------------------------------------------
# 7. @include resolution (relative path)
# ---------------------------------------------------------------------------

def test_include_directive_relative(tmp_path: Path) -> None:
    """@include on a bare line pulls in the target file before the includer."""
    _write(tmp_path / "shared.md", "# shared content")
    main_text = "@shared.md\n# main instructions"
    _write(tmp_path / "pinpals.md", main_text)
    invalidate_cache()
    entries = load_workspace_md(
        str(tmp_path),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    paths = [Path(e.path).name for e in entries]
    assert "shared.md" in paths
    assert "pinpals.md" in paths
    # shared.md (included) must have LOWER priority_index than pinpals.md (includer)
    shared_idx = next(e.priority_index for e in entries if Path(e.path).name == "shared.md")
    main_idx = next(e.priority_index for e in entries if Path(e.path).name == "pinpals.md")
    assert shared_idx < main_idx


# ---------------------------------------------------------------------------
# 8. Fenced-block suppression
# ---------------------------------------------------------------------------

def test_include_inside_fence_ignored(tmp_path: Path) -> None:
    """@include inside a triple-backtick block is not processed."""
    _write(tmp_path / "should_not_load.md", "# must not appear")
    fenced = "```\n@should_not_load.md\n```\n# actual instructions"
    _write(tmp_path / "pinpals.md", fenced)
    invalidate_cache()
    entries = load_workspace_md(
        str(tmp_path),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    names = [Path(e.path).name for e in entries]
    assert "should_not_load.md" not in names
    assert "pinpals.md" in names


# ---------------------------------------------------------------------------
# 9. Cycle detection
# ---------------------------------------------------------------------------

def test_cycle_detection_self_include(tmp_path: Path) -> None:
    """A file that @includes itself must not cause infinite recursion."""
    _write(tmp_path / "pinpals.md", "@pinpals.md\n# self-referential")
    invalidate_cache()
    entries = load_workspace_md(
        str(tmp_path),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    # Must return exactly one entry (not recurse infinitely).
    names = [Path(e.path).name for e in entries]
    assert names.count("pinpals.md") == 1


# ---------------------------------------------------------------------------
# 10. format_memory_block empty -> ""
# ---------------------------------------------------------------------------

def test_format_memory_block_empty() -> None:
    """format_memory_block([]) returns empty string, not a heading."""
    result = format_memory_block([])
    assert result == ""


# ---------------------------------------------------------------------------
# 11. format_memory_block attribution comment
# ---------------------------------------------------------------------------

def test_format_memory_block_attribution(tmp_path: Path) -> None:
    """Each entry in format_memory_block output has a source attribution comment."""
    _write(tmp_path / "pinpals.md", "# instructions")
    invalidate_cache()
    entries = load_workspace_md(
        str(tmp_path),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    assert entries
    block = format_memory_block(entries)
    assert "<!-- source:" in block
    assert "(tier 3)" in block


# ---------------------------------------------------------------------------
# 12. Tier 4 backward-compat: CLAUDE.local.md loads at workspace root
# ---------------------------------------------------------------------------

def test_tier4_local_file_loads(tmp_path: Path) -> None:
    """CLAUDE.local.md at workspace root is loaded as tier 4 (backward-compat)."""
    _write(tmp_path / "CLAUDE.local.md", "# local overrides")
    invalidate_cache()
    entries = load_workspace_md(
        str(tmp_path),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    tier4 = [e for e in entries if e.tier == 4]
    assert tier4, "Expected tier 4 entry for CLAUDE.local.md"
    assert Path(tier4[0].path).name == "CLAUDE.local.md"


def test_tier4_loads_after_tier3(tmp_path: Path) -> None:
    """Tier 4 (CLAUDE.local.md) has higher priority_index than tier 3 files."""
    _write(tmp_path / "pinpals.md", "# project instructions")
    _write(tmp_path / "CLAUDE.local.md", "# local overrides")
    invalidate_cache()
    entries = load_workspace_md(
        str(tmp_path),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    tier3_max = max(e.priority_index for e in entries if e.tier == 3)
    tier4_min = min(e.priority_index for e in entries if e.tier == 4)
    assert tier4_min > tier3_max


# ---------------------------------------------------------------------------
# 13. Tier 1/2 backward-compat: hardcoded CLAUDE.md via overrides
# ---------------------------------------------------------------------------

def test_tier1_managed_loads_via_override(tmp_path: Path) -> None:
    """Tier 1 managed CLAUDE.md loads when managed_etc_override is provided."""
    managed_dir = tmp_path / "managed" / "hyperrelay"
    _write(managed_dir / "CLAUDE.md", "# enterprise policy")
    invalidate_cache()
    entries = load_workspace_md(
        str(tmp_path / "workspace"),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(managed_dir),
    )
    tier1 = [e for e in entries if e.tier == 1]
    assert tier1, "Expected tier 1 entry from managed override"
    assert "enterprise policy" in tier1[0].content


def test_tier2_user_loads_via_override(tmp_path: Path) -> None:
    """Tier 2 user CLAUDE.md under .hyperrelay/ loads when user_home_override provided."""
    user_home = tmp_path / "fake_home"
    _write(user_home / ".hyperrelay" / "CLAUDE.md", "# user preferences")
    invalidate_cache()
    entries = load_workspace_md(
        str(tmp_path / "workspace"),
        user_home_override=str(user_home),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    tier2 = [e for e in entries if e.tier == 2]
    assert tier2, "Expected tier 2 entry from user home override"
    assert "user preferences" in tier2[0].content


# ---------------------------------------------------------------------------
# 14. invalidate_cache targeted eviction
# ---------------------------------------------------------------------------

def test_invalidate_cache_targeted(tmp_path: Path) -> None:
    """invalidate_cache(path) evicts only entries related to that workspace.

    Verifies by checking workspace-local entries (via _under_ws) so that
    ambient ancestor CLAUDE.md files from the real machine do not interfere
    with the content assertions.
    """
    ws1 = tmp_path / "ws1"
    ws2 = tmp_path / "ws2"
    _write(ws1 / "pinpals.md", "# ws1")
    _write(ws2 / "pinpals.md", "# ws2")
    invalidate_cache()

    # Populate cache for both workspaces.
    all1 = load_workspace_md(
        str(ws1),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    all2 = load_workspace_md(
        str(ws2),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    ws1_entries = _under_ws(all1, ws1)
    ws2_entries = _under_ws(all2, ws2)
    assert ws1_entries and ws2_entries

    # Invalidate only ws1.
    invalidate_cache(str(ws1))

    # Mutate ws1's file content.
    _write(ws1 / "pinpals.md", "# ws1 updated")

    # ws1 reload must pick up the updated content.
    all1_new = load_workspace_md(
        str(ws1),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    ws1_new = _under_ws(all1_new, ws1)
    assert ws1_new, "ws1 workspace-local entries must be present after reload"
    assert any("ws1 updated" in e.content for e in ws1_new)

    # ws2 must still return cached result (content unchanged from first load).
    all2_cached = load_workspace_md(
        str(ws2),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )
    ws2_cached = _under_ws(all2_cached, ws2)
    assert ws2_cached, "ws2 workspace-local entries must still be cached"
    assert any("ws2" in e.content for e in ws2_cached)


# ---------------------------------------------------------------------------
# 15. WORKSPACE_INSTRUCTION_FILES constant shape
# ---------------------------------------------------------------------------

def test_workspace_instruction_files_constant() -> None:
    """WORKSPACE_INSTRUCTION_FILES is a 2-tuple with pinpals.md first."""
    assert isinstance(WORKSPACE_INSTRUCTION_FILES, tuple)
    assert len(WORKSPACE_INSTRUCTION_FILES) == 2
    assert WORKSPACE_INSTRUCTION_FILES[0] == "pinpals.md"
    assert WORKSPACE_INSTRUCTION_FILES[1] == "CLAUDE.md"
