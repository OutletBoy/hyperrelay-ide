"""recursive_read_parsers -- the word grammar of each recursive reader
(homekeysearch; split out of ``recursive_reads`` for the sec-9 size limit).

Each parser takes ``(name, args, quoted, ctx)`` -- one program's words as the
shell parser emits them -- and returns ``(roots, skips)`` or None when the
command reads no file tree. ``roots`` are ``(raw path, lead_quoted)`` pairs (a
None path is a root that cannot be placed: the caller cards it); ``skips`` are
the names the program provably does not enter. The CLOSED reader list and its
reason live in ``recursive_reads``' docstring; ``_PARSERS`` is that list.
Words in, roots out; the one outside read is rg's ``RIPGREP_CONFIG_PATH`` in
the environment (an inherited rg config is unknowable, so it counts).

AN INCLUDE UNDOES THE PROOF. grep lets the last matching --include/--exclude
win, rg lets a later glob override an earlier one, rsync lets the first
matching rule win, and tar --anchored / --no-wildcards change what an exclude
matches -- so any of them sets ``_Skips.undo`` and the program is no longer
taken to skip anything (fail closed).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field


@dataclass
class _Skips:
    dirs: list = field(default_factory=list)    # (glob, case_insensitive)
    files: list = field(default_factory=list)
    hidden: bool = False                        # dot-names are never entered
    undo: bool = False                          # an option can re-read a skipped name


@dataclass
class _Ctx:
    command: str
    powershell: bool
    readers: bool                               # an xargs / parallel in the command


def _q(quoted, i: int) -> bool:
    return bool(quoted[i]) if i < len(quoted) else False


def _long(name: str, table, abbrev: bool = True):
    """The full long option *name* stands for (GNU unique-prefix rule)."""
    if name in table:
        return name
    if not abbrev:
        return None
    hits = [k for k in table if k.startswith(name)]
    return hits[0] if len(hits) == 1 else None


def _braces(word: str) -> list[str]:
    m = re.match(r"^(.*?)\{([^{}]*,[^{}]*)\}(.*)$", word)
    if not m:
        return [word]
    return [w for alt in m.group(2).split(",") for w in _braces(m.group(1) + alt + m.group(3))]


def _add_glob(dst: list, val: str, token: str, ctx: _Ctx, icase: bool = False) -> None:
    """Record an exclude glob. bash expands ``{a,b}`` before the program runs,
    but only when the braces are bare -- so they are expanded only when the
    token appears unquoted in the command text (a quoted brace is literal)."""
    vals = [val]
    if not ctx.powershell and "{" in val and re.search(
            r"(?:^|[\s;|&(])" + re.escape(token) + r"(?=$|[\s;|&)])", ctx.command):
        vals = _braces(val)
    for v in vals:
        if v:
            dst.append((v, icase))


def _name_glob(pattern: str) -> str | None:
    """A gitignore-style exclude reduced to the NAME it matches at any depth,
    or None when it is anchored to a path (which proves nothing here)."""
    g = pattern
    while g.startswith("**/"):
        g = g[3:]
    g = g.lstrip("/")
    while g.endswith("/**"):
        g = g[:-3]
    g = g.rstrip("/")
    return g if g and "/" not in g else None


# --- grep family -------------------------------------------------------------

_GREP = frozenset({"grep", "egrep", "fgrep", "rgrep"})
_GREP_SHORT_VALUED = frozenset("efmABCdD")
_GREP_LONG_VALUED = frozenset({
    "--regexp", "--file", "--max-count", "--after-context", "--before-context",
    "--context", "--directories", "--devices", "--exclude", "--exclude-from",
    "--exclude-dir", "--include", "--label", "--binary-files", "--group-separator",
})
#: Every other GNU grep long option, so a unique-prefix match is unique in
#: grep's own table and not just in ours.
_GREP_LONG = _GREP_LONG_VALUED | frozenset({
    "--recursive", "--dereference-recursive", "--ignore-case", "--no-ignore-case",
    "--invert-match", "--count", "--files-with-matches", "--files-without-match",
    "--line-number", "--with-filename", "--no-filename", "--only-matching", "--quiet",
    "--silent", "--no-messages", "--byte-offset", "--text", "--null", "--null-data",
    "--word-regexp", "--line-regexp", "--extended-regexp", "--fixed-strings",
    "--basic-regexp", "--perl-regexp", "--initial-tab", "--line-buffered", "--color",
    "--colour", "--no-group-separator", "--help", "--version",
})


def _grep(name, args, quoted, ctx):
    rec, pat, skips, pos = name == "rgrep", False, _Skips(), []
    i, done = 0, False
    while i < len(args):
        a = args[i]
        if done or a == "-" or not a.startswith("-"):
            pos.append((a, _q(quoted, i)))
            i += 1
            continue
        if a == "--":
            done, i = True, i + 1
            continue
        if a.startswith("--"):
            opt, eq, val = a.partition("=")
            full, tok, step = _long(opt, _GREP_LONG), a, 1
            if full in _GREP_LONG_VALUED and not eq and i + 1 < len(args):
                val, tok, step = args[i + 1], args[i + 1], 2
            if full in ("--recursive", "--dereference-recursive") or (
                    full == "--directories" and val == "recurse"):
                rec = True
            elif full in ("--regexp", "--file"):
                pat = True
            elif full == "--exclude-dir":
                _add_glob(skips.dirs, val, tok, ctx)
            elif full == "--exclude":
                _add_glob(skips.files, val, tok, ctx)
            elif full == "--include":
                skips.undo = True
            i += step
            continue
        step = 1
        for k in range(1, len(a)):
            c = a[k]
            if c in "rR":
                rec = True
            if c in _GREP_SHORT_VALUED:
                val = a[k + 1:]
                if not val and i + 1 < len(args):
                    val, step = args[i + 1], 2
                rec = rec or (c == "d" and val == "recurse")
                pat = pat or c in "ef"
                break
        i += step
    if not rec:
        return None
    return (pos if pat else pos[1:]) or [(".", False)], skips


# --- rg / ag -------------------------------------------------------------------

_RG_SHORT_VALUED = frozenset("ABCdEefgjMmrTt")
_RG_LONG_VALUED = frozenset({
    "--regexp", "--file", "--glob", "--iglob", "--type", "--type-not", "--max-count",
    "--max-depth", "--context", "--after-context", "--before-context", "--replace",
    "--encoding", "--sort", "--sortr", "--threads", "--max-filesize", "--type-add",
    "--type-clear", "--colors", "--color", "--path-separator", "--context-separator",
    "--field-match-separator", "--field-context-separator", "--pre", "--pre-glob",
    "--ignore-file", "--engine", "--max-columns", "--dfa-size-limit",
    "--regex-size-limit", "--hostname-bin", "--hyperlink-format", "--generate",
})
#: Modes that print names or metadata and open no file.
_RG_NO_READ = frozenset({"--files", "--type-list", "--version", "--help",
                         "--pcre2-version", "--generate"})


def _rg(_name, args, quoted, ctx):
    pat, hidden, u, icase_all, skips, pos = False, False, 0, False, _Skips(), []
    globs: list[tuple[str, bool]] = []
    i, done = 0, False
    while i < len(args):
        a = args[i]
        if done or a == "-" or not a.startswith("-"):
            pos.append((a, _q(quoted, i)))
            i += 1
            continue
        if a == "--":
            done, i = True, i + 1
            continue
        if a.startswith("--"):
            opt, eq, val = a.partition("=")
            step = 1
            if opt in _RG_LONG_VALUED and not eq and i + 1 < len(args):
                val, step = args[i + 1], 2
            if opt in _RG_NO_READ:
                return None
            if opt in ("--hidden", "--no-ignore-hidden"):
                hidden = True
            elif opt == "--no-hidden":
                hidden = False
            elif opt == "--unrestricted":
                u += 1
            elif opt == "--glob-case-insensitive":
                icase_all = True
            elif opt in ("--glob", "--iglob"):
                globs.append((val, opt == "--iglob"))
            elif opt in ("--regexp", "--file"):
                pat = True
            i += step
            continue
        step = 1
        for k in range(1, len(a)):
            c = a[k]
            if c == ".":
                hidden = True
            elif c == "u":
                u += 1
            elif c in _RG_SHORT_VALUED:
                val = a[k + 1:]
                if not val and i + 1 < len(args):
                    val, step = args[i + 1], 2
                if c == "g":
                    globs.append((val, False))
                pat = pat or c in "ef"
                break
        i += step
    if not pat and not pos:
        return None                      # no pattern: rg refuses to run
    for g, ic in globs:
        if not g.startswith("!"):         # an include glob re-reads: see the docstring
            skips.undo = True
            continue
        name = _name_glob(g[1:])
        if name:
            skips.dirs.append((name, ic or icase_all))
            skips.files.append((name, ic or icase_all))
    # rg reads its config only from RIPGREP_CONFIG_PATH; set on the command or
    # inherited by the child, the config is unknowable -> assume it adds --hidden.
    config = "RIPGREP_CONFIG_PATH" in ctx.command or bool(os.environ.get("RIPGREP_CONFIG_PATH"))
    skips.hidden = not (hidden or u >= 2 or config)
    return (pos if pat else pos[1:]) or [(".", False)], skips


_AG_SHORT_VALUED = frozenset("ABCGmpW")
_AG_LONG_VALUED = frozenset({
    "--after", "--before", "--context", "--depth", "--file-search-regex", "--ignore",
    "--ignore-dir", "--max-count", "--pager", "--path-to-ignore", "--workers", "--width",
})


def _ag(_name, args, quoted, _ctx):
    """ag: always recursive. Its ignore options are not read, so ag never lifts
    the card (fail closed); ``-g`` / ``-l``-free name search opens no file."""
    pos, i = [], 0
    while i < len(args):
        a = args[i]
        if a in ("-g", "--filename-pattern", "--list-file-types", "--version", "--help"):
            return None
        if a.startswith("--"):
            i += 2 if a in _AG_LONG_VALUED else 1
            continue
        if a.startswith("-") and len(a) > 1:
            i += 2 if (a[-1] in _AG_SHORT_VALUED and len(a) == 2) else 1
            continue
        pos.append((a, _q(quoted, i)))
        i += 1
    if not pos:
        return None
    return pos[1:] or [(".", False)], _Skips()


# --- find --------------------------------------------------------------------

_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
#: find's actions: with none on the line, find prints every name the whole
#: expression is true for -- a pruned name included -- so no prune skips.
_FIND_ACTIONS = _FIND_EXEC | frozenset({
    "-print", "-print0", "-printf", "-fprint", "-fprint0", "-fprintf", "-ls", "-fls",
    "-delete", "-quit",
})
_FIND_OR = frozenset({"-o", "-or"})
_FIND_NAME_TESTS = frozenset({"-name", "-iname", "-path", "-ipath", "-wholename",
                              "-iwholename"})


def _find(_name, args, quoted, ctx):
    from server.engine_rebuild.confinement.hidden_reads import _find_start_folders

    if not (ctx.readers or any(a in _FIND_EXEC for a in args)):
        return None                      # names only: no file is opened
    starts = _find_start_folders(args, quoted) or [(".", False)]
    skips = _Skips()
    acts = [i for i, a in enumerate(args) if a in _FIND_ACTIONS]
    if not acts:
        return starts, skips             # default print: a pruned name is printed too
    lo = next((i for i, a in enumerate(args) if a in ("(", "!") or (
        a.startswith("-") and a not in ("-H", "-L", "-P"))), len(args))
    for i, a in enumerate(args[:acts[0]]):
        # An action before the prune acts on the name first; `-name X -prune
        # -exec cat` (an AND) reads X; `! -name X` prunes everything else.
        if (a not in _FIND_NAME_TESTS or i + 2 >= len(args) or args[i + 2] != "-prune"
                or not _find_or_branch(args, i, i + 3, lo)):
            continue
        pat, icase = args[i + 1], a.startswith("-i")
        if "path" in a:                   # -path PAT: only `*/NAME` or `<start>/NAME`
            seg = pat.rstrip("/").rsplit("/", 1)[-1]
            prefix = pat.rstrip("/")[:-len(seg)] if seg else ""
            if prefix not in ("*/", "**/") and prefix not in {s.rstrip("/") + "/"
                                                              for s, _q2 in starts}:
                continue
            pat = seg
        skips.dirs.append((pat, icase))
        skips.files.append((pat, icase))
    return starts, skips


def _find_or_branch(args, start: int, end: int, lo: int) -> bool:
    """True when ``args[start:end]`` is a top-level OR alternative of find's
    expression (it begins at the expression start or after ``-o``, is followed
    by ``-o``, and so is every bracket group around it) -- the one shape in
    which a ``-prune`` is all that happens to the names it matches."""
    def opens(j):
        j -= 1
        while j >= lo and args[j] == "(":
            j -= 1
        return j < lo or args[j] in _FIND_OR

    def closes(k):
        while k < len(args) and args[k] == ")":
            k += 1
        return k < len(args) and args[k] in _FIND_OR

    if not (opens(start) and closes(end)):
        return False
    stack = []
    for j in range(lo, start):           # the brackets still open at the branch
        if args[j] == "(":
            stack.append(j)
        elif args[j] == ")" and stack:
            stack.pop()
    for j in stack:
        depth, k = 0, j
        while k < len(args):
            depth += (args[k] == "(") - (args[k] == ")")
            if depth == 0:
                break
            k += 1
        if not (opens(j) and closes(k + 1)):
            return False
    return True


# --- archive and copy ---------------------------------------------------------

_TAR_SHORT_VALUED = frozenset("bCfFgHIKLNTVX")
_TAR_LONG_VALUED = frozenset({
    "--file", "--directory", "--files-from", "--exclude", "--exclude-from",
    "--use-compress-program", "--format", "--owner", "--group", "--mode", "--mtime",
    "--newer", "--after-date", "--label", "--volno-file", "--info-script",
    "--new-volume-script", "--to-command", "--checkpoint-action", "--transform",
    "--xform", "--level", "--listed-incremental", "--tape-length", "--blocking-factor",
    "--record-size", "--sparse-version", "--index-file", "--suffix",
    "--strip-components", "--exclude-tag", "--exclude-tag-under", "--exclude-tag-all",
    "--rsh-command", "--rmt-command",
})
#: Options that change what a tar --exclude matches (see the module docstring).
_TAR_UNDO = frozenset({"--anchored", "--no-wildcards"})
_TAR_MODES = frozenset({"--create", "--append", "--update"})
_TAR_LONG = _TAR_LONG_VALUED | _TAR_MODES | frozenset({
    "--extract", "--get", "--list", "--diff", "--compare", "--delete", "--catenate",
    "--concatenate", "--gzip", "--bzip2", "--xz", "--zstd", "--verbose", "--auto-compress",
}) | _TAR_UNDO


def _tar(_name, args, quoted, ctx):
    st = {"create": False, "dir": None, "unknown": False}
    skips, srcs = _Skips(), []

    def apply(c, val, tok):
        if c == "C":
            st["dir"] = (val, False)
        elif c == "T":
            st["unknown"] = True
        elif c == "exclude":
            _add_glob(skips.dirs, val, tok, ctx)
            _add_glob(skips.files, val, tok, ctx)

    i = 0
    if args and not args[0].startswith("-"):            # old style: `tar czf out ~`
        bundle, i = args[0], 1
        st["create"] = any(c in "cru" for c in bundle)
        for c in bundle:
            if c in _TAR_SHORT_VALUED and i < len(args):
                apply(c, args[i], args[i])
                i += 1
    while i < len(args):
        a = args[i]
        if a == "-" or not a.startswith("-"):
            srcs.append((a, _q(quoted, i), st["dir"]))
            i += 1
            continue
        if a.startswith("--"):
            opt, eq, val = a.partition("=")
            full, tok, step = _long(opt, _TAR_LONG), a, 1
            if full in _TAR_LONG_VALUED and not eq and i + 1 < len(args):
                val, tok, step = args[i + 1], args[i + 1], 2
            st["create"] = st["create"] or full in _TAR_MODES
            skips.undo = skips.undo or full in _TAR_UNDO
            apply({"--directory": "C", "--files-from": "T",
                   "--exclude": "exclude"}.get(full or "", ""), val, tok)
            i += step
            continue
        step = 1
        for k in range(1, len(a)):
            c = a[k]
            st["create"] = st["create"] or c in "cru"
            if c in _TAR_SHORT_VALUED:
                val = a[k + 1:]
                if not val and i + 1 < len(args):
                    val, step = args[i + 1], 2
                apply(c, val, val)
                break
        i += step
    if not st["create"]:
        return None
    roots = []
    for raw, q, cdir in srcs:
        if raw == "-" or raw.startswith("@"):
            continue
        if cdir and not (raw.startswith(("/", "\\", "~")) or re.match(r"^[A-Za-z]:", raw)):
            raw, q = cdir[0].rstrip("/\\") + "/" + raw, cdir[1]
        roots.append((raw, q))
    if st["unknown"]:
        roots.append((None, False))
    return roots, skips


_ZIP_VALUED = frozenset({"-b", "-n", "-t", "-tt", "-P", "-Z", "-s", "-sp", "-O", "-TT"})
_ZIP_LISTS = frozenset({"-x", "-i"})


def _zip(_name, args, quoted, _ctx):
    rec, pos, i = False, [], 0
    while i < len(args):
        a = args[i]
        if a in ("--recurse-paths", "--recurse-patterns"):
            rec, i = True, i + 1
        elif a in _ZIP_VALUED:
            i += 2
        elif a in _ZIP_LISTS:
            i += 1
            while i < len(args) and not args[i].startswith("-"):
                i += 1
        elif a == "-@":
            pos.append((None, False))
            i += 1
        elif a.startswith("-") and len(a) > 1:
            rec = rec or (not a.startswith("--") and any(c in "rR" for c in a[1:]))
            i += 1
        else:
            pos.append((a, _q(quoted, i)))
            i += 1
    if not rec or len(pos) < 2:
        return None
    return pos[1:], _Skips()


_CP_LONG_VALUED = frozenset({"--target-directory", "--suffix"})
_CP_LONG = _CP_LONG_VALUED | frozenset({
    "--recursive", "--archive", "--force", "--interactive", "--no-clobber", "--verbose",
    "--parents", "--link", "--symbolic-link", "--dereference", "--no-dereference",
    "--one-file-system", "--no-target-directory", "--update", "--preserve",
    "--no-preserve", "--backup", "--reflink", "--sparse", "--remove-destination",
    "--strip-trailing-slashes", "--attributes-only", "--copy-contents", "--help",
    "--version",
})
_RSYNC_LONG_VALUED = frozenset({
    "--exclude", "--include", "--filter", "--rsh", "--rsync-path", "--exclude-from",
    "--include-from", "--files-from", "--temp-dir", "--compare-dest", "--copy-dest",
    "--link-dest", "--log-file", "--password-file", "--partial-dir", "--backup-dir",
    "--suffix", "--chmod", "--bwlimit", "--timeout", "--port", "--max-size",
    "--min-size", "--block-size", "--modify-window", "--out-format", "--chown",
    "--usermap", "--groupmap", "--contimeout", "--max-delete",
})
_REMOTE = re.compile(r"^([^/\\:]{2,}:|rsync://)")


def _copy(name, args, quoted, ctx):
    """cp -r / rsync -r: every positional but the last is a source (``-t DIR``
    / ``--target-directory`` makes them all sources). rsync skips remote
    ``host:path`` sources -- not a local read."""
    rsync = name == "rsync"
    valued_short = "efBTM" if rsync else "St"
    table = _RSYNC_LONG_VALUED if rsync else _CP_LONG
    rec, target, unknown, skips, pos, i = False, False, False, _Skips(), [], 0
    while i < len(args):
        a = args[i]
        if a == "--":
            pos += [(x, _q(quoted, i + 1 + j)) for j, x in enumerate(args[i + 1:])]
            break
        if not a.startswith("-") or a == "-":
            pos.append((a, _q(quoted, i)))
            i += 1
            continue
        if a.startswith("--"):
            opt, eq, val = a.partition("=")
            full = opt if rsync and opt in table else _long(opt, table, abbrev=not rsync)
            step = 1
            valued = (_RSYNC_LONG_VALUED if rsync else _CP_LONG_VALUED)
            tok = a
            if full in valued and not eq and i + 1 < len(args):
                val, tok, step = args[i + 1], args[i + 1], 2
            rec = rec or full in ("--recursive", "--archive") or opt in ("--recursive",
                                                                       "--archive")
            target = target or full == "--target-directory"
            unknown = unknown or full == "--files-from"
            if full == "--exclude":
                _add_glob(skips.dirs, (_name_glob(val) or ""), tok, ctx)
                _add_glob(skips.files, (_name_glob(val) or ""), tok, ctx)
            elif full in ("--include", "--include-from", "--filter"):
                skips.undo = True
            i += step
            continue
        step = 1
        for k in range(1, len(a)):
            c = a[k]
            rec = rec or c in ("ra" if rsync else "rRa")
            skips.undo = skips.undo or (rsync and c in "fF")     # a filter rule
            if c in valued_short:
                target = target or (not rsync and c == "t")
                if not a[k + 1:]:
                    step = 2
                break
        i += step
    if not rec:
        return None
    srcs = pos if target else pos[:-1]
    roots = [(r, q) for r, q in srcs if not (rsync and _REMOTE.match(r))]
    if unknown:
        roots.append((None, False))
    return roots, skips


def _findstr(_name, args, _quoted, _ctx):
    """findstr /s: the folder part of each file spec (or each /d: folder)."""
    rec, pat, dirs, pos = False, False, [], []
    for a in args:
        body = a[1:] if a[:1] in ("/", "-") else ""
        key, colon, val = body.partition(":")
        if body and key.isalpha() and (not colon or key.lower() in
                                       ("c", "g", "d", "f", "a", "off", "offline")):
            low = key.lower()
            if colon and low == "d":
                dirs += [d for d in val.split(";") if d]
            elif colon and low in ("c", "g"):
                pat = True
            elif not colon and "s" in low:
                rec = True
            continue
        pos.append(a)
    if not rec:
        return None
    specs = pos if pat else pos[1:]
    if dirs:
        return [(d, False) for d in dirs], _Skips()
    roots = []
    for spec in specs:
        cut = max(spec.rfind("/"), spec.rfind("\\"))
        roots.append((spec[:cut + 1] if cut >= 0 else ".", False))
    return (roots, _Skips()) if roots else None      # no file spec: reads stdin


_PARSERS = {
    **dict.fromkeys(_GREP, _grep), "rg": _rg, "ag": _ag, "find": _find, "tar": _tar,
    "zip": _zip, "cp": _copy, "rsync": _copy, "findstr": _findstr,
}
#: In PowerShell these names are cmdlet aliases with their own grammar.
_PS_CMDLET_ALIASES = frozenset({"cp", "copy", "ls", "dir"})
