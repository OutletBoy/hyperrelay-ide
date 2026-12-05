"""engine_rebuild_security.py -- the Security tab's control-plane routes.

Split out of ``engine_rebuild.py`` under the sec-9 extraction mandate: that file was
already past the soft ceiling before e2-s1 touched it, and this slice adds the
per-review-class denylist plus (in the same family) the staged-write machinery. All
of it belongs together anyway -- these routes are the ONLY write path to A3's safety
state, which makes them a single-responsibility surface rather than a section of a
general router.

WHY THIS IS THE ONLY WRITE PATH (the structural half of ADR-057 invariant 4): the
agent-facing config tool addresses exactly one file (``relay/config.json``) and
cannot reach ``a3_overseer.json``. The path gate blocks a direct file write to it in
every mode, and the config tool's ``security.``-prefix carve-out blocks the key
route. So the model has no reachable route to this state; the user's browser does.

Handlers here stay THIN -- validate, delegate, return. The consent gate and the merge
are pure functions in ``confinement/a3_config.py``; the toggle roster is generated in
``confinement/review_class_registry.py``. Nothing in this module decides policy.

Two refusal shapes, deliberately different (e2-s1 R-4):
  * a garbage class name is DROPPED by coercion -- it cannot mean anything.
  * a real-but-NON-TOGGLEABLE class is REFUSED with a named 400, whole POST
    unapplied. Dropping it silently would leave the caller believing the
    fail-closed net was switched off.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import OrderedDict

from server.routes.handler_utils import (
    is_save_refusal, read_json_body, save_refusal_body, send_json_response,
)
from server.routes.shared_state import state

_log = logging.getLogger(__name__)

__all__ = [
    "SAFETY_FIELDS",
    "MAX_PENDING_PROPOSALS",
    "PROPOSAL_KIND_A3_CONFIG",
    "PROPOSAL_KIND_SECURITY_SETTINGS",
    "_a3_config_body",
    "_apply_a3_config",
    "_get_a3_config",
    "_post_a3_config",
    "_get_security_proposals",
    "_post_security_proposal_resolve",
    "_post_security_interaction",
]


# ===================================================================
# Staged safety writes + the deny-default SECURITY ALERT
# (rider 15(b)+(e)+(f); census E2/E3)
# ===================================================================
#
# THE PATH. This route is the only write path to A3's safety state, and it listens
# on localhost, so a model with a shell can reach it. Rider 15(f) named the concrete
# lever: `sensitivity` was added here as a consent-free field, giving a curl a
# zero-consent Strict->Standard downgrade.
#
# THE DISCRIMINATION, and why it sits at the STAGING point. Making every safety write
# confirm would be worse than useless -- a NEUTRAL "confirm disable?" dialog is
# precisely what a card-fatigued human waves through, and an attacker would happily
# raise one. So the decision is made when the write ARRIVES: a human who is actually
# in the Security tab gets their change applied; a write with no preceding human
# interaction is STAGED, never applied, and surfaced as an alarm-styled SECURITY
# ALERT with Deny focused and distinct from every routine confirm.
#
# HONEST LIMIT (rider 15(b)+(d)) -- stated in code because it must never be
# forgotten: the interaction proof is NOT unforgeable. A curl-capable model on
# localhost can call the interaction endpoint too. What this buys is that the silent
# write becomes a VISIBLE, audited event; that the remaining path needs a human to
# click through an alarm rather than nothing at all; and that every attempt leaves a
# detection signal. The full closure -- tool context cannot reach ANY control-plane
# route -- is the named T2 spike requirement. This layer is BINDING regardless of the
# T2 outcome, because it is the standing ceiling if T2 proves infeasible.
#
# THE PROPOSAL IS SINGLE-SHOT, EXPIRING AND BOUNDED. A proposal nobody answers must
# never accumulate and must never auto-apply later; "the user will get round to it"
# is how a staged disable becomes a delayed disable. Dropping the OLDEST on overflow
# is the safe direction -- a dropped proposal is one that never applies.

# How long a human's presence in the Security tab counts as "a human is here".
INTERACTION_TTL_SECONDS = 120.0
# How long an unanswered proposal survives before it is simply gone.
PROPOSAL_TTL_SECONDS = 300.0
# The ceiling on unanswered proposals.
MAX_PENDING_PROPOSALS = 5

# The config fields whose change is a SAFETY change. Kept in one place and checked
# against ``plan_config_change``'s own signature by test, so a field added to the
# merge cannot ship without staged-write coverage -- that omission is exactly what
# rider 15(f) was written about.
SAFETY_FIELDS: frozenset[str] = frozenset({
    "enabled",
    "reviewer_agent_id",
    "sensitivity",
    "fallback_reviewer_id",
    "disabled_classes",
})

_staging_lock = threading.Lock()
_pending: "OrderedDict[str, dict]" = OrderedDict()
_last_interaction: float = 0.0


def _now() -> float:
    return time.monotonic()


def _record_ui_interaction(at: float | None = None) -> None:
    """Mark that a human is present in the Security tab. Called by the settings UI
    when the tab renders and on each control it drives."""
    global _last_interaction
    with _staging_lock:
        _last_interaction = _now() if at is None else at


def _human_is_present() -> bool:
    with _staging_lock:
        last = _last_interaction
    return last > 0.0 and (_now() - last) <= INTERACTION_TTL_SECONDS


def _prune_locked() -> None:
    cutoff = _now() - PROPOSAL_TTL_SECONDS
    for pid in [p for p, rec in _pending.items() if rec["created"] < cutoff]:
        _pending.pop(pid, None)
    while len(_pending) > MAX_PENDING_PROPOSALS:
        _pending.popitem(last=False)          # drop the OLDEST -- it never applies


def _pending_security_proposals() -> list[dict]:
    """The unanswered proposals, oldest first. Reading never applies anything."""
    with _staging_lock:
        _prune_locked()
        return [
            {"proposal_id": pid, "fields": sorted(rec["safety_fields"])}
            for pid, rec in _pending.items()
        ]


# Which applier owns a staged proposal. The staging machinery is SHARED (KICKOFF
# contract 3: one alert component, built here, reused by the later slices), but the
# resolve path must hand an allowed proposal back to the surface that staged it --
# resolving an e2-s3 posture write through _apply_a3_config would drop the user's
# change on the floor while answering 200. So the kind travels WITH the record.
PROPOSAL_KIND_A3_CONFIG = "a3_config"
PROPOSAL_KIND_SECURITY_SETTINGS = "security_settings"


def _stage_proposal(data: dict, safety_fields: list[str],
                    kind: str = PROPOSAL_KIND_A3_CONFIG) -> str:
    proposal_id = uuid.uuid4().hex
    with _staging_lock:
        _pending[proposal_id] = {
            "created": _now(),
            "data": dict(data),
            "safety_fields": list(safety_fields),
            "kind": kind,
        }
        _prune_locked()
    return proposal_id


def _reset_security_staging_for_tests() -> None:
    global _last_interaction
    with _staging_lock:
        _pending.clear()
        _last_interaction = 0.0


def _expire_security_proposals_for_tests() -> None:
    """Age every pending proposal past its TTL, then prune. Used to exercise the
    expiry path without sleeping."""
    with _staging_lock:
        for rec in _pending.values():
            rec["created"] -= (PROPOSAL_TTL_SECONDS + 1.0)
        _prune_locked()


def _audit_security_event(event: str, fields: list[str], sink=None) -> None:
    """Record a control-plane safety event. Both outcomes are recorded -- an audit
    that shows only refusals cannot answer "who changed this, and when"."""
    entry = {"event": event, "fields": sorted(fields)}
    if sink is not None:
        sink(entry)
        return
    _log.warning("security control-plane event: %s fields=%s", event, sorted(fields))


def _a3_config_body(cfg, relay_dir: str) -> dict:
    """Build the settings/indicator view of the A3 config. Resolves the reviewer to
    report its trust-floor status honestly: 'reviewed' only when A3 is ON and its
    reviewer both resolves AND clears the keyless/local floor -- otherwise
    'unreviewed' (off, misconfigured, or a below-floor local judge)."""
    # Same reason as _apply_a3_config below: this body stopped carrying the confirm
    # word at rider 15(a) and the import has been dead since. Dropped rather than left
    # in scope, so the next person adding a field here has nothing convenient to reach
    # for.
    from server.engine_rebuild.confinement.a3_config import (
        is_below_floor,
        A3_REVIEWER_CURRENT,
    )
    from server.engine_rebuild.confinement.a3_client import (
        resolve_reviewer,
        auto_resolve_reviewer,
        reviewer_provider,
    )
    from server.engine_rebuild.confinement.review_class_registry import (
        ADVANCED_GROUP_INTRO,
        LIABILITY_DISCLAIMER,
        SUB_TOGGLE_WARNING_FOOTNOTE,
        build_review_classes_payload,
    )
    from server.engine_rebuild.confinement.bypass_walls import (
        BYPASS_HONEST_LIMIT,
        BYPASS_WALLS,
    )

    below_floor = False
    reviewer_resolved = False
    auto_reviewer_agent_id = ""     # A3-R1: the READ-ONLY auto pick, surfaced for "(auto)"
    # A3-R2: the "Current LLM" reviewer follows the live chat model, so it cannot be
    # resolved at rest (there is no acting turn at settings time). Surface it as its own
    # honest state instead of running resolve_reviewer on the sentinel (which would 404).
    is_current = cfg.reviewer_agent_id == A3_REVIEWER_CURRENT
    available_agents: list[dict] = []
    try:
        from server.agent_manager import get_agent_manager
        am = get_agent_manager(relay_dir)
        if is_current:
            resolved = None                 # deferred: resolves per-turn to the acting agent
        elif cfg.reviewer_agent_id:
            resolved = resolve_reviewer(relay_dir, am, cfg.reviewer_agent_id)
        else:
            # A3-R1: no reviewer chosen -> auto-resolve (read-only; never persisted) so
            # default-ON reports an honest 'reviewed' state when an above-floor judge exists.
            resolved = auto_resolve_reviewer(relay_dir, am)
            if resolved is not None:
                auto_reviewer_agent_id = resolved.agent_id
        if resolved is not None:
            reviewer_resolved = True
            below_floor = is_below_floor(resolved.provider)
        # Candidate reviewers for the settings picker (server-decides, honest
        # capability: each entry carries whether it is a below-floor local judge).
        for a in am.list_agents(redact_keys=True):
            aid = a.get("id") or a.get("agent_id") or ""
            if not aid:
                continue
            available_agents.append({
                "agent_id": aid,
                "display_name": (a.get("name") or a.get("display_name") or aid),
                "below_floor": is_below_floor(reviewer_provider(a)),
            })
    except Exception:
        pass
    reviewer_ok = reviewer_resolved and not below_floor
    # A3-R2: the "Current LLM" sentinel is an honest 'reviewed' state when enabled -- the
    # reviewer will resolve per-turn to whatever model the chat is running (below-floor
    # handling still applies at consult time; the widget carries the weaker-than-independent
    # caveat copy).
    if is_current:
        indicator = "reviewed" if cfg.enabled else "unreviewed"
    else:
        indicator = "reviewed" if (cfg.enabled and reviewer_ok) else "unreviewed"
    return {
        "enabled": cfg.enabled,
        "source": cfg.source,                       # A3-R1: "default" | "user"
        "sensitivity": cfg.sensitivity,             # A3-R4: "standard" | "strict"
        "reviewer_agent_id": cfg.reviewer_agent_id,  # the STORED id (may be "" under auto)
        # A3-R6 (ADR-064 dec 2): the STORED fallback reviewer ("auto" = the roster scan,
        # else a chosen agent id). The widget reflects it beside the reviewer dropdown.
        "fallback_reviewer_id": cfg.fallback_reviewer_id,
        "auto_reviewer_agent_id": auto_reviewer_agent_id,
        "reviewer_resolved": reviewer_resolved,
        "below_floor": below_floor,
        "indicator": indicator,
        "available_agents": available_agents,
        # rider 15(a): the typed consent word is NO LONGER disclosed here. This GET is
        # model-reachable, and handing the word back on request made the ritual a
        # lookup. Hygiene rather than a control -- the word lives in the source either
        # way, and its real function is human deliberateness -- but a control-plane
        # response should not answer "what do I have to type". The widget carries the
        # word as its own literal, pinned equal to A3_DISABLE_CONSENT_WORD by test so
        # the two cannot drift now that nothing syncs them at runtime.
        # A3-R2: the "Current LLM" reviewer option.
        "current_reviewer": is_current,             # is the sentinel the active choice?
        "current_reviewer_value": A3_REVIEWER_CURRENT,  # the option value the widget stores
        # e2-s1 (R-2/R-4): the generated Advanced-group rows + the raw denylist. The tab
        # renders what the server returns -- it never inventories the classes itself, so
        # a band row added server-side reaches the UI with no frontend change.
        "review_classes": build_review_classes_payload(cfg.disabled_classes),
        "disabled_classes": list(cfg.disabled_classes),
        # e2-s1 R3: the paragraph that frames the whole group -- each switch is ONE
        # REASON, an action is reviewed while any of its reasons is on, and plainly
        # safe commands were never reviewed at all. It is the string that repairs the
        # mental model the row labels used to teach, so it is served for the same
        # no-drift reason as the two below rather than written into the tab.
        "advanced_group_intro": ADVANCED_GROUP_INTRO,
        # The two cross-class strings the sub-toggle warning always shows. Served
        # from the registry rather than duplicated in the frontend, for the same
        # reason the per-class copy is: two copies of a warning drift, and the one
        # that drifts is always the one nobody is looking at.
        "sub_toggle_footnote": SUB_TOGGLE_WARNING_FOOTNOTE,
        "liability_disclaimer": LIABILITY_DISCLAIMER,
        # truebypass: the bypass walls and their honest limit, from the one source
        # the engine's refusal text reads (bypass_walls), so the screen cannot drift.
        "bypass_walls": [dict(w) for w in BYPASS_WALLS],
        "bypass_honest_limit": BYPASS_HONEST_LIMIT,
    }


def _reject_non_toggleable(raw) -> list[str]:
    """Return the LIVE review-class markers in *raw* that the design forbids the user
    to switch off. Anything that is not a live marker at all is absent from this list
    -- garbage is coercion's problem, not a refusal's."""
    if not isinstance(raw, (list, tuple, set, frozenset)):
        return []
    from server.engine_rebuild.confinement.review_class_registry import (
        band_marker_names,
        toggleable_markers,
    )
    live = frozenset(band_marker_names())
    allowed = toggleable_markers()
    return sorted({
        item.strip() for item in raw
        if isinstance(item, str) and item.strip() in live and item.strip() not in allowed
    })


def _apply_a3_config(
    data: dict, relay_dir: str, *, _skip_staging: bool = False, _audit_sink=None,
) -> tuple[int, dict]:
    """Validate + apply an A3 settings change. Pure (no HTTP handler) so tests
    exercise it directly. Disabling A3 (enabled True -> False) requires an explicit
    `consent` field equal to the typed word (ADR-057 invariant 4: the user may
    disable the overseer, the agent may not) -- absent/mismatch -> (400, error),
    config unchanged. Enabling, or changing the reviewer, needs no consent.

    A safety-field change arriving with no human present in the Security tab is
    STAGED rather than applied: (202, {staged, proposal_id, alert}). ``_skip_staging``
    is set by the resolve path, which has already answered the "was a human here"
    question and must not ask it twice.
    """
    # The consent word is deliberately NOT imported here any more: nothing in this
    # function may put it in a response, and a name in scope is an invitation.
    # plan_config_change owns the comparison.
    from server.engine_rebuild.confinement.a3_config import (
        load_a3_config,
        save_a3_config,
        plan_config_change,
    )
    data = data or {}

    # e2-s1 (R-4): refuse a request to switch off a class the design declares
    # non-toggleable BEFORE anything is merged, so the POST is all-or-nothing. A
    # partially-applied safety change is the worst outcome available here: the
    # caller is answered "no" while part of what they asked for happened anyway.
    forbidden = _reject_non_toggleable(data.get("disabled_classes"))
    if forbidden:
        _log.warning(
            "a3-config POST asked to disable non-toggleable review class(es) %s -- "
            "refused; the UI renders no control for these", forbidden,
        )
        return 400, {
            "error": "a3_class_not_toggleable",
            "field": "disabled_classes",
            "hint": (
                "these review classes cannot be switched off: "
                + ", ".join(forbidden)
            ),
        }

    # Rider 15(b)+(e): decide at the STAGING point. This runs AFTER the
    # non-toggleable refusal above on purpose -- an impossible change is refused
    # outright rather than staged, because putting one in front of the user would
    # ask them to authorise something that cannot happen.
    touched = sorted(f for f in data if f in SAFETY_FIELDS)
    if touched and not _skip_staging and not _human_is_present():
        proposal_id = _stage_proposal(data, touched)
        _audit_security_event("staged_safety_write", touched, _audit_sink)
        _log.warning(
            "safety-state write with no human present in Settings -- STAGED, not "
            "applied (fields=%s, proposal=%s)", touched, proposal_id,
        )
        return 202, {
            "staged": True,
            "proposal_id": proposal_id,
            "alert": {
                # The UI keys on `kind` to reach for the alarm-styled component
                # rather than any routine confirm, and on `default_action` to focus
                # Deny. Only OUR field names travel -- never the attacker-chosen
                # values, which would put their text on a user-facing surface.
                "kind": "security_alert",
                "default_action": "deny",
                "fields": touched,
            },
        }

    current = load_a3_config(relay_dir)
    raw_enabled = data.get("enabled")
    new, err = plan_config_change(
        current,
        enabled=(None if raw_enabled is None else bool(raw_enabled)),
        reviewer_agent_id=data.get("reviewer_agent_id"),
        consent=data.get("consent"),
        # A3-R4: the Standard/Strict sensitivity dial -- a consent-free reviewer-swap-class
        # change (None leaves it unchanged; an invalid value coerces to "standard").
        sensitivity=data.get("sensitivity"),
        # A3-R6 (ADR-064 dec 2): the explicit fallback reviewer -- same consent-free class
        # as reviewer_agent_id (None leaves it unchanged; empty/invalid coerces to "auto").
        # rider 15(f)'s e2 route-hardening obligation extends to this field.
        fallback_reviewer_id=data.get("fallback_reviewer_id"),
        # e2-s1 (R-4): the per-class denylist -- consent-free like the dial above; None
        # preserves, [] clears, unknown entries drop.
        disabled_classes=data.get("disabled_classes"),
    )
    if err is not None:
        # rider 15(a), extended from the GET to the REFUSAL. This hint used to
        # interpolate the confirm word, so asking wrongly once handed the phrase back
        # -- the same lookup the GET above was cleaned to stop, twenty lines up and in
        # the opposite direction. The word is not a secret (it ships in the disable
        # modal's copy by design, and its control value is the typed human act, not
        # obscurity), but a control-plane response is model-reachable and must not
        # answer "what do I have to type". So: state WHAT is required and WHERE the
        # human reads it. The error name and field are unchanged -- a caller that
        # branches on them is unaffected; only the human-facing sentence moved.
        return 400, {
            "error": err,
            "field": "consent",
            "hint": (
                "disabling the A3 overseer requires an explicit consent field whose "
                "value matches the typed confirm word shown in the Settings dialog."
            ),
        }
    try:
        save_a3_config(relay_dir, new)
    except Exception as exc:                  # a running command changed the file
        if not is_save_refusal(exc):
            raise
        return 409, save_refusal_body(exc)
    if touched:
        _audit_security_event("applied_safety_write", touched, _audit_sink)
    return 200, _a3_config_body(new, relay_dir)


def _resolve_security_proposal(
    data: dict, relay_dir: str, *, _audit_sink=None,
) -> tuple[int, dict]:
    """Answer a staged proposal: ``{"proposal_id": ..., "action": "allow"|"deny"}``.

    The confirm step is itself a safety write, so it needs the same human-presence
    answer -- otherwise staging would be a formality an unproven caller walks
    straight through by resolving its own proposal.

    SINGLE-SHOT: the proposal is popped before it is acted on, so an id cannot be
    replayed. That also means an ALLOW that then fails the consent gate consumes the
    proposal -- the honest outcome, since the user must type the word anyway, and
    keeping a half-answered proposal alive would leave a pre-authorised change
    sitting in the store.
    """
    data = data or {}
    if not _human_is_present():
        _log.warning("security proposal resolve attempted with no human present")
        return 403, {"error": "human_interaction_required", "field": "proposal_id"}

    proposal_id = str(data.get("proposal_id") or "")
    action = str(data.get("action") or "").strip().lower()
    if action not in ("allow", "deny"):
        return 400, {"error": "unknown_action", "field": "action"}

    with _staging_lock:
        _prune_locked()
        record = _pending.pop(proposal_id, None)
    if record is None:
        return 404, {"error": "unknown_proposal", "field": "proposal_id"}

    if action == "deny":
        _audit_security_event("denied_safety_write", record["safety_fields"], _audit_sink)
        return 200, {"resolved": "deny", "fields": sorted(record["safety_fields"])}

    kind = record.get("kind") or PROPOSAL_KIND_A3_CONFIG
    if kind == PROPOSAL_KIND_SECURITY_SETTINGS:
        # Lazy import: the posture-settings module imports the staging helpers from
        # here, so a module-level import in this direction would be a cycle.
        from server.routes.engine_rebuild_security_settings import (
            _apply_security_settings,
        )
        return _apply_security_settings(
            record["data"], relay_dir, _skip_staging=True, _audit_sink=_audit_sink,
        )
    if kind != PROPOSAL_KIND_A3_CONFIG:
        # Unreachable via _stage_proposal, which is the only writer -- so reaching it
        # means a new staging surface shipped without a resolve arm. Fail closed and
        # say so, rather than silently applying it as an A3 change.
        _log.error("security proposal %s carries unknown kind %r -- refusing",
                   proposal_id, kind)
        return 500, {"error": "unknown_proposal_kind", "field": "proposal_id"}

    return _apply_a3_config(
        record["data"], relay_dir, _skip_staging=True, _audit_sink=_audit_sink,
    )


def _get_a3_config(handler):
    """GET /api/engine-rebuild/a3-config -- current A3 overseer state + indicator."""
    from server.engine_rebuild.confinement.a3_config import load_a3_config
    relay_dir = state.relay_dir or ""
    body = _a3_config_body(load_a3_config(relay_dir), relay_dir)
    send_json_response(handler, body)
    return True


def _post_a3_config(handler):
    """POST /api/engine-rebuild/a3-config -- toggle A3 / set reviewer / set the
    per-class denylist.

    Body: { ["enabled": bool], ["reviewer_agent_id": str], ["sensitivity": str],
            ["fallback_reviewer_id": str], ["disabled_classes": [str]],
            ["consent": "<word>"] }.
    Turning A3 OFF requires the consent word (ADR-057 invariant 4). Returns the
    updated config body on 200, or a named error on 400.
    """
    data = read_json_body(handler)
    if data is None:
        return True  # read_json_body already sent 400
    status, body = _apply_a3_config(data, state.relay_dir or "")
    send_json_response(handler, body, status=status)
    return True


def _post_security_interaction(handler):
    """POST /api/engine-rebuild/security-interaction -- the Security tab reporting
    that a human is here.

    Deliberately its OWN endpoint rather than a side effect of the config GET: a read
    is something anything can do, so treating it as presence would hand the proof
    away for free, and keeping the signal explicit lets the audit tell a rendered tab
    apart from a passing reader. (It remains forgeable on localhost -- see the honest
    limit at the top of this module.)"""
    read_json_body(handler)          # body is irrelevant; consume it so the socket drains
    _record_ui_interaction()
    send_json_response(handler, {"acknowledged": True})
    return True


def _get_security_proposals(handler):
    """GET /api/engine-rebuild/security-proposals -- the unanswered staged writes.

    Read-only by construction: listing prunes expired entries but never applies
    anything, so polling this endpoint can only ever make a staged change LESS
    likely to land."""
    send_json_response(handler, {"proposals": _pending_security_proposals()})
    return True


def _post_security_proposal_resolve(handler):
    """POST /api/engine-rebuild/security-proposals/resolve -- the human's answer.

    Body: ``{"proposal_id": str, "action": "allow"|"deny"}``.
    """
    data = read_json_body(handler)
    if data is None:
        return True
    status, body = _resolve_security_proposal(data, state.relay_dir or "")
    send_json_response(handler, body, status=status)
    return True
