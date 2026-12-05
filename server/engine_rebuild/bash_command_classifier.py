"""bash_command_classifier -- which bash commands may run without a card.

Moved out of ``permission_engine.py`` (permsafe-A, sec-9 anti-monolith): the
command-name normalisation, the read-only / gated command sets, the
write-redirect check, and the final read-only classification they feed. The
engine re-exports every moved name, so ``permission_engine._READ_ONLY_BASH_COMMANDS``
and friends keep resolving to these exact objects.

This module decides only among "card" and "run without a card". The danger floor
(BLOCK), the parse-failure card, the zero-command card and the nested-launcher
floor stay in ``PermissionEngine._classify_bash``, which calls
``classify_command_names`` last. It imports nothing from the engine, so it
returns a plain ``Verdict`` the engine turns into a ``PermissionDecision``.

THE HIDDEN-COMMAND RULE (permsafe-A; readiness sec 4 rulings). A card this
module raises is stamped ``never_auto`` -- no mode, bypass included, turns it
into an automatic run -- when its cause is something the reader of the command
line cannot see run:

* a command that is not read-only, or a write redirect, INSIDE a command or
  process substitution (anywhere: an argument, an assignment value, a redirect
  target, the program word, a here-string, a here-document body);
* a program word computed at run time (``$(cmd) args``, ``"`cmd`" args``);
* a here-document or here-string read by a script interpreter, directly
  (``sh <<EOF``) or down a pipeline (``cat <<EOF | sh``) -- its body is a
  script, not data;
* a read-only-looking program named by an explicit path (``./ls``,
  ``C:/repo/tools/cat.exe``): the file there may not be the system command.
  Applied ONLY where the answer would otherwise be "run without a card"; the
  name normalisation that launcher detection and the danger catalogue rely on
  (``/bin/rm`` -> ``rm``) is untouched.

A read-only command inside a substitution (``ls "$(pwd)"``) stays card-free,
and a visible write (``cat <<EOF > notes.txt``) keeps today's ordinary card.
"""
from __future__ import annotations

import os
import re
from typing import NamedTuple

from server.engine_rebuild.bash_parser.nodes import (
    AssignmentNode,
    BashNode,
    CommandNode,
    HeredocNode,
    RedirectNode,
    SubshellNode,
)
from server.engine_rebuild.bash_parser.parser import KIND_ALIAS, KIND_EVAL
from server.engine_rebuild.bash_parser.walker import (
    _walk,
    collect_cmd_pairs,
    HIDING_KINDS,
    command_runs,
    has_dangerous_pattern,
    parse_bash_command,
    walk_context,
)
from server.engine_rebuild.bash_parser.tokenizer import _ParseError
from server.engine_rebuild.bash_parser.wrappers import TRANSPARENT_WRAPPERS, WRAPPERS, unwrap
from server.engine_rebuild.nested_interpreter import NESTED_LAUNCHERS
from server.engine_rebuild.shell_danger import bash_flag_matcher, matches_danger

__all__ = [
    "Verdict",
    "SCRIPT_INTERPRETERS",
    "POSIX_SHELLS",
    "SOURCING_BUILTINS",
    "BASH_GRAMMAR_READERS",
    "is_script_interpreter",
    "is_explicit_program_path",
    "is_dynamic_program",
    "is_code_loading_env",
    "heredoc_shell_bodies",
    "classify_command_names",
]


# ---------------------------------------------------------------------------
# Command sets (moved verbatim from permission_engine; the script-runner group
# is now a named set so the interpreter set below can derive from it).
# ---------------------------------------------------------------------------

_READ_ONLY_BASH_COMMANDS = frozenset({
    "cat", "ls", "echo", "pwd", "whoami", "which", "file", "wc",
    "head", "tail", "grep", "egrep", "fgrep", "rg", "find",
    "sort", "uniq", "stat", "tree", "printenv", "env",
    "date", "true", "false", "test", "[", "basename", "dirname",
    "id", "hostname", "uname", "uptime", "type", "command",
    "realpath", "readlink",
})


_SCRIPT_RUNNERS = frozenset({
    "python", "python3", "node", "ruby", "perl", "php", "java", "bash", "sh",
})


_ASK_USER_BASH_COMMANDS = frozenset({
    # Version control
    "git", "hg", "svn",
    # Package / dependency managers
    "npm", "pnpm", "yarn", "bun",
    "pip", "pip3", "poetry", "uv",
    "cargo", "gem", "bundle", "conda", "brew",
    "apt", "apt-get", "yum", "dnf", "pacman", "zypper", "apk",
    # Build / test runners
    "make", "cmake", "mvn", "gradle", "go", "rustc", "dotnet",
    "pytest", "tox", "jest", "mocha", "vitest",
    # Container / orchestration
    "docker", "podman", "kubectl", "helm", "terraform", "ansible",
    # Network egress
    "curl", "wget", "ssh", "scp", "sftp", "rsync",
    # Filesystem mutators
    "mv", "cp", "ln", "touch", "mkdir", "chmod", "tar", "zip", "unzip", "gzip",
}) | _SCRIPT_RUNNERS   # Script runners


_WRITE_REDIR_OPS = frozenset({">", ">>", "&>"})


# Bash commands that mutate the filesystem and must be refused while plan mode
# is active. These are a subset of _ASK_USER_BASH_COMMANDS that carry direct
# write side-effects (create, move, rename, delete, or link files/dirs).
# "rm" and "ln" are included because removal and hard/soft link creation are
# irreversible or state-changing operations incompatible with a read-only
# planning phase.
_PLAN_MODE_BASH_MUTATORS = frozenset({
    "rm", "mv", "cp", "ln", "touch", "mkdir", "chmod",
    "tar", "zip", "unzip", "gzip",
})


#: Shells that read a script in bash's own grammar, so a here-document fed to
#: one can be classified as a bash script.
POSIX_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh", "ash", "mksh"})

#: Builtins that run a FILE as a script in the current shell. Fed a
#: here-document, a here-string or a pipe (`source /dev/stdin <<EOF`,
#: `. /dev/stdin <<< '...'`) they run that inline text as bash, exactly like
#: `sh <<EOF`, so they are shell consumers for both the body read and the
#: bypass-proof card.
SOURCING_BUILTINS = frozenset({"source", "."})

#: Everything that reads inline text in bash's own grammar.
BASH_GRAMMAR_READERS = POSIX_SHELLS | SOURCING_BUILTINS

#: Programs that treat what they read as code. OPEN BY NATURE, so it is a floor
#: of the engine's own sets (enforced by
#: ``test_interpreter_set_is_derived_from_the_launcher_and_runner_sets``) plus
#: well-known extras. A program missing from it is NOT waved through: it is not
#: read-only, so it still cards -- only the bypass-proof stamp is lost.
SCRIPT_INTERPRETERS = (
    NESTED_LAUNCHERS | _SCRIPT_RUNNERS | BASH_GRAMMAR_READERS
    | frozenset({"fish", "csh", "tcsh", "python2", "pypy", "pypy3", "deno",
                 "lua", "luajit", "tclsh", "wish", "rscript", "osascript",
                 "jshell", "irb", "ts-node", "tsx"})
)

_VERSION_SUFFIX = re.compile(r"[0-9][0-9.]*$")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _normalize_command_name(name: str) -> str:
    base = os.path.basename(name.replace("\\", "/"))
    if base.lower().endswith(".exe"):
        base = base[:-4]
    return base.lower()


def _ast_has_write_redirect(node: BashNode) -> bool:
    """True when a write redirect sits ANYWHERE in the tree -- including inside
    a substitution, which the parser now places in the tree (permsafe-A F7).
    Iterative (``_walk``), so a deep tree cannot overflow it."""
    return any(isinstance(n, RedirectNode) and n.op in _WRITE_REDIR_OPS
               for n in _walk(node))


def is_script_interpreter(name: str) -> bool:
    """True for a program that runs what it reads as code. Tolerates a path,
    ``.exe`` and a version suffix (``python3.12``, ``perl5``)."""
    base = _normalize_command_name(name or "")
    if base in SCRIPT_INTERPRETERS:
        return True
    stripped = _VERSION_SUFFIX.sub("", base)
    return bool(stripped) and stripped in SCRIPT_INTERPRETERS


def is_explicit_program_path(word: str) -> bool:
    """True when the program word names a file by path rather than by name
    (``./ls``, ``tools/cat``, ``/usr/bin/cat``, a backslashed Windows path)."""
    return "/" in word or "\\" in word


#: A brace list or sequence inside a word (`r{m,}`, `r{m..m}`, `{r,x}m`): bash
#: expands it into several words BEFORE it looks the program up, so `r{m,}
#: -rf ~` runs `rm r -rf ~` (review round 2, CQ R2). `{}` and `{m}` are not
#: expanded -- they stay literal words.
_BRACE_EXPANSION = re.compile(r"\{[^{}]*(?:,|\.\.)[^{}]*\}")


def is_dynamic_program(word: str) -> bool:
    """True when the program word is computed at run time -- by a substitution
    or by a variable (``$X``, ``"$X"``, ``${X}``, ``$1``, permsafe-B item 3), by
    a wildcard that picks a file (``/bin/r? -rf ~``, ``r[m]``, ``*``; review
    round 1, spec F3), or by a brace list (``r{m,}``; round 2, CQ R2). A
    substitution never ends a word (`x<(cmd)` is one word), so it counts
    wherever it sits in the word. The test builtin ``[`` / ``[[`` is a name,
    not a wildcard. The word is already dequoted, so a quoted ``'r?'`` or
    ``'r{m,}'`` counts too -- the card side, as ``'$X'`` always has."""
    if any(s in word for s in ("$", "`", "<(", ">(")):
        return True
    if _BRACE_EXPANSION.search(word):
        return True
    return word.strip("[") != "" and any(c in word for c in "*?[")


#: Environment names that change WHICH program runs or WHAT CODE a program
#: loads (permsafe-B item 2). OPEN BY NATURE -- programs keep inventing them --
#: so this is a floor, not a closed set: every entry is a row in
#: tests/test_permsafe_b.py, and a name missing here is judged as today.
#: Compared case-insensitively (Windows children read the environment that
#: way).
_CODE_LOADING_ENV = frozenset({
    # the shell and the loader
    "PATH", "PATHEXT", "IFS", "ENV", "BASH_ENV", "SHELLOPTS", "BASHOPTS", "PS4",
    "PROMPT_COMMAND", "SHELL", "COMSPEC", "HOME", "XDG_CONFIG_HOME",
    # programs a tool starts on its own
    "PAGER", "MANPAGER", "GIT_PAGER", "EDITOR", "VISUAL", "GIT_EDITOR",
    "GIT_SEQUENCE_EDITOR", "BROWSER", "LESSOPEN", "LESSCLOSE", "SSH_ASKPASS",
    "SUDO_ASKPASS", "GIT_ASKPASS", "GIT_SSH", "GIT_SSH_COMMAND", "GIT_EXEC_PATH",
    "GIT_EXTERNAL_DIFF", "GIT_PROXY_COMMAND", "GIT_DIR", "GIT_TEMPLATE_DIR",
    "CC", "CXX", "CPP", "LD", "AR", "MAKE", "MAKEFLAGS", "RUSTC", "RUSTC_WRAPPER",
    "GOFLAGS",
    # interpreters' start-up code and module paths
    "PYTHONSTARTUP", "PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "NODE_OPTIONS",
    "NODE_PATH", "PERL5OPT", "PERL5LIB", "PERLLIB", "RUBYOPT", "RUBYLIB",
    "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS", "CLASSPATH",
})
_CODE_LOADING_PREFIXES = ("LD_", "DYLD_", "BASH_FUNC_", "GIT_CONFIG", "NPM_CONFIG_")

#: Programs that only PRINT the arguments xargs / find -exec hand them, so
#: hidden arguments cannot make them read a file. Closed on purpose: anything
#: else fed hidden arguments always asks (review round 1, spec F1).
_HIDDEN_ARG_PRINTERS = frozenset({"echo"})

#: How deep the unknown-wrapper backstop re-reads a quoted command string
#: (`watch 'ionice rm -rf ~'`).
_BURIED_DEPTH = 3
_DECLARING_BUILTINS = frozenset({"export", "declare", "typeset", "local", "readonly"})


def is_code_loading_env(name: str) -> bool:
    up = (name or "").upper()
    return up in _CODE_LOADING_ENV or up.startswith(_CODE_LOADING_PREFIXES)


def _pair_names(node: BashNode) -> list[str]:
    return [_normalize_command_name(n) for n, _a in collect_cmd_pairs(node) if n]


def _heredoc_consumers(root: BashNode):
    """``(HeredocNode, [program names that read it])`` for every here-document
    and here-string: the program it is attached to, plus every program in the
    pipeline stages downstream of it."""
    for n, _hidden, down in walk_context(root):
        if not isinstance(n, HeredocNode):
            continue
        names = [_normalize_command_name(n.consumer)] if n.consumer else []
        for stage in down:
            names.extend(_pair_names(stage))
        yield n, names


def heredoc_shell_bodies(root: BashNode) -> list[str]:
    """The body of every here-document / here-string that a bash-grammar shell
    reads as its script, so the engine can classify that script too."""
    return [h.body for h, names in _heredoc_consumers(root)
            if any(nm in BASH_GRAMMAR_READERS
                   or _VERSION_SUFFIX.sub("", nm) in BASH_GRAMMAR_READERS
                   for nm in names)]


def _set_env_names(root: BashNode, runs) -> list[str]:
    """Every environment name the command sets: assignments (a prefix or a
    statement), ``export``/``declare``-style arguments, and ``env``/``sudo``
    ``NAME=value`` arguments."""
    names = [n.var_name for n in _walk(root) if isinstance(n, AssignmentNode)]
    for word, args, _q, u in runs:
        names.extend(u.env_names)
        programs = [(word, args)] + [(r.program, [args[i] for i in r.arg_idx]) for r in u.runs]
        for prog, pargs in programs:
            if _normalize_command_name(prog) in _DECLARING_BUILTINS:
                names.extend(a.partition("=")[0] for a in pargs if "=" in a)
    return names


def _run_reasons(root: BashNode) -> list[str]:
    """permsafe-B: the never-auto reasons that come from what a command word
    runs through wrappers, reserved words and find's actions."""
    reasons: list[str] = []
    runs = list(command_runs(root))
    finals = [r for _w, _a, _q, u in runs for r in u.runs]
    # A READER fed hidden arguments reads files nobody can see named (`echo
    # .env | xargs cat`, `find ~/.ssh -exec cat {} +`), so read-only is no
    # excuse (review round 1, spec F1 / CQ A+B); only a printer is.
    if any(r.hidden_args and _normalize_command_name(r.program) not in _HIDDEN_ARG_PRINTERS
           for r in finals):
        reasons.append("it hands a program arguments that are found only when it runs")
    reasons.extend(note for _w, _a, _q, u in runs for note in u.notes)
    if any(_normalize_command_name(r.program) in SOURCING_BUILTINS for r in finals) or any(
            u.keep_self and _normalize_command_name(w) in SOURCING_BUILTINS
            for w, _a, _q, u in runs):
        reasons.append("it runs the commands in a file the command line does not show")
    loaders = sorted({n for n in _set_env_names(root, runs) if is_code_loading_env(n)})
    if loaders:
        reasons.append(f"it sets {', '.join(loaders)}, which changes which program runs "
                       "or what code it loads")
    return list(dict.fromkeys(reasons))


def _program_words(root: BashNode) -> list[str]:
    """Every program word, as written: command words and the programs under
    wrappers (reserved words excluded -- they are not programs)."""
    words: list[str] = []
    for word, args, _q, u in command_runs(root):
        if u.keep_self:
            words.append(word)
        words.extend(r.program for r in u.runs)
    return words


def _hiding_nodes_with_programs(root: BashNode) -> list[SubshellNode]:
    """Every hiding node (substitution, here-document tail, text run as
    code) whose body holds a command that is not read-only."""
    out: list[SubshellNode] = []
    for n in _walk(root):
        if isinstance(n, SubshellNode) and n.kind in HIDING_KINDS and any(
                isinstance(m, CommandNode) and m.command
                and any(nm not in _READ_ONLY_BASH_COMMANDS for nm in _pair_names(m))
                for m in _walk(n.body)):
            out.append(n)
    return out


def _known_program(name: str) -> bool:
    """A program whose arguments this module already reads for what they run
    (or knows run nothing): read-only, gated, a wrapper, a shell or runner. A
    gated program that runs ANOTHER program by a subcommand is not "known"
    past that subcommand -- see ``_PROGRAM_RUNNERS``."""
    return (name in _READ_ONLY_BASH_COMMANDS or name in _ASK_USER_BASH_COMMANDS
            or name in WRAPPERS or name in TRANSPARENT_WRAPPERS
            or name in SOURCING_BUILTINS or is_script_interpreter(name))


#: Gated programs that run ANOTHER program named in their own words, by the
#: subcommand that does it (review round 2, CQ R3): `uv run rm -rf ~`, `docker
#: run img rm -rf ~`. Their option grammars are large and change by version,
#: so the words after the subcommand are read the way an unknown helper's are
#: (every word may start the program). The subcommand is matched at any place
#: (a global option may come first: `uv --quiet run`, `docker compose run`).
#: The enforcer (ADR-072): tests/test_permsafe_b.py
#: ``test_r2_fix4_every_gated_program_is_classed_runner_or_not`` classes every
#: gated program as a runner or names why it is not; runners that are not
#: gated (`npx`, `bunx`, `pipx`, `uvx`) are unknown programs, read in full.
_PROGRAM_RUNNERS: dict[str, frozenset[str]] = {
    "uv": frozenset({"run"}),                    # uv run, uv tool run
    "poetry": frozenset({"run"}),
    "conda": frozenset({"run"}),
    "pnpm": frozenset({"exec", "dlx"}),
    "npm": frozenset({"exec", "x"}),
    "yarn": frozenset({"exec", "dlx"}),
    "bun": frozenset({"x", "exec"}),
    "docker": frozenset({"run", "exec"}),        # also container / compose run
    "podman": frozenset({"run", "exec"}),
    "kubectl": frozenset({"exec", "run", "debug"}),
}

#: Past this many candidate words the backstop stops reading and answers
#: "found" -- a card, never a long wait on a huge command.
_BURIED_SCAN_CAP = 64

_BURIED_DANGER = "it hands a dangerous command to a program this check cannot read"
#: Review round 3 (CQ R3-3): a `$VAR` or wildcard where a helper puts its
#: program is not known to be dangerous; say what is actually seen.
_BURIED_RUNTIME = ("a word in it is worked out only when it runs, and what follows it "
                   "looks like the options of a dangerous command")
#: Review round 3 (spec S3-2): the backstop's own limits answer a card.
_BURIED_UNREAD = ("it hands a program this check cannot read a command line nested "
                  "too deep or too long to read in full")
#: A word an unknown helper may take before its program: a number or range
#: (`taskset 1`, `-c 0-3`) or a setting (`FOO=1`).
_VALUE_WORD = re.compile(r"^(?:\d|\w+=)")
#: How a command line the parser gave up on is split into words (flat, the
#: safe side: every quoted part is read too).
_FLAT_SPLIT = re.compile(r"[\s;|&()<>`'\"]+")
_BURIED_HIDDEN = ("it hands a program this check cannot read a command that always "
                  "asks first")


def _scan_start(name: str, args) -> int | None:
    """Where the backstop starts reading *args* of program *name*, or None
    when this module already reads them."""
    subs = _PROGRAM_RUNNERS.get(name)
    if subs is not None:
        return next((k + 1 for k, a in enumerate(args) if a.lower() in subs), None)
    return None if _known_program(name) else 0


def _exact_flag(flag: str, arg: str, case_sensitive: bool) -> bool:
    """A flag test for the words after a RUN-TIME program word: the flag
    itself or a short-flag bundle (`-rf`), never a substring -- so
    `ruff check $SRC --fix` is not read as `-f` (the catalogue's own
    substring test would card every such line). A bundle is 1-3 letters
    (`-rfv`), so `-Werror` / `-fPIC` are not read as `-r` / `-f` (spec N1)."""
    a, f = (arg, flag) if case_sensitive else (arg.lower(), flag.lower())
    if a == f:
        return True
    return (f.startswith("-") and not f.startswith("--") and len(f) > 1
            and a.startswith("-") and not a.startswith("--") and 1 < len(a) <= 4
            and a[1:].isalpha() and set(f[1:]).issubset(set(a[1:])))


def _payload_reason(word: str, rest: tuple, patterns, danger: set, flagged,
                    slot: bool = True) -> str:
    """Why the command that may start at *word* (with *rest* after it) must
    ask: a danger match, a run-time program word where a helper puts its
    program (*slot*; CQ R3-3) followed by a flag-bearing danger match (a
    no-flag rule such as `dd` cannot be told from `black $FILE`; spec R2-3),
    or a nested wrapper whose run always asks (hidden arguments, another
    user; `uv run env xargs cat`)."""
    base = _normalize_command_name(word)
    if base in danger and matches_danger([(base, rest)], patterns, bash_flag_matcher):
        return _BURIED_DANGER
    if slot and is_dynamic_program(word) and any(
            matches_danger([(d, rest)], flagged, _exact_flag) for d in danger):
        return _BURIED_RUNTIME
    if base in WRAPPERS or base == "find":
        try:
            u = unwrap(word, rest)
        except _ParseError:        # unreadable here; later words are still read
            return ""
        if u.notes or any(r.hidden_args and _normalize_command_name(r.program)
                          not in _HIDDEN_ARG_PRINTERS for r in u.runs):
            return _BURIED_HIDDEN
        for r in u.runs:
            sub = tuple(rest[i] for i in r.arg_idx)
            why = _payload_reason(r.program, sub, patterns, danger, flagged)
            if why in (_BURIED_DANGER, _BURIED_RUNTIME):
                return why
    return ""


def _next_slot(word: str, open_slot: bool, after_opt: bool) -> tuple[bool, bool]:
    """Is the word after *word* still where an unknown helper may put its
    program? Options, their values, numbers, settings and run-time words keep
    it open (`ionice -c idle $X`, `taskset -c 0-3 $X`, `helper $A $B`); any
    other plain word is a subcommand or an argument and closes it (`aws s3
    cp $SRC ...`). Returns ``(open, the word was an option wanting a value)``."""
    if not open_slot:
        return False, False
    if word.startswith("-") and len(word) > 1:
        return True, "=" not in word
    return (after_opt or is_dynamic_program(word) or bool(_VALUE_WORD.match(word))), False


def _buried_danger(pairs, patterns, depth: int = 0) -> str:
    """permsafe-B round 1 (CQ C): a program this module does not know may be
    a wrapper it has never seen (`ionice rm -rf ~`, `watch 'rm -rf ~'`). The
    wrapper table is open by nature, so this is its enforcer (ADR-072): every
    later word is read as if a program started there, and every word holding
    a space as a command line of its own. Round 2: a gated program runner is
    read past its subcommand (CQ R3), a run-time program word is read too
    (spec R2-3), and so is a nested wrapper's run. Round 3: past its depth or
    scan limit it answers a card, never "nothing found" (spec S3-2). The
    reason, or ""."""
    if not patterns:
        return ""
    danger = {c.lower() for p in patterns for c in p.commands}
    flagged = [p for p in patterns if p.flags]
    budget = _BURIED_SCAN_CAP
    for name, args in pairs:
        start = _scan_start(_normalize_command_name(name), args) if name else None
        if start is None:
            continue
        # a gated runner may put its program anywhere after its subcommand
        closes = _normalize_command_name(name) not in _PROGRAM_RUNNERS
        open_slot, after_opt = True, False
        for k in range(start, len(args)):
            word = args[k]
            slot = open_slot
            if closes:
                open_slot, after_opt = _next_slot(word, open_slot, after_opt)
            spaced = any(c.isspace() for c in word)
            base = _normalize_command_name(word)
            if not (spaced or base in danger or base in WRAPPERS or base == "find"
                    or is_dynamic_program(word)):
                continue
            budget -= 1
            if budget < 0 or depth > _BURIED_DEPTH:
                return _BURIED_UNREAD
            why = _payload_reason(word, tuple(args[k + 1:]), patterns, danger, flagged, slot)
            if why:
                return why
            if spaced:
                why = _buried_in_text(word, patterns, depth)
                if why:
                    return why
    return ""


def _buried_in_text(text: str, patterns, depth: int) -> str:
    """A quoted argument read as its own command line (`script -c 'rm -rf ~'`,
    `watch 'xargs cat'`): the danger floor, the always-ask shapes, then the
    backstop again one level down."""
    ast = parse_bash_command(text)
    if ast.parse_failed:
        return _unread_text_reason(text, patterns)
    if has_dangerous_pattern(ast, patterns):
        return _BURIED_DANGER
    try:
        if _hidden_reasons(ast.root):
            return _BURIED_HIDDEN
        inner = collect_cmd_pairs(ast.root)
    except Exception:  # the reader gave up: judge the words (spec S3-2)
        return _unread_text_reason(text, patterns)
    return _buried_danger(inner, patterns, depth + 1)


def _unread_text_reason(text: str, patterns) -> str:
    """A quoted text the parser gave up on (a real syntax error, or a line
    past the parser's own limits: `sh -c '<65 x env> rm -rf ~'`): a card when
    any word, split flat, names a danger program, a wrapper or `find`, or is
    a run-time word followed by a flag-bearing danger match; "" for free text
    (`--title 'fix (x'`), as before (spec S3-2)."""
    danger = {c.lower() for p in patterns for c in p.commands}
    flagged = [p for p in patterns if p.flags]
    words = [w for w in _FLAT_SPLIT.split(text) if w]
    dynamic = 0
    for k, w in enumerate(words):
        base = _normalize_command_name(w)
        if base in danger or base in WRAPPERS or base == "find":
            return _BURIED_UNREAD
        if is_dynamic_program(w):
            dynamic += 1
            if dynamic > _BURIED_SCAN_CAP or _payload_reason(
                    w, tuple(words[k + 1:]), patterns, danger, flagged) == _BURIED_RUNTIME:
                return _BURIED_UNREAD
    return ""


def _hidden_reasons(root: BashNode) -> list[str]:
    """Why a card on *root* must be bypass-proof (empty when it need not be)."""
    reasons: list[str] = _run_reasons(root)
    hidden_program = False
    hidden_write = False
    for n, hidden, _down in walk_context(root):
        if not hidden:
            continue
        if isinstance(n, CommandNode) and n.command:
            if any(nm not in _READ_ONLY_BASH_COMMANDS for nm in _pair_names(n)):
                hidden_program = True
        elif isinstance(n, RedirectNode) and n.op in _WRITE_REDIR_OPS:
            hidden_write = True
    if hidden_program:
        # Name the cause the user can see: text run as code (eval, alias,
        # trap, `sh -c`) or a substitution; an unattributed hit keeps the
        # substitution wording.
        code = {n.kind in (KIND_EVAL, KIND_ALIAS) for n in _hiding_nodes_with_programs(root)}
        if True in code:
            reasons.append("it runs text as code that holds a command other than a plain lookup")
        if False in code or not code:
            reasons.append("it runs a command hidden inside a substitution")
    if hidden_write:
        reasons.append("it writes a file from inside a substitution")
    if any(is_dynamic_program(w) for w in _program_words(root)):
        reasons.append("the program it runs is worked out only when it runs")
    if any(is_script_interpreter(nm) for _h, names in _heredoc_consumers(root) for nm in names):
        reasons.append("it feeds inline text to a program that runs it as code")
    return reasons


# ---------------------------------------------------------------------------
# The classification
# ---------------------------------------------------------------------------

class Verdict(NamedTuple):
    auto: bool          # True = run without a card (SAFE_AUTO); False = card
    reason: str
    never_auto: bool    # only meaningful when auto is False


def classify_command_names(root: BashNode, pairs, danger_patterns=()) -> Verdict:
    """The last step of bash classification, after the danger floor, the
    parse-failure card, the nested-launcher floor and the zero-command card
    have all passed. *pairs* is ``collect_cmd_pairs(root)``; *danger_patterns*
    is the engine's danger catalogue, for the unknown-wrapper backstop."""
    # A transparent wrapper (env, time, eval ...) is not judged itself: every
    # program it runs is a pair of its own (permsafe-B).
    names = [_normalize_command_name(n) for n, _args in pairs
             if n and _normalize_command_name(n) not in TRANSPARENT_WRAPPERS]
    reasons = _hidden_reasons(root)
    buried = _buried_danger(pairs, danger_patterns)
    if buried:
        reasons.append(buried)
    never_auto = bool(reasons)
    why = f" -- {'; '.join(reasons)}, so it always asks first" if reasons else ""

    gated = sorted({n for n in names if n in _ASK_USER_BASH_COMMANDS})
    if gated:
        return Verdict(False, f"bash invokes gated command(s): {gated}{why}", never_auto)

    if _ast_has_write_redirect(root):
        return Verdict(False, f"bash command performs a write redirect -- defer{why}",
                       never_auto)

    if never_auto:
        # Read-only names, but something the reader cannot see decides what
        # runs (a PATH= prefix, find -delete, a sourced file): ask, always.
        return Verdict(False, f"bash command{why}", True)

    if all(n in _READ_ONLY_BASH_COMMANDS for n in names):
        by_path = [w for w in _program_words(root) if w and is_explicit_program_path(w)]
        if by_path:
            return Verdict(
                False,
                f"bash runs a program from a file path ({by_path[0]!r}); the file "
                "there may not be the system command it is named after, so it "
                "always asks first",
                True,
            )
        return Verdict(True, "bash pipeline composed entirely of read-only utilities", False)

    return Verdict(False, f"bash command not recognised as read-only -- defer{why}",
                   never_auto)
