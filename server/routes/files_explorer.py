"""The explorer's file routes: delete, what a delete would remove, paste, and
where the open project is.

  POST /api/files/delete       {path, permanent?}  -> Recycle Bin, or ask first
  GET  /api/files/delete-info  ?path=              -> name, counts, can_recycle
  POST /api/files/copy         {src, dest_dir}     -> paste a copy, never over
  GET  /api/files/root                             -> {root, sep}

>>> DELETE GOES TO THE RECYCLE BIN, OR IT ASKS. IT NEVER DECIDES "PERMANENT"
ON ITS OWN. <<<  A plain delete (the Delete key, the menu item) sends the item
to the Recycle Bin. When the bin cannot take it (see server/recycle_bin.py --
on some PCs the bin is turned off for a drive), the reply is 409
``not_recycled`` with the reason, NOTHING is deleted, and the page asks the
person whether to delete it permanently. Only ``permanent: true`` -- the
person's Shift+Delete, or their yes to that question -- deletes for good.

Every path is checked with the same containment rule as every file route
(``state.is_safe_path`` -> ``server.pathguard.is_within``) and the project
folder itself is never deleted. The path that was checked is the path handed
to Windows.
"""
import json
import ntpath
import os
import shutil
import subprocess
import sys
import urllib.parse

from server import recycle_bin
from server.engine_rebuild import ide_write_ledger  # shellrecord: not a command's change
from server.pathguard import is_root, is_within_lexical
from server.routes.handler_utils import read_json_body, send_json_error, send_json_response
from server.routes.project_folders import REVEAL_AT_PC_ONLY, from_this_pc
from server.routes.shared_state import state

_DELETE_STATUS = {
    "not_recycled": 409,
    "in_use": 409,
    "denied": 409,
    "too_long": 409,
    "aborted": 409,
    "missing": 404,
}


def handle_get(handler, path, query):
    if path.startswith("/api/files/delete-info"):
        return get_delete_info(handler, query)
    if path == "/api/files/root":
        send_json_response(handler, {"root": state.get_active_project_root(), "sep": os.sep})
        return True
    return False


def handle_post(handler, path):
    if path == "/api/files/delete":
        return post_files_delete(handler)
    if path == "/api/files/copy":
        return post_files_copy(handler)
    return False


def _inside(rel, verb):
    """(full path, None) when ``rel`` is inside the project and not the
    project itself; else (None, (status, message))."""
    root = state.get_active_project_root()
    full = os.path.abspath(os.path.join(root, rel))
    if not state.is_safe_path(root, full):
        return None, (403, "Access denied: Cannot %s files outside project" % verb)
    if is_root(root, full):
        return None, (403, "Access denied: Cannot %s the project folder itself" % verb)
    return full, None


def _query_path(handler, query):
    if not query:
        query = urllib.parse.parse_qs(urllib.parse.urlparse(handler.path).query)
    values = query.get("path") or [""]
    return str(values[0] or "")


def _rel(full):
    root = state.get_active_project_root()
    return os.path.relpath(full, root).replace(os.sep, "/")


# ------------------------------------------------------------------ delete

def post_files_delete(handler):
    """Delete a file or folder: to the Recycle Bin, or permanently when asked."""
    data = read_json_body(handler)
    if data is None:
        return True
    rel = data.get("path", "")
    if not rel:
        send_json_error(handler, "No file path provided", status=400)
        return True
    full, refused = _inside(rel, "delete")
    if refused:
        send_json_error(handler, refused[1], status=refused[0])
        return True
    if not os.path.lexists(full):
        send_json_error(handler, "File not found", status=404)
        return True
    permanent = data.get("permanent") is True
    ide_write_ledger.note_tree(full)
    try:
        result = recycle_bin.delete(full, recycle=not permanent)
    except ValueError as exc:
        send_json_error(handler, "HyperRelay could not hand this path to Windows: %s" % exc, status=400)
        return True
    if result["ok"]:
        print("[files] deleted %s (%s)" % (rel, "Recycle Bin" if result["recycled"] else "permanent"))
        send_json_response(handler, {
            "status": "deleted",
            "file": rel,
            "recycled": result["recycled"],
            "warning": result.get("warning"),
        })
        return True
    code = result["code"]
    send_json_response(handler, {
        "ok": False,
        "error": result["message"],
        "code": code,
        "reason": result.get("reason", ""),
        "deleted": result["deleted"],
        "can_delete_permanently": code == "not_recycled",
    }, status=_DELETE_STATUS.get(code, 500))
    return True


def get_delete_info(handler, query):
    """What a delete of ``path`` would remove, and whether the bin can take it."""
    rel = _query_path(handler, query)
    if not rel:
        send_json_error(handler, "No file path provided", status=400)
        return True
    full, refused = _inside(rel, "delete")
    if refused:
        send_json_error(handler, refused[1], status=refused[0])
        return True
    if not os.path.lexists(full):
        send_json_error(handler, "File not found", status=404)
        return True
    stats = recycle_bin.item_stats(full)
    can, reason = recycle_bin.recycle_policy(full, stats["bytes"])
    link = recycle_bin._is_link(full)
    send_json_response(handler, dict(stats, **{
        "name": os.path.basename(full),
        "path": rel,
        "is_folder": os.path.isdir(full) and not link,
        "is_link": link,
        "can_recycle": can,
        "reason": reason,
    }))
    return True


# ------------------------------------------------------------------ paste (copy)

def _copy_name(folder, name, is_folder):
    """VS Code's simple incremental naming: ``a.txt`` -> ``a copy.txt`` ->
    ``a copy 2.txt``; a folder or a name with no extension gets the suffix at
    the end."""
    if not os.path.lexists(os.path.join(folder, name)):
        return name
    stem, ext = (name, "") if is_folder else ntpath.splitext(name)
    if stem.startswith(".") and not ext:
        stem, ext = name, ""
    n = 1
    while True:
        candidate = "%s copy%s%s" % (stem, "" if n == 1 else " %d" % n, ext)
        if not os.path.lexists(os.path.join(folder, candidate)):
            return candidate
        n += 1


def _skip_links(folder, names):
    """copytree ignore hook: never enter or recreate a link (a junction would
    otherwise be walked, copying whatever it points at into the project)."""
    return {name for name in names if recycle_bin._is_link(os.path.join(folder, name))}


def post_files_copy(handler):
    """Paste a copy of ``src`` into the folder ``dest_dir`` ("" = project top)."""
    data = read_json_body(handler)
    if data is None:
        return True
    src_rel = data.get("src", "")
    dest_rel = data.get("dest_dir", "")
    if not src_rel:
        send_json_error(handler, "No source path provided", status=400)
        return True
    src, refused = _inside(src_rel, "copy")
    if refused:
        send_json_error(handler, refused[1], status=refused[0])
        return True
    root = state.get_active_project_root()
    dest = os.path.abspath(os.path.join(root, dest_rel or "."))
    if not state.is_safe_path(root, dest):
        send_json_error(handler, "Access denied: Cannot copy files outside project", status=403)
        return True
    if not os.path.lexists(src):
        send_json_error(handler, "File not found", status=404)
        return True
    if not os.path.isdir(dest):
        send_json_error(handler, "Paste needs a folder to paste into.", status=400)
        return True
    is_folder = os.path.isdir(src) and not recycle_bin._is_link(src)
    if is_folder and is_within_lexical(src, dest):
        send_json_error(handler, "A folder cannot be pasted into itself.", status=400)
        return True
    name = _copy_name(dest, os.path.basename(src), is_folder)
    target = os.path.join(dest, name)
    ide_write_ledger.note_tree(target)
    try:
        if is_folder:
            shutil.copytree(src, target, symlinks=False, ignore=_skip_links)
        else:
            shutil.copy2(src, target)
    except OSError as exc:
        send_json_error(handler, "Could not paste: %s" % exc, status=500)
        return True
    finally:
        ide_write_ledger.note_tree_done(target)   # each pasted file, as the IDE left it
    send_json_response(handler, {"status": "copied", "path": _rel(target)})
    return True


def post_files_reveal(handler):
    """Reveal file in OS File Explorer (Windows/Mac/Linux). Moved here from
    files.py (shellrecord) so that module shrinks; files.py re-exports it.
    It opens a window on the PC, so a request from another device is refused
    (409) and nothing is launched (phonefolder)."""
    if not from_this_pc(handler):
        send_json_error(handler, REVEAL_AT_PC_ONLY, status=409)
        return True
    try:
        content_length = int(handler.headers['Content-Length'])
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))

        file_path = data.get('path', '')

        if not file_path:
            send_json_error(handler, "No file path provided", status=400)
            return True

        project_root = state.get_active_project_root()
        full_path = os.path.join(project_root, file_path)

        # Security check
        if not state.is_safe_path(project_root, full_path):
            send_json_error(handler, "Access denied: Cannot reveal files outside project", status=403)
            return True

        if os.path.exists(full_path):
            # OS-specific file explorer reveal
            if sys.platform == "win32":
                subprocess.Popen(['explorer', f'/select,{full_path}'])
                print(f"📂 Revealed in Explorer: {file_path}")
            elif sys.platform == "darwin":
                subprocess.Popen(['open', '-R', full_path])
                print(f"📂 Revealed in Finder: {file_path}")
            else:
                parent_dir = os.path.dirname(full_path)
                subprocess.Popen(['xdg-open', parent_dir])
                print(f"📂 Opened directory in file manager: {os.path.dirname(file_path)}")

            send_json_response(handler, {
                "status": "revealed",
                "file": file_path,
                "platform": sys.platform
            })
        else:
            send_json_error(handler, "File not found", status=404)

    except Exception as e:
        print(f"Error revealing file: {e}")
        send_json_error(handler, str(e))

    return True
