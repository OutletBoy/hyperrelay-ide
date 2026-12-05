"""prompt_profile.py -- the (mode-class x provider-class) prompt-assembly authority.

Single server-side source of truth for the PERSONA half of mode-awareness
(CAPA-1).  Mirrors ``mode_policy.py``'s single-authority pattern: a frozen
:class:`PromptProfile` is resolved ONCE per turn from the interaction mode (and,
for the web_chat search variant, a threaded web-search-capability bool) and
handed to the assembler as DATA.  The assembler stays pure -- it never reaches
into a broker or a capability layer; it reads the profile it is given.

Two axes, per spec sec-2:
  * MODE CLASS -- conversational vs agentic.  Conversational modes render a
    companionable general-assistant persona and drop the coding-task blocks;
    agentic modes render the current engineering persona and keep every block
    (BYTE-IDENTICAL to pre-CAPA-1 output -- the regression floor).
  * PROVIDER CLASS -- reserved here for CAPA-2's budget columns.  CAPA-1's
    persona output is provider-invariant; the web_chat search variant is gated
    on the threaded ``web_search_capable`` bool (the ADR-026 native-search axis,
    computed once at the parser), NOT re-derived from the provider string.

Fail-safe: an unknown / agentic-ambiguous mode resolves to the AGENTIC profile
-- never a conversational persona for an agentic session, never a crash.

Oracle: docs/superpowers/specs/2026-07-15-context-aware-prompt-assembly.md
sec-2 (mechanism) + sec-3 (personas) + the CAPA-1 FIRE MODE-CLASS TABLE.
"""
from __future__ import annotations

from dataclasses import dataclass

from server.engine_rebuild.mode_policy import normalize_interaction_mode

__all__ = [
    "PromptProfile",
    "resolve_profile",
    "PERSONA_AGENTIC",
    "PERSONA_CONVERSATIONAL",
    "PERSONA_CONVERSATIONAL_READ",
    "PERSONA_CONVERSATIONAL_WEB_SEARCH",
]


# ---------------------------------------------------------------------------
# Persona identifiers -- selected by mode class; the assembler maps each to an
# intro variant (see assembler._resolve_intro_block).
# ---------------------------------------------------------------------------

PERSONA_AGENTIC = "agentic"
PERSONA_CONVERSATIONAL = "conversational"
PERSONA_CONVERSATIONAL_READ = "conversational_read"        # chat: + read-affordance note
PERSONA_CONVERSATIONAL_WEB_SEARCH = "conversational_web_search"  # web_chat, search-capable


# ---------------------------------------------------------------------------
# Static-block label set -- MUST stay in sync with assembler._STATIC_PRODUCERS.
# Drift is caught by test_all_static_labels_match_assembler_producers; keeping
# it here (rather than importing the assembler) avoids an import cycle -- the
# assembler imports THIS module in the producer-gating path.
# ---------------------------------------------------------------------------

_ALL_STATIC_LABELS: frozenset[str] = frozenset({
    "static_intro",
    "static_system_rules",
    "static_task_guidance",
    "static_action_safety",
    "static_tool_priority",
    "web_search_hygiene",
    "static_communication_style",
    "static_response_efficiency",
    "static_session_guidance",
})

# Conversational modes drop the coding-task blocks (spec sec-2).  The FIRE
# nuance: `chat` has read tools, so it KEEPS static_tool_priority (and gains the
# read-affordance persona); strict_chat / web_chat have no file tools and drop
# tool priority too.
_STRICT_WEB_DROP: frozenset[str] = frozenset({
    "static_task_guidance",
    "static_tool_priority",
    "static_action_safety",
})
# F2 fold (2026-07-15): strict_chat has NO search at all (zero tool tiers, no
# native search), so the search-hygiene coaching block is dead weight there.
# web_chat and chat KEEP it -- they are the searching conversational modes.
_STRICT_ONLY_DROP: frozenset[str] = _STRICT_WEB_DROP | frozenset({
    "web_search_hygiene",
})
_CHAT_DROP: frozenset[str] = frozenset({
    "static_task_guidance",
    "static_action_safety",
})

# The conversational mode class (spec sec-2).  Everything else in CANONICAL_MODES
# -- code, semi_auto, auto, plan, bypass, heartbeat -- is agentic, as is any
# unknown mode (normalize_interaction_mode maps unknown -> "code").
_CONVERSATIONAL_MODES: frozenset[str] = frozenset({"strict_chat", "web_chat", "chat"})

# Precomputed conversational include-block sets.
_STRICT_BLOCKS: frozenset[str] = _ALL_STATIC_LABELS - _STRICT_ONLY_DROP
_WEB_BLOCKS: frozenset[str] = _ALL_STATIC_LABELS - _STRICT_WEB_DROP
_CHAT_BLOCKS: frozenset[str] = _ALL_STATIC_LABELS - _CHAT_DROP


@dataclass(frozen=True)
class PromptProfile:
    """The resolved per-turn assembly profile (CAPA-1 v1).

    ``persona_id``      -- which intro persona variant the assembler renders.
    ``include_blocks``  -- the frozenset of static-block labels to render;
                           the assembler filters _STATIC_PRODUCERS against it.

    Frozen so the resolved profile cannot mutate mid-assembly.  CAPA-2 adds
    budget columns (workspace_stack_budget, skills_budget) to this table
    WITHOUT re-deciding these fields (spec sec-6 / sec-0.4.6c).
    """

    persona_id: str
    include_blocks: frozenset[str]


# Shared immutable agentic profile (identical for every agentic mode + the
# unknown-mode fail-safe) -- the byte-identity floor.
_AGENTIC_PROFILE = PromptProfile(
    persona_id=PERSONA_AGENTIC,
    include_blocks=_ALL_STATIC_LABELS,
)


def resolve_profile(
    mode,
    provider: str,
    web_search_capable: bool = False,
) -> PromptProfile:
    """Resolve the :class:`PromptProfile` for *mode* (+ web-search capability).

    Args:
        mode: raw interaction-mode token (frontend/legacy accepted -- normalized
            via ``normalize_interaction_mode``: 'semiauto' -> 'semi_auto';
            unknown / empty / non-str -> 'code' = agentic fail-safe).
        provider: the raw record provider string.  Part of the (mode x provider
            class) resolution key per spec sec-2; RESERVED for CAPA-2's
            provider-class-keyed budget columns.  CAPA-1's persona output is
            provider-invariant -- the web_chat search variant is gated on
            *web_search_capable* (the threaded ADR-026 native-search bool), not
            re-derived from this string (LA ruling 2026-07-15: read the DATA;
            re-deriving a provider list at a second site is exactly what ADR-026
            forbids).
        web_search_capable: True iff the active model does native web search
            (``model_supports_web_search`` -- Anthropic/Google/OpenAI/xAI, minus
            claude_code; DeepSeek + all keyless/local classes False).  Only
            consulted for web_chat; a persona that promises search on a provider
            that cannot search would be a fake capability (spec sec-3 / sec-14).

    Returns:
        A frozen PromptProfile.  Agentic modes (and the fail-safe) get the FULL
        block set; conversational modes drop the coding-task blocks.
    """
    canonical = normalize_interaction_mode(mode)

    if canonical not in _CONVERSATIONAL_MODES:
        # code, semi_auto, auto, plan, bypass, heartbeat, and every
        # unknown-normalized-to-code mode -> the agentic byte-identity floor.
        return _AGENTIC_PROFILE

    if canonical == "chat":
        # Conversational + read tools: keep tool priority, add the read note.
        return PromptProfile(
            persona_id=PERSONA_CONVERSATIONAL_READ,
            include_blocks=_CHAT_BLOCKS,
        )

    # strict_chat / web_chat: no file tools -> drop tool priority too.
    # strict_chat additionally drops web_search_hygiene (F2: no search exists
    # there); web_chat keeps it (it is the searching mode).
    if canonical == "strict_chat":
        return PromptProfile(
            persona_id=PERSONA_CONVERSATIONAL,
            include_blocks=_STRICT_BLOCKS,
        )
    persona = (
        PERSONA_CONVERSATIONAL_WEB_SEARCH if web_search_capable
        else PERSONA_CONVERSATIONAL
    )
    return PromptProfile(
        persona_id=persona,
        include_blocks=_WEB_BLOCKS,
    )
