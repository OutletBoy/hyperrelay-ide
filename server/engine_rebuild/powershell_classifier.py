"""powershell_classifier -- the PowerShell half of the command classification.

Moved out of ``permission_engine.PermissionEngine._classify_powershell``
(permsafe-B, sec-9 anti-monolith: the engine was over the hard size limit). The
engine method is now a one-line delegate, so every caller -- the tool path and
the nested-launcher floor's PowerShell re-classification -- is unchanged.

PowerShell hard-floor classifier (Epic A / A0b).

Returns BLOCK for the catastrophic-irreversible-SYSTEM catalog
(Remove-Item -Recurse, Format-Volume, Clear-Disk), the download cradle,
the fail-closed opaque sentinel, and the NET-EGRESS metadata speed-bump.
Everything else is ASK_USER -- the non-catastrophic PS surface rides A2's
approval card, NOT the floor (calibration bar, spec sec.3.4). Standalone
``-Force`` (no ``-Recurse``) is deliberately OMITTED (Rider 1): empirically
confirmed non-recursive under -NonInteractive (A0b-2a); see
powershell_danger.PS_DANGEROUS_PATTERNS.

Invariant (spec sec.3.4, the load-bearing safety property): the floor
returns BLOCK, NEVER ASK_USER. A BLOCK survives apply_yolo under force-
yolo; an ASK_USER 'floor' would leak (promoted to SAFE_AUTO).

permsafe-B item 7: after the floors, a command that runs text as code or
starts another program (``powershell_danger.PS_CODE_RUNNERS`` -- ``iex``,
``Start-Process`` ...), calls a computed target (``& $cmd``,
``& ('Remov'+'e-Item')``) or dot-sources a script is an ASK stamped never_auto:
no mode turns it into an automatic run.
"""
from __future__ import annotations

from server.engine_rebuild.powershell_danger import (
    PS_CRADLE_SENTINEL,
    PS_DANGEROUS_PATTERNS,
    PS_OPAQUE_SENTINEL,
    ps_command_pairs,
    ps_hidden_reasons,
)
from server.engine_rebuild.shell_danger import matches_danger, ps_flag_matcher

__all__ = ["classify_powershell"]


def classify_powershell(engine, command: str, _depth: int = 0):
    """The decision for a PowerShell *command*; *engine* supplies the
    nested-launcher floor. Returns a ``PermissionDecision``."""
    # Lazy: permission_engine imports this module at load time.
    from server.engine_rebuild.permission_engine import (
        PermissionDecision,
        PermissionTier,
        _has_metadata_egress,
    )

    if not command or not command.strip():
        return PermissionDecision(
            tier=PermissionTier.ASK_USER,
            reason="empty powershell invocation -- defer to user",
        )

    if _has_metadata_egress(command):
        return PermissionDecision(
            # SAFETY-NOTICE-EXEMPT: dangerous-action class -- the registry declares no feature for it (R1 concern 1)
            tier=PermissionTier.BLOCK,
            reason="powershell invocation targets a cloud-metadata egress endpoint (NET-EGRESS speed-bump)",
        )

    pairs = ps_command_pairs(command)
    pair_names = {name for name, _ in pairs}

    # Clear, specific refusals for the two synthetic sentinels so the model
    # gets an actionable message rather than the generic catalog reason.
    if PS_OPAQUE_SENTINEL in pair_names:
        return PermissionDecision(
            # SAFETY-NOTICE-EXEMPT: dangerous-action class -- the registry declares no feature for it (R1 concern 1)
            tier=PermissionTier.BLOCK,
            reason="powershell command could not be safely analyzed (encoded/opaque) -- blocked; run it manually outside the agent if intended",
        )
    if PS_CRADLE_SENTINEL in pair_names:
        return PermissionDecision(
            # SAFETY-NOTICE-EXEMPT: dangerous-action class -- the registry declares no feature for it (R1 concern 1)
            tier=PermissionTier.BLOCK,
            reason="powershell download cradle (network fetch piped into Invoke-Expression) -- blocked; runtime-fetched eval is unreviewable",
        )

    if matches_danger(pairs, PS_DANGEROUS_PATTERNS, ps_flag_matcher):
        return PermissionDecision(
            # SAFETY-NOTICE-EXEMPT: dangerous-action class -- the registry declares no feature for it (R1 concern 1)
            tier=PermissionTier.BLOCK,
            reason="powershell invocation matches a categorical danger pattern",
        )

    # sec.3.4 nested-interpreter floor (symmetric with _classify_bash): a PS
    # pair whose command is a shell launcher (bash/sh/cmd, or nested
    # powershell/pwsh via -Command that ps_command_pairs does NOT decode) is
    # decomposed and re-classified. Runs AFTER the native PS floor so the
    # sentinel/catalog refusal reasons are preserved for the encoded forms.
    nested = engine._nested_launcher_verdict(pairs, _depth)
    if nested is not None:
        return nested

    # permsafe-B item 7: text run as code, another program started, a computed
    # call target or a dot-sourced script is a card no mode auto-runs.
    reasons = ps_hidden_reasons(pairs)
    if reasons:
        return PermissionDecision(
            tier=PermissionTier.ASK_USER,
            reason=f"powershell invocation -- {'; '.join(reasons)}, so it always asks first",
            never_auto=True,
        )
    return PermissionDecision(
        tier=PermissionTier.ASK_USER,
        reason="powershell invocation -- defer to user",
    )

