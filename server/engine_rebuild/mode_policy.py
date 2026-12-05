"""mode_policy.py -- the (mode x tier) matrix authority for HyperRelay chat modes.

Single server-side source of truth for AXIS-1 availability (which tool tiers a
mode exposes) and AXIS-2 approval posture (how an available tool clears). The
frontend mode catalogue is display-only; this module is what the permission
layer enforces. Stateless pure functions -- no session state lives here
(that is mode_state.py).

Oracle: docs/superpowers/specs/2026-06-27-c2-mode-system-design.md sec.4.
"""
from __future__ import annotations

import enum

__all__ = [
    "Tier",
    "CANONICAL_MODES",
    "RELAY_TOOL_NAMES",
    "WEB_REACH_TIERS",
    "UNGATED_CONTROL_TOOLS",
    "normalize_interaction_mode",
    "availability_tiers",
    "approval_posture",
    "tool_tier",
    "call_tier",
    "is_tool_available",
]


class Tier(enum.Enum):
    READ = "read"
    EDIT = "edit"
    EXECUTE = "execute"
    NET_READ = "net_read"
    # NET_SEARCH (websearch, 2026-11-14): a web search -- words the model chose,
    # sent to a search provider. Available wherever reads are (web chat
    # included), but ASKED in the approval modes like Claude Code's WebSearch;
    # quiet only in auto, bypass and the unattended heartbeat (approval_posture).
    NET_SEARCH = "net_search"
    # NET_FETCH (webfinish H4, 2026-11-14): reading one page the model named.
    # Its own tier so plan mode can offer it (asked, like Claude Code's WebFetch)
    # without opening NET_EGRESS, which also holds remote_trigger.
    NET_FETCH = "net_fetch"
    NET_EGRESS = "net_egress"
    # IMAGE_GEN is reserved (spec sec.4.1 footnote): no current tool maps to it, so granting
    # it is an honest no-op (no surfaced affordance) until the image-gen slice ships a tool
    # whose tool_tier() returns IMAGE_GEN. Forward-compatible.
    IMAGE_GEN = "image_gen"


CANONICAL_MODES = (
    "strict_chat", "web_chat", "chat", "plan",
    "code", "semi_auto", "auto", "heartbeat", "bypass",
)

_DEFAULT_MODE = "code"

# Legacy / frontend id -> canonical. Unknown falls through to _DEFAULT_MODE.
_LEGACY_ALIASES = {
    "semiauto": "semi_auto",   # the frontend ships 'semiauto' (no underscore)
    "orchestra": "code",       # Stable-only mode; no Rebuild equivalent -> safe default
}

# Standing rule (spec sec.3.2): relays route the conversation to a peer model -- never mode-gated.
RELAY_TOOL_NAMES = frozenset({"send_message", "agent"})

# Per-tool tier. A tool that is NEITHER in this table NOR in UNGATED_CONTROL_TOOLS is treated
# as consequential and FAIL-CLOSED (excluded from the restricted modes) -- see is_tool_available.
# That fail-safe default is deliberate for a security-policy module: a future un-classified tool
# must never auto-appear in strict_chat.
_TOOL_TIER = {
    # Files / shell / web (spec sec.3.1).
    "file_read": Tier.READ, "glob": Tier.READ, "grep": Tier.READ,
    "file_write": Tier.EDIT, "file_edit": Tier.EDIT, "file_delete": Tier.EDIT,
    "notebook_edit": Tier.EDIT, "soul_write": Tier.EDIT,
    "bash": Tier.EXECUTE, "powershell": Tier.EXECUTE, "repl": Tier.EXECUTE,
    "web_search": Tier.NET_SEARCH,
    "web_fetch": Tier.NET_FETCH,    # excluded from WEB-CHAT (spec sec.5); plan mode asks
    # Consequential-capable tools (most are expose_pending_stubs-gated today, but must be tiered
    # for when they enable). config=EXECUTE (NOT EDIT) because config_tool writes the yolo flag
    # (feature_flags.agentic_auto_approve) + the guardrail selector (security.skill_scanning) --
    # the model must never silently disable its own brakes; EXECUTE cards it in every mode but
    # bypass/auto (ADR-053). The shipped Slice-B carve-out (permission_engine
    # _PROTECTED_CONFIG_PREFIXES, never_auto) ALWAYS cards writes under security.* /
    # feature_flags.* -- even in bypass/auto -- the guardrail-self-protection floor, and the
    # load-bearing brake now that AUTO auto-runs the EXECUTE tier.
    "mcp": Tier.EXECUTE,
    "list_mcp_resources": Tier.NET_READ, "read_mcp_resource": Tier.NET_READ,
    "task_create": Tier.EXECUTE, "task_update": Tier.EXECUTE,
    "cron_schedule": Tier.EXECUTE,
    "remote_trigger": Tier.NET_EGRESS,
    "config": Tier.EXECUTE,
    # makeup_write and role_write=EXECUTE (NOT EDIT): semi_auto auto-runs EDIT, and a soul, dreams
    # or role edit, a chat's persona or role switch, or a write to the project's shared roles
    # outlasts the turn and sits in later prompts -- a page could steer it (ADR-049; persona-c2a fix2).
    "makeup_write": Tier.EXECUTE, "role_write": Tier.EXECUTE,
    # diary_write=EDIT: the diary never enters a prompt, so a steered entry changes nothing the AI obeys.
    "diary_write": Tier.EDIT,
    "enter_worktree": Tier.EDIT, "exit_worktree": Tier.EDIT,
    "team_create": Tier.EDIT, "team_delete": Tier.EDIT,
}

# Per-call tiers (persona c1b): a tool one of whose acts is graver than the rest.
# tool -> (the argument naming the act, the acts its tool tier covers -- the first is the
# default when the argument is left out --, the tier of every other call). Read only by
# call_tier, which the permission engine asks with the call's own arguments.
# diary_write: add and edit stay EDIT; a delete removes the person's words from their own
# folder, so it asks in code and semi_auto (EXECUTE), and auto and bypass run it.
_CALL_TIER = {
    "diary_write": ("action", ("add", "edit"), Tier.EXECUTE),
}

# Genuinely-benign control / metadata tools: available in EVERY mode (incl. strict_chat), never
# tier-filtered. Status reads + scratchpad + the user-facing question + de-escalation (task_stop)
# + mode-toggle controls. Anything NOT here and NOT in _TOOL_TIER is fail-closed (consequential).
UNGATED_CONTROL_TOOLS = frozenset({
    "todo_write", "ask_user_question", "sleep", "skill", "structured_output", "brief",
    "enter_plan_mode", "exit_plan_mode", "tool_search",
    "task_get", "task_list", "task_output", "task_stop",
    # Session-self-data reads (spec 2026-07-04): result_fetch pages back this
    # session's OWN offloaded tool output (task_output's exact class);
    # context_inspect reads this session's OWN context statistics. Neither
    # touches the filesystem, network, or any state outside the session.
    "result_fetch", "context_inspect",
})

_CONVERSATIONAL_READS = frozenset({Tier.READ, Tier.NET_READ, Tier.NET_SEARCH, Tier.IMAGE_GEN})
_ALL_TIERS = frozenset(Tier)

# AXIS-1: which tiers each mode exposes (spec sec.4.1).
_AVAILABILITY = {
    "strict_chat": frozenset(),
    "web_chat": frozenset({Tier.NET_READ, Tier.NET_SEARCH, Tier.IMAGE_GEN}),
    "chat": _CONVERSATIONAL_READS,
    # PLAN exposes reads + web like CHAT, PLUS the EDIT tier -- but the EDIT grant is
    # NARROWED to the plan-output dir by permission_engine._check_plan_mode_block (C2 F2):
    # file_write reaches the engine, the realpath-contained filter is the SOLE gate
    # (writes under <workspace>/plans/ auto; everything else BLOCK). No EXECUTE.
    # NET_FETCH: plan mode reads a page after asking (webfinish H4); NET_EGRESS
    # (remote_trigger) stays out.
    "plan": _CONVERSATIONAL_READS | frozenset({Tier.EDIT, Tier.NET_FETCH}),
    "code": _ALL_TIERS,
    "semi_auto": _ALL_TIERS,
    "auto": _ALL_TIERS,
    # heartbeat is fully UNATTENDED -- a card no human answers would stall it. So consequential
    # tiers are UNAVAILABLE (no-op beats hang) until A3's guardrail can auto-answer (spec sec.5).
    "heartbeat": _CONVERSATIONAL_READS,
    "bypass": _ALL_TIERS,
}

# Reads never card (spec sec.4.2): non-consequential tiers always auto.
_NON_CONSEQUENTIAL = frozenset({Tier.READ, Tier.NET_READ, Tier.IMAGE_GEN})

# The modes where a web search runs with no question (an ALLOW-list: every other
# mode, and every unknown mode -- which normalizes to 'code' -- asks). auto and
# bypass match Claude Code; heartbeat is unattended, so a question nobody can
# answer would stall it, and it searched quietly before this tier existed.
_SEARCH_QUIET_MODES = frozenset({"auto", "bypass", "heartbeat"})

# The tiers whose calls reach a site the model chose, and so meet the egress gate
# step and the dispatcher seam (confinement/egress.egress_inputs). Derived by
# tier, never by tool name, so a web tool added later meets the same gate.
WEB_REACH_TIERS = frozenset({Tier.NET_FETCH, Tier.NET_EGRESS})


def normalize_interaction_mode(raw):
    """Map a raw frontend/legacy mode token to a canonical mode. Unknown/None -> 'code'."""
    if not raw or not isinstance(raw, str):
        return _DEFAULT_MODE
    token = raw.strip().lower()
    if token in _AVAILABILITY:
        return token
    if token in _LEGACY_ALIASES:
        return _LEGACY_ALIASES[token]
    return _DEFAULT_MODE


def availability_tiers(mode):
    """AXIS-1: the frozenset of tiers the model may call in *mode*."""
    return _AVAILABILITY[normalize_interaction_mode(mode)]


def approval_posture(mode, tier):
    """AXIS-2: 'auto' or 'card' for an AVAILABLE tool's *tier* in *mode*.

    BLOCK is the spec sec.3.4 hard floor, decided in the permission engine -- never here.
    """
    m = normalize_interaction_mode(mode)
    if tier in _NON_CONSEQUENTIAL:
        return "auto"
    if tier is Tier.NET_SEARCH:
        return "auto" if m in _SEARCH_QUIET_MODES else "card"
    # Gated tiers: EDIT / EXECUTE / NET_FETCH / NET_EGRESS.
    if m in ("bypass", "auto"):
        # AUTO joined bypass's auto posture per ADR-053 (LA 2026-07-04) -- unlocked ahead of the
        # A3 guardrail-LLM, superseding the C2 safe-degrade-to-card interim. AUTO < BYPASS still
        # holds: the repl requires_approval veto stays bypass-only (repl CARDS in AUTO), and the
        # sec.3.4 BLOCK floors + never_auto carve-outs live in the permission engine untouched.
        return "auto"
    if m == "semi_auto" and tier is Tier.EDIT:
        return "auto"
    # code, heartbeat (degrade-until-A3), semi_auto (execute/egress),
    # and the conversational modes (unreached -- tier unavailable) all card.
    return "card"


def tool_tier(tool_name):
    """The tier of *tool_name*, or None when it is not in the tier table.

    None is ambiguous between 'benign control tool' and 'unclassified' -- callers deciding
    AVAILABILITY must use is_tool_available (which resolves that fail-closed), and callers
    deciding APPROVAL (Slice B) treat None as 'abstain -> defer to the permission engine's
    conservative classification', NEVER as 'auto'.
    """
    return _TOOL_TIER.get(tool_name)


def call_tier(tool_name, params=None):
    """The tier of ONE call: the tool's tier, raised for a call whose argument names a
    graver act (_CALL_TIER). Fail-closed: a call whose arguments are unknown (None, not a
    dict) or whose word is not one of the plain ones the tool tier covers gets the raised
    tier. A tool with no per-call row is its tool tier, whatever its arguments say."""
    base = _TOOL_TIER.get(tool_name)
    rule = _CALL_TIER.get(tool_name)
    if rule is None or base is None:
        return base
    key, plain, raised = rule
    if not isinstance(params, dict):
        return raised
    word = params.get(key, plain[0])
    return base if isinstance(word, str) and word in plain else raised


def is_tool_available(tool_name, mode):
    """AXIS-1: may the model call *tool_name* in *mode*?  Fail-closed.

    Relay tools (standing rule) and benign control/metadata tools are available in every mode.
    A tiered tool is available iff its tier is in availability_tiers(mode). A tool that is
    neither benign nor tiered is treated as consequential (EXECUTE) and therefore excluded from
    the restricted modes -- a future un-classified tool fails SAFE, never auto-appearing in
    strict_chat.
    """
    if tool_name in RELAY_TOOL_NAMES or tool_name in UNGATED_CONTROL_TOOLS:
        return True
    tier = _TOOL_TIER.get(tool_name)
    if tier is None:
        tier = Tier.EXECUTE   # fail-closed default for an unclassified, non-benign tool
    return tier in availability_tiers(mode)
