"""shell_ps_grammar -- PowerShell's NAMED-PARAMETER grammar for the item
copy/move cmdlet family (slice 0d R2).

WHY THIS IS A SEPARATE GRAMMAR AND NOT A FLAG ON THE GNU ONE
-------------------------------------------------------------
``shell_verb_effects._scan_options`` implements GNU getopt: a single-dash token
is a LETTER RUN and the first argument-taking letter eats the remainder. That is
correct for `cp`, `sed` and `tar` under bash and it is WRONG, token for token,
for a PowerShell cmdlet -- where a single-dash token is ONE parameter NAME,
matched whole (or by unambiguous prefix), with no bundling of any kind.

Applying the GNU rule to `-Destination` produced the defect this module exists
to remove: the walk hit `t` at the fourth letter and took `"ination"` as its
operand, fabricating a WRITE on `<workspace>\\ination` while the real
destination fell through to the verb's SOURCE class -- putting a system-marker
path on the one effect class the step-2d writeish floor cannot see.

**The discriminator is the WALK, not the verb spelling, and that is measured
rather than assumed.** On this box, real Windows PowerShell 5.1 reports
``Get-Alias cp -> Copy-Item`` and ``Get-Alias mv -> Move-Item``. So `cp` is a
GNU binary under bash and a PowerShell CMDLET under powershell: one spelling,
two grammars. Splitting the verb class by NAME would hand `cp` GNU handling
inside the PowerShell funnel -- the same defect wearing a different label.
``effects.py`` already knows which walk it is in; that knowledge is what gets
threaded down, so no new enumeration is introduced to answer a question the
call site already answers.

**And the gate is keyed to the CMDLET class, not to the funnel wholesale.**
`tar` is reachable from the PowerShell funnel too, but as
``Get-Command tar -> Application tar.exe``: PowerShell hands an external program
its argv verbatim and the program's own getopt parser applies. GNU
decomposition is therefore CORRECT for `tar` under powershell, and a fix phrased
as "the PowerShell funnel never decomposes" would have broken it while fixing
the cmdlets.

ORACLE PROVENANCE (ADR-022) -- every rule below is real PowerShell's observed
behaviour, measured 2026-08-02 against real files; never our own code:

    Copy-Item -Destination d1 -Path a.txt   -> d1\\a.txt      (order-free)
    Copy-Item -Path a.txt -Destination d2   -> d2\\a.txt
    Copy-Item -Destination:d4 -Path:a.txt   -> d4\\a.txt      (colon form)
    Copy-Item -LiteralPath a.txt -Dest d5   -> d5\\a.txt
    Copy-Item -Path b.txt p1                -> p1\\b.txt      (positional=Dest)
    Copy-Item a.txt q1                      -> q1\\a.txt      (0=Path, 1=Dest)
    Copy-Item a.txt b.txt q1                -> ERROR "A positional parameter
                                               cannot be found that accepts
                                               argument 'q1'"  (TWO slots only)
    Copy-Item -Force b.txt q1               -> copied  (switch eats nothing)
    Copy-Item -ea Stop b.txt q1             -> copied  (alias, eats "Stop")
    Copy-Item -rt dst s.txt                 -> ERROR "A parameter cannot be
                                               found that matches parameter
                                               name 'rt'"     (NO BUNDLING)
    Copy-Item -t dst s.txt                  -> ERROR "Cannot bind parameter
                                               'ToSession'"   (`-t` is a prefix
                                               of ToSession, not a target dir)
    Copy-Item -D  z -Path s.txt             -> copied into z  (Destination)
    Copy-Item -De z -Path s.txt             -> copied into z  (Debug does NOT
                                               make this ambiguous)
    Copy-Item -F  z -Path s.txt             -> ERROR "'F' is ambiguous.
                                               Possible matches include:
                                               -Force -Filter"
    Copy-Item -Pa z -Path s.txt             -> ERROR "'Pa' is ambiguous.
                                               Possible matches include:
                                               -Path -PassThru"

The `-De` / `-F` pair is the one that shaped the resolver: a prefix is matched
against the cmdlet's OWN parameters FIRST, and only falls through to the common
parameters when none of them match. Collapsing the two tiers would make
`-D`/`-De`/`-Dest` ambiguous against `Debug` and silently drop the destination
-- which is exactly the floor miss this round exists to close.
"""
from __future__ import annotations

# --- the parameter roster ----------------------------------------------------
#
# Read from PowerShell's OWN metadata (Windows PowerShell 5.1, 2026-08-02):
#
#   foreach($c in 'Copy-Item','Move-Item'){
#       (Get-Command $c).Parameters.GetEnumerator() | ForEach-Object {
#           $_.Value.Name; $_.Value.Aliases; $_.Value.ParameterType } }
#   [System.Management.Automation.Cmdlet]::CommonParameters
#   [System.Management.Automation.Cmdlet]::OptionalCommonParameters
#
# THREE AXES, declared separately because each is load-bearing and each fails
# in its own direction. `derive-both-axes-not-just-the-free-one` is the banked
# reason they are not collapsed:
#
#   * SPECIFIC vs COMMON -- the prefix PRECEDENCE tier (the `-De` measurement).
#   * ARG vs SWITCH -- whether a spelling consumes the following token. Wrong
#     toward SWITCH and its operand becomes a phantom positional (`-ea Stop`
#     would resolve `<ws>\Stop`); wrong toward ARG and a real source path is
#     eaten (`-Force src dst` would lose `src`).
#   * SOURCE vs DESTINATION -- which effect class the value carries.
#
# Aliases sit beside their names because PowerShell binds AND prefix-matches
# them: `-ea` binds ErrorAction, and `-P`'s ambiguity report names
# `-LiteralPath` by way of its `PSPath` alias.
#
# ADR-072: this is an enumeration standing for a CLASS ("what these cmdlets
# accept"), so it ships with a NAMED ENFORCER rather than a snapshot date --
# `test_the_declared_parameter_roster_matches_real_powershell` re-derives all
# three axes from `Get-Command` at test time and fails on ABSENCE in either
# direction, which is the one thing an enumeration cannot see for itself.

#: Cmdlet-specific spellings -- the FIRST prefix-resolution tier.
_PS_ITEM_SPECIFIC_PARAMS = frozenset({
    "path", "literalpath", "pspath", "destination", "container", "force",
    "filter", "include", "exclude", "recurse", "passthru", "credential",
    "fromsession", "tosession",
})

#: Common / risk-mitigation spellings -- the SECOND tier. A prefix only reaches
#: these when no cmdlet-specific parameter matched it at all.
_PS_ITEM_COMMON_PARAMS = frozenset({
    "verbose", "vb", "debug", "db", "erroraction", "ea", "warningaction", "wa",
    "informationaction", "infa", "errorvariable", "ev", "warningvariable", "wv",
    "informationvariable", "iv", "outvariable", "ov", "outbuffer", "ob",
    "pipelinevariable", "pv", "whatif", "wi", "confirm", "cf",
    "usetransaction", "usetx",
})

#: Every spelling that CONSUMES the following token (or its attached `:value`).
_PS_ITEM_ARG_PARAMS = frozenset({
    "path", "literalpath", "pspath", "destination", "filter", "include",
    "exclude", "credential", "fromsession", "tosession",
    "erroraction", "ea", "warningaction", "wa", "informationaction", "infa",
    "errorvariable", "ev", "warningvariable", "wv", "informationvariable", "iv",
    "outvariable", "ov", "outbuffer", "ob", "pipelinevariable", "pv",
})

#: Every spelling that consumes NOTHING.
_PS_ITEM_SWITCH_PARAMS = frozenset({
    "container", "force", "recurse", "passthru", "verbose", "vb", "debug", "db",
    "whatif", "wi", "confirm", "cf", "usetransaction", "usetx",
})

#: The parameters whose value is a SOURCE path, and the one whose value is the
#: DESTINATION. Every OTHER argument-taking parameter's value is consumed and
#: then DROPPED -- `-ToSession` names a PSSession and `-ErrorAction` names an
#: enum member; resolving either as a path is how phantom effects are born.
_PS_ITEM_SOURCE_PARAMS = frozenset({"path", "literalpath", "pspath"})
_PS_ITEM_DEST_PARAM = "destination"

#: PowerShell's stop-parsing token. Everything after it is passed to the
#: command verbatim, without any parameter binding at all -- so what the
#: command touches genuinely is not decidable from here.
_PS_STOP_PARSING = "--%"


# --- the FILE-FAMILY roster (slice 2) ----------------------------------------
#
# The two rosters above serve the item copy/move family, whose grammar needs a
# SOURCE-vs-DESTINATION answer. The roster below serves every OTHER file-touching
# cmdlet in `shell_ps_verbs`, where all path parameters carry the verb's own
# class and the only question is PATH vs CONTENT.
#
# WHY PER-CMDLET AND NOT ONE UNION. PowerShell resolves a prefix against the
# INVOKED cmdlet's own parameters. A union roster would make `-De` ambiguous for
# `Copy-Item` the moment some sibling declared `-Delimiter` (Export-Csv does),
# and this module's own docstring measures what that costs: `-De z` really binds
# Destination, so a union would silently drop a real destination -- the floor
# miss the module exists to close.
#
# WHY THE TWO ROSTERS ARE DISJOINT RATHER THAN OVERLAPPING. `copy-item` and
# `move-item` are deliberately ABSENT here: they are served by `bind_src_dest`
# through the sets above, and a cmdlet declared in both places is two sources for
# one fact -- the ADR-072 drift shape. `test_the_two_ps_rosters_are_disjoint`
# is the named enforcer for that property.
#
# Read from PowerShell's OWN metadata (Windows PowerShell 5.1, 2026-08-05), the
# same oracle and the same script shape as the rosters above, with the input set
# read from `shell_ps_verbs` rather than restated:
#
#   foreach($n in <ps_write_cmdlets() | ps_delete_cmdlets()>){
#       foreach($kv in (Get-Command $n).Parameters.GetEnumerator()){
#           $p=$kv.Value; @($p.Name)+@($p.Aliases); $p.ParameterType } }
#
# COMMON parameters are excluded from every entry because they are shared and
# already declared once, in `_PS_ITEM_COMMON_PARAMS`. Restating them 28 times is
# 28 chances to drift.
#
# ADR-072: this is an enumeration standing for a CLASS, so it ships with a NAMED
# ENFORCER -- `test_the_file_cmdlet_roster_matches_real_powershell` re-derives
# both axes from `Get-Command` at test time and fails on ABSENCE in either
# direction.

#: The PATH axis, named once. A parameter whose value names a filesystem
#: location; every OTHER argument-taking parameter's value is CONTENT and is
#: consumed then DROPPED (`-Value` is the text to write, `-Encoding` is an enum
#: member -- resolving either as a path is how phantom effects are born).
#:
#: The CONTENT axis is deliberately NOT a second literal. It is exactly
#: ``arg - _PS_PATH_FAMILY_PARAMS`` per cmdlet (verified against the derivation
#: for all 30 rows), and a hand-written copy of a derivable set is the drift
#: ADR-072 names. ``content_params`` below is where that axis is NAMED.
_PS_PATH_FAMILY_PARAMS = frozenset({
    "path", "literalpath", "filepath", "destination", "pspath",
})

#: The common-tier parameters that CONSUME a token, derived from the two
#: declarations above rather than restated -- one source, no drift.
_PS_COMMON_ARG_PARAMS = _PS_ITEM_ARG_PARAMS & _PS_ITEM_COMMON_PARAMS

#: cmdlet -> (argument-taking spellings, switch spellings). Cmdlet-SPECIFIC
#: only; the common tier is shared. Names and aliases together, because
#: PowerShell binds and prefix-matches both.
_PS_FILE_CMDLET_PARAMS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "add-content": (frozenset({"credential", "encoding", "exclude", "filter", "include", "literalpath", "path", "pspath", "stream", "value"}),
                    frozenset({"force", "nonewline", "passthru"})),
    "clear-content": (frozenset({"credential", "exclude", "filter", "include", "literalpath", "path", "pspath", "stream"}),
                      frozenset({"force"})),
    "clear-item": (frozenset({"credential", "exclude", "filter", "include", "literalpath", "path", "pspath"}),
                   frozenset({"force"})),
    "clear-itemproperty": (frozenset({"credential", "exclude", "filter", "include", "literalpath", "name", "path", "pspath"}),
                           frozenset({"force", "passthru"})),
    "copy-itemproperty": (frozenset({"credential", "destination", "exclude", "filter", "include", "literalpath", "name", "path", "pspath", "psproperty"}),
                          frozenset({"force", "passthru"})),
    "export-alias": (frozenset({"as", "description", "literalpath", "name", "path", "pspath", "scope"}),
                     frozenset({"append", "force", "noclobber", "nooverwrite", "passthru"})),
    "export-clixml": (frozenset({"depth", "encoding", "inputobject", "literalpath", "path", "pspath"}),
                      frozenset({"force", "noclobber", "nooverwrite"})),
    "export-csv": (frozenset({"delimiter", "encoding", "inputobject", "literalpath", "path", "pspath"}),
                   frozenset({"append", "force", "noclobber", "nooverwrite", "notypeinformation", "nti", "useculture"})),
    "export-formatdata": (frozenset({"filepath", "inputobject", "literalpath", "path", "pspath"}),
                          frozenset({"force", "includescriptblock", "noclobber", "nooverwrite"})),
    "move-itemproperty": (frozenset({"credential", "destination", "exclude", "filter", "include", "literalpath", "name", "path", "pspath", "psproperty"}),
                          frozenset({"force", "passthru"})),
    "new-filecatalog": (frozenset({"catalogfilepath", "catalogversion", "path"}),
                        frozenset()),
    "new-item": (frozenset({"credential", "itemtype", "name", "path", "target", "type", "value"}),
                 frozenset({"force"})),
    "new-itemproperty": (frozenset({"credential", "exclude", "filter", "include", "literalpath", "name", "path", "propertytype", "pspath", "psproperty", "type", "value"}),
                         frozenset({"force"})),
    "out-file": (frozenset({"encoding", "filepath", "inputobject", "literalpath", "pspath", "width"}),
                 frozenset({"append", "force", "noclobber", "nonewline", "nooverwrite"})),
    "protect-cmsmessage": (frozenset({"content", "literalpath", "outfile", "path", "to"}),
                           frozenset()),
    "remove-item": (frozenset({"credential", "exclude", "filter", "include", "literalpath", "path", "pspath", "stream"}),
                    frozenset({"force", "recurse"})),
    "remove-itemproperty": (frozenset({"credential", "exclude", "filter", "include", "literalpath", "name", "path", "pspath", "psproperty"}),
                            frozenset({"force"})),
    "rename-item": (frozenset({"credential", "literalpath", "newname", "path", "pspath"}),
                    frozenset({"force", "passthru"})),
    "rename-itemproperty": (frozenset({"credential", "exclude", "filter", "include", "literalpath", "name", "newname", "path", "pspath", "psproperty"}),
                            frozenset({"force", "passthru"})),
    "set-acl": (frozenset({"aclobject", "centralaccesspolicy", "exclude", "filter", "include", "inputobject", "literalpath", "path", "pspath"}),
                frozenset({"clearcentralaccesspolicy", "passthru"})),
    "set-authenticodesignature": (frozenset({"certificate", "content", "filepath", "hashalgorithm", "includechain", "literalpath", "pspath", "sourcepathorextension", "timestampserver"}),
                                  frozenset({"force"})),
    "set-content": (frozenset({"credential", "encoding", "exclude", "filter", "include", "literalpath", "path", "pspath", "stream", "value"}),
                    frozenset({"force", "nonewline", "passthru"})),
    "set-item": (frozenset({"credential", "exclude", "filter", "include", "literalpath", "path", "pspath", "value"}),
                 frozenset({"force", "passthru"})),
    "set-itemproperty": (frozenset({"credential", "exclude", "filter", "include", "inputobject", "literalpath", "name", "path", "pspath", "psproperty", "value"}),
                         frozenset({"force", "passthru"})),
    "tee-object": (frozenset({"filepath", "inputobject", "literalpath", "pspath", "variable"}),
                   frozenset({"append"})),
    "trace-command": (frozenset({"args", "argumentlist", "command", "expression", "filepath", "inputobject", "listeneroption", "name", "option", "pspath"}),
                      frozenset({"debugger", "force", "pshost"})),
    "unblock-file": (frozenset({"literalpath", "path", "pspath"}),
                     frozenset()),
    "unprotect-cmsmessage": (frozenset({"content", "eventlogrecord", "literalpath", "path", "to"}),
                             frozenset({"includecontext"})),
}


def file_cmdlet_params(cmdlet: str):
    """The ``(arg, switch)`` roster for *cmdlet*, or ``None`` when it has none.

    ``None`` is a real answer, not a failure: it means this layer cannot say
    which of the command's tokens are paths, so the caller keeps its prior
    behaviour rather than guessing a grammar it does not have.
    """
    return _PS_FILE_CMDLET_PARAMS.get(cmdlet.lower())


def path_params(cmdlet: str) -> frozenset[str]:
    """The PATH axis for *cmdlet*: which of its parameters name a location."""
    roster = file_cmdlet_params(cmdlet)
    return (roster[0] & _PS_PATH_FAMILY_PARAMS) if roster else frozenset()


def content_params(cmdlet: str) -> frozenset[str]:
    """The CONTENT axis for *cmdlet*: argument-taking parameters whose value is
    NOT a location -- ``-Value``'s text, ``-Encoding``'s enum member,
    ``-Filter``'s pattern. Their operands are consumed and then dropped.

    Derived as the complement of the PATH axis within the cmdlet's own
    argument-taking set, deliberately: a second hand-written list would be one
    more thing to keep in step, which is the failure ADR-072 names.
    """
    roster = file_cmdlet_params(cmdlet)
    return (roster[0] - _PS_PATH_FAMILY_PARAMS) if roster else frozenset()


def _resolve_file_param(cmdlet_arg, cmdlet_switch, name: str) -> str | None:
    """``resolve_param``'s two-tier rule, applied to ONE cmdlet's own roster.

    Exact match first, then an unambiguous prefix within the cmdlet-specific
    tier, then within the common tier. Ambiguity WITHIN a tier returns ``None``
    and does NOT fall through -- measured, real PowerShell errors rather than
    quietly binding a common parameter.
    """
    low = name.lower()
    if not low:
        return None
    specific = cmdlet_arg | cmdlet_switch
    if low in specific or low in _PS_ITEM_COMMON_PARAMS:
        return low
    for tier in (specific, _PS_ITEM_COMMON_PARAMS):
        hits = [p for p in tier if p.startswith(low)]
        if len(hits) == 1:
            return hits[0]
        if hits:
            return None
    return None


def bind_path_operands(cmdlet: str, args):
    """Resolve one file-family command to ``(paths, notes)``.

    ``paths`` are the tokens that genuinely name a location -- the values of
    this cmdlet's PATH parameters, plus any positional operands. Every other
    argument-taking parameter's operand is CONSUMED and DROPPED, which is the
    whole point: `-Value hi` used to leave `hi` bound positionally and resolve
    a phantom `<workspace>\\hi`.

    POSITIONALS KEEP THEIR PRIOR TREATMENT, and that is a stated limit rather
    than an oversight. `Set-Content out.txt "hi"` binds position 1 to `-Value`,
    so `hi` is content -- but positional SLOT metadata is a fourth axis this
    roster does not carry, and inventing one here would be guessing. Named
    parameters are what this slice closes; the positional form still
    over-reports, in the fail-SAFE direction (a spurious in-workspace write,
    never a missed one).

    Never raises: this sits on the permission path, where a malformed argument
    list must degrade rather than crash.
    """
    roster = file_cmdlet_params(cmdlet)
    if roster is None:
        return list(args), []
    cmdlet_arg, cmdlet_switch = roster
    path_axis = cmdlet_arg & _PS_PATH_FAMILY_PARAMS

    paths: list[str] = []
    notes: list[str] = []
    i, n = 0, len(args)
    while i < n:
        tok = args[i]
        i += 1
        if not isinstance(tok, str) or not tok:
            continue
        if tok == _PS_STOP_PARSING:
            notes.append(
                "everything after PowerShell's stop-parsing token is passed to "
                "the command verbatim, so what it touches is not decidable here"
            )
            break
        if not tok.startswith("-") or len(tok) == 1:
            paths.append(tok)
            continue
        name, sep, attached = tok[1:].partition(":")
        canon = _resolve_file_param(cmdlet_arg, cmdlet_switch, name)
        if canon is None:
            notes.append(
                f"parameter {tok!r} is not recognised for this cmdlet, so "
                "whether it consumes the argument after it is not knowable -- "
                "the remaining arguments were read positionally"
            )
            continue
        if canon in cmdlet_switch or (canon not in cmdlet_arg
                                      and canon not in _PS_COMMON_ARG_PARAMS):
            continue                    # a switch consumes nothing
        if sep:
            value = attached
        elif i < n and isinstance(args[i], str):
            value = args[i]
            i += 1                      # consumed by the parameter
        else:
            value = None
        if value and canon in path_axis:
            paths.append(value)
    return paths, notes


def resolve_param(name: str) -> str | None:
    """The spelling *name* binds to, or ``None`` when PowerShell would refuse.

    Exact match first (so `-Path` never has to survive a prefix contest), then
    an unambiguous prefix within the cmdlet-specific tier, then within the
    common tier. Ambiguity WITHIN a tier returns ``None`` and does NOT fall
    through -- measured, `-F` and `-Pa` are hard errors rather than quietly
    resolving to a common parameter.

    ``None`` means "PowerShell would not bind this", which is a genuine gap in
    what we can know rather than a case to guess at: the caller declares it.
    """
    low = name.lower()
    if not low:
        return None
    if low in _PS_ITEM_SPECIFIC_PARAMS or low in _PS_ITEM_COMMON_PARAMS:
        return low
    for tier in (_PS_ITEM_SPECIFIC_PARAMS, _PS_ITEM_COMMON_PARAMS):
        hits = [p for p in tier if p.startswith(low)]
        if len(hits) == 1:
            return hits[0]
        if hits:
            return None     # ambiguous within its own tier -- real PS errors
    return None


def scan_named(args):
    """Bind *args* under PowerShell's named-parameter grammar.

    Returns ``(named, operands, unresolved)``:

    * ``named`` -- resolved spelling -> its value (``None`` for a switch), in
      the order the tokens appeared. Order is preserved because the caller
      emits source effects in command order and a set would scramble them.
    * ``operands`` -- the tokens left to bind positionally.
    * ``unresolved`` -- every token that looked like a parameter and did not
      bind. Non-empty means the positional reading below it is UNCERTAIN (an
      unresolved parameter may or may not have eaten the token after it), so
      the caller turns it into an honesty signal instead of picking a horn.

    Never raises: this sits on the permission path, where a malformed argument
    list must degrade rather than crash. Non-string arguments are skipped.
    """
    named: dict[str, str | None] = {}
    operands: list[str] = []
    unresolved: list[str] = []
    i, n = 0, len(args)
    while i < n:
        tok = args[i]
        i += 1
        if not isinstance(tok, str) or not tok:
            continue
        if tok == _PS_STOP_PARSING:
            unresolved.append(tok)
            break           # nothing after this is bound by PowerShell at all
        if not tok.startswith("-") or len(tok) == 1:
            operands.append(tok)
            continue
        # `-Name:value` is PowerShell's attached form. Split on the FIRST colon
        # only -- the value is routinely a drive-qualified path that carries
        # one of its own (`-Destination:C:\Windows`).
        name, sep, attached = tok[1:].partition(":")
        canon = resolve_param(name)
        if canon is None:
            unresolved.append(tok)
            continue
        if canon not in _PS_ITEM_ARG_PARAMS:
            named.setdefault(canon, None)       # a switch consumes nothing
            continue
        if sep:
            named[canon] = attached
        elif i < n and isinstance(args[i], str):
            named[canon] = args[i]
            i += 1          # consumed by the parameter, never left positional
        else:
            named[canon] = None
    return named, operands, unresolved


def bind_src_dest(args):
    """Resolve one item copy/move command to ``(sources, destination, notes)``.

    ``sources`` are the paths the verb READs or DELETEs; ``destination`` is the
    path it WRITEs, or ``None`` when the command names none. ``notes`` is a
    list of card-reader-facing strings for everything that was NOT decidable --
    empty when the whole command bound cleanly.

    POSITIONAL BINDING IS POWERSHELL'S, NOT GNU'S, and the difference is
    observable: `Copy-Item` exposes exactly TWO positional slots (0 = Path,
    1 = Destination) and errors on a third, where `cp` treats the LAST operand
    as the destination however many precede it. A third operand here therefore
    describes a command that cannot run, so it is declared rather than
    resolved -- emitting an effect for it would be a fabrication.
    """
    named, operands, unresolved = scan_named(args)
    notes: list[str] = []

    sources = [v for k, v in named.items()
               if k in _PS_ITEM_SOURCE_PARAMS and v]
    destination = named.get(_PS_ITEM_DEST_PARAM)

    free = list(operands)
    if not sources and free:
        sources = [free.pop(0)]
    if destination is None and free:
        destination = free.pop(0)

    if free:
        notes.append(
            "this command has more positional arguments than the cmdlet "
            f"accepts, so PowerShell would refuse it -- {free!r} is not "
            "decidable and was not resolved"
        )
    for tok in unresolved:
        if tok == _PS_STOP_PARSING:
            notes.append(
                "everything after PowerShell's stop-parsing token is passed to "
                "the command verbatim, so what it touches is not decidable here"
            )
        else:
            notes.append(
                f"parameter {tok!r} is not recognised for this cmdlet, so "
                "whether it consumes the argument after it is not knowable -- "
                "the remaining arguments were read positionally"
            )
    return sources, destination, notes
