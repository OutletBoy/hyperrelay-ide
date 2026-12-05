"""a3_overseer.py -- the band filter + verdict application + fail-safe for the A3
overseer (ADR-057 decision 4). This is the module the dispatcher consults after
yolo promotion: it decides whether the action is in A3's band, runs the one-shot
client when it is, and folds A3's advisory verdict into the decision by taking the
MAXIMUM friction of the two. A3 can only ever raise friction -- never lower it.

Asymmetric authority is enforced structurally by ``combine_verdict``: an ``allow``
maps to zero added friction (the incoming decision passes through untouched), a
``card`` / ``refuse_recommend`` / any failure maps to a never_auto human card, and
the result is always ``max(incoming, a3)``. There is no code path by which A3 lowers
a decision below what the deterministic + confinement floor already assigned.

Fail-safe (ADR-057 decision 4, SOURCE-SPLIT per A3-R1/R3; recorded as ADR-061): a
reachability failure -- timeout, transport, malformed reply, or an unresolvable
reviewer -- first gets ONE bounded failover attempt (A3-R3); if that too fails, the
posture SPLITS on config provenance: ``source="user"`` (an explicit opt-in) folds to
a never_auto card -- the opt-in is a guarantee; ``source="default"`` (a fresh
install) degrades to the pre-A3 floor and runs UNREVIEWED, honestly labeled. The
hard floor is unaffected either way: ``in_band`` excludes every never_auto floor
card, so the default-source degrade can only release A3's own discretionary veto,
never a floor hold. ``review`` never raises into the pipeline; an INTERNAL error
(the outer guard) still always fail-safes to a card, regardless of source.

Import discipline: like ``gate``, this module is NOT re-exported through
``confinement/__init__`` (which ``permission_engine`` runs at load) -- the dispatcher
imports it lazily -- so importing the engine value types here is cycle-free.

Module split (sec-9 anti-monolith relief): the verdict-APPLICATION cluster --
``A3ReviewResult``, ``combine_verdict``, ``_verdict_to_decision``, ``_friction_rank``,
``_is_bypass``, ``_is_auto``, ``_advisory_band``, ``_reviewer_display``,
``_fallback_note``, ``_verdict_result``, and the failed-consult suffix helpers --
lives in ``a3_verdict_application.py``. This module re-imports every one of those
names into its own namespace below, so every existing caller, test import, and
monkeypatch seam resolves exactly as before the split.
"""
from __future__ import annotations

import dataclasses
import logging
from typing import Optional

from server.engine_rebuild.permission_engine import PermissionDecision, PermissionTier
from server.engine_rebuild.confinement.a3_client import (
    A3Verdict,
    A3Failure,
    build_review_payload,
    request_review,
    resolve_reviewer,
    auto_resolve_reviewer,
    reviewer_provider,
)
from server.engine_rebuild.confinement.a3_config import (
    A3Config,
    load_a3_config,
    is_below_floor,
    A3_REVIEWER_CURRENT,
    A3_FALLBACK_AUTO,
)
from server.engine_rebuild.confinement.a3_verdict_application import (
    A3ReviewResult,
    combine_verdict,
    _friction_rank,
    _verdict_to_decision,
    _is_bypass,
    _is_auto,
    _advisory_band,
    _reviewer_display,
    _fallback_note,
    _verdict_result,
    _failed_failover_status,
    _advisory_failed_status,
)

_log = logging.getLogger(__name__)

_UNSET = object()

# A3-R6 (ADR-064 dec 3): the explicit consult-status vocabulary. THE priority item --
# ``a3_verdict:null`` was overloaded ("marker-free, never consulted" AND "consult FAILED,
# ran/carded with no reviewer input"), so a post-hoc security review could not tell which
# band actions went UNREVIEWED. Every review() return sets exactly one of these on the
# result; the dispatcher threads it to the audit line. The two failure values carry the
# reachability ``:<kind>`` suffix (transport/timeout/malformed/below_floor/unresolved/error)
# so the audit distinguishes WHY a consult produced no verdict.
CONSULT_STATUS_NOT_IN_BAND = "not_in_band"          # action outside both consult bands
CONSULT_STATUS_DISABLED = "disabled"                # A3 off -> no consult
CONSULT_STATUS_MARKER_FREE = "marker_free_skipped"  # in-band but no risk marker (Standard)
CONSULT_STATUS_VERDICT = "verdict"                  # a reviewer verdict was obtained
# e2-s1 (R-3): the user switched off every review class this action belongs to. The
# marker names follow the prefix (comma-joined when an action trips several), so a
# post-hoc reader can tell WHICH setting quieted the review -- distinguishable from
# `marker_free_skipped`, which means "nothing risky here", not "the user chose this".
# AUDIT + USER SURFACES ONLY (rail R3 / census E5): a model-readable "review skipped
# by your setting" note would be a map of the dark lane.
CONSULT_STATUS_DISABLED_CLASS_PREFIX = "disabled_class:"
# _CONSULT_STATUS_FAILED_FAILOVER / _CONSULT_STATUS_ADVISORY_FAILED and their
# _failed_failover_status()/_advisory_failed_status() suffix helpers, plus
# A3ReviewResult itself, moved to a3_verdict_application.py (imported above).


def in_band(pre_decision: PermissionDecision, final_decision: PermissionDecision) -> bool:
    """A3's band = the ADR-053 promotion: the deterministic layer WOULD have asked
    (pre ASK_USER, not a never_auto floor card) but yolo promoted it to auto-run
    (final SAFE_AUTO). Native safe reads, human cards, and BLOCKs are all out."""
    return (
        pre_decision.tier is PermissionTier.ASK_USER
        and not pre_decision.never_auto
        and final_decision.tier is PermissionTier.SAFE_AUTO
    )


def indicator_state(config: A3Config, below_floor: bool) -> str:
    """The mode-indicator honesty state: 'reviewed' only when A3 is on AND its
    reviewer clears the trust floor; 'unreviewed' when off or below-floor."""
    if config.enabled and not below_floor:
        return "reviewed"
    return "unreviewed"


def _failsafe(final_decision: PermissionDecision, kind: str, detail: str) -> A3ReviewResult:
    decision = _verdict_to_decision(final_decision, A3Failure(kind, detail))
    return A3ReviewResult(decision=decision, a3_verdict=kind, a3_reason=detail, consulted=True)


def _load_config() -> A3Config:
    try:
        from server.routes.shared_state import state
        return load_a3_config(getattr(state, "relay_dir", "") or "")
    except Exception:
        return A3Config()  # fresh default: ON, source="default" (posture split keeps it safe)


def _reviewer_id_for_consult(config: A3Config, acting_agent_id: Optional[str]) -> Optional[str]:
    """The agent id to resolve for THIS consult. Pure -- no I/O.

    A3-R2: the "Current LLM" sentinel maps to the ACTING agent of the turn (or None
    when the acting agent is unknown -- the posture split then governs; 'current' means
    current, never an auto fallback). A normal stored id maps to itself; an empty id
    maps to None (the caller's READ-ONLY auto-resolution path handles empty)."""
    if config.reviewer_agent_id == A3_REVIEWER_CURRENT:
        return (acting_agent_id or "").strip() or None
    return config.reviewer_agent_id or None


def _resolve_from_config(config: A3Config, acting_agent_id: Optional[str] = None):
    """Resolve the active reviewer for a consult. A3-R1: when no reviewer is configured
    (empty id) fall to READ-ONLY auto-resolution -- the first above-floor roster agent --
    so default-ON is a real 'reviewed' state, not vacuous. A3-R2: the "Current LLM"
    sentinel resolves to the ACTING agent (never auto-resolves). Never writes config."""
    try:
        from server.routes.shared_state import state
        relay_dir = getattr(state, "relay_dir", "") or ""
        from server.agent_manager import get_agent_manager
        am = get_agent_manager(relay_dir)
        if config.reviewer_agent_id == A3_REVIEWER_CURRENT:
            target = _reviewer_id_for_consult(config, acting_agent_id)
            if target is None:
                return None       # no acting agent -> unresolved -> posture split governs
            return resolve_reviewer(relay_dir, am, target)
        if config.reviewer_agent_id:
            return resolve_reviewer(relay_dir, am, config.reviewer_agent_id)
        return auto_resolve_reviewer(relay_dir, am)
    except Exception:
        return None


# A3-R2 diagnostic canary: when the reviewer is the "Current LLM" sentinel and the
# ONE-SHOT review transport fails, the same model is (by construction) the one streaming
# the chat -- so a transport failure here while chat works is a HyperRelay-side review
# problem, not the user's agent. Surfaced loudly on the fail-safe card (the LA property:
# same model working in chat + failing in review = our bug).
_CURRENT_LLM_TRANSPORT_NOTE = (
    " Note: the reviewer is set to your current chat model, so this is a "
    "HyperRelay-side review transport issue -- if that model is answering in chat "
    "normally, the problem is our review call, not your agent."
)


# --------------------------------------------------------------------------- #
# A3-R3 -- REVIEWER FAILOVER (LA-directed 2026-07-20).                          #
# When an in-band consult fails for a REACHABILITY reason (the configured or    #
# sentinel reviewer is unreachable / unresolvable / a below-floor sentinel),   #
# A3 makes exactly ONE fallback attempt against the next qualified above-floor  #
# roster agent instead of pausing the turn -- preserving walk-away autonomy     #
# while keeping every trust guarantee. A VERDICT (allow/card/refuse) is a       #
# judgment, NOT a reachability failure, and NEVER triggers failover (re-rolling #
# a card on another model would let availability-shopping weaken review).       #
# --------------------------------------------------------------------------- #


def _scan_roster_for_fallback(relay_dir: str, agent_manager, exclude_ids):
    """A3-R3 fallback pick. Mirrors ``auto_resolve_reviewer``'s READ-ONLY scan
    discipline EXACTLY -- same roster order (``list_agents`` natural order), same
    trust floor (below-floor/local skipped, req 4), same ``resolve_reviewer``
    validation -- with the SOLE addition of an exclusion set (the agent ids already
    failed this consult, req 2). It is NOT a second roster-ORDER definition: the
    order + floor + resolve are the client's; only the exclusion filter is new.

    R3 cannot extend ``auto_resolve_reviewer`` with an exclude param (a3_client is
    outside this slice's territory / the transport bright line, req 7), so the scan
    is reproduced here reusing the client's own predicates. Never writes config;
    never raises."""
    try:
        roster = agent_manager.list_agents(redact_keys=True)
    except Exception:
        return None
    if not isinstance(roster, list):
        return None
    for record in roster:
        if not isinstance(record, dict):
            continue
        aid = (record.get("id") or record.get("agent_id") or "").strip()
        if not aid or aid in exclude_ids:
            continue
        if is_below_floor(reviewer_provider(record)):
            continue  # keyless/local is below the trust floor -> never an auto fallback
        resolved = resolve_reviewer(relay_dir, agent_manager, aid)
        if resolved is not None:
            return resolved
    return None


def _configured_fallback_id(config: Optional[A3Config], acting_agent_id) -> Optional[str]:
    """A3-R6 (ADR-064 dec 2): the EXPLICITLY configured fallback agent id, or None when
    the fallback is the "auto" sentinel (-> the roster scan). The "Current LLM" sentinel
    is handled defensively (resolve to the acting agent) even though the fallback widget
    does not offer it. Pure -- no I/O."""
    if config is None:
        return None
    fid = (getattr(config, "fallback_reviewer_id", "") or "").strip()
    if not fid or fid == A3_FALLBACK_AUTO:
        return None
    if fid == A3_REVIEWER_CURRENT:
        return (acting_agent_id or "").strip() or None
    return fid


def _resolve_fallback(exclude_ids, config: Optional[A3Config] = None, acting_agent_id=None):
    """READ-ONLY resolution of ONE fallback reviewer. A3-R6 (ADR-064 dec 2) precedence:
    an EXPLICITLY configured fallback wins when it is resolvable AND is not the same
    reviewer that just failed (fallback == primary -> auto-scan instead, never consult the
    same reviewer twice); otherwise the R3 auto-scan picks the next above-floor roster
    agent not already failed this consult.

    A configured fallback is trusted VERBATIM -- a manual below-floor pick is honored,
    mirroring the R3 manual-primary invariant (a deliberate user choice is not floor-gated;
    only the AUTO scan enforces the trust floor). Acquires the relay dir + agent manager
    like ``_resolve_from_config``; no bound relay dir -> no roster context -> no fallback.
    Governs BOTH consult bands (promotion + advisory) because every consult reaches this
    ONE seam -- there is no second fallback-resolution path. Never raises."""
    try:
        from server.routes.shared_state import state
        relay_dir = getattr(state, "relay_dir", "") or ""
        if not relay_dir:
            return None
        from server.agent_manager import get_agent_manager
        am = get_agent_manager(relay_dir)
        # (1) the configured fallback, trusted verbatim -- unless it duplicates the failed
        # primary (in exclude_ids), in which case fall through to the auto-scan.
        fid = _configured_fallback_id(config, acting_agent_id)
        if fid and fid not in exclude_ids:
            resolved = resolve_reviewer(relay_dir, am, fid)
            if resolved is not None:
                return resolved
            # configured-but-unresolvable -> fall through to the auto-scan (never fail
            # the whole failover just because the named stand-in is gone).
        # (2) the R3 auto-scan: next above-floor roster agent, excluding the failed set.
        return _scan_roster_for_fallback(relay_dir, am, exclude_ids)
    except Exception:
        return None


def _primary_id_for_exclude(config: A3Config, acting_agent_id, primary):
    """The agent id of the primary reviewer to EXCLUDE from the fallback scan --
    the resolved reviewer's own id, or (when it never resolved) the id it WOULD have
    resolved to (a normal stored id, or the sentinel's acting agent). None when there
    is nothing concrete to exclude (empty/auto config)."""
    rid = getattr(primary, "agent_id", None) if primary is not None else None
    if rid:
        return rid
    if config.reviewer_agent_id == A3_REVIEWER_CURRENT:
        return _reviewer_id_for_consult(config, acting_agent_id)
    return config.reviewer_agent_id or None


def _original_kind(original_failure, primary_below_floor: bool) -> str:
    """The failure-kind label recorded on a substitution: the reachability kind when
    the primary was consulted and failed, ``below_floor`` for a below-floor sentinel
    that was skipped, else ``unresolved`` (the primary never resolved)."""
    if original_failure is not None:
        return original_failure.kind
    return "below_floor" if primary_below_floor else "unresolved"


def _exhausted(final_decision, config, original_failure, is_current_transport,
               *, mode: Optional[str] = None) -> A3ReviewResult:
    """Failover produced no verdict (no fallback resolved, or the fallback ALSO failed
    for a reachability reason). In AUTO (ADR-177), a reviewer failure ALWAYS cards
    regardless of source -- auto fails to asking, never to running. In other modes,
    the existing source-split posture governs unchanged."""
    if config.source == "default" and not _is_auto(mode):
        # additive posture: degrade to the pre-A3 floor (the auto-run passes through).
        return A3ReviewResult(final_decision, None, None, consulted=False)
    if original_failure is not None:
        decision = combine_verdict(final_decision, original_failure)
        if is_current_transport:
            decision = dataclasses.replace(
                decision, reason=decision.reason + _CURRENT_LLM_TRANSPORT_NOTE
            )
        return A3ReviewResult(
            decision, original_failure.kind, original_failure.detail, consulted=True
        )
    # the primary was unresolvable (or a below-floor sentinel) and no fallback resolved.
    return _failsafe(final_decision, "unprovisioned", "no usable A3 reviewer configured")


def _user_excluded_status(config: A3Config, markers) -> str:
    """e2-s1 R-3. Return the audit status token when EVERY review class this action
    trips has been switched off by the user, else "".

    EXCLUSION, not marker-filtering. Filtering the disabled markers out and then
    running the old gate reads naturally and behaves correctly at STANDARD -- but at
    STRICT it makes every sub-toggle a DEAD CONTROL, because STRICT consults each
    in-band promotion regardless of markers. A switch that silently does nothing is
    worse than no switch, so the user's choice wins at both sensitivities.

    ENTIRELY-WITHIN is the boundary, deliberately narrow: an action that trips a
    disabled class AND an enabled one still consults. The alternative would let
    "stop reviewing Commands" also stop reviewing every delete that happens to run
    through a shell -- the widest possible reading of a narrow switch.

    Intersecting with ``toggleable_markers()`` is defence in depth, not ceremony:
    persistence coercion already strips non-toggleable entries, but a caller that
    builds an A3Config directly must not be able to open a dark lane through the one
    gate that would honour it.
    """
    if not markers:
        return ""
    from server.engine_rebuild.confinement.review_class_registry import (
        toggleable_markers,
    )
    disabled = frozenset(config.disabled_classes) & toggleable_markers()
    if not disabled or not set(markers) <= disabled:
        return ""
    return CONSULT_STATUS_DISABLED_CLASS_PREFIX + ",".join(sorted(set(markers)))


def _consult_decision(config: A3Config, effect_set) -> tuple[bool, str]:
    """The A3-R4 band gate (ADR-062) with e2-s1's R-3 exclusion folded in. Returns
    ``(should_consult, skip_status)``; the status is meaningful only when the first
    element is False, and the caller records it verbatim on the result.

    STRICT consults every in-band promotion (the pre-R4 behavior); STANDARD consults
    only marker-bearing promotions -- a routine promotion runs consult-free (no
    reviewer call, no a3 audit line: the CC-parity token economy). BOTH now yield to
    a user who has switched off every class the action belongs to.

    Markers are pure EffectSet-only (a3_band.py) -- no task context, no mode -- so
    the ADR-057 isolation holds and a poisoned conversation cannot talk the band
    down. Note the marker computation now runs at STRICT too (it used to
    short-circuit): the gate cannot know whether an action lies entirely inside a
    disabled class without knowing which classes it trips. ``consult_markers`` is
    pure and fail-closed, so the added call costs a dict walk and can only ever
    return MORE review.
    """
    from server.engine_rebuild.confinement.a3_band import consult_markers
    markers = consult_markers(effect_set)
    excluded = _user_excluded_status(config, markers)
    if excluded:
        return False, excluded
    if config.sensitivity == "strict":
        return True, ""
    if markers:
        return True, ""
    return False, CONSULT_STATUS_MARKER_FREE


def _with_consult_status(result: A3ReviewResult, status: str, **extra) -> A3ReviewResult:
    """R6-CQ minor consolidation: the 4 near-identical
    ``dataclasses.replace(result, a3_consult_status=..., ...)`` sites in ``review()``
    collapsed into one helper. Pure control-flow; zero behavior change."""
    return dataclasses.replace(result, a3_consult_status=status, **extra)


def _bypass_runs_unreviewed(result: A3ReviewResult, final_decision: PermissionDecision,
                            mode: Optional[str]) -> A3ReviewResult:
    """truebypass B4: in bypass mode an unreachable reviewer never turns a promoted
    run back into a card -- the action runs as bypass decided, unreviewed, with the
    failure kept on the record (`a3_consult_status`)."""
    if (mode or "").strip().lower() != "bypass":
        return result
    _log.info("A3 reviewer unreachable in bypass (%s); running per B4", result.a3_consult_status)
    return dataclasses.replace(result, decision=final_decision, a3_verdict=None, a3_reason=None,
                               consulted=False, bypass_denied=False,
                               a3_reviewer_unavailable=False)


def _finish_exhausted(
    final_decision: PermissionDecision,
    config: A3Config,
    original_failure,
    primary_below_floor: bool,
    original_is_current_transport: bool,
    *,
    mode: Optional[str],
    advisory: bool,
    auto_mode: bool,
) -> A3ReviewResult:
    """Resolve a consult whose primary + one fallback both produced no verdict."""
    exhaust_kind = _original_kind(original_failure, primary_below_floor)
    attempted = original_failure is not None
    if advisory:
        if attempted:
            _log.info(
                "A3 advisory consult failed (%s) after failover; card renders "
                "without a recommendation", exhaust_kind,
            )
        else:
            _log.info(
                "A3 advisory consult skipped (reviewer unresolvable or below-floor "
                "sentinel) and no fallback resolved; card renders without a recommendation"
            )
        return A3ReviewResult(
            final_decision, None, None, consulted=True,
            a3_consult_status=_advisory_failed_status(exhaust_kind),
            a3_reviewer_unavailable=attempted,
        )
    if attempted and config.source == "default" and not auto_mode:
        _log.debug(
            "A3 promotion consult failed (%s) after failover; default-source config "
            "degrades to the pre-A3 floor (runs unreviewed, honestly labeled)", exhaust_kind,
        )
    exhausted = _exhausted(
        final_decision, config, original_failure, original_is_current_transport, mode=mode,
    )
    carded = exhausted.decision.tier is PermissionTier.ASK_USER
    return _bypass_runs_unreviewed(_with_consult_status(
        exhausted,
        _failed_failover_status(exhaust_kind),
        a3_reviewer_unavailable=attempted and carded,
    ), final_decision, mode)


def _resolve_primary(config: A3Config, acting_agent_id: Optional[str], is_current: bool, _reviewer):
    """Resolve the primary reviewer and whether a Current-LLM sentinel hit below-floor."""
    if _reviewer is not _UNSET:
        return _reviewer, False
    primary = _resolve_from_config(config, acting_agent_id)
    primary_below_floor = (
        is_current and primary is not None and is_below_floor(primary.provider)
    )
    return primary, primary_below_floor


def _non_auto_gate(effect_set, final_decision: PermissionDecision, promotion: bool, advisory: bool, _config):
    """Pre-consult band/config/marker gate for non-auto modes."""
    if not (promotion or advisory):
        return A3ReviewResult(final_decision, None, None, consulted=False,
                              a3_consult_status=CONSULT_STATUS_NOT_IN_BAND), None
    config = _config if _config is not None else _load_config()
    if not config.enabled:
        return A3ReviewResult(final_decision, None, None, consulted=False,
                              a3_consult_status=CONSULT_STATUS_DISABLED), config
    should_consult, skip_status = _consult_decision(config, effect_set)
    if not should_consult:
        return A3ReviewResult(final_decision, None, None, consulted=False,
                              a3_consult_status=skip_status), config
    return None, config


async def review(
    effect_set,
    pre_decision: PermissionDecision,
    final_decision: PermissionDecision,
    *,
    session_id: str,
    mode: Optional[str] = None,
    acting_agent_id: Optional[str] = None,
    tool_input: Optional[dict] = None,
    workspace_root: str = "",
    person_request=_UNSET,
    _config: Optional[A3Config] = None,
    _reviewer=_UNSET,
    _client_call=None,
    _fallback=_UNSET,
) -> A3ReviewResult:
    """Consult A3 on an in-band action and fold its verdict in by mode policy (ADR-057/063/064/177).

    Never raises. Auto-mode prelude, pause card, reviewer-off card, and consult override live
    in ``auto_walls.pre_review`` (H8). Injection seams: ``_config``, ``_reviewer``,
    ``_client_call``, ``_fallback``.
    """
    auto_mode = _is_auto(mode)
    promotion = in_band(pre_decision, final_decision)
    advisory = (not promotion) and _advisory_band(pre_decision, final_decision)
    try:
        from server.engine_rebuild.confinement import auto_walls

        if auto_mode:
            short, config, promotion, advisory = auto_walls.pre_review(
                effect_set, pre_decision, final_decision,
                session_id=session_id, promotion=promotion, advisory=advisory,
                config=_config, load_config=_load_config, consult_decision=_consult_decision,
                tool_input=tool_input, workspace_root=workspace_root,
            )
        else:
            short, config = _non_auto_gate(effect_set, final_decision, promotion, advisory, _config)
        if short is not None:
            return short

        is_current = config.reviewer_agent_id == A3_REVIEWER_CURRENT
        resolved_pr = (
            auto_walls.resolve_turn_person_request()
            if person_request is _UNSET
            else person_request
        )
        payload = build_review_payload(
            effect_set, pre_decision, final_decision, mode=mode or "",
            tool_input=tool_input, person_request=resolved_pr,
        )

        async def _consult(reviewer):
            if _client_call is not None:
                return await _client_call(reviewer, payload, session_id=session_id)
            return await request_review(reviewer, payload)

        primary, primary_below_floor = _resolve_primary(config, acting_agent_id, is_current, _reviewer)
        original_failure = None
        original_is_current_transport = False
        if primary is not None and not primary_below_floor:
            outcome = await _consult(primary)
            if isinstance(outcome, A3Verdict):
                return _with_consult_status(
                    _verdict_result(
                        pre_decision, final_decision, outcome, mode,
                        promotion=promotion, reviewer=primary,
                        session_id=session_id, effect_set=effect_set, tool_input=tool_input,
                    ),
                    CONSULT_STATUS_VERDICT,
                )
            original_failure = outcome
            original_is_current_transport = is_current and outcome.kind == "transport"

        primary_id = _primary_id_for_exclude(config, acting_agent_id, primary)
        fallback = (
            _fallback if _fallback is not _UNSET
            else _resolve_fallback({primary_id} if primary_id else set(), config, acting_agent_id)
        )
        if fallback is not None:
            outcome2 = await _consult(fallback)
            if isinstance(outcome2, A3Verdict):
                return _with_consult_status(
                    _verdict_result(
                        pre_decision, final_decision, outcome2, mode,
                        promotion=promotion, reviewer=fallback, substituted=True,
                        original_reviewer_id=primary_id,
                        original_failure_kind=_original_kind(original_failure, primary_below_floor),
                        fallback_reviewer_id=getattr(fallback, "agent_id", None),
                        fallback=fallback,
                        session_id=session_id, effect_set=effect_set, tool_input=tool_input,
                    ),
                    CONSULT_STATUS_VERDICT,
                )

        return _finish_exhausted(
            final_decision, config, original_failure, primary_below_floor,
            original_is_current_transport, mode=mode, advisory=advisory, auto_mode=auto_mode,
        )
    except Exception:
        _log.warning("A3 overseer errored; carding fail-safe", exc_info=True)
        if advisory:
            return A3ReviewResult(
                final_decision, None, None, consulted=True,
                a3_consult_status=_advisory_failed_status("error"),
            )
        return _bypass_runs_unreviewed(_with_consult_status(
            _failsafe(final_decision, "error", "A3 overseer internal error"),
            _failed_failover_status("error"),
        ), final_decision, mode)
