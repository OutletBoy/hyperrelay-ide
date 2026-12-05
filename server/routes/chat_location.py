"""GET /api/chats/location -- where this project's chats are kept on this PC.

Read-only. Settings > Chats shows the folder and the chat count
(settingslift S7). `folder` is the path from the HyperRelay folder
(for example relay/workspaces/<project id>/chats), so it names no user
or machine; `path` is the full folder for the row's Copy button.
"""

import logging
import os

from server.routes.handler_utils import send_json_error, send_json_response
from server.routes.shared_state import state

_log = logging.getLogger(__name__)


def display_folder(chats_dir, relay_dir):
    """The chats folder as seen from the HyperRelay folder, with / separators.

    A chats folder outside the HyperRelay folder (or on another drive) shows
    its last three parts, never its full path.
    """
    chats_dir = os.path.normpath(chats_dir or "")
    base = os.path.dirname(os.path.normpath(relay_dir)) if relay_dir else ""
    rel = None
    if base:
        try:
            rel = os.path.relpath(chats_dir, base)
        except ValueError:  # another drive on Windows
            rel = None
    if not rel or rel.startswith("..") or os.path.isabs(rel):
        parts = [p for p in chats_dir.replace("\\", "/").split("/") if p]
        rel = "/".join(parts[-3:])
    return rel.replace("\\", "/")


def count_chats(chats_dir):
    """Chat files the chat list shows (dotfiles are undo sidecars, not chats)."""
    if not chats_dir or not os.path.isdir(chats_dir):
        return 0
    return len([f for f in os.listdir(chats_dir) if f.endswith(".json") and not f.startswith(".")])


def handle_get_location(handler):
    try:
        chats_dir = state.chats_dir
        send_json_response(handler, {
            "folder": display_folder(chats_dir, state.relay_dir),
            "path": os.path.normpath(chats_dir),
            "count": count_chats(chats_dir),
        })
    except Exception as exc:
        # The detail may hold a full path: it goes to the server log only,
        # and the row shows one plain line.
        _log.warning("chats folder read failed: %s", exc)
        send_json_error(handler, "Could not read the chats folder.")
    return True
