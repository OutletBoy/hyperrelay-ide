"""powershell_danger.py -- targeted PowerShell danger grammar for the shared engine.

This module is the PowerShell counterpart of `bash_parser` for the cross-shell
hard floor (Epic A / A0b). It is deliberately NOT a full PowerShell AST: it is a
*targeted* analyzer that produces shell-neutral `(cmd_name, args)` pairs which the
shared decision engine (`shell_danger.matches_danger` + `ps_flag_matcher`) walks
against the PS danger catalog defined here.

Targeted = SCOPE, not rigor (spec sec.4.1 caveat 1). The in-scope forms must be
COMPLETE: every alias of each floored cmdlet, recursive `-EncodedCommand` decode,
and the `<network-fetch> | iex` download cradle. Backtick insertion
(`` Remo`ve-Item ``), a module-qualified name
(`Microsoft.PowerShell.Management\\Remove-Item`), an alias the command defines
itself (`Set-Alias g Remove-Item; g ...`) and a literal handed to
`[scriptblock]::Create('...')` are read as the command they spell (permsafe-B
round 1). The known residuals it does NOT catch (string construction
`& ('Remov'+'e-Item')`, text built at run time and run as code) are spec
sec.4.3 honest residuals: never floored, but the card is bypass-proof
(`ps_hidden_reasons`). The true boundary for those is A2's interactive gate +
the deferred OS sandbox.

Design mirrors `bash_parser`'s quote-aware character-level tokenizer rather than
shlex: PowerShell has `-Param`/`-Param:value` named params, prefix-abbreviated
switches (`-r` == `-Recurse`), and base64 `-EncodedCommand` payloads that shlex
cannot reason about.

Public API:
    ps_command_pairs(command: str) -> list[tuple[str, tuple[str, ...]]]
    PS_ALIASES, PS_DANGEROUS_PATTERNS, PS_CRADLE_SENTINEL, PS_OPAQUE_SENTINEL

The analyzer NEVER raises (mirrors `parse_bash_command`): on any failure it
returns a fail-closed opaque sentinel pair so the catalog BLOCKs rather than
silently passing a command it could not analyze.
"""
from __future__ import annotations

import base64
import logging
import re

from server.engine_rebuild.powershell_command_names import (
    command_definition,
    defines_command_name,
    makes_name_drive,
    splat_hides_names,
    with_user_drives,
)
from server.engine_rebuild.shell_danger import DangerousPattern

logger = logging.getLogger(__name__)

__all__ = [
    "PS_ALIASES",
    "PS_DANGEROUS_PATTERNS",
    "PS_CRADLE_SENTINEL",
    "PS_OPAQUE_SENTINEL",
    "PS_DYNAMIC_CALL_SENTINEL",
    "PS_CODE_RUNNERS",
    "ps_command_pairs",
    "ps_hidden_reasons",
]


# Synthetic pair names emitted by the analyzer and floored by the catalog.
PS_CRADLE_SENTINEL = "__ps_download_cradle__"
PS_OPAQUE_SENTINEL = "__ps_encoded_opaque__"
#: A call operator whose target is computed (`& ('Remov'+'e-Item')`): the
#: program is known only when it runs (permsafe-B item 7). Never floored; it
#: makes the card bypass-proof.
PS_DYNAMIC_CALL_SENTINEL = "__ps_dynamic_call__"

# Recursion bound for nested -EncodedCommand decode. Beyond this depth the input
# is treated as unanalyzable obfuscation -> fail-closed opaque sentinel.
_MAX_DECODE_DEPTH = 8


# ---------------------------------------------------------------------------
# Alias table (COMPLETE per floored cmdlet -- spec sec.4.1 caveat 1)
# ---------------------------------------------------------------------------
#
# Keys are lowercased bare alias names; values are canonical cmdlet names. The
# canonical name is what the danger catalog matches against (case-insensitively).
# `curl`/`wget` ARE built-in aliases for Invoke-WebRequest on the tool's
# WinPS-5.1 fallback (powershell_tool.py), so they MUST resolve here or the floor
# is trivially evaded by the shorter name.

PS_ALIASES: dict[str, str] = {
    # Remove-Item
    "rm": "Remove-Item",
    "del": "Remove-Item",
    "ri": "Remove-Item",
    "rmdir": "Remove-Item",
    "rd": "Remove-Item",
    "erase": "Remove-Item",
    # Invoke-WebRequest
    "iwr": "Invoke-WebRequest",
    "curl": "Invoke-WebRequest",
    "wget": "Invoke-WebRequest",
    # Invoke-RestMethod
    "irm": "Invoke-RestMethod",
    # Invoke-Expression
    "iex": "Invoke-Expression",
    # Code runners (permsafe-B item 7): each runs text or another program.
    "saps": "Start-Process",
    "start": "Start-Process",
    "icm": "Invoke-Command",
    "sajb": "Start-Job",
    "ii": "Invoke-Item",
    "iwmi": "Invoke-WmiMethod",
    # Command-name definers (permsafe-B round 1): a later name may then run
    # a different command.
    "sal": "Set-Alias",
    "nal": "New-Alias",
    "ipal": "Import-Alias",
    "si": "Set-Item",
    # Non-floored but useful for structural fidelity / future catalog growth.
    "ni": "New-Item",
    "sl": "Set-Location",
    "cd": "Set-Location",
}

# Canonical net-fetch cmdlets whose output piped into Invoke-Expression forms the
# download cradle.
_NET_FETCH_CANON = frozenset({"Invoke-WebRequest", "Invoke-RestMethod"})
_IEX_CANON = "Invoke-Expression"

#: Cmdlets that run TEXT as code or start ANOTHER program the command line
#: does not show being judged (permsafe-B item 7): a card on one is never
#: turned into an automatic run. Open by nature -- a floor, pinned row by row
#: in tests/test_permsafe_b.py.
PS_CODE_RUNNERS = frozenset({
    "Invoke-Expression", "Start-Process", "Invoke-Command", "Start-Job",
    "Start-ThreadJob", "Invoke-Item", "Add-Type", "Invoke-WmiMethod",
    "Invoke-CimMethod", "Register-ScheduledTask", "New-Service",
})


# ---------------------------------------------------------------------------
# PowerShell danger catalog
# ---------------------------------------------------------------------------
#
# CALIBRATION BAR (LA fact-check 2026-06-07): the yolo-proof floor is reserved
# for catastrophic-irreversible-SYSTEM ops -- "would you NEVER want this auto-run,
# even in BYPASS?" Routine-destructive ops (single-file delete/clear) ride the
# ASK_USER card (A2), NOT the floor. An over-broad floor that blocks routine ops
# in Bypass trains users to distrust + disable it.
#
# Standalone -Force (no -Recurse) is OMITTED: empirically confirmed (A0b-2a,
# test_powershell_danger.test_remove_item_force_does_not_recurse) that under the
# tool's -NonInteractive invocation `Remove-Item -Force <non-empty-dir>` does NOT
# recurse -- it errors trying to prompt about the non-empty container. PS -Force
# != bash -f; -Recurse is the sole recursive-delete trigger. This is a DELIBERATE
# PS-vs-bash calibration (Rider 1), not a gap. Re-verify on a pwsh-7 host
# (single-shell residual: this host had WinPS 5.1 only).

PS_DANGEROUS_PATTERNS: list[DangerousPattern] = [
    DangerousPattern(
        commands=("Remove-Item",),
        flags=("-Recurse",),
        description="Recursive delete erases directory trees with no recovery path.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("Format-Volume",),
        flags=(),
        description="Volume formatter discards every byte on the target volume.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("Clear-Disk",),
        flags=(),
        description="Disk clear removes all partitions and data from the disk.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=(PS_CRADLE_SENTINEL,),
        flags=(),
        description="Network fetch piped into Invoke-Expression -- unreviewable remote code execution.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=(PS_OPAQUE_SENTINEL,),
        flags=(),
        description="PowerShell command could not be safely analyzed (encoded/opaque) -- blocked.",
        case_sensitive=False,
    ),
]


# ---------------------------------------------------------------------------
# Tokenizer
# ---------------------------------------------------------------------------
#
# Produces a flat token stream of ("W", value) | ("PIPE",) | ("SEP",). Quote
# state is tracked so separators inside quotes stay literal. Quote delimiters are
# STRIPPED from the value (and adjacent quoted/unquoted runs concatenate, matching
# PowerShell), so `"-Recurse"` yields the bare switch -- conservative over-block
# on a danger floor. A backtick is the escape char both OUTSIDE quotes (it makes
# the next character literal, so `` Remo`ve-Item `` reads as Remove-Item --
# closed in permsafe-B round 1) and inside double quotes, and is consumed.

_BREAK_CHARS = set(" \t\r\n;|&(){}")
#: The characters PowerShell reads as a parameter's leading `-`: en dash, em dash,
#: horizontal bar (truebypass F5). Only the first character is read so.
_DASH_LIKE = frozenset("\u2013\u2014\u2015")


def _match_close(text: str, i: int, open_c: str, close_c: str) -> int:
    """Index just past the *close_c* matching the *open_c* at ``text[i]``,
    skipping quoted strings and backtick escapes; ``len(text)`` when unclosed
    (the rest is then read as the body -- more is analysed, never less)."""
    depth, j, n = 0, i, len(text)
    while j < n:
        c = text[j]
        if c == "`":
            j += 2
            continue
        if c in "'\"":
            j += 1
            while j < n and text[j] != c:
                j += 2 if (c == '"' and text[j] == "`") else 1
        elif c == open_c:
            depth += 1
        elif c == close_c:
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return n


def _read_word(text: str, i: int, n: int, subs: list[str] | None = None) -> tuple[str, int]:
    """One word. A ``$( )`` inside a double-quoted string (and so inside an
    ``@" "@`` here-string) runs when the string is built: its text is added to
    *subs* for analysis as commands (permsafe-B item 7). ``${name}`` is one
    variable word."""
    subs = subs if subs is not None else []
    out: list[str] = []
    while i < n:
        c = text[i]
        if c == "$" and i + 1 < n and text[i + 1] == "{":
            end = _match_close(text, i + 1, "{", "}")
            out.append(text[i:end])
            i = end
            continue
        if c in _BREAK_CHARS:
            break
        if c == "`":
            # Outside quotes a backtick makes the next character literal
            # (`I`EX` is `IEX`, permsafe-B round 1, spec F4 / CQ F); before a line
            # break it continues the line, which `_lex` skips as a blank.
            # The special escapes (`n, `t ...) are read as their letter: a
            # name spelled with one either fails in PowerShell or IS that
            # name, so the letter is the safe reading.
            if i + 1 < n and text[i + 1] in "\r\n":
                break
            if i + 1 < n:
                out.append(text[i + 1])
            i += 2
            continue
        if c == "'":
            i += 1
            buf: list[str] = []
            while i < n:
                if text[i] == "'":
                    # '' is an escaped literal single quote inside a literal string
                    if i + 1 < n and text[i + 1] == "'":
                        buf.append("'")
                        i += 2
                        continue
                    i += 1
                    break
                buf.append(text[i])
                i += 1
            out.append("".join(buf))
            continue
        if c == '"':
            i += 1
            dbuf: list[str] = []
            while i < n:
                if text[i] == '"':
                    i += 1
                    break
                if text[i] == "`" and i + 1 < n:
                    dbuf.append(text[i + 1])
                    i += 2
                    continue
                if text[i] == "$" and i + 1 < n and text[i + 1] == "(":
                    end = _match_close(text, i + 1, "(", ")")
                    subs.append(text[i + 2:end - 1])
                    dbuf.append(text[i:end])
                    i = end
                    continue
                dbuf.append(text[i])
                i += 1
            out.append("".join(dbuf))
            continue
        out.append(c)
        i += 1
    return "".join(out), i


def _lex(text: str) -> tuple[list[tuple], list[str], bool]:
    """``(tokens, sub-expression texts, saw a computed call)``. Every ``$( )``,
    ``@( )``, ``( )`` and ``{ }`` body is ALSO returned as text to be analysed
    as its own statements (permsafe-B item 7): the tokens still flow into the
    enclosing statement as before, so the download-cradle check is unchanged,
    while a command inside (`$x = $(Remove-Item ...)`,
    `ForEach-Object { Remove-Item ... }`) is seen at the head of a statement."""
    tokens: list[tuple] = []
    subs: list[str] = []
    dynamic_call = False
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in " \t":
            i += 1
            continue
        if c == "`" and i + 1 < n and text[i + 1] in "\r\n":
            # line continuation: the statement goes on after the line break
            i += 3 if text[i + 1:i + 3] == "\r\n" else 2
            continue
        if c in "\r\n;":
            tokens.append(("SEP",))
            i += 1
            continue
        if c == "|":
            if i + 1 < n and text[i + 1] == "|":
                tokens.append(("SEP",))
                i += 2
            else:
                tokens.append(("PIPE",))
                i += 1
            continue
        if c == "&":
            if i + 1 < n and text[i + 1] == "&":
                tokens.append(("SEP",))
                i += 2
            else:
                # standalone call operator -> treat as whitespace (a literal
                # cmdlet name after `&` still surfaces). A target built from an
                # expression (`& ('Remov'+'e-Item')`) is known only when it
                # runs: recorded so the card is bypass-proof (permsafe-B).
                j = i + 1
                while j < n and text[j] in " \t":
                    j += 1
                if j < n and text[j] == "(":
                    dynamic_call = True
                i += 1
            continue
        # $( ... ), @( ... ), ( ... ), { ... } and @{ ... }: skip the opening
        # marker so the inner tokens flow into the current statement (the
        # closer is a break/skip char), and keep the body for its own analysis.
        # `${name}` is ONE variable word (read by `_read_word`), never a block.
        if i + 1 < n and ((c == "$" and text[i + 1] == "(")
                          or (c == "@" and text[i + 1] in "({")):
            opener = text[i + 1]
            end = _match_close(text, i + 1, opener, ")" if opener == "(" else "}")
            subs.append(text[i + 2:end - 1])
            i += 2
            continue
        if c in "({":
            end = _match_close(text, i, c, ")" if c == "(" else "}")
            subs.append(text[i + 1:end - 1])
            i += 1
            continue
        if c in ")}":
            i += 1
            continue
        word, ni = _read_word(text, i, n, subs)
        if ni == i:  # defensive: guarantee forward progress
            ni = i + 1
        if word != "":
            if word[0] in _DASH_LIKE:   # truebypass F5: PowerShell reads it as `-`
                word = "-" + word[1:]
            tokens.append(("W", word))
        i = ni
    return tokens, subs, dynamic_call


def _group(tokens: list[tuple]) -> list[list[list[str]]]:
    """Group the token stream into statements -> pipeline stages -> token lists."""
    statements: list[list[list[str]]] = []
    cur_stmt: list[list[str]] = []
    cur_stage: list[str] = []

    def flush_stage() -> None:
        nonlocal cur_stage
        if cur_stage:
            cur_stmt.append(cur_stage)
            cur_stage = []

    def flush_stmt() -> None:
        nonlocal cur_stmt
        flush_stage()
        if cur_stmt:
            statements.append(cur_stmt)
            cur_stmt = []

    for t in tokens:
        kind = t[0]
        if kind == "W":
            cur_stage.append(t[1])
        elif kind == "PIPE":
            flush_stage()
        else:  # SEP
            flush_stmt()
    flush_stmt()
    return statements


# ---------------------------------------------------------------------------
# Canonicalization + encoded-payload extraction
# ---------------------------------------------------------------------------


#: Every name this module knows, keyed lower-case: cmdlet names match whatever
#: their case (`IEX`, `REMOVE-ITEM`, permsafe-B item 7), exactly as PowerShell
#: resolves them. Derived from the tables above, so a new entry joins itself.
_CANON_BY_LOWER: dict[str, str] = {
    **{c.lower(): c for c in (
        set(PS_ALIASES.values()) | _NET_FETCH_CANON | PS_CODE_RUNNERS
        | {c for p in PS_DANGEROUS_PATTERNS for c in p.commands})},
    **PS_ALIASES,
}


#: `Module.Name\Verb-Noun`: a command named through its module (permsafe-B
#: round 1). The rest counts when it is a known name or Verb-Noun shaped; a
#: relative script path (`tools\run.ps1`) is neither and is left alone.
_MODULE_QUALIFIED = re.compile(r"^[A-Za-z_][\w.]*\\(.+)$")
_VERB_NOUN = re.compile(r"^[A-Za-z]+-[A-Za-z]\w*$")


def _canon(token: str) -> str:
    low = token.lower()
    if low in _CANON_BY_LOWER:
        return _CANON_BY_LOWER[low]
    m = _MODULE_QUALIFIED.match(token)
    if m is not None and (m.group(1).lower() in _CANON_BY_LOWER or _VERB_NOUN.match(m.group(1))):
        return _canon(m.group(1))
    if low.endswith(".exe"):
        low = low[:-4]
    return PS_ALIASES.get(low, token)


def _is_enc_flag(name: str) -> bool:
    """True when *name* (a flag name without the leading '-') is a prefix-
    abbreviation of 'encodedcommand' -- covers -e, -enc, -EncodedCommand. Real
    params like -Encoding are NOT prefixes ('encodedcommand'.startswith('encoding')
    is False) so they do not trigger a decode."""
    nl = name.lower()
    return bool(nl) and "encodedcommand".startswith(nl)


def _find_encoded_payloads(stage_tokens: list[str]) -> list[str]:
    """Scan a stage's full token list (name + args) for -EncodedCommand-style
    flags and return their base64 payloads (next token, or the value after ':')."""
    payloads: list[str] = []
    n = len(stage_tokens)
    for idx, tok in enumerate(stage_tokens):
        if not tok.startswith("-"):
            continue
        name = tok[1:]
        if ":" in name:
            pname, _, pval = name.partition(":")
            if pval and _is_enc_flag(pname):
                payloads.append(pval)
            continue
        if _is_enc_flag(name) and idx + 1 < n:
            payloads.append(stage_tokens[idx + 1])
    return payloads


def _decode_encoded(b64: str) -> str | None:
    """Decode a -EncodedCommand payload (base64 of UTF-16LE). None on failure."""
    try:
        return base64.b64decode(b64, validate=False).decode("utf-16-le")
    except Exception as exc:  # bad base64 / not UTF-16LE -> not an encoded payload
        logger.debug("ps -EncodedCommand decode skipped (not valid payload): %s", exc)
        return None


def _has_cradle(stage_names: list[str]) -> bool:
    """True when a net-fetch stage precedes an Invoke-Expression stage in the same
    pipeline (the `<fetch> | iex` download cradle)."""
    seen_fetch = False
    for name in stage_names:
        if name in _NET_FETCH_CANON:
            seen_fetch = True
        elif name == _IEX_CANON and seen_fetch:
            return True
    return False


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


#: .NET doors that turn TEXT into code (permsafe-B round 1, spec F4 / CQ F). Matched
#: over every word; any hit makes the card bypass-proof. A literal string
#: handed to one of them is also read as commands (`_CODE_LITERAL`).
_TEXT_AS_CODE = re.compile(
    r"\[(?:[\w.]*\.)?(?:scriptblock|powershell)\]::create"
    r"|\$executioncontext\b"
    r"|\.(?:invokescript|newscriptblock|addscript)\b"
    r"|\.(?:begin)?invoke(?:returnasis|withcontext)?$",
    re.IGNORECASE)
_CODE_LITERAL = re.compile(
    r"(?:\[(?:[\w.]*\.)?scriptblock\]::create|\.(?:invokescript|newscriptblock|addscript))"
    r"\s*\(\s*('(?:[^']|'')*'|\"(?:[^\"`]|`.)*\")",
    re.IGNORECASE | re.DOTALL)


def _unquote(literal: str) -> str:
    body = literal[1:-1]
    if literal[0] == "'":
        return body.replace("''", "'")
    return re.sub(r"`(.)", r"\1", body, flags=re.DOTALL)


def _analyze(text: str, depth: int) -> list[tuple[str, tuple[str, ...]]]:
    if depth > _MAX_DECODE_DEPTH:
        # Nested-encode obfuscation beyond the bound -> unanalyzable -> fail closed.
        return [(PS_OPAQUE_SENTINEL, ())]

    pairs: list[tuple[str, tuple[str, ...]]] = []
    tokens, subs, dynamic_call = _lex(text)
    for stage_list in _group(tokens):
        stage_names: list[str] = []
        for stage in stage_list:
            if not stage:
                continue
            name = _canon(stage[0])
            pairs.append((name, tuple(stage[1:])))
            stage_names.append(name)
            for payload in _find_encoded_payloads(stage):
                decoded = _decode_encoded(payload)
                if decoded is not None:
                    pairs.extend(_analyze(decoded, depth + 1))
        if _has_cradle(stage_names):
            pairs.append((PS_CRADLE_SENTINEL, ()))
    for sub in subs:
        if sub.strip():
            pairs.extend(_analyze(sub, depth + 1))
    for m in _CODE_LITERAL.finditer(text):
        pairs.extend(_analyze(_unquote(m.group(1)), depth + 1))
    if dynamic_call:
        pairs.append((PS_DYNAMIC_CALL_SENTINEL, ()))
    return pairs


_ASSIGN_OPS = ("=", "+=", "-=", "*=", "/=", "%=", "??=")


def _is_dynamic_head(name: str, args: tuple[str, ...]) -> bool:
    """A statement headed by a variable or a built string is a call worked out
    only when it runs (`& $cmd`, `$c x`, `$obj.Method()`) -- unless it is an
    assignment (`$x = 5`, `$env:X='y'`)."""
    if "$" not in name:
        return False
    if name.startswith("$") and ("=" in name or (args and args[0] in _ASSIGN_OPS)):
        return False
    return True


#: How many alias-to-alias hops a call is followed (a loop ends here).
_MAX_ALIAS_HOPS = 8


def _apply_user_aliases(pairs):
    """Rename every call of an alias the command defines itself to the command
    it stands for (`Set-Alias g Remove-Item; g -Recurse ...`). Definitions are
    collected from the whole command first, wherever they sit (the safe side)."""
    aliases: dict[str, str] = {}
    for name, args in pairs:
        d = command_definition(name, args)
        if d and d[0] and d[1]:
            aliases[d[0]] = d[1]
    if not aliases:
        return pairs
    out = []
    for name, args in pairs:
        for _hop in range(_MAX_ALIAS_HOPS):
            target = aliases.get(name.lower())
            if target is None or _canon(target) == name:
                break
            name = _canon(target)
        out.append((name, args))
    return out


def ps_hidden_reasons(pairs) -> list[str]:
    """Why a PowerShell card must be bypass-proof (empty when it need not be):
    text run as code or another program started (``PS_CODE_RUNNERS``), a call
    whose target is computed, a dot-sourced script (permsafe-B item 7); a
    .NET door that runs text as code, a command name the command defines
    itself (round 1, spec F4 / CQ F); a drive for command names, a splat that
    hides what a cmdlet changes (round 3, spec S3-1 / CQ R3-1, R3-2)."""
    reasons: list[str] = []
    runners = sorted({name for name, _a in pairs if name in PS_CODE_RUNNERS})
    if runners:
        reasons.append(f"it runs text as code or starts another program ({', '.join(runners)})")
    if any(_TEXT_AS_CODE.search(w) for name, args in pairs for w in (name, *args)):
        reasons.append("it turns text into code and runs it")
    if any(name == PS_DYNAMIC_CALL_SENTINEL or _is_dynamic_head(name, tuple(args))
           for name, args in pairs):
        reasons.append("the program it calls is worked out only when it runs")
    if any(name == "." and args for name, args in pairs):
        reasons.append("it runs the commands in a script file the command line does not show")
    if defines_command_name(pairs):
        reasons.append("it defines a command name, so a later name may run a different command")
    if makes_name_drive(pairs):
        reasons.append("it makes a drive for command names, so a later name may run a "
                       "different command")
    if splat_hides_names(pairs):
        reasons.append("it hands a command its settings in a variable, so this check "
                       "cannot see what it changes")
    return reasons


def ps_command_pairs(command: str) -> list[tuple[str, tuple[str, ...]]]:
    """Produce shell-neutral `(cmd_name, args)` pairs from a PowerShell command.

    Never raises. On empty input returns `[]`; on any analysis failure returns a
    single fail-closed opaque sentinel pair so the catalog BLOCKs the command
    rather than silently passing one that could not be analyzed.
    """
    if not command or not command.strip():
        return []
    try:
        return _apply_user_aliases(with_user_drives(_analyze(command, 0)))
    except Exception as exc:  # defensive: fail closed, never propagate
        logger.warning(
            "ps_command_pairs: analysis failed -> fail-closed opaque sentinel: %s",
            exc,
            exc_info=True,
        )
        return [(PS_OPAQUE_SENTINEL, ())]
