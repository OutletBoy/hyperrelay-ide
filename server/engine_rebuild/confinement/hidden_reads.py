"""hidden_reads -- files a command reads without naming them to its reader.

permsafe-B review round 1 (spec F1; CQ A, B and E). Three shapes hand a program
files that no argument of THAT program names, so the verb funnel
(``shell_verb_effects``) never sees them read:

* ``find START... -exec PROG {} +`` (and ``-execdir`` / ``-ok`` / ``-okdir``):
  PROG reads what find finds under each START folder. The START folders are
  read targets, so ``find ~/.ssh -exec cat {} +`` meets the secret floor exactly
  as ``cat ~/.ssh/id_rsa`` does.
* ``xargs -a FILE`` / ``--arg-file=FILE``: xargs reads FILE for the program's
  arguments. FILE is a read target.
* PowerShell ``Get-ChildItem PATH | <stage>``: the listed files flow down the
  pipeline into the next stage (``Get-Content``, ``Copy-Item`` ...). PATH is a
  read target unless every later stage only shapes the objects
  (``Select-Object``, ``Where-Object``, ``Format-Table`` ...). Review round 2
  (spec R2-2, CQ R4): the rule is "a stage that hands file ITEMS down a
  pipeline" -- every item carries a PSPath the next stage binds to -- so
  ``Get-Item``, ``Resolve-Path`` and ``Get-ItemProperty`` are producers too;
  and a name search (``gci ~ -Recurse -Filter id_rsa | gc``) reads files of
  that NAME, so ``PATH/NAME`` is a read target as well and meets the
  secret-file name rules. (A recursive read of a folder that merely CONTAINS
  a key folder is a separate, known gap, filed for game plan 2.)

The files these shapes finally read are known only at run time, so the
classifier cards them never_auto regardless; this module lets the secret,
protected-file and reach floors see every folder that IS written down. It only
reads words and returns raw path strings; ``effects`` resolves them.
"""
from __future__ import annotations

__all__ = ["bash_hidden_read_targets", "ps_listing_read_targets"]

_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
#: find's leading options (before the start folders): -H -L -P, and -D / -O
#: which take a value when it is not attached.
_FIND_LEAD_FLAGS = frozenset({"-H", "-L", "-P"})
_FIND_LEAD_ARGS = frozenset({"-D", "-O"})
#: Words that open find's expression when they come where a folder could.
_FIND_EXPR_OPEN = frozenset({"(", ")", "!", ","})

_GCI_VALUED = ("filter", "include", "exclude", "depth", "attributes")
#: PowerShell stages that hand file items down a pipeline (lower-case, with
#: the built-in aliases) -> their parameters whose value is NOT a path, matched
#: by PowerShell's unique-prefix rule. Closed per cmdlet (each one's own
#: documented parameters); a producer missing here is an ordinary card, as
#: before round 1.
_PS_PRODUCERS: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(("get-childitem", "gci", "ls", "dir"), _GCI_VALUED),
    **dict.fromkeys(("get-item", "gi"), ("filter", "include", "exclude", "stream",
                                         "credential")),
    **dict.fromkeys(("resolve-path", "rvpa"), ("relativebasepath", "credential")),
    **dict.fromkeys(("get-itemproperty", "gp"), ("name", "filter", "include", "exclude",
                                                 "credential")),
}
#: The listers whose SECOND positional word is -Filter.
_PS_FILTER_SECOND = frozenset({"get-childitem", "gci", "ls", "dir"})
#: Parameters that name the files searched for.
_PS_NAME_PARAMS = ("filter", "include")
#: Stages that only shape or show objects and never open the files. Closed
#: on purpose: any other stage after a listing counts as a reader (the safe
#: side).
_PS_OBJECT_ONLY = frozenset({
    "select-object", "select", "where-object", "where", "?", "sort-object", "sort",
    "format-table", "ft", "format-list", "fl", "format-wide", "fw", "measure-object",
    "measure", "group-object", "group", "out-string", "out-host", "oh", "out-default",
    "out-null",
})
_PS_PATH_PARAMS = ("path", "literalpath")


def _find_start_folders(args, quoted) -> list[tuple[str, bool]]:
    i = 0
    while i < len(args) and (args[i] in _FIND_LEAD_FLAGS or args[i][:2] in _FIND_LEAD_ARGS):
        i += 2 if args[i] in _FIND_LEAD_ARGS else 1
    if i < len(args) and args[i] == "--":   # GNU find: `find -- DIR` (spec review 2, N1)
        i += 1
    out = []
    while i < len(args) and not args[i].startswith("-") and args[i] not in _FIND_EXPR_OPEN:
        out.append((args[i], quoted[i] if i < len(quoted) else False))
        i += 1
    return out


def _xargs_arg_files(args) -> list[tuple[str, bool]]:
    """The FILE of every ``-a FILE`` / ``--arg-file=FILE`` before the program.
    The option grammar is the wrapper table's, so the two never disagree."""
    from server.engine_rebuild.bash_parser.wrappers import WRAPPERS
    spec = WRAPPERS["xargs"]
    out: list[tuple[str, bool]] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--" or not a.startswith("-") or a == "-":
            break
        if a.startswith("--"):
            name, eq, val = a.partition("=")
            hits = [k for k in spec.long_flags | spec.long_args if k.startswith(name)]
            takes = len(hits) == 1 and hits[0] in spec.long_args
            if takes and not eq and i + 1 < len(args):
                val = args[i + 1]
            if len(hits) == 1 and hits[0] == "--arg-file" and val:
                out.append((val, False))
            i += 2 if takes and not eq else 1
            continue
        step = 1
        for k, c in enumerate(a[1:]):
            if c in spec.short_optional:
                break
            if c in spec.short_args:
                val = a[k + 2:]
                if not val and i + 1 < len(args):
                    val, step = args[i + 1], 2
                if c == "a" and val:
                    out.append((val, False))
                break
        i += step
    return out


def bash_hidden_read_targets(pairs) -> list[tuple[str, bool]]:
    """``(raw path, lead_quoted)`` for every find START folder under an exec
    action and every xargs argument file. *pairs* are
    ``collect_cmd_pairs(..., with_lead_quoted=True)`` triples, so a program
    under a wrapper (``nice find ...``) is its own pair and is seen too.
    The name is matched the way Git Bash and Windows find the program: any
    case, any folder, ``.exe`` or not (``/usr/bin/XARGS.exe`` IS xargs; round-2
    CQ R1), with the wrapper table's own ``base_name``."""
    from server.engine_rebuild.bash_parser.wrappers import base_name
    out: list[tuple[str, bool]] = []
    for pair in pairs:
        name, args = base_name(pair[0] or ""), tuple(pair[1])
        quoted = tuple(pair[2]) if len(pair) > 2 else ()
        if name == "find" and any(a in _FIND_EXEC for a in args):
            out.extend(_find_start_folders(args, quoted))
        elif name == "xargs":
            out.extend(_xargs_arg_files(args))
    return out


def _ps_param(tok: str, names) -> bool:
    low = tok[1:].partition(":")[0].lower()
    return bool(low) and any(n.startswith(low) for n in names)


def _ps_listing_paths(name: str, args) -> list[str]:
    """The folders or files a producer names, plus ``FOLDER/NAME`` for every
    name it searches for (``-Filter``, ``-Include``, gci's second word)."""
    out: list[str] = []
    names: list[str] = []
    valued = _PS_PRODUCERS[name]
    positional = 0
    i = 0
    while i < len(args):
        tok = args[i]
        if tok.startswith("-") and len(tok) > 1:
            attached = tok.partition(":")[2]
            if _ps_param(tok, _PS_PATH_PARAMS):
                val = attached or (args[i + 1] if i + 1 < len(args) else "")
                out.extend(p for p in val.split(",") if p)
                i += 1 if attached else 2
                continue
            if _ps_param(tok, valued):
                val = attached or (args[i + 1] if i + 1 < len(args) else "")
                if _ps_param(tok, _PS_NAME_PARAMS):
                    names.extend(n for n in val.split(",") if n)
                i += 1 if attached else 2
                continue
            i += 1                       # a switch (-Recurse, -File, -Force ...)
            continue
        if positional == 0:              # position 0 is -Path
            out.extend(p for p in tok.split(",") if p)
        elif positional == 1 and name in _PS_FILTER_SECOND:
            names.extend(n for n in tok.split(",") if n)
        positional += 1
        i += 1
    folders = out or ["."]
    return out + [f"{f.rstrip(chr(92) + '/')}/{n}" for f in folders for n in names]


def ps_listing_read_targets(command: str) -> list[str]:
    """Raw paths of every folder a PowerShell listing hands down a pipeline
    to a stage that may read the files."""
    from server.engine_rebuild.powershell_danger import _canon, _group, _lex
    try:
        tokens, _subs, _dyn = _lex(command)
    except Exception:  # the lexer never raises today; a failure reads no extra target
        return []
    out: list[str] = []
    for statement in _group(tokens):
        names = [_canon(stage[0]).lower() for stage in statement]
        for k, stage in enumerate(statement):
            if names[k] not in _PS_PRODUCERS:
                continue
            if any(n not in _PS_OBJECT_ONLY for n in names[k + 1:]):
                out.extend(_ps_listing_paths(names[k], stage[1:]))
    return out
