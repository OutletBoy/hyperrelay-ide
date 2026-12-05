"""
POST /api/config/key -- save ONE config value (settingssave D2).

A Settings row changes one value. Posting the whole config blob for that
would write back every other key as the page last saw it, so a stale page
could undo a change made elsewhere. This route reads relay/config.json, sets
the one dotted path, and writes the file back atomically. Dispatched from
server/routes/settings.py handle_post.
"""

import json
import os
import re

from server.routes.shared_state import state
from server.routes.handler_utils import (
    read_json_body, send_json_error, send_json_response, send_save_error,
)
from server.engine_rebuild.utils import credential_scrubber
from server.routes.settings import _is_secret_shape_key, _REDACTED_SENTINEL


_CONFIG_KEY_SEGMENT = re.compile(r'^[A-Za-z0-9_-]{1,64}$')
_CONFIG_KEY_MAX_DEPTH = 8
# Keys another route owns outright (ADR-026: the delegate has its own endpoint).
_CONFIG_KEY_OWNED_ELSEWHERE = {
    'web_search.delegate_agent_id': 'use_the_web_search_delegate_route',
}
_NOTHING_SAVED = object()


def _holds_a_secret(name, value):
    """Does this entry, or anything inside it, hold a saved secret? Asks the
    one recogniser (a *tokens name by its value) at every level."""
    if credential_scrubber.is_secret_setting(name, value):
        return True
    if isinstance(value, dict):
        return any(_holds_a_secret(k, v) for k, v in value.items())
    if isinstance(value, list):
        return any(_holds_a_secret(None, item) for item in value)
    return False


def _saved_at(config, parts):
    """The value saved at the path today, or _NOTHING_SAVED."""
    cur = config
    for part in parts:
        if not isinstance(cur, dict) or part not in cur:
            return _NOTHING_SAVED
        cur = cur[part]
    return cur


def _apply_config_key(config, dotted, value):
    """Set ONE dotted path in ``config`` (mutated in place).

    Returns ``(status, body)``: ``(200, {...})`` when set, or a 400 with a
    named error. Secrets are refused -- keys keep their own save paths -- on
    both sides of the write: a new value that is or holds one, and a path
    where one is saved today (a count written over saved tokens, or a section
    replaced with a saved key inside it, would destroy them). So is the
    redaction placeholder, which must never reach the disk."""
    if not isinstance(dotted, str) or not dotted:
        return 400, {"ok": False, "error": "path_required"}
    parts = dotted.split('.')
    if len(parts) > _CONFIG_KEY_MAX_DEPTH or not all(_CONFIG_KEY_SEGMENT.match(p) for p in parts):
        return 400, {"ok": False, "error": "path_not_allowed", "path": dotted}
    if dotted in _CONFIG_KEY_OWNED_ELSEWHERE:
        return 400, {"ok": False, "error": _CONFIG_KEY_OWNED_ELSEWHERE[dotted], "path": dotted}
    if not isinstance(config, dict):
        return 400, {"ok": False, "error": "config_not_an_object"}
    # A *tokens name is a count or a list of saved tokens: its value decides, and a
    # path through it reaches inside the list (safetyshoulds 4). The value saved
    # there now decides too, so a count can not replace saved tokens.
    saved = _saved_at(config, parts)
    if (any(_is_secret_shape_key(p) or credential_scrubber.names_a_count(p) for p in parts[:-1])
            or _holds_a_secret(parts[-1], value)
            or (saved is not _NOTHING_SAVED and _holds_a_secret(parts[-1], saved))):
        return 400, {"ok": False, "error": "secrets_are_saved_elsewhere", "path": dotted}
    if value == _REDACTED_SENTINEL:
        return 400, {"ok": False, "error": "redacted_value_refused", "path": dotted}
    cur = config
    for part in parts[:-1]:
        nxt = cur.get(part)
        if nxt is None:
            nxt = {}
            cur[part] = nxt
        elif not isinstance(nxt, dict):
            return 400, {"ok": False, "error": "path_conflict", "path": dotted}
        cur = nxt
    cur[parts[-1]] = value
    return 200, {"ok": True, "status": "saved", "path": dotted, "value": value}


def _write_config_atomic(config_path, config):
    """Temp file in the same directory, then os.replace: a crash mid-write
    leaves the old file, never half of a new one."""
    from server.engine_rebuild.confinement.protected_integrity import write_json_trusted
    write_json_trusted(config_path, config, atomic=True,  # pathfloors item 13
                       tmp=config_path + '.tmp-' + str(os.getpid()), indent=2)


def post_config_key(handler):
    """POST /api/config/key -- body {"path": "a.b.c", "value": <json>}."""
    config_path = os.path.join(state.relay_dir, 'config.json')
    try:
        data = read_json_body(handler)
        if data is None:
            return True
        if not isinstance(data, dict) or 'value' not in data:
            send_json_response(handler, {"ok": False, "error": "value_required"}, status=400)
            return True
        config = {}
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8-sig') as f:
                config = json.load(f)
        status, body = _apply_config_key(config, data.get('path'), data.get('value'))
        if status == 200:
            _write_config_atomic(config_path, config)
        send_json_response(handler, body, status=status)
    except Exception as e:
        print(f"Error saving config key: {e}")
        send_save_error(handler, e)
    return True
