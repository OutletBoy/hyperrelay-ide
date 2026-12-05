"""shell_verb_effects -- the VERB layer of shell effect extraction (§9 extraction
from `effects.py`, slice 0d task 8).

`effects.py` keeps the PATH layer (``Effect``/``EffectSet``, ``_canon`` and its
drive/mount translation, the redirect walks, ``resolve_effects``). This module
keeps the VERB layer: which verbs bear paths, which argument of a verb is which
effect class, and the option grammar needed to answer that.

Single responsibility, and the split is along a real seam: nothing here resolves
a path (it delegates to ``_canon``) and nothing in the path layer knows a verb.

``shell_flag_roles`` is the layer BELOW this one and answers the question neither
of the other two could: is a captured token a path at all, and if it is, is it
the verb's TARGET or its SOURCE. That module holds the declarations; this one
applies them (``_decompose`` + ``_role_entries``) on the BASH walk only -- the
PowerShell walk's grammar is ``shell_ps_grammar``'s, not GNU's.

Import direction, DELIBERATE and one-way: this module imports ``Effect`` and
``_canon`` from ``effects`` at load; ``effects`` imports THIS module lazily,
inside ``_resolve_shell``. Reversing either half would create the same
partial-init cycle ``effects``' own module docstring documents.
"""
from __future__ import annotations

import re as _re

from server.engine_rebuild.confinement import effects as _effects
from server.engine_rebuild.confinement.effects import Effect
from server.engine_rebuild.confinement import shell_flag_roles as _roles
from server.engine_rebuild.confinement.shell_ps_grammar import (
    bind_path_operands as _ps_bind_path_operands,
    bind_src_dest as _ps_bind_src_dest,
)
from server.engine_rebuild.confinement.shell_ps_verbs import (
    ps_delete_cmdlets, ps_write_cmdlets,
)


def _canon(*a, **kw):
    """Late-bound delegate to ``effects._canon``.

    Deliberately NOT ``from effects import _canon``. A direct import binds the
    function OBJECT at load, so a test (or any caller) that substitutes
    ``effects._canon`` would be substituting a name this module no longer reads
    -- two live resolvers, silently disagreeing. Going through the module object
    means there is exactly one ``_canon`` and this layer always calls the current
    one. Caught by ``test_shell_canon_failure_in_verb_path_sets_incomplete``,
    which patches the attribute on ``effects``.
    """
    return _effects._canon(*a, **kw)


# verb -> per-argument effect classes. "R"=read, "W"=write, "D"=delete.
# Verbs outside these sets yield no file effect (noted). Pairs (cp/mv) class the
# LAST arg as WRITE and the leading args by the source verb's class.
_SHELL_READ_VERBS = frozenset({
    "cat", "type", "head", "tail", "less", "more", "wc", "sort", "uniq",
    "grep", "strings", "od", "xxd", "get-content", "gc",
})
_SHELL_WRITE_VERBS = frozenset({
    # pre-0g
    "touch", "tee", "set-content", "sc", "out-file",
    # 0g -- GNU coreutils ch 13 "Changing file attributes"
    "chmod", "chown", "chgrp",
    # 0g -- GNU coreutils ch 12 "Special file types" (creators)
    "mkdir", "mkfifo", "mknod",
    # 0g -- GNU coreutils ch 11 "Basic operations"
    "shred",
    # 0g -- GNU coreutils ch 14, the documented EXCEPTION: "File space usage"
    # is otherwise a read chapter, and truncate is the one member that writes.
    "truncate",
    # 0g DELIBERATELY DOES NOT ADD `dd`, `split`, `csplit` or `patch` here.
    # Measured 2026-08-05 with them added: `split`/`csplit` emit WRITE on the
    # operand they only READ, and `dd if=payload of=/etc/cron.d/x` resolves
    # BOTH `if=`/`of=` tokens as phantom workspace paths while missing the
    # real write entirely -- membership makes the floor LOOK closed on dd
    # while it stays blind. Their writes need an operand-grammar branch
    # (`_grammar_verb_plan`'s class), not a roster line. Full measurement at
    # docs/Master-Project-Guide/rebuild/backend/confinement-bash-write-roster.md
    # and the pin at tests/sprint_epic_e2/test_0g_bash_write_roster.py.
})
_SHELL_DELETE_VERBS = frozenset({
    "rm", "del", "erase", "remove-item", "ri", "rmdir", "rd",
    # 0g -- GNU coreutils ch 12 "Special file types".
    "unlink",
})
_SHELL_SRC_DEST_VERBS = {"cp": "READ", "copy": "READ", "copy-item": "READ",
                         "mv": "DELETE", "move": "DELETE", "move-item": "DELETE",
                         "install": "READ",
                         # 0g -- GNU coreutils ch 12. `ln TARGET LINK_NAME`
                         # reads TARGET and creates LINK_NAME, so the leading
                         # operand is READ exactly as `cp`'s source is.
                         "ln": "READ", "link": "READ"}

#: Verbs whose FILE operands are a WRITE or a READ depending on an in-place
#: flag. `sed` is the member; the collection names the GRAMMAR CLASS so a
#: sibling (`perl -i`, `gsed`) joins by membership rather than by a new branch.
_SHELL_INPLACE_VERBS = frozenset({"sed"})

#: Verbs with an archive grammar: a mandatory MODE letter decides the direction,
#: and a separate flag decides the root the write lands in.
_SHELL_ARCHIVE_VERBS = frozenset({"tar"})

#: `sed --help`, read at source (GNU sed 4.9):
#:   -e script, --expression=script     -f script-file, --file=script-file
#:   -l N, --line-length=N              -i[SUFFIX], --in-place[=SUFFIX]
#: `-i` is the ONLY optional-argument option here and the distinction is
#: load-bearing: measured, `sed -i .bak 's/a/b/' f` errors with
#: ``unknown command: `.'`` and changes nothing, so a detached suffix is not a
#: case to handle -- while `sed -ni.bak ...` really does write f AND f.bak.
#:
#: DERIVED from `shell_flag_roles`, no longer restated here. Both arities were
#: hand-written before the role layer existed, and the two would have had to be
#: kept in step by hand -- the ADR-072 shape one level down from the roster it
#: already governs. The harvested values are IDENTICAL to the letters that stood
#: here, which is the cheapest available evidence that the derivation is right.
_SED_ARG_TAKING = _roles.short_required("sed")
_SED_OPTIONAL_ARG = _roles.short_optional("sed")

#: `tar --help`, read at source (GNU tar 1.35). Every short option documented
#: with an `=VALUE` is listed, because an undeclared one silently turns its
#: operand into a phantom path.
_TAR_ARG_TAKING = frozenset("CFHIKLNTVXbfg")

#: tar's MAIN OPERATION MODE letters, from the same --help section. The mode is
#: MANDATORY -- `tar -f out.tar` errors with "You must specify one of the
#: '-Acdtrux', '--delete' or '--test-label' options" -- so in every VALID tar
#: command the direction is determinable, which is what makes mapping it safe.
_TAR_WRITE_ARCHIVE_MODES = frozenset("cruA")   # create / append / update / catenate
_TAR_EXTRACT_MODES = frozenset("x")
_TAR_READ_ONLY_MODES = frozenset("td")         # list / compare
_TAR_LONG_MODES = {
    "--create": "c", "--append": "r", "--update": "u",
    "--catenate": "A", "--concatenate": "A",
    "--extract": "x", "--get": "x",
    "--list": "t", "--diff": "d", "--compare": "d",
    "--delete": "delete", "--test-label": "t",
}

#: Short options that take an ARGUMENT across the src/dest verbs, unioned from
#: each tool's own `--help` (GNU coreutils 8.32, read at source 2026-08-01).
#:
#: SCOPE, stated because leaving it implicit is what shipped the R2 defect:
#: these are GNU getopt letters and apply ONLY to the BASH walk. The same verb
#: spellings arrive from the PowerShell walk carrying a different grammar --
#: `shell_ps_grammar` is that grammar and its docstring is the measurement.
#:
#:
#:   cp / mv / ln  -S, --suffix=SUFFIX     -t, --target-directory=DIRECTORY
#:   install       -g, --group=GROUP       -m, --mode=MODE
#:                 -o, --owner=OWNER       -S, --suffix=SUFFIX
#:                                         -t, --target-directory=DIRECTORY
#:
#: Declaring these is not decoration. UNDER-declaring is the dangerous
#: direction: with `m` unlisted, `install -m 755 payload /usr/bin/tool` reads
#: `755` as a SOURCE and resolves it as a workspace path -- a phantom effect,
#: which is the confidently-wrong class this epic exists to kill. Pinned against
#: the quoted `--help` lines by test_0d_flag_keyed_target_directory.py.
#:
#: DERIVED as the UNION over the src/dest verbs, no longer the literal
#: `frozenset("Stgmo")`. Kept as a module constant because the sealed 0d test
#: reads it by name; the value it derives to is byte-identical to the literal it
#: replaced, so that test is an independent check on the derivation rather than
#: a casualty of it. Per-verb accuracy lives in `shell_flag_roles` and the
#: branch below asks for it per verb -- `-g/-m/-o` are install's alone.
_SRC_DEST_ARG_TAKING = frozenset().union(
    *(_roles.short_required(v) for v in _SHELL_SRC_DEST_VERBS)
)


# --- substitution honesty over path-bearing tokens ---------------------------
#
# The bash tokenizer now hands us a token's LITERAL VALUE (delimiters stripped,
# adjacent runs concatenated) but performs NO expansion -- `$VAR`, `$(...)` and
# backticks pass through as text. Before the dequote, `cat "C:/tmp/$(whoami).txt"`
# arrived carrying visible quote characters and was obviously not a real path.
# After it, the same command arrives as `C:/tmp/$(whoami).txt`: a CLEAN-LOOKING
# token flowing into the same confidently-wrong resolution. (The BARE form
# already did exactly that, with resolution_incomplete=False -- so the dequote
# widens a live gap while simultaneously making it less visible.) Converting
# visibly-garbled-wrong into invisibly-plausible-wrong is the one direction we
# never trade toward, which is why this flag ships WITH the dequote.
#
# DETECTION ONLY. Nothing here expands anything; the flag routes the command to
# the ADR-056 fail-safe (resolution_incomplete -> a never_auto card at the gate)
# so a human reads it, instead of the analyser resolving a path it cannot know.
#
# SCOPE, stated rather than implied (census standing truth 4): this covers the
# BASH branch. PowerShell's lexer has always stripped its delimiters, so its
# substitution gap is pre-existing and is NOT widened by this slice; it is named
# as a follow-up rather than silently folded in here, because backticks mean
# ESCAPE in PowerShell and not command substitution, so this scanner would be
# reading PS syntax with bash's grammar.
_SUBSTITUTION_RE = _re.compile(
    r"`"                              # `...` command substitution
    r"|\$[({]"                        # $(...) command / $((...)) arithmetic / ${...}
    r"|\$[A-Za-z_][A-Za-z0-9_]*"      # $VAR
    r"|\$[0-9@*#?$!-]"                # $1 $@ $* $# $? $$ $! $-
)

# --- T0: short-option decomposition (the single matcher for every flag rule) --


def _scan_options(args, *, takes_arg=frozenset(), optional_arg=frozenset(),
                  long_takes_arg=frozenset(), operand_indices=None):
    """Decompose an argv tail under GNU getopt semantics.

    Returns ``(flags, operands)``. ``flags`` keys are SINGLE LETTERS for short
    options and the full ``--name`` for long ones; each value is the option's
    operand, or ``None`` when it took none. ``operands`` is the ordered list of
    non-option arguments, with every consumed option operand already removed.

    NO FLAG RULE IN THIS MODULE MAY MATCH A WHOLE TOKEN, and that is a
    measurement rather than a style preference. Oracled with real files on disk
    2026-08-01: ``sed -ni`` and ``sed -ni.bak`` perform real in-place writes,
    ``cp -rt`` and ``cp -vt`` really write into the target directory -- and none
    of those tokens equals, or even starts with, ``-i``/``-t``. A whole-token
    rule misses every one of them, and ``cp -rt`` is an everyday form.

    THE RULE, and each clause carries the observation that fixed it:

    1. ``--`` ends option parsing; the rest are operands (POSIX).
    2. ``--name`` / ``--name=value``, split on the FIRST ``=``. A ``--name`` in
       *long_takes_arg* written WITHOUT ``=`` consumes the next argv element,
       exactly as its short counterpart does. Measured, and not an edge case:
       ``touch --reference ref.txt made.txt`` really creates ``made.txt`` and
       ``grep --regexp foo f.txt`` really searches -- so before this clause a
       detached long option left its value bound positionally, which is the same
       phantom the short forms produced, one spelling over. Options whose
       argument is OPTIONAL are deliberately absent from *long_takes_arg*: bare
       ``--in-place`` must not eat the script that follows it.
    3. A token starting with a single ``-`` and longer than one character is a
       LETTER RUN. Walk its letters in order. **The first letter that takes an
       argument consumes the REMAINDER of the token if that remainder is
       non-empty; otherwise -- and only if the argument is MANDATORY -- it
       consumes the next argv element. The walk stops there either way.**
       Confirmed from a third, non-coreutils tool: ``tar -xfC ar.tar tdest``
       fails with ``tar: C: Cannot open`` because ``f`` ate the remainder "C"
       as the archive name. ``-xfC`` is not "extract, archive, change-dir".
    4. MANDATORY vs OPTIONAL is load-bearing, measured in both directions.
       ``sed --help`` reads ``-i[SUFFIX], --in-place[=SUFFIX]`` -- an optional
       argument is taken ONLY from the attached remainder, which is why
       ``sed -i .bak 's/x/y/' f`` errors with ``unknown command: `.'`` and
       changes nothing, while ``cp -t dest src`` (mandatory) succeeds.
       ``sed -in`` proves the same rule from the other side: it created
       ``q.txtn``, so ``n`` was ``i``'s suffix and never an option of its own.
    5. A lone ``-`` is the stdin operand (``cat -``), not an empty letter run.

    ``operand_indices``, when a list is supplied, is filled with each operand's
    INDEX in *args*, positionally aligned with the returned operands. The verb
    funnel needs it because the per-argument quote provenance
    (``collect_cmd_pairs(..., with_lead_quoted=True)``) is index-keyed, and a
    value list cannot recover an index when two arguments are equal. An
    out-parameter rather than a third return value, so the reading of a call
    site stays ``flags, operands = ...``.

    Never raises: this sits on the permission path, where a malformed argument
    list must degrade rather than crash -- the gate's own posture, whose
    ``except Exception: continue`` around the per-effect secret check says so in
    its own comment ("a single malformed effect path must not crash the gate").
    Cited by SYMBOL: the line number this docstring used to carry, ``:129``, had
    already drifted onto an unrelated comment about the never_auto floor class.
    Non-string arguments are skipped.
    """
    flags: dict[str, str | None] = {}
    operands: list[str] = []
    idx_sink = operand_indices if operand_indices is not None else []
    i, n = 0, len(args)
    while i < n:
        at = i
        tok = args[i]
        i += 1
        if not isinstance(tok, str) or not tok:
            continue
        if tok == "--":
            for j in range(i, n):
                if isinstance(args[j], str):
                    operands.append(args[j])
                    idx_sink.append(j)
            break
        if tok.startswith("--"):
            name, sep, value = tok[2:].partition("=")
            spelling = "--" + name
            if sep:
                flags[spelling] = value
            elif (spelling in long_takes_arg and i < n
                    and isinstance(args[i], str)):
                flags[spelling] = args[i]
                i += 1          # consumed, not left as an operand
            else:
                flags[spelling] = None
            continue
        if not tok.startswith("-") or len(tok) == 1:
            operands.append(tok)
            idx_sink.append(at)
            continue
        for pos in range(1, len(tok)):
            letter = tok[pos]
            mandatory = letter in takes_arg
            if not (mandatory or letter in optional_arg):
                flags.setdefault(letter, None)
                continue
            rest = tok[pos + 1:]
            if rest:
                flags[letter] = rest
            elif mandatory and i < n and isinstance(args[i], str):
                flags[letter] = args[i]
                i += 1          # the operand is consumed, not left as a source
            else:
                flags[letter] = None
            break               # the walk stops at the first argument-taker
    return flags, operands


def _first_flag(flags, *names):
    """The first of *names* present in *flags* with a non-empty operand.

    Short and long spellings of one option are the same option, so a rule asks
    for both and takes whichever the command used -- `cp -t DIR` and
    `cp --target-directory=DIR` are the same instruction and must not need two
    rules that could disagree.
    """
    for name in names:
        value = flags.get(name)
        if value:
            return value
    return None


# --- T1: the ROLE layer applied -- what a captured token MEANS ----------------


def _writeish_class(v: str) -> str:
    """The effect class a PATH-WRITE token takes for *v*.

    Read off the verb's own collection rather than hardcoded to "WRITE": a
    delete verb's writeish class is DELETE, and the packet's wording is "capture
    as the VERB'S writeish class". No such flag exists on a delete verb today,
    which is exactly why the answer is derived -- the day one is declared, it
    lands right without anyone remembering this line.
    """
    return "DELETE" if v in _SHELL_DELETE_VERBS else "WRITE"


def _decompose(v: str, args):
    """`(flags, operands, operand_indices)` for *v* under GNU getopt, using the
    arities `shell_flag_roles` declares for it.

    One call site for the three arity axes, so a verb cannot be decomposed with
    one set here and another there.
    """
    op_idx: list[int] = []
    flags, operands = _scan_options(
        args,
        takes_arg=_roles.short_required(v),
        optional_arg=_roles.short_optional(v),
        long_takes_arg=_roles.long_required(v),
        operand_indices=op_idx,
    )
    return flags, operands, op_idx


def _role_entries(v: str, flags, operands, op_idx, working_dir, operand_class):
    """The resolution plan for one plain path-bearing verb.

    Same `(token, effect_class, base_dir, arg_index_or_None)` entry shape
    `_grammar_verb_plan` returns, so the funnel treats both alike.

    TWO RULES, and each is the answer to a measured failure:

    1. A flag's operand is emitted ONLY for a PATH role, in that role's own
       DIRECTION -- so `touch -r /etc/passwd` yields READ on a write verb, and
       `sort -o out.txt` yields WRITE on a read verb. Everything else (PATTERN,
       VALUE, and anything undeclared) is consumed and dropped: the ratified
       fail direction, where an unclassified token is not a path.
    2. The first bare positional is the PATTERN **only when no pattern-supplying
       flag is present**. With `-e` or `-f` given, every positional is a FILE and
       must still emit -- oracled by execution, `grep -e foo f.txt` prints
       `hello foo world`. Getting this unconditional would silently DROP a real
       read, and the coverage enforcer could not see it: it fails on absence
       from the roster, not on a wrong role assigned to a token that is in it.
    """
    entries: list[tuple[str, str, str, int | None]] = []
    for name, value in flags.items():
        if not value:
            continue
        role = _roles.role_of(v, name)
        if role == _roles.PATH_READ:
            entries.append((value, "READ", working_dir, None))
        elif role == _roles.PATH_WRITE:
            entries.append((value, _writeish_class(v), working_dir, None))
        # PATTERN / VALUE / undeclared -> never captured.

    files, file_idx = operands, op_idx
    if (v in _roles._VERB_FIRST_POSITIONAL_IS_PATTERN
            and not _roles.supplies_the_pattern(v, flags)):
        files, file_idx = operands[1:], op_idx[1:]
    for token, idx in zip(files, file_idx):
        entries.append((token, operand_class, working_dir, idx))
    return entries




# --- flag-keyed verb grammars: sed and tar ------------------------------------
#
# ONE function answers "which tokens does this verb resolve, as what class,
# against which base directory" -- and BOTH the effect funnel and the
# substitution-honesty scan call it. The two cannot drift, because there is no
# second copy of the routing to drift from. That is deliberately unlike the
# older verbs, whose scan MIRRORS the funnel and needs an ADR-072 test to keep
# the mirror honest.


def _grammar_verb_plan(v: str, args, working_dir: str):
    """The resolution plan for a flag-keyed verb.

    Returns ``(entries, notes, members_unreadable)`` where each entry is
    ``(token, effect_class, base_dir, arg_index_or_None)``. ``base_dir`` lets a
    verb relocate its own resolution root (tar's ``-C``); ``arg_index`` is the
    token's position in *args* when it came from a positional, so the caller can
    recover its quote provenance, and ``None`` when it came from a flag operand
    (which never carries any).

    ``members_unreadable`` is the honesty channel: True when the command's real
    targets live INSIDE an archive we cannot open. It maps to
    ``EffectSet.analysis_skipped``, never to ``resolution_incomplete`` -- the
    repl branch already faced this fork and chose the same horn, because
    ``resolution_incomplete`` routes to the ADR-056 never_auto fail-safe and
    would card the command in every mode.

    THE SPLIT IS PER FIELD, NOT PER VERB: `tar -C /etc -xf p.tar` has a
    DECIDABLE write root (/etc) and an UNDECIDABLE member list, so it emits the
    write AND declares the gap. Nothing is guessed and nothing is hidden.
    """
    entries: list[tuple[str, str, str, int | None]] = []
    notes: list[str] = []

    if v in _SHELL_INPLACE_VERBS:
        flags, operands, op_idx = _decompose(v, args)
        # IN-PLACE DETECTION WALKS THE LETTER RUN, never a token prefix. An
        # earlier draft of this slice's plan specified `tok.startswith("-i")`;
        # measured with real files, that misses `sed -ni` and `sed -ni.bak`,
        # BOTH of which rewrite the file. The suffix is ATTACHED-only.
        in_place = "i" in flags or "--in-place" in flags

        # The rest is the SHARED role plan, not a sed-shaped copy of it. `-e
        # SCRIPT` / `-f SCRIPT-FILE` mean the script did not come from the first
        # positional -- the identical grammar `grep -e` / `grep -f` have, which
        # is why both verbs now read ONE declaration instead of carrying a
        # `script_from_flag` each. `-f`'s PATH-READ role emits the script file;
        # `-e`'s PATTERN role drops the script text, which was never a path.
        entries.extend(_role_entries(
            v, flags, operands, op_idx, working_dir,
            "WRITE" if in_place else "READ"))
        return entries, notes, False

    if v in _SHELL_ARCHIVE_VERBS:
        op_idx: list[int] = []
        flags, operands = _scan_options(args, takes_arg=_TAR_ARG_TAKING,
                                        operand_indices=op_idx)
        mode = None
        for letter in flags:
            if len(letter) == 1 and (letter in _TAR_WRITE_ARCHIVE_MODES
                                     or letter in _TAR_EXTRACT_MODES
                                     or letter in _TAR_READ_ONLY_MODES):
                mode = letter
                break
        if mode is None:
            for long_name, resolved in _TAR_LONG_MODES.items():
                if long_name in flags:
                    mode = resolved
                    break
        if mode is None:
            # An INVALID command -- real tar refuses it outright. Claiming an
            # effect for something that will never run would be a fabrication;
            # claiming we analysed it would be the other kind of lie.
            notes.append(
                "tar was given no operation mode, so what it would do is not "
                "determinable -- treated as unanalysed"
            )
            return entries, notes, True

        archive = _first_flag(flags, "f", "--file")
        change_dir = _first_flag(flags, "C", "--directory")

        if mode in _TAR_EXTRACT_MODES:
            # The extraction ROOT is decidable, and it is the whole point:
            # `tar -C /etc -xf payload.tar` writes into /etc. Without `-C` the
            # root is the working directory, spelled "." so it goes through the
            # same resolver as every other token rather than a second path.
            entries.append((change_dir if change_dir else ".", "WRITE",
                            working_dir, None))
            if archive:
                entries.append((archive, "READ", working_dir, None))
            # Positionals here are MEMBER selectors inside the archive, not host
            # paths -- resolving them would emit confidently-wrong effects.
            notes.append(
                "the files this archive would write are inside it and cannot be "
                "read from here -- only the extraction root is resolved"
            )
            return entries, notes, True

        if mode == "delete":
            if archive:
                entries.append((archive, "WRITE", working_dir, None))
            notes.append(
                "which members an archive delete would remove is inside it and "
                "cannot be read from here -- only the archive itself is resolved"
            )
            return entries, notes, True

        # create / append / update / catenate / compare: the OPERANDS are real
        # host paths -- but only while tar stays in the working directory.
        #
        # `-C` here is a CHDIR, and honouring it faithfully would mean replaying
        # the shell's own directory semantics on a base we may have deliberately
        # declined to resolve (a rooted driveless `-C /etc` is returned
        # as-written under posix_shell, and joining a relative operand onto it
        # would invent exactly the location that whole mechanism exists to stop
        # inventing). So the operands are declared unanalysed rather than
        # resolved against a base we would have to guess at.
        if archive:
            cls = "WRITE" if mode in _TAR_WRITE_ARCHIVE_MODES else "READ"
            entries.append((archive, cls, working_dir, None))
        if change_dir and operands:
            notes.append(
                f"tar changes directory to {change_dir!r} first, so where its "
                "remaining operands point is decided there -- not resolved here"
            )
            return entries, notes, True
        for token, idx in zip(operands, op_idx):
            entries.append((token, "READ", working_dir, idx))
        return entries, notes, False

    return entries, notes, False


#: The verb collections `_pairs_to_effects` routes through `_args_to_effects`.
#: Named here so the honesty scan and the effect funnel cannot drift apart in
#: WHICH verbs they consider path-bearing, and so the ADR-072 coverage test can
#: derive the roster at test time and fail on ABSENCE rather than restate it.
_PATH_BEARING_VERB_SETS = (_SHELL_READ_VERBS, _SHELL_WRITE_VERBS, _SHELL_DELETE_VERBS,
                           _SHELL_INPLACE_VERBS, _SHELL_ARCHIVE_VERBS)


def _path_bearing_args(pairs, *, powershell: bool = False) -> list[str]:
    """The arg tokens `_pairs_to_effects` will hand to `_canon` AS PATHS.

    Mirrors that function's routing deliberately rather than modifying it: the
    argument/redirect extraction contract is frozen for this slice, so the scan
    runs ALONGSIDE the funnel, never inside it. Kept honest by
    `test_shell_token_dequote_surfaces.py`'s coverage test, which derives the
    verb roster from the module's own sets at test time.

    ``powershell`` is `_pairs_to_effects`' walk discriminator, threaded here
    even though today's only caller is the bash branch. Correct-by-construction
    rather than correct-by-comment: the day this scan is wired to the PowerShell
    walk it reads that walk's grammar instead of re-committing the R2 defect.
    """
    out: list[str] = []
    for pair in pairs:
        # Indexed, not unpacked: the bash walk now hands this funnel 3-element
        # pairs (the third is per-argument quote provenance, irrelevant to a
        # substitution scan), while the PowerShell walk still hands it 2.
        verb, args = pair[0], pair[1]
        v = verb.lower()
        if v in _SHELL_INPLACE_VERBS or v in _SHELL_ARCHIVE_VERBS:
            # NOT a mirror: the SAME plan function the funnel consumes. So the
            # scan sees exactly the tokens that get resolved -- no more (sed's
            # script operand is not a path and must not card a `sed '$d' f`) and
            # no fewer.
            entries, _n, _skipped = _grammar_verb_plan(v, args, "")
            candidates = [token for token, _c, _b, _i in entries]
        elif v in _SHELL_SRC_DEST_VERBS and powershell:
            sources, destination, _n = _ps_bind_src_dest(args)
            candidates = list(sources)
            if destination is not None:
                candidates.append(destination)
        elif v in _SHELL_SRC_DEST_VERBS:
            # The SAME decomposition the funnel uses, so the mirror cannot drift
            # from it: with `-t` present the flag's operand is a resolved path
            # too, and a flag's own operand (`cp -S .bak a b`) is not.
            flags, operands, _idx = _decompose(v, args)
            target_dir = _first_flag(flags, "t", "--target-directory")
            candidates = list(operands)
            if target_dir is not None:
                candidates.append(target_dir)
        elif any(v in s for s in _PATH_BEARING_VERB_SETS):
            if powershell:
                candidates = list(args)
            else:
                # NOT a mirror either, for the same reason as the branch above:
                # the SAME role plan the funnel consumes. A token this slice
                # stopped resolving (a `grep` pattern, a `tail -n` value) is no
                # longer scanned for substitutions -- correctly, because nothing
                # resolves it any more, so there is no confidently-wrong path to
                # be honest about.
                flags, operands, op_idx = _decompose(v, args)
                candidates = [
                    token for token, _c, _b, _i in _role_entries(
                        v, flags, operands, op_idx, "", "READ")
                ]
        else:
            continue        # no file effect is emitted, so nothing is resolved wrong
        out.extend(a for a in candidates if isinstance(a, str) and _looks_like_path(a))
    return out


def _note_unexpanded_substitutions(tokens, notes) -> bool:
    """Flag every path-bearing token still carrying substitution syntax.

    Returns True if any did (the caller ORs it into `incomplete`). Appends one
    card-reader-facing note per offending token, matching the disclose-the-path
    precedent of `_canon`'s failure note.

    KNOWN OVER-APPROXIMATION, recorded because it is a real cost and not a
    rounding error: a token written in SINGLE quotes is literal to bash
    (`cat '$HOME/x'` reads a file actually named `$HOME/x`, and our computed
    path is then exactly right), but once the value is dequoted it is
    indistinguishable from the expandable form -- a token value carries no
    quoted-span mask. Such a command therefore cards when it did not need to.
    Here that only ADDS a card (ADR-056). In the parser the same gap HID live
    spans (permsafe-A addendum 2); it now takes the tokenizer's recorded spans.
    """
    flagged = False
    for tok in tokens:
        if _SUBSTITUTION_RE.search(tok):
            flagged = True
            notes.append(
                f"path contains an unexpanded substitution, so its real target "
                f"is not knowable in advance: {tok!r} -- asking instead of auto-running"
            )
    return flagged


def _looks_like_path(a: str) -> bool:
    """Secret-hardened flag-vs-path disambiguation (plan scope boundary 2):
    a leading-slash arg IS a path when it has a second slash or length > 3
    (/etc/passwd, /c/Users/x, /tmp -> paths; /s /q /f cmd flags -> not).
    Under-extraction is now confined to <=3-char tokens, which cannot be
    secret paths. Leading-dash args stay flags (GNU convention)."""
    if not a or a.startswith("-"):
        return False
    if a.startswith("/"):
        return ("/" in a[1:]) or (len(a) > 3)
    return True


def _args_to_effects(args, cls, working_dir, effects, notes, *,
                     posix_shell: bool = False, lead_quoted=()) -> bool:
    """Extract file effects for one verb's args. Returns True if any path FAILED
    to canonicalise -- a canon failure in the SHELL path is a fail-safe anomaly
    (R1 gap 3), consistent with the file-tool / move paths that already flip
    resolution_incomplete on a `_canon` None. The caller ORs the result in.

    ``posix_shell`` rides through to ``_canon`` unchanged; see its docstring for
    why it is opt-in and why the PowerShell walk does NOT set it.

    ``lead_quoted`` is the per-argument quote provenance, POSITIONALLY ALIGNED
    with *args*. It is indexed rather than zipped so a short (or empty) sequence
    degrades to False -- today's expansion behaviour -- instead of silently
    truncating the argument loop and dropping effects."""
    canon_failed = False
    for idx, a in enumerate(args):
        if not _looks_like_path(a):
            if a and a.startswith("/"):
                notes.append(f"treated as flag (short, no second slash): {a!r}")
            continue
        canon, err = _canon(a, working_dir, posix_shell=posix_shell,
                            lead_quoted=bool(lead_quoted[idx]) if idx < len(lead_quoted) else False)
        if canon is None:
            notes.append(err)
            canon_failed = True
            continue
        if err:
            notes.append(err)
        if "*" in a or "?" in a:
            notes.append(f"wildcard target: {a!r}")   # family contract rule 5
        effects.append(Effect(canon, cls, "shell_extraction"))
    return canon_failed


def _pairs_to_effects(pairs, working_dir, effects, notes, *,
                      posix_shell: bool = False, powershell: bool = False,
                      skipped=None) -> bool:
    """Map ``(verb, args)`` pairs through the enumerated verb table to file
    effects. Shared by the bash walk and the PowerShell walk -- both produce the
    same ``(cmd_name, args_tuple)`` pair shape (bash via ``collect_cmd_pairs``, PS
    via ``ps_command_pairs``), so ONE verb-classification funnel serves both. The
    verb maps already carry PS cmdlet aliases (get-content, remove-item, ...).
    Returns True if any path failed to canonicalise (R1 gap 3 fail-safe).

    A pair may carry a THIRD element -- per-argument leading-character quote
    provenance, supplied only by the bash walk via
    ``collect_cmd_pairs(..., with_lead_quoted=True)``. Read defensively by
    length rather than by unpacking, so the PowerShell walk's 2-tuples flow
    through this same funnel untouched and default to today's behaviour.

    ``powershell`` says WHICH WALK produced *pairs*. The src/dest verb class is
    not grammatically homogeneous and the verb NAME cannot say which grammar
    applies -- measured, `Get-Alias cp` is `Copy-Item` -- so the branch that
    produced the pairs is threaded down instead of a new verb list. Scoped to
    the src/dest CMDLET class deliberately: `tar` arrives here from the
    PowerShell walk too, but as `Application tar.exe` receiving its argv
    verbatim, so GNU decomposition stays right for it and `_grammar_verb_plan`
    is NOT gated. Full measurement in `shell_ps_grammar`'s docstring.

    ``skipped``, when a list is supplied, collects one entry per command whose
    real targets were NOT inspected -- an unmapped verb, or a decidable-root
    verb whose members live inside an archive. The caller turns a non-empty list
    into ``EffectSet.analysis_skipped``. It is a TRUTHFULNESS signal and NOT a
    protection: it does not stop anything reaching SAFE_AUTO. It is deliberately
    NOT ``resolution_incomplete``, which would route to the ADR-056 never_auto
    fail-safe and card `git status`, `npm install` and `ls -la` in every mode --
    measured at a 69% over-card rate on an everyday corpus, and LA-rejected on
    that number."""
    canon_failed = False
    for pair in pairs:
        verb, args = pair[0], pair[1]
        quoted = pair[2] if len(pair) > 2 else ()

        def _bit(i: int) -> bool:
            return bool(quoted[i]) if i < len(quoted) else False

        v = verb.lower()
        # Indices, not values: the src/dest branch FILTERS the arg list, and the
        # provenance has to be filtered by the same selection or it would be
        # applied to the wrong argument.
        all_idx = list(range(len(args)))
        if v in _SHELL_INPLACE_VERBS or v in _SHELL_ARCHIVE_VERBS:
            entries, grammar_notes, members_unreadable = _grammar_verb_plan(
                v, args, working_dir)
            notes.extend(grammar_notes)
            for token, cls, base_dir, idx in entries:
                canon_failed |= _args_to_effects(
                    [token], cls, base_dir, effects, notes,
                    posix_shell=posix_shell,
                    lead_quoted=[_bit(idx)] if idx is not None else ())
            if members_unreadable and skipped is not None:
                skipped.append(v)
        elif v in _SHELL_SRC_DEST_VERBS and powershell:
            # POWERSHELL'S OWN GRAMMAR: a single-dash token is one whole
            # parameter NAME, so `-Destination` names the destination instead of
            # decomposing into a `-t` whose operand is the string "ination".
            # Sources take the verb's source class (DELETE for Move-Item --
            # measured, a move really removes its source) and the destination
            # takes WRITE, which is the class step 2d reads. No quote provenance
            # is threaded: the PowerShell walk hands this funnel 2-tuples.
            sources, destination, ps_notes = _ps_bind_src_dest(args)
            notes.extend(ps_notes)
            if ps_notes and skipped is not None:
                # Something here was not decidable -- an unrecognised parameter
                # (which may or may not have eaten the token after it) or more
                # positionals than the cmdlet accepts. Declared, not guessed at.
                skipped.append(v)
            if sources:
                canon_failed |= _args_to_effects(
                    sources, _SHELL_SRC_DEST_VERBS[v], working_dir, effects,
                    notes, posix_shell=posix_shell)
            if destination is not None:
                canon_failed |= _args_to_effects(
                    [destination], "WRITE", working_dir, effects, notes,
                    posix_shell=posix_shell)
            if not sources and destination is None:
                notes.append(
                    f"no file-effect mapping for verb {verb!r} (best-effort scope)"
                )
        elif v in _SHELL_SRC_DEST_VERBS:
            # PER-VERB arities now, not the union: `-g/-m/-o` are install's
            # alone, and the long spellings (`cp --suffix .bak a b`) join for
            # free because one declaration carries both.
            flags, operands, op_idx = _decompose(v, args)
            target_dir = _first_flag(flags, "t", "--target-directory")

            # install -d DIR... CREATES each operand as a directory, so every
            # operand is a WRITE and there is no source at all. `-d` means this
            # ONLY for install -- `cp -d` is --no-dereference and `ln -d` is the
            # hard-link-a-directory form (both take no argument, neither creates
            # anything), so this branch is keyed to the verb as well as the flag.
            if v == "install" and target_dir is None and "d" in flags:
                canon_failed |= _args_to_effects(operands, "WRITE",
                                                 working_dir, effects, notes,
                                                 posix_shell=posix_shell,
                                                 lead_quoted=[_bit(i) for i in op_idx])
            elif target_dir is not None:
                # THE -t INVERSION (ADR-073 rider 3). With the flag present its
                # operand is the DESTINATION and EVERY positional is a source --
                # the exact opposite of the trailing-argument reading. Measured:
                # `cp -t /etc/ a.conf` really writes /etc/a.conf, while the old
                # reading emitted READ /etc/ + WRITE <ws>/a.conf, putting the
                # marker path on the one effect class a writeish floor cannot see.
                #
                # KEYED TO THE DECOMPOSED FLAG, not to a hardcoded {cp, mv}: the
                # rule reads the flag out of the letter run, so `cp -rt` and
                # `cp -vt` (both real, both measured writing into the target) are
                # covered, and `install` -- newly mapped in this same diff -- is
                # correct on day one rather than shipping the very bug this rule
                # fixes for cp and mv. `ln` inherits it free the day it is mapped.
                canon_failed |= _args_to_effects(operands,
                                                 _SHELL_SRC_DEST_VERBS[v],
                                                 working_dir, effects, notes,
                                                 posix_shell=posix_shell,
                                                 lead_quoted=[_bit(i) for i in op_idx])
                # The flag's operand arrived attached or as the next argv element,
                # never as a positional, so it carries no quote provenance of its
                # own -- lead_quoted is left at its default.
                canon_failed |= _args_to_effects([target_dir], "WRITE",
                                                 working_dir, effects, notes,
                                                 posix_shell=posix_shell)
            elif len(operands) >= 2:
                canon_failed |= _args_to_effects(operands[:-1],
                                                 _SHELL_SRC_DEST_VERBS[v],
                                                 working_dir, effects, notes,
                                                 posix_shell=posix_shell,
                                                 lead_quoted=[_bit(i) for i in op_idx[:-1]])
                canon_failed |= _args_to_effects(operands[-1:], "WRITE",
                                                 working_dir, effects, notes,
                                                 posix_shell=posix_shell,
                                                 lead_quoted=[_bit(i) for i in op_idx[-1:]])
            else:
                notes.append(
                    f"no file-effect mapping for verb {verb!r} (best-effort scope)"
                )
        elif (v in _SHELL_READ_VERBS or v in _SHELL_WRITE_VERBS or v in _SHELL_DELETE_VERBS
              or (powershell and (v in ps_write_cmdlets() or v in ps_delete_cmdlets()))):
            # The PowerShell cmdlet sets join ONLY on the PowerShell walk, so a
            # bash script defining a function called `add-content` is unaffected
            # -- the same walk-not-spelling discriminator `shell_ps_grammar`'s
            # docstring measures for `cp`/`Copy-Item`.
            if v in _SHELL_READ_VERBS:
                operand_class = "READ"
            elif v in _SHELL_WRITE_VERBS or (powershell and v in ps_write_cmdlets()):
                operand_class = "WRITE"
            else:
                operand_class = "DELETE"
            if powershell:
                # THE GAP THIS COMMENT USED TO NAME IS NOW CLOSED, and by a
                # per-cmdlet roster rather than by GNU decomposition. These
                # spellings still arrive from the PowerShell walk as CMDLETS
                # (`Get-Alias cat` is `Get-Content`), where a single-dash token
                # is one whole parameter NAME -- so letter-run decomposition is
                # still wrong token-for-token here and is still not applied.
                # What closed the gap is the question decomposition was never
                # the right tool for: WHICH of these tokens is a path.
                # `bind_path_operands` answers it from the cmdlet's own
                # `Get-Command` roster, so `-Value`'s text and `-Encoding`'s
                # enum member are consumed and DROPPED instead of resolving as
                # phantom write targets.
                #
                # THE RESIDUE, named rather than left silent: a cmdlet with no
                # roster keeps the prior behaviour (every path-shaped token
                # takes the verb's class). That is a bash spelling reaching this
                # walk, or a READ cmdlet -- the roster's input set is the
                # write/delete verb axis, so `Get-Content -TotalCount 5 x.txt`
                # still resolves a phantom `<ws>\5`.
                ps_args, ps_notes = _ps_bind_path_operands(verb, args)
                notes.extend(ps_notes)
                canon_failed |= _args_to_effects(
                    ps_args, operand_class, working_dir, effects, notes,
                    posix_shell=posix_shell)
            else:
                flags, operands, op_idx = _decompose(v, args)
                for token, cls, base_dir, idx in _role_entries(
                        v, flags, operands, op_idx, working_dir, operand_class):
                    canon_failed |= _args_to_effects(
                        [token], cls, base_dir, effects, notes,
                        posix_shell=posix_shell,
                        lead_quoted=[_bit(idx)] if idx is not None else ())
        else:
            # T6 -- the unmapped-verb honesty signal. The set CLAIMS no file
            # effects for this command, and that is "never inspected", NOT
            # "inspected and empty". The dedicated flag says which, so the A3
            # reviewer path gets the truth. THAT IS THE WHOLE BENEFIT: it does
            # NOT stop `sed -i /etc/passwd`-shaped commands (had sed stayed
            # unmapped) from reaching SAFE_AUTO, and nothing may describe it as
            # closing anything.
            notes.append(f"no file-effect mapping for verb {verb!r} (best-effort scope)")
            if skipped is not None:
                skipped.append(v)
    return canon_failed
