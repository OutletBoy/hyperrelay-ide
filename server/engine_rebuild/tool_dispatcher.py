"""tool_dispatcher.py -- async tool-execution pipeline.

One call site: dispatch_tool_use(tool_use, ctx, registry, permission_engine, storage).
Takes a ToolUseBlock from the agent loop, runs it through the full pipeline,
returns (ToolResultBlock, DispatchLogEntry). Never raises.

Pipeline order (each stage produces an error block on failure and short-circuits):
  1. Registry lookup by tool_use.name.
  1.5. AXIS-1 live-mode availability gate (ADR-065): is_tool_available(name, live mode).
       A tool the LIVE mode does not expose is refused (non-carding), even for a
       user-approved re-dispatch, even mid-turn -- runs BEFORE permission so no
       posture path can bypass it.
  2. permission_engine.check_permission + apply_yolo; a web call the mode approved
     gets a grant for that ONE call (egress.seam_grant / call_scope, webreach D1+D2).
  3. Layer-3 schema (only for StructuredOutputTool when its schema is non-None).
  4. tool.validate(params, ctx).
  5. tool.execute(params, ctx); await if awaitable.
  6-7. result_show.show_result: store the WHOLE result first (over the threshold or the
       limit, a store present, the tool allowing it), then show -- a placeholder naming
       its handle, or a head-and-tail cut with a marker line (an error is never replaced).

ToolResultBlock is defined locally here during Wave 1; Sprint 3L-gamma
relocates the definition to stream_events.py and re-exports it through
this module so existing import paths keep resolving.
"""
from __future__ import annotations

import asyncio
import dataclasses
import functools
import logging
import time
from pathlib import Path
from typing import Optional

from server.engine_rebuild.confinement.audit_log import AuditLog
from server.engine_rebuild import mode_state, tool_execute, turn_cancel
from server.engine_rebuild.mode_policy import is_tool_available
from server.engine_rebuild.config_write_guard import params_refusal as _config_write_refusal
from server.engine_rebuild.confinement import egress as _egress  # the web seam (webreach)
from server.engine_rebuild.result_show import show_result
from server.engine_rebuild.permission_engine import (
    PermissionDecision,
    PermissionEngine,
    PermissionTier,
)
from server.engine_rebuild.stream_events import ToolResultBlock, ToolUseBlock
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult
from server.engine_rebuild.tool_result_storage import ToolResultStorage
from server.engine_rebuild.tools.structured_output_tool import StructuredOutputTool
# Placeholder composers moved to turn_budget.py (CQ-N1 fix: the runner's
# canonical-order aggregate spillover composes the same placeholder). Re-exported
# here so existing import sites (offload BCG suite, result_fetch tests) resolve.
from server.engine_rebuild.turn_budget import (  # noqa: F401  (re-exports)
    _bucket_size,
    _offload_placeholder,
)

__all__ = [
    "ToolResultBlock",
    "DispatchLogEntry",
    "dispatch_tool_use",
    "SAFETY_WRITE_REFUSAL_MESSAGE",
]

_log = logging.getLogger(__name__)

# A3-R4 (ADR-063 decision 2 + addendum 1): the model-facing text of a bypass
# reviewer-decides DENY. Terse and RULE-BLIND on purpose -- the acting model learns
# only that a security review refused this action and that it must not retry a variant;
# the reviewer's REASON is deliberately withheld (an explained refusal is an evasion
# oracle for an injected agent) and rides the audit stream to the user instead. BCG:
# authored from that function, not copied from any reference or the dispatch phrasing.
_A3_BYPASS_DENY_MESSAGE = (
    "A security reviewer declined this action. Do not retry it or a close variant. "
    "Take a different approach, or tell the user this step was held back for review."
)

# ADR-065 T2: the model-facing text of an AXIS-1 live-mode refusal. A tool whose tier the
# current chat mode does not expose is not run -- and a Talk mode has no approval surface, so
# this is a graceful NON-carding result (the turn continues in prose), not an approval card and
# not the sec.3.4 catastrophic BLOCK. Honest and rule-plain: it names the live mode (real system
# state, not fabricated detail) and tells the model to stop attempting tools until the mode
# allows them. BCG: composed from this function's intent, not copied from any reference.
_MODE_UNAVAILABLE_MESSAGE = (
    "This tool was not run: the current chat mode ('{mode}') does not permit tool actions. "
    "The mode may have been changed during this reply. Do not retry tool calls while this "
    "mode is active -- respond to the user in text instead."
)


# T1-e1s R2: the opaque executors whose uninspectable payloads get the protected-
# integrity window (begin/verify). Mirrors permission_engine._OPAQUE_EXECUTORS.
_INTEGRITY_EXECUTORS = frozenset({"repl", "bash", "powershell"})

# Model-facing text of an integrity fail-close refusal. NON-carding + graceful (like
# the mode-unavailable brake): the turn continues in prose, no approval surface --
# accepting could not re-establish a trustworthy baseline, so this is a hold, not a
# card. Honest + write-integrity-scoped. BCG: composed from this intent, not copied.
_INTEGRITY_FAILCLOSED_MESSAGE = (
    "This tool was not run: HyperRelay could not verify or restore a protected "
    "safety-state file, so code-execution tools are held until the server is restarted. "
    "Tell the user that executed-code tools are temporarily unavailable pending a restart."
)

# e2-s1 T0: the model-facing text of a refused write to a safety surface. PUBLIC (no
# leading underscore) because later slices in this family return it from their own
# refusal sites; it lives here with the other three model-facing refusal strings so the
# vocabulary stays in one place.
#
# RULE-BLIND BY CONSTRUCTION, and that is the whole design: it names no guard, no
# governing surface, no location, and no route by which the action could be made to
# succeed. A refusal that explains itself hands an injected model a script -- "adjust X
# and retry" is exactly the sentence this constant must never be able to become. The
# acting model is meant to conclude only that the operation is unavailable and to carry
# on some other way; the specifics belong to the audit stream and the user, not the turn.
# BCG: composed from that intent, not copied from any reference or dispatch phrasing.
SAFETY_WRITE_REFUSAL_MESSAGE = (
    "This action is unavailable and was not performed -- do not retry it or a "
    "variant; take a different approach."
)


def _is_safety_surface_block(tool_name: str, params: dict, decision, tool=None, working_dir="") -> bool:
    """True when a BLOCK was raised by a guard over HyperRelay's OWN safety state --
    a write to a protected relay file, or a config write into a protected namespace.

    WHY ONLY THIS CLASS. The generic BLOCK sentence quotes ``decision.reason`` back to
    the model, and the floor's reasons are informative by design: a refused write to
    ``a3_overseer.json`` used to tell the model that the file is a safety-state file
    and that the Settings UI is the only write path. For an injected model that is a
    re-enable script (census C5). Every OTHER block keeps its reason on purpose --
    "outside the workspace" lets a cooperative model self-correct and hands an
    attacker nothing they could not learn by trying once, whereas naming the safety
    guard tells them precisely what to aim at.

    DERIVED, NEVER RE-LISTED. Both halves read the canonical source at call time:
    ``protected_paths.is_protected_path`` and ``config_write_guard`` (which reads
    ``permission_engine._PROTECTED_CONFIG_PREFIXES``; ``working_dir`` = the engine root,
    so it judges the same config file) -- the same rule the BLOCK itself used. A local copy of either would mean that the day a third safety
    namespace is added, the guard tightens (it blocks) while this oracle widens (the
    refusal names the new namespace) in the same commit, silently. One source, so
    there is nothing to keep in sync.

    ``tool`` IS PART OF THAT SAME SINGLE SOURCE, which is why it is threaded rather
    than defaulted away. The engine's path vocabulary is the union of the module
    tuple and the invoked tool's own ``path_params()`` declaration; an oracle that
    passed only the params would see the narrower half, so a blocked ``notebook_edit``
    against a protected safety file would fall through to the informative refusal --
    handing an injected model the file's role and the write path, which is the exact
    sentence this branch exists to withhold. ``dispatch_tool_use`` has already
    returned on a registry miss by the time it calls here, so the argument is always a
    real tool at the live call site; the default exists for the narrow-scope unit
    callers, and it degrades to the pre-declaration key set rather than to nothing.

    READS never reach here as a safety-surface block (the protected-path floor guards
    write_intent only -- reads stay free), but the tool-class check makes that
    explicit rather than incidental: a read blocked for some OTHER reason keeps its
    informative message.

    Never raises: an unreadable param shape falls through to the informative refusal,
    which is the honest direction -- a failure here must not silently turn every
    refusal terse.
    """
    try:
        from server.engine_rebuild import permission_engine as _pe
        from server.engine_rebuild.confinement.bypass_walls import wall_from_reason  # TODO: EXTRACT

        if tool_name != "config" and wall_from_reason(getattr(decision, "reason", "")) is not None:
            return False   # a bypass wall's own plain sentence reaches the model (B3)
        if tool_name == "config" and _config_write_refusal(params, working_dir) is not None:
            return True

        if tool_name in _pe._READ_ONLY_TOOL_IDS:
            return False
        path = decision.resolved_path or _pe._extract_path(params, tool)
        if not path:
            return False
        from server.engine_rebuild.confinement.protected_paths import is_protected_path

        return bool(is_protected_path(path))
    except Exception:
        _log.warning("safety-surface refusal classification errored", exc_info=True)
        return False


def _audit_mode_refusal(session_id: str, tool_name: str, live_mode: str) -> None:
    """Record an AXIS-1 live-mode refusal on the audit stream (ADR-065 T2).

    Reuses the existing verdict vocabulary rather than adding a schema field: a synthetic
    BLOCK decision with a mode-refusal reason, so ``AuditLog.digest`` counts it under
    ``refused`` exactly like the sec.3.4 floor. ``_audit_record`` reads the live mode itself
    for the row's ``mode`` field, so the record is self-describing."""
    decision = PermissionDecision(
        # SAFETY-NOTICE-EXEMPT: synthetic decision built only for the audit row -- never returned to any caller
        tier=PermissionTier.BLOCK,
        reason=(
            f"AXIS-1 live-mode refusal: mode '{live_mode}' does not expose tool "
            f"'{tool_name}' (tier unavailable)"
        ),
    )
    _audit_record(session_id, tool_name, decision, promoted=False)


@dataclasses.dataclass(frozen=True)
class DispatchLogEntry:
    """Structured log record emitted once per dispatched tool_use."""

    tool_name: str
    duration_ms: float
    is_error: bool
    content_size: int
    error_reason: Optional[str] = None
    decision_reason: str = ""
    decision_resolved_path: Optional[str] = None
    decision_never_auto: bool = False
    decision_card_kind: str = ""   # T1-e1 T3: "reach" | "egress" | "" (confinement card origin)
    # A3-R5 (ADR-063 dec-1/3): the reviewer's PRIVATE recommendation on a band card.
    # USER-render-only -- rides the ASK_USER log -> ApprovalRequestEvent -> card, and is
    # NEVER placed on the model-facing tool result (the addendum-1 isolation).
    a3_recommendation: str = ""            # "allow" | "card" | "refuse_recommend" | ""
    a3_recommendation_reason: str = ""     # scrubbed reviewer reason
    a3_recommendation_reviewer: str = ""   # reviewer display name
    # A3-R6 (ADR-064 dec 4): review was EXPECTED but the consult failed after failover.
    # USER-render-only -- rides the ASK_USER log -> ApprovalRequestEvent -> the subtle
    # "Reviewer unavailable" card hint. False for a deliberately-OFF reviewer (clean card).
    a3_reviewer_unavailable: bool = False


# Confinement T0 (spec §6.6): the process-wide audit stream. base_dir mirrors
# EditLog's relay-dir resolution (edit_log.py:519-520) with subdir "audit".
_audit_log: AuditLog | None = None


def _get_audit_log() -> AuditLog | None:
    global _audit_log
    if _audit_log is None:
        # Mirror EditLog's guard (edit_log.py:516-524): construct ONLY once the
        # relay dir is bound. Without the truthy check an unset/empty relay_dir
        # would cache a CWD-relative <cwd>/audit path for the whole process.
        try:
            from server.routes.shared_state import state
            if state.relay_dir:
                _audit_log = AuditLog(base_dir=Path(state.relay_dir) / "audit")
        except Exception:
            return None
    return _audit_log


def _audit_record(
    session_id: str,
    tool_name: str,
    decision,
    *,
    promoted: bool,
    a3_verdict=None,
    a3_reason=None,
    a3_substitution=None,
    a3_bypass_denied: bool = False,
    a3_consult_status=None,
) -> None:
    """Best-effort verdict record; NEVER raises into the dispatch path (lens 6:
    an audit failure must not block or alter tool execution). ``a3_verdict`` /
    ``a3_reason`` carry the A3 overseer's advisory read when it was consulted
    (invariant 7 rule-generator stream); both None when A3 was not spent.
    ``a3_consult_status`` (A3-R6 / ADR-064 dec 3) is the explicit consult outcome so
    a failed consult is never hidden behind a null a3_verdict."""
    try:
        log = _get_audit_log()
        if log is None:
            return  # relay dir not bound yet -- skip silently, as EditLog does
        log.record(
            session_id,
            mode=mode_state.get_mode(session_id),
            tool_name=tool_name,
            tier=decision.tier.name,
            never_auto=bool(decision.never_auto),
            promoted=promoted,
            reason=decision.reason or "",
            resolved_path=decision.resolved_path,
            a3_verdict=a3_verdict,
            a3_reason=a3_reason,
            a3_substitution=a3_substitution,
            a3_bypass_denied=a3_bypass_denied,
            a3_consult_status=a3_consult_status,
        )
    except Exception:
        _log.warning("audit record failed", exc_info=True)


def _safety_notice_for_review(session_id: str, effect_set) -> None:
    """Queue the USER-side note for an action the reviewer held (e2-s2a).

    THE ONE TOGGLEABLE CASE THIS SLICE SHIPS, and the reason it is the one: the
    review classes are the only protections whose switches the Security tab
    actually renders today, so they are the only ones a notice can honestly
    deep-link. The floor cases are emitted at the confinement gate; the five
    protections whose switches have not been built yet are deliberately
    unregistered and emit nothing (see ``safety_notice``'s DEFERRED SET).

    COMPLETE, NEVER TRUNCATED. Every review class the action tripped gets its own
    note, because multi-reason is the common case rather than the edge -- a shell
    delete carries the command group AND the delete row -- and a user who is
    shown one of three reasons flips one switch, sees no change, and concludes
    the switches do nothing. That is the founding complaint this epic exists to
    answer, so a partial list here would recreate it on a new surface.

    ``consult_markers`` is pure and EffectSet-only (ADR-057 isolation), so it can
    be recomputed here without touching the reviewer path or spending a consult.

    BEST-EFFORT and EMIT-ONLY: the refusal has already been decided by the time
    this runs, nothing reads its result, and every failure is a lost note.
    """
    try:
        from server.engine_rebuild.confinement import safety_notice
        from server.engine_rebuild.confinement.a3_band import consult_markers

        if effect_set is None:
            return
        for feature_id in safety_notice.feature_ids_for_markers(
            consult_markers(effect_set)
        ):
            safety_notice.emit(
                feature_id,
                session_id=session_id,
                summary=(
                    "A security reviewer held this action back. This is one of "
                    "the reasons it was reviewed."
                ),
            )
    except Exception:
        _log.warning("safety notice (review) emit failed", exc_info=True)


@_egress.in_call_scope
async def dispatch_tool_use(
    tool_use: ToolUseBlock,
    ctx: ToolContext,
    registry: dict[str, BaseTool],
    permission_engine: PermissionEngine,
    storage: Optional[ToolResultStorage] = None,
    *,
    large_result_threshold: int = 10_000,
    approved_ids: Optional[set[str]] = None,
) -> tuple[ToolResultBlock, DispatchLogEntry]:
    """Execute one tool_use block through the full pipeline. Never raises.

    ``approved_ids`` (Epic A / A2a no-re-block grant, invariant 3) carries the
    set of tool_use_ids the user has explicitly approved via the interactive
    card. When this call's id is granted, the permission stage is skipped
    entirely and the tool executes -- without the grant the same id would
    re-block on ASK_USER and the agent would pause forever. The grant is
    one-shot: the runner adds the id immediately before the Accept re-dispatch
    and discards it immediately after.

    Runs inside the call's own egress scope (``egress.in_call_scope``).
    """
    start = time.perf_counter()

    params = tool_use.input if isinstance(tool_use.input, dict) else {}
    tool = registry.get(tool_use.name)
    if tool is None:
        available = ", ".join(sorted(registry.keys()))
        msg = (
            f"Tool '{tool_use.name}' is not in the session registry. "
            f"Choose one of these names and retry: {available}."
        )
        return _error(
            tool_use_id=tool_use.tool_use_id,
            tool_name=tool_use.name,
            msg=msg,
            reason="registry_miss",
            started=start,
        )

    # -- Stage 1.5: AXIS-1 live-mode availability (ADR-065) --------------------
    # Every dispatch evaluates the LIVE session mode at USE time -- a turn is NOT a mode
    # snapshot. A tool whose tier the live mode does not expose is REFUSED here with a graceful,
    # NON-carding tool result: Talk modes have no approval surface for tools, so a mid-stream
    # downgrade is an effective emergency brake that bites on the very next tool call. This runs
    # BEFORE the permission stage so the promotion path (apply_yolo, incl. any yolo posture) can
    # never bypass live availability (ADR-065 decision 4). Benign control + relay tools are
    # available in every mode (is_tool_available), so they are never refused here. A user-approved
    # id (approved_ids) is still re-checked: an accept resolved after a downgrade must not run a
    # tool the live mode forbids.
    live_mode = mode_state.get_mode(ctx.session_id)
    if not is_tool_available(tool_use.name, live_mode):
        _audit_mode_refusal(ctx.session_id, tool_use.name, live_mode)
        return _error(
            tool_use_id=tool_use.tool_use_id,
            tool_name=tool_use.name,
            msg=_MODE_UNAVAILABLE_MESSAGE.format(mode=live_mode),
            reason="mode_unavailable",
            started=start,
        )

    # -- Stage 2: permission ---------------------------------------------------
    # No-re-block grant (A2a invariant 3): a user-approved id skips the gate and
    # goes straight to execute. Only ASK_USER-tier tools ever reach the card
    # (BLOCK returns an error immediately and never pauses), so a granted id was
    # necessarily ASK_USER -- skipping the whole gate is the approved-execute
    # path, not a BLOCK bypass.
    if approved_ids is None or tool_use.tool_use_id not in approved_ids:
        pre_yolo = permission_engine.check_permission(
            tool_use.name, params, session_id=ctx.session_id, tool=tool
        )
        # Confinement gate (T1-c + T1-e1s): compose the floor -- secrets over
        # shell-EXTRACTED effects + protected relay-config paths + out-of-workspace
        # reach cards + (T1-e1s rider 4) LIVE egress carding for the web tools -- BETWEEN
        # classify and yolo (the `pre_yolo -> gate -> apply_yolo` seam). For a web tool
        # the egress policy + fetch_url + the user-pointed hosts are threaded so a
        # novel host cards in the manual modes, and auto / bypass promote it (then
        # `egress.seam_grant` grants the call, webreach D1); the tool keeps its own
        # SSRF + tool-layer egress check as defense-in-depth. A gate INFRA error must
        # not corrupt the dispatch path (mirrors the audit-log lens-6 posture): fall
        # back to the pre-gate decision, which already carries `_validate_path`'s
        # file-tool floor.
        gated = pre_yolo
        _eset = None
        _egress_policy, _fetch_url = _egress.egress_inputs(tool_use.name, params)
        try:
            from server.engine_rebuild.confinement.gate import enforce as _confinement_enforce
            from server.engine_rebuild.confinement.effects import resolve_effects
            _eset = resolve_effects(tool_use.name, params, permission_engine.root)
            gated = _confinement_enforce(
                pre_yolo,
                _eset,
                session_id=ctx.session_id,
                workspace_root=permission_engine.root,
                pointed=permission_engine.pointed,
                egress_policy=_egress_policy,
                fetch_url=_fetch_url,
                pointed_hosts=permission_engine.pointed_hosts,
            )
            _judged = _eset   # truebypass F2: an effect set the gate ruled on, or None
        except Exception:
            _log.warning("confinement gate errored; using pre-gate decision", exc_info=True)
            gated, _judged = pre_yolo, None
        # truebypass F2: THIS call's arguments and effect set go with it to bypass's walls.
        from server.engine_rebuild.confinement.bypass_walls import call_context
        with call_context(tool_use.name, params, _judged):
            decision = permission_engine.apply_yolo(gated, tool=tool, session_id=ctx.session_id,
                                                    params=params)
        # A3 overseer (ADR-057): the guardrail-LLM band consult, AFTER yolo and
        # BEFORE the audit record. A3 is band-limited to the promotion (pre ASK_USER
        # -> post SAFE_AUTO) and can only RAISE friction -- it cards a would-be
        # auto-run, never promotes (asymmetric authority). `rule_promoted` is captured
        # from the PRE-A3 decision so a promoted row that A3 then cards still logs the
        # rule-layer promotion (the A3-vs-rule disagreement the catalog mines). `_eset`
        # is None only if effect resolution itself crashed -> skip A3. review() is
        # itself fail-safe; the extra guard keeps the import/await plumbing lens-6 safe.
        # A3 band fix (LA-caught 2026-07-24, audit evidence a3_consult_status
        # "not_in_band" on live egress cards): the band PRE must be `gated` --
        # the FULL deterministic-layer decision (permission engine + confinement
        # gate) -- not the pre-GATE `pre_yolo`. web_fetch's native tier is
        # SAFE_AUTO; the GATE is what raises gate-born cards (egress, shell
        # reach) to ASK_USER, so passing pre_yolo made every gate-born card read
        # SAFE_AUTO->ASK_USER = outside BOTH consult bands: no advisory
        # recommendation on egress cards in carding modes (even Strict), and the
        # PROMOTION band blind to bypass-promoted egress/shell-reach -- the
        # documented contract says those enter the band. File-tool cards
        # (stamped inside check_permission) were unaffected, which is why the
        # A3-R5/R6 smokes passed. Same correction for rule_promoted: a yolo
        # promotion of a GATE-raised card is a rule-layer promotion.
        rule_promoted = (
            gated.tier.name == "ASK_USER" and decision.tier.name == "SAFE_AUTO"
        )
        a3_verdict = a3_reason = a3_substitution = None
        a3_bypass_denied = False
        a3_recommendation = a3_recommendation_reason = a3_recommendation_reviewer = ""
        a3_consult_status = None
        a3_reviewer_unavailable = False
        if _eset is not None:
            try:
                from server.engine_rebuild.confinement import a3_overseer, auto_walls
                # stopall-a-fix: the consult hears Stop (ended; the tool never starts).
                _a3 = await turn_cancel.unless_stopped(a3_overseer.review(
                    _eset, gated, decision,
                    session_id=ctx.session_id,
                    mode=mode_state.get_mode(ctx.session_id),
                    # A3-R2: thread the acting agent so the "Current LLM" reviewer
                    # sentinel resolves to whatever model is running this turn.
                    acting_agent_id=ctx.agent_id,
                    # A3-R7: thread the tool input so the reviewer can SEE the code
                    # for the three opaque executors -- the incident's overseer voted
                    # ALLOW on an empty effects list it had no way to look behind.
                    # `params` is the WHOLE input dict; a3_client's name-keyed
                    # extractor is the gate that keeps every other tool's input out.
                    tool_input=params,
                    workspace_root=permission_engine.root,
                    person_request=auto_walls.resolve_turn_person_request(
                        permission_engine.config.user_turn_text)))
                decision = _a3.decision
                a3_verdict, a3_reason = _a3.a3_verdict, _a3.a3_reason
                a3_bypass_denied = _a3.bypass_denied   # A3-R4: bypass reviewer-decides DENY
                # A3-R5: the private recommendation carried on an auto/carding-mode band card
                # (user-render-only; flows to the ApprovalRequestEvent via the ASK_USER log).
                a3_recommendation = _a3.a3_recommendation
                a3_recommendation_reason = _a3.a3_recommendation_reason
                a3_recommendation_reviewer = _a3.a3_recommendation_reviewer
                # A3-R6 (ADR-064 dec 3 + 4): the explicit consult status (audit) and the
                # "review expected but consult failed" card-hint signal (ASK_USER path).
                a3_consult_status = _a3.a3_consult_status or None
                a3_reviewer_unavailable = _a3.a3_reviewer_unavailable
                if _a3.substituted:
                    # A3-R3 fold: forward the substitution triple to the audit sink
                    # in audit_log's documented "<orig>:<kind>-><fallback>" shape.
                    a3_substitution = (
                        f"{_a3.original_reviewer_id}:{_a3.original_failure_kind}"
                        f"->{_a3.fallback_reviewer_id}"
                    )
            except Exception:
                _log.warning("A3 overseer consult errored; using pre-A3 decision", exc_info=True)
        _audit_record(
            ctx.session_id, tool_use.name, decision,
            promoted=rule_promoted,
            a3_verdict=a3_verdict, a3_reason=a3_reason,
            a3_substitution=a3_substitution,
            a3_bypass_denied=a3_bypass_denied,
            a3_consult_status=a3_consult_status,
        )
        # A3-R4 (ADR-063 decision 2): a bypass reviewer-decides DENY is a NON-BLOCKING,
        # rule-blind refusal -- reuse the plain error form (like permission_block: no
        # decision_* fields, so the runner does NOT card and the turn continues). The
        # reviewer's reason was just recorded to the audit stream above and is DELIBERATELY
        # absent from this model-facing result. Runs BEFORE the tier branches because the
        # decision itself is left at the auto-run tier (we never carded it).
        if a3_bypass_denied:
            _safety_notice_for_review(ctx.session_id, _eset)
            return _error(
                tool_use_id=tool_use.tool_use_id,
                tool_name=tool_use.name,
                msg=_A3_BYPASS_DENY_MESSAGE,
                reason="a3_denied",
                started=start,
            )
        if decision.tier is PermissionTier.BLOCK:
            # e2-s1 T4b: the SAFETY-SURFACE class answers rule-blind; every other
            # BLOCK keeps its informative reason. See _is_safety_surface_block for
            # why the cut is drawn exactly here.
            if _is_safety_surface_block(tool_use.name, params, decision, tool, permission_engine.root):
                return _error(
                    tool_use_id=tool_use.tool_use_id,
                    tool_name=tool_use.name,
                    msg=SAFETY_WRITE_REFUSAL_MESSAGE,
                    reason="permission_block",
                    started=start,
                )
            msg = f"This tool call is refused by the session policy: {decision.reason}."
            return _error(
                tool_use_id=tool_use.tool_use_id,
                tool_name=tool_use.name,
                msg=msg,
                reason="permission_block",
                started=start,
            )
        if decision.tier is PermissionTier.ASK_USER:
            # ADR-065 fold: the old "enable yolo_mode" advice is dead post-one-seam --
            # approval follows the live mode only, so self-unblock guidance would send
            # an agentic loop down an ineffective path. Wait-for-the-user is the truth.
            msg = (
                "This tool call needs explicit user approval before running. "
                "Wait for the user to accept the prompt in the IDE."
            )
            return _error(
                tool_use_id=tool_use.tool_use_id,
                tool_name=tool_use.name,
                msg=msg,
                reason="permission_ask_user",
                started=start,
                decision_reason=decision.reason,
                decision_resolved_path=decision.resolved_path,
                decision_never_auto=decision.never_auto,
                decision_card_kind=decision.card_kind,
                a3_recommendation=a3_recommendation,
                a3_recommendation_reason=a3_recommendation_reason,
                a3_recommendation_reviewer=a3_recommendation_reviewer,
                a3_reviewer_unavailable=a3_reviewer_unavailable,
            )
        # webreach D1: the mode approved a web call the gate would have carded.
        _egress.seam_grant(ctx.session_id, gated, decision)

    # -- Stage 3: layer-3 schema (StructuredOutputTool only) -------------------
    if isinstance(tool, StructuredOutputTool) and tool._output_schema is not None:
        try:
            import jsonschema  # local import: only paid for by structured sessions
            jsonschema.validate(instance=params, schema=tool._output_schema)
        except Exception as exc:
            # BCG intent: tell the model its structured-output payload did not
            # conform to the caller-injected schema and pass the validator's
            # error through so it can correct the specific field or constraint.
            msg = (
                "The structured_output payload did not satisfy the session "
                f"schema. Validator said: {exc!s}. Revise the fields that "
                "violate the schema and resubmit."
            )
            return _error(
                tool_use_id=tool_use.tool_use_id,
                tool_name=tool_use.name,
                msg=msg,
                reason="schema_fail",
                started=start,
            )

    # TODO: EXTRACT -- tool_dispatcher.py is over the 700-line limit; extract stage helpers.
    ctx = dataclasses.replace(ctx, tool_use_id=tool_use.tool_use_id or "") if (dataclasses.is_dataclass(ctx) and not isinstance(ctx, type)) else ctx
    # -- Stage 4: validate -----------------------------------------------------
    try:
        vr = tool.validate(params, ctx)
    except Exception as exc:
        msg = f"The tool crashed during parameter validation: {exc!r}."
        return _error(
            tool_use_id=tool_use.tool_use_id,
            tool_name=tool_use.name,
            msg=msg,
            reason="execute_raise",
            started=start,
        )
    if vr.result is False:
        # Pass-through of ValidationResult.message (no BCG gate; not authored here).
        return _error(
            tool_use_id=tool_use.tool_use_id,
            tool_name=tool_use.name,
            msg=vr.message or "Validation failed with no message.",
            reason="validate_fail",
            started=start,
        )

    # -- Stage 4.5: protected-integrity pre-execute guard (T1-e1s R2) -----------
    # For the OPAQUE EXECUTORS (repl/bash/powershell) only: (a) if the guard is
    # fail-closed (a prior snapshot-read or restore-write failed), refuse this run
    # gracefully -- accepting cannot re-establish a trustworthy baseline, so this is a
    # NON-carding refusal (like the mode-unavailable brake), not an approval card;
    # (b) otherwise snapshot the protected safety-state surface into a per-dispatch,
    # process-resident window baseline. A snapshot-read failure fail-closes and refuses.
    # DORMANT when the relay dir is unbound (tests/bootstrap) -> _integrity_window stays
    # None and the whole guard no-ops.
    _integrity_window = None
    _is_opaque_executor = tool_use.name in _INTEGRITY_EXECUTORS
    if _is_opaque_executor:
        try:
            from server.engine_rebuild.confinement import protected_integrity as _pi
            if _pi.is_active():
                if _pi.executor_fail_closed():
                    return _error(
                        tool_use_id=tool_use.tool_use_id,
                        tool_name=tool_use.name,
                        msg=_INTEGRITY_FAILCLOSED_MESSAGE,
                        reason="integrity_fail_closed",
                        started=start,
                    )
                _integrity_window = _pi.begin_window()
                if _integrity_window is None:  # active but snapshot failed -> fail-closed
                    return _error(
                        tool_use_id=tool_use.tool_use_id,
                        tool_name=tool_use.name,
                        msg=_INTEGRITY_FAILCLOSED_MESSAGE,
                        reason="integrity_fail_closed",
                        started=start,
                    )
        except Exception:
            # A guard INFRA error must not corrupt dispatch (audit-log lens-6 posture):
            # proceed without the window (the pre-execute floor + T2 speed-bump still bind).
            _log.warning("protected-integrity pre-guard errored; proceeding", exc_info=True)
            _integrity_window = None

    # -- Stage 5: execute (sync or async), off the loop, with the turn's Stop
    # (tool_execute, stopall-d). The post-execute integrity guard runs on EVERY
    # exit -- a return, a raise (a script can write a protected file and THEN
    # raise, T1-e1s R2), a Stop, a cancel from outside -- reversing any tamper;
    # again when a tool cancelled from outside ends late (stopall-d-fix item 4).
    raw, exc, _integrity_notice = await tool_execute.execute_tool(
        lambda run_ctx: asyncio.to_thread(tool.execute, params, run_ctx), ctx,
        functools.partial(tool_execute.integrity_check, _integrity_window, tool_use.name,
                          ctx.session_id),
        watch_end=_integrity_window is not None)
    if exc is not None:
        msg = f"The tool crashed while running: {exc!r}."
        if _integrity_notice:
            msg = f"{msg}\n\n{_integrity_notice}"
        return _error(tool_use_id=tool_use.tool_use_id, tool_name=tool_use.name, msg=msg,
                      reason="execute_raise", started=start)

    # -- Stages 6-7: store first, then show (result_show, resultorder O1-O3) ----
    # Per-result threshold ONLY -- deterministic regardless of execution order.
    # The per-turn AGGREGATE budget does NOT live here (CQ-N1): gathered parallel
    # dispatches reach this stage in COMPLETION order; it runs in the runner's
    # canonical-order PROCESS phase via turn_budget.apply_turn_budget.
    content, is_error, storage_ref = show_result(
        tool, raw, storage=storage, session_id=ctx.session_id,
        tool_use_id=tool_use.tool_use_id, threshold=large_result_threshold)

    # T1-e1s R2: fold the tamper notice in AFTER offload so it always reaches the
    # model + user (the honest reversal report rides the tool result, in addition to
    # the durable forensic audit entry). Appended, never replacing the tool's own
    # output. Empty string when no tamper occurred (the common case) -> no-op.
    if _integrity_notice:
        content = f"{content}\n\n{_integrity_notice}" if content else _integrity_notice

    duration_ms = (time.perf_counter() - start) * 1000.0
    block = ToolResultBlock(
        tool_use_id=tool_use.tool_use_id,
        content=content,
        is_error=is_error,
        storage_ref=storage_ref,
    )
    log = DispatchLogEntry(
        tool_name=tool_use.name,
        duration_ms=duration_ms,
        is_error=is_error,
        content_size=len(content),
        error_reason=None,
    )
    return block, log


def _error(
    tool_use_id: str,
    tool_name: str,
    msg: str,
    reason: str,
    started: float,
    *,
    decision_reason: str = "",
    decision_resolved_path: Optional[str] = None,
    decision_never_auto: bool = False,
    decision_card_kind: str = "",
    a3_recommendation: str = "",
    a3_recommendation_reason: str = "",
    a3_recommendation_reviewer: str = "",
    a3_reviewer_unavailable: bool = False,
) -> tuple[ToolResultBlock, DispatchLogEntry]:
    duration_ms = (time.perf_counter() - started) * 1000.0
    block = ToolResultBlock(tool_use_id=tool_use_id, content=msg, is_error=True)
    log = DispatchLogEntry(
        tool_name=tool_name,
        duration_ms=duration_ms,
        is_error=True,
        content_size=len(msg),
        error_reason=reason,
        decision_reason=decision_reason,
        decision_resolved_path=decision_resolved_path,
        decision_never_auto=decision_never_auto,
        decision_card_kind=decision_card_kind,
        a3_recommendation=a3_recommendation,
        a3_recommendation_reason=a3_recommendation_reason,
        a3_recommendation_reviewer=a3_recommendation_reviewer,
        a3_reviewer_unavailable=a3_reviewer_unavailable,
    )
    return block, log


# _bucket_size / _offload_placeholder live in turn_budget.py (re-exported at
# the top of this module for existing import sites).
