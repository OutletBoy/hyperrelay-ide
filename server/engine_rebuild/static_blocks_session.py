"""
Rebuild Prompt Engine -- Static Blocks 8 and 9 (session guidance, web search)
==============================================================================
The two static producers that read the session: Block 8 lists the
affordances live in this session (question tool, shell passthrough,
sub-agent, skills), each gated on its own tool or flag; Block 9 is the
invariant web-search hygiene nudge.

Split out of :mod:`server.engine_rebuild.static_blocks` (staticgate S1,
2026-11-21) to keep that module under the sec-9 size limit.  The text and
the gating are moved unchanged; ``static_blocks`` re-exports both
producers, so every existing import keeps working.  Every string here is
authored from behavioural intent statements per the clean-room protocol.
"""

from __future__ import annotations


# ===================================================================
# Block 8 -- SESSION GUIDANCE
# ===================================================================
#
# BCG: Stage 1 -- Intent declarations (four affordances, four cross-cutting)
#
# Intent A (AskUserQuestion): The block must communicate to the model that a
# targeted question-to-user capability is currently wired into the session,
# suited for resolving ambiguous prerequisites before initiating consequential
# or hard-to-reverse actions.
#
# Intent B (Shell-bang): The block must communicate to the model that a
# designated single-character prefix is active in this session, enabling
# direct passthrough of a command to the underlying shell when an operation
# requires bypassing conversational mediation.
#
# Intent C (Agent): The block must communicate to the model that it can
# delegate a bounded workload to a freshly contextualized sub-agent when the
# task benefits from scope isolation and a self-contained working context.
#
# Intent D (Skills): The block must communicate to the model that a set of
# named, pre-defined procedural routines is registered in this session and
# can be invoked by their declared names.
#
# Intent E (Conditional gating): Each affordance entry must be conditioned on
# that affordance's backing tool or feature being present in the active
# session's enabled roster.
#
# Intent F (Descriptive framing): The block must present its content as a
# description of what is presently available to the model, not as directives
# or behavioral rules.
#
# Intent G (Omit absent): The block must omit any mention of affordances that
# are not enabled in the current session.
#
# Intent H (Empty guard): The builder function must produce no output when
# none of the tracked affordances are present.
#
# BCG: Stage 2 -- Structural divergence self-audit
#
# - Directive count: The block uses a single opening sentence followed by
#   one bullet per enabled affordance. Count is data-driven (0-4 bullets
#   depending on session state) rather than any fixed number from any
#   reference.
#
# - Sub-topic ordering: Question tool -> shell passthrough -> sub-agent
#   delegation -> skills catalog. Ordering is determined by dependency
#   depth: question tool is the most atomic (one interaction), skills
#   are the most structural (pre-built routines).
#
# - Sentence architecture: The opening line uses a present-tense
#   capability statement with a time-scoped qualifier ("in this session").
#   Each bullet names the capability surface, then its qualifying condition
#   and intended use context, separated by an em dash. No clause follows
#   the subject-verb-comma-conditional pattern of any reference seen.
#
# - Illustrative examples: The question-tool framing uses "ambiguous
#   starting conditions" as the exemplar use case; the shell-bang uses
#   "!" as the designated prefix character; the agent bullet uses
#   "self-contained task" as the bounding criterion; the skills bullet
#   uses "named routines" to distinguish from ad-hoc behavior.  All
#   independently derived from the intent statements.
#
# - Metaphor and framing: "currently wired" for active-connection status;
#   "bypass conversational mediation" for shell-bang passthrough;
#   "scope isolation" for sub-agent delegation. No borrowed metaphors.
#
# BCG: Stage 3 -- Substitution test
# If all reference material were deleted from disk and this text were
# composed tomorrow from the eight intent statements alone, the author
# would produce a structurally similar result: a present-capability
# introduction, per-affordance bullets each naming the mechanism and its
# qualifying context, conditional emission, and empty-guard behavior.
# The specific word choices would differ in detail but the architecture
# is derived entirely from the intent contract.

_SESSION_GUIDANCE_HEADER: str = (
    "The following capabilities are active in this session:"
)

# Per-affordance text fragments -- each is a bullet point body (without the
# leading "- " marker, which the assembler adds).  Authored from the intent
# declarations above; the gating logic lives in the producer function.

_GUIDANCE_ASK_USER: str = (
    "**Targeted question to operator** -- the `ask_user_question` instrument "
    "is wired in.  Use it to surface a specific, focused query when the "
    "current task has ambiguous starting conditions or when a misstep would be "
    "hard to reverse."
)

_GUIDANCE_SHELL_BANG: str = (
    "**Shell passthrough** -- a `!` prefix on any input line sends that "
    "line directly to the underlying shell, bypassing conversational "
    "mediation.  This path is available when a raw command needs to reach "
    "the system without tool-call overhead."
)

_GUIDANCE_AGENT: str = (
    "**Sub-agent delegation** -- the `agent` instrument is registered.  "
    "Delegate a self-contained task to a freshly initialized sub-agent when "
    "the work benefits from an isolated context and a clean working scope "
    "separate from this session."
)

_GUIDANCE_SKILLS: str = (
    "**Skills catalog** -- named procedural routines are loaded for this "
    "session.  Invoke a skill by its declared name to run a pre-built "
    "sequence of steps for recurring task patterns."
)


def produce_session_guidance_block(
    enabled_tools: list[str] | tuple[str, ...],
    shell_escape_enabled: bool = False,
    skills_available: bool = False,
) -> str:
    """Describe session-specific affordances that supplement the base tool set.

    Emits a descriptive paragraph listing each capability that is currently
    live in the session.  The function is purely declarative: it reports
    what is present, not what the model must do.

    Args:
        enabled_tools: Sequence of active tool names for this session.
            Controls ``ask_user_question`` and ``agent`` affordance gating.
        shell_escape_enabled: ``True`` when the session's input layer
            interprets a leading ``!`` character as a direct shell passthrough.
            Sourced from ``session_context["shell_escape_enabled"]``.
        skills_available: ``True`` when at least one named skill routine is
            loaded and callable in this session.
            Sourced from ``session_context["skills_available"]``.

    Returns:
        A plain string listing the active affordances, or ``""`` when none of
        the four tracked capabilities are enabled.  Empty strings are filtered
        by the assembler's standard empty-block guard.
    """
    bullets: list[str] = []

    if "ask_user_question" in enabled_tools:
        bullets.append(f"- {_GUIDANCE_ASK_USER}")

    if shell_escape_enabled:
        bullets.append(f"- {_GUIDANCE_SHELL_BANG}")

    if "agent" in enabled_tools:
        bullets.append(f"- {_GUIDANCE_AGENT}")

    if skills_available:
        bullets.append(f"- {_GUIDANCE_SKILLS}")

    if not bullets:
        return ""

    return _SESSION_GUIDANCE_HEADER + "\n\n" + "\n".join(bullets)


# ===================================================================
# Block 9 -- WEB SEARCH HYGIENE
# ===================================================================
# 100% gap-derived.  No equivalent section exists in the Stable engine.
# Composed via the Blind Composition Gate by a sec.4.5.9 context-isolated
# worker: no reference material (reference material extractions or annotated
# guides) was loaded in the authoring session, so the prose is independent
# by construction.  The behavioural requirements trace to the Lead
# Architect's own live observations, not to any reference.
#
# BCG: Stage 1 -- Intent declaration
# This block must steer the model toward economical web search: issue one
# well-formed query and search again only to refine when the first result
# set is inadequate, and write concise query strings without mechanically
# attaching the current year or year ranges, since the current date is
# already supplied to the model elsewhere in the prompt.
#
# BCG: Stage 2 -- Structural divergence self-audit
# - Directive count: two sentences -- one on invocation economy, one on
#   query form plus the year-padding habit.  Deliberately lighter than the
#   multi-bullet blocks above; the cue is narrow and a list would over-
#   weight it.
# - Sub-topic ordering: search economy first, then query construction.
# - Sentence architecture: each sentence pairs an imperative lead with a
#   dash-introduced qualifying clause; no reference structure was in context
#   to mirror.
# - Illustrative examples: "a span of years" stands in for range-padding
#   (the "2025 2026"-style habit); independently chosen, drawn from no
#   reference list.
# - Metaphor and framing: "well-aimed query" frames precision; no borrowed
#   metaphor.
#
# BCG: Stage 3 -- Substitution test
# Written from the intent statement alone with no reference text loaded;
# re-deriving it tomorrow from the same intent would yield the same shape.

_WEB_SEARCH_HYGIENE_TEXT: str = """\
# Searching the Web

Reach for a single, well-aimed query first, and search again only when \
the first attempt leaves the question unanswered.  Keep search terms \
tight and specific, and avoid reflexively appending the current year or \
a span of years -- you already have today's date, so include a year only \
when the question itself turns on one."""


def produce_web_search_hygiene_block(config) -> str:
    """Web-search query-hygiene nudge: prefer one well-formed query, refine
    only when the first is insufficient, and do not reflexively year-pad
    queries.

    The nudge is invariant and is ALWAYS returned.  It is deliberately NOT
    gated on ``web_search`` membership in ``enabled_tools``: the dispatched
    web-search tool is dropped for the server-side native-search providers,
    which are the very over-searchers the cue most needs to reach, so such a
    gate would silently exclude them.  ``config`` is accepted to satisfy the
    static-producer protocol (``Callable[[PromptCompilationConfig], str]``)
    and is intentionally unused.  Registered pre-boundary, the segment rides
    the cached static section -- first-turn token cost only.
    """
    return _WEB_SEARCH_HYGIENE_TEXT
