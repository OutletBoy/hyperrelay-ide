"""Write-time validation for the Epic B agent-record capability fields.

Epic B Slice B2 added two placeholder fields to the agent record --
``capability_overrides`` (the L1 user-declaration block, spec Sec 6) and
``detection`` (the add-flow provider-detection metadata, spec Sec 8). Both
shipped pass-through with NO write-time bound. B5 is the first NON-EMPTY writer
(the add flow persists ``detection``, and the capabilities UI can persist L1
overrides), so the bound lands here (DESIGN-REFRESH ADDENDUM R4).

This module is a PURE validator: no I/O (keypool-b1: the pool rules read the
roster the manager passes in, never the file). ``agent_manager``
imports ``validate_capability_fields`` and calls it BEFORE persisting in both
``add_agent`` and ``update_agent``; on ``(False, msg)`` the caller returns that
tuple directly (matching each method's existing ``(False, msg)`` failure
convention). It lives in its own module because ``agent_manager.py`` is already
~1.9x the Section 9 hard ceiling -- the Section 9 EXTRACTION MANDATE forbids
growing it, so new record-validation logic goes here.

Axis names + classes are the single source in
``server.engine_rebuild.capabilities.profile`` (spec Sec 5): AXIS_CLASSES is the
registration point, and the WIDENABLE declared type is read off the
CapabilityProfile dataclass defaults, so adding an axis to the schema extends
this validator for free.
"""
from __future__ import annotations

import json
from dataclasses import fields
from typing import Any, Optional, Tuple

from server.engine_rebuild.vertex_url import VertexRouteError, clean_project
from server.engine_rebuild.capabilities.profile import (
    AXIS_CLASSES,
    AxisClass,
    CapabilityProfile,
)


__all__ = ["validate_capability_fields"]


# detection = {provider: str, statuses: {provider: int}, timestamp: str} plus
# forward-compat extras. statuses is a small fixed provider->status-code map, so
# a serialized blob larger than this ceiling is a bug or an injection vector
# (spec Sec 6 authoritative-input hygiene; DESIGN-REFRESH ADDENDUM R4).
_DETECTION_MAX_BYTES = 4096


# axis name -> declared Python type, read off the CapabilityProfile dataclass
# defaults (every axis field carries a concrete default, so type(default) is the
# declared type). Single source: adding an axis to the schema updates this map
# with no edit here. ``from __future__ import annotations`` stringifies the
# annotations but leaves the default VALUES intact, so type(default) is reliable.
_WIDENABLE_TYPE: dict[str, type] = {
    f.name: type(f.default)
    for f in fields(CapabilityProfile)
    if f.name in AXIS_CLASSES
}


def _value_is_class_legal(axis: str, value: Any) -> bool:
    """Type-check a single override value against its axis class + declared type.

    AUTHORITATIVE axes accept only ``bool`` (the offer is provider-decided at
    merge; a user value is a declaration, never a widen -- but it must still be a
    boolean). WIDENABLE axes accept their declared type. JSON transport shapes:
    a tuple axis arrives as a list; a ``float | None`` axis (temperature_max)
    admits None. ``bool`` is a subclass of ``int`` in Python, so int/float axes
    reject booleans explicitly to avoid a silent widening of an int knob.
    """
    if AXIS_CLASSES[axis] is AxisClass.AUTHORITATIVE:
        return isinstance(value, bool)

    declared = _WIDENABLE_TYPE.get(axis)
    if declared is bool:
        return isinstance(value, bool)
    if declared is int:
        return isinstance(value, int) and not isinstance(value, bool)
    if declared is float:
        # temperature_max is ``float | None``; accept numeric or None
        return value is None or (
            isinstance(value, (int, float)) and not isinstance(value, bool)
        )
    if declared is str:
        return isinstance(value, str)
    if declared is tuple:
        return isinstance(value, (list, tuple))
    return False


def validate_capability_fields(agent_data: dict) -> Tuple[bool, str]:
    """Validate the B2 capability fields on an add/update payload.

    Returns ``(True, "")`` when both fields are absent, empty, or well-formed;
    ``(False, message)`` on the first violation. Absent fields are legal (the
    add flow may omit either).
    """
    overrides = agent_data.get("capability_overrides")
    if overrides is not None:
        if not isinstance(overrides, dict):
            return False, "capability_overrides must be an object"
        for axis, value in overrides.items():
            if axis not in AXIS_CLASSES:
                return False, f"Unknown capability axis '{axis}'"
            if axis == "vertex_location":  # argonglobal minor 10: Google decides, not an agent
                return False, "Where Google serves a model cannot be changed per agent"
            if not _value_is_class_legal(axis, value):
                return False, f"Illegal value for capability axis '{axis}'"

    detection = agent_data.get("detection")
    if detection is not None:
        if not isinstance(detection, dict):
            return False, "detection must be an object"
        try:
            size = len(json.dumps(detection).encode("utf-8"))
        except (TypeError, ValueError):
            return False, "detection is not JSON-serializable"
        if size > _DETECTION_MAX_BYTES:
            return (
                False,
                f"detection metadata too large ({size} bytes; "
                f"max {_DETECTION_MAX_BYTES})",
            )
        # Lenient shape check on the KNOWN keys -- reject wrong types, tolerate
        # absent (the add flow may omit any). Unknown extra keys are tolerated
        # (forward-compat) but already counted toward the size cap above.
        provider = detection.get("provider")
        if provider is not None and not isinstance(provider, str):
            return False, "detection.provider must be a string"
        statuses = detection.get("statuses")
        if statuses is not None:
            if not isinstance(statuses, dict):
                return False, "detection.statuses must be an object"
            for key, code in statuses.items():
                if (
                    not isinstance(key, str)
                    or not isinstance(code, int)
                    or isinstance(code, bool)
                ):
                    return (
                        False,
                        "detection.statuses must map provider names to "
                        "integer status codes",
                    )
        timestamp = detection.get("timestamp")
        if timestamp is not None and not isinstance(timestamp, str):
            return False, "detection.timestamp must be a string"

    # argonglobal: a Google Cloud project id, checked on add AND update, so a
    # project number or any other shape is never stored.
    try:
        vertex_project_field(agent_data)
    except VertexRouteError as exc:
        return False, exc.message

    return True, ""


def checked_record_fields(agent_data: dict, roster: Any = None,
                          current: Optional[dict] = None) -> Tuple[bool, str]:
    """:func:`validate_capability_fields`, then the payload's
    ``vertex_project`` (when present) is stored trimmed and lower-cased in
    place -- the one call ``add_agent`` and ``update_agent`` make before
    persisting (argonglobal; ``agent_manager`` is over its size limit).
    With ``roster`` (the manager's, in memory -- no I/O here) the key-pool
    choice is checked too (:func:`pool_choice_problem`); ``current`` is the
    record an update changes, ``None`` for an add."""
    ok, msg = validate_capability_fields(agent_data)
    if ok:
        agent_data.update(vertex_project_field(agent_data))
    if ok and roster is not None:
        msg = pool_choice_problem(agent_data, roster, current)
        ok = not msg
    return ok, msg


# ---------------------------------------------------------------------------
# keypool-b1 (fold 2): add_agent's required fields and saved-field list, moved
# out of agent_manager (sec-9: extract the touched logic), and the pool rules.
# ---------------------------------------------------------------------------

POOL_AND_KEY = "Choose a key or a key pool for this model, not both."
POOL_GONE_ON_SAVE = "That key pool is no longer saved. Choose another key or pool."


def missing_field(agent_data: dict) -> str:
    """``"Missing required field: <name>"`` or ``""``. A key pool satisfies
    the key requirement (decision 3); keyless providers need no key."""
    from server.key_pool_store import pool_id_of
    from server.routes.stream_request_parser import NO_SAVED_KEY_PROVIDERS
    provider = agent_data.get("provider")
    needs_key = provider not in NO_SAVED_KEY_PROVIDERS and not pool_id_of(agent_data)
    for name in ("id", "name", "provider", "model") + (("api_key",) if needs_key else ()):
        if not agent_data.get(name):
            return f"Missing required field: {name}"
    return ""


def saved_record(agent_data: dict, slug: str, parameters: dict, default_base_url: str) -> dict:
    """The record ``add_agent`` saves: a fixed list of fields, so nothing a
    request adds by itself is stored. A pool model names its pool and holds
    no key of its own."""
    from server.key_pool_store import AGENT_POOL_FIELD, pool_id_of
    record = {
        "id": agent_data["id"],
        "name": agent_data["name"],
        "slug": slug,  # Dynamic Relay Tag
        "provider": agent_data["provider"],
        "model": agent_data["model"],
        "api_key": agent_data.get("api_key", ""),
        "identity_profile_id": agent_data["identity_profile_id"],
        "base_url": agent_data.get("base_url", default_base_url),
        "color": agent_data.get("color", "text-gray-400"),
        "bg_color": agent_data.get("bg_color", "bg-gray-500"),
        "icon": agent_data.get("icon", "fa-robot"),
        "enabled": agent_data.get("enabled", True),
        "parameters": parameters,
        "capability_overrides": agent_data.get("capability_overrides", {}),
        "detection": agent_data.get("detection", {}),
        **vertex_project_field(agent_data),  # argonglobal: the checked Google Cloud project id
    }
    if pool_id_of(agent_data):
        record[AGENT_POOL_FIELD], record["api_key"] = pool_id_of(agent_data), ""
    return record


def _leave_needs_key(roster: Any, current: dict, agent_data: dict) -> str:
    """Leaving a pool with no real key (an empty field, or the masked key an
    old form sends back): refused in words that say what to do, so the model
    is never saved with no key at all (fix round 1, CQ 4). A move to a
    provider that needs no key is the one exception; the pool's filled key
    is never kept as the model's own."""
    from server.key_pool_store import find_pool, pool_id_of, pool_label
    from server.routes.stream_request_parser import NO_SAVED_KEY_PROVIDERS
    provider = dict(current, **agent_data).get("provider")
    if provider in NO_SAVED_KEY_PROVIDERS:
        agent_data["api_key"] = ""
        return ""
    pool = find_pool(roster, pool_id_of(current))
    where = "the pool %s" % pool_label(pool) if pool else "its key pool"
    return "To move this model off %s, paste a key or choose a saved key." % where


def _typed_key(value: Any) -> bool:
    """A real key in the payload -- not the masked preview, ``"Not set"`` or
    an empty field an old form sends back for a key it never saw."""
    return isinstance(value, str) and bool(value.strip()) and "***" not in value and value != "Not set"


def _pools_own_key(roster: Any, current: Optional[dict], key: str) -> bool:
    """The key a pool model already reads (its filled key, or any key of its
    pool) -- an old form sending it back is not a new key."""
    from server.api_key_store import fingerprint
    from server.key_pool_store import find_pool, member_ids, pool_id_of
    if not current or not pool_id_of(current):
        return False
    pool = find_pool(roster, pool_id_of(current))
    return key == current.get("api_key") or bool(pool and fingerprint(key.strip()) in member_ids(pool))


def pool_choice_problem(agent_data: dict, roster: Any, current: Optional[dict] = None) -> str:
    """The key-pool rules for a save (decision 2, fold 5); ``""`` when the
    save may go ahead. Mutates ``agent_data`` so the record saved is right:

    * ``api_key_pool: "<id>"`` picks a pool -- it must exist and be of the
      model's provider; a real key in the same save is refused;
    * ``api_key_pool: ""`` leaves the pool for the real key in the same
      save; with no real key it is refused in plain words;
    * no ``api_key_pool`` on a pool model keeps the pool: the masked or
      filled key an old form sends back is ignored, a NEW real key is
      refused in words that say how to switch."""
    from server.api_key_store import _agent_provider
    from server.key_pool_store import AGENT_POOL_FIELD, find_pool, pool_id_of, pool_label, pool_misfit
    key = agent_data.get("api_key")
    typed = _typed_key(key) and not _pools_own_key(roster, current, key)
    if AGENT_POOL_FIELD in agent_data:
        wanted = agent_data.get(AGENT_POOL_FIELD)
        if wanted is not None and not isinstance(wanted, str):
            return "Choose a key pool from the list."
        if not (wanted or "").strip():   # leaving a pool, or none picked
            if current is None:
                agent_data.pop(AGENT_POOL_FIELD)
            elif pool_id_of(current) and not _typed_key(key):
                return _leave_needs_key(roster, current, agent_data)
            return ""
        pool = find_pool(roster, wanted)
        if pool is None:
            return POOL_GONE_ON_SAVE
        if typed:
            return POOL_AND_KEY
        merged = dict(current or {}, **agent_data)
        misfit = pool_misfit(pool, _agent_provider(merged), merged.get("name") or "")
        if misfit:
            return misfit
        agent_data[AGENT_POOL_FIELD], agent_data["api_key"] = str(pool.get("id")), ""
        return ""
    if not current or not pool_id_of(current):
        return ""
    pool = find_pool(roster, pool_id_of(current))
    if typed and pool is None:   # its pool is gone: the new key takes over
        agent_data[AGENT_POOL_FIELD] = ""
        return ""
    if typed:
        return "This model uses the pool %s; choose a single key to switch." % pool_label(pool)
    agent_data.pop("api_key", None)   # the old form's masked or filled key: the pool stays
    merged = dict(current, **agent_data)
    misfit = pool_misfit(pool, _agent_provider(merged), merged.get("name") or "") if pool else None
    return misfit or ""


def vertex_project_field(agent_data: dict) -> dict:
    """``{"vertex_project": <id trimmed, lower-cased>}`` when the payload
    names one (``""`` clears it), else ``{}`` (argonglobal). Raises
    ``VertexRouteError`` for a value that is not a project id."""
    if "vertex_project" not in agent_data:
        return {}
    return {"vertex_project": clean_project(agent_data.get("vertex_project"))}
