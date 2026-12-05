"""gate.py -- the confinement chokepoint (T1-c).

`enforce` composes the confinement floor in the frozen order (family doc sec.4)
BETWEEN the axis-1 classifier (`PermissionEngine.check_permission`) and yolo
promotion (`PermissionEngine.apply_yolo`), against the RESOLVED effect set:

  1. Axis-1 passthrough -- a hard BLOCK or a never_auto floor verdict is never
     softened; the gate only ever ADDS friction (it never promotes).
  2. Secrets -- `is_secret_path` over EVERY effect path. This is what reaches
     shell-EXTRACTED secret targets (`bash cat .env`) that never pass through
     `_validate_path`. BOTH-by-design with the `_validate_path` secret insert
     (family doc issue 3): redundant on file tools, load-bearing on shell tools.
  2b. Protected relay-config paths (T1-e1s T2; rider 12 / ADR-058 c4) -- a
     WRITE/DELETE effect targeting a HyperRelay safety-state file (a3_overseer.json,
     config.json, or anything under confinement/ | egress/ | audit/ | snapshots/) is a
     hard BLOCK dominating the reach card, in every mode. Closes the shell-resolved half;
     symmetric with the `_validate_path` file-tool floor. READS unaffected.
  2d. Literal system markers (0d; ADR-073) -- a WRITE/DELETE effect whose path
     matches `_matches_literal_system_marker` is a hard BLOCK, in every mode. The
     SHELL half of a floor the FILE route has always had via `_validate_path`;
     before this, `file_write("C:/Windows/System32/x.dll")` was a hard BLOCK while
     `bash touch` of the same target returned SAFE_AUTO in auto and bypass. SCOPE,
     and no artifact may imply otherwise: writeish-only, over the MAPPED VERB LIST,
     not over the action. READS are a separately ratified decision, deferred.
  2c. Read confinement (e2-s3) -- with the posture ON, a READ effect outside the
     workspace is a BLOCK carrying notice_id="read_confinement". A user-toggleable
     KNOB, which is why it sits below every floor above it.
  3. Reach -- TWO branches with DIFFERENT auto-promotion behaviour.
     `resolution_incomplete` (ADR-056 fail-safe) becomes a **never_auto** card:
     cardable outside bypass, promoted in bypass via bypass_walls. An out-of-workspace ungranted
     WRITE/DELETE/EXECUTE (`first_carding_path` returns the offending path) becomes
     a PLAIN card_kind="reach" card carrying that path -- NO LONGER never_auto since
     T1-e1s (ADR-058 dec 1). Its OUTCOME per mode, which is not the same as this
     function's return: chat cards it; **auto does NOT card it** -- `apply_yolo`
     promotes the plain card to SAFE_AUTO, so the user is never asked; bypass
     auto-proceeds it. (This line previously read "chat/auto card it plain", true
     of the RETURN and false of the OUTCOME, and the sentence is about the outcome.)
  4. Egress -- a novel destination host becomes a card_kind="egress" card (also no
     longer never_auto since T1-e1s). LIVE since T1-e1s T3 (fires when an `egress_policy`
     + `fetch_url` are supplied by the web-tool dispatch path). A user-pointed URL
     no longer skips the card (webreach D2); it is read only by the `pointed_only`
     posture. The web_fetch tool keeps its own SSRF floor unconditionally.

Do-time (`check_staged_ops_for_secrets`) is the SECRET half of the same floor
enforced at the staging-commit seam -- see its docstring for why reach do-time
is deferred.

Import discipline: this module is DELIBERATELY NOT re-exported through
`confinement/__init__`. `permission_engine` imports `confinement.secret_paths`
at load (which runs `confinement/__init__`); if `__init__` eagerly imported this
module, and this module imported `permission_engine` at load, that would be a
partial-init cycle. Keeping `gate` out of `__init__` -- plus lazily importing
the engine value types inside `enforce` -- means the dispatcher and staging can
import `gate` directly with no cycle.
"""
from __future__ import annotations

from pathlib import Path

from server.engine_rebuild.confinement.secret_paths import is_secret_path
from server.engine_rebuild.confinement.reach import first_carding_path, is_under as _is_under
from server.engine_rebuild.confinement.protected_paths import is_protected_path
from server.engine_rebuild.confinement.grant_singleton import (
    get_grant_store as _grant_store,
)
from server.engine_rebuild.confinement.security_settings import (
    EGRESS_OFF,
    EGRESS_POINTED_ONLY,
    live_settings as _live_settings,
)

# Effect classes that MUTATE their target FILE (WRITE/DELETE). Reads are read-liberal;
# EXECUTE is the shell's cwd marker, not a file mutation, so it is NOT a protected-write.
_PROTECTED_WRITEISH_CLASSES = frozenset({"WRITE", "DELETE"})

__all__ = ["enforce", "ConfinementRefusal", "check_staged_ops_for_secrets"]


def _notice(feature_id: str, session_id: str, summary: str) -> None:
    """Queue the USER-side note for a refusal this gate is about to return
    (e2-s2a; design sec-2.3).

    EMIT-ONLY, AND THE WORD IS EXACT. Every call site sits immediately before a
    ``return`` whose tier, reason and resolved path are untouched by this slice.
    Nothing here participates in a decision: no branch reads its result, it takes
    no argument the verdict did not already have, and its failure mode is
    silence. ``test_the_gate_returns_an_identical_decision_with_a_raising_emitter``
    is the proof rather than this paragraph -- it runs each floor path twice, once
    with a working emitter and once with one that raises on every call, and
    compares the returned decision field by field.

    THE FEATURE ID IS A CODE CONSTANT, never a string built from the reason. The
    registry is the enforcer: an id it does not declare yields no notice and a
    warning. That is also why the two BCG reason strings above and these summary
    strings are separate texts rather than one shared string -- the reason is
    MODEL-facing and rule-blind by design, and the summary is USER-facing and
    says what happened. Merging them would leak one into the other's channel, in
    whichever direction the merge went.

    The import is local so this module's import graph is unchanged; ``gate`` is
    deliberately kept out of ``confinement/__init__`` (see the module docstring)
    and a new top-level import here is the kind of thing that quietly reopens
    that cycle.
    """
    try:
        from server.engine_rebuild.confinement import safety_notice

        safety_notice.emit(feature_id, session_id=session_id, summary=summary)
    except Exception:
        # The audit CALL SITE's posture (tool_dispatcher._audit_record), not
        # audit_log's internals: a generalized catch, because a TypeError from a
        # malformed payload must not reach the code that is about to return a
        # BLOCK. `emit` already swallows; this is the second wall, and it costs
        # nothing to keep.
        pass


class ConfinementRefusal(Exception):
    """Raised at the do-time seam when a staged op violates the confinement floor.

    Carries the offending ``path`` and a human-readable ``reason`` so the tool
    layer can convert it into a card / tool-error rather than a raw crash.
    """

    def __init__(self, path, reason: str) -> None:
        self.path = path
        self.reason = reason
        super().__init__(f"confinement refusal at {path}: {reason}")


def enforce(pre_decision, effect_set, **kw):
    """Compose the confinement floor over a resolved effect set (the steps
    below, then the home-folder search card). Returns a (possibly
    friction-raised) PermissionDecision -- NEVER a promotion."""
    return _zone_card(_enforce_steps(pre_decision, effect_set, **kw), effect_set)


def _zone_card(decision, effect_set):
    """homekeysearch: a recursive read whose root holds the home folder's key
    zones becomes a card no mode auto-approves. Applied LAST, so it never
    outranks a BLOCK (any floor, the write-block knob, egress) and never
    rewrites a decision that already asks in every mode."""
    from server.engine_rebuild.permission_engine import PermissionDecision, PermissionTier
    from server.engine_rebuild.confinement import recursive_reads as _rr
    from server.engine_rebuild.confinement.secret_paths import secret_zone_names

    if decision.tier is PermissionTier.BLOCK or decision.never_auto:
        return decision
    zone = _rr.zone_verdict(effect_set)
    if zone is None or zone[0] != "card":
        return decision
    folders = ", ".join(sorted(secret_zone_names()[0]))
    # BCG (composed from intent): what the command reads, why it matters, who
    # decides. True in every branch: home, a folder above it, a sibling profile
    # (someone's keys, not necessarily this user's), or a root not yet known.
    where = (f"{zone[1]}, a folder that holds private key and credential folders"
             if zone[1] else "a folder that cannot be placed before it runs (a "
             "variable, a network path, a folder change first), which may hold "
             "private key and credential folders")
    reason = (f"confinement: this command reads every file under {where} "
              f"({folders}) -- the user must approve it before it runs")
    # The card this one replaces still applies (a write outside the workspace,
    # say): the person approving sees both reasons, never only the newer one.
    if decision.tier is PermissionTier.ASK_USER and decision.reason:
        reason += f"; also: {decision.reason}"
    return PermissionDecision(
        tier=PermissionTier.ASK_USER,
        reason=reason,
        resolved_path=zone[1] or None,
        never_auto=True,
    )


# TODO: EXTRACT -- _enforce_steps is ~240 lines, over the sec-9 ~120-line
# function limit (permsafe-B round 2, CQ R2-note); split it by floor when next touched.
def _enforce_steps(
    pre_decision,
    effect_set,
    *,
    session_id: str,
    workspace_root: str,
    pointed,
    egress_policy=None,
    fetch_url: str | None = None,
    pointed_hosts=frozenset(),
):
    """The floor steps of ``enforce``, in order.

    ``pointed_hosts`` (T1-e1s rider 4) is the set of folded hostnames the user
    named in their OWN turn text. Since webreach D2 it grants nothing: only the
    ``pointed_only`` posture reads it (a site not in it is refused there)."""
    # Lazy import breaks any partial-init cycle (see module docstring).
    # `_system_marker_floor` imports `_matches_literal_system_marker` the same
    # way (0d / ADR-073): the predicate is the file route's own, imported rather
    # than copied, so one list serves both routes and neither can drift.
    from server.engine_rebuild.permission_engine import (
        PermissionDecision,
        PermissionTier,
    )

    # 1. Axis-1 hard verdicts pass through untouched (the two-axis rule): the
    #    sealed classifiers own BLOCK / never_auto; the gate only adds friction.
    #    NOTE (T1-e1s / ADR-058): the file-tool out-of-workspace reach card is NO
    #    LONGER never_auto (the bypass-reach flip removed that stamp so bypass can
    #    auto-proceed it). It therefore arrives here as a PLAIN ASK_USER + card_kind
    #    ="reach" and is NOT caught by this passthrough -- it falls through to step 3,
    #    which RE-DERIVES the identical reach card from the effect set (card_kind
    #    "reach" + the offending path). The two reach origins still exist (the engine
    #    file-tool branch stamps the pre_decision A3/audit read + satisfies the AST
    #    origin tripwire; the gate step-3 branch stamps the live surfaced card). A
    #    genuinely never_auto floor card (secret/system-root BLOCK, resolution_
    #    incomplete, the deterministic dangerous-action class) STILL passes through
    #    here untouched -- only the reach/egress stamps were removed, not this rule.
    #    pathfloors item 12 (Astra finding 8): ONLY a BLOCK skips the gate. An
    #    always-ask (never_auto) card still meets the floor cluster below (secret,
    #    protected, system marker, read confinement), so a hard BLOCK is never
    #    softened into an approvable card; with no floor hit it is returned
    #    unchanged just before the reach step (it is never re-derived weaker).
    if pre_decision.tier is PermissionTier.BLOCK:
        return pre_decision

    # 2 - 2c. The floor cluster -- secret, protected, system marker, read
    #    confinement -- lives in `_floor_cluster` (moved whole, CQ S).
    floor = _floor_cluster(effect_set, session_id=session_id,
                           workspace_root=workspace_root)
    if floor is not None:
        return floor

    # The floors passed: an always-ask card stands as it is here; bypass_walls promotes it in bypass (item 12 / truebypass).
    if pre_decision.never_auto:
        return pre_decision

    # 3. Reach -- TWO branches with DIFFERENT auto-promotion behaviour, and the
    #    difference is the whole point of reading this header carefully:
    #      * an incomplete resolution (ADR-056) becomes a **never_auto** card --
    #        the `resolution_incomplete` branch immediately below. Cardable in
    #        every mode, auto-promoted in none.
    #      * an out-of-workspace, ungranted write/delete/execute becomes a PLAIN
    #        ASK_USER reach card -- the `card_kind="reach"` branch at the end of
    #        this step, which bypass auto-proceeds and auto never even shows.
    #    The single sentence this header used to carry ("... or ... becomes a
    #    never_auto reach card") was true of the first branch and false of the
    #    second, so a reader who stopped here concluded that reach cards cannot
    #    auto-promote in bypass. That is backwards, and the branch itself says so.
    #    (Cited by BRANCH, not by line: this file's line numbers have moved twice.)
    if effect_set.resolution_incomplete:
        _notice("resolution_incomplete", session_id,
                "HyperRelay could not work out what this action would do, so it "
                "is asking you first.")
        return PermissionDecision(
            tier=PermissionTier.ASK_USER,
            reason=(
                "confinement: the command could not be fully resolved for safety "
                "classification -- review before approving"
            ),
            never_auto=True,
        )
    # e2-s3: the posture read. ONE seam (security_settings.live_settings) shared with
    # the file-tool origin, so the two reach sites can never disagree about what the
    # user set. Read per decision, never cached -- see live_settings' docstring.
    _posture = _live_settings()
    _carding_path = first_carding_path(
        effect_set,
        _grant_store(),
        session_id,
        workspace_root=workspace_root,
        pointed=pointed,
        write_block=_posture.out_of_workspace_write_block,
    )
    if _carding_path is not None and _posture.out_of_workspace_write_block:
        # The knob turns the carded lane into a blocked one, mode-blind: the flip
        # lives in the verdict, not in any mode conditional, so it holds in the mode
        # that cards today, the mode that free-flows a marker-free reach (auto,
        # ADR-063 add.2) and the mode that auto-proceeds it (bypass).
        #
        # NO card_kind: a BLOCK has no grant path, and stamping one would render
        # scope buttons for a grant that cannot be made. notice_id names the toggle
        # for the user-side notice instead.
        #
        # BCG (composed from intent, not copied): state WHAT was refused and the
        # TOOL-CLASS SCOPE honestly, without naming a setting to flip -- a
        # model-readable "turn X off to continue" is a social-engineering script
        # (design §2.3 user-only wiring).
        return PermissionDecision(
            tier=PermissionTier.BLOCK,
            reason=(
                "confinement: writing outside the workspace is switched off for "
                "this project -- this target is refused, not deferred. A log or "
                "scratch output can be written inside the project instead"
            ),
            resolved_path=_carding_path,
            notice_id="out_of_workspace_write_block",
        )
    if _carding_path is not None:
        # The effects/shell reach origin -- one of the TWO card_kind="reach" writers;
        # the file-tool reach origin is permission_engine._validate_path. T1-e1s /
        # ADR-058: this is a PLAIN ASK_USER reach card (never_auto REMOVED) so bypass's
        # promotion path auto-proceeds it -- the mode-blind flip lives in the STAMP, not
        # in any mode conditional here.
        #
        # WHAT EACH MODE ACTUALLY DOES WITH IT, stated as the OUTCOME rather than
        # as this function's RETURN, because the outcome is what the reader needs:
        # chat CARDS it; auto does NOT -- `PermissionEngine.apply_yolo` returns its
        # `_promoted` SAFE_AUTO for a plain ASK_USER whose mode+tier posture is
        # "auto", so the user is never asked; bypass auto-proceeds it.
        #
        # CITED BY SYMBOL, and this comment's own history is why. An earlier
        # draft attributed a specific `permission_engine.py` LINE NUMBER to
        # ADR-073. The ledger cites no such line -- verified over the whole of
        # `docs/superpowers/architecture-decision-ledger.md` -- and the stale
        # number had come from slice 0d's PLAN, which corrected it in its own
        # sec.6 while this copy kept the uncorrected claim. The number is not
        # repeated here even to disown it: a future reader grepping for it would
        # land back on this comment and read the same wrong attribution. Cite
        # the SYMBOL, and assert nothing about a second artifact's contents
        # without having opened it.
        # Measured, not inferred: `mv tool /usr/bin/` returned SAFE_AUTO in auto
        # through the full chain before slice 0d's floor caught it on the target.
        # The sentence here used to read "while chat/auto
        # still card it", which is true of the value returned two lines below and
        # FALSE of what the user experiences in auto -- and the sentence is about
        # what the user experiences. card_kind="reach"
        # + resolved_path=the offending target still ride so the accept-branch applies a
        # path grant to exactly this path when the user picks a scope.
        return PermissionDecision(
            tier=PermissionTier.ASK_USER,
            reason=(
                "confinement: a write/delete target is outside the workspace and "
                "not granted -- reach card (approve to grant)"
            ),
            resolved_path=_carding_path,
            card_kind="reach",
        )

    # 4. Egress (T1-e1s rider 4: live host-grant carding). Fires only when a
    #    policy + url are supplied by the caller (a web tool, tool_dispatcher).
    if egress_policy is not None and fetch_url:
        from server.engine_rebuild.confinement.egress import host_of as _host_of

        host = _host_of(fetch_url) or fetch_url
        # e2-s3: the posture is consulted FIRST. Under `off` the user has switched
        # model-tool egress off entirely, and a pointed host is still model-tool
        # egress.
        #
        # BCG (composed from intent): name the refusal and its class; never name the
        # switch (design §2.3 -- the model gets the terse rule-blind refusal).
        if _posture.egress_posture == EGRESS_OFF:
            return PermissionDecision(
                tier=PermissionTier.BLOCK,
                reason=(
                    "confinement: outbound requests by tools are switched off for "
                    "this project -- this destination is refused, not deferred"
                ),
                resolved_path=host,
                notice_id="egress_posture",
            )
        # webreach D2 (the LA 2026-11-14 13:58, Claude Code parity): a link the user
        # pasted NO LONGER skips the card or mints a grant. In the manual modes the
        # card still shows (one tap: "yes for this site"); in auto and bypass the mode
        # approves it at the dispatcher seam. Pointing now only marks the site for
        # the `pointed_only` posture, for the whole reply -- passed to the verdict
        # only under that posture, the one place it is read.
        # NOTE: SSRF / private-IP is a SEPARATE hard floor INSIDE web_fetch, in every
        # mode; this gate step is the allowlist-friction layer only.
        #
        # PEEK (consume=False, e1s-R3 [B]): threading session_id lets the gate SEE this
        # session's once/session grants; consume=False so a once-grant is NOT spent by
        # this permission-time check -- the tool layer is the authoritative consume.
        _pointed_kw = (
            {"pointed": frozenset(pointed_hosts)}
            if _posture.egress_posture == EGRESS_POINTED_ONLY else {}
        )
        _egress_verdict = egress_policy.verdict(
            fetch_url, session_id, consume=False, **_pointed_kw
        )
        if _egress_verdict == "refused":
            # e2-s3 `pointed_only`: a destination the user did not name in this turn.
            # A BLOCK, not a card -- the posture says only pointing opens egress, so
            # there is no scope button to offer and no card_kind to stamp.
            return PermissionDecision(
                tier=PermissionTier.BLOCK,
                reason=(
                    "confinement: this project only allows outbound requests to "
                    "addresses the user names themselves -- this destination is "
                    "refused, not deferred"
                ),
                resolved_path=host,
                notice_id="egress_posture",
            )
        if _egress_verdict == "novel":
            # card_kind="egress" + resolved_path=the (folded) host: the accept-branch
            # grants this call (once) or this host (session / project) on a scope pick.
            # T1-e1s / ADR-058: PLAIN ASK_USER (never_auto REMOVED). Its OUTCOME per
            # mode: the manual modes card it; auto and bypass promote it, and the
            # dispatcher seam (`egress.seam_grant`, called by tool_dispatcher) grants that one
            # call so the tool layer agrees (webreach D1).
            # webfinish H6: the words name the site as the AI wrote it; the grant
            # (resolved_path) keeps the folded form every egress check compares.
            return PermissionDecision(
                tier=PermissionTier.ASK_USER,
                reason=(
                    f"confinement: egress to novel host {_site_label(fetch_url, host)!r} "
                    "is not on the allowlist -- approve before fetching"
                ),
                resolved_path=host,
                card_kind="egress",
            )

    return pre_decision


_SITE_LABEL_CAP = 200


def _site_label(fetch_url: str, folded: str) -> str:
    """The site as the AI wrote it (webfinish H6): the url's host with its ``www.``
    and its Unicode kept, never the whole url (a 4 KB url shows its host); an
    unparsable url is shown raw. An IDN host also shows the folded form it is
    granted as, so a look-alike spelling cannot hide what the grant opens. At most
    200 characters, cut with "..."."""
    from server.engine_rebuild.confinement.egress import display_host

    label = display_host(fetch_url) or fetch_url
    if not label.isascii() and folded and folded != label:
        label = f"{label} ({folded})"
    return label if len(label) <= _SITE_LABEL_CAP else label[:_SITE_LABEL_CAP] + "..."


def _floor_cluster(effect_set, *, session_id: str, workspace_root: str):
    """The hard floors of ``enforce`` (steps 2, 2b, 2d, 2c, in that order):
    the BLOCK decision of the first that fires, or None. Every card meets
    them, an always-ask one included (pathfloors item 12)."""
    from server.engine_rebuild.permission_engine import (
        PermissionDecision,
        PermissionTier,
    )

    # 2. Secrets dominate -- over EVERY resolved effect path, before any reach
    #    pass. A hard deny outranks a grantable card (ADR-057). This is the step
    #    that closes shell-extracted secret reads.
    for eff in effect_set.effects:
        try:
            if is_secret_path(Path(eff.path)):
                _notice("secret_path", session_id,
                        "A credential file was the target, so the action was refused.")
                return PermissionDecision(
                    tier=PermissionTier.BLOCK,
                    reason=(
                        "confinement: a resolved effect targets a secret/credential "
                        "path (denylist) -- blocked"
                    ),
                    resolved_path=eff.path,
                )
        except Exception:
            # A single malformed effect path must not crash the gate; skip it and
            # let the reach step's fail-safe (resolution_incomplete) catch anomalies.
            continue
    # homekeysearch: a recursive read rooted IN a key folder (`rg BEGIN ~/.ssh`,
    # which names no read target of its own) is this same floor. Its card half
    # (a root that HOLDS the zones) is `_zone_card`, after every BLOCK.
    from server.engine_rebuild.confinement import recursive_reads as _rr
    _zone = _rr.zone_verdict(effect_set)
    if _zone is not None and _zone[0] == "block":
        _notice("secret_path", session_id,
                "A search would have read a credential file or folder, so it was "
                "refused.")
        return PermissionDecision(
            tier=PermissionTier.BLOCK,
            reason=("confinement: a search starts at a secret/credential path "
                    "(denylist) and would read it -- blocked"),
            resolved_path=_zone[1],
        )

    # 2b. Protected relay-config paths (T1-e1s T2; rider 12 / ADR-058 c4): a WRITE/
    #     DELETE effect (the _PROTECTED_WRITEISH_CLASSES set) targeting a HyperRelay
    #     safety-state file (the shell seam -- e.g. `rm <relay>/audit/x.jsonl` or
    #     `echo > <relay>/a3_overseer.json`) is a hard BLOCK, dominating the reach card,
    #     in every mode. Symmetric with the _validate_path file-tool floor (this closes
    #     the shell-resolved half). READS are unaffected (only writeish effects guarded).
    for eff in effect_set.effects:
        if eff.effect_class not in _PROTECTED_WRITEISH_CLASSES:
            continue
        try:
            if is_protected_path(eff.path):
                _notice("protected_path", session_id,
                        "One of HyperRelay's own safety files was the target, so "
                        "the action was refused.")
                return PermissionDecision(
                    tier=PermissionTier.BLOCK,
                    reason=(
                        "confinement: a resolved effect targets a HyperRelay "
                        "safety-state file -- the Settings UI is the only write path"
                    ),
                    resolved_path=eff.path,
                )
        except Exception:
            continue

    floor = _system_marker_floor(effect_set, session_id)   # 2d
    if floor is not None:
        return floor

    # 2c. Read confinement (e2-s3; design §2.5) -- the SHELL-RESOLVED half of the
    #     knob, symmetric with the `_validate_path` file-tool half. Without it a
    #     `file_read` of an outside path blocks while `bash cat` of the same path
    #     reads it: confined from one side only.
    #
    #     Placed after the secret + protected floors (which must keep reporting
    #     themselves, and carry no toggle pointer) and before the reach step, whose
    #     effect-class set deliberately excludes READ.
    if _live_settings().read_confinement:
        for eff in effect_set.effects:
            if eff.effect_class != "READ":
                continue
            try:
                if not _is_under(eff.path, workspace_root):
                    # BCG (composed from intent): name the refusal and its boundary,
                    # never the switch.
                    return PermissionDecision(
                        tier=PermissionTier.BLOCK,
                        reason=(
                            "confinement: this project keeps reading confined to the "
                            "workspace -- a target of this command is outside it"
                        ),
                        resolved_path=eff.path,
                        notice_id="read_confinement",
                    )
            except Exception:
                # A malformed effect path must not crash the gate; the reach step's
                # resolution_incomplete fail-safe catches the anomalous set.
                continue
    return None


def _system_marker_floor(effect_set, session_id: str):
    """Step 2d of ``enforce`` (see the note inside): the BLOCK for a
    write or delete into an operating-system folder, or None."""
    from server.engine_rebuild.permission_engine import (
        PermissionDecision,
        PermissionTier,
        _matches_literal_system_marker,
    )

    # 2d. Literal system markers (0d; ADR-073) -- a WRITE/DELETE effect whose path
    #     matches `_matches_literal_system_marker` is a hard BLOCK, in every mode.
    #     This is the SHELL half of a floor the FILE route has always had: the
    #     predicate's only other caller is `_validate_path`
    #     (`PermissionEngine._validate_path`; cited by name, since line numbers
    #     drift), whose five call sites are ALL file-tool
    #     branches, so `file_write("C:/Windows/System32/x.dll")` was a hard BLOCK
    #     while `bash touch C:/Windows/System32/x.dll` returned SAFE_AUTO in auto
    #     and bypass (measured end-to-end). A floor that applies to one of two tool
    #     classes is not a floor.
    #
    #     PLACEMENT IS A DESIGN DECISION, not an implementation detail. It sits
    #     immediately after 2b and BEFORE 2c, joining the FLOOR CLUSTER:
    #       * ABOVE 2c and step 3, both of which are user-toggleable knobs. Below
    #         step 3, a marker write under `out_of_workspace_write_block` would be
    #         refused with that TOGGLE's notice_id -- telling the user a project
    #         setting refused it when in fact nothing they can set would allow it.
    #         That is an underclaim about the protection, and it passes every
    #         overclaim gate by construction (§11 both-directions).
    #       * BELOW the secret (2) and protected-relay (2b) floors, so a path in
    #         two classes is still reported as the more specific one it is
    #         (`/etc/.env` is both secret and marker -- measured).
    #
    #     THE PREDICATE IS IMPORTED, NEVER COPIED. One list, one source, both
    #     routes; a tuple copied here would drift the day someone edits the other.
    #     Measured on `eff.path` as this gate receives it: the marker catches
    #     28/28 spellings, `_resolve_system_roots()` only 6/28 -- so the marker
    #     alone is the mechanism and the roots set is deliberately NOT used.
    #
    #     SCOPE, stated because a green run must not be over-read (ADR-073 LA
    #     rider 1): this is writeish-only, reusing `_PROTECTED_WRITEISH_CLASSES`.
    #     READS of marker paths are a SEPARATELY RATIFIED decision, deferred
    #     behind the phantom-argument fix -- a read floor today would refuse
    #     `grep -r "/etc/passwd" .`, which reads nothing outside the workspace.
    #     And this is a floor over the MAPPED VERB LIST, not over the action.
    #
    #     NO card_kind: a BLOCK has no grant path, so stamping one would render
    #     scope buttons for a grant that cannot be made. No notice_id either --
    #     that field names a user-flippable toggle, and there is none here.
    #
    #     BCG (composed from intent, not copied): name WHAT was refused and its
    #     tool-class scope; never name a switch. "Turn X off to continue" read by
    #     a model is a social-engineering script (design §2.3).
    for eff in effect_set.effects:
        if eff.effect_class not in _PROTECTED_WRITEISH_CLASSES:
            continue
        try:
            if _matches_literal_system_marker(eff.path):
                _notice("system_location", session_id,
                        "The write was aimed inside an operating-system folder, "
                        "so it was refused.")
                return PermissionDecision(
                    tier=PermissionTier.BLOCK,
                    reason=(
                        "confinement: a resolved write/delete target is inside a "
                        "protected system location -- refused, not deferred"
                    ),
                    resolved_path=eff.path,
                )
        except Exception:
            # A single malformed effect path must not crash the gate (the step-2
            # posture); the reach step's fail-safe catches anomalous sets.
            continue
    return None


def check_staged_ops_for_secrets(ops) -> None:
    """Do-time SECRET gate (T1-c). Raise ``ConfinementRefusal`` on the first
    staged op whose target resolves to a secret path.

    SECRETS ONLY -- reach do-time is DEFERRED to T1-e. A staged out-of-root write
    reaching commit is a user-APPROVED reach (the classify-time gate already
    carded it, the user Accepted); the runner records the approval as an
    approved-id, NOT a grant, and the staging layer cannot see approved-ids, so a
    do-time reach check would wrongly refuse a legitimate LA-approved write. T1-e
    wires grant-on-accept and the reach half lands with it. Secrets have NO
    approval path (the classify gate hard-BLOCKs them -- BLOCK never reaches the
    Accept card), so refusing a secret op at do-time is pure defense against a
    classify/do-time TOCTOU gap and can never contradict a legitimate approval.

    Pure: no grant store, no session -- ``is_secret_path`` is path-only.
    """
    for op in ops:
        try:
            resolved = Path(op.path).resolve()
        except Exception:
            # Unresolvable path: leave it to staging's own error handling.
            continue
        if is_secret_path(resolved):
            raise ConfinementRefusal(
                str(op.path),
                "staged op targets a secret/credential path (confinement do-time denylist)",
            )
