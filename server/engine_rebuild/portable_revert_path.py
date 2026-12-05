"""Move-stable persisted-path normalization for revert (Track-3 S4).

FileEditRecord.path is persisted PROJECT-RELATIVE when the edit is inside the
active project root (move-stable), and ABSOLUTE + flagged non-portable when the
edit is outside the root (the F2 containment gate -- a ``..``-escaping relative
path is NEVER persisted). ONE helper, both sides, deterministic normalization
(the S2 single-source lesson): os.path.normcase for the containment compare,
POSIX '/' in the stored relative key, no drive persisted.
"""
from __future__ import annotations

import os
from pathlib import PurePath

from server.pathguard import is_within_lexical


def _norm(p: str) -> str:
    """Case/separator-canonical absolute form for containment comparison."""
    return os.path.normcase(os.path.normpath(os.path.abspath(p)))


def _contained(norm_child: str, norm_root: str) -> bool:
    # Lexical on purpose: a stored key may name a file that is gone, and
    # resolving links would change the key (server/pathguard.py).
    return is_within_lexical(norm_root, norm_child)


def to_stored(abs_path: str, root: str) -> tuple[str, bool]:
    """Map an absolute edit path to its persisted key.

    Returns ``(stored_path, path_portable)``:
      in-root  -> (project-relative POSIX path, True)
      outside  -> (absolute path, False)   # never a ..-escape
    """
    if not root:
        return os.path.abspath(abs_path), False
    na, nr = _norm(abs_path), _norm(root)
    if _contained(na, nr):
        rel = os.path.relpath(abs_path, root)
        if rel.startswith(".."):                 # belt-and-suspenders
            return os.path.abspath(abs_path), False
        return PurePath(rel).as_posix(), True
    return os.path.abspath(abs_path), False


def to_target(stored_path: str, path_portable: bool, root: str) -> str | None:
    """Map a persisted key back to a current-absolute target.

    portable     -> join against the CURRENT root + re-containment check
                    (None on escape -> caller refuses that path)
    non-portable -> the stored absolute, used in place
    """
    if not path_portable:
        return stored_path
    if not root:
        return None
    target = os.path.normpath(os.path.join(root, stored_path))
    if not _contained(_norm(target), _norm(root)):
        return None                              # escaped post-resolve -> refuse
    return os.path.abspath(target)


#: The reason undo leaves a file whose path now leads elsewhere (``undo_leads_elsewhere``).
LEADS_ELSEWHERE = "leads_elsewhere"


def kept_words(abs_path: str, reason: str | None = None) -> str:
    """The plain sentence for a file undo LEFT AS IT IS: it changed after the
    AI's change -- an edit tool's or a shell command's (the drift gate in
    revert_engine_redux.execute_revert) -- or, for ``LEADS_ELSEWHERE``, a link
    on its way now leads somewhere else (another folder inside the project, or
    outside it) or the path leads to a protected file. Names the
    file as the project shows it: project-relative inside the active root, the
    absolute path outside it."""
    root, _uuid = current_root_and_uuid()
    shown, _portable = to_stored(abs_path, root)
    if reason == LEADS_ELSEWHERE:
        return (f"{shown} now leads somewhere else through a link, or to a protected file, "
                "so undo left it as it is.")
    return f"{shown} changed after the AI changed it, so it was left as it is."


def undo_leads_elsewhere(abs_path: str, working_dir: str | None = None) -> bool:
    """True when undo must NOT write *abs_path*, judged by the search walk's
    floor at this moment (toolsfirst S2, the link swap): the path leads, links
    followed, to a protected file or an operating-system folder; or it is
    inside the project as spelled but now leads outside it; or, present or
    absent, a link on its way inside the project now leads somewhere other than
    the place the path names (a restore or a recreate would write through a link
    nobody saw, onto another project file). The project is the active root, else
    *working_dir*. A path outside the project as spelled (a chat file) is
    judged only for protected and system places. Never raises: a path that
    cannot be judged is refused."""
    from server.engine_rebuild.tools import search_walk
    root = current_root_and_uuid()[0] or working_dir or ""
    try:
        inside = bool(root) and _contained(_norm(abs_path), _norm(root))
        base = root if inside else os.path.dirname(os.path.abspath(abs_path))
        verdict, resolved = search_walk.places([abs_path], base, confined=inside)[abs_path]
        if verdict in ("protected", "system", "outside"):
            return True
        if not inside or resolved is None:
            return False
        real_root = os.path.realpath(root)
        expected = os.path.join(real_root, os.path.relpath(os.path.abspath(abs_path), root))
        return _norm(str(resolved)) != _norm(expected)
    except Exception:  # noqa: BLE001 -- cannot judge: never write blind
        return True


def coupling_ok(active_project_root: str, project_uuid: str, chats_dir: str) -> bool:
    """Side-effect-free guard: chats_dir is the marker-workspace of active_project_root.

    NEVER calls get_project_id / get_workspace_dir (they mint a marker / mkdir).
    Compares the already-stamped project_uuid to the workspace segment of
    chats_dir (``relay/workspaces/<project_uuid>/chats``).
    """
    if not active_project_root or not project_uuid or not chats_dir:
        return False
    workspace_seg = os.path.basename(os.path.dirname(os.path.normpath(chats_dir)))
    return workspace_seg == project_uuid


def current_root_and_uuid() -> tuple[str, str]:
    """Lazy-read ``(active_project_root, project_uuid)`` from shared state.

    Returns ``("", "")`` on any failure (early bootstrap / test imports) so
    callers degrade to non-portable/absolute rather than crash.
    """
    try:
        from server.routes.shared_state import state
        return (
            getattr(state, "active_project_root", "") or "",
            getattr(state, "project_uuid", "") or "",
        )
    except Exception:
        return "", ""
