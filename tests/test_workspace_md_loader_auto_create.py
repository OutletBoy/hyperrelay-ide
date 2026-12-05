"""
Tests for workspace_md_loader -- auto-creation of pinpals.md on fresh projects.

Coverage targets
----------------
1. test_creates_pinpals_when_neither_present
   Fresh tmp_path with no instruction files; ensure_workspace_md_exists writes
   pinpals.md and returns its resolved path.

2. test_noop_when_pinpals_already_exists
   pinpals.md already written; ensure_workspace_md_exists returns None and
   does not overwrite the existing content.

3. test_noop_when_only_claude_md_exists
   Only CLAUDE.md present; ensure_workspace_md_exists returns None and does
   NOT create pinpals.md.  Backward-compat: existing CLAUDE.md projects are
   untouched.

4. test_noop_when_both_present
   Both files exist; ensure_workspace_md_exists returns None; both files
   remain unchanged.

5. test_template_function_returns_locked_string
   generate_pinpals_template() returns the exact locked template string --
   verified against a fixture constant.  Confirms H1 + 3 H2 sections present.

6. test_template_is_loadable_by_workspace_md_loader
   Auto-create + immediate load_workspace_md call: the returned MemoryEntry
   stack contains the new pinpals.md; its content matches generate_pinpals_template()
   (round-trip integrity).
"""

from __future__ import annotations

import pytest
from pathlib import Path

from server.engine_rebuild.workspace_md_loader import (
    MemoryEntry,
    ensure_workspace_md_exists,
    generate_pinpals_template,
    invalidate_cache,
    load_workspace_md,
)


# ---------------------------------------------------------------------------
# Fixture constant -- the locked template string
# ---------------------------------------------------------------------------

_LOCKED_TEMPLATE = """\
# pinpals.md -- HyperRelay Project Instructions

This file is HyperRelay's project-instruction file for this directory.
When you start a conversation in this project, the HyperRelay assistant reads
this file and carries its contents as durable context throughout the session.
Whatever you write here becomes part of the assistant's working knowledge
for every chat in this codebase.

## What to put here

Some examples of what developers typically write:

- Naming and style conventions specific to this project (for instance,
  "all async handlers return typed Result objects, never bare exceptions").
- Directories or files the assistant should leave alone ("do not touch
  `legacy/payments/` -- it is frozen pending audit").
- The project's purpose or scope in plain terms ("this repo is the
  data-ingest pipeline only; the frontend lives in a separate repo").
- Domain vocabulary the assistant needs for accurate answers (for example,
  a short glossary of internal terms, service names, or data-model names
  that are not self-explanatory).

Keep entries specific. A well-scoped note about this codebase is more
useful than general programming guidance the assistant already carries.

## Coming from CLAUDE.md

If a `CLAUDE.md` file exists in this same directory, the assistant will
read it automatically as a fallback so you do not need to migrate your
existing instructions. When both files are present, `pinpals.md` (this
file) takes priority. You can migrate at your own pace or leave
`CLAUDE.md` in place indefinitely.

## This file is optional

The assistant works without this file. You can leave the body empty,
fill it gradually as you find yourself explaining the same context
repeatedly, or delete the file entirely if this project needs no
persistent context. There is no required format.
"""


# ---------------------------------------------------------------------------
# Helpers (copied from test_workspace_md_loader_dual_scan.py pattern)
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
# 1. Creates pinpals.md when neither file is present
# ---------------------------------------------------------------------------

def test_creates_pinpals_when_neither_present(tmp_path: Path) -> None:
    """When neither pinpals.md nor CLAUDE.md exists, the function creates pinpals.md."""
    invalidate_cache()
    result = ensure_workspace_md_exists(str(tmp_path))

    assert result is not None, "Expected a Path return when auto-creating"
    assert result.exists(), "Created pinpals.md must exist on disk"
    assert result.name == "pinpals.md"
    # Content must match the locked template exactly.
    written_content = result.read_text(encoding="utf-8")
    assert written_content == generate_pinpals_template()


# ---------------------------------------------------------------------------
# 2. No-op when pinpals.md already exists
# ---------------------------------------------------------------------------

def test_noop_when_pinpals_already_exists(tmp_path: Path) -> None:
    """When pinpals.md is already present, the function returns None and leaves it alone."""
    original_content = "# existing user content"
    _write(tmp_path / "pinpals.md", original_content)
    invalidate_cache()

    result = ensure_workspace_md_exists(str(tmp_path))

    assert result is None, "Expected None when pinpals.md already exists"
    # File must be unchanged.
    assert (tmp_path / "pinpals.md").read_text(encoding="utf-8") == original_content


# ---------------------------------------------------------------------------
# 3. No-op when only CLAUDE.md exists (backward-compat preservation)
# ---------------------------------------------------------------------------

def test_noop_when_only_claude_md_exists(tmp_path: Path) -> None:
    """When only CLAUDE.md is present, auto-create is skipped (backward-compat gate)."""
    original_claude_content = "# existing CLAUDE.md content"
    _write(tmp_path / "CLAUDE.md", original_claude_content)
    invalidate_cache()

    result = ensure_workspace_md_exists(str(tmp_path))

    assert result is None, "Expected None when CLAUDE.md already exists"
    # pinpals.md must NOT have been created.
    assert not (tmp_path / "pinpals.md").exists(), "pinpals.md must not be created when CLAUDE.md exists"
    # CLAUDE.md must remain unchanged.
    assert (tmp_path / "CLAUDE.md").read_text(encoding="utf-8") == original_claude_content


# ---------------------------------------------------------------------------
# 4. No-op when both files are present
# ---------------------------------------------------------------------------

def test_noop_when_both_present(tmp_path: Path) -> None:
    """When both pinpals.md and CLAUDE.md exist, function is a no-op for both files."""
    pinpals_content = "# pinpals original"
    claude_content = "# CLAUDE original"
    _write(tmp_path / "pinpals.md", pinpals_content)
    _write(tmp_path / "CLAUDE.md", claude_content)
    invalidate_cache()

    result = ensure_workspace_md_exists(str(tmp_path))

    assert result is None, "Expected None when both files are present"
    assert (tmp_path / "pinpals.md").read_text(encoding="utf-8") == pinpals_content
    assert (tmp_path / "CLAUDE.md").read_text(encoding="utf-8") == claude_content


# ---------------------------------------------------------------------------
# 5. Template function returns the locked string
# ---------------------------------------------------------------------------

def test_template_function_returns_locked_string() -> None:
    """generate_pinpals_template() must return the exact locked template string."""
    result = generate_pinpals_template()

    # Byte-for-byte match against the fixture constant.
    assert result == _LOCKED_TEMPLATE, (
        "generate_pinpals_template() returned a string that does not match "
        "the locked template fixture. The function body may have been modified."
    )

    # Structural check: H1 + 3 H2 sections.
    assert result.startswith("# pinpals.md"), "Template must begin with the H1 heading"
    assert "## What to put here" in result
    assert "## Coming from CLAUDE.md" in result
    assert "## This file is optional" in result


# ---------------------------------------------------------------------------
# 6. Round-trip: auto-created file is immediately loadable by load_workspace_md
# ---------------------------------------------------------------------------

def test_template_is_loadable_by_workspace_md_loader(tmp_path: Path) -> None:
    """Auto-created pinpals.md is picked up by load_workspace_md on the same root."""
    invalidate_cache()

    # Auto-create
    created_path = ensure_workspace_md_exists(str(tmp_path))
    assert created_path is not None, "Auto-create must succeed in an empty directory"

    # Invalidate cache so load_workspace_md does a fresh scan (the file was just written).
    invalidate_cache()

    all_entries = load_workspace_md(
        str(tmp_path),
        user_home_override=str(tmp_path / "fake_home"),
        managed_etc_override=str(tmp_path / "fake_etc"),
    )

    # Filter to workspace-local entries only (isolate from ambient ancestor files).
    ws_entries = _under_ws(all_entries, tmp_path)

    assert ws_entries, "load_workspace_md must find at least one entry in the workspace"
    pinpals_entries = [e for e in ws_entries if Path(e.path).name == "pinpals.md"]
    assert pinpals_entries, "The auto-created pinpals.md must appear in the loaded entries"

    # Round-trip content integrity.
    assert pinpals_entries[0].content == generate_pinpals_template(), (
        "Content of loaded pinpals.md must match generate_pinpals_template() exactly"
    )
