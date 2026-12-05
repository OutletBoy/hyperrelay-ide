"""recursive_reads -- the folders a recursive read opens every file under
(game plan 2 job 10, homekeysearch).

THE RULE IS BY EFFECT, NOT BY PROGRAM NAME. A program that walks a folder tree
and opens the files in it reads everything under its ROOT, so the root is
judged the way a direct read of a file is (``zone_verdict``; the gate applies
it in ``gate._floor_cluster`` step 2 and ``gate._zone_card``):

* a root that IS or is INSIDE a secret zone (``secret_paths.is_secret_path``)
  -> "block": the same floor as ``cat ~/.ssh/id_rsa``;
* a root that CONTAINS the home folder (``secret_paths.contains_secret_zone``:
  home, a folder above it, a sibling profile, a POSIX home base) -> "card", a
  card no mode auto-approves -- unless the program provably skips EVERY name
  the secret denylist knows (``_skips_every_secret``). Key folders are not the
  only secrets under home: ``~/Downloads/aws.pem`` and ``~/.git-credentials``
  are read by a search that skips ``.ssh``, so they must be skipped too;
* a root that could not be placed (``$HOME``, ``tar -T list``, a resolution
  failure, a network path ``//host/share``, a relative or default root in a
  command that changes folder first -- ``cd ~ && rg x``) -> "card" (fail
  closed);
* any other root (the workspace, a project folder under home) -> nothing.

THE READER LIST IS CLOSED, and this is its reason: these are the programs that
walk a folder tree and open the files in it --
  search        grep / egrep / fgrep with a recursive switch, rgrep, rg and ag
                (always recursive), findstr /s;
  content-find  find whose results reach a reader (-exec / -execdir / -ok /
                -okdir, or an xargs / parallel in the same command);
  archive, copy tar c / r / u, zip -r, cp -r / -R / -a, rsync -r / -a;
  PowerShell    Get-ChildItem (gci, ls, dir) -Recurse / -Depth piped to any
                stage that is not object-only, or inside brackets (``gc (gci ~
                -r)``: its output is handed on unseen), Copy-Item (cp, copy,
                cpi) -Recurse. A bracketed value IN a listing's own words
                (``gci (Resolve-Path ~) -r``) is a root known only when it runs.
A program NOT on the list is judged exactly as before this module (verb funnel,
classifier, the card it already gets): 7z, robocopy, xcopy, scp, an
interpreter's own walk. Listing names only (``ls -R``, ``tree``, ``du``, a
``find`` with no reader, ``rg --files``) opens no file and is not a read.

Wrappers (``nice``, ``env``, ``timeout``, ``bash -c`` ...) need nothing here:
the pairs come from ``bash_parser.walker.collect_cmd_pairs``, whose
``wrappers.unwrap`` already emits the wrapped program as its own pair.

Words in, raw roots out; ``effects._canon`` (imported lazily -- effects
imports this module lazily too) turns them into canonical paths. The only
outside reads are the environment (the home folder; rg's
``RIPGREP_CONFIG_PATH``). No disk walk:
a link INSIDE the searched folder that points into a key folder is a known gap
(the guide says so; ``tests/test_homekeysearch.py`` keeps it visible).
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from pathlib import Path

import server.engine_rebuild.confinement.secret_paths as _sp
from server.engine_rebuild.confinement.recursive_read_parsers import (
    _PARSERS,
    _PS_CMDLET_ALIASES,
    _Ctx,
    _Skips,
)

__all__ = ["RecursiveRead", "bash_recursive_reads", "ps_recursive_reads", "zone_verdict"]


@dataclass(frozen=True)
class RecursiveRead:
    path: str                    # canonical root; "" = could not be placed
    program: str
    skips_secrets: bool = False  # the program provably skips every secret name


def _from_pairs(pairs, ctx: _Ctx) -> list:
    from server.engine_rebuild.bash_parser.wrappers import base_name
    names = [base_name(p[0] or "") for p in pairs]
    ctx.readers = any(n in ("xargs", "parallel") for n in names)
    found = []
    for name, pair in zip(names, pairs):
        fn = _PARSERS.get(name)
        if fn is None or (ctx.powershell and name in _PS_CMDLET_ALIASES):
            continue
        quoted = tuple(pair[2]) if len(pair) > 2 else ()
        try:
            res = fn(name, tuple(pair[1]), quoted, ctx)
        except Exception:
            res = ([(None, False)], _Skips())              # unreadable: fail closed
        if res:
            found += [(raw, q, name, res[1]) for raw, q in res[0]]
    return found


# --- PowerShell listing and copy ---------------------------------------------

_PS_GCI = frozenset({"get-childitem", "gci", "ls", "dir"})
_PS_COPY = frozenset({"copy-item", "copy", "cpi", "cp"})
_PS_COPY_VALUED = ("destination", "filter", "include", "exclude", "credential",
                   "tosession", "fromsession")


def _ps_recurses(args) -> bool:
    for tok in args:
        if not (tok.startswith("-") and len(tok) > 1):
            continue
        name, _c, val = tok[1:].partition(":")
        low = name.lower()
        if low and ("recurse".startswith(low) or (len(low) >= 2 and "depth".startswith(low))):
            if val.strip().lower() not in ("$false", "0"):
                return True
    return False


def _ps_copy_sources(args) -> list[str]:
    from server.engine_rebuild.confinement.hidden_reads import _ps_param
    out, positional, i = [], 0, 0
    while i < len(args):
        tok = args[i]
        if tok.startswith("-") and len(tok) > 1:
            attached = tok.partition(":")[2]
            if _ps_param(tok, ("path", "literalpath")):
                val = attached or (args[i + 1] if i + 1 < len(args) else "")
                out += [p for p in val.split(",") if p]
                i += 1 if attached else 2
            elif _ps_param(tok, _PS_COPY_VALUED):
                i += 1 if attached else 2
            else:
                i += 1
            continue
        if positional == 0:
            out += [p for p in tok.split(",") if p]
        positional += 1
        i += 1
    return out


def _has_run(seq, run) -> bool:
    return bool(run) and any(seq[i:i + len(run)] == run
                             for i in range(len(seq) - len(run) + 1))


def _ps_stage_roots(names, k, stage, in_brackets: bool, runs) -> list:
    """The roots one recursive listing or copy stage reads, or [] when it reads
    none. A listing inside brackets hands its output on unseen, so it counts
    whatever follows it; a bracketed value among the stage's own words (one of
    *runs*) is a root known only when it runs."""
    from server.engine_rebuild.confinement.hidden_reads import (
        _PS_OBJECT_ONLY,
        _ps_listing_paths,
    )
    args = list(stage[1:])
    if not _ps_recurses(args):
        return []
    if names[k] in _PS_GCI and (in_brackets or any(n not in _PS_OBJECT_ONLY
                                                   for n in names[k + 1:])):
        raws = _ps_listing_paths(names[k], args) or ["."]   # no path: the current folder
    elif names[k] in _PS_COPY:
        raws = _ps_copy_sources(args)
    else:
        return []
    found = [(r, False, names[k], _Skips()) for r in raws]
    if any(_has_run(args, run) for run in runs):
        found.append((None, False, names[k], _Skips()))
    return found


def _from_ps_statements(command: str) -> list:
    from server.engine_rebuild.powershell_danger import _canon, _group, _lex
    try:
        tokens, subs, _dyn = _lex(command)
        bodies = [(_group(tokens), False)] + [(_group(_lex(b)[0]), True) for b in subs]
    except Exception:                     # unreadable: fail closed
        return [(None, False, "a PowerShell listing", _Skips())]
    # _lex flows every bracketed body's words into the enclosing stage too; the
    # words of each body's first stage are how a bracketed value is seen there.
    runs = [list(groups[0][0]) for groups, _b in bodies[1:] if groups and groups[0]]
    found = []
    for statements, in_brackets in bodies:
        for statement in statements:
            names = [_canon(stage[0]).lower() for stage in statement]
            for k, stage in enumerate(statement):
                found += _ps_stage_roots(names, k, stage, in_brackets, runs)
    return found


# --- resolution and the verdict -------------------------------------------------

def _wild_parent(raw: str) -> str:
    """A wildcard root reads under the folder before its first wildcard."""
    m = re.search(r"[*?\[]", raw)
    if not m:
        return raw
    head = raw[:m.start()]
    cut = max(head.rfind("/"), head.rfind("\\"))
    return head[:cut + 1] if cut >= 0 else "."


def _matches(name: str, globs) -> bool:
    return any(fnmatch.fnmatchcase(name.lower(), g.lower()) if ic
               else fnmatch.fnmatchcase(name, g) for g, ic in globs)


def _skips_every_secret(skips: _Skips) -> bool:
    if skips.undo:                         # an include can re-read a skipped name
        return False
    dirs, files = _sp.secret_zone_names()
    return (all((skips.hidden and d.startswith(".")) or _matches(d, skips.dirs) for d in dirs)
            and all((skips.hidden and f.startswith(".")) or _matches(f, skips.files)
                    for f in files))


#: Two leading slashes of either kind: a network path (``//host/share``,
#: ``\\host\c$``) or a device path -- never placeable against the home folder.
_NETWORK = re.compile(r"^[\\/]{2}")


def _cwd_relative(raw: str, quoted: bool) -> bool:
    """True when *raw* names a place relative to the shell's current folder:
    not rooted (a leading slash of either kind, a drive letter and slash) and
    not an unquoted ``~``."""
    if raw.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[\\/]", raw):
        return False
    return not (raw.startswith("~") and not quoted)


def _unplaceable(program: str, notes: list, why: str) -> RecursiveRead:
    notes.append(f"{program} reads every file under {why} -- asking instead of "
                 "auto-running")
    return RecursiveRead("", program)


def _resolve(found, working_dir: str, notes: list, posix_shell: bool,
             folder_changed: bool = False):
    from server.engine_rebuild.confinement.effects import _canon
    from server.engine_rebuild.confinement.shell_verb_effects import _SUBSTITUTION_RE
    out = []
    for raw, quoted, program, skips in found:
        if raw is None or _SUBSTITUTION_RE.search(raw):
            out.append(_unplaceable(program, notes, "a folder known only when it runs"))
            continue
        root = _wild_parent(raw)
        if folder_changed and _cwd_relative(root, quoted):
            out.append(_unplaceable(program, notes, "a folder named relative to the "
                                    "folder the command moves to first"))
            continue
        canon, err = _canon(root, working_dir, posix_shell=posix_shell,
                            lead_quoted=quoted)
        if _NETWORK.match(root) or _NETWORK.match(canon or ""):
            out.append(_unplaceable(program, notes, "a network path, which may reach "
                                    "this computer's own home folder"))
            continue
        if err:
            notes.append(err)
        out.append(RecursiveRead(canon or "", program,
                                 bool(canon) and _skips_every_secret(skips)))
    return tuple(out)


def bash_recursive_reads(pairs, command: str, working_dir: str, notes: list):
    """The recursive reads of a bash command (``collect_cmd_pairs`` triples)."""
    from server.engine_rebuild.confinement.effects import has_folder_change
    try:
        found = _from_pairs(pairs, _Ctx(command, False, False))
    except Exception:
        found = [(None, False, "a search", _Skips())]
    return _resolve(found, working_dir, notes, posix_shell=True,
                    folder_changed=has_folder_change(pairs))


def ps_recursive_reads(pairs, command: str, working_dir: str, notes: list):
    """The recursive reads of a PowerShell command: native programs from its
    pairs, plus the cmdlet listings and copies from its statements."""
    from server.engine_rebuild.confinement.effects import has_folder_change
    try:
        found = _from_pairs(pairs, _Ctx(command, True, False)) + _from_ps_statements(command)
    except Exception:
        found = [(None, False, "a search", _Skips())]
    return _resolve(found, working_dir, notes, posix_shell=False,
                    folder_changed=has_folder_change(pairs))


def zone_verdict(effect_set, home: str | None = None):
    """``("block", root)`` when a recursive read's root is in a secret zone,
    else ``("card", root)`` when one reaches the home folder's zones (or could
    not be placed), else None. Never raises: an error is a card."""
    reads = getattr(effect_set, "recursive_reads", ()) or ()
    if not reads:
        return None
    if home is None:
        try:
            home = str(Path.home())
        except Exception:
            home = ""
    card = None
    for r in reads:
        try:
            if r.path and _sp.is_secret_path(Path(r.path)):
                return ("block", r.path)
        except Exception:
            pass
        if card is not None:
            continue
        try:
            if not r.path or not home or (
                    not r.skips_secrets and _sp.contains_secret_zone(r.path, home)):
                card = ("card", r.path)
        except Exception:
            card = ("card", r.path)
    return card
