"""powershell_command_names -- does a PowerShell command make a command name?

permsafe-B review round 1 (spec F4 / CQ F) and round 2 (spec R2-1). A
PowerShell command that makes, copies, renames, changes or removes a command
name (an alias or a function) can make a LATER word run something the line
does not show: ``Set-Alias g Invoke-Expression; g '...'``. Such a card is
never turned into an automatic run (``powershell_danger.ps_hidden_reasons``),
and where the new name's target can be read it is followed, so the danger
floor sees the real command (``powershell_danger._apply_user_aliases``).

The rule is judged by the DRIVE, not by a list of cmdlets: command names live
on the ``alias:`` and ``function:`` drives, and every item cmdlet works on
them (``Copy-Item alias:iex alias:g``, ``Rename-Item``, ``Set-Content``,
``Move-Item``, ``Remove-Item``, ``Set-Location alias:`` then a relative
``New-Item`` ...). So ANY cmdlet handed a path on one of those drives -- in any
case, quoted, backtick-spelled, or provider-qualified
(``Microsoft.PowerShell.Core\\Alias::g``) -- makes a command name, unless it is
a pure read (``_DRIVE_READS``, a closed list: the safe side is to card). A
name-drive listing piped into an item-writing cmdlet
(``gci alias: | Remove-Item``) counts too. Plus the named definers:
``Set-Alias`` / ``New-Alias`` / ``Import-Alias`` and the ``$alias:g = ...`` /
``${function:g} = ...`` variables.

Round 3 (spec S3-1 / CQ R3-1, R3-2): drive NAMES are open -- ``New-PSDrive Q
Alias ''`` makes ``Q:`` a second alias drive -- so making a drive of the Alias
or Function provider (or of a provider the line does not show) always asks
(``makes_name_drive``), and ``with_user_drives`` reads that drive's paths as ``alias:`` /
``function:`` paths so a copy through it is followed like one on ``alias:``.
A splat (``Copy-Item @p``) hides the path in a hashtable this check never
sees, so any cmdlet but a pure read handed one always asks
(``splat_hides_names``).

Pure: reads words only. Names reach it canonicalised by ``powershell_danger``.
"""
from __future__ import annotations

import re

__all__ = ["command_definition", "defines_command_name", "makes_name_drive", "ps_params",
           "splat_hides_names", "with_user_drives"]

_ALIAS_DEFINERS = frozenset({"Set-Alias", "New-Alias"})
#: Drive-qualified variables that define a command name (`$alias:g = 'iex'`,
#: `${function:g} = '...'`).
_NAME_DRIVE_VAR = re.compile(r"^\$\{?(?:alias|function):", re.IGNORECASE)
#: A path on a name drive: `alias:g`, `alias:\g`, `Alias::g`,
#: `Microsoft.PowerShell.Core\Function::g` (group 1 the drive, 2 the name).
_NAME_DRIVE_PATH = re.compile(
    r"^(?:microsoft\.powershell\.core\\)?(alias|function):{1,2}(.*)$",
    re.IGNORECASE | re.DOTALL)
#: Cmdlets that only READ a name drive (lower-case, with their built-in
#: aliases). Closed on purpose: any other cmdlet on a name drive defines.
_DRIVE_READS = frozenset({
    "get-item", "gi", "get-childitem", "gci", "ls", "dir", "get-content", "gc", "cat",
    "type", "test-path", "resolve-path", "rvpa", "get-itemproperty", "gp", "get-alias",
    "gal", "get-command", "gcm", "select-string", "sls", "measure-object", "measure",
    "get-help", "help", "man", "write-output", "echo", "write", "write-host",
})
#: Item cmdlets that change what a pipeline hands them (lower-case, with their
#: built-in aliases): after a name-drive listing, they change command names.
_ITEM_WRITERS = frozenset({
    "remove-item", "ri", "rm", "del", "erase", "rd", "rmdir", "set-item", "si",
    "new-item", "ni", "copy-item", "cpi", "copy", "cp", "move-item", "mi", "move", "mv",
    "rename-item", "rni", "ren", "clear-item", "cli", "set-content", "sc", "add-content",
    "ac", "clear-content", "clc", "set-itemproperty", "sp",
})
_SETTERS = frozenset({"set-item", "si", "new-item", "ni", "set-content", "sc"})
_COPIERS = frozenset({"copy-item", "cpi", "copy", "cp", "move-item", "mi", "move", "mv"})
_RENAMERS = frozenset({"rename-item", "rni", "ren"})
#: Parameters naming the item by its literal path; read as -Path.
_LITERAL_PATH = ("literalpath", "lp", "pspath")
#: `New-PSDrive` and its built-in aliases (lower-case).
_PSDRIVE_MAKERS = frozenset({"new-psdrive", "ndr", "mount"})
#: A provider that holds command names, bare or provider-qualified.
_NAME_PROVIDER = re.compile(r"^(?:microsoft\.powershell\.core\\)?(alias|function)$",
                            re.IGNORECASE)
#: A splatted argument (`@p`, `@args`, `@script:p`); `@(` and `@{` are literals.
_SPLAT = re.compile(r"^@\w[\w:]*$")
#: A path's drive part (group 1 any leading quote, 2 the drive, 3 the rest).
_ANY_DRIVE = re.compile(r"^(\s*['\"]?)([^\\/:'\"\s]+):(?!:)(.*)$", re.DOTALL)


def ps_params(args, names: tuple[str, ...], valued: tuple[str, ...]) -> dict[str, str]:
    """``{name: value}`` for *names* (full lower-case names, in positional
    order) from *args*, by PowerShell's unique-prefix rule. *valued* are the
    other parameters that take a value (skipped with it); anything else is a
    switch."""
    got: dict[str, str] = {}
    positional: list[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        if tok.startswith("-") and len(tok) > 1:
            pname, colon, val = tok[1:].partition(":")
            low = pname.lower()
            hits = [p for p in names + valued if p == low] or \
                   [p for p in names + valued if low and p.startswith(low)]
            if len(hits) == 1:
                if not colon:
                    val = args[i + 1] if i + 1 < len(args) else ""
                    i += 1
                if hits[0] in names:
                    got[hits[0]] = val
            i += 1
            continue
        positional.append(tok)
        i += 1
    for name in names:
        if name not in got and positional:
            got[name] = positional.pop(0)
    return got


def _drive_paths(token: str) -> list[tuple[str, str]]:
    """``(drive, name)`` for every comma-separated path in *token* that sits
    on a name drive; the value of an attached ``-Param:value`` counts."""
    tok = token.replace("`", "")
    if tok.startswith("-"):
        tok = tok.partition(":")[2]
    out = []
    for part in tok.split(","):
        m = _NAME_DRIVE_PATH.match(part.strip().strip("'\""))
        if m is not None:
            out.append((m.group(1).lower(), m.group(2).lstrip("\\/")))
    return out


def _as_path(args) -> list[str]:
    """``-LiteralPath`` / ``-lp`` / ``-PSPath`` read as ``-Path``."""
    out = []
    for tok in args:
        name, colon, val = tok[1:].partition(":") if tok.startswith("-") else ("", "", "")
        out.append("-Path" + colon + val if name.lower() in _LITERAL_PATH else tok)
    return out


def _first(value: str) -> tuple[str, str] | None:
    paths = _drive_paths(value)
    return paths[0] if paths else None


def _psdrive(args) -> tuple[str, str]:
    """``(drive, kind)`` of a ``New-PSDrive``: *kind* is ``alias`` or
    ``function`` for a command-name provider, ``other`` for another provider
    the line names plainly, and ``""`` when the provider cannot be read (a
    variable, a pattern, or not on the line -- it can come down the pipeline
    by property name)."""
    got = ps_params(args, ("name", "psprovider", "root"), ("description", "scope", "credential"))
    prov = got.get("psprovider", "").replace("`", "").strip("'\"")
    drive = got.get("name", "").replace("`", "").strip("'\"").lower()
    m = _NAME_PROVIDER.match(prov)
    if m is not None:
        return (drive, m.group(1).lower())
    if not prov or any(c in prov for c in "$(@*?["):
        return (drive, "")
    return (drive, "other")


def with_user_drives(pairs):
    """*pairs* with every path on a drive the command itself maps onto the
    Alias or Function provider rewritten onto ``alias:`` / ``function:``, so
    the drive rule and the alias follower read it as they read those."""
    drives = {}
    for name, args in pairs:
        if name.lower() in _PSDRIVE_MAKERS:
            drive, kind = _psdrive(args)
            if drive and kind in ("alias", "function"):
                drives[drive] = kind
    if not drives:
        return pairs
    return [(name, tuple(_remap(a, drives) for a in args)) for name, args in pairs]


def _remap(token: str, drives: dict[str, str]) -> str:
    head, sep, body = token.partition(":") if token.startswith("-") else ("", "", token)
    if not sep:
        head, body = "", token
    parts = []
    for part in body.split(","):
        m = _ANY_DRIVE.match(part)
        kind = drives.get(m.group(2).replace("`", "").lower()) if m else None
        parts.append(f"{m.group(1)}{kind}:{m.group(3)}" if kind else part)
    return head + sep + ",".join(parts)


def _drive_definition(low: str, args) -> tuple[str, str]:
    """``(alias, target)`` when the new alias and what it stands for can be
    read; ``("", "")`` for any other change to a name drive."""
    args = _as_path(args)
    if low in _SETTERS:
        got = ps_params(args, ("path", "value"), ("name", "itemtype", "type", "credential",
                                                  "filter", "include", "exclude", "encoding"))
        where = _first(got.get("path", ""))
        if where and where[0] == "alias":
            name = where[1] or ps_params(args, ("name",), ("path", "value")).get("name", "")
            if name and got.get("value"):
                return (name.lower(), got["value"])
    elif low in _COPIERS:
        got = ps_params(args, ("path", "destination"), ("filter", "include", "exclude",
                                                        "credential"))
        src, dst = _first(got.get("path", "")), _first(got.get("destination", ""))
        if src and dst and src[0] == dst[0] == "alias" and src[1] and dst[1]:
            return (dst[1].lower(), src[1])
    elif low in _RENAMERS:
        got = ps_params(args, ("path", "newname"), ("credential",))
        src, new = _first(got.get("path", "")), got.get("newname", "")
        new = (_first(new) or ("", new))[1]
        if src and src[0] == "alias" and src[1] and new:
            return (new.lower(), src[1])
    return ("", "")


def command_definition(name: str, args) -> tuple[str, str] | None:
    """``(alias, target)`` when a pair defines an alias whose target can be
    read; ``("", "")`` when it makes or changes some other command name (a
    function, an imported alias file, a removed alias); None when it touches
    no command name."""
    m = _NAME_DRIVE_VAR.match(name)
    if m is not None:
        drive = m.group(0).lstrip("${").rstrip(":").lower()
        if drive == "alias" and len(args) > 1 and args[0] == "=":
            return (name[m.end():].rstrip("}").lower(), args[1])
        return ("", "")
    if not args:                      # `sal` alone defines nothing (it errors)
        return None
    if name == "Import-Alias":
        return ("", "")
    if name in _ALIAS_DEFINERS:
        got = ps_params(args, ("name", "value"), ("description", "option", "scope"))
        return (got.get("name", "").lower(), got.get("value", ""))
    low = name.lower()
    if low in _DRIVE_READS or not any(_drive_paths(a) for a in args):
        return None
    return _drive_definition(low, args)


def defines_command_name(pairs) -> bool:
    """True when the command makes or changes a command name anywhere: a
    definition, or a name-drive read in a command that also runs an
    item-writing cmdlet (`gci alias: | Remove-Item`)."""
    if any(command_definition(n, a) is not None for n, a in pairs):
        return True
    reads_drive = any(n.lower() in _DRIVE_READS and any(_drive_paths(x) for x in a)
                      for n, a in pairs)
    return reads_drive and any(n.lower() in _ITEM_WRITERS for n, _a in pairs)


def makes_name_drive(pairs) -> bool:
    """True when the command makes a drive of the Alias or Function provider,
    or one whose provider the line does not show (spec S3-1 / CQ R3-1)."""
    return any(n.lower() in _PSDRIVE_MAKERS and _psdrive(a)[1] != "other" for n, a in pairs)


def splat_hides_names(pairs) -> bool:
    """True when a splat (`@p`) hides the names or paths of a cmdlet that is
    not a pure read, or of a read whose listing is piped into an item writer
    (`gci @p | Remove-Item`) -- the path sits in a hashtable (CQ R3-2)."""
    def splat(args) -> bool:
        return any(_SPLAT.match(a) for a in args)
    if any(n.lower() not in _DRIVE_READS and splat(a) for n, a in pairs):
        return True
    return (any(n.lower() in _DRIVE_READS and splat(a) for n, a in pairs)
            and any(n.lower() in _ITEM_WRITERS for n, _a in pairs))
