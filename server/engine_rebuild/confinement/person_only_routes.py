"""person_only_routes.py -- the registry and matcher for the IDE's own routes that act
for the person (realauto-b K1 and fix round 2 L1-L6, ADR-177).

In bypass and auto mode the AI's terminal and web tools are refused when a call names
one of THIS server's routes that acts for the person: running a command, changing or
able to change a mode, speaking or answering in the person's name, a safety,
permission, settings, key, MCP, skill or hook switch, a file write through the
person's editor, or a server restart. Every write route the server answers is classed
here, person-only or open with a one-line reason; tests/test_realauto_b.py
(test_every_post_route_is_classed) reads the server's own route tables and fails on a
route in neither class (ADR-072).

Matching (the wall reads the call's text before anything runs):
  * any method -- a call naming a person-only route is refused whatever its method or
    spelling (no method guessing, L3);
  * a route under /api/engine-rebuild/ matches with any address (that namespace is
    this IDE's alone); every other person-only route matches only when the call names
    this server's live port, or a port it cannot read (L4);
  * the text is read the way the shell and an HTTP client would read it: quote removal,
    bash $'...' escapes, backslashes as slashes, dot segments, repeated slashes,
    percent-encoded unreserved characters, letter case; and a route prefix followed by
    `{`, `[`, `$`, a backslash or a backtick (a brace list, a curl glob, an expansion)
    is refused, because what it becomes cannot be read before it runs (L5);
  * matched as a string prefix, the way server/routes/__init__.py dispatches.

Honest limit (bypass_walls.BYPASS_HONEST_LIMIT says the same): an address a program
builds while it runs, or one inside a file the AI wrote and then runs, is not read
here. The next job (selfapprove) has the server refuse a person-only request from a
program the AI started.
"""
from __future__ import annotations

import re
from typing import Any, Optional

__all__ = [
    "PERSON_ONLY_ROUTES", "OPEN_ROUTES", "ALL_CLASSED_ROUTES", "ANY_HOST_PREFIX",
    "normalize_http_path", "strip_shell_quotes", "decode_ansi_c_quotes", "has_address",
    "person_only_route_for", "names_this_server", "match_person_only_text",
    "check_person_only_route",
]

_RUNS = "runs a command or program on this PC as you"
_SPEAKS = "speaks, answers or approves in your name"
_MODE = "changes, or can change, a mode"
_SETTING = "changes a safety, permission or settings switch"
_KEYS = "reads, tests or changes your API keys"
_SKILLS = "changes your skills, MCP servers or the instructions the AI is given"
_FILES = "writes, deletes or reads files through your editor, past the AI's own walls"
_HISTORY = "rewrites, rewinds or deletes your chat or files as your own button does"

#: Every route that acts for the person. Matched as a string prefix (the server's own
#: dispatch shape); a trailing "/" marks a family.
PERSON_ONLY_ROUTES: dict[str, str] = {
    "/api/terminal": _RUNS,
    "/api/server/restart": "restarts this server",
    "/api/claude-code/login": _RUNS,
    "/api/files/reveal": _RUNS,
    "/api/localvoice/install": _RUNS,
    "/api/localvoice/download": _RUNS,
    "/api/localvoice/remove": _RUNS,
    "/api/autopilot/start": _RUNS,
    "/api/autopilot/queue": _RUNS,
    "/api/autopilot/import": _RUNS,
    "/api/autopilot/complete": _RUNS,
    "/api/autopilot/merge": _RUNS,
    "/api/autopilot/reject": _RUNS,
    "/api/heartbeat/start": "starts unattended runs of the AI",
    "/api/send": _SPEAKS,
    "/api/broadcast": _SPEAKS,
    "/api/save_partial": _SPEAKS,
    "/api/chatsync/steer": _SPEAKS,
    "/api/chatsync/steer/cancel": _SPEAKS,
    "/api/chatsync/steer/claim": _SPEAKS,
    "/api/chatsync/steer/release": _SPEAKS,
    "/api/chat/edit": _SPEAKS,
    "/api/chat/regenerate": _SPEAKS,
    "/api/checkpoints/edit": _SPEAKS,
    "/api/checkpoints/regenerate": _SPEAKS,
    "/api/external_ai": "sends a prompt to another AI with your keys, as you",
    "/api/external_ai/stream": "sends a prompt to another AI with your keys, as you",
    "/api/relay/trigger": _SPEAKS + " (refused since oneengine-a)",
    "/api/relay/trigger/stream": _SPEAKS + " (refused since oneengine-a)",
    "/api/agent/v1/chat": _SPEAKS + " (refused since oneengine-a)",
    "/api/agent/v1/approve": _SPEAKS + " (refused since oneengine-a)",
    "/api/engine-rebuild/chat": _SPEAKS + "; its interaction_mode can raise the mode",
    "/api/engine-rebuild/answer-question": _SPEAKS,
    "/api/engine-rebuild/approve": _SPEAKS,
    "/api/engine-rebuild/auto/blocked": "lists blocks with the page's approve token (its read too)",
    "/api/engine-rebuild/auto/blocked/approve": _SPEAKS,
    "/api/engine-rebuild/revert/regenerate-execute": _SPEAKS,
    "/api/engine-rebuild/set-mode": _MODE,
    "/api/relay/state": _MODE,
    "/api/ide/state": _MODE + " (the IDE's saved session switches)",
    "/api/phonemode/on": "opens this IDE to your phone over the network",
    "/api/phonemode/off": _SETTING,
    "/api/phonemode/reset": _SETTING,
    "/api/project/open": "changes the folder the AI works in",
    "/api/project/switch": "changes the folder the AI works in",
    "/api/project/folders": "lists the PC's folders outside the project",
    "/api/project/mkdir": "makes a folder on the PC outside the project",
    "/api/engine-rebuild/a3-config": _SETTING,
    "/api/engine-rebuild/security-interaction": _SETTING,
    "/api/engine-rebuild/security-proposals/resolve": _SETTING,
    "/api/engine-rebuild/security-settings": _SETTING,
    "/api/engine-rebuild/grants/revoke": _SETTING,
    "/api/engine-rebuild/tool-timeouts": _SETTING,
    "/api/engine-rebuild/web-search-delegate": _SETTING,
    "/api/config": _SETTING + " (its read too: no method guessing)",
    "/api/config/key": _KEYS,
    "/api/config/soft_limit": _SETTING,
    "/api/customizations": _SETTING,
    "/api/user_rules_presets": _SKILLS,
    "/api/user_rules_presets/": _SKILLS,
    "/api/presets/apply": _SETTING,
    "/api/rag/config": _SETTING,
    "/api/rag/delete-key": _KEYS,
    "/api/agents/active": _SETTING,
    "/api/agents/manage": _SETTING,
    "/api/agents/reorder": _SETTING,
    "/api/chat-model-choice": _SETTING,
    "/api/agents/refresh-capabilities": "changes the model abilities the walls read",
    "/api/agents/delete-key": _KEYS,
    "/api/agents/detect-key": _KEYS,
    "/api/agents/probe-key": _KEYS,
    "/api/agents/share-key": _KEYS,
    "/api/agents/keys/add": _KEYS,
    "/api/agents/keys/check": _KEYS,
    "/api/agents/keys/remove": _KEYS,
    "/api/agents/keys/rename": _KEYS,
    "/api/agents/keys/replace": _KEYS,
    "/api/key-pools/": _KEYS,
    "/api/key-pools/add-key": _KEYS,
    "/api/key-pools/check": _KEYS,
    "/api/key-pools/create": _KEYS,
    "/api/key-pools/models": _KEYS,
    "/api/key-pools/rename": _KEYS,
    "/api/key-pools/reorder": _KEYS,
    # These call the provider with the saved keys (a key test that spends).
    "/api/engine-rebuild/agent-capabilities/live-models": _KEYS,
    "/api/engine-rebuild/agent-capabilities/verify-models": _KEYS,
    "/api/engine-rebuild/agent-capabilities/azure-deployments": _KEYS,
    "/api/mcp/env": _SKILLS,
    "/api/mcp/servers": _SKILLS,
    "/api/mcp/servers/": _SKILLS,
    "/api/skills/install": _SKILLS,
    "/api/skills/injection-mode": _SKILLS,
    "/api/skills/promote-to-file": _SKILLS,
    "/api/skills/quarantine/": _SKILLS,
    "/api/skills/quarantine/promote": _SKILLS,
    "/api/skills/registry/download": _SKILLS,
    "/api/skills/scan": _SKILLS + " (the scan's verdict decides what loads)",
    "/api/skills/scan-settings": _SKILLS,
    "/api/roles/active": _SKILLS,
    "/api/roles/manage": _SKILLS,
    "/api/roles/prompt": _SKILLS,
    "/api/sre-prompts/save": _SKILLS,
    "/api/sre-prompts/select": _SKILLS,
    "/api/sre-prompts/delete": _SKILLS,
    "/api/soul": _SKILLS,
    "/api/soul/rollback": _SKILLS,
    "/api/memories": _SKILLS,
    "/api/memories/undo": _SKILLS,
    "/api/learning": _SKILLS,
    "/api/learning/rollback": _SKILLS,
    "/api/dreams": _SKILLS,
    "/api/dreams/rollback": _SKILLS,
    # aimakeup: the soul, dreams and personality library the prompt is built from
    "/api/makeup/": _SKILLS,
    "/api/makeup/diary": _SETTING,  # the diary's switch and folder (aimakeup part c2)
    "/api/personalities": _SKILLS,
    "/api/personalities/": _SKILLS,
    # aimakeup-b1: the person's own system prompts, under ours or alone
    "/api/prompts": _SKILLS,
    "/api/prompts/": _SKILLS,
    # persona-b1: the person's personas, roles, personalities and their files, one row
    # per family (not "/api/persona/": the match drops a family's "/", and "/api/persona"
    # would then be read as the start of "/api/personalities"). routes/persona.py
    # ROUTE_HEADS lists the same families; tests/test_persona_b1.py holds them equal.
    "/api/persona/places": _FILES,
    "/api/persona/personas": _SKILLS,
    "/api/persona/roles": _SKILLS,
    "/api/persona/personalities": _SKILLS,
    "/api/persona/move": _SKILLS,
    "/api/persona/folders": _FILES,
    "/api/persona/home": _SETTING,
    "/api/persona/bind": _SKILLS,
    "/api/persona/undo": _SKILLS,
    "/api/persona/open": _FILES,
    "/api/persona/reveal": _RUNS,   # Show in folder opens the file manager on this PC
    "/api/persona/dryrun": _FILES,  # the move's dry run lists the person's files
    "/api/persona/file": _FILES,    # persona b2: the editor reads and saves a persona file
    # toolsfirst S3: the person's Stop for a background task (the AI has task_stop)
    "/api/work/": "stops a program the AI started, as your own Stop button does",
    "/api/work/stop": "stops a program the AI started, as your own Stop button does",
    "/api/identity": _SKILLS,
    "/api/identity/dreams": _SKILLS,
    "/api/identity/project": _SKILLS,
    "/api/identity/profiles/clone": _SKILLS,
    "/api/identity/profiles/create": _SKILLS,
    "/api/identity/profiles/document": _SKILLS,
    "/api/identity/profiles/import/apply": _SKILLS,
    "/api/identity/profiles/import/pick-source": _SKILLS,
    "/api/identity/profiles/import/preview": _SKILLS,
    "/api/files/write": _FILES,
    "/api/files/apply": _FILES,
    "/api/files/patch": _FILES,
    "/api/files/create": _FILES,
    "/api/files/rename": _FILES,
    "/api/files/delete": _FILES,
    "/api/files/copy": _FILES,
    "/api/files/read": _FILES + " (a key file too)",
    "/api/staging/accept": _FILES,
    "/api/staging/reject": _FILES,
    "/api/staging/restage": _FILES,
    "/api/track_edit": "writes what your Revert button will restore",
    "/api/cleanup/execute": _HISTORY,
    "/api/chats/delete": _HISTORY,
    "/api/context/summarize_now": _HISTORY,
    "/api/checkpoints/undo": _HISTORY,
    "/api/revert": _HISTORY,
    "/api/revert/preview": "under /api/revert, which is person-only",
    "/api/engine-rebuild/revert/last": _HISTORY,
    "/api/engine-rebuild/revert/execute": _HISTORY,
    "/api/engine-rebuild/revert/fork-and-rewind": _HISTORY,
    "/api/engine-rebuild/revert/delete-message": _HISTORY,
}

_READ = "reads only; changes nothing the person relies on"

#: Every other write route the server answers, with why the AI may reach it.
OPEN_ROUTES: dict[str, str] = {
    "/api/engine-rebuild/stop": "stops a running answer; it can only reduce what runs",
    "/api/agent/v1/stop": "stops a running answer; it can only reduce what runs",
    "/api/heartbeat/stop": "stops unattended runs; it can only reduce what runs",
    "/api/localvoice/cancel": "stops speech playing; it can only reduce what runs",
    "/api/localvoice/speak": "reads words aloud on this PC; widens nothing",
    "/api/localvoice/played": "marks speech as played; changes nothing",
    "/api/agent/v1/": "a dispatch prefix; every route under it is classed on its own",
    "/api/engine-rebuild/agent-capabilities/": "a dispatch prefix; every route under it is classed on its own",
    "/api/models/": "a dispatch prefix; every route under it is classed on its own",
    "/api/overtime/": "no write route answers today (handle_post answers nothing)",
    "/api/engine-rebuild/local-runtimes/detect": _READ,
    "/api/engine-rebuild/revert/preview": _READ,
    "/api/engine-rebuild/revert/regenerate-preview": _READ,
    "/api/engine-rebuild/revert/fork": "copies a chat into a new one; the original is untouched",
    "/api/models/refresh": "re-reads the model list a picker shows; widens nothing",
    "/api/models/seen": "marks models as seen in the picker; widens nothing",
    "/api/checkpoints/list": _READ,
    "/api/checkpoints/get": _READ,
    "/api/sre-prompts/list": _READ,
    "/api/sre-prompts/get": _READ,
    "/api/context/ai-preview": _READ,
    "/api/context/stats": _READ,
    "/api/security/evaluate": "asks the safety check about a command; " + _READ,
    "/api/chats": "creates an empty chat; sends nothing",
    "/api/chats/rename": "renames a chat; widens nothing",
    "/api/chat/dismiss-error": "hides an error line in a chat; widens nothing",
    "/api/chat-attachments": "keeps a dropped file's copy inside the project's attachment folder only",
    "/api/chat-attachments/check-path": _READ,
    "/api/upload_image": "stores a picture for the person's next message; sends nothing",
    "/api/snapshot": "keeps a backup copy of a file before an edit; widens nothing",
    "/api/artifact/toggle": "ticks a box in the chat's own plan file; widens nothing",
    "/api/project/ui-state": "saves the editor's open tabs for this project",
}

ALL_CLASSED_ROUTES: frozenset[str] = frozenset(PERSON_ONLY_ROUTES) | frozenset(OPEN_ROUTES)

#: A route under this prefix matches with any address: the namespace is this IDE's alone.
ANY_HOST_PREFIX = "/api/engine-rebuild"

_P_PATHS: frozenset[str] = frozenset(r.lower().rstrip("/") for r in PERSON_ONLY_ROUTES)
_P_LENGTHS: tuple[int, ...] = tuple(sorted({len(r) for r in _P_PATHS}))
# Every string prefix of every person-only route (for a prefix that cannot be read on).
_P_STARTS: frozenset[str] = frozenset(r[:i] for r in _P_PATHS for i in range(1, len(r) + 1))

_UNREADABLE_NEXT = frozenset("{[$\\`")
_UNRESERVED_HEX = re.compile(r"%([0-9a-fA-F]{2})")
_SCHEME_RE = re.compile(r"https?://", re.IGNORECASE)
_LOOPBACK_HOST_RE = re.compile(
    r"(?:^|[\s/\"'@(\[=,;])(?:localhost|127(?:\.\d{1,3}){1,3}|\[::1\]|::1|0\.0\.0\.0"
    r"|0(?::\d{1,5}|/))(?=$|[\s/:\"'\]),;?&#])",
    re.IGNORECASE,
)
_PORT_ADDR_RE = re.compile(r":\d{2,5}(?=/|[\s\"'])")
_PATH_CANDIDATE_RE = re.compile(r"/[A-Za-z0-9._~%/-]*")
# An authority whose port (or whole host) is a shell expansion: unreadable before it runs.
_UNREADABLE_AUTHORITY_RE = re.compile(r"https?://[^\s/'\"$`{%(]*[$`{%(]", re.IGNORECASE)
_UNREADABLE_PORT_RE = re.compile(
    r"(?:localhost|127(?:\.\d{1,3}){1,3}|\[[0-9a-f:.]*\]|0\.0\.0\.0|(?<![\w.])0):[$`{%(]",
    re.IGNORECASE,
)
_SCHEME_AUTH_RE = re.compile(r"(https?)://([^\s/'\"?#]*)", re.IGNORECASE)
# M1: every number written in the text, as a URL, curl, Python or PowerShell reads it:
# decimal with leading zeros, `_` between digits, and 0x / 0o / 0b literals.
_NUMBER_RE = re.compile(
    r"(?<![0-9_])(?:0[xX](?:_?[0-9a-fA-F])+|0[oO](?:_?[0-7])+|0[bB](?:_?[01])+|[0-9](?:_?[0-9])*)(?![0-9_])"
)
# The most significant digits a port (at most 65535) can have, per base.
_PORT_DIGITS = {16: 4, 8: 6, 2: 16, 10: 5}
_ANSI_C_RE = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.DOTALL)
_NESTED_SHELL_RE = re.compile(
    r"\b(?:sh|bash|zsh|dash|cmd(?:\.exe)?|powershell(?:\.exe)?|pwsh(?:\.exe)?)\b",
    re.IGNORECASE,
)
_SIMPLE_ESCAPES = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n",
                   "r": "\r", "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}


def _decode_unreserved(text: str) -> str:
    """Decode RFC 3986 percent-encoded unreserved ASCII chars (A-Z a-z 0-9 - . _ ~)."""
    def _sub(match: re.Match) -> str:
        ch = chr(int(match.group(1), 16))
        return ch if (ch.isascii() and ch.isalnum()) or ch in "-._~" else match.group(0)
    return _UNRESERVED_HEX.sub(_sub, text)


def _resolve_dot_segments(path: str) -> str:
    parts: list[str] = []
    for seg in path.split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if parts:
                parts.pop()
        else:
            parts.append(seg)
    return "/" + "/".join(parts)


def normalize_http_path(raw_path: str) -> str:
    """Normalise a path as an HTTP client does: strip query and fragment, decode
    unreserved %XX, collapse repeated slashes, resolve dot segments, drop a trailing
    slash. Lower case is NOT applied here (person_only_route_for does it)."""
    text = (raw_path or "").strip()
    if not text:
        return ""
    for sep in ("?", "#"):
        idx = text.find(sep)
        if idx != -1:
            text = text[:idx]
    text = _decode_unreserved(text)
    if not text.startswith("/"):
        text = "/" + text
    resolved = _resolve_dot_segments(text)
    return resolved.rstrip("/") or "/"


def strip_shell_quotes(text: str) -> str:
    """Collapse shell quote-splitting and single-character backslash / backtick escapes,
    so `'/api/engine-rebuild/'approve` and PowerShell `a`pprove` read as one word."""
    if not text:
        return ""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in ("'", '"'):
            i += 1
            continue
        if ch in ("`", "\\") and i + 1 < n and text[i + 1] not in (" ", "\t", "\r", "\n"):
            nxt = text[i + 1]
            if ch == "`" or nxt in ("/", "'", '"', ".", "-", "_") or nxt.isalnum():
                out.append(nxt)
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _decode_escapes(body: str) -> str:
    out: list[str] = []
    i, n = 0, len(body)
    while i < n:
        ch = body[i]
        if ch != "\\" or i + 1 >= n:
            out.append(ch)
            i += 1
            continue
        nxt = body[i + 1]
        if nxt in _SIMPLE_ESCAPES:
            out.append(_SIMPLE_ESCAPES[nxt])
            i += 2
            continue
        width, base, start = {"x": (2, 16, 2), "u": (4, 16, 2), "U": (8, 16, 2)}.get(nxt, (0, 0, 0))
        if not width and nxt in "01234567":
            width, base, start = 3, 8, 1
        if width:
            digits = ""
            j = i + start
            allowed = "0123456789abcdefABCDEF" if base == 16 else "01234567"
            while j < n and len(digits) < width and body[j] in allowed:
                digits += body[j]
                j += 1
            if digits:
                code = int(digits, base)
                out.append(chr(code) if code < 0x110000 else "")
                i = j
                continue
        if nxt == "c" and i + 2 < n:
            out.append(chr(ord(body[i + 2]) & 0x1F))
            i += 3
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def decode_ansi_c_quotes(text: str) -> str:
    """Decode bash $'...' strings ($'\\x2fapi' is `/api`); text without one is returned as is."""
    if not text or "$'" not in text:
        return text or ""
    return _ANSI_C_RE.sub(lambda m: _decode_escapes(m.group(1)), text)


def has_address(text: str) -> bool:
    """True when *text* names an http(s) URL, a loopback host spelling, or a port."""
    if not text:
        return False
    return bool(_SCHEME_RE.search(text) or _LOOPBACK_HOST_RE.search(text)
                or _PORT_ADDR_RE.search(text))


def _live_port() -> Optional[int]:
    """This server's bound port, from where server.py records it; None when unreadable."""
    try:
        from server.routes.shared_state import state
        port = int(getattr(state, "port", 0))
    except Exception:
        return None
    return port if 0 < port < 65536 else None


def _number_value(token: str) -> Optional[int]:
    """The value of one number as written (`08080`, `8_080`, `0x1f90`, `0o17620`), or
    None when it has more digits than any port can (never converts a huge number)."""
    digits = token.replace("_", "")
    base = 10
    if len(digits) > 1 and digits[0] == "0" and digits[1] in "xXoObB":
        base = {"x": 16, "o": 8, "b": 2}[digits[1].lower()]
        digits = digits[2:]
    digits = digits.lstrip("0") or "0"
    if len(digits) > _PORT_DIGITS[base]:
        return None
    return int(digits, base)


def _names_port_number(text: str, port: int) -> bool:
    """True when any number in *text*, read as a number, is *port* (M1)."""
    return any(_number_value(m.group(0)) == port for m in _NUMBER_RE.finditer(text))


def _has_unreadable_url_port(text: str) -> bool:
    """True when a URL's port is not a plain run of digits (`:8O80`, `:+8080`,
    `:8080.0`): the integer read cannot place it, so it fails closed."""
    for _scheme, authority in _SCHEME_AUTH_RE.findall(text):
        host = authority.rsplit("@", 1)[-1].rsplit("]", 1)[-1]
        if ":" in host:
            port_text = host.rsplit(":", 1)[-1]
            if port_text and not port_text.isdigit():
                return True
    return False


def names_this_server(text: str) -> bool:
    """True when *text* names this server's live port -- any number in it read as a
    number (leading zeros, `_`, hex, octal, binary) -- a port (or host) it cannot read
    before it runs, or a URL with no port whose scheme default is this server's port.
    With the live port unreadable, any address counts (fails closed)."""
    port = _live_port()
    if port is None:
        return has_address(text)
    if re.search(rf"(?<![0-9]){port}(?![0-9])", text) or _names_port_number(text, port):
        return True
    if _UNREADABLE_AUTHORITY_RE.search(text) or _UNREADABLE_PORT_RE.search(text) \
            or _has_unreadable_url_port(text):
        return True
    if port in (80, 443):
        for scheme, authority in _SCHEME_AUTH_RE.findall(text):
            host = authority.rsplit("]", 1)[-1]
            if ":" not in host and {"http": 80, "https": 443}[scheme.lower()] == port:
                return True
        if port == 80 and _LOOPBACK_HOST_RE.search(text):
            return True
    return False


def person_only_route_for(path: str) -> Optional[str]:
    """The person-only route *path* (already normalised) falls under, matched as the
    server dispatches: a string prefix, letter case ignored. None when it is open."""
    low = (path or "").lower()
    if not low:
        return None
    for size in _P_LENGTHS:
        if size > len(low):
            break
        if low[:size] in _P_PATHS:
            return low[:size]
    return None


def _candidate_paths(cand: str) -> list[str]:
    """`/...` spans inside one candidate: itself, the path after `//host`, and from `/api`."""
    paths = [cand]
    if cand.startswith("//"):
        slash = cand.find("/", 2)
        if slash != -1:
            paths.append(cand[slash:])
    api_idx = cand.lower().find("/api", 1)
    if api_idx > 0:
        paths.append(cand[api_idx:])
    return paths


def _address_holds(route: str, text: str, require_address: bool, memo: dict) -> bool:
    """Read each address question once per text (a long text naming many routes with
    no address must not rescan the whole text per route)."""
    if not require_address:
        return True
    key = "any" if route.startswith(ANY_HOST_PREFIX) else "this"
    if key not in memo:
        memo[key] = has_address(text) if key == "any" else names_this_server(text)
    return memo[key]


def _scan_variant(text: str, require_address: bool) -> Optional[str]:
    memo: dict = {}
    for match in _PATH_CANDIDATE_RE.finditer(text):
        cand = match.group(0)
        unreadable_next = text[match.end():match.end() + 1] in _UNREADABLE_NEXT
        for raw_path in _candidate_paths(cand):
            norm = normalize_http_path(raw_path)
            route = person_only_route_for(norm)
            if route is None and unreadable_next:
                partial = norm.lower()
                if partial in _P_STARTS or partial == "/":
                    route = partial + "..."
            if route is not None and _address_holds(route, text, require_address, memo):
                return route
    return None


def _variants(text: str) -> list[str]:
    """The text as written and as the shell would hand it on, every reading kept."""
    out: list[str] = []
    decoded = decode_ansi_c_quotes(text)
    for base in (text, decoded):
        for variant in (base, strip_shell_quotes(base), base.replace("\\", "/"),
                        strip_shell_quotes(base.replace("\\", "/"))):
            if variant not in out:
                out.append(variant)
    return out


def match_person_only_text(text: str, *, require_address: bool = True) -> Optional[str]:
    """The person-only route *text* names (with an address it reaches), else None.
    The whole text is read in every variant, never cut first."""
    if not text or not isinstance(text, str):
        return None
    for variant in _variants(text):
        hit = _scan_variant(variant, require_address)
        if hit is not None:
            return hit
    return None


def check_person_only_route(tool_name: str, params: Any, effect_set: Any = None) -> Optional[str]:
    """Inspect a tool call (a shell command, REPL code, a URL, or the effect set's argv);
    returns the person-only route it names, or None."""
    tname = (tool_name or "").strip().lower()
    p = params if isinstance(params, dict) else {}
    texts: list[str] = []
    if tname in ("web_fetch", "fetch_url"):
        url = p.get("url")
        return match_person_only_text(url) if isinstance(url, str) and url.strip() else None
    for key in ("command", "cmd", "code", "script", "url"):
        val = p.get(key)
        if isinstance(val, str) and val.strip():
            texts.append(val)
    spawn = (getattr(effect_set, "spawn_argv", ()) or ()) if effect_set is not None else ()
    if spawn:
        texts.append(" ".join(str(tok) for tok in spawn))
        if _NESTED_SHELL_RE.search(str(spawn[0])):
            texts.extend(tok for tok in spawn[1:] if isinstance(tok, str) and tok.strip())
    for text in texts:
        hit = match_person_only_text(text)
        if hit is not None:
            return hit
    return None
