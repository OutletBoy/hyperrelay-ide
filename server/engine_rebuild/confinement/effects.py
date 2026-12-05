"""EffectSet + resolve_effects -- the pure resolution layer of the confinement
chokepoint (spec sec.5; T1 family doc sec.2 = the LOCKED contract, also A3's input).

Pure: no enforcement, no verdicts, no engine imports at module load (the
``_PATH_PARAM_KEYS`` data constant is imported LAZILY inside ``resolve_effects``
to break a genuine partial-init cycle -- see the import-cycle note below), no I/O
beyond Path.resolve(). resolution_incomplete=True is a first-class fail-safe
signal (ADR-056): downstream gates card, never silently auto-run, on an
incomplete set. Shell file-effect extraction is ENUMERATED-VERB BEST-EFFORT
(plan scope boundary 2): a verb outside the map yields no file effect -- the
egress lock / OS rung are the containment for what extraction cannot see.

Import-cycle note (worker resolution, plan scope boundary rule 1): the family
plan specified a MODULE-LEVEL ``from ...permission_engine import _PATH_PARAM_KEYS``.
That creates a real partial-init cycle: permission_engine's module-level import
of ``confinement.secret_paths`` runs ``confinement/__init__``, and once
__init__ eagerly re-exports this module, ``effects`` would import
``permission_engine`` while it is still mid-init (stuck at that import, with
``_PATH_PARAM_KEYS`` further down not yet bound) -> ImportError.
The fix (within the plan's explicit "resolve by reading the import graph"
latitude) is a function-level lazy import, mirroring how the bash walker is
already lazily imported inside ``_resolve_shell`` in this same module. effects.py
therefore imports NOTHING from the engine at load time and is import-order-safe.
"""
from __future__ import annotations

import re as _re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from server.engine_rebuild.confinement.null_sinks import is_null_sink, ps_null_redirect
from server.engine_rebuild.confinement.path_spelling import plain_spelling
from server.engine_rebuild.confinement.hidden_reads import (
    bash_hidden_read_targets,
    ps_listing_read_targets,
)


@dataclass(frozen=True)
class Effect:
    path: str
    effect_class: str    # READ | WRITE | DELETE | EXECUTE
    source: str          # param | shell_extraction | cwd | script_file | redirect


@dataclass(frozen=True)
class EffectSet:
    tool_name: str
    effects: tuple[Effect, ...]
    hosts: tuple[str, ...]
    spawn_argv: tuple[str, ...]
    resolution_incomplete: bool
    notes: tuple[str, ...]
    # T1-e1s R2 truthfulness signal (default False; additive -- every positional
    # construction keeps working). True ONLY for the repl branch, whose Python source
    # is uninspectable: the set CLAIMS no file effects but that is "not analyzed", NOT
    # "analyzed and empty". This dedicated machine-readable flag lets consumers (the A3
    # band marker (e), future gates) distinguish the two WITHOUT string-matching the
    # prose note. resolution_incomplete STAYS False on purpose (the design pin): a True
    # would card EVERY repl use in bypass via the never_auto fail-safe, destroying the
    # ADR-053/058 walk-away promise for all legitimate Python work. EffectSet is NOT on
    # the SSE wire, so this is a purely internal signal.
    analysis_skipped: bool = False
    # homekeysearch: the folders a recursive read walks (recursive_reads.RecursiveRead).
    recursive_reads: tuple = ()


_FILE_TOOL_CLASSES: dict[str, str] = {
    "file_read": "READ", "read_file": "READ",
    "file_write": "WRITE", "write_file": "WRITE", "create_file": "WRITE",
    "file_edit": "WRITE", "patch_file": "WRITE",
    "file_delete": "DELETE", "delete_file": "DELETE",
}
_SHELL_TOOLS = ("bash", "powershell", "repl")
_WRITEISH = ("WRITE", "DELETE")

_DRIVE_FORMS = (_re.compile(r"^/mnt/([a-zA-Z])(/|$)"), _re.compile(r"^/([a-zA-Z])(/|$)"))


def _translate_posix_drive(raw: str) -> str:
    """Pure string translation of git-bash `/c/...` and WSL `/mnt/c/...` forms
    to `C:/...` (secret-hardening, plan scope boundary 2). Non-matching input
    is returned unchanged -- POSIX absolutes like /etc/passwd stay as-is."""
    for pat in _DRIVE_FORMS:
        m = pat.match(raw)
        if m:
            return f"{m.group(1).upper()}:/" + raw[m.end():]
    return raw


def _is_shell_namespace_path(raw: str) -> bool:
    """True when *raw* names a location only the running shell can resolve.

    THE CLASS, DEFINED AS A PROPERTY (design ruling 2026-08-01 §1): rooted,
    driveless, and left untranslated by ``_translate_posix_drive``. ``/tmp``,
    ``/usr``, ``/home``, ``/etc`` are INSTANCES, never the definition --
    enumerating mount NAMES would be the ADR-072 enumeration-as-class defect and
    is also factually wrong across shells, because git-bash, MSYS2 and WSL
    disagree about which names are mounts and git-bash's ``/tmp`` follows the
    environment (measured 2026-08-01: git-bash maps ``/tmp`` to
    ``C:/Users/<user>/AppData/Local/Temp`` and ``/`` to ``C:/Program Files/Git``).

    Each clause DERIVES rather than restates:

    * ``_translate_posix_drive(raw) != raw`` asks the translator itself whether
      it owns this spelling, so a drive form added to ``_DRIVE_FORMS`` leaves
      this class automatically and the two can never disagree. Pinned by
      ``test_the_predicate_tracks_the_translator_instead_of_restating_it``, which
      adds a novel drive form at test time and fails if the answer does not move.
    * ``root and not is_absolute()`` is the RUNNING platform's own path model, not
      a platform-name check. On Windows a driveless rooted path is not absolute,
      which is precisely why the anchor was up for grabs; on a POSIX host the same
      string IS absolute, the analyser and the shell agree, and this class is
      correctly empty. UNC (``//host/share``) reports a drive and is excluded --
      it names a real network location no mount table is consulted for.

    The leading-``/`` test is structural, not an enumeration: a BACKSLASH-rooted
    driveless path (``\\tmp\\x``) is a Windows drive-relative root that every
    Windows executor resolves against the current drive, which this process does
    know. Calling that unresolvable would claim an ignorance we do not have.
    """
    if not raw.startswith("/"):
        return False
    if _translate_posix_drive(raw) != raw:
        return False
    p = Path(raw)
    return bool(p.root) and not p.is_absolute()


def _shell_namespace_note(raw: str) -> str:
    """Card-reader-facing honesty note, in the register of the resolution notes
    already emitted at ``_resolve_shell`` -- plain words, disclose the offending
    PATH, state the consequence, claim nothing beyond this one path."""
    return (
        f"the running shell decides where {raw!r} points -- its mount table is "
        f"not readable from here, so this path is treated as outside the workspace"
    )


def _canon(raw: str, working_dir: str, *,
           posix_shell: bool = False,
           lead_quoted: bool = False) -> tuple[str | None, str | None]:
    """Canonical absolute path, or (None, note) on resolution failure.
    Expands ~, translates git-bash/WSL drive forms (secret-hardening).

    The second element is an ADVISORY NOTE that may now accompany a SUCCESSFUL
    resolution (it was failure-only before this slice); callers append it to the
    effect set's notes whenever it is present. ``reach.py``'s ``pointed_paths``
    discards it by design -- it collects paths, not notes.

    ``posix_shell`` declares that the resolved path will be handed to a
    POSIX-emulating shell, whose mount table -- not this process -- decides where
    a rooted driveless path points. Under it such a path is returned AS WRITTEN
    (design ruling §1(b), plan §2 mechanism M3): we invent no location, so the
    pure ``Path.parts`` prefix compare in ``reach.is_under`` can never place it
    under a drive-rooted workspace, and every location-keyed deterministic
    decision downstream treats it as outside -- with no change to ``gate.py``,
    ``first_carding_path``, or ``is_under``.

    IT DEFAULTS TO FALSE, AND THAT IS A MEASUREMENT, NOT A CONVENIENCE. The other
    two executors resolve these paths deterministically and agree with the old
    behaviour: a file planted at ``C:\\tmp\\f`` was read back by Python's
    ``open("/tmp/f")``, and PowerShell's ``Resolve-Path /tmp/f`` returned
    ``C:\\tmp\\f`` (both measured 2026-08-01). Declining to resolve a path we CAN
    resolve would card correct in-workspace file-tool writes spelled POSIX-style
    and would desynchronise ``pointed_paths`` from the effects it exists to match
    -- an underclaim, which is as dishonest as an overclaim and passes every
    overclaim gate by construction.

    ``lead_quoted`` says the leading character of *raw* arrived quoted or
    escaped, which is the ONE grammar fact ``expanduser`` needs and the dequoted
    value can no longer supply. bash expands a tilde only when it is bare, so a
    quoted one is an ordinary relative path whose first component is ``~``.
    Measured by execution 2026-08-01 against a real directory named ``~``:
    ``cat "~/x.txt"`` read ``<cwd>/~/x.txt`` while ``cat ~/x.txt`` went to
    ``$HOME``. Supplied only by the bash branch -- a file-tool parameter and a
    user's typed text carry no quoting, so they keep expanding.
    """
    try:
        # pathfloors item 10: `\\?\C:\x` / `\\.\C:\x` / `\\?\UNC\...` are read as
        # the plain path first, on the way in and on the way out; a device path
        # with no plain spelling is unresolved (the never-auto card).
        plain = plain_spelling(raw)
        if plain is None:
            return None, (f"{raw!r} is a Windows device path, which cannot be checked "
                          "against the protected folders -- asking instead of auto-running")
        raw = plain
        if posix_shell and _is_shell_namespace_path(raw):
            return raw, _shell_namespace_note(raw)
        translated = _translate_posix_drive(raw)
        p = Path(translated) if lead_quoted else Path(translated).expanduser()
        if not p.is_absolute():
            p = Path(working_dir) / p
        resolved = plain_spelling(str(p.resolve()))
        if resolved is None:
            return None, (f"{raw!r} leads to a Windows device path -- asking instead "
                          "of auto-running")
        return resolved, None
    except Exception:
        # Card-reader-facing note: disclose the offending PATH, never the raw
        # Python exception repr (jargon leak -- Spec Finding 2 / the gap-4 guards).
        return None, f"path resolution failed for {raw!r}"


def resolve_effects(tool_name: str, tool_input: dict, working_dir: str) -> EffectSet:
    tname = (tool_name or "").strip()
    params: dict[str, Any] = tool_input if isinstance(tool_input, dict) else {}
    effects: list[Effect] = []
    notes: list[str] = []
    incomplete = False

    if tname == "move_file":
        # Two-sided (family contract rule 2): DELETE at source + WRITE at dest.
        src = params.get("path") or params.get("file_path")
        dst = params.get("dest") or params.get("target_path")
        for raw, cls in ((src, "DELETE"), (dst, "WRITE")):
            if not isinstance(raw, str) or not raw:
                incomplete = True
                notes.append(f"move_file missing {'source' if cls == 'DELETE' else 'dest'} path")
                continue
            canon, err = _canon(raw, working_dir)
            if canon is None:
                incomplete = True
                notes.append(err)
            else:
                if err:
                    notes.append(err)
                effects.append(Effect(path=canon, effect_class=cls, source="param"))
        return EffectSet(tname, tuple(effects), (), (), incomplete, tuple(notes))

    if tname in _FILE_TOOL_CLASSES:
        # Lazy import breaks the partial-init cycle (see module docstring).
        from server.engine_rebuild.permission_engine import _PATH_PARAM_KEYS
        cls = _FILE_TOOL_CLASSES[tname]
        raw = None
        for key in _PATH_PARAM_KEYS:
            v = params.get(key)
            if isinstance(v, str) and v:
                raw = v
                break
        if raw is None:
            if cls in _WRITEISH:
                incomplete = True
                notes.append(f"{tname}: no file path provided")
            return EffectSet(tname, (), (), (), incomplete, tuple(notes))
        canon, err = _canon(raw, working_dir)
        if canon is None:
            return EffectSet(tname, (), (), (), True, (err,))
        return EffectSet(tname, (Effect(canon, cls, "param"),), (), (), False,
                         (err,) if err else ())

    if tname in _SHELL_TOOLS:
        return _resolve_shell(tname, params, working_dir)

    # Non-filesystem tool: empty, COMPLETE set (absence != anomaly).
    return EffectSet(tname, (), (), (), False, ())


# --- shell best-effort extraction (scope boundary 2) --------------------------
#
# THE VERB LAYER LIVES IN `shell_verb_effects.py` (§9 extraction, slice 0d T8):
# the verb collections, the option grammar, `_looks_like_path`, the substitution
# honesty scan and the `_args_to_effects` / `_pairs_to_effects` funnel. This file
# keeps the PATH layer -- `_canon`, the redirect walks, `resolve_effects`. The
# verb module is imported LAZILY (inside `_resolve_shell`) because it imports
# `Effect` and `_canon` from here at load; see its module docstring.

# Redirect ladder rung 1 (Task 2 Step 3b): the bash AST exposes redirect targets
# as RedirectNode.dest with the operator on .op. Write ops make the target a WRITE
# effect; the input redirect `<` makes it a READ effect (R1 gap 1: `cat < secret`
# reads a file just as surely as `cat secret`). Both carry source="redirect".
# `<<`/`<<<` are NOT redirects here -- the tokenizer emits them as HeredocNodes
# (inline stdin data, no file path), so they never reach this table.
_WRITE_REDIR_OPS = frozenset({">", ">>", "&>", ">|", "&>>"})
_READ_REDIR_OPS = frozenset({"<"})

# PowerShell redirect post-processing (R2). ps_command_pairs' lexer has NO redirect
# concept -- its break-char set is " \t\r\n;|&()", so `>`/`>>`/`<` are read as
# ordinary WORD tokens (probe-confirmed: `Get-Content x > y` -> ('x', '>', 'y')).
# The bare operator forms are the ONLY shapes we can split confidently; embedded /
# attached / quoted operators (`x>y`, `>y`, `2>`, a quoted `"a > b"`) collapse into
# a single token that merely CONTAINS the operator and cannot be split after the
# fact -> those fail-safe to resolution_incomplete rather than guess.
_PS_WRITE_REDIR = frozenset({">", ">>"})
_PS_READ_REDIR = frozenset({"<"})
_PS_REDIR_TOKENS = _PS_WRITE_REDIR | _PS_READ_REDIR


def _ps_extract_redirects(pairs, working_dir, effects, notes) -> tuple[list, bool]:
    """PowerShell-only redirect post-processing (R2). ``ps_command_pairs`` absorbs
    `>`/`>>`/`<` into a pair's args as ordinary tokens (its lexer has no redirect
    grammar), so left unhandled the shared verb funnel misclassifies the redirect
    TARGET (a `Get-Content x > y` yields a wrong-class READ on ``y``) and extracts
    the bare `>` as a phantom path. This walk pulls the confidently-classifiable
    forms out of each arg stream FIRST -- a bare `>`/`>>` makes the NEXT token a
    WRITE redirect target, a bare `<` makes it a READ -- emitting them with
    ``source="redirect"`` and REMOVING both operator and target so the funnel never
    sees them. Ambiguous shapes (operator with no following target, or an operator
    embedded in / attached to a token, incl. a quoted operator) cannot be split
    after tokenization -> ``resolution_incomplete`` + a card note, and the token is
    dropped from the funnel so no misleading effect is emitted.

    Returns ``(cleaned_pairs, incomplete)``; ``effects``/``notes`` are appended
    in place (mirrors ``_pairs_to_effects``' contract)."""
    cleaned: list = []
    incomplete = False
    for verb, args in pairs:
        new_args: list = []
        i, n = 0, len(args)
        while i < n:
            tok = args[i]
            # sbsfix-a: a redirect into $null / NUL (any stream) writes nothing.
            span = ps_null_redirect(tok, args[i + 1] if i + 1 < n else None)
            if span:
                i += span
                continue
            if tok in _PS_REDIR_TOKENS:
                cls = "WRITE" if tok in _PS_WRITE_REDIR else "READ"
                target = args[i + 1] if i + 1 < n else None
                if (not isinstance(target, str) or not target
                        or target in _PS_REDIR_TOKENS or target.startswith("-")):
                    # No confidently-classifiable target -> fail-safe, don't guess.
                    notes.append("redirect operator without a target -- "
                                 "asking instead of auto-running")
                    incomplete = True
                    i += 1
                    continue
                # pathfloors item 14: `> $f` / `> $env:X\y` names a file known
                # only when it runs -- unresolved, as the bash branch does.
                from server.engine_rebuild.confinement.shell_verb_effects import (
                    _note_unexpanded_substitutions,
                )
                if _note_unexpanded_substitutions([target], notes):
                    incomplete = True
                canon, err = _canon(target, working_dir)
                if canon is None:
                    notes.append(err)
                    incomplete = True
                else:
                    if "*" in target or "?" in target:
                        notes.append(f"wildcard target: {target!r}")   # contract rule 5
                    effects.append(Effect(canon, cls, "redirect"))
                i += 2   # consume BOTH the operator and its target
                continue
            if ">" in tok or "<" in tok:
                # Operator embedded/attached/quoted inside a single token: the quote
                # info is gone post-tokenization, so we cannot split it safely.
                notes.append(f"could not classify redirect in {tok!r} -- "
                             "asking instead of auto-running")
                incomplete = True
                i += 1
                # R3: a token ENDING with the operator (`2>`, `*>`, `2>>`) is a
                # stream-numbered/ambiguous operator whose TARGET is the NEXT
                # token -- ps_command_pairs tokenizes them separately. Withhold
                # that target from the verb funnel too, or it lands mislabeled
                # under the verb's class (`type a.txt 2> err.txt` classed the
                # WRITE target err.txt as READ). Fused forms (`>out.txt`,
                # `a>b.txt`, quoted `"a > b"`, `2>&1`) end with other chars and
                # carry no separate target -- single-token drop stays correct.
                if tok.endswith((">", "<")) and i < n:
                    i += 1   # withhold the presumed target (drop, never guess a class)
                continue
            new_args.append(tok)
            i += 1
        cleaned.append((verb, tuple(new_args)))
    return cleaned, incomplete


def _collect_redirects(node, nodes):
    """Redirect ladder rung 1 + the R1 read-redirect extension: walk the AST and
    return ``(effect_class, dest, dest_lead_quoted)`` for every write-op AND
    read-op RedirectNode, plus a flag for whether any heredoc/here-string was
    seen. The third element is the destination's leading-character quote
    provenance, read straight off the node (defaulting False on any node built
    before the field existed) so ``echo hi > "~/out.txt"`` resolves where bash
    actually writes it. Quote-awareness is
    the tokenizer's job -- a `>`/`<` inside a quoted arg never becomes a
    RedirectNode, so this only sees real targets. Heredoc bodies (`<<`/`<<<`) are
    inline stdin, not file paths: they carry NO extractable target, so they are
    flagged (the caller notes the exclusion) rather than turned into an effect."""
    _RedirectNode, _CompoundNode, _PipelineNode, _SubshellNode, _HeredocNode = nodes
    out: list[tuple[str, str, bool]] = []
    saw_heredoc = False
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, _RedirectNode):
            if isinstance(n.dest, str) and n.dest:
                _lq = bool(getattr(n, "dest_lead_quoted", False))
                if n.op in _WRITE_REDIR_OPS:
                    out.append(("WRITE", n.dest, _lq))
                elif n.op in _READ_REDIR_OPS:
                    out.append(("READ", n.dest, _lq))
            stack.append(n.target)
        elif isinstance(n, _CompoundNode):
            stack.append(n.left)
            stack.append(n.right)
        elif isinstance(n, _PipelineNode):
            stack.extend(n.stages)
        elif isinstance(n, _SubshellNode):
            stack.append(n.body)
        elif isinstance(n, _HeredocNode):
            saw_heredoc = True
    return out, saw_heredoc


def _resolve_shell(tname: str, params: dict, working_dir: str) -> EffectSet:
    # The VERB layer, imported lazily: `shell_verb_effects` imports `Effect` and
    # `_canon` from THIS module at load, so a module-level import here would be
    # the same partial-init cycle the module docstring documents.
    from server.engine_rebuild.confinement.shell_verb_effects import _pairs_to_effects

    command = params.get("command") or params.get("code") or ""
    if not isinstance(command, str):
        command = ""
    effects: list[Effect] = [Effect(str(Path(working_dir).resolve()), "EXECUTE", "cwd")]
    notes: list[str] = []
    incomplete = False
    spawn_argv: tuple[str, ...] = ()
    # T6 / ADR-073 rider 2 -- the honesty channel. Collects one entry per command
    # whose real targets were never inspected: an unmapped verb, or an archive
    # whose member list is unreadable. Becomes `analysis_skipped`, and NEVER
    # `resolution_incomplete` -- the latter routes to the ADR-056 never_auto
    # fail-safe, measured at a 69% over-card rate on an everyday corpus and
    # LA-rejected on that number. Truthfulness, not protection.
    skipped: list[str] = []

    if tname == "repl":
        # Python source: no static file-effect extraction. resolution_incomplete
        # STAYS False (design pin: a True cards every repl in bypass); analysis_skipped
        # carries the honest "not analyzed" signal machine-readably. The prose note is
        # retained so A3 band marker (e) keeps firing (belt-and-suspenders with the flag).
        notes.append("Python code: file effects not analyzed")
        return EffectSet(tname, tuple(effects), (), (), False, tuple(notes),
                         analysis_skipped=True)

    if not command.strip():
        return EffectSet(tname, tuple(effects), (), spawn_argv, incomplete, tuple(notes))

    if tname == "powershell":
        return _resolve_powershell(tname, command, working_dir, effects, notes, skipped)

    # bash (and any other _SHELL_TOOLS member): the sealed bash parser + the
    # redirect walk. Lazy imports break the load-time cycle (mirrors the file-tool
    # branch) and keep bash_parser off the PowerShell/repl paths.
    from server.engine_rebuild.bash_parser.walker import (
        collect_cmd_pairs,
        parse_bash_command,
    )
    from server.engine_rebuild.bash_parser.nodes import (
        CompoundNode,
        HeredocNode,
        PipelineNode,
        RedirectNode,
        SubshellNode,
    )
    from server.engine_rebuild.confinement.shell_verb_effects import (
        _note_unexpanded_substitutions,
        _path_bearing_args,
    )
    from server.engine_rebuild.confinement.recursive_reads import bash_recursive_reads
    rec: tuple = ()
    try:
        ast = parse_bash_command(command)
        # with_lead_quoted: the bash branch is the ONLY consumer of the
        # per-argument quote provenance (tilde expansion). Everyone else keeps
        # the 2-tuple pair shape.
        pairs = (collect_cmd_pairs(ast.root, with_lead_quoted=True)
                 if not ast.parse_failed else [])
        if ast.parse_failed or not pairs:
            incomplete = True
            notes.append("could not safely read this command -- asking instead of auto-running")
        if pairs:
            spawn_argv = (pairs[0][0], *pairs[0][1])
        # posix_shell=True: this branch's paths are handed to a POSIX-emulating
        # shell, so a rooted driveless path names a location only that shell's
        # mount table can resolve (design ruling §1, plan §2 M3).
        if _pairs_to_effects(pairs, working_dir, effects, notes, posix_shell=True,
                             skipped=skipped):
            incomplete = True
        if _add_hidden_reads(bash_hidden_read_targets(pairs), working_dir, effects,
                             notes, posix_shell=True):
            incomplete = True
        rec = bash_recursive_reads(pairs, command, working_dir, notes)  # homekeysearch
        # Substitution honesty (co-mandatory with the tokenizer dequote): a
        # path-bearing token that still carries `$VAR` / `$(...)` / a backtick
        # names a target we cannot know in advance. Flag it into the EXISTING
        # fail-safe channel rather than resolving it confidently-wrong.
        if _note_unexpanded_substitutions(_path_bearing_args(pairs), notes):
            incomplete = True
        # Redirect ladder rung 1 + R1 read-redirect extension: AST-exposed
        # write redirects -> WRITE, input redirect `<` -> READ.
        if not ast.parse_failed:
            redirs, saw_heredoc = _collect_redirects(
                ast.root,
                (RedirectNode, CompoundNode, PipelineNode, SubshellNode, HeredocNode),
            )
            # sbsfix-a: a write redirect into the null device writes nothing.
            redirs = [r for r in redirs if not (r[0] == "WRITE" and is_null_sink(r[1], "bash"))]
            if saw_heredoc:
                notes.append("heredoc/here-string body is inline input, not a file path")
            # A redirect DESTINATION is path-bearing by construction -- no
            # `_looks_like_path` filter applies to it, so it is scanned directly.
            if _note_unexpanded_substitutions([d for _c, d, _q in redirs], notes):
                incomplete = True
            for cls, dest, dest_lead_quoted in redirs:
                canon, err = _canon(dest, working_dir, posix_shell=True,
                                    lead_quoted=dest_lead_quoted)
                if canon is None:
                    notes.append(err)
                    incomplete = True
                    continue
                if err:
                    notes.append(err)
                if "*" in dest or "?" in dest:
                    notes.append(f"wildcard target: {dest!r}")
                effects.append(Effect(canon, cls, "redirect"))
        if _changes_folder(pairs, effects, notes, rec):
            incomplete = True
    except Exception:
        incomplete = True
        notes.append("could not safely read this command -- asking instead of auto-running")

    return EffectSet(tname, tuple(effects), (), spawn_argv, incomplete, tuple(notes),
                     analysis_skipped=bool(skipped), recursive_reads=rec)


def _resolve_powershell(tname: str, command: str, working_dir: str, effects: list,
                        notes: list, skipped: list) -> EffectSet:
    """The PowerShell half of ``_resolve_shell`` (moved out whole, CQ S:
    the function was over the sec-9 size limit)."""
    from server.engine_rebuild.confinement.shell_verb_effects import _pairs_to_effects
    spawn_argv: tuple[str, ...] = ()
    incomplete = False
    # Route through the engine's purpose-built PS tokenizer -- the SAME one the
    # sealed classifier uses (`PermissionEngine._classify_powershell`'s
    # `ps_command_pairs` call; cited by SYMBOL because the line number this
    # comment used to carry, `:971`, had already drifted onto a bare `)`)
    # -- instead of the bash
    # parser, which mangles PS-native syntax (backtick, single-quote, $env:).
    # ps_command_pairs is documented never-raise and produces the identical
    # (cmd_name, args) shape as collect_cmd_pairs, so the shared verb funnel
    # and the PS aliases already in the verb maps apply unchanged.
    from server.engine_rebuild.powershell_danger import (
        PS_OPAQUE_SENTINEL,
        ps_command_pairs,
    )
    pairs = ps_command_pairs(command)
    if not pairs or any(name == PS_OPAQUE_SENTINEL for name, _ in pairs):
        incomplete = True
        notes.append("could not safely read this command -- asking instead of auto-running")
    if pairs:
        spawn_argv = (pairs[0][0], *pairs[0][1])
    # PS redirect operators (`>`/`>>`/`<`) are absorbed into args by
    # ps_command_pairs (its lexer has no redirect grammar), so post-process them
    # OUT of the arg streams FIRST -- into WRITE/READ redirect effects for the
    # simple forms, fail-safe for ambiguous ones (R2) -- so the verb funnel never
    # misclassifies a redirect target or extracts a bare `>` as a phantom path.
    pairs, redir_incomplete = _ps_extract_redirects(pairs, working_dir, effects, notes)
    if redir_incomplete:
        incomplete = True
    # posix_shell is NOT set here, deliberately. PowerShell resolves a rooted
    # driveless path against the current drive -- measured 2026-08-01:
    # `Resolve-Path /tmp/f` returned `C:\tmp\f` and `Get-Content` read the
    # planted marker back. There is no mount table to be honest about, so
    # declining to resolve it would be an underclaim, not honesty.
    # `powershell=True` is the R2 walk discriminator. The src/dest verb
    # class spans two flag grammars (`Get-Alias cp` -> `Copy-Item`), and the
    # verb spelling is identical in both, so the BRANCH is the only thing
    # that can tell the funnel which grammar produced these pairs.
    if _pairs_to_effects(pairs, working_dir, effects, notes,
                         powershell=True, skipped=skipped):
        incomplete = True
    # Round 1 (CQ E): a folder listed down a pipeline into a stage that may
    # read the files (`Get-ChildItem ~/.ssh | Get-Content`) is read too.
    if _add_hidden_reads([(r, False) for r in ps_listing_read_targets(command)],
                         working_dir, effects, notes):
        incomplete = True
    from server.engine_rebuild.confinement.recursive_reads import ps_recursive_reads
    rec = ps_recursive_reads(pairs, command, working_dir, notes)  # homekeysearch
    if _ps_unresolved(pairs, working_dir, effects, notes, rec):
        incomplete = True
    return EffectSet(tname, tuple(effects), (), spawn_argv, incomplete,
                     tuple(notes), analysis_skipped=bool(skipped), recursive_reads=rec)


def _ps_unresolved(pairs, working_dir: str, effects: list, notes: list,
                   recursive=()) -> bool:
    """pathfloors items 11 and 14 for PowerShell: True when a path is known
    only when it runs, or follows a folder change."""
    # pathfloors item 14 (Astra finding 12): a `$variable`, `$env:X` or
    # `$( )` path is known only when it runs, so it is unresolved -- the
    # same scan the bash branch runs, in PowerShell's own grammar.
    from server.engine_rebuild.confinement.shell_verb_effects import (
        _note_unexpanded_substitutions,
        _path_bearing_args,
    )
    unresolved = bool(_note_unexpanded_substitutions(
        _path_bearing_args(pairs, powershell=True), notes))
    # `_path_bearing_args` mirrors the funnel for the verbs it knows; this
    # catches the rest exactly: any argument holding a variable that the
    # funnel DID turn into an effect path (`Add-Content $PSScriptRoot\x`).
    if _ps_variable_effect_paths(pairs, working_dir, effects, notes):
        unresolved = True
    if _changes_folder(pairs, effects, notes, recursive):
        unresolved = True
    return unresolved


def _add_hidden_reads(targets, working_dir: str, effects: list, notes: list,
                      **canon_kw) -> bool:
    """Round 1 (spec F1; CQ A, B, E): READ effects for the files a command reads
    without naming them to its reader (``hidden_reads``). True when one
    could not be resolved (the set is then incomplete)."""
    from server.engine_rebuild.confinement.shell_verb_effects import (
        _note_unexpanded_substitutions,
    )
    # `find $HOME/.ssh -exec ...`: a variable folder is known only at run time.
    unresolved = bool(_note_unexpanded_substitutions([r for r, _q in targets], notes))
    for raw, lead_quoted in targets:
        canon, err = _canon(raw, working_dir, lead_quoted=lead_quoted, **canon_kw)
        if err:
            notes.append(err)
        if canon is None:
            unresolved = True
            continue
        effects.append(Effect(canon, "READ", "shell_extraction"))
    return unresolved


def _ps_variable_effect_paths(pairs, working_dir, effects, notes) -> bool:
    """pathfloors item 14: True (with a note) when an argument that still holds
    a `$variable`, `$env:X`, `${...}` or `$( )` became one of *effects*' paths --
    the resolver took the variable's NAME for a folder, so the real target is
    unknown. An argument that is not a path (`Set-Content f.txt $text`) never
    matches an effect and is left alone."""
    from server.engine_rebuild.confinement.shell_verb_effects import _SUBSTITUTION_RE
    effect_paths = {e.path for e in effects}
    flagged = False
    for pair in pairs:
        for tok in pair[1]:
            if not (isinstance(tok, str) and _SUBSTITUTION_RE.search(tok)):
                continue
            canon, _note = _canon(tok, working_dir)
            if canon is not None and canon in effect_paths:
                notes.append(f"path contains a variable, so its real target is not "
                             f"knowable in advance: {tok!r} -- asking instead of auto-running")
                flagged = True
    return flagged


#: Commands that change the shell's folder, in bash and PowerShell spellings
#: (lower-case; PowerShell aliases included). A closed set by the shells' own
#: grammar: these are the builtins and cmdlets that move the working folder.
_FOLDER_CHANGE_VERBS = frozenset({
    "cd", "pushd", "popd", "chdir",
    "set-location", "push-location", "pop-location", "sl",
})


def has_folder_change(pairs) -> bool:
    """True when any command in *pairs* is a ``_FOLDER_CHANGE_VERBS`` word."""
    return any(isinstance(pair[0], str) and pair[0].lower() in _FOLDER_CHANGE_VERBS
               for pair in pairs)


def _changes_folder(pairs, effects, notes, recursive=()) -> bool:
    """pathfloors item 11 (Astra finding 11): after `cd x` / `Set-Location x`
    every relative path points somewhere this resolver did not look, so a
    command that changes folder AND has any file effect besides its own
    working folder (``effects[0]``) -- or any recursive read (homekeysearch
    fix 1: a search root is not a file effect) -- is unresolved, the never-auto
    card. The order of the parts is not read: a path before the change is
    judged the same way, which only adds a card. Returns True when it marked
    the set."""
    if len(effects) <= 1 and not recursive:
        return False
    if not has_folder_change(pairs):
        return False
    notes.append("the command changes folder first, so its file paths may point "
                 "somewhere else -- asking instead of auto-running")
    return True
