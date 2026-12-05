"""shell_danger.py -- shell-agnostic danger-pattern decision engine.

The matching loop, formerly bash_parser.walker.has_dangerous_pattern, lifted
to be shell-neutral. Per-shell grammars produce `pairs` (list[(cmd_name,
args)] of plain strings); a per-shell `flag_matcher` supplies the flag
semantics (bash short-flag bundling vs PowerShell named-param prefix-
abbreviation). One decision: a pattern matches when a pair's command name
matches AND (if the pattern declares flags) at least one arg matches one flag.

This module imports nothing from bash_parser -- it is the lower layer that
bash_parser.walker (and, in A0b, powershell_danger) delegate UP to. Keeping
the dependency one-directional avoids an import cycle: DangerousPattern lives
here and bash_parser.nodes re-exports it for back-compat.
"""
from __future__ import annotations
import dataclasses
import logging
from typing import Callable

logger = logging.getLogger(__name__)

FlagMatcher = Callable[[str, str, bool], bool]  # (flag, arg, case_sensitive) -> bool


@dataclasses.dataclass(frozen=True)
class DangerousPattern:
    commands: tuple[str, ...]
    flags: tuple[str, ...]
    description: str
    case_sensitive: bool = True


def bash_flag_matcher(flag: str, arg: str, case_sensitive: bool) -> bool:
    """Bash short-flag semantics: substring OR bundle (-rf contains -r, -f)."""
    a = arg if case_sensitive else arg.lower()
    f = flag if case_sensitive else flag.lower()
    if f in a:
        return True
    if (f.startswith("-") and not f.startswith("--") and len(f) > 1
            and a.startswith("-") and not a.startswith("--") and len(a) > 1):
        return set(f[1:]).issubset(set(a[1:]))
    return False


def ps_flag_matcher(flag: str, arg: str, case_sensitive: bool) -> bool:
    """PowerShell named-param semantics (caveat 2b): case-insensitive by
    default; PREFIX-ABBREVIATION (-r / -rec match -Recurse); NO bundling.
    Conservative: any prefix of the flag name matches (an ambiguous abbrev is
    treated as a hit -- over-BLOCK beats miss on a danger floor)."""
    f = flag if case_sensitive else flag.lower()
    a = arg if case_sensitive else arg.lower()
    if not f.startswith("-") or not a.startswith("-"):
        return f == a
    f_name = f[1:]
    a_name = a[1:].split(":", 1)[0]          # strip -Param:value form
    return bool(a_name) and f_name.startswith(a_name)


def matches_danger(
    pairs: list[tuple[str, tuple[str, ...]]],
    patterns: list[DangerousPattern],
    flag_matcher: FlagMatcher,
) -> bool:
    try:
        for cmd_name, cmd_args in pairs:
            for pat in patterns:
                targets = (pat.commands if pat.case_sensitive
                           else tuple(c.lower() for c in pat.commands))
                check = cmd_name if pat.case_sensitive else cmd_name.lower()
                if check not in targets:
                    continue
                if not pat.flags:
                    return True
                for arg in cmd_args:
                    for flag in pat.flags:
                        if flag_matcher(flag, arg, pat.case_sensitive):
                            return True
        return False
    except Exception as exc:  # defensive: fail CLOSED on the danger floor.
        # Both runtime consumers (bash_parser.walker.has_dangerous_pattern and
        # permission_engine._classify_powershell) route a True verdict straight to
        # a sec.3.4 BLOCK, so an unexpected matcher error yields DANGEROUS (True),
        # NOT silent-allow -- a fail-open floor is worse than an over-block. The
        # explicit logged-behavior contract is retained.
        logger.error("matches_danger: unexpected error -> fail-closed DANGEROUS(True): %s", exc, exc_info=True)
        return True
