"""a3_config.py -- persisted enable state + reviewer selection + the two
self-safety rails for the A3 overseer (ADR-057 decision 4; ADR-058 sentry).

Three responsibilities, deliberately small (anti-monolith):
  * A3Config           -- the frozen (enabled, reviewer_agent_id) state.
  * plan_config_change -- the PURE consent gate + merge: turning the overseer OFF
                          is the one transition that demands the user's typed word
                          (ADR-057 invariant 4: the user may disable A3, the agent
                          may NOT). Enabling, or swapping the reviewer, is free.
  * is_below_floor     -- the keyless/local reviewer classification (invariant 6):
                          a reviewer with no cloud-grade key is a weak judge, so the
                          indicator drops to 'unreviewed' and settings shows a
                          standing honesty warning -- NOT a hard block (LA's choice).

Protected-config discipline (invariant 4, second half): TWO independent layers
keep the agent from writing its own overseer off. PRIMARY (structural): this state
lives in its own file (``a3_overseer.json`` in the out-of-workspace relay dir)
written ONLY by the consent-gated route -- the agent-facing config tool writes a
DIFFERENT file entirely, so it cannot reach this one (live-smoke-proven 2026-07-19:
six escalating attempts across two chats, file untouched). DEFENSE-IN-DEPTH: A3's
settings keys ride the ``security.`` namespace (``A3_CONFIG_PREFIX``), which the
permission engine's ``_PROTECTED_CONFIG_PREFIXES`` carve-out cards never_auto --
so even a future surface that maps config keys onto this file inherits a card, not
an auto-write. The prefix constant here is the single source the route + the tests
anchor on. (The ADR-058 c5 deny-default security alert is the designed successor
card layer for agent-staged safety-toggle writes -- lands with T1-e2.)

Persistence: one small JSON file (``a3_overseer.json``) alongside the grant file
in the relay dir. Fail-safe (mirrors the grant store): an unreadable/corrupt file
reads as the FRESH default -- ON with ``source="default"`` -- never raising. That
fail-direction is safe because review()'s posture split makes a default-ON config
with no resolvable reviewer degrade to the pre-A3 floor (runs unreviewed, honestly
labeled) instead of carding everything; only an explicit user opt-in fail-safe-CARDs.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from server.engine_rebuild.model_router import Provider

_log = logging.getLogger(__name__)

# A3 is added-security review offered across ALL modes; freely toggleable (ADR-058).
# A3-R1 (LA-directed 2026-07-19): the DEFAULT is now ON with source="default" -- the
# sentry is ADDITIVE, so a fresh install runs it best-effort. The posture SPLIT keeps
# that safe: a default-ON install with no resolvable reviewer degrades to the pre-A3
# floor (runs UNREVIEWED, honestly labeled), never carding every promotion into
# oblivion; only an EXPLICIT opt-in (source="user") fail-safe-CARDS when unprovisioned.
_CONFIG_FILENAME = "a3_overseer.json"

# Config provenance (A3-R1). "default" = the fresh/absent-install default (enabled with
# no user action yet); "user" = the user deliberately set this state (any POST, or a
# migrated legacy file -- a persisted file predates the field and means a prior POST).
_SOURCE_DEFAULT = "default"
_SOURCE_USER = "user"
_VALID_SOURCES = frozenset({_SOURCE_DEFAULT, _SOURCE_USER})

# A3-R4 (ADR-062): the consult-band sensitivity dial (= ADR-058 c2's Standard/Strict).
# STANDARD (default) consults only the inherent-risk marker band (a3_band.py); STRICT
# consults every in-band promotion (the pre-R4 maximum). A reviewer-swap-class change
# (consent-free), NOT a disable. An invalid persisted/posted value reads "standard".
_SENSITIVITY_STANDARD = "standard"
_SENSITIVITY_STRICT = "strict"
_VALID_SENSITIVITIES = frozenset({_SENSITIVITY_STANDARD, _SENSITIVITY_STRICT})


def _coerce_sensitivity(raw) -> str:
    """Map any value to a valid sensitivity: a case-insensitive 'standard'/'strict'
    wins; anything else (invalid, empty, None) reads 'standard' (the safe default
    dial position -- the token economy, one toggle away from the full band)."""
    s = str(raw or "").strip().lower()
    return s if s in _VALID_SENSITIVITIES else _SENSITIVITY_STANDARD


# e2-s1 (design sec-5 R-4): the per-review-class DENYLIST. Sub-toggles in the Security
# tab's Advanced group persist here -- as the classes the user switched OFF, never as
# the classes that are on. That direction is the whole design: absence reads ON, so a
# review class added to the band next month ships enabled with zero migration and pin
# P3 ("a new class never ships dark") holds by construction instead of by a default
# somebody has to remember to apply.
def _coerce_disabled_classes(raw) -> tuple[str, ...]:
    """Map any value to a valid denylist: a sorted, de-duplicated tuple of markers
    that are BOTH live in the consult band AND declared toggleable.

    Runs on the LOAD path as well as the write path, which is what makes the
    non-toggleable guarantee structural: a hand-edited, corrupt, or maliciously
    written file cannot put ``failclosed`` in here, because the entry is filtered
    out before any consumer ever sees the config object.

    Fail direction is deliberate. Anything unreadable (a bare string, a number, a
    dict, None) reads as the EMPTY denylist -- "nothing switched off" -- so a
    damaged file can only ever fail towards MORE review, never less. The alternative
    (preserve what parses) would let a partially-corrupt file silently disable a
    class the user never touched.
    """
    if not isinstance(raw, (list, tuple, set, frozenset)):
        return ()
    from server.engine_rebuild.confinement.review_class_registry import (
        toggleable_markers,
    )
    allowed = toggleable_markers()
    return tuple(sorted({
        item.strip() for item in raw
        if isinstance(item, str) and item.strip() in allowed
    }))

# A3-R6 (ADR-064 dec 2): the explicit fallback-reviewer selector. The default sentinel
# "auto" means "let review() pick the next qualified above-floor roster agent" (the R3
# auto-scan, unchanged). Any other value is a stored agent id the user chose as the
# stand-in when the primary reviewer is unreachable -- resolved verbatim (a manual
# below-floor pick is honored, mirroring the R3 manual-primary invariant). An empty /
# whitespace / None value reads "auto" (fail-safe to the roster scan, never a broken id).
A3_FALLBACK_AUTO = "auto"


def _coerce_fallback(raw) -> str:
    """Map any value to a valid fallback-reviewer id: empty/whitespace/None reads the
    "auto" sentinel (the roster scan); anything else is trusted verbatim as a stored id
    (like reviewer_agent_id -- the resolver, not this coercion, decides reachability)."""
    s = str(raw or "").strip()
    return s or A3_FALLBACK_AUTO

# The settings namespace for A3. Riding the sealed ``security.`` prefix means the
# engine's _PROTECTED_CONFIG_PREFIXES carve-out already denies agent-driven writes.
A3_CONFIG_PREFIX = "security.a3_overseer."

# The typed word a user must echo to switch the overseer OFF -- distinct from the
# bypass consent word (invariant 4: disabling A3 is its own decision, not a
# side-effect of entering any mode). Mirrors the F3 bypass-consent contract.
A3_DISABLE_CONSENT_WORD = "disable overseer"

# A3-R2 (LA-directed 2026-07-20): the "Current LLM" reviewer sentinel. Stored in
# reviewer_agent_id like any agent id (via the consent-free POST path), it resolves at
# consult time to the ACTING agent of the current turn -- so the overseer follows
# whatever model the chat is using. A reserved, agent-slug-shaped token that cannot
# collide with a real roster id. Resolution then follows the NORMAL path (below-floor
# handling, source-split, fail-safe all apply); A3's isolation is untouched.
A3_REVIEWER_CURRENT = "__current__"

# Reviewer provider classes with no cloud-grade credential: a local/keyless judge
# is accepted but flagged as below the trust floor (invariant 6).
_KEYLESS_LOCAL_PROVIDERS = frozenset(
    {Provider.OLLAMA, Provider.LMSTUDIO, Provider.OPENAI_COMPAT}
)


@dataclass(frozen=True)
class A3Config:
    # A3-R1: default ON, source="default" (a fresh/absent install). The posture split
    # in a3_overseer.review keeps default-ON safe when no reviewer resolves.
    enabled: bool = True
    reviewer_agent_id: str = ""
    source: str = _SOURCE_DEFAULT
    # A3-R4 (ADR-062): "standard" (marker-band only) | "strict" (every promotion).
    sensitivity: str = _SENSITIVITY_STANDARD
    # A3-R6 (ADR-064 dec 2): the explicit fallback reviewer. "auto" = the roster scan
    # (default); any other value is a stored agent id used as the stand-in when the
    # primary is unreachable. Governs BOTH consult bands (promotion + advisory) because
    # both resolve the fallback through the single _resolve_fallback seam.
    fallback_reviewer_id: str = A3_FALLBACK_AUTO
    # e2-s1 (R-4): the per-class DENYLIST -- the review classes the user switched
    # off in the Advanced group. Empty by default; absence == ON (see
    # _coerce_disabled_classes). A tuple, not a set, so the frozen dataclass stays
    # hashable and the persisted order is deterministic.
    disabled_classes: tuple[str, ...] = ()


def is_below_floor(provider: Provider) -> bool:
    """True when the reviewer's provider class is keyless/local -- a weak judge
    that keeps the indicator at 'unreviewed' + raises the settings honesty warning."""
    return provider in _KEYLESS_LOCAL_PROVIDERS


def plan_config_change(
    current: A3Config,
    *,
    enabled: Optional[bool],
    reviewer_agent_id: Optional[str],
    consent: Optional[str],
    sensitivity: Optional[str] = None,
    fallback_reviewer_id: Optional[str] = None,
    disabled_classes: Optional[object] = None,
) -> tuple[Optional[A3Config], Optional[str]]:
    """Pure consent-gated merge. Returns ``(new_config, None)`` on success or
    ``(None, error_code)`` when the change turns A3 OFF without the typed word.

    ``None`` for a field means 'leave unchanged'. The ONE gated transition is
    enabled True -> False: it requires ``consent == A3_DISABLE_CONSENT_WORD``.
    Enabling, changing the reviewer, or changing the sensitivity never requires
    consent (A3-R4: the sensitivity dial is a reviewer-swap-class change, NOT a
    disable -- Strict raises coverage, Standard is still additive review over the
    untouched floor, so neither position removes a protection the consent gate guards).
    An unchanged (None) sensitivity is PRESERVED -- a reviewer swap must not silently
    An INVALID non-None sensitivity coerces to "standard" DELIBERATELY (asymmetric
    with None-preserves on purpose: fail-safe-to-default beats fail-preserve for
    garbage input; the UI select can only send valid values -- R4-CQ#3).
    reset a prior Strict choice; an invalid supplied value coerces to "standard".
    """
    new_enabled = current.enabled if enabled is None else bool(enabled)
    new_reviewer = (
        current.reviewer_agent_id
        if reviewer_agent_id is None
        else str(reviewer_agent_id).strip()
    )
    new_sensitivity = (
        current.sensitivity if sensitivity is None else _coerce_sensitivity(sensitivity)
    )
    # A3-R6 (ADR-064 dec 2): None PRESERVES the prior fallback (a reviewer/sensitivity
    # swap must not silently reset the fallback choice -- same asymmetry as sensitivity);
    # a supplied value coerces (empty -> the "auto" roster scan). Same consent-free class
    # as reviewer_agent_id -- never a disable, so the consent gate never guards it.
    new_fallback = (
        current.fallback_reviewer_id
        if fallback_reviewer_id is None
        else _coerce_fallback(fallback_reviewer_id)
    )
    # e2-s1 (R-4): the sub-toggle denylist is the same CONSENT-FREE class as the
    # reviewer swap and the sensitivity dial -- switching a class off runs the
    # three-part warning modal with a confirm button, but NOT the typed word. The
    # typed phrase stays master-disable-only: eight typed rituals would ritualize
    # the ritual away (ADR-058 dec 2, precision over recall).
    #
    # None PRESERVES (a reviewer swap must not silently re-enable classes the user
    # switched off); an explicit empty list CLEARS. The two are distinguishable, so
    # "switch everything back on" is expressible.
    new_disabled = (
        current.disabled_classes
        if disabled_classes is None
        else _coerce_disabled_classes(disabled_classes)
    )
    turning_off = current.enabled and not new_enabled
    if turning_off and consent != A3_DISABLE_CONSENT_WORD:
        return None, "a3_disable_consent_required"
    # A3-R1: a plan_config_change IS a user interaction (a POST) -- toggling, swapping
    # the reviewer, or changing sensitivity is a deliberate act -> the result is always
    # source="user" (an opt-in state that the fail-safe-CARD guarantee then binds to).
    return A3Config(
        enabled=new_enabled, reviewer_agent_id=new_reviewer, source=_SOURCE_USER,
        sensitivity=new_sensitivity, fallback_reviewer_id=new_fallback,
        disabled_classes=new_disabled,
    ), None


def _config_path(relay_dir: str) -> Path:
    return Path(relay_dir or "./relay") / _CONFIG_FILENAME


def load_a3_config(relay_dir: str) -> A3Config:
    """Read the persisted A3 config; the fresh default (ON, source="default", no
    reviewer) on any missing/unreadable/corrupt file -- never raises, never fails on.

    A3-R1 migration: a persisted file exists only because a prior POST wrote it (a
    fresh install has NO file), so a legacy file WITHOUT the `source` field is read as
    source="user" -- the explicit-opt-in guarantee (fail-safe CARD when unprovisioned)
    binds to it. Only the fresh/absent/corrupt path yields source="default"."""
    try:
        path = _config_path(relay_dir)
        if not path.exists():
            return A3Config()                       # fresh: enabled=True, source="default"
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            # A3-CQ #2 / Spec #3: PRESENT-but-unreadable is unexpected (unlike
            # absent) -- leave a forensic trail, mirroring the egress grant-file
            # pattern, instead of silently resetting the user's choice.
            _log.warning(
                "a3 config file present but not a JSON object (%s) -- "
                "falling back to the fresh default (ON, source=default)", path,
            )
            return A3Config()                       # corrupt -> fresh default (ON)
        raw_source = str(data.get("source", "") or "").strip().lower()
        # a valid persisted source wins; a legacy file (no/invalid source) -> "user".
        source = raw_source if raw_source in _VALID_SOURCES else _SOURCE_USER
        return A3Config(
            enabled=bool(data.get("enabled", True)),
            reviewer_agent_id=str(data.get("reviewer_agent_id", "") or "").strip(),
            source=source,
            # A3-R4: a missing/invalid persisted sensitivity reads "standard".
            sensitivity=_coerce_sensitivity(data.get("sensitivity")),
            # A3-R6: a missing/empty persisted fallback reads the "auto" roster scan.
            fallback_reviewer_id=_coerce_fallback(data.get("fallback_reviewer_id")),
            # e2-s1 R-4: a missing key reads as nothing disabled (absence == ON, so a
            # pre-e2 file needs no migration); coercion also strips anything that is
            # not a live toggleable marker, including a hand-planted `failclosed`.
            disabled_classes=_coerce_disabled_classes(data.get("disabled_classes")),
        )
    except Exception as exc:
        _log.warning(
            "a3 config unreadable (%s) -- falling back to the fresh default "
            "(ON, source=default)", type(exc).__name__,
        )
        return A3Config()


def save_a3_config(relay_dir: str, config: A3Config) -> None:
    """Persist the A3 config atomically (tmp-then-replace, mirroring the grant
    store's write discipline). Persists `source` so provenance survives a reload."""
    path = _config_path(relay_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    payload = {
        "enabled": config.enabled,
        "reviewer_agent_id": config.reviewer_agent_id,
        "source": config.source,
        "sensitivity": config.sensitivity,
        "fallback_reviewer_id": config.fallback_reviewer_id,
        # e2-s1 R-4: persisted as a list (JSON has no tuple); the load path
        # coerces it back to a sorted tuple.
        "disabled_classes": list(config.disabled_classes),
    }
    from server.engine_rebuild.confinement.protected_integrity import write_json_trusted  # lazy: no load-time cycle
    write_json_trusted(path, payload, atomic=True, newline=True, tmp=tmp,  # pathfloors item 13
                       indent=2, ensure_ascii=False)
