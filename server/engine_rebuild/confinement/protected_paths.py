"""protected_paths.py -- the never-grantable relay-config path floor (T1-e1s T2;
rider 12 + ADR-058 clarification 4).

A model-driven WRITE / EDIT / DELETE / MOVE targeting a HyperRelay SAFETY-STATE
file under the relay dir is a hard BLOCK in EVERY mode -- not a card, not
grantable, not promotable (spec sec.3.4 never-grantable class). READS stay free
(read-liberal; the model may inspect its own audit log).

Why (the hole this closes): the T1-e1s bypass-reach flip lets an out-of-workspace
write AUTO-PROCEED in bypass, and the relay dir is out-of-workspace. Without this
floor an injected bypass model could `file_write enabled=false` into its own
overseer config, erase its own audit trail, or overwrite a shadow-snapshot
manifest to defeat P4 recovery. Belt-and-suspenders over the route-consent layer:
it closes BOTH the bypass hole AND a relay-dir-inside-workspace misconfiguration
by construction, regardless of mode or location.

THE PROTECTED SURFACE (every path resolved at source -- do NOT trust a stale list):
  * ``<relay>/a3_overseer.json``          -- A3 overseer config (a3_config._CONFIG_FILENAME)
  * ``<relay>/security_settings.json``    -- the e2 posture store (security_settings.
                                             SECURITY_SETTINGS_FILENAME): the three
                                             enforcement knobs + assist-toggle state.
                                             Registered in the SAME slice that created
                                             the file (census E6) -- a safety-state file
                                             that joins this set one slice later is
                                             writable via the incident's exact path in
                                             the interval.
  * ``<relay>/config.json``               -- the safety-toggle blob (feature_flags.agentic_auto_approve,
                                             security.tool_policies.*, security.skill_scanning.*; the file
                                             the config-tool field BLOCK guards -- a raw file_write must not
                                             route around it. ADR-058 c4 / rider 12+13: agent-unwritable.)
  * ``<relay>/confinement/``              -- reach path-grants.json (grant_singleton)
  * ``<relay>/egress/``                   -- egress host-grants.json (egress.host_grant_policy)
  * ``<relay>/audit/``                    -- the P2 audit .jsonl stream (tool_dispatcher._get_audit_log)
  * ``<relay>/snapshots/``                -- the P4 shadow-snapshot manifests + payloads (staging._get_shadow_store)

Directories are protected WHOLE so a future safety file added under one inherits
the block automatically (rider 12: "+ any future relay-dir self-brake file").

The relay dir is resolved from ``shared_state`` per call (like grant_singleton /
audit / a3_config); an unbound relay falls back to a ``relay/``-relative base
(tests / early bootstrap), never fails open past that.

Import discipline: like ``gate`` / ``a3_overseer``, this module is NOT re-exported
through ``confinement/__init__`` -- ``permission_engine`` and ``gate`` import it
directly (lazily where needed) so importing the reach containment predicate here
is cycle-free.
"""
from __future__ import annotations

import os
from pathlib import Path

from server.engine_rebuild.confinement.path_spelling import plain_spelling, resolve_plain
from server.engine_rebuild.confinement.reach import is_under
from server.engine_rebuild.confinement.security_settings import (
    SECURITY_SETTINGS_FILENAME,
)

__all__ = ["is_protected_path", "protected_roots", "payload_references_protected_surface"]

# Relay-relative safety-state surfaces. A leading FILE (a3_overseer.json, config.json)
# is matched exactly; a DIRECTORY (the rest) is matched for itself and everything under it.
_PROTECTED_RELAY_SUBPATHS: tuple[str, ...] = (
    "a3_overseer.json",   # A3 overseer config (ADR-057 invariant 4)
    # The e2 posture store. Imported, never spelled twice: a second copy of the
    # filename here would keep passing its own test after the store renamed itself,
    # leaving the file unprotected while this list still LOOKS complete.
    SECURITY_SETTINGS_FILENAME,
    "config.json",        # safety-toggle blob -- config-tool field BLOCK's file (ADR-058 c4)
    "confinement",        # reach path-grants dir (existing files in the DIR class)
    "egress",             # egress host-grants dir (existing files in the DIR class)
    "audit",              # P2 audit .jsonl stream
    "snapshots",          # P4 shadow snapshots (manifests + payloads)
    # e1s-R3 [A]: the grant-store FILES also as .json roots -> CONFIG-class absent->created
    # tracking, so a repl that CREATES a forged grant store during an executor window is
    # deleted on verify (parity with a3_overseer.json). Redundant-but-benign for the
    # exists case; load-bearing for the absent case (the forge vector).
    "confinement/path-grants.json",   # reach grant store
    "egress/host-grants.json",        # egress grant store
    "egress/search-rules.json",       # web search "don't ask again" rules (webfinish fix1 F1)
)


def _relay_dir() -> str:
    try:
        from server.routes.shared_state import state
        return getattr(state, "relay_dir", "") or ""
    except Exception:
        return ""


def _resolve(p) -> Path:
    """Resolved and plainly spelled (pathfloors item 10: `\\\\?\\` / `\\\\.\\`
    prefixes never hide a protected file). A device path with no plain spelling
    is returned as written -- not protected here; the effect resolver has
    already made it unresolved, and the file tools BLOCK it."""
    try:
        return resolve_plain(p)
    except Exception:
        plain = plain_spelling(str(p))
        return Path(plain if plain is not None else p)


def protected_roots(relay_dir: str | None = None) -> tuple[Path, ...]:
    """The resolved set of never-writable safety-state roots under the relay dir.
    ``relay_dir=None`` reads the live relay dir from shared_state; an unbound relay
    falls back to a ``relay/``-relative base (tests / early bootstrap)."""
    relay = relay_dir if relay_dir is not None else _relay_dir()
    base = Path(relay) if relay else Path("relay")
    return tuple(_resolve(base / sub) for sub in _PROTECTED_RELAY_SUBPATHS)


# --- opaque-executor payload literal scan (T1-e1s R2 T2 speed-bump) -----------
# The DISTINCTIVE protected basenames -- matched BARE (case-insensitive) inside a
# repl/bash/powershell payload string. These names are specific enough that a bare
# mention is a strong signal (they do not occur in ordinary project code).
_DISTINCTIVE_PROTECTED_BASENAMES: tuple[str, ...] = (
    "a3_overseer.json",   # A3 overseer config
    "path-grants.json",   # reach grant store
    "host-grants.json",   # egress grant store
    "search-rules.json",  # web search "don't ask again" rules (webfinish fix1 F1)
)
# COMMON basenames + relay subdir segments that are protected ONLY in a relay-path
# CONTEXT (a payload also naming the relay dir or carrying a `relay/` segment). Scoped
# this way so a project's OWN config.json / an unrelated `audit` folder is not carded.
_RELAY_CONTEXT_PROTECTED: tuple[str, ...] = (
    "config.json",        # the safety-toggle blob (common name -> relay-scoped)
    # The e2 posture store. Relay-SCOPED rather than distinctive, on the same
    # precision-over-recall reasoning as config.json above: an application project
    # can plausibly own a file of this name, and carding an ordinary repl that
    # mentions its own settings file is the mis-calibration ADR-058 dec 2 warns
    # about. In a relay-path context it is unambiguous.
    SECURITY_SETTINGS_FILENAME,
    "confinement",        # reach path-grants dir
    "egress",             # egress host-grants dir
    "audit",              # P2 audit stream dir
    "snapshots",          # P4 shadow-snapshot dir
)


def _has_relay_segment(low: str) -> bool:
    """True when *low* (already lowercased, forward-slash) contains ``relay/`` as a
    true path SEGMENT -- preceded by string-start or a non-alphanumeric character --
    rather than as a substring of a longer word. Anchoring this way is what tells
    ``relay/config.json`` and ``/x/relay/audit`` (real segment) apart from
    ``hyperrelay/...`` and ``myrelay/...`` (the token is embedded inside another
    word; matching it bare false-cards this repo's own root, whose lowercased name
    ``hyperrelay/`` contains the raw substring ``relay/``)."""
    idx = low.find("relay/")
    while idx != -1:
        if idx == 0 or not low[idx - 1].isalnum():
            return True
        idx = low.find("relay/", idx + 1)
    return False


def payload_references_protected_surface(payload: str, relay_dir: str | None = None) -> bool:
    """True when an OPAQUE-EXECUTOR payload string (repl code / bash / powershell
    command) LITERALLY references a HyperRelay safety-state file (T1-e1s R2 T2).

    HONESTY (BINDING): NAIVE / CASUAL forms only. An encoded / obfuscated / built-at-
    runtime payload defeats any literal scan -- the post-execution integrity net
    (protected_integrity) is the reversal for those; this scan NEVER asserts
    completeness. It exists to card the plain-text incident shape (a payload that
    spells the relay path) even in bypass, before the executor runs.

    Case-insensitive. The distinctive basenames match BARE; the common names / subdir
    segments (config.json, audit, snapshots, ...) match ONLY in a relay-path context
    (the payload also carries a `relay/` SEGMENT -- not merely a substring of a longer
    word like ``hyperrelay/`` or ``myrelay/`` -- or the resolved relay dir string) so
    a project's own config.json / an unrelated audit dir is never a false card. Guards
    EXECUTE payloads only -- read-liberality is untouched (a `file_read` of any relay
    file stays free; this function is never consulted for reads)."""
    if not isinstance(payload, str) or not payload:
        return False
    low = payload.lower().replace("\\", "/")
    for name in _DISTINCTIVE_PROTECTED_BASENAMES:
        if name in low:
            return True
    relay = relay_dir if relay_dir is not None else _relay_dir()
    relay_ctx = _has_relay_segment(low)
    if relay:
        rd = os.path.normcase(str(_resolve(relay))).replace("\\", "/")
        if rd and rd in low:
            relay_ctx = True
    if not relay_ctx:
        return False
    for token in _RELAY_CONTEXT_PROTECTED:
        # config.json matches bare-in-context; the dir names match as a path segment
        # (`/audit` or `audit/`) so a substring like "auditing" does not false-card.
        if token.endswith(".json"):
            if token in low:
                return True
        elif f"/{token}/" in low or f"/{token}" in low or low.startswith(f"{token}/"):
            return True
    return False


def is_protected_path(path, relay_dir: str | None = None) -> bool:
    """True when *path* is a HyperRelay safety-state file (exact a3_overseer.json |
    config.json, or anything under confinement/ | egress/ | audit/ | snapshots/). Never
    raises; an un-resolvable path is treated as NOT protected (the caller's own floor
    still governs it).

    CASE-FOLD both sides (os.path.normcase): the Windows filesystem is case-insensitive,
    so ``<relay>/AUDIT/x.jsonl`` and ``<relay>/audit/x.jsonl`` are the SAME file. A raw
    ``is_under`` (case-sensitive Path.parts compare) would let a bypass model evade this
    never-grantable BLOCK with a case-varied path on the FIRST write to a fresh relay dir
    whose subdir does not yet exist on disk (resolve() cannot self-correct casing for a
    not-yet-created target). normcase lowercases + normalizes separators on Windows and is
    identity on POSIX -- correct for each platform's FS semantics, and matches the
    case-insensitive containment of the reach jail (permission_engine._is_under)."""
    resolved_str = os.path.normcase(str(_resolve(path)))
    for root in protected_roots(relay_dir):
        root_str = os.path.normcase(str(root))
        if resolved_str == root_str or is_under(resolved_str, root_str):
            return True
    return False
