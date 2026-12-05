"""engine_rebuild_security_settings.py -- the ONLY write path to the posture store.

Its own module rather than a section of ``engine_rebuild_security.py``: that file
was already at 528 lines carrying the A3 config route plus the shared staged-write
machinery, and this route is a different owner's state (the e2 design's one-file-
per-owner rule, §5 R-5). Adding it there would have pushed the host past the sec-9
soft ceiling for no cohesion gain.

WHY THIS IS THE ONLY WRITE PATH (the structural half, inherited rather than
re-argued): the agent-facing config tool addresses exactly one file
(``relay/config.json``) and cannot reach ``security_settings.json``; the path gate
BLOCKs a direct file write to it in every mode (it joined the protected surface in
this same slice, census E6); and the ``security.`` config-key prefix is already
carved out. The model has no reachable route to this state -- the user's browser
does, through here.

HARDENED PER RIDER 15 FROM BIRTH, by REUSING s1's machinery rather than growing a
second copy of it. Every field of this store is a safety field, so every write
arriving with no human present in the Security tab is STAGED, never applied, and
surfaced as the shared deny-default SECURITY ALERT (KICKOFF contract 3). The honest
limit is s1's and is unchanged: the interaction proof is forgeable by a curl-capable
model on localhost, so what this buys is that a silent write becomes a VISIBLE,
audited event needing a human to click through an alarm. The full closure is the
named T2 spike.

NO TYPED CONSENT WORD, deliberately. Design R-4 keeps the typed phrase
master-disable-only ("eight typed rituals would ritualize the ritual away"), and
R-6 gives Lockdown exit a warning modal plus the staged-write alert rather than a
phrase. Entry to a stricter posture adds protection and is consent-free. What
gates this surface is human presence plus, for the reducing direction, the UI's
own warning modal -- which is e2-s4's to render; this slice ships no UI.

Handlers stay THIN: validate, delegate, return. The merge and its validation are
pure functions in ``confinement/security_settings.py``.
"""
from __future__ import annotations

import logging
from dataclasses import fields

from server.engine_rebuild.confinement.security_settings import (
    SecuritySettings,
    load_security_settings,
    plan_settings_change,
    save_security_settings,
)
from server.routes.engine_rebuild_security import (
    PROPOSAL_KIND_SECURITY_SETTINGS,
    _audit_security_event,
    _human_is_present,
    _stage_proposal,
)
from server.routes.handler_utils import (
    is_save_refusal, read_json_body, save_refusal_body, send_json_response,
)
from server.routes.shared_state import state

_log = logging.getLogger(__name__)

__all__ = [
    "SECURITY_SETTINGS_FIELDS",
    "_apply_security_settings",
    "_security_settings_body",
    "_get_security_settings",
    "_post_security_settings",
]


# EVERY field of this store is a safety field -- an assist toggle, an enforcement
# knob, or the preset state that sets them in bulk. DERIVED from the dataclass at
# import time rather than enumerated, which is the ADR-072 shape: a field added to
# the schema joins the staged-write class automatically instead of shipping outside
# it, and the enumeration that would otherwise have to be kept in sync does not
# exist to drift. (s1's SAFETY_FIELDS is a hand-list checked against the merge
# signature by test; the store here has a dataclass to derive from, so it does.)
SECURITY_SETTINGS_FIELDS: frozenset[str] = frozenset(
    f.name for f in fields(SecuritySettings)
)


def _security_settings_body(cfg: SecuritySettings) -> dict:
    """The settings view of the posture. Flat: every persisted field, verbatim.

    Model-reachable, so it carries no consent word and no guard-detail beyond the
    posture itself -- which the user set and the model can already observe by being
    refused.
    """
    return {f.name: getattr(cfg, f.name) for f in fields(SecuritySettings)}


def _apply_security_settings(
    data: dict, relay_dir: str, *, _skip_staging: bool = False, _audit_sink=None,
) -> tuple[int, dict]:
    """Validate + apply a posture change. Pure of the HTTP handler so tests drive it
    directly.

    ``(200, body)`` on success; ``(400, error)`` on an invalid value with NOTHING
    applied; ``(202, {staged, proposal_id, alert})`` when no human is present.
    ``_skip_staging`` is set by the resolve path, which has already answered the
    "was a human here" question and must not ask it twice.
    """
    data = data or {}
    changes = {k: v for k, v in data.items() if k in SECURITY_SETTINGS_FIELDS}

    # Validate BEFORE staging: putting an impossible change in front of the user
    # would ask them to authorise something that cannot happen (s1's ordering, and
    # the same reason -- a refusal the caller can act on beats a staged dead end).
    probe, err = plan_settings_change(load_security_settings(relay_dir), **changes)
    if err is not None:
        return 400, {
            "error": err,
            "field": err[len("invalid_"):] if err.startswith("invalid_") else "",
            "hint": (
                "the posture store accepts booleans for its toggles and one of "
                "normal / pointed_only / off for the egress posture."
            ),
        }

    touched = sorted(changes)
    if touched and not _skip_staging and not _human_is_present():
        proposal_id = _stage_proposal(
            data, touched, kind=PROPOSAL_KIND_SECURITY_SETTINGS,
        )
        _audit_security_event("staged_safety_write", touched, _audit_sink)
        _log.warning(
            "posture write with no human present in Settings -- STAGED, not applied "
            "(fields=%s, proposal=%s)", touched, proposal_id,
        )
        return 202, {
            "staged": True,
            "proposal_id": proposal_id,
            "alert": {
                # Only OUR field names travel -- never the caller's values, which
                # would put attacker-chosen text on a user-facing surface.
                "kind": "security_alert",
                "default_action": "deny",
                "fields": touched,
            },
        }

    # Re-read under the same call rather than reusing the probe's base: the validate
    # step above ran before staging, and on the resolve path an arbitrary amount of
    # time has passed since the proposal was made.
    new, err = plan_settings_change(load_security_settings(relay_dir), **changes)
    if err is not None:                                   # pragma: no cover - re-validate
        return 400, {"error": err, "field": "", "hint": "posture value rejected"}
    try:
        save_security_settings(relay_dir, new)
    except Exception as exc:                  # a running command changed the file
        if not is_save_refusal(exc):
            raise
        return 409, save_refusal_body(exc)
    if touched:
        _audit_security_event("applied_safety_write", touched, _audit_sink)
    return 200, _security_settings_body(new)


def _get_security_settings(handler):
    """GET /api/engine-rebuild/security-settings -- the current posture."""
    relay_dir = state.relay_dir or ""
    send_json_response(handler, _security_settings_body(load_security_settings(relay_dir)))
    return True


def _post_security_settings(handler):
    """POST /api/engine-rebuild/security-settings -- set assist toggles, the three
    posture knobs, or the preset state.

    Body: any subset of the store's fields. Unknown keys are ignored; an invalid
    value refuses the WHOLE request (a partially-applied safety change answers the
    caller "no" while part of what they asked for happened anyway).
    """
    data = read_json_body(handler)
    if data is None:
        return True  # read_json_body already sent 400
    status, body = _apply_security_settings(data, state.relay_dir or "")
    send_json_response(handler, body, status=status)
    return True
