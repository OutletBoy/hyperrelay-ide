"""config_write_guard.py -- the ONE rule for AI-driven config-tool writes (configguard).

The config tool lets the model change HyperRelay settings in relay/config.json.
ADR-058 clarification 4 (LA verbatim: "we CANNOT allow the llms to be able to
toggle these on there own EVER") puts the safety switches out of its reach, and the
saved keys are out of its reach too. This module is the single place that rule
lives. All three doors call it:

  1. ``permission_engine.PermissionEngine.check_permission`` -- the hard BLOCK,
     before the allowlist and before any mode promotion;
  2. ``tool_dispatcher._is_safety_surface_block`` -- so the refusal the model sees
     stays rule-blind;
  3. ``tools/config_tool.ConfigTool._execute_write`` -- the last check, made
     against the file as it is at the moment of the write.

THE RULE. A config write is refused when

  a. its path EQUALS, CONTAINS (is an ancestor of) or SITS INSIDE a protected
     section. The sections come from ``permission_engine._PROTECTED_CONFIG_PREFIXES``,
     read at CALL time: one list, no copy here. Names are compared with surrounding
     spaces removed and letter case ignored. The config reader is case-sensitive
     today, so "Security" is a different key to it -- refused anyway, because no
     real setting is named that way and a later reader that normalises keys would
     turn such a write into live safety state;
  b. any name on its path is a GUARDED name: a saved secret
     (``credential_scrubber.is_credential_key`` -- the one recogniser the mask and
     the Settings screen use too) or an address a request is sent to
     (``is_routing_key``: base_url, endpoint, api_base, host, proxy ... -- change
     it and the next call sends the saved key to whoever the AI named). A name
     ending in ``tokens`` is judged by its values instead
     (``credential_scrubber.is_secret_setting``): a number is a count the AI
     may change (``max_tokens``), anything else is saved tokens
     (``github_tokens``), and a count may not replace them; or
  c. the write would change, add, remove or mask any guarded name anywhere
     inside the value that sits at that path now, or inside the new value.
     Values are compared as canonical JSON, so writing the masked copy the read
     path showed back over the real key is a change and is refused, and a write
     that leaves every guarded value byte-identical is allowed.

When the current file cannot be read (``current`` is ``UNKNOWN``) rule (c) can only
see the new value: any guarded name in it refuses. The tool door always reads the
file, so a removal the engine could not see is still refused at the write.

The protected sections also hold who may control the IDE from outside and what it
starts on its own (the remote chat bridge, the add-on servers it launches); see
the tuple's comment in permission_engine.py.

WHAT THE MODEL SEES. Nothing from this module. Every door that refuses answers the
model with ``tool_dispatcher.SAFETY_WRITE_REFUSAL_MESSAGE`` (rule-blind by design,
e2-s1 / census C5): a refusal that says where the switch lives is a script for an
injected model to ask the person to flip it. ``PERSON_REFUSAL`` is the user-side
note only.
"""
from __future__ import annotations

import json
import os
from typing import Any, Optional

# Imported as a module and looked up at CALL time, so the guard can never drift
# from the recogniser the mask and the Settings screen use (a parity test swaps it).
from server.engine_rebuild.utils import credential_scrubber

__all__ = [
    "PERSON_REFUSAL",
    "UNKNOWN",
    "config_file_path",
    "current_value",
    "engine_block",
    "is_routing_key",
    "load_config",
    "malformed_path_reason",
    "params_refusal",
    "refusal_reason",
]

# The user-side words for a refusal. Shown to the PERSON in the safety notice; never
# returned to the model (see the module docstring).
PERSON_REFUSAL = (
    "The AI tried to change one of HyperRelay's safety settings or saved keys, and "
    "it was stopped. HyperRelay's safety settings and saved keys can only be changed "
    "by you in Settings."
)


class _Unknown:
    """Sentinel: the value currently at the path could not be read."""

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "UNKNOWN"


UNKNOWN: Any = _Unknown()
_ABSENT = object()


def config_file_path(working_dir: str) -> str:
    """Where the config tool reads and writes: HYPERRELAY_CONFIG_PATH, else
    <working_dir>/relay/config.json. The single source for every door."""
    env_override = os.environ.get("HYPERRELAY_CONFIG_PATH")
    if env_override:
        return env_override
    return os.path.join(working_dir or "", "relay", "config.json")


def load_config(working_dir: str) -> Optional[dict]:
    """The config as a dict, or None when it is missing, unreadable, or not an object.
    Never raises."""
    try:
        with open(config_file_path(working_dir), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def malformed_path_reason(field_path: Any) -> Optional[str]:
    """A plain explanation when ``field_path`` is not a usable dotted path, else None.
    Used by the tool's validate step so a mistyped path is explained, not written as
    a junk key."""
    example = "names joined by dots, like 'summarizer.enabled'"
    if not isinstance(field_path, str) or not field_path:
        return f"parameter 'field_path' must be a setting name made of {example}"
    for part in field_path.split("."):
        if not part:
            return (
                f"field_path {field_path!r} has an empty name in it; use {example}"
            )
        if part != part.strip():
            return (
                f"field_path {field_path!r} has spaces around a name; use {example}"
            )
    return None


def _norm(segment: str) -> str:
    return segment.strip().casefold()


def _protected_sections() -> list[tuple[str, ...]]:
    # Read at call time so a new prefix added to the canonical tuple is covered
    # here the moment it lands (and a test can inject one).
    from server.engine_rebuild import permission_engine as _pe

    sections = []
    for prefix in _pe._PROTECTED_CONFIG_PREFIXES:
        segs = tuple(_norm(s) for s in str(prefix).split(".") if s.strip())
        if segs:
            sections.append(segs)
    return sections


def _touches_protected_section(field_path: str) -> bool:
    write = tuple(_norm(s) for s in field_path.split("."))
    for section in _protected_sections():
        n = min(len(write), len(section))
        if write[:n] == section[:n]:
            return True   # equal, ancestor (contains), or inside
    return False


# The last word(s) of a name that says where a request is sent. Closed set by
# kind: a URL or address, a host, a proxy -- every spelling folds to these words.
_ROUTING_LAST_WORDS = frozenset({
    "url", "urls", "uri", "uris", "endpoint", "endpoints", "host", "hosts",
    "hostname", "proxy", "proxies", "baseurl", "apibase", "apiurl",
})


def is_routing_key(name: Any) -> bool:
    """True when a setting NAME holds an address a request is sent to (base_url,
    baseUrl, api_base, endpoint, proxy_url, host ...). Words as the key recogniser
    splits them (``credential_scrubber.setting_name_words``)."""
    words = credential_scrubber.setting_name_words(name)
    if not words:
        return False
    return words[-1] in _ROUTING_LAST_WORDS or words[-2:] == ("api", "base")


def _is_guarded_name(name: Any) -> bool:
    if not isinstance(name, str):
        return False
    return credential_scrubber.is_credential_key(name) or is_routing_key(name)


def _is_guarded_entry(name: Any, value: Any) -> bool:
    """A guarded name with its value in hand: a ``tokens`` name is guarded only
    when it holds secrets, not a count (``credential_scrubber.is_secret_setting``)."""
    if not isinstance(name, str):
        return False
    return credential_scrubber.is_secret_setting(name, value) or is_routing_key(name)


def _holds_secrets(value: Any) -> bool:
    """For the value at a ``tokens`` path: anything but a count, read or unread."""
    return value is not _ABSENT and value is not UNKNOWN and (
        not credential_scrubber.is_count_value(value))


def _names_guarded(field_path: str, value: Any = _ABSENT, current: Any = UNKNOWN) -> bool:
    """Does a name on the path guard the write? A ``tokens`` name is judged by
    the values: a path THROUGH it reaches inside a list or object of secrets;
    AT it, the new value and the one there now must both be counts."""
    parts = [part.strip() for part in field_path.split(".")]
    for index, part in enumerate(parts):
        if credential_scrubber.names_a_count(part):
            if index < len(parts) - 1 or _holds_secrets(value) or _holds_secrets(current):
                return True
        elif _is_guarded_name(part):
            return True
    return False


def _guarded_leaves(node: Any, base: tuple = ()) -> dict[tuple, str]:
    """Every guarded name under ``node`` (a saved secret or a send-to address), by
    its path, mapped to its value as canonical JSON (so 1 and true, or key order,
    never read as equal by accident). A list or object under such a name is one
    value. Iterative, so a very deep value cannot exhaust the stack mid-check."""
    found: dict[tuple, str] = {}
    stack = [(node, base)]
    while stack:
        current, path = stack.pop()
        if isinstance(current, dict):
            for key, child in current.items():
                if _is_guarded_entry(key, child):
                    found[path + (key,)] = json.dumps(child, sort_keys=True, default=repr)
                else:
                    stack.append((child, path + (key,)))
        elif isinstance(current, list):
            stack.extend((child, path + (i,)) for i, child in enumerate(current))
    return found


def current_value(config: Optional[dict], field_path: str) -> Any:
    """The value at ``field_path`` in ``config`` exactly as the tool addresses it
    (raw keys, split on dots). UNKNOWN when the config is None; absent -> no value."""
    if config is None:
        return UNKNOWN
    node: Any = config
    for key in field_path.split("."):
        if not isinstance(node, dict) or key not in node:
            return _ABSENT
        node = node[key]
    return node


def refusal_reason(
    field_path: Any,
    value: Any = _ABSENT,
    *,
    current: Any = UNKNOWN,
) -> Optional[str]:
    """Why this config write must be refused, or None when it may proceed.

    ``value`` is the new value (omit when the call carries none -- such a call
    cannot run, and only the path rules apply). ``current`` is the value now at the
    path (``current_value``), or UNKNOWN. The reason is for the audit stream and
    the tests; it is never shown to the model. FAIL-CLOSED: a value that cannot be
    checked (too deep to serialise, say) is refused, never waved through."""
    try:
        return _refusal_reason(field_path, value, current)
    except Exception as exc:  # noqa: BLE001 -- any failure to check is a refusal
        return f"config write could not be checked ({type(exc).__name__}); refused"


def _refusal_reason(field_path: Any, value: Any, current: Any) -> Optional[str]:
    if not isinstance(field_path, str):
        return None   # not a path at all: the tool's validate step refuses it
    if _touches_protected_section(field_path):
        return f"config write at {field_path!r} touches a protected safety section"
    if _names_guarded(field_path, value, current):
        return f"config write at {field_path!r} names a saved key or a send-to address"
    if value is _ABSENT:
        return None
    new_leaves = _guarded_leaves(value)
    if current is UNKNOWN:
        if new_leaves:
            return (
                f"config write at {field_path!r} carries a saved key or send-to "
                "address and the current value could not be read to prove it unchanged"
            )
        return None
    old_leaves = {} if current is _ABSENT else _guarded_leaves(current)
    if old_leaves != new_leaves:
        return (
            f"config write at {field_path!r} would change, add, remove or mask a "
            "saved key or send-to address"
        )
    return None


def params_refusal(params: Any, working_dir: str) -> Optional[str]:
    """``refusal_reason`` for a config-tool call's params, reading the current value
    from the config file under ``working_dir``. None for reads and for anything that
    is not a write."""
    if not isinstance(params, dict) or params.get("action") != "write":
        return None
    field_path = params.get("field_path")
    if not isinstance(field_path, str):
        return None
    value = params["value"] if "value" in params else _ABSENT
    current = UNKNOWN
    try:
        if value is not _ABSENT and not _touches_protected_section(field_path):
            current = current_value(load_config(working_dir), field_path)
    except Exception:  # noqa: BLE001 -- unreadable current value = UNKNOWN (stricter)
        current = UNKNOWN
    return refusal_reason(field_path, value, current=current)


def engine_block(params: Any, workspace_root: str, session_id: str = ""):
    """Door 1: the permission engine's decision for a config-tool call -- a BLOCK
    (never a card: a card can be requested by an injected model and waved through by
    a tired person) plus the note to the person, or None to classify as usual."""
    reason = params_refusal(params, workspace_root)
    if reason is None:
        return None
    from server.engine_rebuild import permission_engine as _pe

    _pe._notice("protected_path", session_id, PERSON_REFUSAL)
    return _pe.PermissionDecision(
        tier=_pe.PermissionTier.BLOCK,
        reason=f"{reason} -- only the person, in Settings, can change it",
    )
