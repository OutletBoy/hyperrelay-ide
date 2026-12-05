"""shell_flag_roles -- WHAT a captured token MEANS, per verb, per flag.

`shell_verb_effects` answers *which verbs bear paths* and *which argument is
which effect class*. This module answers the question underneath it, which
neither of those layers could: **is this token a path at all, and if it is, is
it the verb's TARGET or its SOURCE.**

WHY IT IS A SEPARATE LAYER (and a separate file, §9)
-----------------------------------------------------
`takes_arg` answers *does this flag consume a token*. It never answers *is that
token a path*, and the difference is the whole phantom-argument defect:
`tail -n 5` fabricated `<ws>\\5`, `grep -e /etc/passwd f.txt` fabricated a READ
of a path the command only ever matched against, and `touch -r /etc/passwd
newfile` fabricated a WRITE on a file it reads a timestamp from -- which 0d's
marker floor then correctly refused.

**PATH alone was measurably insufficient.** `touch -r`'s value genuinely IS a
path, so classifying it PATH is right -- and it then inherits the VERB's effect
class, and `touch` writes. So a path carries a DIRECTION. This is the `cp -t`
lesson one step further: `-t` reorders which operand is the target; `-r` changes
ONE operand's class while leaving the verb's alone.

THE FOUR ROLES (ruling packet §2, LA-ratified 2026-08-02)
----------------------------------------------------------
    PATH-WRITE   capture as the verb's writeish class
    PATH-READ    capture as READ, **even on a write verb**
    PATTERN      never capture
    VALUE        never capture

THE FAIL DIRECTION, RATIFIED AND STATED RATHER THAN BURIED
------------------------------------------------------------
An UNCLASSIFIED token is NOT a path. A flag whose role we have not declared
stops fabricating; the cost is that a genuinely path-valued flag we have not
declared is **missed**. That is the underclaim direction, chosen because on the
read side a fabricated refusal names a path the user never typed -- the worse of
the two failures.

**It is a real trade, and it decays without its enforcer.** Absence is exactly
what this direction makes silent, so the declarations below ship with
`tests/sprint_epic_e2/test_flag_role_coverage_enforcer.py`, which re-derives
every roster from the code AND from each tool's own `--help` at test time and
fails on ABSENCE, by name (ADR-072). The two land together or not at all.

SCOPE -- BASH ONLY, and the gate is the WALK, not the verb spelling
---------------------------------------------------------------------
These are GNU getopt spellings. The same verb names arrive from the PowerShell
walk carrying a different grammar entirely -- measured, `Get-Alias cp` is
`Copy-Item`, and a single-dash token there is one whole parameter NAME with no
bundling. `shell_ps_grammar` is that grammar. Keying this table to the verb name
and applying it in both walks would be the R2 defect wearing a new label, so the
caller threads the WALK down and only the bash branch consults this module.

ORACLE PROVENANCE (ADR-022 -- our own code is never the oracle)
----------------------------------------------------------------
Every arity below is the tool's own `--help`, harvested on 2026-08-02 under
git-bash, and every arity whose direction could eat a real file was additionally
confirmed BY EXECUTION -- `--help` gives one axis and structurally hides the
other. The `--help` half is re-derived at test time, so this comment is a record
of how the values got here and not the thing keeping them true.

    $ grep -C foo f.txt   -> "invalid context length argument"  (-C ATE foo)
    $ sort -C f.txt       -> rc=0, f.txt checked                 (-C ate nothing)
    $ sort -T f.txt / -S f.txt / tail -s f.txt / touch -d f / od -A f
                          -> each consumed its operand
    $ od -w f.txt         -> dumped f.txt   (-w's argument is ATTACHED-only)
    $ touch -r ref made   -> ref's mtime and size byte-identical afterwards
    $ sort -o out.txt f.txt -> out.txt written
"""
from __future__ import annotations

#: The four roles. Public names: the tests, and any future consumer, must be
#: able to say `PATH_READ` rather than restate the string.
PATH_WRITE = "PATH-WRITE"
PATH_READ = "PATH-READ"
PATTERN = "PATTERN"
VALUE = "VALUE"

ROLES = frozenset({PATH_WRITE, PATH_READ, PATTERN, VALUE})

#: The roles that produce an effect. Everything else is consumed and dropped.
PATH_ROLES = frozenset({PATH_WRITE, PATH_READ})


#: verb -> flag spelling -> role.
#:
#: MEMBERSHIP IS THE ARITY AXIS: a flag listed here CONSUMES a token. A flag not
#: listed takes no argument, which is why declaring one wrongly is dangerous in
#: BOTH directions -- over-declare and a real file operand is eaten, under-
#: declare and its value falls through as a phantom path. Both directions are
#: pinned by the enforcer against the tool's own `--help`.
#:
#: Short options are single letters; long options carry their `--`. They are the
#: same option and a rule asks for both, because `grep -f FILE` and
#: `grep --file=FILE` are one instruction that must not need two declarations
#: that could disagree.
_VERB_FLAG_ROLES: dict[str, dict[str, str]] = {
    # grep --help:  -e, --regexp=PATTERN   use PATTERN for matching
    #               -f, --file=FILE        obtain PATTERN from FILE
    #               --exclude-from=FILE    skip files matching any file pattern
    #                                      from FILE
    # `--include` / `--exclude` / `--exclude-dir` take a GLOB, not a path: their
    # value names a shape, and resolving a shape produces a location nobody
    # asked for. PATTERN, deliberately, not PATH-READ.
    "grep": {
        "e": PATTERN, "--regexp": PATTERN,
        "f": PATH_READ, "--file": PATH_READ,
        "--exclude-from": PATH_READ,
        "--include": PATTERN, "--exclude": PATTERN, "--exclude-dir": PATTERN,
        "m": VALUE, "--max-count": VALUE,
        "d": VALUE, "--directories": VALUE,
        "D": VALUE, "--devices": VALUE,
        "A": VALUE, "--after-context": VALUE,
        "B": VALUE, "--before-context": VALUE,
        "C": VALUE, "--context": VALUE,
        "--label": VALUE, "--binary-files": VALUE,
        "--color": VALUE, "--colour": VALUE,
    },
    # tail --help:  -n, --lines=[+]NUM   -c, --bytes=[+]NUM
    #               -f, --follow[={name|descriptor}]     <- OPTIONAL, see below
    "tail": {
        "n": VALUE, "--lines": VALUE,
        "c": VALUE, "--bytes": VALUE,
        "s": VALUE, "--sleep-interval": VALUE,
        "f": VALUE, "--follow": VALUE,
        "--max-unchanged-stats": VALUE, "--pid": VALUE,
    },
    "head": {"n": VALUE, "--lines": VALUE, "c": VALUE, "--bytes": VALUE},
    # sort --help:  -o, --output=FILE            write result to FILE
    #               -T, --temporary-directory=DIR use DIR for temporaries
    #               --files0-from=F              read input from the files ...
    #               --random-source=FILE         get random bytes from FILE
    # `-o` and `-T` are the DIRECTION axis seen from the other side: sort is a
    # read verb and these two are real writes.
    "sort": {
        "o": PATH_WRITE, "--output": PATH_WRITE,
        "T": PATH_WRITE, "--temporary-directory": PATH_WRITE,
        "--files0-from": PATH_READ, "--random-source": PATH_READ,
        "k": VALUE, "--key": VALUE,
        "t": VALUE, "--field-separator": VALUE,
        "S": VALUE, "--buffer-size": VALUE,
        "c": VALUE, "C": VALUE, "--check": VALUE,
        "--batch-size": VALUE, "--compress-program": VALUE,
        "--parallel": VALUE, "--sort": VALUE,
    },
    "uniq": {
        "f": VALUE, "--skip-fields": VALUE,
        "s": VALUE, "--skip-chars": VALUE,
        "w": VALUE, "--check-chars": VALUE,
        "--all-repeated": VALUE, "--group": VALUE,
    },
    # wc --help:  --files0-from=F   read input from the files specified by
    #                               NUL-terminated names in file F
    "wc": {"--files0-from": PATH_READ},
    "cat": {},
    "od": {
        "A": VALUE, "--address-radix": VALUE,
        "j": VALUE, "--skip-bytes": VALUE,
        "N": VALUE, "--read-bytes": VALUE,
        "S": VALUE, "--strings": VALUE,
        "t": VALUE, "--format": VALUE,
        "w": VALUE, "--width": VALUE,
        "--endian": VALUE,
    },
    # touch --help: -r, --reference=FILE  use this file's times instead of
    #                                     current time
    # THE T4a ROW. `touch` is a write verb and this one operand is a READ.
    # Declared as a ROLE on the flag, so every spelling the tool documents --
    # `-r`, `--reference=F`, `--reference F` -- inherits it from one place.
    "touch": {
        "r": PATH_READ, "--reference": PATH_READ,
        "d": VALUE, "--date": VALUE,
        "t": VALUE, "--time": VALUE,
    },
    "tee": {"--output-error": VALUE},
    "rm": {"--interactive": VALUE, "--preserve-root": VALUE},
    "rmdir": {},
    # cp / mv / install --help:
    #   -S, --suffix=SUFFIX            -t, --target-directory=DIRECTORY
    #   -g, --group=GROUP  -m, --mode=MODE  -o, --owner=OWNER   (install)
    # `-t`'s role is PATH-WRITE, but the flag ALSO reorders which operands are
    # sources -- a grammar rule no per-flag role can express. The src/dest
    # branch of `_pairs_to_effects` owns that inversion and emits this operand
    # itself; the enforcer pins that no OTHER path-valued flag joins these verbs
    # unnoticed, because that one would have no emitter at all.
    "cp": {
        "t": PATH_WRITE, "--target-directory": PATH_WRITE,
        "S": VALUE, "--suffix": VALUE,
        "--no-preserve": VALUE, "--sparse": VALUE,
        "--backup": VALUE, "--context": VALUE,
        "--preserve": VALUE, "--reflink": VALUE,
    },
    "mv": {
        "t": PATH_WRITE, "--target-directory": PATH_WRITE,
        "S": VALUE, "--suffix": VALUE, "--backup": VALUE,
    },
    "install": {
        "t": PATH_WRITE, "--target-directory": PATH_WRITE,
        "S": VALUE, "--suffix": VALUE,
        "g": VALUE, "--group": VALUE,
        "m": VALUE, "--mode": VALUE,
        "o": VALUE, "--owner": VALUE,
        "--strip-program": VALUE, "--backup": VALUE, "--context": VALUE,
    },
    # sed --help:  -e script, --expression=script
    #              -f script-file, --file=script-file
    #              -i[SUFFIX], --in-place[=SUFFIX]    -l N, --line-length=N
    "sed": {
        "e": PATTERN, "--expression": PATTERN,
        "f": PATH_READ, "--file": PATH_READ,
        "l": VALUE, "--line-length": VALUE,
        "i": VALUE, "--in-place": VALUE,
    },
    # --- 0g, GNU coreutils 8.32 -------------------------------------------
    #
    # THE `--reference=` FAMILY IS THE `touch -r` PHANTOM CLASS AGAIN
    # (ADR-073). Four of these verbs carry it, and every one of them WRITES,
    # so an undeclared `--reference` value would inherit the VERB's class and
    # be emitted as a write on a file the command only reads the mode/owner/
    # size of. With a marker path as RFILE that fabricated write is a silent
    # and total refusal. `touch --reference` -> PATH-READ is the ratified
    # precedent this follows, not a fresh call; `shred --random-source` takes
    # `sort --random-source`'s, likewise already sealed.
    # FOUR OF THESE ROWS WERE CORRECTED BY THE ENFORCER, NOT BY THE PLAN, and
    # the corrections run in both dangerous directions -- which is the whole
    # argument for harvesting instead of transcribing:
    #   under-declared  `--context` (mkdir/mkfifo/mknod) and `--remove` (shred)
    #                   were absent from the plan's table; their values would
    #                   have fallen through as phantom positionals.
    #   OVER-declared   `-o, --io-blocks` was listed for truncate as if it took
    #                   a value. It does not -- and an over-declared flag EATS
    #                   THE OPERAND AFTER IT, so `truncate -s 0 -o f.txt` would
    #                   have consumed the real file and emitted no write at all.
    # `--context=CTX` (an SELinux/SMACK security context) and `--remove=HOW`
    # (unlink/wipe/wipesync) name a setting, never a filesystem location, so
    # both are VALUE. Wrong-in-that-direction costs a MISSED path, which is the
    # module's ratified fail direction; PATH-* would fabricate one.
    "chmod":    {"--reference": PATH_READ},
    "chown":    {"--reference": PATH_READ, "--from": VALUE},
    "chgrp":    {"--reference": PATH_READ},
    "mkdir":    {"m": VALUE, "--mode": VALUE, "--context": VALUE},
    "mkfifo":   {"m": VALUE, "--mode": VALUE, "--context": VALUE},
    "mknod":    {"m": VALUE, "--mode": VALUE, "--context": VALUE},
    "shred":    {"--random-source": PATH_READ,
                 "n": VALUE, "--iterations": VALUE,
                 "s": VALUE, "--size": VALUE,
                 "--remove": VALUE},
    "truncate": {"r": PATH_READ, "--reference": PATH_READ,
                 "s": VALUE, "--size": VALUE},
    # 0g, ch 12. `ln -t DIR` is the ADR-073 Rider 3 `-t` inversion on a third
    # verb, and it is INHERITED rather than newly decided: `cp`, `mv` and
    # `install` already declare exactly this shape, and the src/dest branch
    # keys the inversion to the DECOMPOSED FLAG rather than to a hardcoded
    # {cp, mv} -- its own comment says "`ln` inherits it free the day it is
    # mapped". This is that day, so the behaviour is verified against how
    # those three already declare it, not inferred afresh.
    # `--backup[=CONTROL]` is the enforcer's correction, and `cp` and `mv`
    # already carry the identical declaration -- CONTROL is a backup-method
    # word, never a path.
    "ln":   {"t": PATH_WRITE, "--target-directory": PATH_WRITE,
             "S": VALUE, "--suffix": VALUE, "--backup": VALUE},
    "link": {},   # takes no options at all
    # 0g, ch 12. `Usage: unlink FILE` -- no options whatsoever. An EMPTY DICT,
    # not membership of the unmeasured-grammar set: "this verb's grammar is
    # known, and it is none" is a different fact from "nobody could measure
    # it", and only the first one stays true when someone re-checks.
    "unlink": {},
}


#: The SECOND axis, declared separately because it fails in its own direction:
#: an OPTIONAL argument is taken ONLY from the attached remainder, never from
#: the next argv element. Measured -- `sed -i .bak 's/x/y/' f` errors with
#: ``unknown command: `.'`` and changes nothing, while `sort -c f.txt` really
#: checks f.txt. Treating either as mandatory would EAT A REAL FILE, which is
#: the loss direction the whole slice exists to avoid, so the two axes are kept
#: apart rather than collapsed into one "takes an argument" set.
_VERB_OPTIONAL_FLAGS: dict[str, frozenset[str]] = {
    "grep": frozenset({"--color", "--colour"}),
    "tail": frozenset({"f", "--follow"}),
    "sort": frozenset({"c", "C", "--check"}),
    "uniq": frozenset({"--all-repeated", "--group"}),
    "od": frozenset({"w", "--strings", "--width"}),
    "tee": frozenset({"--output-error"}),
    "rm": frozenset({"--interactive", "--preserve-root"}),
    "cp": frozenset({"--backup", "--context", "--preserve", "--reflink"}),
    "mv": frozenset({"--backup"}),
    "install": frozenset({"--backup", "--context"}),
    "sed": frozenset({"i", "--in-place"}),
    # 0g. Both spellings are documented `[=VALUE]`, so the value is taken from
    # the ATTACHED remainder only -- `mkdir --context d` must create `d`, not
    # read `d` as the context and create nothing.
    "mkdir": frozenset({"--context"}),
    "mkfifo": frozenset({"--context"}),
    "mknod": frozenset({"--context"}),
    "shred": frozenset({"--remove"}),
    "ln": frozenset({"--backup"}),
}


#: The THIRD axis: flags that SUPPLY the pattern/script, which is what frees
#: every bare positional to be a FILE.
#:
#: This is why the positional rule is CONDITIONAL. `grep foo f.txt` searches for
#: `foo`, so the first positional is a pattern -- but `grep -e foo f.txt` and
#: `grep -f pats.txt f.txt` both print `hello foo world`, so `f.txt` really IS
#: searched and must still emit. An unconditional rule would classify a real
#: file as PATTERN and silently DROP the read, and the ratified fail direction
#: makes that loss invisible: the coverage enforcer fails on ABSENCE FROM THE
#: ROSTER, never on a WRONG ROLE assigned to a token that is in it.
#:
#: `sed` is in the same class, not a special case: `-e SCRIPT` / `-f
#: SCRIPT-FILE` do the identical job, which is why both verbs read this one
#: declaration instead of carrying a copy each.
_VERB_PATTERN_SUPPLYING_FLAGS: dict[str, frozenset[str]] = {
    "grep": frozenset({"e", "--regexp", "f", "--file"}),
    "sed": frozenset({"e", "--expression", "f", "--file"}),
}

#: DERIVED, never listed: a verb's first bare positional is a pattern exactly
#: when the verb has flags that could have supplied one instead. One fact, one
#: declaration; the two cannot disagree.
_VERB_FIRST_POSITIONAL_IS_PATTERN = frozenset(_VERB_PATTERN_SUPPLYING_FLAGS)


# --- derivations (the arity sets every caller passes to `_scan_options`) ------
#
# FUNCTIONS, not module constants, and that is load-bearing: the enforcer proves
# the derivation is LIVE by injecting a novel flag into the table at test time
# and asserting the answer moves. A set frozen at import would be a restatement
# wearing a derivation's clothes -- it would pass that check by accident on the
# day it was written and drift silently afterwards.


def short_required(verb: str) -> frozenset[str]:
    """Single-letter options of *verb* whose argument is MANDATORY."""
    roles = _VERB_FLAG_ROLES.get(verb, {})
    optional = _VERB_OPTIONAL_FLAGS.get(verb, frozenset())
    return frozenset(f for f in roles if len(f) == 1 and f not in optional)


def short_optional(verb: str) -> frozenset[str]:
    """Single-letter options of *verb* whose argument is ATTACHED-ONLY."""
    roles = _VERB_FLAG_ROLES.get(verb, {})
    return frozenset(f for f in _VERB_OPTIONAL_FLAGS.get(verb, frozenset())
                     if len(f) == 1 and f in roles)


def long_required(verb: str) -> frozenset[str]:
    """``--name`` options of *verb* that consume the NEXT argv element when
    written detached.

    Measured, and not an edge case: `touch --reference ref.txt made.txt` really
    creates `made.txt`, and `grep --regexp foo f.txt` really searches. Before
    this set existed, a detached long option left its value bound positionally
    -- the same phantom the short forms produced, one spelling over.
    """
    roles = _VERB_FLAG_ROLES.get(verb, {})
    optional = _VERB_OPTIONAL_FLAGS.get(verb, frozenset())
    return frozenset(f for f in roles if f.startswith("--") and f not in optional)


def role_of(verb: str, flag: str) -> str | None:
    """*flag*'s declared role for *verb*, or None when it is not declared.

    None is the ratified fail direction speaking: an unclassified token is not a
    path, so the caller emits nothing for it.
    """
    return _VERB_FLAG_ROLES.get(verb, {}).get(flag)


def supplies_the_pattern(verb: str, flags) -> bool:
    """True when *flags* already carry the pattern, so every bare positional of
    *verb* is a FILE."""
    return any(f in flags for f in _VERB_PATTERN_SUPPLYING_FLAGS.get(verb, ()))


# --- who is deliberately ABSENT from the table above, and why ------------------
#
# The complement of `_VERB_FLAG_ROLES` is part of its contract: a verb with no
# entry has to appear here, with its reason, or the coverage enforcer fails by
# name. That is what the ratified fail direction demands -- an undeclared verb's
# path-valued flags would simply stop emitting, and nothing else would notice.

#: Verbs whose flag values' meaning depends on the OPERATION MODE, so no static
#: per-flag role can express it -- `tar -f` is the archive to READ under `-x`
#: and the archive to WRITE under `-c`. `_grammar_verb_plan` owns their
#: classification and `_TAR_ARG_TAKING` is pinned by its own test.
_VERBS_WITH_OWN_GRAMMAR = frozenset({"tar"})

#: PowerShell / cmd.exe spellings. Their grammar is NOT GNU -- a single-dash
#: token there is one whole parameter NAME with no bundling -- so applying the
#: role table to them would be the R2 defect wearing a new label. The bash walk
#: never sees them as GNU binaries and the PowerShell walk routes the
#: copy/move family through `shell_ps_grammar`; the rest keep today's behaviour,
#: which is a NAMED gap and not a silent one (see the guide's LIMITS).
_VERBS_WITH_NON_GNU_SPELLING = frozenset({
    "type", "get-content", "gc", "set-content", "sc", "out-file",
    "del", "erase", "remove-item", "ri", "rd",
    "copy", "copy-item", "move", "move-item",
})

#: Verbs whose flag grammar is UNMEASURED here: no GNU-format `--help` was
#: reachable on the authoring box, so nothing was declared for them. Guessing a
#: roster from memory is exactly what the oracle rules forbid, so they keep
#: today's behaviour and say so. `xxd` and `less` print their own help format;
#: `more` and `strings` produced no GNU help at all.
_VERBS_WITH_UNMEASURED_FLAG_GRAMMAR = frozenset({"xxd", "less", "more", "strings"})
