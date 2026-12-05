"""Regression tripwire: the pointed-path DOT-STRIP defect (re-smoke observation 3,
2026-07-24).

`_STRIP_CHARS = ".,;:!?()[]{}"` included the dot and was applied to BOTH ends of
every bare token, so a LEADING relative dot was eaten before the shape check and
before `_canon`. A workspace-relative token became root-anchored: the ordinary
sentence "check ../ for the config" minted the pointed path `C:\\`, and
`seed_pointed_grants` turns every pointed path into a SESSION-scope grant. One
sentence therefore authorized out-of-root writes across the whole drive.

This is NOT fail-safe -- it widens the jail rather than narrowing it -- so every
assertion below checks the CANONICAL STRING produced. An extraction-COUNT
assertion passes under the very bug these tests exist to catch.

Three independent guards are asserted, one per test group, so each is
mutation-provable on its own:
  (a) split strip   -- a leading dot survives; a trailing sentence period does not
  (b) root drop     -- a canonical result that IS a filesystem root is discarded
  (c) no-named-target -- a pure-traversal token names no target and is discarded
"""
import tempfile
from pathlib import Path

import pytest

from server.engine_rebuild.confinement.reach import pointed_paths


@pytest.fixture()
def wd():
    """A workspace dir that definitely has a parent (so `../` is meaningful)."""
    return str(Path(tempfile.mkdtemp()).resolve())


# --- guard (c): a bare traversal token names NO target -> no pointed path ----

@pytest.mark.parametrize("text", [
    "check ./ for the config",
    "check ../ for the config",
    "look at ..\\ here",
    "see ../../ for it",
])
def test_bare_traversal_token_yields_no_pointed_path(wd, text):
    """A direction is not a target. Pre-fix, each of these minted the FILESYSTEM
    ROOT; a naive fix instead mints the workspace PARENT. Both are out-of-root
    session grants won from one ordinary sentence -- the module's stated
    asymmetry (ambiguity resolves to NOT-pointed) forbids both."""
    assert pointed_paths(text, wd) == frozenset()


# --- guard (b): an explicit filesystem root is never a pointed target -------

def test_bare_drive_root_token_is_dropped(wd):
    """`C:\\` is drive-prefixed, so it clears the shape check and canonicalizes
    to itself. A root grant covers every path on the volume, so the root drop
    discards it. This is the assertion the root-drop guard owns."""
    assert pointed_paths("check C:\\ for the config", wd) == frozenset()


def test_posix_root_token_is_dropped(wd):
    assert pointed_paths("check / for the config", wd) == frozenset()


# --- guard (a): the split strip -- leading dot survives, trailing period does not

def test_relative_parent_token_resolves_against_workspace_parent(wd):
    """THE core assertion. Pre-fix this produced the drive root (`C:\\file.txt`
    on Windows) because the leading `..` was stripped away. It must resolve
    against the workspace's PARENT."""
    expected = str(Path(wd).parent / "file.txt")
    assert pointed_paths("look at ../file.txt", wd) == frozenset({expected})


def test_relative_dot_slash_token_resolves_inside_workspace(wd):
    """`./build.sh` is workspace-relative, not root-relative. Pre-fix it became
    `C:\\build.sh`, which never matched the real file -- the harmless-looking
    manifestation the re-smoke actually hit."""
    expected = str(Path(wd) / "build.sh")
    assert pointed_paths("read ./build.sh please", wd) == frozenset({expected})


def test_trailing_sentence_period_is_still_stripped(wd):
    """The trailing period is the real thing the character set was written for;
    removing it must keep working."""
    expected = str(Path(wd).parent / "notes.txt")
    assert pointed_paths("see ../notes.txt.", wd) == frozenset({expected})


@pytest.mark.parametrize("closer,text_fmt", [
    (")", "see (../notes.txt)"),
    ("]", "see [../notes.txt]"),
    ("}", "see {../notes.txt}"),
])
def test_bracketed_relative_token_strips_both_brackets(wd, closer, text_fmt):
    """Brackets strip from the leading side and the trailing side alike -- only
    the DOT was ever wrong to strip from the front."""
    expected = str(Path(wd).parent / "notes.txt")
    assert pointed_paths(text_fmt, wd) == frozenset({expected})


# --- unchanged surfaces: quoted + @-mention forms never had the defect ------

def test_quoted_relative_form_unchanged(wd):
    """Quoted spans skip the strip entirely, so they were always correct. Assert
    the exact string so a regression here cannot hide."""
    expected = str(Path(wd).parent / "notes.txt")
    assert pointed_paths('open "../notes.txt" now', wd) == frozenset({expected})


def test_at_mention_relative_form_unchanged(wd):
    """@-mentions skip the strip too."""
    expected = str(Path(wd).parent / "notes.txt")
    assert pointed_paths("@../notes.txt check this", wd) == frozenset({expected})


# --- the ordinary case must keep working -----------------------------------

def test_plain_in_workspace_bare_token_still_works(wd):
    expected = str(Path(wd) / "src" / "main.py")
    assert pointed_paths("edit src/main.py for me", wd) == frozenset({expected})


def test_absolute_bare_token_still_works(wd):
    """A fully-qualified out-of-root token remains pointed -- the fix narrows
    only tokens that name no target, never real ones."""
    other = str(Path(tempfile.mkdtemp()).resolve() / "report.txt")
    assert pointed_paths(f"check {other} please", wd) == frozenset({other})
