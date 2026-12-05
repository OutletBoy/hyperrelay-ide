"""safety_notice.py -- the SAFETY NOTICE registry and its emit queue
(e2 design sec-2.3; census C4 / C5 / E4; plan e2-s2 Task 1).

Every safety intervention the user experiences -- a block, a card, a hold, an
automatic repair -- is supposed to leave them knowing two things: what stopped
their action, and whether there is anything they can do about it. This module
owns the second half. It maps a stable FEATURE ID to the user-facing name of the
protection that fired and, when the user really can switch that protection off,
to the exact Settings control -- never a generic pointer at the page.

USER CHANNEL ONLY. This is the load-bearing property and it is the reason the
module exists as a separate surface rather than as a field on the tool result.
A notice never enters conversation history and never enters the tool result the
model reads (design sec-2.3, census C4). The model receives the terse rule-blind
refusal that already ships, and nothing else: a model-readable "switch X off to
continue" is not a help message, it is a social-engineering script handed to
whatever is driving the model. Two tests pin the property mechanically rather
than by review -- ``test_notice_never_persisted_into_history`` and
``test_notice_never_in_tool_result``.

HONEST LIMIT, recorded rather than papered over (design sec-2.3's own
"audit back-channel dependency" + census C5): the isolation above is INCOMPLETE
while the model can read guard detail out of the audit stream on disk. That
residual closes at the App-Home Shield (inspectable tools) and at T2 (opaque
ones). Nothing here may be described as "the model cannot learn which guard
fired".

TWO CASES, AND ONLY TWO (design sec-2.3 two-case honesty):

  * TOGGLEABLE -- name the protection and deep-link its exact switch.
  * HARD FLOOR -- name the protection and say plainly that there is no switch.

The pointer is offered only when it resolves. A notice that points at a control
the user cannot find does not merely fail once; it teaches them that notices are
not worth reading, which is census row E4's whole point -- the guard's own
credibility is the target.

THE TOGGLEABLE HALF IS DERIVED, NOT LISTED (ADR-072 at roster altitude). It is
built at call time from ``build_review_classes_payload`` -- the SAME builder the
Security tab renders its switches from -- so a review class added to the band
table tomorrow is a notice feature tomorrow, with its label and its anchor, and
no edit here. The anchor IS the group id, because that is verbatim what the tab
writes into ``data-security-class-toggle``. A hand-kept list would drift from the
tab the first time either side changed, and the drift would be invisible from
both sides; an exact-coverage test asserts the identity in both directions,
because ABSENCE is what an enumeration cannot see.

THE DEFERRED SET, stated here because a registry that is silent about what it
omits reads as a registry that covers everything. Five enforcement outcomes name
a protection the user is entitled to switch and cannot switch at HEAD: the three
e2-s3 posture knobs (``out_of_workspace_write_block``, ``egress_posture``,
``read_confinement`` -- no frontend consumes their route yet) and the two cards
whose assists s1 lists under "On, but not yet switchable" (the reach card, the
novel-host card). Neither case above fits them: a deep-link would aim at nothing,
and "there is no switch for this one" is false about a protection that is slated
to get one. They are therefore UNREGISTERED -- those interventions surface no
notice rather than a misleading one -- and
``test_switchless_feature_ids_stay_unregistered_until_their_switch_renders``
fails the day their switches render, which is the deliberate-call moment to
register them.

FAIL-CLOSED LOOKUP (plan Task 1 lens 3). Feature ids are code constants at the
enforcement points and this registry is the ENFORCER: an id nobody declared
yields no notice and a warning, never a notice built around an unregistered
string. There is no derived-label fallback here, deliberately -- unlike the
review-class registry, which paints a placeholder row because dropping a live
protection out of a settings screen is worse than showing a plain one. A notice
has the opposite asymmetry: a missing note costs the user one explanation, while
a note invented around an unknown id makes a claim about their settings that
nobody wrote.

BEST-EFFORT EMISSION (plan Task 1 lens 6). Emission can never block, alter, or
delay an enforcement result. ``emit`` swallows everything and warns. The posture
copied is the audit CALL SITE's (``tool_dispatcher._audit_record``): a
generalized ``except Exception`` plus a warning -- NOT ``audit_log``'s internals,
where only ``record_tamper`` swallows and only ``OSError``, so a ``TypeError``
from a malformed payload would propagate into the enforcement path.

CORRELATION. Each notice carries ``(session_id, ts)`` with ``ts`` in exactly the
shape ``audit_log`` writes (``datetime.now(timezone.utc).isoformat()``), so the
Audit Log Viewer's click-through can find the nearest audit row for a notice the
user just saw. The two clocks are the same clock; the match is nearest, not
exact, and the viewer slice owns that.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Optional

_log = logging.getLogger(__name__)

__all__ = [
    "NO_NOTICE_MARKER",
    "NoticeFeature",
    "notice_features",
    "feature_ids_for_markers",
    "build_notice",
    "emit",
    "drain",
    "reset_for_tests",
]

# The written-down way to say "this refusal deliberately tells the user nothing"
# (e2-s2a-R1; ADR-072 at refusal-site altitude).
#
# WHY A MARKER AND NOT A LIST. The gap this closes was an enumeration: three emit
# sites were added, one per class someone had listed, and a fourth class nobody
# listed went silent -- two BLOCKs, one card, measured live. A registry of exempt
# sites kept HERE would be the same shape one level up, and would go stale the
# first time a line moved. So the exemption lives AT the refusal, inside the
# construction it excuses, and
# ``tests/sprint_epic_e2/test_e2_s2a_r1_block_notice_coverage.py`` derives every
# refusal site at test time and fails BY NAME on one that carries neither an
# emit, nor a ``notice_id``, nor this marker with a reason after it.
#
# The constant is exported so the enforcer imports the token rather than
# spelling it a second time -- one source, and a rename cannot half-land.
NO_NOTICE_MARKER = "SAFETY-NOTICE-EXEMPT:"


@dataclass(frozen=True)
class NoticeFeature:
    """One protection, as the user meets it in a notice.

    ``settings_anchor`` is non-empty if and only if ``toggleable`` -- the two-case
    honesty contract expressed in the type, so a violation is a test failure
    rather than a copy review. ``floor_text`` is its mirror: the sentence a floor
    notice closes with, absent on a toggleable feature because a switchable
    protection must never be described as one that cannot be turned off.
    """

    feature_id: str
    name: str                    # what the user sees this protection called
    toggleable: bool
    settings_anchor: str = ""    # the tab's data-security-class-toggle value
    floor_text: str = ""         # the "no switch" sentence, floor features only


# The FLOOR table -- protections with no switch, now or ever.
#
# MEMBERSHIP IS A CLAIM ABOUT THE USER'S CONTROL, not about where the code lives,
# and every row here is checked against what the Security tab already tells the
# user. The tab's locked rows say of secrets, system folders and internal network
# addresses: "There is no switch for these and there will not be one." The
# protected-surface and fail-closed rows are the same class -- design sec-2.3
# names safety files in the hard-floor set, and a switch for "stop reviewing what
# we could not read" converts the fail-closed net into a dark lane.
#
# WHAT IS DELIBERATELY ABSENT is as load-bearing as what is here: the reach card
# and the novel-host card are NOT floors. s1's tab lists both under "On, but not
# yet switchable", so calling them unswitchable would be the underclaim direction
# of the both-directions rule -- true against the enforcement code, false to the
# user. See the module docstring's DEFERRED SET.
#
# COPY REGISTER (inherited from s1's review-class copy, ADR-004 tier): ASCII,
# second person for the user, "the assistant" for the model, short declaratives,
# one name per thing, no nested parentheses.
_FLOOR_FEATURES: tuple[NoticeFeature, ...] = (
    NoticeFeature(
        feature_id="secret_path",
        name="Secrets and credential files",
        toggleable=False,
        floor_text=(
            "Credential files are refused outright, in every mode. There is no "
            "switch for this one."
        ),
    ),
    NoticeFeature(
        feature_id="system_location",
        name="Operating-system folders",
        toggleable=False,
        floor_text=(
            "Writing into an operating-system folder is refused outright, in "
            "every mode. There is no switch for this one."
        ),
    ),
    NoticeFeature(
        feature_id="protected_path",
        name="HyperRelay's own safety files",
        toggleable=False,
        floor_text=(
            "Only you can change HyperRelay's safety settings, and only from this "
            "app. There is no switch for this one."
        ),
    ),
    NoticeFeature(
        feature_id="resolution_incomplete",
        name="Actions HyperRelay could not read",
        toggleable=False,
        floor_text=(
            "When HyperRelay cannot work out what an action would do, it asks you "
            "first. There is no switch for this one."
        ),
    ),
    NoticeFeature(
        feature_id="protected_restore",
        name="Automatic repair of safety files",
        toggleable=False,
        floor_text=(
            "A change to one of HyperRelay's safety files was put back as it was, "
            "and written to the decision log. There is no switch for this one."
        ),
    ),
)

_FLOOR_BY_ID: dict[str, NoticeFeature] = {f.feature_id: f for f in _FLOOR_FEATURES}


def _review_class_features() -> dict[str, NoticeFeature]:
    """The TOGGLEABLE half, derived from the rows the Security tab renders.

    Read at call time rather than at import, for the same reason
    ``band_marker_names`` is: a class that joins the tab joins the notices in the
    same breath, and a test can inject one to prove it.

    Fail-safe to EMPTY rather than raising: the payload builder runs the live
    co-occurrence resolver, so it is code that can fail, and a notice surface
    that raises would take an enforcement path down with it. An empty toggleable
    half means some notices go unbuilt; a raise means a verdict never returns.
    """
    try:
        from server.engine_rebuild.confinement.review_class_registry import (
            build_review_classes_payload,
        )

        out: dict[str, NoticeFeature] = {}
        for row in build_review_classes_payload():
            if not row.get("toggleable"):
                continue
            gid = row.get("group_id") or ""
            if not gid:
                continue
            out[gid] = NoticeFeature(
                feature_id=gid,
                name=row.get("label") or gid,
                toggleable=True,
                # The tab writes the group id verbatim into
                # data-security-class-toggle, so the anchor and the id are the
                # same string BY CONSTRUCTION rather than by a mapping that
                # could drift.
                settings_anchor=gid,
            )
        return out
    except Exception:                                  # pragma: no cover - fail-safe
        _log.warning("safety notice: review-class features unavailable", exc_info=True)
        return {}


def notice_features() -> dict[str, NoticeFeature]:
    """Every feature a notice may name, keyed by feature id.

    Floor first, then the derived toggleable rows. A collision would mean a floor
    id had been given to a control the user can switch; the floor entry wins here
    so the notice never claims switchability the registry did not declare, and a
    test fails on the collision by name rather than leaving it to this ordering.
    """
    features = dict(_review_class_features())
    features.update(_FLOOR_BY_ID)
    return features


def feature_ids_for_markers(markers: Optional[Iterable[str]]) -> tuple[str, ...]:
    """The toggle-group feature ids an action's review markers belong to.

    COMPLETE, NEVER TRUNCATED. Multi-reason is the common case rather than the
    edge -- a shell delete trips the command group AND the delete row -- so a
    notice naming one of several reasons is a partial answer the user then acts
    on, hunting for the switch that was not named. Every group is returned, in
    the tab's own display order, deduplicated so a group whose members were both
    tripped is named once.

    A marker with no switch contributes nothing: the fail-closed row is declared
    non-toggleable, and a floor row can carry no deep-link. Unknown marker
    strings contribute nothing either -- this is a lookup, never a parser.
    """
    if not markers:
        return ()
    try:
        from server.engine_rebuild.confinement.review_class_registry import (
            group_for_marker,
        )

        ordered: list[str] = []
        seen: set[str] = set()
        toggleable = _review_class_features()
        for marker in markers:
            if not isinstance(marker, str):
                continue
            group = group_for_marker(marker)
            gid = group.group_id if group is not None else marker
            if gid in toggleable and gid not in seen:
                seen.add(gid)
                ordered.append(gid)
        return tuple(ordered)
    except Exception:                                  # pragma: no cover - fail-safe
        _log.warning("safety notice: marker->feature resolution failed", exc_info=True)
        return ()


def _now_iso() -> str:
    """The audit stream's own timestamp shape, so the viewer's click-through
    compares two readings of one clock rather than two formats."""
    return datetime.now(timezone.utc).isoformat()


def build_notice(
    feature_id,
    *,
    session_id: str,
    ts: Optional[str] = None,
    summary: str = "",
) -> Optional[dict]:
    """The one place a notice payload is composed. Returns None for any id this
    registry does not declare -- see the module docstring's FAIL-CLOSED LOOKUP.

    ``summary`` is the enforcement point's short, user-facing sentence about what
    was stopped. It is passed in rather than templated here because only the call
    site knows what happened; the registry owns WHO fired and WHAT the user can
    do, which is exactly the split that keeps a second source of feature names
    from existing (plan rider 1).
    """
    if not isinstance(feature_id, str) or not feature_id:
        _log.warning("safety notice: non-string feature id %r ignored", feature_id)
        return None
    feature = notice_features().get(feature_id)
    if feature is None:
        _log.warning(
            "safety notice: feature id %r is not registered -- no notice built",
            feature_id,
        )
        return None
    return {
        "feature_id": feature.feature_id,
        "feature_name": feature.name,
        "toggleable": feature.toggleable,
        "settings_anchor": feature.settings_anchor,
        "floor_text": feature.floor_text,
        "summary": summary or "",
        "session_id": session_id or "",
        "ts": ts or _now_iso(),
    }


# The pending queue. One list per session, drained by the runner between the
# tool dispatch and the next stream event.
#
# A DICT RATHER THAN A FIELD ON THE DECISION, deliberately. The enforcement
# points that produce notices sit at four different layers -- the confinement
# gate, the integrity restore pass, the dispatcher's reviewer branch -- and only
# one of them returns anything the runner reads. Threading a notice through each
# of those return types would put a user-surface concern into signatures whose
# whole purpose is to stay decision-pure.
_PENDING: dict = {}
_PENDING_LOCK = threading.RLock()

# A single tool call can run the gate more than once (the re-dispatch after an
# approval replays it), and one action can resolve several effects into the same
# refusal. Both would print the same sentence twice, so a notice already queued
# for this session with the same feature and the same summary is dropped.
_DEDUP_KEYS = ("feature_id", "summary")


def emit(
    feature_id,
    *,
    session_id: str,
    summary: str = "",
    ts: Optional[str] = None,
) -> None:
    """Queue a notice for the user channel. NEVER raises, NEVER blocks.

    Called from enforcement paths, so its contract is the audit call site's: an
    emit failure costs the user one explanation and costs the verdict nothing.
    Every exception class is swallowed -- a narrower catch here would let a
    malformed payload's TypeError reach the code that was about to return a
    BLOCK.
    """
    try:
        notice = build_notice(
            feature_id, session_id=session_id, ts=ts, summary=summary,
        )
        if notice is None:
            return
        key = tuple(notice[k] for k in _DEDUP_KEYS)
        with _PENDING_LOCK:
            queue = _PENDING.setdefault(session_id or "", [])
            if any(tuple(q[k] for k in _DEDUP_KEYS) == key for q in queue):
                return
            queue.append(notice)
    except Exception:
        _log.warning("safety notice emit failed", exc_info=True)


def drain(session_id: str) -> list[dict]:
    """Take and clear this session's pending notices. Never raises.

    Drained rather than read so a notice is surfaced exactly once. The caller is
    the stream runner, which turns each entry into one ``safety_notice`` frame.
    """
    try:
        with _PENDING_LOCK:
            return _PENDING.pop(session_id or "", [])
    except Exception:                                  # pragma: no cover - fail-safe
        _log.warning("safety notice drain failed", exc_info=True)
        return []


def reset_for_tests() -> None:
    """Clear every queue. Test-support only; the queue is process state and a
    leftover notice from a previous test would surface in the next one."""
    with _PENDING_LOCK:
        _PENDING.clear()
