"""
Rebuild Engine -- the Vertex lane and region a call takes (vertexpriority)
=========================================================================
Google throttles a project with little Vertex spend FIRST when its Standard
lane is busy (docs.cloud.google.com/vertex-ai/generative-ai/docs/standard-paygo:
usage tiers per organization, from 30 days of spend). Its Priority lane
(docs.cloud.google.com/vertex-ai/generative-ai/docs/priority-paygo, read
2026-11-18) has its own organization baselines, no tier and no ramp-up, and
costs more per token. A call asks for it with two headers.

``request_headers`` gives the Vertex bridge (``vertex_stream``) those headers
when BOTH hold: the model's OWN manifest row says ``vertex_priority`` (read
from the record-less capability view, MANIFEST layer only -- never assumed
from a neighbouring row, never a saved agent override, never a name list
here), and the setting ``vertex.priority_paygo`` is on. Otherwise it gives
nothing and the request is today's, byte for byte. It also notes, per
session, whether Priority was asked, so ``vertex_usage`` can say a Standard
answer was a downgrade.

``chosen_location`` is the region setting ``vertex.location`` (P7): a call
that would go to Google's global region goes to the ``us`` or ``eu``
multi-region instead when the setting names one the model's own row lists
(``vertex_regions``, from Google's locations page); a model that region does
not serve stays on global and the log says so. ``vertex_url.model_url`` calls
it, so every Vertex caller -- the IDE's chats and the loop's headless seats
(one bridge) -- builds the same URL.

The settings live in the loop's one settings list
(``tools/cc-relay/settings/settings-registry.json``) and the person's saved
values in the loop's own settings file (``settings.personal.json`` in the
relay's state folder, found by the loop's own rule: parity-tested against
``lib/config.py``, ``lib/state_home.py`` and ``lib/settings_store.py``). Both
are read on every call; anything unreadable, torn, expired or out of range is
the registry's default, and an unreadable registry is the code's own copy of
it (``DEFAULTS``, parity-tested). Nothing here ever raises into a send.

Plan: docs/PLANS/rebuild-engine/2026-11-18-vertexpriority-a-low-tier-project-still-gets-served.md
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

from server.engine_rebuild import vertex_usage
from server.engine_rebuild.capabilities import resolve
from server.engine_rebuild.capabilities.profile import Layer

_log = logging.getLogger(__name__)

PRIORITY_SETTING = "vertex.priority_paygo"
LOCATION_SETTING = "vertex.location"
# The value meaning "each model's own row decides" (global today).
LOCATION_FROM_ROW = "model"
LOCATION_CHOICES = (LOCATION_FROM_ROW, "global", "us", "eu")
# Used only when the registry cannot be read; a test pins them to it.
DEFAULTS = {PRIORITY_SETTING: True, LOCATION_SETTING: LOCATION_FROM_ROW}

# Google's two header names and values (priority-paygo page): the first asks
# for Priority, the second skips any Provisioned Throughput the
# organization holds.
PRIORITY_HEADERS = {
    "X-Vertex-AI-LLM-Shared-Request-Type": "priority",
    "X-Vertex-AI-LLM-Request-Type": "shared",
}

_REPO = Path(__file__).resolve().parents[2]
_RELAY = _REPO / "tools" / "cc-relay"
REGISTRY_PATH = _RELAY / "settings" / "settings-registry.json"
_CONFIG_PATH = _RELAY / "ccrelay.config.json"
STORE_NAME = "settings.personal.json"
STATE_HOME_ENV = "CC_RELAY_STATE_HOME"

_REGISTRY_LOCK = threading.Lock()
_REGISTRY_MEMO: dict[str, Any] = {"stamp": None, "defaults": {}}


# -- where the loop keeps the person's values --------------------------------

def _state_home() -> Path:
    """The loop's state folder rule (lib/state_home.py), restated."""
    env = os.environ.get(STATE_HOME_ENV)
    if env:
        return Path(env)
    home = os.path.expanduser("~")
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or home
    else:
        base = os.environ.get("XDG_STATE_HOME") or os.path.join(home, ".local", "state")
    return Path(base) / "cc-relay"


def _runtime_dir() -> Path:
    """The relay's runtime folder as lib/config.py resolves it: the config's
    own ``runtime_dir`` when it names one, else the state folder plus the
    project's slug."""
    try:
        raw = json.loads(_CONFIG_PATH.read_text(encoding="utf-8")).get("runtime_dir")
    except (OSError, ValueError, AttributeError):
        raw = None
    if isinstance(raw, str) and raw.strip():
        path = Path(os.path.expanduser(raw.strip()))
        return path if path.is_absolute() else _REPO / path
    slug = re.sub(r"[^a-z0-9]+", "-", _REPO.name.lower()).strip("-") or "project"
    return _state_home() / slug


def store_file() -> Path:
    """The loop's settings file the person's values are saved in."""
    return _runtime_dir() / STORE_NAME


# -- reading one setting ------------------------------------------------------

def _valid(name: str, value: Any) -> Any:
    """``value`` when it is allowed for setting ``name``, else None."""
    if name == PRIORITY_SETTING:
        return value if isinstance(value, bool) else None
    if name == LOCATION_SETTING and isinstance(value, str):
        word = value.strip().lower()
        return word if word in LOCATION_CHOICES else None
    return None


def _registry_default(name: str) -> Any:
    """The registry row's default, re-read when the file changes."""
    try:
        stat = REGISTRY_PATH.stat()
        stamp = (str(REGISTRY_PATH), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return DEFAULTS[name]
    with _REGISTRY_LOCK:
        if _REGISTRY_MEMO["stamp"] != stamp:
            found: dict[str, Any] = {}
            try:
                rows = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))["settings"]
                for row in rows:
                    if isinstance(row, dict) and row.get("name") in DEFAULTS:
                        found[row["name"]] = row.get("default")
            except (OSError, ValueError, KeyError, TypeError):
                found = {}
            _REGISTRY_MEMO.update(stamp=stamp, defaults=found)
        value = _REGISTRY_MEMO["defaults"].get(name)
    checked = _valid(name, value)
    return DEFAULTS[name] if checked is None else checked


def _expired(until: Any) -> bool:
    """True when a saved end time has passed or cannot be read."""
    if until is None:
        return False
    try:
        when = _dt.datetime.fromisoformat(until) if isinstance(until, str) else None
    except ValueError:
        return True
    if when is None or when.tzinfo is None:
        return True
    return when <= _dt.datetime.now(_dt.timezone.utc)


def setting(name: str) -> Any:
    """The value of ``name`` in force for this call. Never raises."""
    default = _registry_default(name)
    try:
        data = json.loads(store_file().read_text(encoding="utf-8"))
        entry = data["values"][name] if isinstance(data.get("values"), dict) else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return default
    if not isinstance(entry, dict) or "value" not in entry:
        return default
    value = _valid(name, entry["value"])
    if value is None or _expired(entry.get("until")):
        return default
    return value


# -- what the model's own row says --------------------------------------------

def _profile(model_id: str):
    """The record-less capability view of one Vertex model."""
    return resolve(model_id, {"provider": "vertex", "model": model_id})


def _own_row(profile, axis: str) -> bool:
    return (profile.provenance or {}).get(axis) is Layer.MANIFEST


def priority_listed(model_id: Any) -> bool:
    """True only when the model's own row says Google lists it for the
    Priority lane (a strict bool). Never raises."""
    if not isinstance(model_id, str) or not model_id.strip():
        return False
    try:
        profile = _profile(model_id.strip())
        return profile.vertex_priority is True and _own_row(profile, "vertex_priority")
    except Exception:  # noqa: BLE001 -- no row read = no header (the safe floor)
        return False


def served_regions(model_id: str) -> tuple[str, ...]:
    """The multi-regions besides global the model's own row lists."""
    try:
        profile = _profile(model_id.strip())
        regions = profile.vertex_regions
        if not _own_row(profile, "vertex_regions") or not isinstance(regions, (list, tuple)):
            return ()
        return tuple(r for r in regions if isinstance(r, str))
    except Exception:  # noqa: BLE001 -- unknown = served nowhere else
        return ()


def request_headers(context: Any) -> dict[str, str]:
    """The extra headers for one Vertex call (``{}`` = today's request).

    Vertex only: a context routed anywhere else never gets them."""
    asked = False
    try:
        from server.engine_rebuild.model_router import Provider  # local: no cycle
        config = context.model_config
        asked = (config.provider is Provider.VERTEX
                 and setting(PRIORITY_SETTING) is True
                 and priority_listed(config.model_id))
    except Exception:  # noqa: BLE001 -- never break the send
        asked = False
    vertex_usage.note_lane(context, asked)
    return dict(PRIORITY_HEADERS) if asked else {}


# -- the region ---------------------------------------------------------------

def not_served_words(display: str, choice: str) -> str:
    return (f"{display} is not served in Google's {choice} region, so it was "
            "sent to Google's global region.")


def chosen_location(model_id: str, location: str) -> str:
    """Where a call the row sends to ``location`` goes. Only a global call
    moves, and only to a region the model's own row lists."""
    if location != "global":
        return location
    choice = setting(LOCATION_SETTING)
    if choice in (LOCATION_FROM_ROW, "global"):
        return location
    if choice in served_regions(model_id):
        return choice
    from server.engine_rebuild.vertex_url import model_display  # local: no cycle
    _log.info(not_served_words(model_display(model_id), choice))
    return location


# -- the words the person sees ------------------------------------------------

def priority_words(on: bool) -> str:
    return ("Priority lane: on (costs more per token than Standard)" if on
            else "Priority lane: off (Standard lane only)")


_LOCATION_WORDS = {
    LOCATION_FROM_ROW: "each model's own (global today)",
    "global": "global (Google picks a region with room per call)",
    "us": "us (one region pool; keeps the cache in one place)",
    "eu": "eu (one region pool; keeps the cache in one place)",
}


def location_words(choice: str) -> str:
    return "Vertex region: " + _LOCATION_WORDS.get(choice, str(choice))
