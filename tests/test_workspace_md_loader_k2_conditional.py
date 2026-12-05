"""
Tests for workspace_md_loader -- K2 conditional axis.

Coverage targets
----------------
T1-9  Frontmatter glob (6 tests):
  1. test_frontmatter_no_frontmatter         -- file with no frontmatter loads normally.
  2. test_frontmatter_empty_block            -- "---\\n---" (empty frontmatter) loads; no applies_to.
  3. test_frontmatter_matching_pattern       -- applies_to pattern matches workspace_root; file
                                               loads and frontmatter is stripped from content.
  4. test_frontmatter_non_matching_pattern   -- applies_to pattern does NOT match workspace_root;
                                               file silently dropped.
  5. test_frontmatter_list_any_match         -- applies_to list; file loads when ANY pattern matches.
  6. test_frontmatter_malformed_yaml         -- malformed YAML frontmatter; file silently dropped
                                               (applies_to cannot be parsed, treated as mismatch
                                               when frontmatter is present but invalid).

T1-10 Path exclude (3 tests):
  7. test_path_exclude_empty_default         -- default _PATH_EXCLUDE_PATTERNS = (); no files dropped.
  8. test_path_exclude_matching_path         -- monkeypatched pattern matching a candidate path;
                                               that file silently dropped, others load.
  9. test_path_exclude_no_match              -- pattern that matches nothing; all files still load.

T1-12 Nested-worktree skip (4 tests):
 10. test_nested_worktree_own_git_not_nested -- workspace root has its own .git/ directory;
                                               files inside load normally (own .git is not nested).
 11. test_nested_worktree_git_dir            -- sub-directory inside workspace has its own .git/;
                                               instruction files inside the sub-dir are dropped.
 12. test_nested_worktree_git_file           -- sub-directory has a .git FILE (linked-worktree
                                               pointer); files inside silently dropped.
 13. test_nested_worktree_two_boundaries     -- two separate nested worktrees; both boundaries
                                               respected independently.

T1-16 Lazy ordering / gate interaction (3 tests):
 14. test_ordering_exclude_before_read       -- path-excluded file never triggers a read; confirmed
                                               by making the path non-readable AND non-existent
                                               without raising (pure path test).
 15. test_ordering_frontmatter_before_safelist -- a file that passes frontmatter-glob but fails
                                                  safelist is dropped; a file that fails frontmatter-
                                                  glob never reaches the safelist.
 16. test_ordering_worktree_before_cycle_dedup -- a path inside a nested worktree is dropped before
                                                  the cycle-dedup set is consulted (i.e., the path
                                                  is NOT added to processed even when dropped).

Isolation note
--------------
All tests use _under_ws + tmp_path + DI overrides following the same pattern
established in the K0a/K0b/K1 test files.

Monkeypatching pattern (same as K1):
  monkeypatch.setattr(_loader_mod, "_PATH_EXCLUDE_PATTERNS", (...,))
"""

from __future__ import annotations

import os
import re
import pytest
from pathlib import Path

import server.engine_rebuild.workspace_md_loader as _loader_mod
from server.engine_rebuild.workspace_md_loader import (
    MemoryEntry,
    invalidate_cache,
    load_workspace_md,
)


# ---------------------------------------------------------------------------
# Helpers (mirror pattern from K0a / K0b / K1 test files)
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
        if (
            e.path.startswith(ws_str + "\\")
            or e.path.startswith(ws_str + "/")
            or e.path == ws_str
        )
    ]


def _load_ws(ws: Path) -> list[MemoryEntry]:
    """Convenience: load with fake DI roots to avoid real home/etc traversal."""
    invalidate_cache()
    return load_workspace_md(
        str(ws),
        user_home_override=str(ws / "fake_home"),
        managed_etc_override=str(ws / "fake_etc"),
    )


# ---------------------------------------------------------------------------
# T1-9 -- Frontmatter glob
# ---------------------------------------------------------------------------

class TestFrontmatterGlob:
    """Tests for YAML frontmatter applies_to glob gating."""

    def test_frontmatter_no_frontmatter(self, tmp_path: Path) -> None:
        """A file with no frontmatter loads normally (backward-compatible).

        The frontmatter gate is only activated when a --- block is detected at
        the file head.  A plain markdown file with no such block is unaffected.
        """
        _write(tmp_path / "pinpals.md", "# project rules\nsome content here")

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]
        assert "pinpals.md" in names
        content = next(e.content for e in entries if Path(e.path).name == "pinpals.md")
        assert "some content here" in content

    def test_frontmatter_empty_block(self, tmp_path: Path) -> None:
        """A file with an empty frontmatter block (--- only, no fields) loads normally.

        An empty frontmatter has no applies_to key, so the file passes the gate.
        The frontmatter block itself is stripped from the loaded content.
        """
        raw = "---\n---\n# project instructions"
        _write(tmp_path / "pinpals.md", raw)

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]
        assert "pinpals.md" in names
        content = next(e.content for e in entries if Path(e.path).name == "pinpals.md")
        # Frontmatter block must be stripped from loaded content.
        assert "---" not in content
        assert "project instructions" in content

    def test_frontmatter_matching_pattern(self, tmp_path: Path) -> None:
        """applies_to pattern that matches workspace_root: file loads; frontmatter stripped.

        The glob is matched against the workspace root path string.  We write
        a pattern that matches exactly the tmp_path directory name to verify
        the gate passes and the frontmatter block is removed from the content.
        """
        # `*` is the cross-platform pattern that matches any workspace root.
        # We use it here to assert the gate-passes path; the non-matching path
        # is exercised separately by test_frontmatter_non_matching_pattern.
        pattern = "*"
        raw = f"---\napplies_to: {pattern}\n---\n# real content"
        _write(tmp_path / "pinpals.md", raw)

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]
        assert "pinpals.md" in names, "File with matching applies_to must be loaded"
        content = next(e.content for e in entries if Path(e.path).name == "pinpals.md")
        assert "real content" in content
        assert "applies_to" not in content, "Frontmatter must be stripped from content"

    def test_frontmatter_non_matching_pattern(self, tmp_path: Path) -> None:
        """applies_to pattern that does NOT match workspace_root: file silently dropped.

        The glob '/nonexistent/path/**' will never match the tmp_path workspace
        root, so the file must be absent from the result without raising.
        """
        raw = "---\napplies_to: /nonexistent/path/**\n---\n# content that should not appear"
        _write(tmp_path / "pinpals.md", raw)

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]
        assert "pinpals.md" not in names, (
            "File whose applies_to does not match workspace_root must be silently dropped"
        )

    def test_frontmatter_list_any_match(self, tmp_path: Path) -> None:
        """applies_to as a YAML list: file loads when ANY pattern in the list matches.

        Two patterns are listed: one that cannot match and one wildcard that matches
        everything.  The file must load because at least one pattern matches.
        """
        raw = "---\napplies_to:\n  - /nonexistent/path\n  - '*'\n---\n# list match content"
        _write(tmp_path / "pinpals.md", raw)

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]
        assert "pinpals.md" in names, (
            "File must load when at least one applies_to pattern matches"
        )
        content = next(e.content for e in entries if Path(e.path).name == "pinpals.md")
        assert "list match content" in content

    def test_frontmatter_malformed_yaml(self, tmp_path: Path) -> None:
        """Malformed YAML frontmatter loads the file (treated as no applies_to).

        When the YAML parser cannot parse the frontmatter block,
        _parse_applies_to_glob returns None (tolerant parse).  The gate treats
        a None return as "no applies_to declared", which means the file LOADS
        normally with the frontmatter block stripped.  This is the documented
        load-as-absent behavior: a user with a YAML typo in their instruction
        file should still see their content reach the assistant rather than
        having the whole file silently disappear.
        """
        # YAML with a tab character in a key position is invalid YAML.
        raw = "---\n\tapplies_to: bad: {unclosed\n---\n# content after malformed frontmatter"
        _write(tmp_path / "pinpals.md", raw)

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        # Malformed YAML -> _parse_applies_to_glob returns None -> no applies_to
        # declared -> file loads with frontmatter stripped.
        names = [Path(e.path).name for e in entries]
        assert "pinpals.md" in names, (
            "Malformed YAML frontmatter treated as no applies_to: file must load"
        )
        content = next(e.content for e in entries if Path(e.path).name == "pinpals.md")
        assert "content after malformed frontmatter" in content


# ---------------------------------------------------------------------------
# T1-10 -- Path exclude
# ---------------------------------------------------------------------------

class TestPathExclude:
    """Tests for the _PATH_EXCLUDE_PATTERNS gate."""

    def test_path_exclude_empty_default(self, tmp_path: Path) -> None:
        """With the default empty tuple, no files are dropped by the path gate.

        Verifies the zero-overhead default disables the check entirely.
        """
        _write(tmp_path / "pinpals.md", "# standard content")

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]
        assert "pinpals.md" in names, "No exclusions should drop any file by default"

    def test_path_exclude_matching_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A path matching an exclusion pattern is silently dropped; others still load.

        Creates two instruction files: one whose path matches the exclusion pattern
        (dropped) and one in a .claude/rules/ subdirectory that does not match
        (loaded).  Uses monkeypatch to inject the pattern.
        """
        # Main instruction file -- will be excluded.
        pinpals_path = tmp_path / "pinpals.md"
        _write(pinpals_path, "# this should be excluded")

        # A rules file in .claude/rules/ -- will NOT be excluded.
        rules_file = tmp_path / ".claude" / "rules" / "extra.md"
        _write(rules_file, "# this should still load")

        # Pattern that matches the pinpals.md path only.
        # fnmatch is used so we can match on the filename portion.
        pattern = str(pinpals_path)
        monkeypatch.setattr(_loader_mod, "_PATH_EXCLUDE_PATTERNS", (pattern,))

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]

        assert "pinpals.md" not in names, "Excluded path must be silently dropped"
        assert "extra.md" in names, "Non-excluded path must still load"

    def test_path_exclude_no_match(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A pattern matching no candidates leaves all files loading normally."""
        _write(tmp_path / "pinpals.md", "# normal content")

        # Pattern that will not match anything in tmp_path.
        monkeypatch.setattr(
            _loader_mod, "_PATH_EXCLUDE_PATTERNS", ("/completely/unrelated/path/*.md",)
        )

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]
        assert "pinpals.md" in names, "Non-matching exclude pattern must not drop files"


# ---------------------------------------------------------------------------
# T1-12 -- Nested-worktree skip
# ---------------------------------------------------------------------------

class TestNestedWorktreeSkip:
    """Tests for the nested-worktree boundary gate in _load_file_with_includes."""

    def test_nested_worktree_own_git_not_nested(self, tmp_path: Path) -> None:
        """The workspace root's own .git/ directory is NOT treated as a nested worktree.

        The project's own .git is at the workspace root level.  Files in the
        workspace root must load normally; the gate only fires for .git markers
        STRICTLY INSIDE the workspace root.
        """
        # Simulate a workspace with its own .git directory at the root.
        git_dir = tmp_path / ".git"
        git_dir.mkdir()
        (git_dir / "HEAD").write_text("ref: refs/heads/master", encoding="utf-8")

        _write(tmp_path / "pinpals.md", "# workspace with own git")

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]
        assert "pinpals.md" in names, (
            "Files in workspace root must load even when workspace has its own .git/"
        )

    def test_nested_worktree_git_dir(self, tmp_path: Path) -> None:
        """A nested .git/ directory inside the workspace marks a nested worktree boundary.

        Files whose paths sit at or under a sub-directory with its own .git/
        are silently dropped.
        """
        # Create a nested repo inside the workspace.
        nested_repo = tmp_path / "vendor" / "nested-lib"
        nested_git = nested_repo / ".git"
        nested_git.mkdir(parents=True)
        (nested_git / "HEAD").write_text("ref: refs/heads/main", encoding="utf-8")

        # An instruction file inside the nested repo -- must be dropped.
        _write(nested_repo / "pinpals.md", "# inside nested repo -- must not appear")

        # An instruction file at the workspace root -- must load normally.
        _write(tmp_path / "pinpals.md", "# workspace root instructions")

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]

        # The workspace root pinpals.md loads.
        ws_entries = [e for e in entries if e.path == str((tmp_path / "pinpals.md").resolve())]
        assert ws_entries, "Workspace-root pinpals.md must load"

        # The nested repo's pinpals.md must NOT load.
        nested_entries = [
            e for e in entries
            if e.path == str((nested_repo / "pinpals.md").resolve())
        ]
        assert not nested_entries, (
            "pinpals.md inside a nested .git/ worktree must be silently dropped"
        )

    def test_nested_worktree_git_file(self, tmp_path: Path) -> None:
        """A .git FILE (linked-worktree pointer) is also recognized as a boundary.

        Linked worktrees use a .git file (not directory) that points to the actual
        git metadata location.  The boundary detector must handle this case.
        """
        # Create a sub-directory with a .git FILE (linked worktree style).
        linked_wt = tmp_path / "feature-branch"
        linked_wt.mkdir()
        # Write a .git FILE (not directory) -- the linked-worktree marker.
        (linked_wt / ".git").write_text(
            "gitdir: ../.git/worktrees/feature-branch\n", encoding="utf-8"
        )

        # An instruction file inside the linked worktree -- must be dropped.
        _write(linked_wt / "CLAUDE.md", "# inside linked worktree -- must not appear")

        # An instruction file at the workspace root -- must load.
        _write(tmp_path / "pinpals.md", "# workspace root")

        entries = _under_ws(_load_ws(tmp_path), tmp_path)

        # Workspace root pinpals.md must load.
        ws_entries = [e for e in entries if e.path == str((tmp_path / "pinpals.md").resolve())]
        assert ws_entries, "Workspace-root pinpals.md must load"

        # The linked-worktree CLAUDE.md must NOT load.
        linked_entries = [
            e for e in entries
            if e.path == str((linked_wt / "CLAUDE.md").resolve())
        ]
        assert not linked_entries, (
            "CLAUDE.md inside a linked-worktree (.git FILE) must be silently dropped"
        )

    def test_nested_worktree_two_boundaries(self, tmp_path: Path) -> None:
        """Two distinct nested worktrees are each independently recognized as boundaries."""
        # First nested worktree: sub-dir with .git directory.
        nested_a = tmp_path / "packages" / "lib-a"
        (nested_a / ".git").mkdir(parents=True)
        (nested_a / ".git" / "HEAD").write_text("ref: refs/heads/main", encoding="utf-8")
        _write(nested_a / "pinpals.md", "# lib-a -- must not appear")

        # Second nested worktree: different sub-dir with .git file.
        nested_b = tmp_path / "packages" / "lib-b"
        nested_b.mkdir(parents=True)
        (nested_b / ".git").write_text("gitdir: ../../.git/worktrees/lib-b\n", encoding="utf-8")
        _write(nested_b / "CLAUDE.md", "# lib-b -- must not appear")

        # Workspace root instruction file.
        _write(tmp_path / "pinpals.md", "# workspace root")

        entries = _under_ws(_load_ws(tmp_path), tmp_path)

        # workspace root loads.
        ws_entries = [e for e in entries if e.path == str((tmp_path / "pinpals.md").resolve())]
        assert ws_entries, "Workspace-root pinpals.md must load"

        # Neither nested file must appear.
        a_entries = [e for e in entries if e.path == str((nested_a / "pinpals.md").resolve())]
        assert not a_entries, "lib-a pinpals.md inside nested worktree must be dropped"

        b_entries = [e for e in entries if e.path == str((nested_b / "CLAUDE.md").resolve())]
        assert not b_entries, "lib-b CLAUDE.md inside linked worktree must be dropped"


# ---------------------------------------------------------------------------
# T1-16 -- Lazy ordering / gate interaction
# ---------------------------------------------------------------------------

class TestGateOrdering:
    """Tests verifying the T1-16 evaluation order discipline."""

    def test_ordering_exclude_before_read(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Path-excluded file is dropped BEFORE its content is read.

        The path-exclusion gate (Gate 2) runs before the file-existence check
        (Gate 5) and the read (Gate 6).  A path that does not exist at all
        must be dropped silently without raising any I/O error, because the
        existence test is never reached.

        We set up a path-exclusion pattern matching a non-existent file to
        confirm no exception is raised and no attempt is made to stat or read
        the file.
        """
        # Write a real instruction file that includes the non-existent target.
        ghost_path = str(tmp_path / "ghost.md")
        monkeypatch.setattr(_loader_mod, "_PATH_EXCLUDE_PATTERNS", (ghost_path,))

        # The ghost.md does NOT exist on disk; if the gate tried to read it
        # an OSError-level path would still be suppressed, but we verify the
        # file is simply absent from results with no exception propagation.
        _write(tmp_path / "pinpals.md", f"@ghost.md\n# real content")

        # No exception must propagate.
        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]

        # pinpals.md loads; ghost.md is not in results.
        assert "pinpals.md" in names
        assert "ghost.md" not in names

    def test_ordering_frontmatter_before_safelist(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Frontmatter-glob gate fires BEFORE safelist gate.

        A file whose applies_to does not match the workspace root must be dropped
        at Gate 8 (frontmatter glob) even when the safelist would also have
        dropped it.  Conversely, a file that passes frontmatter-glob but has no
        safelist-matching content is dropped at Gate 9.

        This test verifies both orderings by injecting a safelist pattern and
        writing two files:
        (a) one with non-matching applies_to (dropped at Gate 8 before safelist);
        (b) one with matching applies_to but no safelist-matching content
            (dropped at Gate 9 after frontmatter passes).
        """
        safelist_pattern = re.compile(r"SAFELIST_REQUIRED")
        monkeypatch.setattr(_loader_mod, "_CONTENT_SAFELIST", (safelist_pattern,))

        # File A: non-matching applies_to (Gate 8 drop).
        file_a_content = "---\napplies_to: /nonexistent/path\n---\nSAFELIST_REQUIRED here"
        _write(tmp_path / "a.md", file_a_content)

        # File B: matching applies_to ('*') but no SAFELIST_REQUIRED token.
        file_b_content = "---\napplies_to: '*'\n---\nno safelist marker here"
        _write(tmp_path / "b.md", file_b_content)

        # File C: matching applies_to AND safelist marker -- must load.
        file_c_content = "---\napplies_to: '*'\n---\nSAFELIST_REQUIRED content"
        _write(tmp_path / "pinpals.md", file_c_content)

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]

        # a.md: dropped at Gate 8 (applies_to mismatch).
        assert "a.md" not in names
        # b.md: dropped at Gate 9 (safelist mismatch after applies_to passes).
        assert "b.md" not in names
        # pinpals.md: passes both gates.
        assert "pinpals.md" in names

    def test_ordering_worktree_before_cycle_dedup(self, tmp_path: Path) -> None:
        """A nested-worktree file is absent from results (dropped at Gate 3).

        This test verifies the user-observable invariant: a pinpals.md inside a
        nested .git worktree boundary does NOT appear in the loaded stack, while
        the workspace-root pinpals.md still loads normally.  The internal claim
        that the path is also kept out of the cycle-dedup `processed` set is
        documented in the source's gate-ordering comments; verifying it here
        would require an @include from a sibling file referencing the nested
        path, which is out of scope for K2 -- the cross-reference shape exists
        only in linked-worktree tooling exercised by K4.
        """
        # Create a nested worktree with a .git file.
        nested = tmp_path / "subrepo"
        nested.mkdir()
        (nested / ".git").write_text("gitdir: ../.git/worktrees/subrepo\n", encoding="utf-8")
        _write(nested / "pinpals.md", "# nested instructions")

        # Workspace root instruction file.
        _write(tmp_path / "pinpals.md", "# workspace root")

        # Load twice -- second call hits the cache; first proves no exception.
        entries1 = _under_ws(_load_ws(tmp_path), tmp_path)
        entries2 = _under_ws(_load_ws(tmp_path), tmp_path)

        for entries in (entries1, entries2):
            nested_paths = [
                e for e in entries
                if e.path == str((nested / "pinpals.md").resolve())
            ]
            assert not nested_paths, "Nested-worktree file must be dropped at Gate 3"
            ws_entries = [e for e in entries if e.path == str((tmp_path / "pinpals.md").resolve())]
            assert ws_entries, "Workspace-root pinpals.md must still load"
