"""null_sinks.py -- the null device, as each shell grammar spells it (sbsfix-a).

Plan: docs/PLANS/ide-product/2026-12-02-sbsfix-a-the-dev-server-task-runs.md (A).
Guide: docs/Master-Project-Guide/rebuild/backend/confinement-null-sinks.md.

A REDIRECT into the null device writes nothing: the shell opens the device and
everything sent to it is thrown away. So a redirect target that IS the null
device is not a write target, and ``effects.py`` drops it before any floor
runs (``echo hi > /dev/null`` used to meet the system-location floor and be
refused in every mode).

ONLY REDIRECTS. A program that names the device as an operand is judged as
before: ``mv x /dev/null`` and ``rm /dev/null`` replace or delete the device
node itself, so the predicate is applied where a grammar turns a redirect into
a write effect, never to verb operands.

EXACT SPELLINGS, AND THE SET IS CLOSED (ADR-072): the null device's names are
fixed by each shell and operating system, not a class that grows --

* bash (POSIX path names are case-sensitive): ``/dev/null``, and the two
  stream devices ``/dev/stdout`` and ``/dev/stderr`` (writing there writes to
  the command's own output, which the tool already returns);
* PowerShell (case-insensitive): the ``$null`` variable (also ``${null}``) and
  the Windows device name ``NUL``.

Anything else -- ``/dev/nullx``, ``/dev/sda``, ``/DEV/NULL``,
``/dev/null/../../etc/passwd``, ``/dev//null``, a variable holding the name --
is NOT a null sink and is judged as before; ``tests/test_sbsfix_a.py`` pins
each look-alike. An unknown grammar has no null spelling (fail closed).
"""
from __future__ import annotations

import re

__all__ = ["is_null_sink", "ps_null_redirect"]

#: bash: the exact, case-sensitive device paths.
_BASH = frozenset({"/dev/null", "/dev/stdout", "/dev/stderr"})
#: PowerShell: compared after lower-casing (variable and device names ignore case).
_POWERSHELL = frozenset({"$null", "${null}", "nul"})

_BY_GRAMMAR = {
    "bash": lambda s: s in _BASH,
    "powershell": lambda s: s.lower() in _POWERSHELL,
}

#: A PowerShell write-redirect operator: `>`, `>>`, or a stream-numbered one
#: (`2>`, `*>`, `3>>` ...). The streams are 1-6 and `*` (about_Redirection).
_PS_WRITE_OP = re.compile(r"^(?:[1-6*])?>>?")


def is_null_sink(spelling, grammar) -> bool:
    """True when *spelling*, a redirect target as the *grammar* ("bash" or
    "powershell") reads it, is the null device. Exact match only."""
    if not isinstance(spelling, str) or not spelling:
        return False
    check = _BY_GRAMMAR.get(grammar) if isinstance(grammar, str) else None
    return bool(check and check(spelling))


def ps_null_redirect(token, next_token) -> int:
    """How many PowerShell tokens a redirect into the null device spans at
    *token*: 2 for an operator token followed by a null target (`2> $null`),
    1 for an operator fused with one (`2>$null`, `*>NUL`), 0 otherwise -- the
    caller then judges the token as before."""
    if not isinstance(token, str):
        return 0
    op = _PS_WRITE_OP.match(token)
    if op is None:
        return 0
    rest = token[op.end():]
    if not rest:
        return 2 if is_null_sink(next_token, "powershell") else 0
    return 1 if is_null_sink(rest, "powershell") else 0
