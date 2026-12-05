"""bypass_secret_args.py -- the secret-argument reader for bypass wall 5 (truebypass).

Moved out of `bypass_walls.py` (sec-9 size; spec review item 6, fix round 4). It
answers one question for the bypass seam: does a shell command name a key file
as a literal argument? It reuses the secret-path oracle (`secret_paths`) and the
shells' own parsers (`bash_parser.walker`, `powershell_danger.ps_command_pairs`);
it never matches a path of its own.

Fix 2 (plan revision 2026-11-18): every argument is read, dash or not, with a
leading `@` stripped (`curl -d @.env`) and with the text after the first `=`
(`curl -F f=@.env` reads `.env`). A word holding `://` is a URL, never a path.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from server.engine_rebuild.confinement import secret_paths
from server.engine_rebuild.confinement.path_spelling import plain_spelling, resolve_plain

__all__ = ["path_hits_secret", "ps_names_only", "shell_secret_arg", "arg_candidates"]

#: Characters that let a PowerShell command call a member, run a script block or
#: build a value at run time -- `(Get-Item .env).OpenText()`, `$f.x`, `{ gc $_ }`.
_PS_CODE_CHARS = frozenset("(){}$@[]`")


def path_hits_secret(raw_path: str) -> bool:
    """True when *raw_path* is a secret/credential path (`secret_paths.is_secret_path`)
    or lies inside a `secrets` folder."""
    plain = plain_spelling(str(raw_path)) or str(raw_path)
    p = Path(plain)
    if secret_paths.is_secret_path(p):
        return True
    try:
        resolved = resolve_plain(p)
    except (OSError, ValueError):
        resolved = p
    if secret_paths.is_secret_path(resolved):
        return True
    parts_low = [part.lower() for part in p.parts] + [
        part.lower() for part in resolved.parts
    ]
    return "secrets" in parts_low


def ps_names_only(command: str, pairs: Any) -> bool:
    """True when a PowerShell command only lists names: every stage is an item
    producer or an object-shaping stage (`hidden_reads`' own two closed sets,
    so a producer piped to a reader is that module's read target, never this
    one's), and no character in it can call a member or hold code. Closed on
    purpose: anything else counts as a reader (cut 2, plan `## Cut`)."""
    from server.engine_rebuild.confinement.hidden_reads import _PS_OBJECT_ONLY, _PS_PRODUCERS
    from server.engine_rebuild.powershell_danger import _canon

    if not pairs or any(ch in _PS_CODE_CHARS for ch in command):
        return False
    for verb, _args in pairs:
        spellings = {str(verb).lower(), _canon(str(verb)).lower()}
        if not any(s in _PS_PRODUCERS or s in _PS_OBJECT_ONLY for s in spellings):
            return False
    return True


def _clean(text: str) -> str:
    return (text or "").strip().strip("\"'").strip()


def arg_candidates(raw_tok: str) -> list[str]:
    """Every spelling of a file one shell argument can name (fix 2).

    The whole word unless it is an option; the text after its first `=`; for an
    option, the text after its first `:` (PowerShell's `-Path:.env`); and each of
    those with a leading `@` stripped, including an `@` glued to a short option
    (`-d@.env`). A comma list is split. A word holding `://` is a URL: none."""
    tok = _clean(raw_tok)
    if not tok or "://" in tok:
        return []
    found: list[str] = []
    is_opt = tok.startswith("-")
    if not is_opt:
        found.append(tok)
    if "=" in tok:
        found.append(_clean(tok.split("=", 1)[1]))
    if is_opt and ":" in tok:
        found.append(_clean(tok.split(":", 1)[1]))
    if is_opt and "@" in tok:
        found.append(_clean(tok.split("@", 1)[1]))
    out: list[str] = []
    for cand in found:
        cand = _clean(cand.lstrip("@"))
        if not cand or "://" in cand:
            continue
        out.append(cand)
        if "," in cand:
            out.extend(_clean(part) for part in cand.split(",") if _clean(part))
    return out


def shell_secret_arg(effect_set: Any, tool_name: str, params: dict) -> Optional[str]:
    """Return the first literal shell argument that names a secret path, or None.

    Reads `effect_set.spawn_argv` plus `ps_command_pairs` (PowerShell) and
    `collect_cmd_pairs` (bash) so commands with unmapped verbs like
    `Expand-Archive -Path .env`, `-LiteralPath '.env'`, a positional `.env` or
    `curl -d @.env` get the same wall 5 check as `cat .env`."""
    tname = (tool_name or "").lower()
    raw_tokens: list[str] = []
    if effect_set is not None:
        spawn = getattr(effect_set, "spawn_argv", ()) or ()
        if len(spawn) > 1:
            raw_tokens.extend(str(tok) for tok in spawn[1:])
    cmd = params.get("command") if isinstance(params, dict) else ""
    if isinstance(cmd, str) and cmd.strip():
        if tname == "powershell":
            from server.engine_rebuild.powershell_danger import (
                PS_OPAQUE_SENTINEL,
                ps_command_pairs,
            )

            pairs = ps_command_pairs(cmd)
            if ps_names_only(cmd, pairs):
                return None   # opens no file: its spawn words are these same names
            for verb, args in pairs:
                if verb != PS_OPAQUE_SENTINEL:
                    raw_tokens.extend(str(a) for a in args)
        elif tname == "bash":
            from server.engine_rebuild.bash_parser.walker import (
                collect_cmd_pairs,
                parse_bash_command,
            )

            ast = parse_bash_command(cmd)
            if not ast.parse_failed:
                for pair in collect_cmd_pairs(ast.root):
                    raw_tokens.extend(str(a) for a in pair[1])
    for raw_tok in raw_tokens:
        for cand in arg_candidates(raw_tok):
            if path_hits_secret(cand):
                return cand
    return None
