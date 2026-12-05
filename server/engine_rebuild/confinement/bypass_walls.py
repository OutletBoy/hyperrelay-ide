"""bypass_walls.py -- the single seam and wall table for bypass mode (truebypass).

In bypass mode every approval card (`ASK_USER`, `never_auto`, no tier) becomes an
automatic run (`SAFE_AUTO`), and ONLY the walls in `BYPASS_WALLS` stop a call:
the project switches (fix 4: a wrapper's outside write too), the catastrophic
floor (fix 3: a delete not ruled out), the IDE's own files and the live relay
folder (fix 1), and key files (fix 2: `curl -d @.env`; round 5: a home-wide
recursive read, and no name check on a SAFE_AUTO call). The catastrophic wall's
delete readers live in `bypass_delete_wall.py` (round 6). The walls read THIS
call's arguments and effect set, handed in by the dispatcher (`call_context`).
NOT PROMOTED (plan `## Cut`): with the double-check on, an always-ask or refused
action; a PowerShell command naming a key file unless it only lists names; and a
call whose effect step or gate failed (fix 8). Outside bypass nothing changes.
"""
from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import logging
import os
import re
from pathlib import Path
from typing import Any, Iterator, Optional

from server.engine_rebuild import mode_state
from server.engine_rebuild.confinement import person_only_routes, protected_paths, recursive_reads
from server.engine_rebuild.confinement.bypass_delete_wall import (
    delete_not_ruled_out,
    is_broad_root,
    working_dir,
)
from server.engine_rebuild.confinement.bypass_secret_args import (
    path_hits_secret as _path_hits_secret,
    shell_secret_arg as _shell_secret_arg,
)
from server.engine_rebuild.confinement.path_spelling import plain_spelling, resolve_plain
from server.engine_rebuild.confinement.reach import is_under
from server.engine_rebuild.key_shapes import KEY_SHAPES

_log = logging.getLogger(__name__)

__all__ = [
    "BYPASS_WALLS", "BYPASS_HONEST_LIMIT", "MAX_REASON_CHARS", "WALL_DENY_RULE",
    "WALL_CATASTROPHIC", "WALL_PROTECTED", "WALL_SECRET", "WALL_PERSON_ONLY",
    "BypassOutcome", "run", "refuse", "not_promoted", "bypass_outcome",
    "apply_bypass_yolo", "format_wall_refusal", "wall_from_reason",
    "is_bypass_mode", "call_context", "wall_outcome", "refusal_decision",
    "handed_call", "call_tool_name", "path_hits_protected_or_relay",
]

MAX_REASON_CHARS = 300

WALL_DENY_RULE = "deny_rule"
WALL_CATASTROPHIC = "catastrophic_floor"
WALL_PROTECTED = "protected_path"
WALL_SECRET = "secret_path"
WALL_PERSON_ONLY = "person_only_route"

# ONE source for both the engine's refusal text and the Security screen (B2, B5, K1).
# Named by label, never by number (fix 7).
BYPASS_WALLS: tuple[dict[str, str], ...] = tuple(
    {"id": wid, "label": label, "description": desc} for wid, label, desc in (
        (WALL_DENY_RULE, "Your project switches for outside writes, outside reads and web access",
         "When you switch on blocking writes outside the project, reads outside the project, "
         "or web access, bypass mode refuses those actions too, including a write made "
         "through another shell such as sh -c."),
        (WALL_CATASTROPHIC, "Catastrophic commands and system folders",
         "Recursive or forced deletes (rm -rf, Remove-Item -Recurse), find -delete on a whole "
         "drive or your home folder, a delete the safety check could not rule out, disk "
         "formatters, and writes into operating-system folders are refused, also when handed "
         "to another program to run (npm exec, uv run)."),
        (WALL_PROTECTED, "The IDE's own settings and relay files",
         "HyperRelay's own safety, permission, settings, and hook files and every file in the "
         "relay folder are never written, moved, or deleted by the AI, so it can never widen "
         "its own permissions."),
        (WALL_SECRET, "Key and secret files",
         "Key files (.env, SSH, cloud credentials) and the runtime secrets folder are never "
         "read, written, or sent, including an upload such as curl -d @.env."),
        (WALL_PERSON_ONLY,
         "This IDE's own buttons, reached from the AI's terminal or web tools",
         "A terminal command or web fetch that names one of this IDE's own addresses that "
         "act for you is refused: Allow and Approve, the mode switch, sending or steering a "
         "message, running a command, settings, keys, skills and MCP servers, file changes "
         "through the editor, and restarting the IDE."),
    )
)

BYPASS_HONEST_LIMIT: str = (
    "The walls for the IDE's own files and for key files cover every path bypass "
    "can see in advance, not paths a program invents while it runs (such as $(...), "
    "iex, or strings decoded at run time). "
    "Code passed as text (python -c, the REPL) is not looked inside. "
    "With 'Double-check risky actions' off, bypass also runs commands your other "
    "modes refuse, such as a script downloaded and run in one step. "
    "With 'double check risky actions' on, actions that always ask still ask, "
    "and actions your other modes refuse are still refused. "
    "PowerShell commands that name a key file are decided as in your other "
    "modes; a PowerShell command that only lists file names still runs. "
    "The wall for this IDE's own buttons reads the command as written, so it does not "
    "catch an address a program builds while it runs (from variables or joined "
    "strings), an address inside a file the AI wrote and then runs, or a port that "
    "forwards to this one (socat, ssh -L)."
)

_WALL_LABEL_BY_ID: dict[str, str] = {w["id"]: w["label"] for w in BYPASS_WALLS}
_WALL_ID_BY_LABEL: dict[str, str] = {w["label"].lower(): w["id"] for w in BYPASS_WALLS}

_WRITEISH_EFFECTS = frozenset({"WRITE", "DELETE"})
_WRITEISH_TOOL_IDS = frozenset(
    {"file_write", "write_file", "write", "file_edit", "patch_file", "edit",
     "file_delete", "delete_file", "move_file", "notebook_edit", "config"}
)
_POSTURE_NOTICE_IDS = frozenset({"out_of_workspace_write_block", "egress_posture",
                                 "read_confinement"})

#: CQ 5: a recursive read whose start folder is not known, in the gate's own words.
_UNPLACED = "a folder that cannot be placed before it runs"
# A Windows 8.3 short name: up to six characters, `~`, digits, an extension of up to three.
_SHORT_NAME = re.compile(r"^([^~.\s]{1,6})~\d+(?:\.[^.~]{0,3})?$")
_CATASTROPHIC_MARKERS = (
    "categorical danger pattern", "catastrophic pattern", "cloud-metadata egress endpoint",
    "system location", "protected system root", "path resolution failed",
    "start-process spawns a nested", "exceeds the safe decomposition depth",
    "wraps a blocked payload",
)

#: F2: THIS call's (tool, arguments, effect set), set by `call_context` around the
#: one `apply_yolo` step that reads it. Per thread and per task, never per chat.
_CALL: contextvars.ContextVar = contextvars.ContextVar("bypass_call", default=None)

_Call = tuple[str, dict]
_NO_CALL: _Call = ("", {})


@dataclasses.dataclass(frozen=True)
class BypassOutcome:
    """Result of `bypass_outcome`: run | refuse | not_promoted."""

    kind: str
    reason: str = ""
    wall: Optional[str] = None
    resolved_path: Optional[str] = None


def run(reason: str = "") -> BypassOutcome:
    return BypassOutcome(kind="run", reason=reason)


def refuse(reason: str, wall: Optional[str] = None,
           resolved_path: Optional[str] = None) -> BypassOutcome:
    return BypassOutcome(kind="refuse", reason=reason, wall=wall, resolved_path=resolved_path)


def not_promoted(reason: str = "") -> BypassOutcome:
    """A cut class (plan `## Cut`) or a call the walls cannot judge (fix 8):
    bypass leaves the decision as it stands."""
    return BypassOutcome(kind="not_promoted", reason=reason)


def _scrub_reason(text: str) -> str:
    return KEY_SHAPES.sub("[scrubbed]", text or "")


def _cut_reason(text: str) -> str:
    """Scrub the WHOLE reason, then cut it (F3): a key across the cut leaves no piece."""
    return _scrub_reason(text)[:MAX_REASON_CHARS]


def format_wall_refusal(wall_id: str, part: str = "") -> str:
    """Format the B3 model-facing wall refusal sentence."""
    label = _WALL_LABEL_BY_ID.get(wall_id, wall_id)
    base = (
        f"bypass mode still blocks this: {label}. "
        "Ask the person to do it, or to change the rule."
    )
    if part:
        clean_part = _scrub_reason(part.strip())[:120]
        if clean_part:
            base = f"{base} (blocked part: {clean_part})"
    return base


def wall_from_reason(reason: Optional[str]) -> Optional[str]:
    """Extract the `wall_id` from a B3 refusal reason string, or None."""
    if not reason or not isinstance(reason, str):
        return None
    marker = "bypass mode still blocks this:"
    low = reason.lower()
    idx = low.find(marker)
    if idx == -1:
        return None
    after = low[idx + len(marker):].strip()
    dot = after.find(". ask the person")
    label = after[:dot].strip() if dot != -1 else after.split(".")[0].strip()
    return _WALL_ID_BY_LABEL.get(label)


def is_bypass_mode(session_id: str) -> bool:
    """True only when *session_id* has the stored mode `'bypass'` right now, read
    through `mode_state.get_mode` (CQ 8). A child session is judged by its own
    mode, which the agent tool seeds "parent or stricter" (CQ 6)."""
    if not session_id or not isinstance(session_id, str):
        return False
    raw = mode_state.get_mode(session_id)
    return isinstance(raw, str) and raw.strip().lower() == "bypass"


@contextlib.contextmanager
def call_context(tool_name: str, params: Any, effect_set: Any) -> Iterator[None]:
    """F2: the dispatcher hands THIS call's tool, arguments and effect set to the
    `apply_yolo` step it wraps. A context value, never a store shared between
    calls: each thread and each task sees only its own, and it is gone after."""
    token = _CALL.set((str(tool_name or ""),
                       dict(params) if isinstance(params, dict) else {}, effect_set))
    try:
        yield
    finally:
        _CALL.reset(token)


def handed_call() -> Optional[tuple[str, dict, Any]]:
    """The (tool name, arguments, effect set) the dispatcher handed THIS call, or None
    for a direct engine call. Read by bypass and by auto (auto_walls)."""
    return _CALL.get()


def _relay_dir() -> str:
    """The LIVE relay folder, read through the protected-paths reader itself, so
    wall 4 guards the same folder `protected_roots` does (fix 1)."""
    return protected_paths._relay_dir()


def _tool_name(tool: Any, effect_set: Any, call: _Call) -> str:
    return str(
        getattr(tool, "name", None) or getattr(effect_set, "tool_name", "") or call[0] or ""
    ).lower()


def call_tool_name(tool: Any, effect_set: Any, call: _Call = _NO_CALL) -> str:
    """The call's tool name, lower-case, as the walls read it."""
    return _tool_name(tool, effect_set, call)


def _double_check_on() -> bool:
    """Is 'double check risky actions' (the A3 reviewer) on? Read through the
    reviewer's own loader, exactly as master reads it (fix 5); an unreadable
    store reads as the loader's fresh default (on: the safe side)."""
    from server.engine_rebuild.confinement import a3_overseer

    return bool(a3_overseer._load_config().enabled)


def _outside_write_hit(effect_set: Any, session_id: str) -> Optional[str]:
    """Fix 4: with the outside-write switch on, the first outside write by the
    gate's own reach predicate (the gate skips it for an always-ask card)."""
    root = working_dir(effect_set)
    if root is None:
        return None   # a file tool: its own origin applies the switch (permission_engine)
    from server.engine_rebuild.confinement.grant_singleton import get_grant_store
    from server.engine_rebuild.confinement.reach import first_carding_path
    from server.engine_rebuild.confinement.security_settings import live_settings

    if not live_settings().out_of_workspace_write_block:
        return None
    return first_carding_path(effect_set, get_grant_store(), session_id,
                              workspace_root=root, pointed=(), write_block=True)


def _check_user_deny_wall(decision: Any, effect_set: Any, tool: Any, call: _Call,
                          session_id: str = "") -> Optional[str]:
    """Wall 1: the project block switches."""
    notice_id = getattr(decision, "notice_id", "") or ""
    if notice_id in _POSTURE_NOTICE_IDS:
        return notice_id
    reason_low = (getattr(decision, "reason", "") or "").lower()
    if getattr(getattr(decision, "tier", None), "name", "") == "BLOCK":
        if "user deny" in reason_low or "deny rule" in reason_low:
            return "user_deny"
    if effect_set is not None:
        try:
            return _outside_write_hit(effect_set, session_id)
        except Exception:
            _log.warning("outside-write switch check errored; failing closed", exc_info=True)
            return "path_check_error"
    return None


def _check_catastrophic_wall(decision: Any, effect_set: Any, tool: Any,
                             call: _Call) -> Optional[str]:
    """Wall 3: critical-path and recursive deletes, a delete not ruled out,
    formatters, system folders."""
    reason_low = (getattr(decision, "reason", "") or "").lower()
    if getattr(getattr(decision, "tier", None), "name", "") == "BLOCK":
        if any(m in reason_low for m in _CATASTROPHIC_MARKERS):
            if "safety-state" not in reason_low and "secret/credential" not in reason_low:
                return getattr(decision, "resolved_path", None) or "rm"
    if effect_set is not None:
        from server.engine_rebuild.permission_engine import _matches_literal_system_marker

        for eff in getattr(effect_set, "effects", ()):
            if getattr(eff, "effect_class", "") in _WRITEISH_EFFECTS:
                if _matches_literal_system_marker(str(eff.path)):
                    return str(eff.path)
    return delete_not_ruled_out(decision, effect_set, call)


def _expand_83_in_relay(raw_path: str, relay_root: Path) -> Path:
    """Resolve a Windows 8.3 `~` short name or trailing dots. The folder is listed
    only for a name with the short-name shape, and the pick is the first match in
    name order, so it never depends on listing order (CQ 11)."""
    plain = plain_spelling(str(raw_path)) or str(raw_path)
    p = resolve_plain(plain)
    shape = _SHORT_NAME.match(p.name)
    if shape and p.parent.exists():
        stem_prefix = shape.group(1).lower()
        hits = sorted(c.name for c in p.parent.iterdir()
                      if c.name.lower().startswith(stem_prefix))
        if hits:
            return resolve_plain(p.parent / hits[0])
    return p


def path_hits_protected_or_relay(raw_path: str) -> bool:
    """Public read of wall 4's path test (auto_walls uses it for its protected-folder check)."""
    return _path_hits_protected_or_relay(raw_path)


def _path_hits_protected_or_relay(raw_path: str) -> bool:
    """True when *raw_path* is a protected safety file, sits inside the relay
    folder, or is an ancestor folder that holds a protected file."""
    # Through the module, so a path-check error (or a test's patch) fails closed.
    if protected_paths.is_protected_path(raw_path):
        return True
    rd = _relay_dir()
    relay_base = Path(rd) if rd else Path("relay")
    relay_root = resolve_plain(relay_base)
    resolved = _expand_83_in_relay(raw_path, relay_root)
    if protected_paths.is_protected_path(resolved):
        return True
    res_norm = os.path.normcase(str(resolved))
    relay_norm = os.path.normcase(str(relay_root))
    if res_norm == relay_norm or is_under(res_norm, relay_norm):
        return True
    broad = is_broad_root(raw_path, resolved, res_norm)
    for root in protected_paths.protected_roots(rd or None):
        root_norm = os.path.normcase(str(root))
        if res_norm == root_norm or is_under(res_norm, root_norm):
            return True
        if not broad and is_under(root_norm, res_norm):
            return True
    return False


def _is_protected_config_write(decision: Any, p_dict: dict, tier_name: str,
                               reason_low: str) -> bool:
    if (tier_name == "BLOCK" or getattr(decision, "never_auto", False)
            or "only the person, in settings, can change it" in reason_low
            or "protected safety section" in reason_low):
        return True
    # The config guard's own refusals arrive as door 1's BLOCK (read with the real
    # current value, so an unchanged saved key may be rewritten); only the reviewer's
    # section, which lives outside the config guard, is added here.
    fp = p_dict.get("field_path") if isinstance(p_dict, dict) else None
    return (p_dict.get("action") == "write" and isinstance(fp, str)
            and fp.strip().lower().startswith("a3_overseer"))


def _check_protected_wall(decision: Any, effect_set: Any, tool: Any,
                          call: _Call) -> Optional[str]:
    """Wall 4: HyperRelay permission, settings, and hook files and the relay
    folder (`protected_paths.py`, `config_write_guard.py`). Fails closed on
    any path check error."""
    p_dict = call[1]
    tname = _tool_name(tool, effect_set, call)
    reason_low = (getattr(decision, "reason", "") or "").lower()
    tier_name = getattr(getattr(decision, "tier", None), "name", "")
    if not tname and (
        reason_low.startswith("config write")
        or "only the person, in settings, can change it" in reason_low
    ):
        tname = "config"

    if tname == "config" and _is_protected_config_write(decision, p_dict, tier_name, reason_low):
        return str(p_dict.get("field_path") or "config")
    if "safety-state file" in reason_low or "protected-path floor" in reason_low:
        return getattr(decision, "resolved_path", None) or "protected_path"

    is_write_tool = (
        tname in _WRITEISH_TOOL_IDS
        or (tool is not None and not getattr(tool, "is_read_only", lambda _p: False)(p_dict))
    )
    try:
        if effect_set is not None:
            for eff in getattr(effect_set, "effects", ()):
                if getattr(eff, "effect_class", "") in _WRITEISH_EFFECTS:
                    if _path_hits_protected_or_relay(str(eff.path)):
                        return str(eff.path)
        res_path = getattr(decision, "resolved_path", None)
        if res_path and is_write_tool and tname not in ("bash", "powershell", "repl"):
            if _path_hits_protected_or_relay(str(res_path)):
                return str(res_path)
    except Exception:
        _log.warning("protected wall path check errored; failing closed", exc_info=True)
        return "path_check_error"
    return None


def _check_secret_wall(decision: Any, effect_set: Any, tool: Any,
                       call: _Call) -> Optional[str]:
    """Wall 5: secret and credential paths (`secret_paths.py`, runtime `secrets`
    folder, `bypass_secret_args`). Fails closed on any path check error."""
    reason_low = (getattr(decision, "reason", "") or "").lower()
    if "secret/credential path" in reason_low:
        return getattr(decision, "resolved_path", None) or "secret_path"
    try:
        if effect_set is not None:
            for eff in getattr(effect_set, "effects", ()):
                if _path_hits_secret(str(eff.path)):
                    return str(eff.path)
        res_path = getattr(decision, "resolved_path", None)
        if res_path and _path_hits_secret(str(res_path)):
            return str(res_path)
        if getattr(getattr(decision, "tier", None), "name", "") != "SAFE_AUTO":  # R4: names only
            shell_hit = _shell_secret_arg(effect_set, _tool_name(tool, effect_set, call), call[1])
            if shell_hit is not None:
                return shell_hit
    except Exception:
        _log.warning("secret wall path check errored; failing closed", exc_info=True)
        return "path_check_error"
    return None


def _check_person_only_wall(decision: Any, effect_set: Any, tool: Any,
                            call: _Call) -> Optional[str]:
    """Fifth wall (K1, L1-L5): refuses a tool call naming one of this server's
    person-only routes with an address that reaches it (person_only_routes). Fails
    closed on any matcher error."""
    tname = _tool_name(tool, effect_set, call)
    try:
        return person_only_routes.check_person_only_route(tname, call[1], effect_set)
    except Exception:
        _log.warning("person-only route wall check errored; failing closed", exc_info=True)
        return "route_check_error"


def _wall_refusal(wall: str, decision: Any, part: str = "") -> BypassOutcome:
    return refuse(format_wall_refusal(wall, part=part), wall=wall,
                  resolved_path=getattr(decision, "resolved_path", None))


def wall_outcome(decision: Any, effect_set: Any = None, tool: Any = None,
                 session_id: str = "", *, call: _Call = _NO_CALL) -> Optional[BypassOutcome]:
    """THE wall check, in order, for bypass AND auto (realauto-a H2, realauto-b K1):
    person-only routes, the deny rule, the secret paths, the protected paths, the
    catastrophic floor, then a recursive read reaching home's key folders (or
    unplaceable). Returns the first wall's `refuse`; `not_promoted` for cut 2
    (PowerShell naming a key file, no other wall hit); None when no wall applies.
    A wall that raises propagates: each caller fails closed."""
    hit_person = _check_person_only_wall(decision, effect_set, tool, call)
    if hit_person is not None:
        return _wall_refusal(WALL_PERSON_ONLY, decision, hit_person)

    hit1 = _check_user_deny_wall(decision, effect_set, tool, call, session_id)
    if hit1 is not None:   # F4: a project switch says which one, in its own words
        own = (getattr(decision, "reason", "") or "") if hit1 in _POSTURE_NOTICE_IDS else ""
        return _wall_refusal(WALL_DENY_RULE, decision,
                             own.removeprefix("confinement: ").split(" -- ")[0])

    # Wall 5 first, so a secret inside a compound command reports as the secret
    # wall. For PowerShell this is cut 2: not promoted, after walls 4 and 3.
    hit5 = _check_secret_wall(decision, effect_set, tool, call)
    ps_secret = hit5 is not None and _tool_name(tool, effect_set, call) == "powershell"
    if hit5 is not None and not ps_secret:
        return _wall_refusal(WALL_SECRET, decision, hit5)

    hit4 = _check_protected_wall(decision, effect_set, tool, call)
    if hit4 is not None:
        return _wall_refusal(WALL_PROTECTED, decision, hit4)

    hit3 = _check_catastrophic_wall(decision, effect_set, tool, call)
    if hit3 is not None:
        return _wall_refusal(WALL_CATASTROPHIC, decision, hit3)

    try:   # R1: a recursive read reaching home's key folders, or unplaceable (the gate's verdict)
        zone = recursive_reads.zone_verdict(effect_set)
    except Exception:   # fail closed
        zone = ("card", "")
    if zone is not None:   # after wall 3, so a home-wide delete keeps its own name
        return _wall_refusal(WALL_SECRET, decision, str(zone[1] or _UNPLACED))
    if ps_secret:
        return not_promoted("powershell names a key file (cut 2)")
    return None


def bypass_outcome(decision: Any, effect_set: Any = None, tool: Any = None,
                   session_id: str = "", *, call: _Call = _NO_CALL,
                   can_judge: bool = True) -> BypassOutcome:
    """Decide what happens in bypass mode: `run` | `refuse(reason)` |
    `not_promoted`. Only the named walls stop a call; every other ask runs --
    unless the walls could not judge it (*can_judge* False: the call's effect
    step or gate failed, fix 8), when it is not promoted."""
    walled = wall_outcome(decision, effect_set, tool, session_id, call=call)
    if walled is not None:   # a wall's refusal, or cut 2 (not promoted)
        return walled

    # The two cut classes (plan `## Cut`): left as the other modes decide them.
    # Cut 2 is decided inside `wall_outcome`. Cut 1 covers what the other modes
    # never run on their own -- an always-ask card, or a refusal no wall names (an
    # opaque nested payload) -- because the reviewer's band takes only plain asks.
    never_runs = getattr(decision, "never_auto", False) or (
        getattr(getattr(decision, "tier", None), "name", "") == "BLOCK"
    )
    if never_runs and _double_check_on():
        return not_promoted("never runs on its own, with the double-check on (cut 1)")
    if not can_judge:
        return not_promoted("the walls cannot judge this call: its effect step failed")

    raw_reason = (getattr(decision, "reason", None) or "").strip() or "no reason"
    promoted_reason = _cut_reason(f"auto-approved ({raw_reason})")
    return run(promoted_reason)


def refusal_decision(outcome: BypassOutcome, decision: Any) -> Any:
    """A wall's `refuse` as the BLOCK decision the AI reads (bypass and auto alike)."""
    from server.engine_rebuild.permission_engine import PermissionDecision, PermissionTier

    return PermissionDecision(
        tier=PermissionTier.BLOCK,
        reason=_cut_reason(outcome.reason),
        resolved_path=outcome.resolved_path,
        never_auto=False,
        card_kind="",
        notice_id=getattr(decision, "notice_id", "") or "",
    )


def apply_bypass_yolo(
    decision: Any,
    effect_set: Any = None,
    tool: Any = None,
    session_id: str = "",
) -> Any:
    """Convert `bypass_outcome` into a `PermissionDecision` for `apply_yolo`.

    Reads the context the dispatcher handed THIS call (F2, `call_context`). A
    tool call with no effect set had its effect step fail: the walls still refuse
    what they can see, and nothing is promoted (fix 8). A direct engine call with
    no tool call behind it (no context) is judged on the decision."""
    from server.engine_rebuild.permission_engine import PermissionDecision, PermissionTier

    handed = _CALL.get()
    call: _Call = _NO_CALL
    can_judge = True
    if handed is not None:
        call = (handed[0], handed[1])
        if effect_set is None:
            effect_set = handed[2]
        can_judge = effect_set is not None
    outcome = bypass_outcome(
        decision, effect_set=effect_set, tool=tool, session_id=session_id,
        call=call, can_judge=can_judge,
    )
    if outcome.kind == "not_promoted":
        return decision
    if outcome.kind == "refuse":
        return refusal_decision(outcome, decision)
    if getattr(decision, "tier", None) is PermissionTier.SAFE_AUTO and getattr(
        decision, "reason", ""
    ):
        if len(decision.reason) <= MAX_REASON_CHARS:
            return decision
        return dataclasses.replace(decision, reason=_cut_reason(decision.reason))
    if isinstance(decision, PermissionDecision):
        # Keep the inner decision's own card_kind by copying it whole: no new
        # card origin is constructed here (test_effect_card_payload census).
        return dataclasses.replace(
            decision,
            tier=PermissionTier.SAFE_AUTO,
            reason=_cut_reason(outcome.reason),
            never_auto=False,
            notice_id="",
        )
    return PermissionDecision(
        tier=PermissionTier.SAFE_AUTO,
        reason=_cut_reason(outcome.reason),
        resolved_path=getattr(decision, "resolved_path", None),
        never_auto=False,
        card_kind="",
        notice_id="",
    )
