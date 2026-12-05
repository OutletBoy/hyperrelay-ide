"""child_env.py -- secret-scrubbed environment for subprocess children (T1-d2).

The three model-driven subprocess spawn sites (bash / powershell / repl) today
inherit the parent process environment WHOLESALE, which hands every configured
API key to arbitrary model-authored code. `scrubbed_child_env()` returns a copy
of `os.environ` with secret-shaped variable NAMES removed, so keys held in the
environment become unreachable to spawned children while the child still
functions (PATH and every non-secret variable pass through untouched).

Scope (spec §7 T1, as amended by the T1-d plan): this is the ENV-BASED-secret
containment only. It does NOT host-restrict subprocess egress (that is T2's
boundary) and does NOT cover ON-DISK key stores (those depend on the T1-c
known-verb shell coverage + secret denylist). `worktree_manager.py`'s git
subprocesses are a NAMED EXEMPTION (git may legitimately need credential
helpers from env; it spawns trusted Planner-driven git, not model code).

Name-matching policy: `utils/credential_scrubber.py` is the single source,
looked up through the MODULE at call time (never a name bound at import), so
this scrub can never drift from the recogniser the config guard, the mask and
the Settings screen use -- tests/test_configguard.py's parity test swaps it and
watches this module follow. Its word rule covers `*_api_key`, `*_token`,
`*_secret`, `*_password`, `*_credentials`, `*_key` in any spelling, a trailing
copy number (`OPENAI_API_KEY_2`) and `private` + `key*`. Two env-only patterns
are added here: the exact name `AWS_ACCESS_KEY_ID` (ends in `_ID`) and a
bounded `*_SECRET_*` contains-match. A `*TOKENS` name whose words already say
credential (`TOKENS`, `ACCESS_TOKENS`, `API_TOKENS`, `SESSION_TOKENS`) is
scrubbed by its name whatever it holds. Any other `*TOKENS` name is judged by
its value with the config's own rule (`credential_scrubber.is_count_value`):
digits (or nothing) are a count (`MAX_TOKENS=4096`), anything else is saved
tokens (`GITHUB_TOKENS=ghp_...`).
"""
from __future__ import annotations

import os

from server.engine_rebuild.utils import credential_scrubber

__all__ = ["scrubbed_child_env", "is_secret_env_name", "is_secret_env_var"]


# Exact env-var names whose secret nature is not expressible as a suffix/contains
# rule. AWS_ACCESS_KEY_ID ends in "_ID"; the credential_scrubber suffix set never
# matches it, yet it is a first-class cloud credential that must not reach a
# child. Kept as a frozenset for O(1), case-normalised lookup.
_EXACT_SECRET_NAMES = frozenset({"aws_access_key_id"})


def is_secret_env_name(name: str) -> bool:
    """Return True when an environment-variable NAME looks like a secret holder.

    Name only (a `*TOKENS` name that is not a credential kind, such as
    `GITHUB_TOKENS`, is judged with its value by `is_secret_env_var`). Three
    rules:
      1. exact-name match (`AWS_ACCESS_KEY_ID`);
      2. `*_SECRET_*` contains-match, bounded on both sides (catches a mid-name
         `_SECRET_` the word rule misses, e.g. ``FOO_SECRET_BAR``);
      3. `credential_scrubber.is_credential_key`, looked up at call time (the
         word rule: key, token, secret, password, credential ... in any
         spelling, with a trailing copy number, plus `private` + `key*`).
    """
    if not isinstance(name, str):
        return False
    lowered = name.lower()
    if lowered in _EXACT_SECRET_NAMES:
        return True
    # Bounded on BOTH sides, matching the documented *_SECRET_* intent: a name
    # ENDING in _secret is already the suffix engine's job (rule 3), and the
    # unbounded form over-matched non-credential names (COMPANY_SECRETARY_EMAIL,
    # AWS_SECRETSMANAGER_REGION) -- d2-CQ #1.
    if "_secret_" in lowered:
        return True
    return credential_scrubber.is_credential_key(name)


def is_secret_env_var(name: str, value: str) -> bool:
    """Is this variable, with its value, a secret? A secret NAME always is
    (`is_secret_env_name` -- including `TOKENS`, `ACCESS_TOKENS`, `API_TOKENS`,
    whose words already say credential: a digits-only token is still a token).
    Any other `*TOKENS` name is decided by its value, with the config's rule
    (`credential_scrubber.is_count_value`): digits or nothing is a count
    (`MAX_TOKENS=4096`); anything else is saved tokens (`GITHUB_TOKENS`)."""
    if is_secret_env_name(name):
        return True
    return (credential_scrubber.names_a_count(name)
            and not credential_scrubber.is_count_value(value))


def scrubbed_child_env() -> dict[str, str]:
    """Return a copy of the current environment minus secret-shaped variables.

    The returned dict is a fresh copy; `os.environ` is never mutated. Every
    non-secret variable (PATH, SYSTEMROOT, HOME, locale, a count such as
    `MAX_TOKENS`, and any user variable `is_secret_env_var` passes) is
    preserved so the child process remains fully functional.
    """
    return {
        name: value
        for name, value in os.environ.items()
        if not is_secret_env_var(name, value)
    }
