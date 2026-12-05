"""chat_attachments.py -- keep a copy of a file dropped into the chat box.

    POST /api/chat-attachments   {"filename": str, "data": base64 or data URL}
                                 -> {"ok": true, "path": ".pinpals/chat-attachments/<name>",
                                     "filename": <the name as dropped>, "linked": false}
                                    or, when the open project already holds that
                                    exact file (droppath D2), its project path with
                                    "linked": true and nothing saved
    POST /api/chat-attachments/check-path   {"path": str}   (droppath D1)
                                 -> server/droppath.py::check_path; the same
                                    answer from the phone as from the PC

When a person drags a file from their computer onto the chat box, the browser
hands the page the file's CONTENTS and never its place on disk. The chat turns
the drop into an @-mention of a project file (dropmention D4), so the IDE
keeps a copy inside the open project, under ``.pinpals/chat-attachments/``,
and the mention names that copy. ``server/file_context.py`` then expands the
mention into the file's contents when the message is sent, and the model's
own file tools can open it by the same path.

THE COPY NEVER LEAVES THAT FOLDER. The name is reduced to its last path part
and to the characters an @-mention can carry, so ``../../x`` is saved as
``x``; the resolved target is then checked to sit inside the folder before a
byte is written. A name already taken gets ``-2``, ``-3`` ... rather than
overwriting the earlier file.
"""

import base64
import binascii
import os
import re

from server.droppath import check_path, find_project_duplicate, too_big_to_copy
from server.routes.handler_utils import read_json_body, send_json_error, send_json_ok, send_json_response
from server.workspace import get_active_project_root

ROUTE = "/api/chat-attachments"
CHECK_ROUTE = "/api/chat-attachments/check-path"
ATTACH_PARTS = (".pinpals", "chat-attachments")
MAX_DROP_BYTES = 10 * 1024 * 1024
# Base64 grows the body by a third; room for the JSON around it.
_MAX_BODY_BYTES = MAX_DROP_BYTES * 4 // 3 + 64 * 1024
_UNSAFE = re.compile(r"[^A-Za-z0-9_.\-]+")
_FALLBACK = "dropped-file"
_MAX_NAME = 120


def safe_attachment_name(name):
    """The dropped file's name, reduced to one a mention can carry.

    Only the last path part is kept (either slash), every run of characters
    outside ``[A-Za-z0-9_.-]`` becomes one ``-``, and leading or trailing dots
    and dashes are trimmed, so the result can never be ``..`` or a hidden file.
    """
    base = re.split(r"[\\/]", str(name or ""))[-1]
    stem, ext = os.path.splitext(base)
    stem = _UNSAFE.sub("-", stem).strip("-.")
    ext = _UNSAFE.sub("", ext)
    if ext == ".":
        ext = ""
    if not stem:
        # "..", "" and "a/" leave nothing to name the file by.
        return _FALLBACK
    return stem[: _MAX_NAME - len(ext)] + ext


def _free_name(folder, name):
    stem, ext = os.path.splitext(name)
    candidate, n = name, 1
    while os.path.exists(os.path.join(folder, candidate)):
        n += 1
        candidate = "%s-%d%s" % (stem, n, ext)
    return candidate


def save_dropped_file(project_root, filename, data):
    """Write ``data`` into the project's chat attachments folder.

    Returns the project-relative path with forward slashes. Raises
    ``ValueError`` for no open project, an empty or oversized file, or a
    target that would resolve outside the folder.
    """
    if not project_root or not os.path.isdir(project_root):
        raise ValueError("No project is open.")
    if not data:
        raise ValueError("The dropped file is empty.")
    if len(data) > MAX_DROP_BYTES:
        raise ValueError(too_big_to_copy(len(data)))
    folder = os.path.join(project_root, *ATTACH_PARTS)
    os.makedirs(folder, exist_ok=True)
    real_folder = os.path.realpath(folder)
    name = _free_name(folder, safe_attachment_name(filename))
    target = os.path.join(folder, name)
    if os.path.dirname(os.path.realpath(target)) != real_folder:
        raise ValueError("That file name is not allowed.")
    with open(target, "xb") as handle:
        handle.write(data)
    return "/".join(ATTACH_PARTS + (name,))


def _decode(data):
    text = str(data or "")
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1]
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("The dropped file could not be read.")


def handle_get(handler, path, query):
    return False


def _post_check_path(handler):
    body = read_json_body(handler)
    if body is None:
        return True
    if not isinstance(body, dict):
        send_json_error(handler, "Expected a JSON object.", status=400)
        return True
    result = check_path(body.get("path"), get_active_project_root())
    status = 200 if result.get("ok") else 400
    send_json_response(handler, result, status=status)
    return True


def handle_post(handler, path):
    if path == CHECK_ROUTE:
        return _post_check_path(handler)
    if path != ROUTE:
        return False
    try:
        length = int(handler.headers.get("Content-Length", 0))
    except (TypeError, ValueError):
        length = 0
    if length > _MAX_BODY_BYTES:
        send_json_error(handler, too_big_to_copy(length * 3 // 4), status=413)
        return True
    body = read_json_body(handler)
    if body is None:
        return True
    if not isinstance(body, dict):
        send_json_error(handler, "Expected a JSON object.", status=400)
        return True
    filename = body.get("filename") or ""
    root = get_active_project_root()
    try:
        data = _decode(body.get("data"))
        linked = find_project_duplicate(root, filename, data)
        if linked:
            send_json_ok(handler, {"path": linked, "filename": filename, "linked": True})
            return True
        rel = save_dropped_file(root, filename, data)
    except ValueError as exc:
        send_json_error(handler, str(exc), status=400)
        return True
    except OSError as exc:
        send_json_error(handler, "Could not save the file: %s" % exc, status=500)
        return True
    send_json_ok(handler, {"path": rel, "filename": filename, "linked": False})
    return True
