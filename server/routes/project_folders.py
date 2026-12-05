"""project_folders.py -- the project routes, and "is this request the PC itself?"

    POST /api/project/switch    at the PC: the Windows folder dialog, as always;
                                elsewhere (or no tkinter): {"status": "use-sheet"}
    POST /api/project/open      {"path"} open that folder as the project
    GET  /api/project/recent    the recent projects, each with ``exists`` and ``state``
    GET  /api/project/folders   ?path=&hidden=&filter=&sort= the folder sheet's listing
    POST /api/project/mkdir     {"parent", "name"} the sheet's New folder

Moved out of server/routes/misc.py (phonefolder, 2026-12-04), which routes here;
the path rules and the disk work live in server/routes/folder_listing.py.
``project_changed`` lets server/routes/files.py refuse a write from a page that
was opened under a project another device has since switched away from.
NO WINDOW EVER OPENS ON AN UNATTENDED PC: a route that would draw on the PC's
screen first asks ``from_this_pc(handler)``, which fails closed (in doubt it is
NOT the PC). tests/test_phonefolder.py test_no_unguarded_screen_route fails on a
new screen-drawing call in server/ without it. Guide: rebuild/frontend/phone-shell.md.
"""

import json
import os
import time
import urllib.parse

from server.phonearrival import _address
from server.routes import folder_listing as fl
from server.routes import phonemode
from server.routes.shared_state import state

#: Headers only a proxy writes. Their PRESENCE (even empty) means the request
#: was passed along by something on this PC on behalf of another device.
PROXY_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip", "tailscale-user-login")
#: Families of the same: any ``X-Forwarded-*`` and any ``Tailscale-*`` header.
PROXY_HEADER_PREFIXES = ("x-forwarded-", "tailscale-")
#: What a Show in folder route answers (409) to a request not from the PC.
REVEAL_AT_PC_ONLY = "Show in folder opens a window on the PC, so it only works at the PC."
#: What Claude Code's sign-in route answers (409) to a request not from the PC.
LOGIN_AT_PC_ONLY = "Signing in to Claude Code opens a browser on the PC, so start it at the PC."
_LOOPBACK_NAMES = ("localhost",)


def _host_is_loopback(host):
    """The hostname part of a ``Host`` header names this machine's loopback."""
    text = str(host).strip().lower()
    if text.startswith("["):
        name = text[1:text.find("]")] if "]" in text else text[1:]
    elif text.count(":") == 1:
        name = text.split(":", 1)[0]
    else:
        name = text
    name = name.rstrip(".")
    if name in _LOOPBACK_NAMES or name.endswith(".localhost"):
        return True
    address = _address(name)
    return address is not None and address.is_loopback


def from_this_pc(handler):
    """True only when this request is the person at the PC the IDE runs on.

    Loopback peer (IPv4-mapped IPv6 unwrapped), no proxy header, and a ``Host``
    that names loopback when one is sent. Any exception -> False.
    """
    try:
        peer = getattr(handler, "client_address", None) or ()
        who = _address(peer[0]) if peer else None
        if not (phonemode.is_loopback_caller(handler) or (who is not None and who.is_loopback)):
            return False
        headers = handler.headers
        if headers is None:
            return False
        for name in list(headers.keys()):
            low = str(name).strip().lower()
            if low in PROXY_HEADERS or low.startswith(PROXY_HEADER_PREFIXES):
                return False
            if low == "host" and str(headers[name]).strip() and not _host_is_loopback(headers[name]):
                return False
        return True
    except Exception:
        return False


# --- The folder sheet's listing (the rules and the disk work: folder_listing.py) ---

GONE, NO_ACCESS, NOT_FOLDER, NETWORK = fl.GONE, fl.NO_ACCESS, fl.NOT_FOLDER, fl.NETWORK
NOT_FULL, TOO_SLOW, NOT_READY = fl.NOT_FULL, fl.TOO_SLOW, fl.NOT_READY
FolderRefused = fl.FolderRefused
path_refusal = fl.path_refusal
#: What a save from a page opened under another project answers (409).
PROJECT_CHANGED = "This project was changed on another device. Reload to keep working."
#: The header every file write from the page carries (js/utils/ui-utilities.js hrProjectFetch).
PROJECT_HEADER = "x-hr-project-root"


def remote_path_refusal(raw):
    """The rules for a path that came from another device (see ``fl.path_refusal``)."""
    return fl.path_refusal(raw, remote=True)


def _active_parent():
    try:
        root = state.get_active_project_root()
    except Exception:
        return ""
    return os.path.dirname(os.path.normpath(root)) if root else ""


def list_folders(path, hidden, filt, remote, cap=fl.LIST_CAP, sort="name"):
    """One level under ``path``: folders, then files (the drive list when empty).

    Sorted by name (case-insensitive) or date modified; hidden ones left out
    unless ``hidden``; ``filt`` a plain case-insensitive substring; at most
    ``cap`` folders then ``truncated`` (files fill what is left, then
    ``files_truncated``). The top level also carries the quick-access
    ``places``. Raises ``FolderRefused(status, words)``.
    """
    filt = filt if isinstance(filt, str) else ""
    at_top = not path
    files, places = [], []
    if at_top:
        places = fl.place_rows(remote)
        rows = fl.drive_rows(remote)
        if rows is None:
            path = "/"
        else:
            path, parent = "", None
            rows = [r for r in rows if filt.casefold() in r["name"].casefold()]
    if path:
        def work():
            refusal = fl.path_refusal(path, remote)
            if refusal:
                raise FolderRefused(*refusal)
            return fl.read_folder(os.path.normpath(path), hidden, filt, remote)
        try:
            deadline = time.monotonic() + fl.LIST_LIMIT_S
            key = fl.drive_key(path)
            if not remote:
                # the PC may list through a link to a share: that listing waits in
                # the share's own slot, so a sleeping share never holds the drive's
                share = fl.timed(lambda: fl.network_link_target(path), key)
                key = fl.drive_key(share) if share is not None else key
            rows, files = fl.timed(work, key, max(0.0, deadline - time.monotonic()))
        except FolderRefused:
            raise
        except OSError as exc:
            raise FolderRefused(*fl.read_error(exc))
        path = os.path.normpath(path)
        up = os.path.dirname(path)
        parent = None if not up or up == path else up
    fl.sort_rows(rows, sort)
    fl.sort_rows(files, sort)
    room = max(0, cap - min(len(rows), cap))
    return {"path": path, "parent": parent, "at_top": at_top, "active_parent": _active_parent(),
            "folders": rows[:cap], "truncated": len(rows) > cap,
            "files": files[:room], "files_truncated": len(files) > room, "places": places}


def _first(query, key):
    values = (query or {}).get(key) or [""]
    return values[0] if isinstance(values, list) else str(values)


def get_project_folders(handler, query):
    """GET /api/project/folders?path=&hidden=0|1&filter=&sort=name|modified."""
    try:
        payload = list_folders(_first(query, "path"), _first(query, "hidden") == "1",
                               _first(query, "filter"), remote=not from_this_pc(handler),
                               sort="modified" if _first(query, "sort") == "modified" else "name")
    except FolderRefused as refused:
        return _send(handler, refused.status, {"status": "error", "message": refused.words})
    return _send(handler, 200, payload)


def _send(handler, status, payload):
    handler.send_response(status)
    handler.send_header('Content-type', 'application/json')
    handler.end_headers()
    handler.wfile.write(json.dumps(payload).encode('utf-8'))
    return True


def _read_json(handler):
    """The request's JSON object, or None when it is missing, torn or not an object."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        data = json.loads(handler.rfile.read(content_length))
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


# --- POST /api/project/switch ---

def post_project_switch(handler):
    """At the PC: the native folder picker, then switch. Elsewhere: use the sheet."""
    if not from_this_pc(handler) or not state.tkinter_available:
        # Never imports tkinter: the page draws the folder sheet on the device that asked.
        return _send(handler, 200, {"status": "use-sheet"})

    try:
        import tkinter as tk
        from tkinter import filedialog

        def pick_folder():
            root = tk.Tk()
            root.withdraw()
            root.attributes('-topmost', True)
            folder_path = filedialog.askdirectory(
                title="Select Project Folder",
                initialdir=state.get_active_project_root()
            )
            root.destroy()
            return folder_path

        selected_folder = pick_folder()

        if selected_folder:
            success, message = state.switch_project(selected_folder)
            if success:
                return _send(handler, 200, {
                    "status": "success",
                    "new_path": state.get_active_project_root(),
                    "project_id": state.get_project_id(state.get_active_project_root())
                })
            return _send(handler, 400, {"status": "error", "message": message})
        return _send(handler, 200, {"status": "cancelled"})

    except Exception as e:
        print(f"[Workspace] Project switch failed: {e}")
        return _send(handler, 500, {"status": "error", "message": str(e)})


# --- GET /api/project/recent ---

def get_recent_projects(handler):
    """GET /api/project/recent -- list recent projects, each with ``exists`` and ``state``.

    A missing or torn file, or one of the wrong shape, is an empty list; an
    entry that is not a record with a text ``path`` is left out. Each folder is
    checked under the per-drive limit: one that does not answer is ``exists:
    null, state: "not-responding"``. For a request not from the PC a network
    folder is never touched (``state: "network"``): the PC does not connect out.
    A local link to a share counts as a network folder, read from the link's own
    text; at the PC it is checked in the share's own slot, never the drive's.
    """
    last_opened_path = os.path.join(state.relay_dir, 'last_opened.json')
    recent = []
    if os.path.isfile(last_opened_path):
        try:
            with open(last_opened_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            recent = data.get('recent_projects', []) if isinstance(data, dict) else []
        except (json.JSONDecodeError, OSError, UnicodeDecodeError):
            pass
    if not isinstance(recent, list):
        recent = []
    recent = [e for e in recent if isinstance(e, dict) and isinstance(e.get('path'), str)]

    _probe_recent(recent, remote=not from_this_pc(handler))
    return _send(handler, 200, {"recent_projects": recent})


def _look(path):
    """("share", target) when a local link in ``path`` leads to a share -- read
    from the links' own text, the share untouched -- else ("dir", isdir)."""
    share = fl.network_link_target(path)
    return ("share", share) if share is not None else ("dir", fl._isdir(path))


def _probe_recent(recent, remote):
    """Mark each entry ``exists`` / ``state`` under one shared per-drive limit."""
    def mark(entry, kind, value):
        if kind == "slow":
            entry['exists'], entry['state'] = None, "not-responding"
        else:
            entry['exists'] = bool(value) if kind == "ok" else False
            entry['state'] = "ok" if entry['exists'] else "gone"

    probe = []
    for entry in recent:
        raw = entry['path']
        if remote and fl._is_network(raw, os.path.normpath(raw)):
            entry['exists'], entry['state'] = None, "network"
        else:
            probe.append(entry)
    deadline = time.monotonic() + fl.LIST_LIMIT_S
    answers = fl.run_keyed([(fl.drive_key(e['path']), (lambda p=e['path']: _look(p))) for e in probe],
                           fl.LIST_LIMIT_S)
    behind = []                     # (entry, share) for a local link to a share
    for entry, (kind, value) in zip(probe, answers):
        if kind == "ok" and value[0] == "share":
            behind.append((entry, value[1]))
        else:
            mark(entry, kind, value[1] if kind == "ok" else value)
    if remote:                      # another device: never make the PC connect out
        for entry, _share in behind:
            entry['exists'], entry['state'] = None, "network"
        return
    # the PC: the share is waited on in its own slot, never the local drive's
    more = fl.run_keyed([(fl.drive_key(share), (lambda p=entry['path']: fl._isdir(p))) for entry, share in behind],
                        max(0.0, deadline - time.monotonic()))
    for (entry, _share), (kind, value) in zip(behind, more):
        mark(entry, kind, value)


# --- POST /api/project/open ---

def post_project_open(handler):
    """POST /api/project/open -- open a specific project by path.

    From the PC: as it always was. From another device the path is untrusted
    network input: ``remote_path_refusal`` (links followed for the network rule;
    re-checked here, so a folder deleted since the sheet listed it answers 404),
    and a link opens its target.
    """
    data = _read_json(handler)
    if data is None:
        return _send(handler, 400, {"error": "invalid JSON"})

    path = data.get('path', '')
    if not from_this_pc(handler):
        try:
            def check():
                refusal = remote_path_refusal(path)
                return refusal, (None if refusal else fl.opened_path(path))
            refusal, target = fl.timed(check, fl.drive_key(path if isinstance(path, str) else ""))
            if refusal is None and target != path:
                refusal = fl.timed(lambda: remote_path_refusal(target), fl.drive_key(target))
                path = target
        except FolderRefused as refused:
            refusal = (refused.status, refused.words)
        if refusal:
            return _send(handler, refusal[0], {"status": "error", "message": refusal[1]})
    elif not path or not isinstance(path, str) or not os.path.isdir(path):
        return _send(handler, 400, {"status": "error", "message": f"Path not found: {path}"})

    success, message = state.switch_project(path)
    if success:
        return _send(handler, 200, {"status": "success", "new_path": path})
    return _send(handler, 400, {"status": "error", "message": message})


# --- POST /api/project/mkdir ---

def post_project_mkdir(handler):
    """POST /api/project/mkdir {"parent", "name"} -- the sheet's New folder.

    ``parent`` meets the same rules as an open (network refused for another
    device, links followed); ``name`` is one folder name (``fl.name_refusal``).
    Answers ``{"status": "success", "path", "name"}`` or ``{"status": "error",
    "message"}`` with 400 / 403 / 404 / 409 / 503 / 504.
    """
    data = _read_json(handler)
    if data is None:
        return _send(handler, 400, {"status": "error", "message": "invalid JSON"})
    parent, name = data.get('parent', ''), data.get('name', '')
    remote = not from_this_pc(handler)
    refusal = fl.name_refusal(name)
    try:
        if refusal is None:
            def work():
                found = fl.path_refusal(parent, remote)
                if found:
                    raise FolderRefused(*found)
                return fl.make_folder(parent, name)
            made = fl.timed(work, fl.drive_key(parent if isinstance(parent, str) else ""))
    except FolderRefused as refused:
        refusal = (refused.status, refused.words)
    if refusal:
        return _send(handler, refusal[0], {"status": "error", "message": refusal[1]})
    return _send(handler, 200, {"status": "success", "path": made, "name": os.path.basename(made)})


# --- A file write (/api/files/*) from a page opened under another project ---

def project_changed(handler):
    """True when the request carries the project root its page was opened under
    (``X-HR-Project-Root``, percent-encoded) and that is no longer the open
    project: another device switched it. No header -> False (an older page)."""
    try:
        stamp = None
        for key in list(handler.headers.keys()):
            if str(key).strip().lower() == PROJECT_HEADER:
                stamp = handler.headers[key]
    except Exception:
        return False
    if not stamp:
        return False
    try:
        stamp = urllib.parse.unquote(str(stamp))
        active = state.get_active_project_root() or ""

        def same(path):
            return os.path.normcase(os.path.normpath(os.path.abspath(path)))
        return same(stamp) != same(active)
    except Exception:
        return True


def send_project_changed(handler):
    """409 with the words the page shows beside its Reload button."""
    return _send(handler, 409, {"status": "error", "code": "project-changed",
                                "error": PROJECT_CHANGED, "message": PROJECT_CHANGED})


def refused_stale_write(handler, route):
    """server/routes/files.py's gate: True when it answered 409 for a stale page
    (every /api/files/ POST: write, apply, patch, create, rename, delete...)."""
    if str(route).startswith("/api/files/") and project_changed(handler):
        return send_project_changed(handler)
    return False
