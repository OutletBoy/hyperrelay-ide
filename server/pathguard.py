"""Is this path inside that folder? The one answer every file route uses.

>>> A PATH IS INSIDE A FOLDER WHEN ITS COMPONENTS BEGIN WITH THE FOLDER'S
COMPONENTS -- NOT WHEN ITS STRING BEGINS WITH THE FOLDER'S STRING. <<<

``"C:\\work\\proj-old\\secret.txt".startswith("C:\\work\\proj")`` is true, so a
string-prefix check lets a request walk into any sibling folder whose name
starts with the project's name. Until pathguard (2026-09-23) that was the shape
of every containment check the file routes used, and the read route did not
even resolve links, so a junction inside the project that pointed outside it
served the outside file. These routes answer the phone address, so the path is
untrusted input.

Three functions, one rule:

* ``is_within(root, path)`` -- the ALLOW-side answer ("serve only what is inside
  the project"). Both sides are resolved
  with ``os.path.realpath`` (links, junctions, ``..``), case-folded where the
  file system folds case (``os.path.normcase``), and compared by component with
  ``os.path.commonpath``. A path on another drive or a UNC share is simply
  outside. A path that does not exist yet (a file about to be created) is
  judged by where it WOULD land. Any input that cannot be judged -- empty,
  ``None``, a NUL byte -- is outside: the answer is never yes by accident.
* ``may_be_within(root, path)`` -- the DENY-side answer ("refuse what is inside
  the wall"). Inside by ``is_within``, or by file identity (the path or a folder
  above it is the root's folder however it is spelled), or not judgeable: all
  True. A deny-check uses this one; ``is_within`` answers "outside" on a
  spelling it cannot compare, which would open the wall.
* ``is_within_lexical(root, path)`` -- the same comparison WITHOUT resolving
  links, for bookkeeping over paths the server itself recorded (a stored revert
  key, a cache entry), where the file may be gone and resolving would change
  the key. Never use it to guard a request.

The root itself counts as inside. A route that must not act on the root itself
(delete, rename) checks ``is_root`` as well.

``tests/test_pathguard.py`` fails if a module under ``server/`` compares paths
by string prefix again.
"""
import os
import pathlib


def _folded(path, resolve):
    if path is None:
        return None
    path = os.fspath(path)
    if not path or "\0" in path:
        return None
    path = os.path.realpath(path) if resolve else os.path.abspath(path)
    return os.path.normcase(os.path.normpath(path))


def _contains(root, path, resolve):
    try:
        r = _folded(root, resolve)
        p = _folded(path, resolve)
        if r is None or p is None:
            return False
        return os.path.commonpath([r, p]) == r
    except (ValueError, OSError, TypeError):
        # commonpath raises ValueError for different drives, or a mix of a
        # UNC share and a drive path: those are outside.
        return False


def is_within(root, path):
    """True when ``path``, links resolved, is ``root`` or lies beneath it."""
    return _contains(root, path, resolve=True)


_MISSING = (FileNotFoundError, NotADirectoryError)


class _CannotJudge(Exception):
    pass


def _resolved(path):
    """realpath + normpath, case kept (the case is folded only to compare names)."""
    if path is None:
        raise _CannotJudge
    path = os.fspath(path)
    if not path or "\0" in path:
        raise _CannotJudge
    return pathlib.Path(os.path.normpath(os.path.realpath(path)))


def _name(part):
    # Windows drops a trailing dot or space from a name; compare names as it does.
    part = os.path.normcase(part)
    return (part.rstrip(". ") or part) if os.name == "nt" else part


def _stat_or_none(step):
    """The stat of *step*, or None when it is not there. Any other failure cannot be judged."""
    try:
        return os.stat(step)
    except _MISSING:
        if os.path.lexists(step):   # there, but its details cannot be read
            raise _CannotJudge from None
        return None


def _nearest_real(path):
    """(stat of the nearest folder of *path* that exists, the names below it)."""
    tail = []
    for step in (path, *path.parents):
        st = _stat_or_none(step)
        if st is not None:
            return st, tail
        tail.insert(0, _name(step.name))
    return None, tail


def may_be_within(root, path):
    """The DENY-side answer: False only when ``path`` is surely outside ``root``.

    A deny-check ("refuse when inside the wall") MUST use this, never ``is_within``:
    ``is_within`` answers "outside" whenever it cannot compare two spellings (the
    ``\\\\?\\`` prefix, a loopback share such as ``\\\\localhost\\C$``, another alias of
    the same drive), which is safe for an allow-check and lets a deny-check be walked
    round. This answers True when ``is_within`` does, OR when ``path`` (links resolved)
    or any folder above it IS the root's folder by file identity (``os.path.samestat``),
    with the names below matching where the root is not made yet, OR when either side
    cannot be judged (no input, a NUL, an error, a stat that fails on a path that is
    there). It never answers "outside" from an error."""
    if is_within(root, path):
        return True
    try:
        root_stat, root_tail = _nearest_real(_resolved(root))
        target = _resolved(path)
        if root_stat is None:   # nothing of the root exists: only a path with nothing real is unclear
            return _nearest_real(target)[0] is None
        tail = []
        for step in (target, *target.parents):
            st = _stat_or_none(step)
            if st is not None:
                if st.st_dev == root_stat.st_dev and 0 in (st.st_ino, root_stat.st_ino):
                    return True   # a volume with no file ids: identity cannot be judged
                if os.path.samestat(st, root_stat) and tail[:len(root_tail)] == root_tail:
                    return True
            tail.insert(0, _name(step.name))
        return False
    except Exception:   # _CannotJudge, OSError, ValueError, TypeError ...: never "outside"
        return True


def is_within_lexical(root, path):
    """``is_within`` without resolving links. Bookkeeping only, never a guard."""
    return _contains(root, path, resolve=False)


def is_root(root, path):
    """True when ``path`` resolves to ``root`` itself."""
    try:
        r = _folded(root, True)
        p = _folded(path, True)
        return r is not None and r == p
    except (ValueError, OSError, TypeError):
        return False
