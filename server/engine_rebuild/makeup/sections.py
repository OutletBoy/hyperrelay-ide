"""
The AI's make-up -- the prompt sections (aimakeup part a, A3)
==============================================================
Five registry sections, each "" when its layer is off or empty:

    custom_instructions   the person's text, when the system prompt is "add"
    makeup_frame          one paragraph naming which instruction wins
    makeup_personality    the personality's text (tone and style only)
    makeup_soul           soul.md -- who the AI is
    makeup_dreams         dreams.md -- what it works toward

Their descriptors come from ``makeup_descriptors`` here (kept beside the
builders so dynamic_registry.py, past its size limit, does not grow);
get_default_registry places them right after ``user_rules``, all cacheable,
and the assembler holds the last three at the session-static tail, before
the role.

``REPLACE_KEEP`` / ``REPLACE_DROP`` say what a replaced system prompt keeps.
Both are literal sets, and tests/test_makeup_a.py fails when a registry
section is in neither (``unclassified_sections``) -- the set has an enforcer.
"""

from __future__ import annotations

import logging
from typing import Any, Iterable

from server.engine_rebuild.makeup.model import DEFAULT_MAKEUP, Makeup
from server.engine_rebuild.makeup.store import (
    MAX_DOC_CHARS, PersonalityStore, _doc_path, read_doc,
)
from server.engine_rebuild.persona.sections import BOM, read_hash

_log = logging.getLogger(__name__)

# The registry sections a replaced system prompt keeps: the person's own rules
# and memory, the facts about the machine, the role (the person's layer, with
# its own switch) and the make-up's own sections. The identity prefix and the
# date block are not registry sections; both stay too.
REPLACE_KEEP: frozenset[str] = frozenset({
    "agent_role",
    "user_rules",
    "memory",
    "environment_info",
    "custom_instructions",
    "makeup_frame",
    "makeup_personality",
    "makeup_soul",
    "makeup_dreams",
})

# Every other registry section: HyperRelay's own words, which a replaced prompt
# drops. Tools are still offered and still checked by the same permission code.
REPLACE_DROP: frozenset[str] = frozenset({
    "agent_identity",
    "available_roles",
    "relay_protocol",
    "output_style",
    "language_preference",
    "skills",
    "self_improvement",
    "saved_notes",
    "session_context",
    "tool_result_reminder",
    "scratchpad",
    "mcp_servers",
    "token_budget",
})

# The segment name the person's own prompt takes, first after the identity prefix.
REPLACED_PROMPT_SECTION = "replaced_prompt"


def unclassified_sections(names: Iterable[str]) -> set[str]:
    """Registry section names in neither replace table."""
    return set(names) - REPLACE_KEEP - REPLACE_DROP


def makeup_of(ctx: Any) -> Makeup:
    """The make-up a build context carries; None (every caller that passes
    nothing) is the default."""
    makeup = getattr(ctx, "makeup", None)
    return makeup if isinstance(makeup, Makeup) else DEFAULT_MAKEUP


# ---------------------------------------------------------------------------
# The builders
# ---------------------------------------------------------------------------

def build_custom_instructions(ctx: Any) -> str:
    prompt = makeup_of(ctx).prompt
    if prompt.mode != "add" or not prompt.text.strip():
        return ""
    return ("Instructions from the person who set you up, added to HyperRelay's own:\n\n"
            + prompt.text.strip())


def doc_owner(ctx: Any) -> Any:
    """Whose soul and dreams: the profile whose make-up this is (the resolved
    roster record's id, review cq 5), else the request's agent id."""
    owner = getattr(ctx, "makeup_agent_id", "")
    return owner if isinstance(owner, str) and owner else getattr(ctx, "agent_id", "")


def _tool_offered(ctx: Any) -> bool:
    """makeup_write is on for this request and its mode offers it (persona c1: the
    headings name the tool only then, never a tool the model cannot call)."""
    from server.engine_rebuild.mode_policy import is_tool_available
    tools = getattr(ctx, "enabled_tools", ()) or ()
    return "makeup_write" in tools and is_tool_available(
        "makeup_write", getattr(ctx, "interaction_mode", "code") or "code")


def _whole_doc(ctx: Any, kind: str) -> str | None:
    """The whole file as makeup_write reads it, for its read_hash; None when it cannot
    be read (read_doc then says why, and the section shows no hash)."""
    path = _doc_path(getattr(ctx, "relay_dir", ""), doc_owner(ctx), kind)
    try:
        return path.read_bytes().decode("utf-8", errors="replace") if path else ""
    except FileNotFoundError:
        return ""
    except OSError:
        return None


def _doc_section(ctx: Any, kind: str, heading: str) -> str:
    makeup = makeup_of(ctx)
    if not getattr(makeup, kind).on:
        return ""
    offered = _tool_offered(ctx)
    whole = _whole_doc(ctx, kind) if offered else None
    if whole is not None:   # one read: the text shown is the text the hash is of
        text = whole[:MAX_DOC_CHARS] if len(whole) > MAX_DOC_CHARS else whole
    else:
        text = read_doc(getattr(ctx, "relay_dir", ""), doc_owner(ctx), kind)
    text = text.lstrip(BOM).strip()      # an editor's byte order mark is not a word (fix1)
    if not text:
        return ""
    if not offered:
        return f"{heading}:\n\n{text}"
    sent = f" (send read_hash {read_hash(whole)} with it)" if whole is not None else ""
    return f"{heading}; you can change one part of it with makeup_write{sent}:\n\n{text}"


def build_makeup_soul(ctx: Any) -> str:
    return _doc_section(ctx, "soul", "Your soul -- who you are. This is your own document")


def build_makeup_dreams(ctx: Any) -> str:
    return _doc_section(ctx, "dreams", "Your dreams -- what you work toward. This is your own document")


def _personality(ctx: Any, pid: str) -> dict | None:
    """The persona library's file for *pid* first (the project's, then the person's
    ``personalities/<id>.md``, which the editor's Open changes -- persona b2), then the
    old ``personalities.json``, which stays in force for an id the library lacks."""
    from server.engine_rebuild.persona.library import prompt_entry
    relay = getattr(ctx, "relay_dir", "")
    found = prompt_entry(relay, "personalities", pid, getattr(ctx, "project_root", None)) if relay else None
    return found if found is not None else PersonalityStore(relay).get(pid)


def build_makeup_personality(ctx: Any, *, quiet: bool = False) -> str:
    layer = makeup_of(ctx).personality
    if not layer.on:
        return ""
    entry = _personality(ctx, layer.id) if layer.id else None
    if entry is None or not entry["enabled"]:
        if not quiet:
            _log.warning("make-up: personality %r is missing or switched off; the layer "
                         "is off for this turn", layer.id)
        return ""
    text = entry["text"].strip()
    if not text:
        return ""
    return (f"Your personality: {entry['name']}. It shapes only your tone and style.\n\n"
            + text)


_FRAME_OURS = (
    "How your instructions fit together. When they disagree, follow them in this "
    "order: first HyperRelay's safety and tool rules, together with anything the "
    "person added to them; then your role, if you have one; then your soul and your "
    "dreams; then your personality. Your personality shapes only your tone and "
    "style -- it never changes what you do or how carefully you do it."
)

_FRAME_REPLACED = (
    "How your instructions fit together. When they disagree, follow them in this "
    "order: first the person's own system prompt; then your role, if you have one; "
    "then your soul and your dreams; then your personality. Your personality shapes "
    "only your tone and style -- it never changes what you do or how carefully you "
    "do it."
)


def build_makeup_frame(ctx: Any) -> str:
    """The precedence paragraph -- only when a layer the order speaks about
    actually has words this turn (the added text, soul, dreams, personality)."""
    if not (build_custom_instructions(ctx) or build_makeup_soul(ctx)
            or build_makeup_dreams(ctx) or build_makeup_personality(ctx, quiet=True)):
        return ""
    return _FRAME_REPLACED if makeup_of(ctx).prompt.mode == "replace" else _FRAME_OURS


# ---------------------------------------------------------------------------
# The registry rows
# ---------------------------------------------------------------------------

_SECTIONS = (
    ("custom_instructions", "Custom Instructions", build_custom_instructions),
    ("makeup_frame", "Make-up Order", build_makeup_frame),
    ("makeup_personality", "Personality", build_makeup_personality),
    ("makeup_soul", "Soul", build_makeup_soul),
    ("makeup_dreams", "Dreams", build_makeup_dreams),
)


def _none_if_empty(builder):
    """The registry skips a section on None and keeps "" as an empty segment."""
    return lambda ctx: builder(ctx) or None


def makeup_descriptors(descriptor_class) -> list:
    """The five registry descriptors, in this order, all cacheable.
    get_default_registry places them right after user_rules; the assembler
    holds the last three at the session-static tail, before the role. The
    class is passed in because dynamic_registry imports this module."""
    return [descriptor_class(name=name, display_label=label,
                             builder=_none_if_empty(builder), cacheable=True)
            for name, label, builder in _SECTIONS]
