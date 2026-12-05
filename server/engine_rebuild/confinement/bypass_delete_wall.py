"""bypass_delete_wall.py -- the catastrophic wall's delete readers (truebypass, wall 3): `find` deleting on a
broad start, a dangerous command, an unread delete word (fix 3), a run-time program word with a broad target
(G1-G3), and for a delete it rules on, any target it cannot read plainly (H1-H4: read plainly or refuse)."""
from __future__ import annotations

import contextvars
import fnmatch
import functools
import logging
import os
import re
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Optional

from server.engine_rebuild.bash_command_classifier import (POSIX_SHELLS, _BURIED_DANGER, _PROGRAM_RUNNERS,
    _buried_danger, _next_slot, _normalize_command_name, _scan_start, is_dynamic_program)
from server.engine_rebuild.bash_parser.nodes import AssignmentNode, CommandNode
from server.engine_rebuild.bash_parser.parser import _code_strings
from server.engine_rebuild.bash_parser.walker import _walk, collect_cmd_pairs, command_runs, parse_bash_command
from server.engine_rebuild.bash_parser.wrappers import (_CHDIR_OPTS, TRANSPARENT_WRAPPERS, WRAPPERS,
    _NO_RUN_WORDS, _STRIP_WORDS, _long, _Scan)
from server.engine_rebuild.confinement import effects as _effects
from server.engine_rebuild.confinement.path_spelling import resolve_plain
from server.engine_rebuild.confinement.reach import is_under
from server.engine_rebuild.powershell_danger import (PS_DYNAMIC_CALL_SENTINEL, PS_OPAQUE_SENTINEL, _canon,
    _is_dynamic_head, ps_command_pairs)
from server.engine_rebuild.shell_danger import bash_flag_matcher, matches_danger

_log = logging.getLogger(__name__)
__all__ = ["UNREADABLE", "delete_not_ruled_out", "is_broad_root", "is_broad_target", "read_plainly",
           "runtime_word_delete", "working_dir"]

_PLAN_DELETE_WORDS = frozenset({"rm", "rmdir", "remove-item", "del", "rd", "format"})
_WORD_SPLIT = re.compile(r"[\s;|&()<>`'\"{}=,]+")
_RT_SPLIT = re.compile(r"[\s;|&()<>`'\"]+")
_FIND_RUN_ACTIONS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_CD_FLAGS = frozenset({"-L", "-P", "-e", "-@", "-n", "/d", "/D"})
_PS_RT_CALL = re.compile(r"(?:^|[\s;|{(])[&.]\s*[($\"'@]")
UNREADABLE = "a delete whose target it cannot read (write the folder as a plain path)"     # H1's words
READ_IN = "<the words it reads in at run time>"                                  # J2: never a plain path
FED_WORDS = "a delete fed the words xargs reads in at run time (use find ... -delete or -exec rm {} +)"  # K3
RT_UNREADABLE = "a command whose program is worked out at run time, with an argument it cannot read"   # J5
_PLAIN_PUNCT = frozenset("._-+@,=#~ /\\*?")
_PS_DASHES = "-" + "".join(map(chr, (0x2013, 0x2014, 0x2015)))      # PowerShell reads all four as a dash
_DRIVE_START = re.compile(r"^[A-Za-z]:(?=[/\\])")
_GLOB_CHARS = re.compile(r"[*?\[]")
_ALL_WILD = re.compile(r"^[*?.]*[*?][*?.]*$")
_PLACEHOLDER, _GLOB_SCAN_CAP = "hr-wildcard-part", 50000      # K1: the folder entries one glob word may list
_BRACE_LIST = re.compile(r"\{([^{}]*,[^{}]*)\}")
_MAX_BRACE_PARTS = 64
#: H2: every spelling (bash, PowerShell, cmd) of the home and drive variables, longest first, case-blind.
_VAR_FORMS = ("${{{}}}", "${}", "${{env:{}}}", "$env:{}", "%{}%")
_TARGET_VARS = tuple(sorted(
    [(f.format(n), "~") for f in _VAR_FORMS for n in ("HOME", "USERPROFILE", "HOMEPATH")]
    + [(f.format(n), "/") for f in _VAR_FORMS for n in ("HOMEDRIVE", "SYSTEMDRIVE")]
    + [(f.format("HOMEDRIVE") + f.format("HOMEPATH"), "~") for f in _VAR_FORMS], key=lambda pair: -len(pair[0])))
_NAME_CHAR = re.compile(r"[A-Za-z0-9_]")
#: J5: what lets a run-time line's word reach a path (`_reaching`); `/p:x` is a switch, not a rooted path.
_REACH = re.compile(r"[$`{~]|%\w+%|^[A-Za-z]:|(?:^|[/\\])\.\.(?:[/\\]|$)|(?:^|[/\\])[A-Za-z]\w*::")
_SLASH_SWITCH = re.compile(r"^/[A-Za-z][\w.-]*:")
#: J3: a line setting HOME, CDPATH, PWD or a table name changes what `~`, those and a relative folder mean (level 2);
#: K2: bash names are case-sensitive, so a case-blind spelling or an `unset` unknowns only the table's variables (1).
_SET_NAMES = r"(?:HOME|CDPATH|PWD|OLDPWD|USERPROFILE|HOMEDRIVE|HOMEPATH|SYSTEMDRIVE)"
_LINE_SETS, _LINE_SETS_ANY = (re.compile(
    rf"(?<![\w$]){_SET_NAMES}\}}?\s*:?\+?=(?!=)|(?:^|[;&|\n(){{}}!`]|\b(?:do|then|else|time))\s*for\s+{_SET_NAMES}"
    rf"(?!\w)|\bprintf\b[^;&|\n]*?\s-v\s*['\"]?{_SET_NAMES}(?!\w)|\b(?:export|declare|typeset|local|readonly|read"
    rf"{more}|mapfile|readarray|getopts|set-item|si|new-item|ni|set-variable|sv|new-variable|nv"
    rf"|setenvironmentvariable)\b[^;&|\n]*?(?<![\w$%{{])['\"]?(?:env:)?{_SET_NAMES}(?!\w)", flags)
    for more, flags in (("", 0), ("|unset", re.I)))
_LINE_SET: contextvars.ContextVar[int] = contextvars.ContextVar("bypass_line_sets_home", default=0)


def working_dir(effect_set: Any) -> Optional[str]:
    """The folder a shell call runs in (`cwd` effect)."""
    return next((str(e.path) for e in getattr(effect_set, "effects", ()) or () if getattr(e, "source", "") == "cwd"),
                None)


@functools.lru_cache(maxsize=1)
def _delete_words() -> frozenset:
    from server.engine_rebuild.nested_interpreter import CMD_DANGEROUS_PATTERNS
    return _PLAN_DELETE_WORDS | {c.lower() for p in CMD_DANGEROUS_PATTERNS for c in p.commands}


def _is_delete_word(word: str) -> bool:
    base = _normalize_command_name(word or "")
    return bool(base) and (base in _delete_words() or base.startswith("mkfs") or _canon(base).lower() == "remove-item")


def _unread_delete(cmd: str, names: Optional[list]) -> bool:
    """True when *cmd* holds a delete word the parser did not read in *names*."""
    raw, seen = (Counter(n for n in (_normalize_command_name(w or "") for w in ws) if n and _is_delete_word(n))
                 for ws in (_WORD_SPLIT.split(cmd or ""), names or ()))
    return any(n > seen[w] for w, n in raw.items())


def is_broad_root(raw_path: str, resolved: Path, res_norm: str, *, strict: bool = False) -> bool:
    """A drive root, the home folder (not when *strict*: J1), or a folder above it."""
    if raw_path.strip() in ("/", "\\") or (raw_path.strip() == "~" and not strict) or resolved == Path(
            resolved.anchor):
        return True
    try:
        home_norm = os.path.normcase(str(Path.home().resolve()))
        return res_norm != home_norm and is_under(home_norm, res_norm) if strict else (
            res_norm == home_norm or is_under(home_norm, res_norm))
    except Exception:
        return False


def is_broad_target(raw: str, root: Optional[str], *, posix_shell: bool = True) -> bool:
    """The one target judge: a root, home or an ancestor (F6, F7, G2) -- or unreadable (H1); an error is broad."""
    try:
        readings = read_plainly(raw, root, "bash" if posix_shell else "powershell")
        return readings is None or any(_part_is_broad(p, root, posix_shell=posix_shell) for p in readings)
    except Exception:
        _log.warning("broad-target read errored; failing closed", exc_info=True)
        return True


def read_plainly(word: str, cwd: Optional[str], shell: str = "bash") -> Optional[tuple[str, ...]]:
    """H1 (the allow-list): the plain readings of one target word (braces and a table variable expanded, a `$`
    one read unset too), or None: a non-path character, another variable, `//`, `~user`, `=~`, no known folder."""
    posix, text = shell != "powershell", word or ""
    if text == ";":                               # find's terminator: a literal name (J2: `{}` is not)
        return (text,) if cwd is not None else None
    parts = (_brace_parts(text) if "{" in text and "," in text else [text]) if posix else text.split(",")
    if parts is None:
        return None
    out: list[str] = []
    for part in filter(None, parts):
        if not posix and part[0] in _PS_DASHES:            # H4: `-Name:value` -> the value
            name, sep, part = part[1:].partition(":")
            if not sep:                             # J5: a switch (`--version` too) names no target
                continue
            if not name.isalnum():
                return None
            if part.lower() in ("$true", "$false", "$null"):
                continue
        if part[:2] in ("//", "\\\\") or (not posix and part[:1] == "@"):
            return None
        hit = _var_match(part)
        readings = [part] if hit is None else [hit[1]] + (
            [hit[2]] if hit[2] and hit[0][:1] == "$" and hit[0] not in ("$HOME", "${HOME}") else [])
        for r in filter(None, readings):
            drive = _DRIVE_START.match(r) is not None
            body, rooted = (r[2:] if drive else r), drive or r[:1] in ("~", "/", "\\")
            if (_LINE_SET.get() and hit is not None) or (_LINE_SET.get() > 1 and r[:1] == "~"):   # J3, K2
                return None
            if (r[:1] == "~" and r[1:2] not in ("", "/", "\\")) or "=~" in r or not all(
                    _plain_char(c) for c in body) or (not rooted and cwd is None):
                return None
        out.extend(r for r in readings if r)
    return tuple(out)


def _plain_char(c: str) -> bool:
    """A path character from the set, or a letter or digit that is its own NFKC form."""
    return c in _PLAIN_PUNCT or (c.isalnum() and (c.isascii() or unicodedata.normalize("NFKC", c) == c))


def _brace_parts(text: str) -> Optional[list]:
    """Words a brace list expands to (`{~,/}` -> `~`, `/`), or None past cap."""
    out, todo = [], [text]
    while todo:
        t = todo.pop()
        m = _BRACE_LIST.search(t)
        if m is None:
            out.append(t)
        else:
            todo.extend(t[:m.start()] + part + t[m.end():] for part in m.group(1).split(","))
        if len(out) + len(todo) > _MAX_BRACE_PARTS:
            return None
    return out


def _var_match(text: str) -> Optional[tuple[str, str, str]]:
    """A leading H2 variable as (spelling, expanded, rest), with a name boundary (`$HOME` is not `$HOMEDRIVE`)."""
    for var, to in _TARGET_VARS:
        spelled, rest = text[:len(var)], text[len(var):]
        if spelled.lower() == var.lower() and not (var[-1] not in "}%" and _NAME_CHAR.match(rest[:1])):
            if to == "/":                          # J4: the system drive's root, never the project's drive
                return spelled, (Path.home().anchor.replace("\\", "/") or "/") + rest.lstrip("/\\"), rest
            return spelled, to + rest, rest
    return None


def _part_is_broad(text: str, root: Optional[str], *, posix_shell: bool = True, left: Any = None) -> bool:
    """One plain reading: wildcard levels and the folder before the first wildcard segment -- broad when it is
    a root or above home (J1), or home under an all-wildcard or `..` segment (F6, F7)."""
    segs, left = re.split(r"[/\\]", text), iter(range(_GLOB_SCAN_CAP)) if left is None else left
    wild = [i for i, s in enumerate(segs) if _GLOB_CHARS.search(s)]
    if not wild:
        return _resolves_broad(text, root, plain=False, posix_shell=posix_shell)
    first = wild[0]
    folder = "/".join(segs[:first]) + "/" if first > 0 else "."
    if _resolves_broad(folder, root, plain=False, posix_shell=posix_shell,
                       strict=not (_ALL_WILD.match(segs[first]) or ".." in segs[first + 1:])):
        return True
    held = "/".join(_PLACEHOLDER if i in wild else s for i, s in enumerate(segs))
    if _resolves_broad(held, root, plain=True, posix_shell=posix_shell):
        return True
    pat, path = segs[first].lower().replace("[^", "[!"), Path(os.path.expanduser(
        _effects._translate_posix_drive(folder) if posix_shell else folder))
    try:    # K1: the matches (case-blind: a superset) that are links, or folders with more segments after them
        with os.scandir(Path(root) / path if not path.is_absolute() and root else path) as entries:
            found = [e.name for e, _n in zip(entries, left) if fnmatch.fnmatchcase(e.name.lower(), pat) and (
                e.is_symlink() or e.is_junction() or (any(segs[first + 1:]) and e.is_dir()))]
    except (FileNotFoundError, NotADirectoryError):
        return False
    return next(left, None) is None or any(_part_is_broad(       # past the scan cap: broad (fail closed)
        "/".join([*segs[:first], m, *segs[first + 1:]]), root, posix_shell=posix_shell, left=left) for m in found)


def _resolves_broad(text: str, root: Optional[str], plain: bool, posix_shell: bool = True,
                    strict: bool = False) -> bool:
    """Resolve *text* against *root* (translating Bash drives first, G2)."""
    text = _effects._translate_posix_drive(text) if posix_shell else text
    path = Path(os.path.expanduser(text))
    path = Path(root) / path if not path.is_absolute() and root else path
    resolved = resolve_plain(Path(os.path.normpath(str(path))) if plain else path)
    return (os.path.lexists(path) and not os.path.exists(path)) or is_broad_root(   # K1: a dangling link: broad
        text, resolved, os.path.normcase(str(resolved)), strict=strict)


def _step_folder(verb: str, args: list[str], cwd: Optional[str], *, posix_shell: bool = True) -> Optional[str]:
    """G3, H3: the folder after a folder change (bare `cd`: home); None is unknown (a pop, `cd -`, unreadable)."""
    low, dest = verb.lower(), None
    if low not in _effects._FOLDER_CHANGE_VERBS or low in ("popd", "pop-location"):
        return cwd if low not in _effects._FOLDER_CHANGE_VERBS else None
    if posix_shell:
        i = next((k for k, a in enumerate(args) if a not in _CD_FLAGS), len(args))
        i += 1 if i < len(args) and args[i] == "--" else 0
        dest = args[i] if i < len(args) else None
        if dest and os.environ.get("CDPATH") and dest[:1] not in "/\\.~$" and not _DRIVE_START.match(dest):
            return None                     # J3: a CDPATH the host set can send a relative cd anywhere
    else:
        for i, a in enumerate(args):
            name, sep, val = a.partition(":")
            if name.lower() in ("-path", "-literalpath") or a[:1] not in _PS_DASHES:   # H4: `-Path:value` too
                dest = a if a[:1] not in _PS_DASHES else val if sep else (args[i + 1] if i + 1 < len(args) else "")
                break
    return _folder_of("~" if dest is None and low in ("cd", "set-location", "sl") else dest, cwd, posix_shell)


def _folder_of(dest: Optional[str], cwd: Optional[str], posix_shell: bool) -> Optional[str]:
    """The folder *dest* names from *cwd*, or None (unknown) when not one plain folder or on an error (H3)."""
    try:
        readings = read_plainly(dest or "", cwd, "bash" if posix_shell else "powershell")
        if not readings or dest[:1] in "+-" or "{" in dest or _GLOB_CHARS.search(readings[0]):
            return None
        path = Path(os.path.expanduser(_effects._translate_posix_drive(readings[0]) if posix_shell else readings[0]))
        return str(resolve_plain(path if path.is_absolute() or cwd is None else Path(cwd) / path))
    except Exception:
        return None


def _chdir_word(base: str, words: list[str]) -> Optional[tuple[int, Optional[str]]]:
    """H3: `env -C DIR`, `--chdir[=]DIR`, `sudo -D DIR` as (program index, folder word or None if unread)."""
    chdir, spec = _CHDIR_OPTS.get(base), WRAPPERS.get(base)
    try:
        scan = _Scan(base, spec, words) if chdir and spec is not None else None
        if scan is None or not any(o in chdir for o in scan.opts):
            return None
        end, i, dest = (len(words) if scan.program is None else scan.program), 0, ""
        while i < end and words[i] != "--":
            w, step = words[i], 1
            if w.startswith("--"):
                name, takes = _long(w, spec)
                step = 2 if takes and "=" not in w else 1
                dest = (w.partition("=")[2] if "=" in w else words[i + 1]) if name == chdir[1] else dest
            elif w.startswith("-") and len(w) > 1:
                k = next((k for k, c in enumerate(w[1:], 1) if c in spec.short_args), 0)
                step = 2 if k and k == len(w) - 1 else 1
                dest = (w[k + 1:] or words[i + 1]) if k and w[k] == chdir[0] else dest
            i += step
        return end, dest
    except Exception:
        return 0, None


def _find_starts(words: list[str], fed: bool = False) -> list[str]:
    """The start folders of a `find` that deletes (`-delete`, `-exec rm ...`, or *fed* words that may be
    `-delete`), else []; J2: `-files0-from` reads them in, so they are unreadable."""
    i = 0
    while i < len(words) and (words[i] in ("-H", "-L", "-P") or words[i].startswith("-O") or words[i] == "-D"):
        i += 2 if words[i] == "-D" else 1
    j = next((k for k in range(i, len(words)) if words[k].startswith(("-", "(", "!", "\\("))), len(words))
    rest = words[j:]
    deletes = fed or "-delete" in rest or any(
        w in _FIND_RUN_ACTIONS and k + 1 < len(rest) and _is_delete_word(rest[k + 1]) for k, w in enumerate(rest))
    if deletes and any(w.startswith("-files0-from") for w in rest):
        return [READ_IN]
    return (words[i:j] or ["."]) if deletes else []


def _xargs_feed(words: list[str]) -> Optional[tuple[tuple[str, ...], Optional[str]]]:
    """J2: (the words xargs runs, its replace word -- None when it appends what it reads in), or None when it
    runs no program; options it cannot read count as appending (fail closed)."""
    spec, i, rep = WRAPPERS["xargs"], 0, None
    try:
        scan = _Scan("xargs", spec, words)
        end = len(words) if scan.program is None else scan.program
        while i < end and words[i] != "--":
            w, step = words[i], 1
            if w.startswith("--"):
                name, takes = _long(w, spec)
                rep, step = (w.partition("=")[2] or "{}") if name == "--replace" else rep, 1 + (takes and "=" not in w)
            elif w.startswith("-") and len(w) > 1:
                k = next((k for k, c in enumerate(w[1:], 1) if c in spec.short_args + spec.short_optional), 0)
                rep = (w[k + 1:] or (words[i + 1] if w[k] == "I" else "{}")) if k and w[k] in "Ii" else rep
                step = 2 if k and w[k] in spec.short_args and k == len(w) - 1 else 1
            i += step
    except Exception:
        return tuple(words), None
    return None if scan.program is None else (tuple(words[scan.program:]), rep)


def _in_exec(run: tuple, found: tuple) -> bool:
    """J2: *run* is a program find's own `-exec` / `-ok` runs (a slice of the find words after the action)."""
    return any(found[k] in _FIND_RUN_ACTIONS and found[k + 1:k + 1 + len(run)] == run for k in range(len(found)))


def _delete_targets(words: list[str], posix_shell: bool) -> list[str]:
    """H1: the target words of a literal delete -- every word but its switches (H4: `-Path:value` is one)."""
    out, opts = [], True
    for w in words:
        if opts and w == "--" and posix_shell:
            opts = False
        elif not (opts and len(w) > 1 and w[0] in ("-" if posix_shell else _PS_DASHES)) or (
                not posix_shell and ":" in w):
            out.append(w)
    return out


def _literal_hit(pairs: Any, root: Optional[str], *, not_cleared: bool, posix_shell: bool = True) -> Optional[str]:
    """A broad or unreadable `find` start (fix 3) or ruled-on delete target (H1), in its folder (G3, H3)."""
    cwd, scope, fed, found = root, None, None, ()
    for name, args in pairs:
        base, words = _normalize_command_name(str(name or "")), [str(a) for a in args]
        run = (str(name), *words)
        tail = lambda seq: len(run) <= len(seq) and seq[len(seq) - len(run):] == run   # noqa: E731
        here = scope[1] if scope and tail(scope[0]) else cwd
        if base in _effects._FOLDER_CHANGE_VERBS:
            cwd = _step_folder(base, words, cwd, posix_shell=posix_shell)
            continue
        hop = _chdir_word(base, words) if posix_shell else None
        if hop is not None:
            scope = (tuple(words[hop[0]:]), _folder_of(hop[1], here, True))
        feed = fed is not None and tail(fed[0])                  # J2: xargs runs it with words it reads in
        rep = fed[1] if feed else None
        if base == "xargs" and posix_shell:
            fed = _xargs_feed(words)
        deleting = base == "find" or (not_cleared and _is_delete_word(base))
        if feed and deleting and posix_shell and rep is None:
            return FED_WORDS
        targets = _find_starts(words, fed=feed and any(rep in w for w in words)) if base == "find" and posix_shell \
            else (_delete_targets(words, posix_shell) if not_cleared and _is_delete_word(base) else [])
        targets = [READ_IN if rep is not None and rep in t else t for t in targets
                   if t != "{}" or feed or not _in_exec(run, found)]       # `{}` is literal only under -exec
        found = tuple(words) if base == "find" else found
        hit = _first_broad(((t, here) for t in targets), posix_shell=posix_shell)
        if hit is not None:
            return FED_WORDS if feed and hit.endswith(READ_IN) else hit     # K3: the remedy for a pipe
    return None


def _first_broad(targets: Iterable[tuple[str, Optional[str]]], *, posix_shell: bool,
                 words: str = UNREADABLE) -> Optional[str]:
    """The first target the one judge calls broad (each asked once), with *words* when it is unreadable (H1)."""
    seen: set[tuple[str, Optional[str]]] = set()
    for w, cwd in targets:
        if (w, cwd) not in seen and not seen.add((w, cwd)) and is_broad_target(w, cwd, posix_shell=posix_shell):
            try:
                return w if read_plainly(w, cwd, "bash" if posix_shell else "powershell") else f"{words}: {w}"
            except Exception:
                return w
    return None


def _rt_words(cmd: str) -> str:
    """J5: a run-time line with no delete word is never called a delete."""
    return UNREADABLE if any(w == "-delete" or _is_delete_word(w) for w in _WORD_SPLIT.split(cmd)) else RT_UNREADABLE


def _reaching(word: str, cwd: Optional[str], posix: bool) -> list[str]:
    """J5: the pieces of a run-time line's word (the word, what follows each `=`, an option's value after its
    first `:`) that can reach a path -- an expansion, `~`, a rooted start, a `//` / `\\\\` prefix, a provider
    `::`, a `..` segment, a glob over a broad folder, a link (K1). A literal relative name reaches none."""
    if cwd is None:
        return [word]
    pieces = [word] + [word[m.end():] for m in re.finditer("=", word)]
    if word[:1] in _PS_DASHES or _SLASH_SWITCH.match(word):
        pieces.append(re.split("[:=]", word, maxsplit=1)[-1])
        if not posix and word[1:].partition(":")[0].isalnum():     # H4: PowerShell `-Name:value` IS its value
            pieces[0] = pieces[-1]
    return [p for p in pieces if p and (posix or p.lower() not in ("$true", "$false", "$null")) and (
        _REACH.search(p) or (p[:1] in "/\\" and not _SLASH_SWITCH.match(p)) or (not posix and p[:1] == "@") or (
            _glob_reaches(p, cwd, posix)))]


def _glob_reaches(text: str, cwd: str, posix: bool) -> bool:
    try:            # K1: a piece one of whose segments is a link on disk is judged through the link
        segs, q = [s for s in re.split(r"[/\\]", text) if s], cwd
        linked = any(os.path.islink(q := os.path.join(q, s)) or os.path.isjunction(q) for s in segs)
        return bool(_GLOB_CHARS.search(text) or linked) and _part_is_broad(text, cwd, posix_shell=posix)
    except Exception:
        return True


def _programs(sargs: list[str], runs: Any) -> set[int]:
    """Positions in `[word, *sargs]` that are program words, never targets (H1)."""
    out = {0}
    for r in runs:
        i, prog = (r.arg_idx[0] - 1 if r.arg_idx else len(sargs) - 1), str(r.program)
        out |= {i + 1} if 0 <= i < len(sargs) and sargs[i] == prog else {k + 1 for k, a in enumerate(sargs)
                                                                         if a == prog}
    return out


def _slot_rt(base: str, pargs: tuple[str, ...]) -> list[int]:
    """Positions in *pargs* of run-time program words in a program slot."""
    start = _scan_start(base, pargs)
    if start is None:
        return []
    closes, out, open_slot, after_opt = base not in _PROGRAM_RUNNERS, [], True, False
    for k in range(start, len(pargs)):
        slot, a = open_slot, pargs[k]
        if closes:
            open_slot, after_opt = _next_slot(a, open_slot, after_opt)
        if slot and not a.startswith("-") and is_dynamic_program(a):
            out.append(k)
    return out


def _unparsed_has_rt(cmd: str) -> bool:
    """Fail closed when `parse_bash_command` failed on a line with a run-time program."""
    for seg in re.split(r"[;&|\n]+", cmd):
        words = [w for w in _RT_SPLIT.split(seg) if w]
        while words and (words[0] in _STRIP_WORDS or ("=" in words[0] and words[0].partition("=")[0].isidentifier())):
            words.pop(0)
        if not words or words[0] in _NO_RUN_WORDS:
            continue
        base = _normalize_command_name(words[0])
        if is_dynamic_program(words[0]) or _slot_rt(base, tuple(words[1:])):
            return True
        if (base in WRAPPERS or base in TRANSPARENT_WRAPPERS) and any(
                not w.startswith("-") and is_dynamic_program(w) for w in words[1:]):
            return True
    return False


def _bash_rt_delete(cmd: str, root: Optional[str], depth: int = 0) -> Optional[str]:
    ast = parse_bash_command(cmd)
    if ast.parse_failed:
        return cmd if _unparsed_has_rt(cmd) else None
    cwd, has_rt = root, False
    targets: list[tuple[str, Optional[str]]] = []
    for node in _walk(ast.root):
        if isinstance(node, AssignmentNode):
            targets.extend((p, cwd) for p in _reaching(str(node.value), cwd, True))
            continue
        if not isinstance(node, CommandNode) or not node.command:
            continue
        single = CommandNode(command=node.command, args=node.args, arg_lead_quoted=node.arg_lead_quoted)
        cmd_rt = is_dynamic_program(node.command)
        for word, args, _q, unwrapped in command_runs(single):
            base, sargs = _normalize_command_name(word), [str(a) for a in args]
            runs = ([(str(word), range(len(sargs)))] if unwrapped.keep_self else []) + [
                (str(r.program), r.arg_idx) for r in unwrapped.runs]
            slots = [(p, idx, _slot_rt(_normalize_command_name(p), tuple(sargs[i] for i in idx)))
                     for p, idx in runs]
            progs = _programs(sargs, unwrapped.runs) | {   # a runner's first run-time slot word
                idx[ks[0]] + 1 for p, idx, ks in slots if ks and not is_dynamic_program(p)}
            folders = [cwd] * (len(sargs) + 1)
            for p, idx, _ks in slots:     # text run as code is judged as its nested commands; H3: `env -C DIR`
                code = {t for _k, t in _code_strings(_normalize_command_name(p), tuple(sargs[i] for i in idx))}
                progs |= {i + 1 for i in idx if sargs[i] in code or (code and _normalize_command_name(p) == "eval")}
                hop = _chdir_word(_normalize_command_name(p), [sargs[i] for i in idx])
                if hop is not None:
                    moved = _folder_of(hop[1], folders[idx[0]] if idx else cwd, True)
                    for i in list(idx)[hop[0]:]:
                        folders[i + 1] = moved
            progs |= {i + 1 for i, a in enumerate(sargs) if a == "{}"} if base == "find" else set()   # J2: -exec
            targets.extend((p, folders[i]) for i, w in enumerate((str(word), *sargs)) if i not in progs
                           for p in _reaching(w, folders[i], True))
            if base in _effects._FOLDER_CHANGE_VERBS:
                cwd = _step_folder(base, sargs, cwd, posix_shell=True)
                continue
            cmd_rt = cmd_rt or any(ks or is_dynamic_program(p) for p, _i, ks in slots)
            if base == "xargs" and any(ks or is_dynamic_program(p) for p, _i, ks in slots):
                targets.append((READ_IN, cwd))      # J2: a run-time program handed words xargs reads in
            if depth < 3 and (base in POSIX_SHELLS or _scan_start(base, tuple(sargs)) is not None):
                for hit in (_bash_rt_delete(a, cwd, depth + 1) for a in sargs if any(c.isspace() for c in a)):
                    if hit is not None:
                        return hit
        has_rt = has_rt or cmd_rt
        if cmd_rt and cwd != root:
            targets.append((".", cwd))
    return _first_broad(targets, posix_shell=True, words=_rt_words(cmd)) if has_rt else None


def runtime_word_delete(tname: str, cmd: str, root: Optional[str]) -> Optional[str]:
    """G1: a line with a run-time program word AND a broad (or, H1, unreadable) target anywhere, flags ignored."""
    if tname != "powershell":
        return _bash_rt_delete(cmd, root)
    cwd, has_rt = root, _PS_RT_CALL.search(cmd) is not None
    targets: list[tuple[str, Optional[str]]] = []
    for name, args in ps_command_pairs(cmd):
        sname, sargs = str(name), [str(a) for a in args]
        if sname == PS_DYNAMIC_CALL_SENTINEL:
            has_rt = True
            continue
        targets.extend((p, cwd) for w in sargs[1 if sname in (".", "&") else 0:]       # never the program
                       for p in _reaching(w, cwd, False))
        if sname.lower() in _effects._FOLDER_CHANGE_VERBS:
            cwd = _step_folder(sname, sargs, cwd, posix_shell=False)
        elif (sname == "." and sargs and ("$" in sargs[0] or _GLOB_CHARS.search(sargs[0]))) or _is_dynamic_head(
                sname, tuple(args)):
            has_rt = True
        if has_rt and cwd != root:
            targets.append((".", cwd))
    return _first_broad(targets, posix_shell=False, words=_rt_words(cmd)) if has_rt else None


def delete_not_ruled_out(decision: Any, effect_set: Any, call: tuple) -> Optional[str]:
    """Fix 3 + G1-G3 + H1-H4, from the parsers and decision fields, never reason text."""
    tname, cmd = call[0].lower(), (call[1].get("command") if isinstance(call[1], dict) else None)
    if tname not in ("bash", "powershell") or not isinstance(cmd, str) or not cmd.strip():
        return None
    blind = _LINE_SETS_ANY.search(cmd) is not None        # J3, K2: 2 = `~`, the table and the folder unknown
    token = _LINE_SET.set(level := 2 if (blind if tname == "powershell" else _LINE_SETS.search(cmd)) else int(blind))
    try:
        return _not_ruled_out(tname, cmd, decision, None if level > 1 else working_dir(effect_set))
    finally:
        _LINE_SET.reset(token)


def _not_ruled_out(tname: str, cmd: str, decision: Any, root: Optional[str]) -> Optional[str]:
    not_cleared = getattr(decision, "never_auto", False) or (
        getattr(getattr(decision, "tier", None), "name", "") == "BLOCK")
    if not_cleared:
        try:
            hit = runtime_word_delete(tname, cmd, root)
        except Exception:
            _log.warning("run-time delete reader errored; failing closed", exc_info=True)
            hit = "path_check_error"
        if hit is not None:
            return hit
    names: Optional[list] = None
    if tname == "bash":
        from server.engine_rebuild.permission_engine import DANGEROUS_PATTERNS
        ast = parse_bash_command(cmd)
        if not ast.parse_failed:
            pairs = collect_cmd_pairs(ast.root)
            hit = _literal_hit(pairs, root, not_cleared=not_cleared)
            if hit is not None:
                return hit
            buried = _buried_danger(pairs, DANGEROUS_PATTERNS)
            if buried == _BURIED_DANGER or matches_danger(pairs, DANGEROUS_PATTERNS, bash_flag_matcher):
                return cmd
            if not buried:
                names = [str(n) for n, _a in pairs if n]
    else:
        ps_pairs = ps_command_pairs(cmd)
        if not_cleared and (hit := _literal_hit(ps_pairs, root, not_cleared=True,
                                                posix_shell=False)) is not None:
            return hit
        verbs = [str(v) for v, _a in ps_pairs]
        if PS_OPAQUE_SENTINEL not in verbs:
            names = verbs
    if not names:
        names, not_cleared = None, True
    if not_cleared and _unread_delete(cmd, names):
        return cmd
    moves = _effects._FOLDER_CHANGE_VERBS - {"popd", "pop-location"}
    unread_move = names is None and tname == "bash" and any(w.lower() in moves for w in _WORD_SPLIT.split(cmd))
    return cmd if unread_move else None
