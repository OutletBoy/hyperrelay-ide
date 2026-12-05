"""a3_verdict_application.py -- the verdict-APPLICATION cluster for the A3 overseer
(ADR-057 decision 4 / ADR-063 / ADR-064): the pure functions and the result type that
turn a resolved ``A3Verdict`` (or ``A3Failure``) into the ``A3ReviewResult`` the
dispatcher applies. Split out of ``a3_overseer.py`` (sec-9 anti-monolith relief) --
``a3_overseer.py`` re-imports every name here into its own namespace so every
existing caller, test import, and monkeypatch seam keeps resolving unchanged.

Asymmetric authority is enforced structurally by ``combine_verdict``: an ``allow``
maps to zero added friction (the incoming decision passes through untouched), a
``card`` / ``refuse_recommend`` / any failure maps to a never_auto human card, and
the result is always ``max(incoming, a3)``. There is no code path by which A3 lowers
a decision below what the deterministic + confinement floor already assigned.

``_verdict_result`` (ADR-063) is the ONE place a verdict becomes a decision plus a
recommendation, mode-differentiated: BYPASS decides (allow runs; card/refuse becomes
a non-blocking refusal); AUTO demotes a promoted band action back to the pre-yolo
approval card carrying the verdict as a PRIVATE recommendation; every other mode's
band card gains the same recommendation while a promotion keeps the pre-R4
subtract-only ``combine_verdict`` card. The recommendation triple is USER-render-only
and the reason is scrubbed before it ever reaches a render surface.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Optional

from server.engine_rebuild.permission_engine import PermissionDecision, PermissionTier
from server.engine_rebuild.confinement.a3_client import A3Verdict
from server.engine_rebuild.confinement.audit_log import _scrub as _scrub_text

# A3-R6 (ADR-064 dec 3): the private consult-status suffix values for a failed-after-
# failover promotion / advisory consult. Their public CONSULT_STATUS_* siblings stay
# in a3_overseer.py (review() is their primary consumer).
_CONSULT_STATUS_FAILED_FAILOVER = "failed_after_failover"  # promotion consult failed both attempts
_CONSULT_STATUS_ADVISORY_FAILED = "advisory_failed"        # advisory consult failed -> strip-less card


def _failed_failover_status(kind: str) -> str:
    """The promotion-band consult-failed status with its reachability kind suffix."""
    return f"{_CONSULT_STATUS_FAILED_FAILOVER}:{kind}"


def _advisory_failed_status(kind: str) -> str:
    """The advisory-band consult-failed status with its reachability kind suffix."""
    return f"{_CONSULT_STATUS_ADVISORY_FAILED}:{kind}"


@dataclass(frozen=True)
class A3ReviewResult:
    """What the dispatcher gets back: the (possibly friction-raised) decision plus
    the verdict + reason for the audit stream, and whether A3 was actually spent.

    A3-R3 reviewer-failover honesty fields (all default absent, so every pre-R3
    construction is unchanged): when the configured/sentinel reviewer failed for a
    reachability reason and a stand-in reviewer produced the verdict instead,
    ``substituted`` is True and the three id/kind fields name what was swapped for
    what (surfaced on the card + the audit stream)."""
    decision: PermissionDecision
    a3_verdict: Optional[str]
    a3_reason: Optional[str]
    consulted: bool
    substituted: bool = False
    original_reviewer_id: Optional[str] = None
    original_failure_kind: Optional[str] = None
    fallback_reviewer_id: Optional[str] = None
    # A3-R4 (ADR-063 decision 2): set ONLY in bypass mode when the reviewer decided
    # to refuse (card/refuse_recommend). It signals the dispatcher to emit a terse,
    # rule-blind, NON-BLOCKING refusal instead of a card -- the turn continues. The
    # reviewer's reason NEVER shapes ``decision`` on this path; it rides ``a3_reason``
    # to the audit/post-hoc surfaces only (an explained refusal is an evasion oracle
    # for an injected agent). ``decision`` stays the pass-through auto-run tier.
    bypass_denied: bool = False
    # A3-R5 (ADR-063 decision 1 + 3): the reviewer's PRIVATE recommendation carried on
    # a band CARD -- verdict + SCRUBBED reason + reviewer display name. USER-RENDER-ONLY:
    # these ride the ApprovalRequestEvent to the card and are NEVER injected into the
    # model's context (the addendum-1 isolation extended from bypass to every mode).
    # Empty on every non-recommendation result (bypass, out-of-band, reviewer-unavailable
    # advisory) so a card with no reviewer read renders exactly as it did before R5.
    a3_recommendation: str = ""              # "allow" | "card" | "refuse_recommend" | ""
    a3_recommendation_reason: str = ""       # scrubbed reviewer reason (user-render-only)
    a3_recommendation_reviewer: str = ""     # reviewer display name (attribution on the card)
    # A3-R6 (ADR-064 dec 3): the explicit consult-status token (one of the module-level
    # CONSULT_STATUS_* / *_failed:<kind> vocabulary) so the audit line can enumerate
    # exactly which band actions ran or carded WITHOUT reviewer input -- ``a3_verdict``
    # is no longer the only (overloaded) record of a failed consult.
    a3_consult_status: str = ""
    # A3-R6 (ADR-064 dec 4): a recommendation/review was EXPECTED on this card but the
    # consult failed after failover (configured-but-unreachable). USER-render-only signal
    # for the subtle "Reviewer unavailable" card hint; False for a deliberately-OFF
    # reviewer (a clean card, no nag) and for every happy-path card.
    a3_reviewer_unavailable: bool = False


def _friction_rank(d: PermissionDecision) -> int:
    if d.tier is PermissionTier.BLOCK:
        return 3
    if d.tier is PermissionTier.ASK_USER:
        return 2 if d.never_auto else 1
    return 0  # SAFE_AUTO


def _verdict_to_decision(final_decision: PermissionDecision, outcome) -> PermissionDecision:
    """Map an A3 outcome to the decision representing the friction A3 asks for.
    ``allow`` adds nothing (returns the incoming decision object); everything else
    -- card, refuse recommendation, or any failure -- is a never_auto human card."""
    # A3-CQ #1: every string that originates OUTSIDE this module -- the reviewer
    # model's reason text AND transport/SDK exception detail -- passes the same
    # token-shape scrub the audit sink uses BEFORE it becomes a card reason (the
    # card renders it to the user; an SDK auth error can echo credential-shaped
    # fragments; the audit sink was scrubbed, this sink was not).
    if isinstance(outcome, A3Verdict):
        if outcome.verdict == "allow":
            return final_decision
        if outcome.verdict == "card":
            reason = f"A3 overseer flagged this auto-run for review: {_scrub_text(outcome.reason)}"
        else:  # refuse_recommend -- advisory only; A3 cannot itself deny (never a BLOCK)
            reason = f"A3 overseer recommends refusing this action: {_scrub_text(outcome.reason)}"
    else:  # A3Failure -> fail-safe card naming the failure
        reason = (
            f"A3 overseer unavailable ({outcome.kind}: {_scrub_text(outcome.detail)}) -- "
            "review before it auto-runs"
        )
    return PermissionDecision(
        tier=PermissionTier.ASK_USER,
        reason=reason,
        resolved_path=final_decision.resolved_path,
        never_auto=True,
    )


def combine_verdict(final_decision: PermissionDecision, outcome) -> PermissionDecision:
    """Return max(friction) of the incoming decision and A3's advisory outcome.
    A3 can only raise friction: if its synthetic decision is not strictly higher
    than the incoming one, the incoming decision passes through unchanged."""
    synthetic = _verdict_to_decision(final_decision, outcome)
    if _friction_rank(synthetic) > _friction_rank(final_decision):
        return synthetic
    return final_decision


def _is_bypass(mode) -> bool:
    """True for the bypass mode id (the one mode whose reviewer DECIDES; ADR-063)."""
    return (mode or "").strip().lower() == "bypass"


def _is_auto(mode) -> bool:
    """True for the auto mode id (the one mode that DEMOTES a promoted band action back
    to an approval card carrying the reviewer's recommendation; ADR-063 decision 1)."""
    return (mode or "").strip().lower() == "auto"


def _advisory_band(pre_decision: PermissionDecision, final_decision: PermissionDecision) -> bool:
    """ADR-063 decision 3 advisory band: a discretionary card the deterministic layer
    RAISED (pre ASK_USER, not never_auto) that STAYS a card (final ASK_USER, not
    never_auto) -- the chat/plan/code/semi_auto band cards that gain a private advisory
    recommendation without any posture change. Hard-floor / secret / dangerous-action
    ``never_auto`` cards are OUTSIDE (decision 4): the reviewer neither promotes past
    them nor advises on them. Distinct from ``in_band`` (the SAFE_AUTO promotion) so the
    two bands stay separable -- promotion carries decision authority, advisory does not."""
    return (
        pre_decision.tier is PermissionTier.ASK_USER
        and not pre_decision.never_auto
        and final_decision.tier is PermissionTier.ASK_USER
        and not final_decision.never_auto
    )


def _reviewer_display(reviewer) -> str:
    """The reviewer's display name for the recommendation attribution (or empty when the
    reviewer object carries neither a display name nor an id). Pure; never raises."""
    if reviewer is None:
        return ""
    return (
        getattr(reviewer, "display_name", None)
        or getattr(reviewer, "agent_id", None)
        or ""
    )


def _fallback_note(fallback) -> str:
    """The user-facing substitution line appended to a fallback CARD (BCG-authored
    original copy). Names the stand-in reviewer so the card is honest about who
    judged the action after the configured reviewer could not be reached."""
    name = (
        getattr(fallback, "display_name", None)
        or getattr(fallback, "agent_id", None)
        or "a stand-in reviewer"
    )
    return (
        f" This action was reviewed by a stand-in agent ({name}) because the "
        "configured reviewer could not be reached."
    )


def _verdict_result(
    pre_decision: PermissionDecision,
    final_decision: PermissionDecision,
    outcome,
    mode,
    *,
    promotion: bool,
    reviewer=None,
    substituted: bool = False,
    original_reviewer_id: Optional[str] = None,
    original_failure_kind: Optional[str] = None,
    fallback_reviewer_id: Optional[str] = None,
    fallback=None,
    session_id: str = "",
    effect_set=None,
    tool_input=None,
) -> A3ReviewResult:
    """Apply a concrete A3 VERDICT per the mode-differentiated rule (ADR-063 / ADR-177):

    * **BYPASS** (ADR-063 decision 2): ``allow`` runs; ``card`` / ``refuse_recommend`` ->
      a NON-BLOCKING ``bypass_denied`` refusal (rule-blind).
    * **AUTO** (ADR-177, amends ADR-063 decision 1): the reviewer DECIDES. ``allow`` runs
      (promoting never_auto/repl asks cleared by the reviewer) and resets the consecutive-
      block streak; ``card`` / ``refuse_recommend`` records in Recently blocked and counts
      toward the pause limit, returning a NON-BLOCKING refusal the AI reads (or a pause card
      once 3 in a row or 20 in the chat are reached). Any unknown verdict word cards.
    * **OTHER modes** (ADR-063 decision 3): unchanged -- band cards gain the private
      recommendation; semi_auto EDIT keeps subtract-only ``combine_verdict``.
    """
    common = dict(
        substituted=substituted,
        original_reviewer_id=original_reviewer_id,
        original_failure_kind=original_failure_kind,
        fallback_reviewer_id=fallback_reviewer_id,
    )
    verdict = outcome.verdict

    # -- BYPASS decides (R4 / ADR-063 decision 2) -- no recommendation surfaces ------
    if _is_bypass(mode):
        if verdict == "allow":
            return A3ReviewResult(
                final_decision, verdict, outcome.reason, consulted=True, **common
            )
        return A3ReviewResult(
            final_decision, verdict, outcome.reason, consulted=True,
            bypass_denied=True, **common,
        )

    # -- AUTO decides (R1 / ADR-177, amends ADR-063 decision 1) ----------------------
    if _is_auto(mode):
        from server.engine_rebuild.confinement import auto_walls

        if verdict == "allow":
            auto_walls.record_auto_allow(session_id)
            allowed = final_decision
            if allowed.tier is not PermissionTier.SAFE_AUTO:
                allowed = dataclasses.replace(
                    allowed,
                    tier=PermissionTier.SAFE_AUTO,
                    reason=f"auto-approved by reviewer ({allowed.reason})",
                    never_auto=False,
                )
            return A3ReviewResult(
                allowed, verdict, outcome.reason, consulted=True, **common
            )
        if verdict in ("card", "refuse_recommend"):
            tname = getattr(effect_set, "tool_name", "") if effect_set is not None else ""
            rec = auto_walls.record_auto_block(
                session_id,
                tname,
                tool_input,
                reason=outcome.reason or "",
                category=verdict,
                effect_set=effect_set,
            )
            if rec.paused:
                pause_card = PermissionDecision(
                    tier=PermissionTier.ASK_USER,
                    reason=rec.pause_reason,
                    resolved_path=final_decision.resolved_path,
                    never_auto=True,
                )
                return A3ReviewResult(
                    pause_card, verdict, outcome.reason, consulted=True, **common
                )
            refusal = PermissionDecision(
                # SAFETY-NOTICE-EXEMPT: auto mode's reviewer refusal -- its plain words are the tool result the person sees in the chat; the Recently blocked list (realauto part b) shows it again
                tier=PermissionTier.BLOCK,
                reason=auto_walls.format_auto_block_reason(outcome.reason or "", category=verdict),
                resolved_path=final_decision.resolved_path,
                never_auto=False,
            )
            return A3ReviewResult(
                refusal, verdict, outcome.reason, consulted=True, **common
            )
        unknown_card = PermissionDecision(
            tier=PermissionTier.ASK_USER,
            reason=f"A3 overseer returned unknown verdict ({verdict!r}) -- review before it auto-runs",
            resolved_path=final_decision.resolved_path,
            never_auto=True,
        )
        return A3ReviewResult(
            unknown_card, verdict, outcome.reason, consulted=True, **common
        )

    # Every other mode surfaces the PRIVATE recommendation (reason SCRUBBED before render).
    rec = dict(
        a3_recommendation=verdict,
        a3_recommendation_reason=_scrub_text(outcome.reason or ""),
        a3_recommendation_reviewer=_reviewer_display(reviewer),
    )

    # -- OTHER modes with a PROMOTION (semi_auto EDIT): pre-R4 subtract-only card ------
    if promotion:
        decision = combine_verdict(final_decision, outcome)
        carded = _friction_rank(decision) > _friction_rank(final_decision)
        if substituted and fallback is not None and carded:
            decision = dataclasses.replace(
                decision, reason=decision.reason + _fallback_note(fallback)
            )
        if carded:
            return A3ReviewResult(
                decision, verdict, outcome.reason, consulted=True, **rec, **common
            )
        # an ``allow`` added no friction -> the auto-run proceeds; no card, no recommendation.
        return A3ReviewResult(decision, verdict, outcome.reason, consulted=True, **common)

    # -- NATURAL discretionary card (advisory only): decision returned VERBATIM --------
    # covers code / plan / semi_auto-exec cards AND auto+repl (a card, not a promotion).
    return A3ReviewResult(
        final_decision, verdict, outcome.reason, consulted=True, **rec, **common
    )
