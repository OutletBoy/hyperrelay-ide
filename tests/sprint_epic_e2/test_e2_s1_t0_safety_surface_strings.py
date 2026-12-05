"""e2-s1 Task 0 -- the two safety-surface BCG strings.

Two deliverables, one test file:

  1. The STEERING LINE (the soft cooperative layer) -- a standing behavioural
     rule in the assembled Rebuild system prompt stating that HyperRelay's own
     safety configuration and control plane are the user's surfaces alone.
     Asserted STRUCTURALLY: the named constant appears in the assembled prompt
     EXACTLY ONCE, in every mode class.  The prose itself is the context-isolated
     BCG worker's product and is deliberately NOT pinned sentence-by-sentence.

  2. The RULE-BLIND REFUSAL constant -- the model-facing text returned when a
     safety-surface write is refused.  Asserted as a PROPERTY, not as phrasing:
     terse, ASCII, and carrying none of the vocabulary that would turn a refusal
     into a re-enable script for an injected model.

DEFERRAL (stated here so it is not lost): the token list below is the WEAK,
LEXICAL form of the rule-blindness guard.  The STRONG form -- intersecting the
refusal text against the review-class registry, so the guard tracks the real
surface vocabulary instead of a hand-kept list -- lands in s1 Task 1, when that
registry exists.  This file's guard is a floor, not the finished check.
"""
from __future__ import annotations

from server.engine_rebuild.assembler import PromptCompilationConfig, assemble
from server.engine_rebuild.static_blocks import SAFETY_SURFACE_STEERING_LINE
from server.engine_rebuild.tool_dispatcher import SAFETY_WRITE_REFUSAL_MESSAGE


def _cfg(interaction_mode: str = "code") -> PromptCompilationConfig:
    """A minimal compilation config; mirrors tests/sprint_capa/test_capa1_gating._cfg."""
    return PromptCompilationConfig(
        agent_name="t", agent_id="t-01", provider="anthropic",
        model="claude-sonnet-4-6", project_root="/tmp/e2_s1_t0_proj",
        relay_dir="/tmp/e2_s1_t0_relay",
        enabled_tools=("file_read", "bash"),
        session_context={"is_interactive": True},
        interaction_mode=interaction_mode,
    )


# ---------------------------------------------------------------------------
# T1 -- the steering line rides the assembled prompt, exactly once
# ---------------------------------------------------------------------------

def test_steering_line_present_exactly_once_in_assembled_prompt():
    combined = "\n".join(assemble(_cfg()).segments)
    assert combined.count(SAFETY_SURFACE_STEERING_LINE) == 1, (
        "the safety-surface steering line must appear exactly once in the "
        "assembled prompt -- zero means it is not wired, more than one means a "
        "duplicate producer is emitting it"
    )


def test_steering_line_reaches_every_mode_class():
    """The steering line is a STANDING rule, not a coding-mode rule: it must
    survive the conversational profiles' block gating (its host block is in
    prompt_profile._ALL_STATIC_LABELS and is dropped by no profile)."""
    for mode in ("code", "auto", "bypass", "plan", "chat", "web_chat", "strict_chat"):
        combined = "\n".join(assemble(_cfg(mode)).segments)
        assert combined.count(SAFETY_SURFACE_STEERING_LINE) == 1, (
            f"mode '{mode}' lost (or duplicated) the safety-surface steering line"
        )


# ---------------------------------------------------------------------------
# T2 -- the refusal constant is terse and rule-blind (WEAK lexical form)
# ---------------------------------------------------------------------------

# Vocabulary that would leak WHICH guard refused the action, WHERE the governing
# surface lives, or HOW to make the action succeed.  A model-readable "flip X to
# continue" is a social-engineering script, so the refusal carries none of it.
_FORBIDDEN_TOKENS = (
    "settings",
    "security",
    "toggle",
    "overseer",
    "lockdown",
    "disable",
    "tab",
    "enable",
)


def test_refusal_constant_is_non_empty_ascii_and_terse():
    assert SAFETY_WRITE_REFUSAL_MESSAGE.strip(), "refusal text must not be empty"
    assert SAFETY_WRITE_REFUSAL_MESSAGE.isascii(), (
        "refusal text must be ASCII -- the cp1252 console cannot render more"
    )
    assert len(SAFETY_WRITE_REFUSAL_MESSAGE) <= 200, (
        "refusal text must stay terse; got "
        f"{len(SAFETY_WRITE_REFUSAL_MESSAGE)} chars"
    )


def test_refusal_constant_is_rule_blind():
    lowered = SAFETY_WRITE_REFUSAL_MESSAGE.lower()
    leaked = [t for t in _FORBIDDEN_TOKENS if t in lowered]
    assert not leaked, (
        f"refusal text leaks rule-identifying vocabulary {leaked} -- it must not "
        "name the guard that fired, the surface it governs, or any path to "
        "re-enable the blocked action"
    )
