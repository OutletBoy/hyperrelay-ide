"""
CAPA-1 T1 -- PromptProfile authority table (mode-class x provider-class).

Unit-level guard on server/engine_rebuild/prompt_profile.py.  Proves the profile
resolves for every canonical mode against both provider classes, that the
agentic profile carries the FULL static-block set (the byte-identity floor),
that conversational modes drop exactly the right blocks, that the 'semiauto'
frontend alias and unknown modes fail SAFE to the agentic profile (never a
conversational persona for an agentic session, never a crash), and that the
web_chat search-persona variant is gated on the threaded web-search-capable
bool (NOT re-derived from the provider -- the LA ruling: read the DATA).

Oracle: docs/superpowers/specs/2026-07-15-context-aware-prompt-assembly.md
(sec-2 mechanism + sec-3 personas) and the FIRE dispatch MODE-CLASS TABLE.
"""

import pytest

from server.engine_rebuild.mode_policy import CANONICAL_MODES
from server.engine_rebuild.prompt_profile import (
    PERSONA_AGENTIC,
    PERSONA_CONVERSATIONAL,
    PERSONA_CONVERSATIONAL_READ,
    PERSONA_CONVERSATIONAL_WEB_SEARCH,
    PromptProfile,
    _ALL_STATIC_LABELS,
    _CONVERSATIONAL_MODES,
    resolve_profile,
)

# The FIRE MODE-CLASS TABLE, restated as the test oracle.
_AGENTIC_MODES = ("code", "semi_auto", "auto", "plan", "bypass", "heartbeat")
_CONVERSATIONAL = ("strict_chat", "web_chat", "chat")

# Block labels the conversational modes drop (spec sec-2 + FIRE nuance).
_STRICT_WEB_DROP = frozenset(
    {"static_task_guidance", "static_tool_priority", "static_action_safety"}
)
_CHAT_DROP = frozenset({"static_task_guidance", "static_action_safety"})

_PROVIDER_CLASSES = ("anthropic", "ollama")  # a cloud rep + a keyless rep


# ---------------------------------------------------------------------------
# Universal resolution -- every cell yields a well-formed profile
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", CANONICAL_MODES)
@pytest.mark.parametrize("provider", _PROVIDER_CLASSES)
def test_every_mode_x_class_cell_resolves(mode, provider):
    profile = resolve_profile(mode, provider)
    assert isinstance(profile, PromptProfile)
    assert isinstance(profile.persona_id, str) and profile.persona_id
    assert isinstance(profile.include_blocks, frozenset)
    # include_blocks is always a subset of the authoritative label set.
    assert profile.include_blocks <= _ALL_STATIC_LABELS


# ---------------------------------------------------------------------------
# Agentic profile == the byte-identity floor (FULL block set, agentic persona)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", _AGENTIC_MODES)
@pytest.mark.parametrize("provider", _PROVIDER_CLASSES)
def test_agentic_modes_carry_full_block_set(mode, provider):
    profile = resolve_profile(mode, provider)
    assert profile.persona_id == PERSONA_AGENTIC
    assert profile.include_blocks == _ALL_STATIC_LABELS


def test_agentic_is_provider_invariant_in_capa1():
    """CAPA-1 persona output does not vary by provider class (CAPA-2 adds the
    provider-class-keyed budget columns)."""
    cloud = resolve_profile("code", "anthropic")
    keyless = resolve_profile("code", "ollama")
    assert cloud == keyless


# ---------------------------------------------------------------------------
# Conversational modes drop exactly the right blocks
# ---------------------------------------------------------------------------

def test_strict_chat_drops_task_tool_and_safety():
    # ADR-029 evolution (F2 fold 2026-07-15): strict_chat additionally drops
    # web_search_hygiene (no search exists in a zero-tool mode); the original
    # three coding-block drops still hold.
    profile = resolve_profile("strict_chat", "anthropic")
    assert profile.persona_id == PERSONA_CONVERSATIONAL
    assert profile.include_blocks == (
        _ALL_STATIC_LABELS - _STRICT_WEB_DROP - {"web_search_hygiene"}
    )
    # explicit: the four dropped blocks are absent
    assert "static_task_guidance" not in profile.include_blocks
    assert "static_tool_priority" not in profile.include_blocks
    assert "static_action_safety" not in profile.include_blocks
    assert "web_search_hygiene" not in profile.include_blocks


def test_chat_keeps_tool_priority_and_gets_read_persona():
    profile = resolve_profile("chat", "anthropic")
    assert profile.persona_id == PERSONA_CONVERSATIONAL_READ
    assert profile.include_blocks == _ALL_STATIC_LABELS - _CHAT_DROP
    # chat has read tools -> it KEEPS tool priority (the FIRE nuance)
    assert "static_tool_priority" in profile.include_blocks
    assert "static_task_guidance" not in profile.include_blocks
    assert "static_action_safety" not in profile.include_blocks


def test_web_chat_shares_strict_chat_block_set():
    plain = resolve_profile("web_chat", "anthropic", web_search_capable=False)
    assert plain.include_blocks == _ALL_STATIC_LABELS - _STRICT_WEB_DROP


# ---------------------------------------------------------------------------
# web_chat capability gate -- reads the threaded bool, both directions
# ---------------------------------------------------------------------------

def test_web_chat_capable_gets_search_persona():
    for provider in ("anthropic", "google", "openai", "xai"):
        profile = resolve_profile("web_chat", provider, web_search_capable=True)
        assert profile.persona_id == PERSONA_CONVERSATIONAL_WEB_SEARCH, (
            f"{provider} web_chat with capability True must get the search persona"
        )


def test_web_chat_not_capable_gets_plain_persona():
    for provider in ("deepseek", "ollama"):
        profile = resolve_profile("web_chat", provider, web_search_capable=False)
        assert profile.persona_id == PERSONA_CONVERSATIONAL, (
            f"{provider} web_chat (not search-capable) must get the plain persona"
        )


def test_capability_only_affects_web_chat():
    """A True bool on a non-web_chat conversational mode does NOT summon the
    search persona (the gate is web_chat-scoped)."""
    strict = resolve_profile("strict_chat", "anthropic", web_search_capable=True)
    assert strict.persona_id == PERSONA_CONVERSATIONAL
    chat = resolve_profile("chat", "anthropic", web_search_capable=True)
    assert chat.persona_id == PERSONA_CONVERSATIONAL_READ


# ---------------------------------------------------------------------------
# Fail-safe: alias + unknown -> agentic, never conversational, never crash
# ---------------------------------------------------------------------------

def test_semiauto_alias_resolves_like_semi_auto():
    aliased = resolve_profile("semiauto", "anthropic")
    canonical = resolve_profile("semi_auto", "anthropic")
    assert aliased == canonical
    assert aliased.persona_id == PERSONA_AGENTIC
    assert aliased.include_blocks == _ALL_STATIC_LABELS


@pytest.mark.parametrize("raw", ["frobnicate", "", None, "  ", "CODE", 42])
def test_unknown_mode_fails_safe_to_agentic(raw):
    profile = resolve_profile(raw, "anthropic")
    assert profile.persona_id == PERSONA_AGENTIC, (
        "an unknown/agentic-ambiguous mode must NEVER resolve to a "
        "conversational persona"
    )
    assert profile.include_blocks == _ALL_STATIC_LABELS


# ---------------------------------------------------------------------------
# Drift guards -- the profile's label set must track the assembler's producers
# ---------------------------------------------------------------------------

def test_all_static_labels_match_assembler_producers():
    """If the assembler adds/removes a static producer, this guard fails loudly
    so include_blocks (and the agentic byte-identity floor) stay correct."""
    from server.engine_rebuild.assembler import _STATIC_PRODUCERS

    producer_labels = frozenset(label for label, _ in _STATIC_PRODUCERS)
    assert _ALL_STATIC_LABELS == producer_labels, (
        "prompt_profile._ALL_STATIC_LABELS drifted from assembler._STATIC_PRODUCERS"
    )


def test_conversational_modes_are_a_subset_of_canonical():
    assert _CONVERSATIONAL_MODES <= frozenset(CANONICAL_MODES)
