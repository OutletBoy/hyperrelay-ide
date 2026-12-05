"""
Tests for workspace_md_loader -- K1 safety axis (depth cap, content safelist,
HTML comment strip).

Coverage targets
----------------
T1-6  Depth cap (4 tests):
  1. test_depth_cap_over_limit        -- chain exceeding _MAX_INCLUDE_DEPTH; over-depth
                                         files are silently dropped, no exception raised.
  2. test_depth_cap_at_boundary       -- chain of exactly _MAX_INCLUDE_DEPTH levels deep;
                                         all levels load (cap fires strictly at >max, not at ==max).
  3. test_depth_cap_with_cycle        -- depth cap coexists with cycle detection; both guards
                                         operate independently and neither double-counts.
  4. test_depth_cap_direct_load_unaffected -- a direct (depth-0) call still loads normally;
                                              confirms the default parameter value of 0 is correct.

T1-7  Content safelist (3 tests):
  5. test_safelist_empty_default      -- _CONTENT_SAFELIST == () by default; every readable
                                         file passes (no behavior change from baseline).
  6. test_safelist_matching_content_loaded -- monkeypatched non-empty safelist; file whose
                                              content matches a pattern is loaded.
  7. test_safelist_non_matching_dropped -- monkeypatched non-empty safelist; file whose
                                           content matches NO pattern is silently dropped.

T1-8  HTML comment strip (6 tests):
  8. test_html_comment_single_line    -- <!-- foo --> is removed from loaded content.
  9. test_html_comment_multiline      -- <!-- foo\nbar --> (multi-line) is removed.
 10. test_html_comment_multiple       -- two separate comment blocks both removed.
 11. test_html_comment_non_nesting    -- HTML non-nesting rule: first --> closes the block;
                                         "still-outside -->" remains in the output.
 12. test_html_comment_wraps_include  -- @include directive inside <!-- ... --> is NOT
                                         resolved (comment stripped before extraction).
 13. test_html_comment_inside_fence   -- comment inside a fenced code block is also
                                         stripped (deliberate design decision: token
                                         efficiency over fence-boundary exception).

Isolation note
--------------
All tests use the _under_ws filter + tmp_path + DI overrides (user_home_override,
managed_etc_override) following the same pattern established in
test_workspace_md_loader_dual_scan.py and test_workspace_md_loader_auto_create.py.

T1-7 safelist tests monkeypatch the module-level _CONTENT_SAFELIST constant because
it is the sole configuration surface for the safelist gate.  Monkeypatching is the
correct mechanism for injecting test patterns into a module-level constant; passing
patterns as a per-call parameter is out of K1 scope.
"""

from __future__ import annotations

import re
import pytest
from pathlib import Path

import server.engine_rebuild.workspace_md_loader as _loader_mod
from server.engine_rebuild.workspace_md_loader import (
    MemoryEntry,
    invalidate_cache,
    load_workspace_md,
    _MAX_INCLUDE_DEPTH,
)


# ---------------------------------------------------------------------------
# Helpers (mirror pattern from K0a/K0b test files)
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
# T1-6 -- Depth cap
# ---------------------------------------------------------------------------

class TestDepthCap:
    """Tests for the _MAX_INCLUDE_DEPTH numerical limit on @include chains."""

    def test_depth_cap_over_limit(self, tmp_path: Path) -> None:
        """A chain longer than _MAX_INCLUDE_DEPTH truncates silently without error.

        Layout: pinpals.md -> depth_1.md -> depth_2.md -> ... -> depth_N.md
        where N = _MAX_INCLUDE_DEPTH + 2.  Files at positions <= _MAX_INCLUDE_DEPTH
        should load; the file at depth _MAX_INCLUDE_DEPTH + 1 should be silently
        dropped (not raise, not appear in results).
        """
        chain_length = _MAX_INCLUDE_DEPTH + 2  # one more than the cap allows

        # Build the chain from deepest to shallowest so each file includes the next.
        # depth_{i}.md includes depth_{i+1}.md
        prev_name: str | None = None
        for level in range(chain_length, 0, -1):
            filename = f"depth_{level}.md"
            if prev_name is None:
                # Deepest file -- no further include.
                content = f"# depth {level} terminus"
            else:
                content = f"@{prev_name}\n# depth {level}"
            _write(tmp_path / filename, content)
            prev_name = filename

        # pinpals.md includes depth_1.md (the shallowest link in the chain).
        _write(tmp_path / "pinpals.md", f"@depth_1.md\n# root")

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        loaded_names = {Path(e.path).name for e in entries}

        # Root file must load.
        assert "pinpals.md" in loaded_names

        # depth_1.md through depth_{_MAX_INCLUDE_DEPTH}.md should all load
        # (they are within the cap).
        for level in range(1, _MAX_INCLUDE_DEPTH + 1):
            assert f"depth_{level}.md" in loaded_names, (
                f"depth_{level}.md should load (within depth cap)"
            )

        # depth_{_MAX_INCLUDE_DEPTH + 1}.md is one past the cap and must be dropped.
        over_limit_name = f"depth_{_MAX_INCLUDE_DEPTH + 1}.md"
        assert over_limit_name not in loaded_names, (
            f"{over_limit_name} should be silently dropped (exceeds depth cap)"
        )

    def test_depth_cap_at_boundary(self, tmp_path: Path) -> None:
        """A chain of exactly _MAX_INCLUDE_DEPTH levels deep loads completely.

        The cap fires at depth > _MAX_INCLUDE_DEPTH (strictly greater), so a chain
        of exactly _MAX_INCLUDE_DEPTH levels must all load without truncation.

        Chain: pinpals.md -> d1.md -> d2.md -> ... -> d{_MAX_INCLUDE_DEPTH}.md
        pinpals.md is the caller at depth 0; d1 is called at depth 1; d{MAX} is
        called at depth _MAX_INCLUDE_DEPTH -- the boundary value, which is still
        allowed.
        """
        cap = _MAX_INCLUDE_DEPTH
        # Build chain; deepest file first (no further include).
        prev_name: str | None = None
        for level in range(cap, 0, -1):
            filename = f"d{level}.md"
            content = (
                f"@{prev_name}\n# level {level}" if prev_name else f"# level {level} terminus"
            )
            _write(tmp_path / filename, content)
            prev_name = filename

        _write(tmp_path / "pinpals.md", f"@d1.md\n# root")

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        loaded_names = {Path(e.path).name for e in entries}

        assert "pinpals.md" in loaded_names
        for level in range(1, cap + 1):
            assert f"d{level}.md" in loaded_names, (
                f"d{level}.md should load at boundary (depth == cap is still allowed)"
            )

    def test_depth_cap_with_cycle(self, tmp_path: Path) -> None:
        """Depth cap and cycle detection operate independently.

        A chain that forms a cycle (A -> B -> A) exercises the cycle-dedup set.
        Neither guard should interfere with the other: the first visit to A adds it
        to the processed set; the recursive call to A from B returns early via the
        cycle check (not the depth check).  This test confirms that both guards
        coexist without counting incorrectly or raising.
        """
        _write(tmp_path / "b.md", "@pinpals.md\n# b content")
        _write(tmp_path / "pinpals.md", "@b.md\n# pinpals content")

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        loaded_names = [Path(e.path).name for e in entries]

        # Both files load exactly once despite the cycle.
        assert loaded_names.count("pinpals.md") == 1
        assert loaded_names.count("b.md") == 1

    def test_depth_cap_direct_load_unaffected(self, tmp_path: Path) -> None:
        """A directly loaded file (not via @include) is never affected by the depth cap.

        Direct files enter _load_file_with_includes at depth=0 (the default).
        This test confirms the default parameter is 0 and files load normally when
        no @include chain is involved.
        """
        _write(tmp_path / "pinpals.md", "# direct load content")

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]
        assert "pinpals.md" in names
        pinpals_entry = next(e for e in entries if Path(e.path).name == "pinpals.md")
        assert "direct load content" in pinpals_entry.content


# ---------------------------------------------------------------------------
# T1-7 -- Content safelist
# ---------------------------------------------------------------------------

class TestContentSafelist:
    """Tests for the _CONTENT_SAFELIST allowlist gate on file content."""

    def test_safelist_empty_default(self, tmp_path: Path) -> None:
        """With the default empty safelist, every readable file loads unchanged.

        Verifies that the empty-tuple default disables the gate entirely: no
        file is dropped and content is unmodified by the safelist check.
        """
        _write(tmp_path / "pinpals.md", "# arbitrary content that matches nothing")

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]
        assert "pinpals.md" in names

    def test_safelist_matching_content_loaded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A file whose content matches a safelist pattern is loaded normally.

        Monkeypatches _CONTENT_SAFELIST on the module to inject a test pattern.
        This is the correct mechanism because _CONTENT_SAFELIST is a module-level
        constant; per-call injection is outside K1 scope.
        """
        pattern = re.compile(r"ALLOWED_MARKER")
        monkeypatch.setattr(_loader_mod, "_CONTENT_SAFELIST", (pattern,))

        _write(tmp_path / "pinpals.md", "# project rules\nALLOWED_MARKER\nmore content")

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]
        assert "pinpals.md" in names, "File matching a safelist pattern must be loaded"

    def test_safelist_non_matching_dropped(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A file whose content matches NO safelist pattern is silently dropped.

        With an active safelist that requires a specific marker, a file lacking
        that marker must be absent from the result without raising any exception.
        """
        pattern = re.compile(r"ALLOWED_MARKER")
        monkeypatch.setattr(_loader_mod, "_CONTENT_SAFELIST", (pattern,))

        _write(tmp_path / "pinpals.md", "# project rules without any marker here")

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = [Path(e.path).name for e in entries]
        assert "pinpals.md" not in names, (
            "File matching no safelist pattern must be silently dropped"
        )


# ---------------------------------------------------------------------------
# T1-8 -- HTML comment strip
# ---------------------------------------------------------------------------

class TestHtmlCommentStrip:
    """Tests for stripping <!-- ... --> HTML comment blocks during file ingestion."""

    def test_html_comment_single_line(self, tmp_path: Path) -> None:
        """A single-line HTML comment is removed from loaded content."""
        _write(tmp_path / "pinpals.md", "before <!-- foo --> after")

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        assert entries
        content = next(e.content for e in entries if Path(e.path).name == "pinpals.md")
        assert "<!-- foo -->" not in content
        assert "foo" not in content
        assert "before" in content
        assert "after" in content

    def test_html_comment_multiline(self, tmp_path: Path) -> None:
        """A multi-line HTML comment spanning several lines is fully removed."""
        raw = "line one\n<!-- this is\na multi-line\ncomment -->\nline two"
        _write(tmp_path / "pinpals.md", raw)

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        assert entries
        content = next(e.content for e in entries if Path(e.path).name == "pinpals.md")
        assert "multi-line" not in content
        assert "line one" in content
        assert "line two" in content

    def test_html_comment_multiple(self, tmp_path: Path) -> None:
        """Multiple separate comment blocks are all removed in a single pass."""
        raw = "start <!-- a --> middle <!-- b --> end"
        _write(tmp_path / "pinpals.md", raw)

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        assert entries
        content = next(e.content for e in entries if Path(e.path).name == "pinpals.md")
        assert "<!-- a -->" not in content
        assert "<!-- b -->" not in content
        assert " a " not in content
        assert " b " not in content
        assert "start" in content
        assert "end" in content

    def test_html_comment_non_nesting(self, tmp_path: Path) -> None:
        """HTML non-nesting rule: the first --> closes the comment block.

        Given: "<!-- outer <!-- inner --> still-outside -->"
        HTML semantics close the comment at the first -->: the text
        "still-outside -->" is NOT inside the comment and must remain in the
        output.  This matches the standard HTML spec behavior where comments
        do not nest.
        """
        raw = "before <!-- outer <!-- inner --> still-outside --> end"
        _write(tmp_path / "pinpals.md", raw)

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        assert entries
        content = next(e.content for e in entries if Path(e.path).name == "pinpals.md")
        # The comment block is: "<!-- outer <!-- inner -->" (closed at first -->)
        assert "outer" not in content
        assert "inner" not in content
        # "still-outside -->" is outside the comment and must remain.
        assert "still-outside" in content
        assert "before" in content
        assert "end" in content

    def test_html_comment_wraps_include(self, tmp_path: Path) -> None:
        """An @include directive inside <!-- ... --> is NOT resolved.

        Because comments are stripped BEFORE @include extraction, a directive
        wrapped in a comment block is removed along with the comment and never
        reaches the extraction logic.  The referenced file must NOT be loaded.
        """
        _write(tmp_path / "should_not_load.md", "# must not appear")
        raw = "# main content\n<!-- @should_not_load.md -->\n# more content"
        _write(tmp_path / "pinpals.md", raw)

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        names = {Path(e.path).name for e in entries}
        assert "should_not_load.md" not in names, (
            "@include inside HTML comment must not trigger a file load"
        )
        assert "pinpals.md" in names

    def test_html_comment_inside_fence(self, tmp_path: Path) -> None:
        """HTML comment inside a fenced code block is stripped (design decision).

        HyperRelay strips HTML comments regardless of whether they appear inside
        fenced code blocks.  The loader's comment-stripping pass runs before
        @include extraction; fenced-block awareness is not applied at the stripping
        stage.  This is a deliberate choice: comments inside code blocks carry no
        semantic value for the LLM and their token cost is identical to those
        outside code blocks.  The design decision is documented in the guide's
        Design Decisions section.
        """
        raw = "# instructions\n```\ncode line\n<!-- inside fence -->\nmore code\n```\nend"
        _write(tmp_path / "pinpals.md", raw)

        entries = _under_ws(_load_ws(tmp_path), tmp_path)
        assert entries
        content = next(e.content for e in entries if Path(e.path).name == "pinpals.md")
        # Comment stripped even though it was inside a fenced block.
        assert "<!-- inside fence -->" not in content
        assert "inside fence" not in content
        # Non-comment code content must remain.
        assert "code line" in content
        assert "more code" in content
        assert "end" in content
