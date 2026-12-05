"""
CAPA-1 T3 -- profile-gated producers + conversational persona seam.

Two guarantees:
  1. THE REGRESSION PIN (load-bearing): an agentic (code-mode) assemble() emits
     a BYTE-IDENTICAL static-block section to the pre-CAPA-1 path -- every static
     producer, in order, with the engineering intro.  The agentic path must not
     move by one byte.
  2. Conversational modes actually gate: strict_chat/web_chat/chat drop the
     coding-task blocks and swap the engineering intro for the conversational
     persona (staged copy), with the chat read-affordance note and the
     capability-gated search variant selected correctly.

Oracle: docs/superpowers/specs/2026-07-15-context-aware-prompt-assembly.md
sec-2/sec-3 + the FIRE MODE-CLASS TABLE.  Assertions key on the machine block
labels (diagnostics.section_fingerprints) and the staged persona constants, not
on fragile prose.
"""
from __future__ import annotations

import hashlib

from server.engine_rebuild.assembler import (
    PromptCompilationConfig,
    _STATIC_PRODUCERS,
    assemble,
)
from server.engine_rebuild.persona_copy import (
    CHAT_READ_AFFORDANCE_NOTE,
    CONVERSATIONAL_INTRO,
    CONVERSATIONAL_INTRO_WEB_SEARCH,
)
from server.engine_rebuild.prompt_profile import _ALL_STATIC_LABELS

# A distinctive fragment of the agentic engineering intro (static_blocks._INTRO_TEXT).
_AGENTIC_INTRO_MARK = "interactive engineering partner"


def _cfg(interaction_mode="code", web_search_capable=False, provider="anthropic",
         enabled_tools=("file_read", "web_search", "bash")):
    return PromptCompilationConfig(
        agent_name="t", agent_id="t-01", provider=provider,
        model="claude-sonnet-4-6", project_root="/tmp/capa_proj",
        relay_dir="/tmp/capa_relay", enabled_tools=enabled_tools,
        session_context={"is_interactive": True, "skills_available": True},
        interaction_mode=interaction_mode,
        web_search_capable=web_search_capable,
    )


def _static_labels(payload):
    """The machine labels of the static blocks actually rendered."""
    return {
        fp.section_name
        for fp in payload.diagnostics.section_fingerprints
        if fp.section_name in _ALL_STATIC_LABELS
    }


def _static_block_segments(payload):
    """The static-block segments: everything between the identity prefix at
    index 0 and the end of the product-static class.

    C1 re-expression (same bytes, new metadata).  This used to slice
    ``segments[1:boundary_index]``, where ``boundary_index`` pointed AT the
    sentinel segment that sat between the static blocks and the dynamic ones.
    The sentinel is retired, so the equivalent anchor is BP1 -- the first cache
    breakpoint, which marks the LAST product-static block and closes the prefix
    ``segments[0..BP1]`` inclusive.  Hence ``[1 : BP1 + 1]`` where the old code
    said ``[1 : boundary_index]``: both yield exactly the static blocks, so
    what this regression pin guards is unchanged.
    """
    assert payload.cache_breakpoints, "expected a cache breakpoint for a full config"
    bp1 = payload.cache_breakpoints[0]
    assert bp1 > 0, "BP1 must fall after the identity prefix"
    return payload.segments[1:bp1 + 1]


# ---------------------------------------------------------------------------
# 1 -- THE REGRESSION PIN: agentic static section is byte-identical
# ---------------------------------------------------------------------------

def test_agentic_static_blocks_are_byte_identical_to_raw_producers():
    cfg = _cfg(interaction_mode="code")
    # The pre-CAPA-1 path: every producer, in registry order, empty-filtered.
    expected = [c for c in (p(cfg) for _, p in _STATIC_PRODUCERS) if c]
    payload = assemble(cfg)
    got = _static_block_segments(payload)
    assert got == expected, "agentic static section drifted from the raw producers"
    # golden hash equality (the T3 pin, stated as a hash)
    h = lambda blocks: hashlib.sha256("\n".join(blocks).encode("utf-8")).hexdigest()
    assert h(got) == h(expected)


def test_agentic_renders_all_blocks_and_the_engineering_intro():
    payload = assemble(_cfg(interaction_mode="code"))
    assert _static_labels(payload) == _ALL_STATIC_LABELS
    combined = "\n".join(payload.segments)
    assert _AGENTIC_INTRO_MARK in combined
    assert CONVERSATIONAL_INTRO not in combined


def test_unknown_mode_stays_on_the_agentic_path():
    """Fail-safe end to end: a bogus mode compiles the agentic persona, never a
    conversational one, never a crash."""
    payload = assemble(_cfg(interaction_mode="frobnicate"))
    assert _static_labels(payload) == _ALL_STATIC_LABELS
    assert _AGENTIC_INTRO_MARK in "\n".join(payload.segments)


# ---------------------------------------------------------------------------
# 2 -- conversational modes gate the blocks + swap the persona
# ---------------------------------------------------------------------------

def test_strict_chat_drops_coding_blocks_and_swaps_intro():
    payload = assemble(_cfg(interaction_mode="strict_chat"))
    labels = _static_labels(payload)
    for dropped in ("static_task_guidance", "static_tool_priority", "static_action_safety"):
        assert dropped not in labels, f"strict_chat must drop {dropped}"
    combined = "\n".join(payload.segments)
    assert CONVERSATIONAL_INTRO in combined
    assert _AGENTIC_INTRO_MARK not in combined  # the coding-IDE persona is gone


def test_chat_keeps_tool_priority_and_appends_read_note():
    payload = assemble(_cfg(interaction_mode="chat"))
    labels = _static_labels(payload)
    assert "static_tool_priority" in labels          # chat has read tools
    assert "static_task_guidance" not in labels
    assert "static_action_safety" not in labels
    combined = "\n".join(payload.segments)
    assert CONVERSATIONAL_INTRO in combined
    assert CHAT_READ_AFFORDANCE_NOTE.strip() in combined
    assert _AGENTIC_INTRO_MARK not in combined


def test_web_chat_capable_uses_search_intro_and_plain_when_not():
    capable = assemble(_cfg(interaction_mode="web_chat", web_search_capable=True))
    cap_combined = "\n".join(capable.segments)
    assert CONVERSATIONAL_INTRO_WEB_SEARCH in cap_combined

    plain = assemble(_cfg(interaction_mode="web_chat", web_search_capable=False))
    plain_combined = "\n".join(plain.segments)
    assert CONVERSATIONAL_INTRO_WEB_SEARCH not in plain_combined
    assert CONVERSATIONAL_INTRO in plain_combined
