"""
bash_parser.wrappers -- the programs a command word REALLY runs (permsafe-B).

A command can hand another program to a wrapper (``env rm -rf ~``,
``timeout 5 rm -rf ~``, ``xargs rm``, ``find . -exec rm {} ;``) or sit behind a
reserved word (``if``, ``then``, ``{``, ``!``, ``do``). Judged by its first word
alone, such a command looks like ``env`` or ``then`` and the program that
actually runs is never read. ``unwrap`` returns every program a command word
runs, so the walker can hand each one to the danger check, the read-only check,
the launcher floor and the effects funnel exactly as if it had been written
alone.

Rules (each measured against GNU coreutils / findutils / bash manuals):

* A RESERVED WORD is not a program: its pair is dropped and the word after it
  is the program (``then rm -rf ~`` runs ``rm``). ``for``/``select``/``case``
  run nothing of their own -- their words are data (a substitution inside one
  is already a node in the tree). ``function NAME`` and ``coproc NAME {``
  skip the name.
* A WRAPPER's options are read by its own option grammar; the first word after
  them is the program, which is unwrapped again (a wrapper around a wrapper).
  An option this module does not know, a required option argument that is
  missing, ``env -S`` (it re-splits a string into a new command line) or
  nesting past ``MAX_WRAP_DEPTH`` RAISES ``_ParseError``: the command could not
  be read, so it cards (never_auto) -- never a guess.
* ``xargs`` and ``find -exec`` hand their program arguments found only at run
  time: those runs carry ``hidden_args`` (the classifier never lets one
  auto-run unless the program only prints them, ``echo``). ``xargs`` with no
  program runs ``echo``.
* ``env`` / ``sudo``: every word holding ``=`` before the program is an
  assignment, whatever its name (env's own grammar); a name no shell could set
  is a note, an empty name is unreadable. ``find -delete`` / ``-fprint*`` / ``-fls`` write, recorded as
  ``notes``.
* ``sudo``/``doas``/``chroot`` run the program as another user or root:
  recorded as ``notes`` (the classifier never lets that auto-run).

This module only READS words; it runs nothing and imports nothing but the
parser's error type.
"""

from __future__ import annotations

import dataclasses
import os

from .tokenizer import _ParseError

__all__ = [
    "MAX_WRAP_DEPTH",
    "RESERVED_WORDS",
    "TRANSPARENT_WRAPPERS",
    "WRAPPERS",
    "Run",
    "Unwrapped",
    "base_name",
    "unwrap",
]

#: How many wrappers / reserved words one command word may stack before it is
#: unreadable (``env env ... rm``). Past it the command cards.
MAX_WRAP_DEPTH = 64

#: Reserved words after which the NEXT word is the program.
_STRIP_WORDS = frozenset({"{", "}", "!", "if", "then", "else", "elif", "fi",
                          "do", "done", "while", "until", "esac"})
#: Reserved words that run nothing of their own; their words are data.
_NO_RUN_WORDS = frozenset({"for", "select", "case"})
#: Reserved words followed by a NAME before the body (``function f {``).
_NAMED_WORDS = frozenset({"function", "coproc"})

RESERVED_WORDS = _STRIP_WORDS | _NO_RUN_WORDS | _NAMED_WORDS


@dataclasses.dataclass(frozen=True)
class _Spec:
    short_flags: str = ""                 # letters with no argument
    short_args: str = ""                  # letters that take an argument
    short_optional: str = ""              # letters whose argument may only be attached
    long_flags: frozenset = frozenset()   # --names with no argument (``=value`` tolerated)
    long_args: frozenset = frozenset()    # --names that take an argument
    lookup: str = ""                      # letters meaning "look the program up, run nothing"
    operands: int = 0                     # words before the program (timeout DURATION)
    numeric: bool = False                 # ``nice -5``
    assignments: bool = False             # ``env NAME=value``
    hidden_args: bool = False             # arguments appended at run time
    default_program: str = ""             # what runs when no program is named
    note: str = ""                        # a reason the classifier never auto-runs


_PRIVILEGED = "it runs a program as another user or with a changed root"

WRAPPERS: dict[str, _Spec] = {
    "env": _Spec(short_flags="0iv", short_args="uCP",
                 long_flags=frozenset({"--null", "--ignore-environment", "--debug",
                                       "--list-signal-handling", "--help", "--version"}),
                 long_args=frozenset({"--unset", "--chdir", "--block-signal",
                                      "--default-signal", "--ignore-signal"}),
                 assignments=True),
    "command": _Spec(short_flags="p", lookup="vV"),
    "builtin": _Spec(),
    "exec": _Spec(short_flags="cl", short_args="a"),
    "time": _Spec(short_flags="p"),
    "nice": _Spec(short_args="n", long_args=frozenset({"--adjustment"}), numeric=True,
                  long_flags=frozenset({"--help", "--version"})),
    "nohup": _Spec(long_flags=frozenset({"--help", "--version"})),
    "timeout": _Spec(short_flags="v", short_args="sk", operands=1,
                     long_flags=frozenset({"--preserve-status", "--foreground",
                                           "--verbose", "--help", "--version"}),
                     long_args=frozenset({"--signal", "--kill-after"})),
    "stdbuf": _Spec(short_args="ioe", long_args=frozenset({"--input", "--output", "--error"}),
                    long_flags=frozenset({"--help", "--version"})),
    "xargs": _Spec(short_flags="0rtpxo", short_args="adEILnPs", short_optional="eil",
                   long_flags=frozenset({"--null", "--no-run-if-empty", "--verbose",
                                         "--interactive", "--exit", "--open-tty",
                                         "--show-limits", "--eof", "--replace",
                                         "--max-lines", "--help", "--version"}),
                   long_args=frozenset({"--arg-file", "--delimiter", "--max-args",
                                        "--max-procs", "--max-chars",
                                        "--process-slot-var"}),
                   hidden_args=True, default_program="echo"),
    "setsid": _Spec(short_flags="cfw", long_flags=frozenset({"--ctty", "--fork", "--wait"})),
    "unbuffer": _Spec(short_flags="p"),
    "winpty": _Spec(),
    "busybox": _Spec(),
    "sudo": _Spec(short_flags="AbEHiKknPSs", short_args="CDghpRrTtUu", lookup="elvV",
                  long_flags=frozenset({"--askpass", "--background", "--preserve-env",
                                        "--set-home", "--login", "--non-interactive",
                                        "--preserve-groups", "--shell", "--stdin",
                                        "--remove-timestamp", "--reset-timestamp"}),
                  long_args=frozenset({"--close-from", "--chdir", "--group", "--host",
                                       "--prompt", "--role", "--type",
                                       "--command-timeout", "--other-user", "--user"}),
                  assignments=True, note=_PRIVILEGED),
    "doas": _Spec(short_flags="Lns", short_args="Cu", note=_PRIVILEGED),
    "chroot": _Spec(long_args=frozenset({"--groups", "--userspec"}),
                    long_flags=frozenset({"--skip-chdir"}), operands=1, note=_PRIVILEGED),
}

#: Wrappers that change nothing about WHAT runs, so their own name is judged as
#: read-only: the program they run is a pair of its own and is judged there.
TRANSPARENT_WRAPPERS = frozenset(n for n, s in WRAPPERS.items() if not s.note) | frozenset(
    {"eval", "alias", "trap"})

#: Options that move the program to another folder (part 2, item 11).
_CHDIR_OPTS = {"env": ("C", "--chdir"), "sudo": ("D", "--chdir")}
#: ``env -P PATH`` searches another PATH for the program.
_ALTPATH_OPTS = {"env": ("P",)}

_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_FIND_WRITE_ONE = frozenset({"-fprint", "-fprint0", "-fls"})
_FIND_GLOBAL_ARGS = frozenset({"-D", "-O"})


@dataclasses.dataclass(frozen=True)
class Run:
    """One program a command word runs: its word, the indices of its arguments
    in the ORIGINAL argument tuple (so quote provenance can follow them), and
    whether it also gets arguments found only at run time."""
    program: str
    arg_idx: tuple[int, ...]
    hidden_args: bool = False


@dataclasses.dataclass(frozen=True)
class Unwrapped:
    keep_self: bool                      # False when the command word is a reserved word
    runs: tuple[Run, ...] = ()           # every program under the word, outermost first
    env_names: tuple[str, ...] = ()      # NAME=value set by a wrapper (env, sudo)
    notes: tuple[str, ...] = ()          # never-auto reasons (sudo, find -delete, chdir)


def base_name(word: str) -> str:
    base = os.path.basename((word or "").replace("\\", "/"))
    if base.lower().endswith(".exe"):
        base = base[:-4]
    return base.lower()


def _is_assignment(word: str) -> bool:
    name, eq, _ = word.partition("=")
    return bool(eq) and bool(name) and (name[0].isalpha() or name[0] == "_") and all(
        c.isalnum() or c == "_" for c in name)


def _long(opt: str, spec: _Spec) -> tuple[str, bool]:
    """Resolve a ``--name[=value]`` (GNU unique-prefix rule) -> (name, takes_arg)."""
    name = opt.partition("=")[0]
    known = spec.long_flags | spec.long_args
    if name in known:
        return name, name in spec.long_args
    hits = [k for k in known if k.startswith(name)]
    if len(hits) != 1:
        raise _ParseError(f"wrapper option not understood: {opt!r}")
    return hits[0], hits[0] in spec.long_args


class _Scan:
    """Walk one wrapper's options; ``program`` is the index (into *idx*) of the
    program word, or None when it names none."""

    def __init__(self, wrapper: str, spec: _Spec, words: list[str]) -> None:
        self.w, self.spec, self.words = wrapper, spec, words
        self.program: int | None = None
        self.lookup = False
        self.names: list[str] = []
        self.odd_names: list[str] = []       # NAME=value names that are not identifiers
        self.opts: list[str] = []            # canonical option letters/names seen
        self._run()

    def _need(self, i: int) -> None:
        if i >= len(self.words):
            raise _ParseError(f"{self.w}: an option is missing its argument")

    def _short(self, i: int) -> int:
        word, spec = self.words[i], self.spec
        letters = word[1:]
        if spec.numeric and letters.isdigit():
            return i + 1
        for k, c in enumerate(letters):
            self.opts.append(c)
            if c in spec.lookup:
                self.lookup = True
            elif c in spec.short_args:
                if k + 1 == len(letters):
                    self._need(i + 1)
                    if c in _ALTPATH_OPTS.get(self.w, ()):
                        self.names.append("PATH")
                    return i + 2
                if c in _ALTPATH_OPTS.get(self.w, ()):
                    self.names.append("PATH")
                return i + 1
            elif c in spec.short_optional:
                return i + 1
            elif c not in spec.short_flags:
                raise _ParseError(f"{self.w}: option not understood: -{c}")
        return i + 1

    def _run(self) -> None:
        words, spec, i = self.words, self.spec, 0
        operands = spec.operands
        options_open = True
        while i < len(words):
            a = words[i]
            if options_open and a == "--":
                options_open = False
                i += 1
                continue
            if options_open and self.w == "env" and a == "-":
                self.opts.append("i")
                i += 1
                continue
            if options_open and a.startswith("--") and len(a) > 2:
                if self.w == "env" and a.startswith("--split"):
                    raise _ParseError("env -S re-splits a string into a new command line")
                name, takes = _long(a, spec)
                self.opts.append(name)
                if takes and "=" not in a:
                    self._need(i + 1)
                    i += 2
                else:
                    i += 1
                continue
            if options_open and a.startswith("-") and len(a) > 1:
                if self.w == "env" and "S" in a[1:]:
                    raise _ParseError("env -S re-splits a string into a new command line")
                i = self._short(i)
                continue
            if spec.assignments and "=" in a:
                # env's own grammar (sudo's too): EVERY word holding `=` before
                # the program is an assignment, whatever its name -- `env x.y=1
                # rm` runs `rm` (review round 1, spec F2). A name no shell could
                # set is recorded as odd; an empty name cannot be read.
                name = a.partition("=")[0]
                if not name:
                    raise _ParseError(f"{self.w}: an assignment with no name ({a!r})")
                if not _is_assignment(a):
                    self.odd_names.append(name)
                options_open = False
                self.names.append(name)
                i += 1
                continue
            if operands:
                # `timeout DURATION`, `chroot DIR`: options end at the operand
                # (these tools stop option parsing at the first non-option).
                operands -= 1
                options_open = False
                i += 1
                continue
            self.program = i
            return
        # Ran out of words: `timeout 5`, `env -i`, `nohup` -- nothing more runs.


def _find_runs(idx: list[int], args, depth: int, hidden: bool) -> tuple[list, list, list]:
    """``find``'s expression: every -exec/-execdir/-ok/-okdir program, and a note
    for each action that writes."""
    runs: list[Run] = []
    names: list[str] = []
    notes: list[str] = []
    i = 0
    while i < len(idx):
        a = args[idx[i]]
        if a in _FIND_GLOBAL_ARGS:
            i += 2
            continue
        if a == "-delete":
            notes.append("find deletes every file it matches")
        elif a in _FIND_WRITE_ONE or a == "-fprintf":
            notes.append(f"find writes a file ({a})")
        elif a in _FIND_EXEC:
            j = i + 1
            while j < len(idx) and args[idx[j]] not in (";", "+"):
                j += 1
            if j == i + 1:
                raise _ParseError(f"find {a} names no program")
            sub = _unwrap_run(args[idx[i + 1]], idx[i + 2:j], args, depth + 1, True)
            runs.extend(sub[0])
            names.extend(sub[1])
            notes.extend(sub[2])
            i = j + 1
            continue
        i += 1
    return runs, names, notes


def _unwrap_run(program: str, idx: list[int], args, depth: int,
                hidden: bool) -> tuple[list, list, list]:
    """(runs, env names, notes) for *program* with arguments ``args[idx]``;
    the first run is *program* itself."""
    if depth > MAX_WRAP_DEPTH:
        raise _ParseError("wrappers nested too deep")
    base = base_name(program)
    runs: list[Run] = []
    names: list[str] = []
    notes: list[str] = []
    if base not in RESERVED_WORDS:
        runs.append(Run(program, tuple(idx), hidden))
    inner, inner_idx = _inner(base, program, idx, args, names, notes, hidden)
    if base == "find":
        f_runs, f_names, f_notes = _find_runs(idx, args, depth, hidden)
        return runs + f_runs, names + f_names, notes + f_notes
    if inner is None:
        return runs, names, notes
    spec = WRAPPERS.get(base)
    sub_hidden = hidden or bool(spec and spec.hidden_args)
    if inner_idx is None:          # a synthetic program (xargs -> echo)
        runs.append(Run(inner, (), sub_hidden))
        return runs, names, notes
    sub = _unwrap_run(inner, inner_idx, args, depth + 1, sub_hidden)
    return runs + sub[0], names + sub[1], notes + sub[2]


def _inner(base, program, idx, args, names, notes, hidden):
    """The program *program* hands on, as (word, its arg indices), or
    (None, None). Appends env names and notes on the way."""
    words = [args[k] for k in idx]
    if base in _STRIP_WORDS:
        return (words[0], idx[1:]) if words else (None, None)
    if base == "case":
        # `case WORD in (PAT) cmds ;; esac`: the pattern grammar is not read
        # here, so a command after a pattern could be mistaken for data.
        raise _ParseError("case statements are not read")
    if base in _NO_RUN_WORDS:
        # `for NAME [in WORDS]` runs nothing -- but `for x do rm -rf ~` is valid
        # bash, so a `do` among the words starts the body.
        k = next((k for k, w in enumerate(words) if w == "do" and k > 0), None)
        return (words[k + 1], idx[k + 2:]) if k is not None and k + 1 < len(words) else (None, None)
    if base in _NAMED_WORDS:
        skip = 1 if base == "function" or (len(words) > 1 and words[1] in ("{", "(")) else 0
        rest = idx[skip:]
        return (args[rest[0]], rest[1:]) if rest else (None, None)
    spec = WRAPPERS.get(base)
    if spec is None:
        return None, None
    scan = _Scan(base, spec, words)
    names.extend(scan.names)
    if spec.note:
        notes.append(spec.note)
    if scan.odd_names:
        notes.append(f"{base} sets an environment name no shell could set "
                     f"({', '.join(scan.odd_names)}), which a program can read as code")
    chdir = _CHDIR_OPTS.get(base, ())
    if any(o in chdir for o in scan.opts):
        notes.append(f"{base} runs the program in another folder")
    if scan.lookup:
        return None, None
    if scan.program is None:
        return (spec.default_program, None) if spec.default_program else (None, None)
    return words[scan.program], idx[scan.program + 1:]


def unwrap(name: str, args) -> Unwrapped:
    """Every program the command word *name* with *args* runs (see module doc).
    Raises ``_ParseError`` when a wrapper cannot be read."""
    args = tuple(args)
    runs, names, notes = _unwrap_run(name, list(range(len(args))), args, 0, False)
    keep_self = base_name(name) not in RESERVED_WORDS
    if keep_self:
        runs = runs[1:]          # the first run is the command word itself
    return Unwrapped(keep_self, tuple(runs), tuple(names), tuple(notes))
