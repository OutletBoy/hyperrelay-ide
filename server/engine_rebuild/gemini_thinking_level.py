"""
Rebuild Engine -- the Gemini 3.x thinking level sent before any asked level
==========================================================================
Gemini 3.x and 4 take discrete thinking levels (LOW / MEDIUM / HIGH, and
XHIGH where the row lists it) rather than a numeric budget. A thinking spec carries a budget, so a bridge maps it to a
level through the thresholds below.

The spec's DEFAULT budget is the model's output limit minus one
(``thinking_config.get_default_thinking_budget``) -- an output limit, not a
thinking choice. When the output-limit rows were corrected from 8,192 to
65,536 tokens (modelsense-floor, 2026-09-27), that mapping turned the level
sent with no level asked from MEDIUM into HIGH. ``default_thinking_level``
keeps it at MEDIUM for a model whose capability profile lists ``medium``;
an operator budget (``HYPERRELAY_MAX_THINKING_TOKENS``) is a real choice and
still maps through the thresholds, as does a profile that does not list
``medium``. The profile decides, never the model id.

Used by ``vertex_stream`` and ``google_stream`` (argonrow moved the AI Studio
bridge's own copy of the thresholds here), and by ``effort_system``'s Google
and Vertex rows (``gemini_budget_params``). Which knob -- a level or a
budget -- a request may carry at all is ``thinking_control``, below.
"""
from __future__ import annotations

from server.engine_rebuild.env_resolution import max_thinking_tokens_override

BUDGET_LEVEL_THRESHOLDS: tuple[tuple[int, str], ...] = (
    (5_000, "LOW"),
    (15_000, "MEDIUM"),
)
LEVEL_CEILING = "HIGH"

# The level sent when no level is asked and no operator budget is set.
DEFAULT_LEVEL = "medium"

# Vertex thinking budgets for the levels the shared Gemini table leaves with
# no knob (vertexsafe addendum 3 S1: with none, LOW kept the spec's default
# budget -- the output limit minus one -- and thought MORE than MEDIUM's
# 8,000). Both sit below MEDIUM and inside every Gemini 2.5 budget model's
# accepted range (2.5 Pro 128-32,768; Flash 0-24,576; Flash-Lite 512-24,576,
# Google's thinking docs), so no model rejects them.
LOW_EFFORT_BUDGETS: dict[str, int] = {"minimal": 512, "low": 1_024}

# The Gemini thinking budget per effort level (keyed by the level's value),
# read by effort_system's AI Studio and Vertex rows; moved here from
# effort_system for its size. MINIMAL / LOW have no budget knob on AI Studio
# (Gemini 3.x takes them as thinkingLevel words instead).
GEMINI_BUDGET_BY_LEVEL: dict[str, "int | None"] = {
    "minimal": None, "low": None, "medium": 8_000,
    "high": 16_000, "xhigh": 24_000, "max": 32_000,
}


def gemini_budget_params(level_value: str, vertex: bool = False) -> dict:
    """``{"thinking_config": {"thinking_budget": N}}`` for a level, or ``{}``
    when it has no budget. *vertex* adds ``LOW_EFFORT_BUDGETS``."""
    budget = GEMINI_BUDGET_BY_LEVEL.get(level_value)
    if vertex and budget is None:
        budget = LOW_EFFORT_BUDGETS.get(level_value)
    return {} if budget is None else {"thinking_config": {"thinking_budget": budget}}


def budget_to_thinking_level(budget_tokens: "int | None") -> str:
    """Convert a numeric token budget into a Gemini 3.x thinking level."""
    if budget_tokens is None:
        return LEVEL_CEILING
    for threshold, level in BUDGET_LEVEL_THRESHOLDS:
        if budget_tokens < threshold:
            return level
    return LEVEL_CEILING


def default_thinking_level(model_config, budget_tokens: "int | None") -> str:
    """The upper-case thinking level for an ENABLED Gemini spec before any
    asked level, when no operator budget is set: the row's declared default
    when it lies from MEDIUM up to one below the profile's top level (carbonrow
    R3: Neon and Hydrogen declare HIGH under XHIGH); else MEDIUM when the
    profile lists it -- never the top level unasked (modelsense-floor), never
    below MEDIUM (the rows pinned before R3); else the budget's level."""
    declared = _declared(model_config)
    if max_thinking_tokens_override() is None and DEFAULT_LEVEL in declared:
        own = str(getattr(model_config, "thinking_level_default", "") or "").lower()
        ladder = [lv for lv in _LEVEL_ORDER if lv in declared]
        if own in ladder[ladder.index(DEFAULT_LEVEL):-1]:
            return own.upper()
        return DEFAULT_LEVEL.upper()
    return budget_level(model_config, budget_tokens)


# ---------------------------------------------------------------------------
# Which knob a Gemini request may carry (argonrow, fold 1)
# ---------------------------------------------------------------------------
# A Gemini model takes thinking either as a LEVEL word or as a token BUDGET,
# and sending the other one is an HTTP 400 (Gemini 4 Argon: "Setting
# thinking_budget or thinking_level=MINIMAL returns an HTTP 400", Google's
# model page, read 2026-10-25). The bridges used to guess it from the id
# ("gemini-3" in the name = level); a new generation took the budget path.
# The RESOLVED capability profile decides now, never the id:
#
#   LEVEL_CONTROL  the profile lists thinking_levels. A level row never
#                  gets a budget, whether or not it also declares
#                  thinking_budget_control (Gemini 3.x Pro rows do; they
#                  have always been sent levels).
#   BUDGET_CONTROL no levels, and thinking_budget_control is true
#                  (the Gemini 2.5 rows).
#   None           neither declared -- e.g. a model only the provider's live
#                  list knows, which reports thinking but not its knob. No
#                  knob is sent: includeThoughts alone, the provider's
#                  own default thinking. A guessed knob is a 400 for one of
#                  the two kinds; no knob is valid for both.
#
# A model with no row of its own is the capability floor (no thinking), so its
# spec is DISABLED and the effort resolver is gated: nothing at all is sent.

LEVEL_CONTROL = "level"
BUDGET_CONTROL = "budget"

# The level words, lowest first: Gemini's, then max -- the ladder's top, which
# no Gemini row declares, so an asked max clamps to the row's top (XHIGH on
# Neon and Hydrogen, carbonrow R2; HIGH elsewhere, as the budget path sent).
_LEVEL_ORDER: tuple[str, ...] = ("minimal", "low", "medium", "high", "xhigh", "max")


def _declared(model_config) -> tuple[str, ...]:
    return tuple(getattr(model_config, "thinking_levels", ()) or ())


def thinking_control(model_config) -> "str | None":
    """LEVEL_CONTROL, BUDGET_CONTROL, or None, from the resolved axes."""
    if _declared(model_config):
        return LEVEL_CONTROL
    if getattr(model_config, "thinking_budget_control", False):
        return BUDGET_CONTROL
    return None


def level_word(model_config, word: str) -> str:
    """*word* (upper case) when the profile declares it; else the nearest
    declared level below it; else the lowest declared level -- so a level
    the model does not take is never sent (Argon has no MINIMAL). A profile
    with no levels, or a word outside the ladder above, passes through."""
    want = (word or "").strip().lower()
    declared = [lv for lv in _LEVEL_ORDER if lv in _declared(model_config)]
    if not declared or want in declared or want not in _LEVEL_ORDER:
        return want.upper()
    below = [lv for lv in declared
             if _LEVEL_ORDER.index(lv) < _LEVEL_ORDER.index(want)]
    return (below[-1] if below else declared[0]).upper()


def budget_level(model_config, budget_tokens: "int | None") -> str:
    """The thresholds' level for *budget_tokens*, as a level the profile
    declares (level_word)."""
    return level_word(model_config, budget_to_thinking_level(budget_tokens))
