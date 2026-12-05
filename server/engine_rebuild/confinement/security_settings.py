"""security_settings.py -- the persisted security POSTURE store (e2 design §5 R-5;
KICKOFF contract 1).

Three enforcement knobs plus the assist-toggle state live here, in ONE protected
file (``security_settings.json``, relay dir) written ONLY by the consent-gated
route in ``server/routes/engine_rebuild_security_settings.py``. A3-scoped state
(``disabled_classes``) stays in ``a3_overseer.json`` -- one file per owner, both
protected, no third store and nothing in the agent-reachable ``config.json``.

WHAT THE THREE KNOBS DO -- and the ONE property that governs all of them:

  * ``out_of_workspace_write_block`` -- the reach card becomes a hard BLOCK.
  * ``egress_posture``               -- normal | pointed_only | off.
  * ``read_confinement``             -- model-tool reads confined to the workspace.

**SUBTRACT-ONLY, and it is a tested invariant rather than a slogan (rider 1).**
Every knob strictly NARROWS: anything that proceeds with a knob at its stricter
setting also proceeds with it at its default. A knob that widens anything is a
defect by definition, and each one carries a test asserting exactly that inclusion.
Consequently every knob is consumed at an EXISTING decision point -- the reach
verdict, the egress verdict, the file-tool path validation -- and none of them
introduces a new decision path that could disagree with the floor.

TOOL-CLASS SCOPE (census standing truths 1-4; state it in every claim, never
absolutize): these knobs govern INSPECTABLE tools -- file tools, and shell
commands whose effects the resolver could extract. Code executed inside an opaque
interpreter (``repl``, a shell line whose effects did not resolve) is NOT reached
by an app-level path or host gate; that is definitional, not a bug. Opaque WRITES
are covered after the fact by the protected-surface restore net
(``protected_integrity``); opaque READS and raw sockets close only at the T2
OS-level rung. So: "confines reads by the inspectable tools", never "blocks all
reads"; "refuses model-tool egress", never "no network access".

WHAT THIS SLICE DOES **NOT** WIRE (stated here because a store that holds a field
reads as a field that does something):
  * The five assist fields (``web_fetch_allowlist``, ``reach_cards``, ``key_scrub``,
    ``shadow_snapshots``, ``audit_log``) are PERSISTED ONLY. No enforcement point
    consults them at this commit. The five protections they name are all SHIPPED
    and RUNNING unconditionally -- what does not exist yet is the SWITCH. (Census
    standing truth 11: name the unshipped switch, never the shipped protection.)
  * ``lockdown`` / ``lockdown_snapshot`` are the e2-s4 preset's state; this slice
    stores and returns them and consults neither.

FAIL DIRECTION, chosen deliberately: an absent, corrupt, or partially-garbage file
reads as the DECLARED DEFAULTS and never raises. The assists therefore fail ON,
and the three posture knobs fail to today's shipped behaviour rather than to
maximum strictness. That is the safe direction here precisely BECAUSE the knobs
are additive: the deterministic floor (secret paths, system roots, the protected
surface, the reach card, the egress allowlist) is untouched by all of them, so
failing to the default is failing to a guarded state -- whereas failing a posture
knob CLOSED would let one unreadable byte lock a user out of their own filesystem
or network, with no way to fix it except editing the file the failure just made
unreadable. Tamper of the file itself is answered by the restore net, not by the
read path.

Persistence mirrors ``a3_config`` + the grant store: one small JSON file, written
atomically (tmp then replace) so a crash mid-write can never leave the live file
truncated -- a truncated posture store reads as the defaults, i.e. silently
discards every knob the user set.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Optional

_log = logging.getLogger(__name__)

__all__ = [
    "SECURITY_SETTINGS_FILENAME",
    "EGRESS_NORMAL",
    "EGRESS_POINTED_ONLY",
    "EGRESS_OFF",
    "VALID_EGRESS_POSTURES",
    "SecuritySettings",
    "load_security_settings",
    "save_security_settings",
    "plan_settings_change",
    "live_settings",
    "settings_path",
]

# The ONE place this filename is spelled. ``protected_paths`` imports it rather
# than repeating the literal, so the protected-surface registration cannot drift
# from the store (census E6 is about the file being protected AT ALL; this is
# about it staying protected after a rename).
SECURITY_SETTINGS_FILENAME = "security_settings.json"

# The egress posture ladder, strictest last. ``normal`` is today's behaviour.
EGRESS_NORMAL = "normal"
EGRESS_POINTED_ONLY = "pointed_only"
EGRESS_OFF = "off"
VALID_EGRESS_POSTURES = frozenset({EGRESS_NORMAL, EGRESS_POINTED_ONLY, EGRESS_OFF})


@dataclass(frozen=True)
class SecuritySettings:
    """The persisted posture. Frozen so a consumer cannot mutate the live read.

    Not hashable in practice (``lockdown_snapshot`` is a dict); nothing hashes it,
    and a tuple here would force the s4 preset to invent a serialisation for state
    it only ever round-trips.
    """
    # -- assist toggles (rider 13). ALL default True = protection-on. PERSISTED
    #    ONLY in e2-s3; see the module docstring.
    web_fetch_allowlist: bool = True
    reach_cards: bool = True
    key_scrub: bool = True
    shadow_snapshots: bool = True
    audit_log: bool = True
    # -- posture knobs (e2-s4 Lockdown sets them; each independently settable).
    out_of_workspace_write_block: bool = False   # False = today's reach card
    egress_posture: str = EGRESS_NORMAL          # normal | pointed_only | off
    read_confinement: bool = False               # False = today's read reach
    # -- lockdown preset state (e2-s4 owns both; stored, never consulted here).
    lockdown: bool = False
    lockdown_snapshot: Optional[dict] = None     # pre-lockdown state for exit restore


_BOOL_FIELDS: tuple[str, ...] = tuple(
    f.name for f in fields(SecuritySettings) if f.type in ("bool", bool)
)


def _coerce_bool(raw, default: bool) -> bool:
    """A real JSON boolean, or the declared default.

    NOT ``bool(raw)``: ``bool("no")`` is True and ``bool(0)`` is False, so plain
    truthiness turns a garbage value into a posture nobody chose -- in whichever
    direction the truthiness happens to fall. A value that is not a boolean is not
    an answer, so the declared default stands.
    """
    return raw if isinstance(raw, bool) else default


def _coerce_posture(raw) -> str:
    """Map any value to a valid egress posture; anything unrecognised reads
    ``normal`` (the declared default).

    Deliberately the SAME direction as the whole-file corrupt path: if a broken
    file reads as the defaults, a broken FIELD inside an otherwise-readable file
    must too, or the two recovery paths disagree about what a damaged store means.
    A caller POSTING garbage is a different matter and is refused outright --
    see ``plan_settings_change``.
    """
    s = str(raw or "").strip().lower()
    return s if s in VALID_EGRESS_POSTURES else EGRESS_NORMAL


def settings_path(relay_dir: str) -> Path:
    return Path(relay_dir or "./relay") / SECURITY_SETTINGS_FILENAME


def load_security_settings(relay_dir: str) -> SecuritySettings:
    """Read the persisted posture. Never raises; an absent / unreadable / corrupt
    file reads as the declared defaults (see the module docstring's fail direction).
    """
    try:
        path = settings_path(relay_dir)
        if not path.exists():
            return SecuritySettings()
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            _log.warning(
                "security settings file present but not a JSON object (%s) -- "
                "reading the declared defaults", path,
            )
            return SecuritySettings()
        d = SecuritySettings()
        snapshot = data.get("lockdown_snapshot")
        return SecuritySettings(
            web_fetch_allowlist=_coerce_bool(data.get("web_fetch_allowlist"), d.web_fetch_allowlist),
            reach_cards=_coerce_bool(data.get("reach_cards"), d.reach_cards),
            key_scrub=_coerce_bool(data.get("key_scrub"), d.key_scrub),
            shadow_snapshots=_coerce_bool(data.get("shadow_snapshots"), d.shadow_snapshots),
            audit_log=_coerce_bool(data.get("audit_log"), d.audit_log),
            out_of_workspace_write_block=_coerce_bool(
                data.get("out_of_workspace_write_block"), d.out_of_workspace_write_block
            ),
            egress_posture=_coerce_posture(data.get("egress_posture")),
            read_confinement=_coerce_bool(data.get("read_confinement"), d.read_confinement),
            lockdown=_coerce_bool(data.get("lockdown"), d.lockdown),
            lockdown_snapshot=snapshot if isinstance(snapshot, dict) else None,
        )
    except Exception as exc:
        _log.warning(
            "security settings unreadable (%s) -- reading the declared defaults",
            type(exc).__name__,
        )
        return SecuritySettings()


def save_security_settings(relay_dir: str, settings: SecuritySettings) -> None:
    """Persist atomically: write a sibling ``.tmp`` then ``os.replace`` it over the
    live file, so an interrupted write leaves the previous posture intact rather
    than a truncated file that reads as the defaults. Raises on a genuine IO
    failure -- the route turns that into a 500; silently swallowing it would tell
    the user their change landed when it did not."""
    path = settings_path(relay_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    payload = {f.name: getattr(settings, f.name) for f in fields(SecuritySettings)}
    from server.engine_rebuild.confinement.protected_integrity import write_json_trusted  # lazy: no load-time cycle
    write_json_trusted(path, payload, atomic=True, newline=True, tmp=tmp,  # pathfloors item 13
                       indent=2, ensure_ascii=False, sort_keys=True)


def plan_settings_change(current: SecuritySettings, **changes) -> tuple[
    Optional[SecuritySettings], Optional[str]
]:
    """Pure merge + validation. ``(new, None)`` on success, ``(None, error_code)``
    on the first invalid field -- the POST is ALL-OR-NOTHING.

    ``None`` for a field means "leave unchanged". An unknown field name is ignored
    (the route filters to the declared set before calling, and a stray key must not
    become an error the UI cannot explain).

    A supplied-but-invalid value is REFUSED rather than coerced, which is the
    opposite of the load path and deliberately so: coercing a caller's typo means
    ``{"egress_posture": "of"}`` silently relaxes a user sitting at ``off``, and a
    typo that turns a protection off without saying so is the worst outcome
    available on this surface. A file on disk is not a caller and has no request to
    refuse, so it coerces.
    """
    merged: dict = {}
    for name, value in changes.items():
        if value is None or not any(f.name == name for f in fields(SecuritySettings)):
            continue
        if name in _BOOL_FIELDS:
            if not isinstance(value, bool):
                return None, f"invalid_{name}"
            merged[name] = value
        elif name == "egress_posture":
            s = str(value).strip().lower() if isinstance(value, str) else ""
            if s not in VALID_EGRESS_POSTURES:
                return None, "invalid_egress_posture"
            merged[name] = s
        elif name == "lockdown_snapshot":
            if not isinstance(value, dict):
                return None, "invalid_lockdown_snapshot"
            merged[name] = value
    return replace(current, **merged), None


def _relay_dir() -> str:
    """The live relay dir, or "" when unbound (tests / early bootstrap). Mirrors
    ``protected_paths._relay_dir`` rather than importing it, to keep this module
    free of a confinement-internal dependency it would otherwise not need."""
    try:
        from server.routes.shared_state import state
        return getattr(state, "relay_dir", "") or ""
    except Exception:
        return ""


def live_settings() -> SecuritySettings:
    """THE consumption seam. Every enforcement point reads the posture through this
    one function so no site derives its own path or its own fail direction.

    Read per call, NOT cached. Every neighbouring surface already reads its state
    per decision (``EgressPolicy._granted`` reads the grant file on every verdict;
    ``load_a3_config`` runs per consult), and a cached SECURITY posture is the
    ADR-065 failure exactly: a user who flips a protection on and watches the next
    tool call ignore it has been handed a brake that is not connected. An unbound
    relay yields the declared defaults, so this is safe to call before bootstrap.
    """
    relay = _relay_dir()
    if not relay:
        return SecuritySettings()
    return load_security_settings(relay)
