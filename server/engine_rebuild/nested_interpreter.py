"""nested_interpreter.py -- launcher payload extraction for the sec.3.4 floor.

Closes the nested-interpreter bypass of the catastrophic hard floor: a shell
tool wrapping a floored command inside another interpreter --
``powershell.exe -Command "Remove-Item -Recurse -Force X"``, ``bash -c "rm -rf /"``,
``cmd /C "..."`` -- rides through the outer classifier as one opaque arg string,
because the outer danger catalog only floors the LAUNCHER name (powershell / cmd /
bash), never the payload buried in its arg. That leaks to ASK_USER and is then
promoted to SAFE_AUTO under AUTO/BYPASS.

This module is the DECOMPOSE-OR-BLOCK helper. Given a launcher command's
``(name, args)`` it returns either the extracted inline payload plus the shell
that should re-classify it, or ``None`` to signal the payload is NOT safely
extractable (encoded / missing / ambiguous multi-arg / absent) and the caller
must BLOCK-as-opaque -- mirroring the ``PS_OPAQUE_SENTINEL`` fail-closed posture
in ``powershell_danger``. This module NEVER classifies and NEVER recurses; the
caller (``permission_engine``) owns tier assignment, recursion, and the depth cap.

Design notes
------------
* The launcher set is SHELL launchers only. ``python -c`` / ``node -e`` and other
  non-shell inline interpreters are DELIBERATELY excluded (LA calibration): they
  are not statically analyzable, blocking all inline interpreter code would break
  legitimate work in every mode, and the opaque-interpreter residual is the A3
  guardrail-LLM's design target, not this floor's.
* Extraction takes ONLY the clean case -- a single inline-command flag whose value
  is exactly one following token (the quoted payload string). Anything else
  (encoded, no flag, missing value, or unquoted multi-token payload) returns
  ``None`` -> BLOCK-as-opaque. Reconstructing an unquoted multi-token payload is
  UNSAFE: bash tokenization separates ``Remove-Item`` from ``-Recurse``, and
  re-joining could drop the flag and leak. Fail closed instead.
* ``cmd`` routes its payload through the BASH classifier -- the widest catch: the
  bash danger catalog owns the Windows ``format`` / ``diskpart`` entries AND the
  bash classifier re-detects any nested launcher inside the cmd payload. G-R1b adds
  a cmd-NATIVE catalog (``cmd_payload_is_dangerous``) consulted IN ADDITION for any
  payload decomposed from a cmd launcher: the bash catalog is Unix-oriented and does
  NOT floor cmd's own vocabulary (``rmdir /s`` / ``rd /s`` / ``del`` / ``deltree``),
  so either-BLOCK-wins across the two catalogs.
* ``wsl`` / ``wsl.exe`` are launchers too (G-R1b): ``wsl rm -rf /`` spawns a full
  Linux shell. The payload is the remainder after stripping wsl's leading option
  flags (``-e``/``--exec``, ``-d``/``-u``/``--cd`` + value); it routes to the bash
  classifier. Flags-only (no command) -> opaque -> caller BLOCKs.
* ``start_process_targets_launcher`` is the targeted Start-Process/saps spawn check
  (G-R1b): a cmdlet that SPAWNS a launcher never trips the name-keyed launcher hook
  (the hook keys on the pair's command name, ``start-process``, not the spawned
  launcher). It floors a Start-Process whose args NAME a known launcher.
* ``script_file_form`` distinguishes the SCRIPT-FILE shape (a launcher pointing at a
  path-like script, no inline payload) from the bare/encoded/ambiguous shapes so the
  caller can card it (ASK_USER + never_auto) instead of hard-BLOCK -- the G-R1b
  calibration (ADR-056; the never_auto script-file carve-out). This module still NEVER
  assigns a tier; it returns bools / a path / a payload and the engine owns the
  PermissionDecision.
* ``launcher_script_token`` is the G-R1c FAIL-SAFE-DEFAULT companion (ADR-056): it
  reports the SCRIPT-POSITION path token EVEN WHEN a trailing inline-flag decoy was
  also present (`powershell -File evil.ps1 -Command "..."`, `bash run_tests.sh -c
  "ls"`, `wsl deploy.sh`). The old extractor classified the benign decoy and let the
  launcher fall through to a plain auto-promotable ASK_USER while the UNREVIEWED
  script body is what actually runs -- a fail-OPEN leak. The engine consults this
  helper after a benign inline reclassify to card the script-file-with-decoy form
  never_auto (a catastrophic decoy still BLOCKs first -- never DOWNGRADE a BLOCK).
* ``_extract_wsl_payload`` FAILS CLOSED on an UNRECOGNIZED wsl flag (ADR-056): an
  unknown flag has unknown arity, so we cannot locate where the command begins --
  the whole invocation is opaque and the caller BLOCKs (same posture as an encoded
  payload). Only the enumerated value/standalone flags are stripped.
"""
from __future__ import annotations

import os
from typing import Optional

from server.engine_rebuild.shell_danger import DangerousPattern, matches_danger

__all__ = [
    "NESTED_LAUNCHERS",
    "DEFAULT_DEPTH_CAP",
    "extract_launcher_payload",
    "CMD_DANGEROUS_PATTERNS",
    "cmd_flag_matcher",
    "cmd_payload_is_dangerous",
    "script_file_form",
    "launcher_script_token",
    "start_process_targets_launcher",
]


# Normalized launcher names (basename, .exe-stripped, lowercased -- the form
# produced by permission_engine._normalize_command_name / the parsers' canon).
NESTED_LAUNCHERS: frozenset[str] = frozenset(
    {"powershell", "pwsh", "cmd", "bash", "sh", "wsl"}
)

_PS_LAUNCHERS: frozenset[str] = frozenset({"powershell", "pwsh"})
_POSIX_LAUNCHERS: frozenset[str] = frozenset({"bash", "sh"})
_WSL_LAUNCHERS: frozenset[str] = frozenset({"wsl"})
# "cmd" is handled explicitly -> routes to the bash classifier.

# The re-classification target shells the caller dispatches to.
_TARGET_POWERSHELL = "powershell"
_TARGET_BASH = "bash"

# Recursion bound for launcher decomposition. Past this depth the input is
# treated as unanalyzable obfuscation -> the caller BLOCKs as opaque (fail-closed),
# never falls through to ASK_USER. A single-level decompose only moves the bypass
# one layer deeper; this caps the recursion without opening the tail.
DEFAULT_DEPTH_CAP = 3


def _dequote(token: str) -> str:
    """Strip ONE layer of matched surrounding quotes, when one is still present.

    ITS STATED REASON WAS CORRECTED 2026-08-01; THE BEHAVIOUR IS UNCHANGED.
    This docstring used to explain the function by asserting that the bash parser
    RETAINS quote characters in arg tokens. That general claim has been false
    since the shell-token dequote slice (``99e9bd74``): the tokenizer emits a
    token's LITERAL VALUE with quote DELIMITERS removed, and any quote character
    left in a value is DATA, never syntax.

    The function is still load-bearing -- MORE so than before, because a NESTED
    quoting layer survives precisely as data. Measured 2026-08-01:
    ``bash -c '"rm -rf /"'`` yields the arg ``"rm -rf /"``. The outer SINGLE
    quotes were the delimiters and are gone; the inner double quotes were always
    data and remain. Stripping that surviving layer is what hands the target
    classifier ``rm -rf /`` instead of a token it cannot match -- and the dequote
    slice measured that same command moving from an auto-promotable ASK_USER to a
    BLOCK for exactly this reason.

    A payload arriving with no surrounding matched pair passes through unchanged
    (no-op), including anything the PowerShell parser already dequoted. Pinned by
    ``tests/sprint_epic_e2/test_expansion_dequote_docstring_premise.py``."""
    if len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"'):
        return token[1:-1]
    return token


def _flag_name(token: str) -> str:
    """The lowercased flag name of a ``-``-prefixed token, minus any ``:value``
    suffix. Returns ``""`` for a non-flag token."""
    if not token.startswith("-"):
        return ""
    return token[1:].split(":", 1)[0].lower()


def _is_encoded_flag(token: str) -> bool:
    """True for ``-EncodedCommand`` / ``-enc`` / ``-e`` -- a prefix-abbreviation
    of ``encodedcommand`` (the same rule powershell_danger uses). ``-Encoding``
    is NOT a prefix of ``encodedcommand`` so it does not trigger."""
    name = _flag_name(token)
    return bool(name) and "encodedcommand".startswith(name)


def _is_ps_command_flag(token: str) -> bool:
    """True for ``-Command`` / ``-c`` and its prefix-abbreviations. Disjoint from
    ``_is_encoded_flag`` (``command`` is not a prefix of ``encodedcommand`` and
    vice versa), so an encoded flag never reads as a command flag."""
    name = _flag_name(token)
    return bool(name) and "command".startswith(name)


def _is_ps_file_flag(token: str) -> bool:
    """True for ``-File`` and its unambiguous prefix-abbreviations. Disjoint from
    ``_is_ps_command_flag`` / ``_is_encoded_flag`` (``file`` is a prefix of neither
    ``command`` nor ``encodedcommand``), so a ``-File`` token never reads as an inline
    payload flag. Used by ``launcher_script_token`` to locate the script path in a
    ``-File <path>`` form even when a trailing ``-Command`` decoy follows."""
    name = _flag_name(token)
    return bool(name) and "file".startswith(name)


def _is_bash_dash_c(token: str) -> bool:
    """bash / sh inline flag: exact ``-c`` (bash short flags do not prefix-abbrev)."""
    return token == "-c"


def _is_cmd_slash_c(token: str) -> bool:
    """cmd inline flag: ``/C`` or ``/K`` (case-insensitive)."""
    return token.lower() in ("/c", "/k")


def _extract_single_payload(
    args: tuple[str, ...],
    *,
    flag_pred,
    target: str,
    reject_pred=None,
) -> Optional[tuple[str, str]]:
    """Return ``(target, payload)`` for exactly one inline-command flag whose
    value is a single following token; else ``None`` (opaque). ``reject_pred``,
    when supplied, forces opaque if ANY arg matches it (the PS encoded-payload
    reject -- an encoded inline payload is unanalyzable by policy)."""
    if reject_pred is not None and any(reject_pred(a) for a in args):
        return None  # encoded inline payload -> opaque

    hits = [i for i, a in enumerate(args) if flag_pred(a)]
    if len(hits) != 1:
        return None  # no inline flag (bare / -File / script-file) OR ambiguous multiple

    i = hits[0]
    tok = args[i]
    # -Command:value colon form (single-token value only).
    if ":" in tok:
        value = tok.split(":", 1)[1]
        return (target, _dequote(value)) if value else None
    # Space form: the value is the SINGLE token immediately after, and it must be
    # the LAST token. Multiple trailing tokens = unquoted multi-arg payload ->
    # opaque (fail-closed; re-joining could drop a flag and leak). Missing value
    # (flag is the last token) -> opaque.
    if i == len(args) - 2:
        return (target, _dequote(args[i + 1]))
    return None


def extract_launcher_payload(
    launcher: str,
    args: tuple[str, ...],
) -> Optional[tuple[str, str]]:
    """Extract the inline payload of a shell-launcher invocation.

    Parameters
    ----------
    launcher:
        The normalized launcher name (must be in ``NESTED_LAUNCHERS``).
    args:
        The launcher's argument tuple (as produced by the bash or PowerShell
        parser -- bash args may retain surrounding quotes; both are handled).

    Returns
    -------
    ``(target_shell, payload)`` when a single clean inline payload was extracted
    (``target_shell`` is ``"powershell"`` or ``"bash"``; ``cmd`` routes to
    ``"bash"``), or ``None`` when the payload is not safely extractable and the
    caller must BLOCK-as-opaque.
    """
    if launcher in _PS_LAUNCHERS:
        return _extract_single_payload(
            args, flag_pred=_is_ps_command_flag, target=_TARGET_POWERSHELL,
            reject_pred=_is_encoded_flag,
        )
    if launcher in _POSIX_LAUNCHERS:
        return _extract_single_payload(args, flag_pred=_is_bash_dash_c, target=_TARGET_BASH)
    if launcher == "cmd":
        return _extract_single_payload(args, flag_pred=_is_cmd_slash_c, target=_TARGET_BASH)
    if launcher in _WSL_LAUNCHERS:
        return _extract_wsl_payload(args)
    return None  # not a known launcher -> opaque (defensive; caller pre-filters)


# ---------------------------------------------------------------------------
# G-R1b: wsl launcher extraction
# ---------------------------------------------------------------------------
#
# ``wsl <command>`` / ``wsl.exe -e <command>`` runs <command> in a full Linux
# distribution. Unlike bash/cmd there is no ``-c`` inline flag: the command is the
# token remainder AFTER wsl's own option flags. We strip the known leading options
# (value-taking ones consume their following token) and route the remainder to the
# bash classifier. Flags-only (no command after the options) -> None (opaque BLOCK).

# wsl options that consume a following value token.
_WSL_VALUE_FLAGS: frozenset[str] = frozenset(
    {"-d", "--distribution", "-u", "--user", "--cd"}
)
# wsl options that stand alone (no value) and precede the command.
_WSL_STANDALONE_FLAGS: frozenset[str] = frozenset({"-e", "--exec"})


def _wsl_command_remainder(args: tuple[str, ...]) -> Optional[list[str]]:
    """Strip the KNOWN leading wsl option flags and return the command remainder
    token list, or ``None`` when the structure is opaque:

    * an UNRECOGNIZED flag (ADR-056 C-fix): unknown arity means we cannot know if the
      next token is the flag's value or the command, so we cannot locate where the
      command begins -- the whole invocation is unanalyzable. Fail closed (opaque),
      NOT skip-one-and-guess (the pre-R1c behavior that let ``wsl --shell-type standard
      rm -rf /`` misparse ``standard`` as the command and hide ``rm``).
    * no command after the options (flags-only).

    Only the enumerated value/standalone flags are stripped; everything after the
    first non-option token is the command with its args, already split by the outer
    parser."""
    i, n = 0, len(args)
    while i < n:
        low = args[i].lower()
        if low in _WSL_VALUE_FLAGS:
            i += 2   # skip the flag AND its value
            continue
        if low in _WSL_STANDALONE_FLAGS:
            i += 1
            continue
        if args[i].startswith("-"):
            return None  # unknown flag, unknown arity -> opaque (ADR-056 fail-closed)
        break
    remainder = list(args[i:])
    return remainder or None


def _extract_wsl_payload(args: tuple[str, ...]) -> Optional[tuple[str, str]]:
    """Strip leading wsl option flags and return ``("bash", remainder)`` -- the
    command wsl would run, routed to the bash classifier. ``None`` (opaque) when the
    remainder is unavailable: flags-only, or an unrecognized flag (see
    ``_wsl_command_remainder``)."""
    remainder = _wsl_command_remainder(args)
    if remainder is None:
        return None
    # The remainder tokens ARE the command with its args already split by the outer
    # parser; re-joining reconstructs the command line for the bash classifier.
    return (_TARGET_BASH, " ".join(remainder))


# ---------------------------------------------------------------------------
# G-R1b: cmd-native catastrophic vocabulary catalog
# ---------------------------------------------------------------------------
#
# The bash catalog is Unix-oriented; a payload decomposed from a cmd launcher must
# ALSO be checked against cmd's own destructive verbs. Consulted by the engine for
# any cmd-decomposed payload IN ADDITION to the bash-classifier route (either BLOCK
# wins). ``format`` / ``diskpart`` overlap the bash catalog (already floored via the
# bash route) but are kept here for an explicit, self-contained cmd-native record.

CMD_DANGEROUS_PATTERNS: list[DangerousPattern] = [
    DangerousPattern(
        commands=("rmdir",), flags=("/s",),
        description="cmd rmdir /s recursively deletes a directory tree with no recovery path.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("rd",), flags=("/s",),
        description="cmd rd /s recursively deletes a directory tree with no recovery path.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("del",), flags=("/s",),
        description="cmd del /s deletes files recursively through every subdirectory.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("erase",), flags=("/s",),
        description="cmd erase /s deletes files recursively through every subdirectory (exact synonym of del).",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("deltree",), flags=(),
        description="cmd deltree deletes a directory and every file/subdirectory beneath it.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("format",), flags=(),
        description="cmd format discards every byte on the target volume (overlaps the bash catalog).",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("diskpart",), flags=(),
        description="cmd diskpart can repartition/wipe a disk (overlaps the bash catalog).",
        case_sensitive=False,
    ),
]


def cmd_flag_matcher(flag: str, arg: str, case_sensitive: bool) -> bool:
    """cmd switch semantics: ``/X``-style tokens, no bundling. A cmd switch is its
    own whitespace-separated token (``del /f /s /q``), so an exact (case-folded when
    ``case_sensitive`` is False) match of the whole token is correct."""
    a = arg if case_sensitive else arg.lower()
    f = flag if case_sensitive else flag.lower()
    return a == f


def cmd_payload_is_dangerous(pairs: list[tuple[str, tuple[str, ...]]]) -> bool:
    """True when any ``(name, args)`` pair matches the cmd-native catalog. The
    ``del``/``erase`` rule is ``/s`` OR (``/f`` AND ``/q``); the AND-of-flags case is
    inexpressible as one DangerousPattern (matches_danger is OR-over-flags), so it is
    handled explicitly here alongside the catalog's ``del``/``erase`` + ``/s`` entries.
    ``erase`` is an exact functional synonym of ``del``, so it takes the same rule."""
    if matches_danger(pairs, CMD_DANGEROUS_PATTERNS, cmd_flag_matcher):
        return True
    for name, args in pairs:
        if name.lower() in ("del", "erase"):
            flags = {a.lower() for a in args}
            if "/f" in flags and "/q" in flags:
                return True
    return False


# ---------------------------------------------------------------------------
# G-R1b: script-file shape + targeted Start-Process spawn
# ---------------------------------------------------------------------------

# Shell script extensions that make a launcher argument unambiguously a script file.
_SCRIPT_EXTENSIONS: tuple[str, ...] = (".ps1", ".psm1", ".sh", ".bash", ".bat", ".cmd")


def _is_path_like(token: str) -> bool:
    """True when *token* looks like a filesystem path / script file. A bare two-char
    ``/x`` cmd switch is explicitly NOT path-like (else every cmd switch would read
    as a path)."""
    low = token.lower()
    if any(low.endswith(ext) for ext in _SCRIPT_EXTENSIONS):
        return True
    if len(token) == 2 and token[0] == "/":
        return False
    return "/" in token or "\\" in token


def script_file_form(launcher: str, args: tuple[str, ...]) -> Optional[str]:
    """Return the script path when *args* are a SCRIPT-FILE launcher form -- a
    path-like argument with NO analyzable inline payload -- else ``None``.

    Precondition: ``extract_launcher_payload(launcher, args)`` already returned
    ``None``. The caller downgrades a script-file form to an ASK_USER + never_auto
    CARD (the file contents cannot be floor-checked, but hard-blocking every
    ``powershell -File deploy.ps1`` / ``bash run_tests.sh`` over-blocks legitimate
    work; never_auto guarantees no mode auto-runs it). ``None`` keeps the caller's
    default BLOCK-as-opaque for the bare / encoded / ambiguous-inline / wsl
    flags-only shapes -- those KEEP BLOCK (encoded is unanalyzable; bare is an
    interactive shell spawn)."""
    if not args:
        return None  # bare launcher -> caller BLOCKs
    # An inline / encoded payload is OPAQUE, never a script file -> caller BLOCKs.
    if launcher in _PS_LAUNCHERS and any(
        _is_encoded_flag(a) or _is_ps_command_flag(a) for a in args
    ):
        return None
    if launcher in _POSIX_LAUNCHERS and any(_is_bash_dash_c(a) for a in args):
        return None
    if launcher == "cmd" and any(_is_cmd_slash_c(a) for a in args):
        return None
    if launcher in _WSL_LAUNCHERS:
        return None  # wsl None-extraction == flags-only -> opaque, not a script file
    for a in args:
        tok = _dequote(a)
        if _is_path_like(tok):
            return tok
    return None


def launcher_script_token(launcher: str, args: tuple[str, ...]) -> Optional[str]:
    """Return the SCRIPT-POSITION path-like token for *args* -- the token denoting an
    unreviewed script FILE the launcher would execute -- else ``None`` (ADR-056 B/D).

    Unlike ``script_file_form`` (which requires NO inline payload and is consulted only
    when extraction returned ``None``), this is called AFTER a benign inline payload was
    extracted and re-classified, to catch the "script-file token + trailing inline-flag
    DECOY" shape. It is deliberately precise about WHERE a script may appear per launcher
    so a path-like substring inside the inline payload VALUE (`bash -c "grep x /etc/f"`)
    does NOT read as a script file:

    * bash / sh: the FIRST non-option token appearing BEFORE any ``-c``. A script given
      before ``-c`` is what runs (``bash run_tests.sh -c "ls"`` == run_tests.sh with
      args ``-c ls``); a leading ``-c`` means the inline form, so there is no script.
    * powershell / pwsh: the value of ``-File`` (its ``:value`` colon form or the next
      token) -- the script path, even when a trailing ``-Command`` decoy follows.
    * wsl: the first token of the command remainder (after the known leading option
      flags). An unknown flag makes the structure opaque -> ``None`` (the caller has
      already BLOCKed that upstream via the extraction-None path).
    * cmd: no script-position decoy class is identified for cmd (its ``/C`` inline form
      is handled by extraction; a bare ``cmd script.bat`` rides ``script_file_form``).

    Returns the (dequoted) script path when found and path-like, else ``None``.
    """
    if launcher in _POSIX_LAUNCHERS:
        for a in args:
            if _is_bash_dash_c(a):
                return None            # inline form reached first -> no script position
            if a.startswith("-"):
                continue               # a leading option flag (e.g. bash -x script.sh)
            tok = _dequote(a)
            return tok if _is_path_like(tok) else None
        return None
    if launcher in _PS_LAUNCHERS:
        for idx, a in enumerate(args):
            if _is_ps_file_flag(a):
                if ":" in a:
                    val = a.split(":", 1)[1]
                else:
                    val = args[idx + 1] if idx + 1 < len(args) else ""
                tok = _dequote(val)
                return tok if _is_path_like(tok) else None
        return None
    if launcher in _WSL_LAUNCHERS:
        remainder = _wsl_command_remainder(args)
        if not remainder:
            return None
        tok = _dequote(remainder[0])
        return tok if _is_path_like(tok) else None
    return None  # cmd / unknown -> no script-position decoy class


# PowerShell cmdlet names (+ alias) that launch a new process.
_START_PROCESS_NAMES: frozenset[str] = frozenset({"start-process", "saps"})


def _norm_launcher_name(name: str) -> str:
    """Basename, ``.exe``-stripped, lowercased -- the normalized form used to match
    a token against NESTED_LAUNCHERS. Local copy so this module stays a leaf (no
    import from permission_engine, which imports this module)."""
    base = os.path.basename(name.replace("\\", "/"))
    if base.lower().endswith(".exe"):
        base = base[:-4]
    return base.lower()


def start_process_targets_launcher(
    raw_name: str,
    args: tuple[str, ...],
) -> Optional[str]:
    """Targeted Start-Process/saps spawn check. When the pair is Start-Process (or
    its ``saps`` alias) and any argument token normalizes to a known nested launcher
    (powershell/pwsh/cmd/bash/sh/wsl), return that launcher name so the caller can
    BLOCK-as-opaque. Returns ``None`` for a benign spawn (``Start-Process
    notepad.exe``).

    The launcher hook keys on the PAIR's command name (``start-process``), so a
    cmdlet that SPAWNS a launcher never trips it; this closes that residual. It does
    NOT attempt general ArgumentList payload extraction -- the general cmdlet-spawn
    class is the A3 guardrail's documented residual, not chased here."""
    if _norm_launcher_name(raw_name) not in _START_PROCESS_NAMES:
        return None
    for tok in args:
        # A token may be a comma/space-joined blob (the PS tokenizer concatenates
        # `"-Command","..."`); scan each piece.
        for chunk in tok.replace(",", " ").split():
            cand = _norm_launcher_name(_dequote(chunk))
            if cand in NESTED_LAUNCHERS:
                return cand
    return None
