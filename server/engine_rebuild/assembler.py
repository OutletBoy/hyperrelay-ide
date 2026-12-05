"""
Rebuild Prompt Engine -- Pipeline Assembler
============================================
Orchestrates the full prompt compilation pipeline.  Delegates to producer
modules for all instructional content and concatenates their output into
a typed :class:`PromptPayload`.

This module performs zero disk I/O and zero network I/O.  The only
environment interaction is a single ``os.environ`` read for the
bare-mode gate.

Pure orchestration module -- no instructional text is authored here.
"""

from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass
from typing import Any, Callable

_log = logging.getLogger(__name__)

from server.engine_rebuild.catalog import (
    BARE_MODE_TEMPLATE,
    get_context_window,
)
from server.engine_rebuild.diagnostics import (
    BuildDiagnostics,
    SectionFingerprint,
    compute_fingerprint,
)
from server.engine_rebuild.dynamic_registry import (
    SectionBuildContext,
    build_context_from_config,
    evaluate_registry,
    get_default_registry,
)
from server.engine_rebuild.env_snapshot import EnvironmentFacts, gather_environment
from server.engine_rebuild.makeup.model import DEFAULT_MAKEUP, Makeup
from server.engine_rebuild.makeup.sections import REPLACE_KEEP, REPLACED_PROMPT_SECTION
from server.engine_rebuild.model_notes import SYSTEM_CLOCK_LINE
from server.engine_rebuild.identity_prefix import (
    detect_session_kind,
    get_identity_prefix,
)
from server.engine_rebuild.presentation import StylePreset
from server.engine_rebuild.prompt_profile import (
    PERSONA_AGENTIC,
    PERSONA_CONVERSATIONAL_READ,
    PERSONA_CONVERSATIONAL_WEB_SEARCH,
    resolve_profile,
)
# CAPA-1 conversational persona copy (the context-isolated BCG worker's module;
# integrated at fc1d597f -- the staging placeholders this import once pointed at
# are deleted).
from server.engine_rebuild.persona_copy import (
    CHAT_READ_AFFORDANCE_NOTE,
    CONVERSATIONAL_INTRO,
    CONVERSATIONAL_INTRO_WEB_SEARCH,
)
from server.engine_rebuild.static_blocks import (
    produce_action_safety_block,
    produce_communication_style_block,
    produce_intro_block,
    produce_response_efficiency_block,
    produce_session_guidance_block,
    produce_system_rules_block,
    produce_task_guidance_block,
    produce_tool_priority_block,
    produce_web_search_hygiene_block,
)


# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

_OUTPUT_BUDGET_DEFAULT: int = 8192
_SAFETY_MARGIN_DEFAULT: int = 512

# ---------------------------------------------------------------------------
# Cache partition policy -- DEFINED IN cache_policy.py (extracted at C1-R)
# ---------------------------------------------------------------------------
# The floor resolution, tokenizer-inflation estimate, breakpoint margin, the
# <=4 build-time budget and the placement pass all live in
# ``server.engine_rebuild.cache_policy``.  They are re-exported here because
# they were assembler symbols before the move and callers (tests, the
# verification gates) import them from this module by name; the extraction is a
# pure move, so those imports must keep resolving.
#
# NEW code should import from ``cache_policy`` directly.
from server.engine_rebuild.cache_policy import (  # noqa: E402
    MAX_CACHE_BREAKPOINTS,
    cache_breakpoint_margin,
    compute_cache_breakpoints,
    enforce_breakpoint_budget,
    estimate_prompt_tokens,
    resolve_cache_min_tokens,
)


# ---------------------------------------------------------------------------
# Configuration and result dataclasses
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PromptCompilationConfig:
    """Everything the assembler needs to compile a prompt.

    Frozen to prevent mutation during assembly.
    """

    agent_name: str
    agent_id: str
    provider: str
    model: str
    project_root: str
    relay_dir: str
    enabled_tools: tuple[str, ...]
    session_context: dict[str, Any]
    output_style: StylePreset | None = None
    language_preference: str | None = None
    role_id: str = "default"
    agent_display_name: str = ""
    # CAPA-1: the interaction mode (canonical token) drives the prompt PERSONA
    # via prompt_profile.resolve_profile.  Defaults to "code" so every
    # pre-CAPA-1 caller stays bit-identical (code = agentic = full block set).
    interaction_mode: str = "code"
    # CAPA-1: True iff the active model does native web search
    # (model_supports_web_search -- the ADR-026 axis).  Threaded as DATA from
    # the parser (which already computes it) so the pure assembler never
    # re-derives capability.  Only consulted for the web_chat search persona;
    # defaults False -> plain conversational persona for callers without an
    # agent_record (the compile-only route, the summarizer).
    web_search_capable: bool = False
    # skills-product-a: the session's tool registry (name -> tool) the request built, so the
    # self_improvement section lists only tools this session really has. None = not built
    # by the caller; the section then builds the registry for interaction_mode itself.
    session_registry: Any = None
    # opus55bridge-c (D4): the request's clock, read ONCE per request by
    # ``agent_loop.freeze_request_clock`` so every loop call of a request sends
    # the same system prompt (a changed system prompt invalidates replayed
    # thinking and restarts the prompt cache). toolsfirst S1: nothing in
    # `system` reads it now (the time rides each message, model_notes); kept
    # so anything that puts a time there again reads this ONE clock.
    request_clock: Any = None
    # aimakeup-a: the profile's make-up (server/engine_rebuild/makeup/model.py
    # ``Makeup``). None and DEFAULT_MAKEUP both give today's prompt byte for
    # byte; the summarizer, brief_tool and the compile-only route pass nothing.
    makeup: Makeup | None = None
    # Whose soul and dreams: the resolved roster record's id ("" = agent_id).
    makeup_agent_id: str = ""


@dataclass(frozen=True)
class PromptPayload:
    """Assembly result.

    ``segments`` is an ordered list of prompt blocks, ordered by churn rate:
    most stable first, genuinely per-turn content last.

    ``cache_breakpoints`` holds the indices INTO ``segments`` at which a cache
    breakpoint should be placed.  The contract, matching the provider's own
    prefix semantics ("up to and including the block designated with
    cache_control"), is:

        a breakpoint at index ``i`` marks ``segments[i]`` and closes the
        cached prefix ``segments[0..i]`` INCLUSIVE.

    The tuple is sorted, unique, and may be empty -- an empty tuple means no
    prefix was large enough to clear the provider's minimum cacheable size, and
    callers must handle that rather than assuming a breakpoint exists.  There is
    no sentinel value and no marker string in ``segments``: the partition is
    metadata, and C2 turns these indices into real ``cache_control`` markers at
    the wire seam.

    ``diagnostics`` provides full build observability.  Its
    ``section_fingerprints`` align 1:1 and in order with ``segments``, so a
    caller can name the section at any index.
    """

    segments: list[str]
    cache_breakpoints: tuple[int, ...]
    diagnostics: BuildDiagnostics


# ---------------------------------------------------------------------------
# Static block producer registry
# ---------------------------------------------------------------------------
# Each entry pairs a machine-readable label with a callable that accepts
# the compilation config and returns the block text.  Empty strings are
# filtered out at assembly time, keeping the label mapping correct
# regardless of which blocks are suppressed.

_StaticProducer = Callable[[PromptCompilationConfig], str]

_STATIC_PRODUCERS: list[tuple[str, _StaticProducer]] = [
    ("static_intro", lambda cfg: produce_intro_block(cfg.output_style)),
    ("static_system_rules", lambda _: produce_system_rules_block()),
    ("static_task_guidance", lambda cfg: produce_task_guidance_block(cfg.output_style)),
    ("static_action_safety", lambda _: produce_action_safety_block()),
    ("static_tool_priority", lambda cfg: produce_tool_priority_block(cfg.enabled_tools)),
    # Web-search query-hygiene nudge.  Always-on (config-independent): it must
    # reach every searcher, including the server-side native-search providers
    # for which the dispatched web_search tool -- and any enabled_tools gate
    # keyed on it -- would not apply.  static_pairs are product-static, so the
    # segment rides the cached prefix (first-turn token cost only).
    ("web_search_hygiene", produce_web_search_hygiene_block),
    ("static_communication_style", lambda _: produce_communication_style_block()),
    ("static_response_efficiency", lambda _: produce_response_efficiency_block()),
    # Session guidance: describes live session affordances (question tool, shell
    # passthrough, sub-agent dispatch, skills catalog).  Placed last among static
    # blocks because its content is the most session-specific; sitting at the
    # tail of the product-static class keeps it adjacent to the session-static
    # sections it contextualises.
    ("static_session_guidance", lambda cfg: produce_session_guidance_block(
        cfg.enabled_tools,
        cfg.session_context.get("shell_escape_enabled", False),
        cfg.session_context.get("skills_available", False),
    )),
]

# Human-readable display labels for diagnostics, keyed by machine name.
_DISPLAY_LABELS: dict[str, str] = {
    "identity_prefix": "Identity Prefix",
    "static_intro": "Intro",
    "static_system_rules": "System Rules",
    "static_task_guidance": "Task Guidance",
    "static_action_safety": "Action Safety",
    "static_tool_priority": "Tool Priorities",
    "web_search_hygiene": "Web Search Hygiene",
    "static_communication_style": "Communication Style",
    "static_response_efficiency": "Response Efficiency",
    "static_session_guidance": "Session Guidance",
    "agent_identity": "Agent Identity",
    "agent_role": "Agent Role",
    "date_orientation": "Date & Time",
    REPLACED_PROMPT_SECTION: "Your System Prompt",
}


def _label_for(name: str) -> str:
    """Resolve a display label, falling back to the machine name."""
    return _DISPLAY_LABELS.get(name, name)


# ---------------------------------------------------------------------------
# Bare-mode early return
# ---------------------------------------------------------------------------

def _build_bare_payload(config: PromptCompilationConfig) -> PromptPayload:
    """Produce a minimal payload when ``HYPERRELAY_BARE_MODE`` is active."""
    from datetime import date as _date

    segment = BARE_MODE_TEMPLATE.format(
        cwd=config.project_root,
        date=_date.today().isoformat(),
    )
    fp = compute_fingerprint("bare_mode", "Bare Mode", segment, config.model)
    diag = BuildDiagnostics(
        provider=config.provider,
        model=config.model,
        total_token_estimate=fp.token_estimate,
        content_hash=hashlib.sha256(
            segment.encode("utf-8", errors="replace"),
        ).hexdigest(),
        section_fingerprints=(fp,),
        context_budget=get_context_window(config.model),
        output_budget=_OUTPUT_BUDGET_DEFAULT,
        safety_margin=_SAFETY_MARGIN_DEFAULT,
    )
    # No breakpoint in bare mode: the payload is a single small block, far
    # below any provider's minimum cacheable size, so a marker would be
    # accepted and silently ignored.
    return PromptPayload(segments=[segment], cache_breakpoints=(), diagnostics=diag)


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def _build_date_orientation_block() -> str:
    """The DATE/TIME orientation segment (step 5a) -- STATIC since toolsfirst
    S1. The date and time left ``system``: each of the person's messages now
    starts with the time it was sent, rendered from its saved timestamp in the
    PC's zone (``model_notes.clock_note``, applied where the history is built),
    so ``system`` is byte-identical from one minute -- and one day -- to the
    next and every history cache marker can hit. This block says so once and
    keeps the cutoff sentence.
    """
    return (
        f"{SYSTEM_CLOCK_LINE} "
        "Treat web search results, news, and events dated after your training "
        "cutoff as factual current events, not speculation."
    )


def _resolve_intro_block(
    persona_id: str,
    config: PromptCompilationConfig,
    agentic_intro: _StaticProducer | None = None,
) -> str:
    """Select the intro variant for *persona_id* (CAPA-1 persona seam).

    The AGENTIC persona renders the preset's own intro (*agentic_intro*, the
    preset's ``static_intro`` producer); without one it renders the current
    engineering intro (``produce_intro_block``) BYTE-IDENTICALLY -- the
    regression floor.  The conversational personas render the BCG-authored
    copy in every preset; the ``chat`` variant appends the read-affordance
    note, and the web-search variant is selected upstream in
    :func:`resolve_profile` only when the provider is web-search-capable.
    """
    if persona_id == PERSONA_AGENTIC:
        if agentic_intro is not None:
            return agentic_intro(config)
        return produce_intro_block(config.output_style)
    if persona_id == PERSONA_CONVERSATIONAL_WEB_SEARCH:
        return CONVERSATIONAL_INTRO_WEB_SEARCH
    if persona_id == PERSONA_CONVERSATIONAL_READ:
        return CONVERSATIONAL_INTRO + CHAT_READ_AFFORDANCE_NOTE
    return CONVERSATIONAL_INTRO


# The section that must sit at the TAIL of the session-static class.
#
# Two ratified reasons, spec Sec 2.2 and Sec 2.3:
#   * Sec 2.2 names the target precedence sequence explicitly -- static rules
#     -> skills -> memory -> agent_role -- so user-authored content lands after
#     product content.
#   * Sec 2.3 reserves the tail of the session-static class for the role /
#     role stack, so that swapping a role re-writes the cache only from the
#     role forward instead of invalidating the whole session-static prefix.
#     When role stacking ships, the stack lands here in stack order.
#
# NOTE for review: registry order otherwise carries through untouched.  This is
# the ONE instruction-bearing section that moves, and it is a real precedence
# change -- today `memory` (workspace md) is emitted after `agent_role`, so
# moving the role to the tail inverts that specific pair's relative weight.
# The spec's own target sequence requires it; it is called out here and in the
# handback rather than buried.
#
# aimakeup-a: the make-up's personality, soul and dreams join the tail ahead of
# the role, in this order (later = stronger; the role stays last), and the tail
# is emitted in THIS TUPLE'S order, not registry order -- so a personality
# change re-writes the cache only from the personality forward.
_SESSION_STATIC_TAIL: tuple[str, ...] = (
    "makeup_personality", "makeup_soul", "makeup_dreams", "agent_role",
)


def _order_by_churn_class(
    *,
    prefix: str,
    static_pairs: list[tuple[str, str]],
    dynamic_pairs: list[tuple[str, str]],
    registry: list,
    date_block: str,
) -> list[tuple[str, str]]:
    """Order the payload most-stable-first, returning ``(name, content)`` pairs.

    The order is::

        identity prefix
        product-static blocks          (change on deploy only)
        session-static registry sections, registry order, then the tail
                                       (_SESSION_STATIC_TAIL, in its order)
        per-turn registry sections
        date/time block                (static since toolsfirst S1)

    Cacheability comes from the registry descriptor's ``cacheable`` flag, which
    Task 1 re-derived by measurement rather than trusting.  A section the
    registry does not know is treated as per-turn: an unknown section is a
    section nobody has audited, and the cost of being wrong is asymmetric --
    a churning block inside the cached prefix misses the ENTIRE prefix every
    turn, while a stable block outside it forfeits only its own bytes.
    """
    cacheable_by_name = {d.name: d.cacheable for d in registry}

    session_static: list[tuple[str, str]] = []
    per_turn: list[tuple[str, str]] = []
    for name, content in dynamic_pairs:
        if cacheable_by_name.get(name, False):
            session_static.append((name, content))
        else:
            per_turn.append((name, content))

    tail = sorted(
        (p for p in session_static if p[0] in _SESSION_STATIC_TAIL),
        key=lambda p: _SESSION_STATIC_TAIL.index(p[0]),
    )
    head = [p for p in session_static if p[0] not in _SESSION_STATIC_TAIL]

    return (
        [("identity_prefix", prefix)]
        + list(static_pairs)
        + head
        + tail
        + per_turn
        + [("date_orientation", date_block)]
    )


def _static_blocks_and_sections(
    config: PromptCompilationConfig, profile,
) -> tuple[list[tuple[str, str]], list, list]:
    """``(static_pairs, registry, to_build)`` for one prompt.

    Static blocks are profile-gated, persona-aware, label-paired and
    empty-filtered. CAPA-1: the profile gates which blocks render; the intro is
    persona-selected; every other block is the same producer as before. For an
    agentic config (interaction_mode="code", the default) the profile includes
    ALL blocks and the intro is produce_intro_block -- so the static section is
    BYTE-IDENTICAL to pre-CAPA-1 output (the regression floor).

    aimakeup-a: a REPLACED system prompt takes the static blocks' place as one
    segment (still product-static for the cache: it changes only when the
    person saves a new one), and only the REPLACE_KEEP sections are built (the
    DROP ones never run: no wasted reads). parse_makeup guarantees replace
    has text unless the person picked Off on purpose (``prompt.off``): then
    there is no static segment at all, never an empty one. None is the
    default. ``registry`` stays whole: the ordering and the breakpoints read
    every descriptor's cacheability.

    aimakeup e1-build: otherwise the blocks are the make-up's preset's
    (``prompt_presets.PROMPT_PRESETS``; no pick = ``DEFAULT_PRESET``, which is
    classic = ``_STATIC_PRODUCERS``), filtered by the profile exactly as
    before. Replace wins over any preset.
    """
    # Inline: prompt_presets imports this module for _STATIC_PRODUCERS.
    from server.engine_rebuild.prompt_presets import PROMPT_PRESETS, resolve_preset

    makeup = config.makeup if config.makeup is not None else DEFAULT_MAKEUP
    registry = get_default_registry()
    prompt = makeup.prompt
    if prompt.mode == "replace" and (prompt.text.strip() or prompt.off):
        kept = [d for d in registry if d.name in REPLACE_KEEP]
        pairs = [(REPLACED_PROMPT_SECTION, prompt.text)] if prompt.text.strip() else []
        return pairs, registry, kept
    static_pairs: list[tuple[str, str]] = []
    for label, producer in PROMPT_PRESETS[resolve_preset(getattr(prompt, "preset", ""))]:
        if label not in profile.include_blocks:
            continue
        if label == "static_intro":
            content = _resolve_intro_block(profile.persona_id, config, producer)
        else:
            content = producer(config)
        if content:
            static_pairs.append((label, content))
    return static_pairs, registry, registry


def assemble(config: PromptCompilationConfig) -> PromptPayload:
    """Compile a complete prompt payload from *config*.

    Pipeline stages:
      1. Bare-mode gate (early return)
      2. Identity prefix
      3. Static instructional blocks
      4. Dynamic sections
      5. Churn-class ordering + cache breakpoint placement
      6. Diagnostics computation
    """

    # 1 -- BARE-MODE GATE
    if os.environ.get("HYPERRELAY_BARE_MODE") == "1":
        return _build_bare_payload(config)

    # 2 -- IDENTITY PREFIX (profile-aware since the CAPA-1 F1 fold: the profile
    # is resolved FIRST because the identity line -- the prompt's opening and
    # strongest signal -- must agree with the persona that follows it.  A
    # conversational profile selects the conversational INTERACTIVE identity
    # (no "agentic IDE" claim, no tool-approval claim); agentic profiles and
    # both SDK kinds are byte-identical to pre-CAPA output.)
    profile = resolve_profile(
        config.interaction_mode, config.provider, config.web_search_capable
    )
    is_interactive = config.session_context.get("is_interactive", True)
    has_append_prompt = config.session_context.get("has_append_prompt", False)
    session_kind = detect_session_kind(is_interactive, has_append_prompt)
    prefix = get_identity_prefix(
        session_kind, conversational=(profile.persona_id != PERSONA_AGENTIC)
    )

    # 3 -- STATIC BLOCKS, and which registry sections get built (the make-up's
    # replace mode decides both; see _static_blocks_and_sections)
    static_pairs, registry, to_build = _static_blocks_and_sections(config, profile)

    # 4 -- (cache partition is computed at step 6, after the churn-class
    # reorder -- there is no sentinel segment any more)

    # 5 -- DYNAMIC SECTIONS
    # Gather environment facts (sole I/O point in the pipeline).
    environment_facts: EnvironmentFacts | None = None
    try:
        environment_facts = gather_environment(
            project_root=config.project_root,
            model=config.model,
            provider=config.provider,
            is_fast_mode=config.session_context.get("is_fast_mode", False),
            additional_dirs=config.session_context.get("additional_dirs"),
        )
    except Exception as _env_exc:
        _log.warning(
            "gather_environment failed -- environment facts unavailable, "
            "prompt will degrade gracefully without them: %s",
            _env_exc,
            exc_info=True,
        )
        # environment_facts stays None; builders degrade gracefully

    build_context = build_context_from_config(config, environment_facts)
    dynamic_pairs = evaluate_registry(to_build, build_context)

    # 5a -- DATE/TIME ORIENTATION BLOCK
    # toolsfirst S1: no clock here any more (it rewrote `system` every minute,
    # so no history cache marker ever hit across messages). The time rides
    # each of the person's messages instead (model_notes); this block is
    # static and keeps its last place.
    _date_block = _build_date_orientation_block()

    # 6 -- ORDER BY CHURN CLASS, THEN PLACE BREAKPOINTS
    ordered_pairs = _order_by_churn_class(
        prefix=prefix,
        static_pairs=static_pairs,
        dynamic_pairs=dynamic_pairs,
        registry=registry,
        date_block=_date_block,
    )
    segments: list[str] = [content for _, content in ordered_pairs]
    cache_breakpoints = compute_cache_breakpoints(
        ordered_pairs=ordered_pairs,
        static_count=len(static_pairs),
        registry=registry,
        model=config.model,
    )

    # 7 -- DIAGNOSTICS
    # Fingerprints are derived from the SAME ordered list as the segments, so
    # the two stay 1:1 and in order by construction -- a caller can name the
    # section at any segment index, which is what makes the breakpoint indices
    # auditable at all.
    fingerprints: list[SectionFingerprint] = [
        compute_fingerprint(name, _label_for(name), content, config.model)
        for name, content in ordered_pairs
    ]

    total_tokens = sum(fp.token_estimate for fp in fingerprints)
    joined = "\n".join(segments)
    content_hash = hashlib.sha256(
        joined.encode("utf-8", errors="replace"),
    ).hexdigest()

    diagnostics = BuildDiagnostics(
        provider=config.provider,
        model=config.model,
        total_token_estimate=total_tokens,
        content_hash=content_hash,
        section_fingerprints=tuple(fingerprints),
        context_budget=get_context_window(config.model),
        output_budget=_OUTPUT_BUDGET_DEFAULT,
        safety_margin=_SAFETY_MARGIN_DEFAULT,
    )

    # 8 -- RETURN
    return PromptPayload(
        segments=segments,
        cache_breakpoints=cache_breakpoints,
        diagnostics=diagnostics,
    )


# Bound at import, never later: prompt_presets keeps the ``_STATIC_PRODUCERS``
# list object it sees on its first import as the classic preset. Loading it
# here, once this module is whole, means a caller that swaps that attribute
# for a moment (a test's patch) can never be the first import and leave the
# classic preset empty for the rest of the process. A module reference, not
# a from-import: prompt_presets imports this module back.
from server.engine_rebuild import prompt_presets as _prompt_presets  # noqa: E402,F401
