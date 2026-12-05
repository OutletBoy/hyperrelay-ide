"""search_walk -- the one walker every search tool takes its files from.

Plan: docs/PLANS/ide-product/2026-11-13-searchfloor-the-search-tools-never-read-a-secret-file.md
Guides: docs/Master-Project-Guide/rebuild/backend/tools/grep-tool.md and glob-tool.md.

Why: ``grep`` and ``glob`` take a pattern, not a path, so the permission
engine's path floor (``PermissionEngine._validate_path``) never sees the files
they open. The floor is bound here to the effect instead -- every file a
search touches is judged before it is read or listed, by the floors file_read
applies, in file_read's order:

* a path inside an operating-system folder is dropped -- the engine's own
  system roots (``permission_engine._resolve_system_roots``) and its literal
  markers, never a second list;
* a credential path (``secret_paths.is_secret_path``) is dropped, judged on the
  RESOLVED path (links and junctions followed) AND on the path as spelled, so
  an innocent name linked to a key file and a key name linked to an innocent
  file are both caught;
* with read confinement on, a path whose resolved place is outside the
  resolved project folder is dropped -- "inside" is the permission engine's own
  ``inside_root`` test (``permission_engine._is_under``), never a second one;
* a path that cannot be resolved, or is gone, is dropped and counted.

Candidates are judged BEFORE any sort or read; the walk honours the turn's Stop
between files and ends after ``max_files`` candidates, and says so.
``tests/test_searchfloor.py`` holds the census that keeps every future tool
that enumerates or opens files behind this walker.
"""
from __future__ import annotations

import dataclasses
import os
import stat
from pathlib import Path
from typing import Callable, Iterable, Iterator, Optional

from server.engine_rebuild.confinement.path_spelling import plain_spelling, resolve_plain
from server.engine_rebuild.confinement.secret_paths import is_secret_path
from server.engine_rebuild.tool_base import ToolResult

__all__ = ["Hit", "MAX_FILES", "WalkResult", "display", "finish", "inside_root", "is_dir", "places",
           "pruned_files", "read_confinement_on", "skip_lines", "walk"]

#: The walk ends after this many candidates (plan S5).
MAX_FILES = 20_000


@dataclasses.dataclass(frozen=True)
class Hit:
    """One candidate: ``spelled`` as the pattern produced it (for display) and
    ``resolved``, the place that was judged -- a read opens this one."""

    spelled: Path
    resolved: Path


@dataclasses.dataclass
class WalkResult:
    """What ``walk`` returns. ``paths`` is the ONLY list a caller may open, and
    it opens ``Hit.resolved``; every other field is names or counts, for the
    end lines and for glob's marked listing."""

    paths: list = dataclasses.field(default_factory=list)            # Hit: passed every floor
    skipped_system: list = dataclasses.field(default_factory=list)   # Hit: in an OS folder
    skipped_secret: list = dataclasses.field(default_factory=list)   # Hit: named like a credential
    skipped_outside: int = 0     # outside the project with confinement on, or unresolvable
    skipped_unreadable: int = 0  # gone mid-walk, or a broken link
    capped: bool = False         # ended at max_files
    stopped: bool = False        # ended at the turn's Stop
    seen: int = 0                # candidates looked at, files and folders: the cap's count


def read_confinement_on() -> bool:
    """The user's read-confinement setting, read per call through the same seam
    the permission engine reads (``security_settings.live_settings``). A read
    that fails is treated as ON: a search is never widened by an error."""
    try:
        from server.engine_rebuild.confinement.security_settings import live_settings
        return bool(live_settings().read_confinement)
    except Exception:
        return True


def _project_root(root) -> Path:
    # Spelled exactly as PermissionEngine.__init__ spells self._root.
    try:
        return Path(root).resolve()
    except OSError:
        return Path(root)


def inside_root(resolved: Path, root) -> bool:
    """The permission engine's own ``inside_root`` expression
    (``PermissionEngine._validate_path``) over its own root spelling: one meaning
    of "inside the workspace", never two."""
    return _inside(resolved, _project_root(root))


def _inside(resolved: Path, real_root: Path) -> bool:
    from server.engine_rebuild.permission_engine import _is_under
    return resolved == real_root or _is_under(resolved, real_root)


class _Resolver:
    """``resolve_plain(candidate)``, made cheap for the common case.

    ``Path.resolve()`` opens a handle per file on Windows (about a millisecond),
    which turned a glob over a big project from instant into many seconds. A
    file whose OWN directory entry is not a link or any other reparse point
    resolves to its resolved folder plus its listed name, so each folder is
    resolved and listed once. Anything else -- a link, a junction, a reparse
    point, or a name the listing does not hold verbatim or by case (an 8.3 short
    name, a stream, a trailing-dot spelling) -- takes the full ``resolve_plain``.
    Returns ``(resolved, exists, is_file)``; raises as ``resolve_plain`` does."""

    def __init__(self) -> None:
        self._folders: dict = {}

    def __call__(self, candidate: Path):
        entry, folder = self._entry(candidate)
        if entry is not None and not _is_reparse(entry):
            joined = plain_spelling(str(folder / entry.name))
            return Path(joined), True, entry.is_file(follow_symlinks=False)
        resolved = resolve_plain(candidate)
        try:
            return resolved, resolved.exists(), resolved.is_file()
        except OSError:
            return resolved, False, False

    def _entry(self, candidate: Path):
        key = str(candidate.parent)
        if key not in self._folders:
            try:
                folder = resolve_plain(candidate.parent)
                with os.scandir(candidate.parent) as it:
                    names = {e.name: e for e in it}
                folded = {os.path.normcase(n): e for n, e in names.items()}
                self._folders[key] = (folder, names, folded)
            except Exception:
                self._folders[key] = None
        cached = self._folders[key]
        if cached is None:
            return None, None
        folder, names, folded = cached
        entry = names.get(candidate.name) or folded.get(os.path.normcase(candidate.name))
        return entry, folder


def _is_reparse(entry) -> bool:
    """A link, a junction, or (Windows) any reparse point: a place the name alone
    does not settle. Fails toward True, the full resolve."""
    try:
        if entry.is_symlink() or entry.is_junction():
            return True
        if os.name != "nt":
            return False
        attrs = entry.stat(follow_symlinks=False).st_file_attributes  # cached on Windows
    except (OSError, AttributeError):
        return True
    return bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT)


class _Floor:
    """The judgment, apart from where the candidates come from. Built once per
    walk: the project root and the engine's system roots are resolved here."""

    def __init__(self, root, confined: bool, files_only: bool) -> None:
        from server.engine_rebuild.permission_engine import _resolve_system_roots
        self.base = Path(root)
        self.real_root = _project_root(root)
        self.system_roots = _resolve_system_roots()
        self.confined = confined
        self.files_only = files_only
        self.resolve = _Resolver()

    def judge(self, candidate: Path, out: WalkResult) -> None:
        if not candidate.is_absolute():
            candidate = self.base / candidate
        try:                                # stats and listings only: nothing is read
            resolved, exists, is_file = self.resolve(candidate)
        except Exception:  # a device path, a permission error, a link loop
            out.skipped_outside += 1
            return
        hit = Hit(candidate, resolved)
        named = not (self.files_only and exists and not is_file)  # a FOLDER holds no text
        if _in_system_folder(resolved, self.system_roots):
            if named:
                out.skipped_system.append(hit)
            return
        if is_secret_path(resolved) or is_secret_path(candidate):
            if named:
                out.skipped_secret.append(hit)
            return
        if not exists:                      # gone mid-walk, or a broken link
            out.skipped_unreadable += 1
        elif self.files_only and not is_file:
            pass                            # a folder: nothing to search in it
        elif self.confined and not _inside(resolved, self.real_root):
            out.skipped_outside += 1
        else:
            out.paths.append(hit)


def _in_system_folder(resolved: Path, system_roots) -> bool:
    """file_read's operating-system floor, from the engine itself: its literal
    markers and its resolved system roots (``_validate_path``)."""
    from server.engine_rebuild.permission_engine import (
        _is_under,
        _matches_literal_system_marker,
    )
    return (_matches_literal_system_marker(str(resolved)) is not None
            or any(_is_under(resolved, r) for r in system_roots))


def walk(root, pattern: Optional[str], *, confined: bool,
         stop: Optional[Callable[[], bool]] = None,
         max_files: Optional[int] = None, files_only: bool = True,
         candidates: Optional[Iterable] = None) -> WalkResult:
    """Judge every path a search may touch.

    IN: ``root``, the project folder; ``pattern``, a glob rooted there (a bad
    one raises as ``Path.glob`` does; the tool turns it into a plain error);
    or ``candidates``, any other source of paths (a pruned walk, an index's
    file list) -- relative ones are rooted at ``root``, and ``pattern`` is then
    unused. ``confined`` is read confinement, read by the caller per call
    (``read_confinement_on``); ``stop`` is the turn's Stop; ``files_only=False``
    keeps folders (glob lists them).
    OUT: a ``WalkResult``; its fields say what each count means.
    PROMISES: every candidate passes the floors file_read applies, in its
    order -- operating-system folders, then credential names (resolved AND as
    spelled), then confinement -- and nothing is opened to judge it (stats and
    folder listings only). Open only ``result.paths[i].resolved``. A new
    candidate source plugs in through ``candidates`` and never re-decides the
    floor. The walk checks Stop between candidates and ends after ``max_files``
    (default ``MAX_FILES``) of them, saying which."""
    limit = MAX_FILES if max_files is None else max_files
    floor = _Floor(root, confined, files_only)
    source = Path(root).glob(pattern) if candidates is None else candidates
    out = WalkResult()
    for candidate in source:
        if stop is not None and stop():
            out.stopped = True
            break
        if out.seen >= limit:
            out.capped = True
            break
        out.seen += 1
        floor.judge(Path(candidate), out)
    return out


def pruned_files(root, skip_names: frozenset = frozenset(),
                 skip_paths: frozenset = frozenset()) -> Iterator[Path]:
    """Every file under *root*, folder by folder in name order, for
    ``walk(..., candidates=...)`` to judge -- a candidate source, never a floor.

    It never descends into a folder named in *skip_names*, nor into one whose
    ``os.path.normcase`` spelling is in *skip_paths*, nor into a link, a
    junction or any other reparse point (``_is_reparse``: a place the name
    alone does not settle, often outside the project). A link that is not a
    folder entry is yielded, so the floor judges where it leads. A folder that
    cannot be listed is passed over. The order is stable, so a capped walk
    watches the same files each time. Lazy: a walk that ends at Stop or at its
    cap lists no further folders."""
    stack = [Path(root)]
    while stack:
        folder = stack.pop()
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        below = []
        for entry in entries:
            try:
                is_folder = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if not is_folder:
                yield Path(entry.path)
            elif (entry.name not in skip_names and not _is_reparse(entry)
                  and os.path.normcase(entry.path) not in skip_paths):
                below.append(Path(entry.path))
        stack.extend(reversed(below))


def places(paths: Iterable, root, *, confined: bool = True) -> dict:
    """Each path judged by the same floor at this moment, one verdict per path
    (keyed by ``str(path)``): ``(verdict, resolved)`` where verdict is ``"ok"``
    (passed every floor; open ``resolved`` only), ``"protected"``, ``"system"``,
    ``"outside"`` (with confinement on, or unresolvable), ``"gone"`` (nothing
    there, or a broken link) or ``"folder"``. ``resolved`` is the place judged,
    or None when it could not be resolved. Nothing is opened. For a caller that
    must look again at paths it saw before (the shell recorder's second look,
    an undo write): a link that appeared since leads somewhere else, and the
    caller compares ``resolved`` with what it saw."""
    floor = _Floor(root, confined, True)
    verdicts: dict = {}
    for path in paths:
        out = WalkResult()
        floor.judge(Path(path), out)
        if out.paths:
            verdicts[str(path)] = ("ok", out.paths[0].resolved)
        elif out.skipped_secret:
            verdicts[str(path)] = ("protected", out.skipped_secret[0].resolved)
        elif out.skipped_system:
            verdicts[str(path)] = ("system", out.skipped_system[0].resolved)
        elif out.skipped_outside:
            verdicts[str(path)] = ("outside", None)
        else:
            try:
                resolved = resolve_plain(path)
            except Exception:  # noqa: BLE001 -- a device path, a link loop
                verdicts[str(path)] = ("outside", None)
                continue
            verdicts[str(path)] = ("gone" if out.skipped_unreadable else "folder", resolved)
    return verdicts


def is_dir(path: Path) -> bool:
    """``path.is_dir()``, False when it cannot be told (a stat opens no file)."""
    try:
        return path.is_dir()
    except OSError:
        return False


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def skip_lines(result: WalkResult, *, secret: Optional[int] = None,
               system: Optional[int] = None, outside_extra: int = 0,
               big: int = 0, unreadable: int = 0, hidden_names: int = 0,
               searched: Optional[int] = None, narrow: str = "include") -> list[str]:
    """The plain lines a search ends with. They name what was not searched and
    why -- never a setting, and never a skipped file's contents. ``secret`` and
    ``system`` default to the walk's own counts; glob, which lists those names
    marked, passes 0. ``searched`` is how many files grep actually read: the
    Stop line reports it (else the walk's count of files and folders)."""
    lines = []
    secret = len(result.skipped_secret) if secret is None else secret
    system = len(result.skipped_system) if system is None else system
    if secret:
        lines.append(_count(secret, "file was not searched: it is named like a credential "
                                    "file (open it in the editor to read it)",
                            "files were not searched: they are named like credential "
                            "files (open one in the editor to read it)"))
    if hidden_names:
        lines.append(_count(hidden_names, "name inside a credential folder was not listed",
                            "names inside credential folders were not listed"))
    if system:
        lines.append(_count(system, "file in an operating-system folder was not searched",
                            "files in operating-system folders were not searched"))
    outside = result.skipped_outside + outside_extra
    if outside:
        lines.append(_count(outside,
                            "file outside the project was not searched",
                            "files outside the project were not searched")
                     + ": this project keeps reading inside it")
    if big:
        lines.append(_count(big, "file over 5 MB was not searched",
                            "files over 5 MB were not searched"))
    gone = result.skipped_unreadable + unreadable
    if gone:
        lines.append(_count(gone, "file could not be opened and was not searched",
                            "files could not be opened and were not searched"))
    if result.stopped:
        done = (_count(searched, "file was searched", "files were searched")
                if searched is not None else f"{result.seen} files and folders")
        lines.append(f"search stopped by Stop after {done}; the answer above is partial")
    elif result.capped:
        lines.append(f"search stopped after {result.seen} files and folders; "
                     f"narrow it with {narrow}")
    return lines


def finish(body_lines: list[str], notes: list[str], max_chars: int) -> ToolResult:
    """The result: the hits, then the skip lines. With no hits it says ``no
    matches`` only when nothing was skipped -- otherwise ``no matches in the
    files searched``. The skip lines always survive the size limit."""
    if body_lines:
        body = "\n".join(body_lines)
    else:
        body = "no matches in the files searched" if notes else "no matches"
    tail = ("\n\n" + "\n".join(notes)) if notes else ""
    budget = max(0, max_chars - len(tail))
    truncated = len(body) > budget
    return ToolResult(content=body[:budget] + tail, truncated=truncated)


def display(path: Path, root: Path) -> str:
    """*path* as the result shows it: relative to the root when it can be."""
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)
