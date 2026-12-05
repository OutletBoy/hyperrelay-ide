"""
Rebuild Prompt Engine -- Dynamic Section Registry
==================================================
Post-cache-boundary dynamic section system.  Each section is described by a
:class:`SectionDescriptor` containing a name, display label, builder callable,
and cacheability flag.

At assembly time, the registry is evaluated in order: each builder receives
a :class:`SectionBuildContext` and returns either a text block or ``None``
(skip).  Failures in individual builders are logged and swallowed -- a single
broken section never crashes the pipeline.

Dependencies: catalog, env_snapshot, presentation, stdlib only.
Stable engine utilities (user rules, skills) are imported for feature parity
-- these are pure I/O functions with no pipeline coupling.

TODO: EXTRACT (CLAUDE.md Sec 9 -- deferred at C1-R, 2026-07-27, deliberately).
This file crossed the ~700-line soft limit during slice C1 (695 -> 718).  It was
reviewed at C1-R and NOT split, because its growth is cohesive: the additions
were descriptor DATA (section entries and their churn-class flags), not a second
responsibility.  Splitting cohesive data to satisfy a line count trades a real
property (one place to read the whole section list, in emission order) for a
number.

The split line, named now so the next author does not have to re-derive it under
pressure: **section BUILDERS move out, the DESCRIPTOR TABLE stays.**  The
builders are independent pure-ish functions over ``SectionBuildContext`` -- they
would leave as ``dynamic_sections/<name>.py`` (or one ``section_builders.py``)
with the registry importing them; the descriptors, the dataclasses, and
``evaluate_registry`` remain here, so ``get_default_registry`` is still the
single readable answer to "what sections exist and in what order".

Trigger: do this the next time a change would push the file past the ~1000-line
HARD ceiling, or the first time a builder grows enough to need its own tests.

Continued at toolsfirst S1 (2026-12-02, 714 lines): the relay-protocol
builder moved to ``dynamic_registry_sections.py`` (``section_builders.py``
already holds the self_improvement and saved_notes builders); the descriptor
table and its order stay here.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from server.engine_rebuild.env_snapshot import EnvironmentFacts, format_environment_block
from server.engine_rebuild.presentation import StylePreset
from server.engine_rebuild.section_builders import build_saved_notes, build_self_improvement
from server.engine_rebuild.makeup.sections import makeup_descriptors
from server.engine_rebuild.dynamic_registry_sections import (
    build_relay_protocol as _build_relay_protocol,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Descriptors and context
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SectionDescriptor:
    """Metadata for a single dynamic prompt section."""

    name: str               # Machine-readable key (unique per registry)
    display_label: str      # Human-readable, used in diagnostics
    builder: Callable[[SectionBuildContext], str | None]
    cacheable: bool         # True = stable within a session; False = recompute per turn


@dataclass(frozen=True)
class SectionBuildContext:
    """Typed subset of session state provided to section builders."""

    agent_name: str
    provider: str
    model: str
    project_root: str
    relay_dir: str
    enabled_tools: tuple[str, ...]
    language_preference: str | None
    output_style: StylePreset | None
    is_fast_mode: bool
    environment_facts: EnvironmentFacts | None
    scratchpad_dir: str | None          # None until Sprint 2 wiring
    mcp_server_names: tuple[str, ...] | None   # None until Sprint 2 wiring
    mcp_tool_names: tuple[str, ...] | None     # None until Sprint 2 wiring
    memory_content: str | None          # None until Sprint 2 wiring
    session_context: dict[str, Any]     # Opaque extensibility bag
    role_id: str = "default"
    agent_display_name: str = ""
    agent_id: str = ""
    # skills-product-a: what the self_improvement section derives its tool list from --
    # the request's canonical mode, and the session's tool registry (name -> tool). None
    # = the caller built none; the section then builds the registry for this mode.
    interaction_mode: str = "code"
    session_registry: Mapping[str, Any] | None = None
    makeup: Any = None  # aimakeup-a: the config's Makeup; None = the default
    makeup_agent_id: str = ""  # aimakeup-a: whose soul and dreams; "" = agent_id


# ---------------------------------------------------------------------------
# Context bridge
# ---------------------------------------------------------------------------

def build_context_from_config(
    config: Any,
    environment_facts: EnvironmentFacts | None = None,
) -> SectionBuildContext:
    """Construct a :class:`SectionBuildContext` from a PromptCompilationConfig.

    Extracts optional fields from ``config.session_context`` when they are
    not top-level attributes on the config object.  This bridges the gap
    between the assembler's config shape and the dynamic registry's context.

    The *config* parameter is typed as ``Any`` to avoid a circular import
    with ``assembler.py`` (which imports from this module).
    """
    ctx = config.session_context or {}
    return SectionBuildContext(
        agent_name=config.agent_name,
        provider=config.provider,
        model=config.model,
        project_root=config.project_root,
        relay_dir=config.relay_dir,
        enabled_tools=config.enabled_tools,
        language_preference=config.language_preference,
        output_style=config.output_style,
        is_fast_mode=ctx.get("is_fast_mode", False),
        environment_facts=environment_facts,
        scratchpad_dir=ctx.get("scratchpad_dir"),
        mcp_server_names=_to_optional_tuple(ctx.get("mcp_server_names")),
        mcp_tool_names=_to_optional_tuple(ctx.get("mcp_tool_names")),
        memory_content=ctx.get("memory_content"),
        session_context=ctx,
        role_id=getattr(config, 'role_id', 'default'),
        agent_display_name=getattr(config, 'agent_display_name', ''),
        agent_id=getattr(config, 'agent_id', ''),
        interaction_mode=getattr(config, 'interaction_mode', 'code'),
        session_registry=getattr(config, 'session_registry', None),
        makeup=getattr(config, 'makeup', None),
        makeup_agent_id=getattr(config, 'makeup_agent_id', ''),
    )


def _to_optional_tuple(value: Any) -> tuple[str, ...] | None:
    """Coerce a list/tuple to a tuple of strings, or None if absent."""
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        return tuple(str(v) for v in value)
    return None


# ---------------------------------------------------------------------------
# Builder functions (private)
# ---------------------------------------------------------------------------

def _build_agent_identity(ctx: SectionBuildContext) -> str | None:
    """Emit a brief identity block: agent name, model, and multi-agent awareness."""
    if not ctx.agent_display_name:
        return None
    return (
        f"You are {ctx.agent_display_name}, an AI agent operating within "
        f"HyperRelay -- a multi-model collaborative IDE.\n"
        f"Multiple AI agents may participate in the same conversation. "
        f"A message prefixed with \"[Team -- <name>]:\" or \"[Team -- <name> "
        f"(<model>)]:\" (the model that wrote it) is a contribution from a "
        f"fellow agent, not your own prior output. Treat these as peer "
        f"input and build on them where relevant."
    )


def _build_agent_role(ctx: SectionBuildContext) -> str | None:
    """The active role's words (none while the make-up's role switch is off): the role
    library's file first, roles.json only for an id no file has (persona c2a,
    persona/role_catalogue.py ``role_text``)."""
    if ctx.role_id == "raw_mode" or (ctx.makeup is not None and not ctx.makeup.role.on):
        return None
    from server.engine_rebuild.persona.role_catalogue import role_text
    return role_text(ctx.relay_dir, ctx.role_id, ctx.project_root)


def _build_output_style(ctx: SectionBuildContext) -> str | None:
    """Render the active output style directive, if any."""
    if ctx.output_style is None:
        return None
    heading = f"Active output style: {ctx.output_style.name}"
    return f"{heading}\n\n{ctx.output_style.prompt}"


def _build_environment_info(ctx: SectionBuildContext) -> str | None:
    """Render the environment snapshot block, if facts were gathered."""
    if ctx.environment_facts is None:
        return None
    return format_environment_block(ctx.environment_facts)


def _build_language_preference(ctx: SectionBuildContext) -> str | None:
    """Instruct the model to respond in the user's preferred language."""
    if not ctx.language_preference:
        return None
    return (
        f"Respond in {ctx.language_preference} for all natural-language output "
        f"including explanations, questions, and summaries. Code, terminal "
        f"commands, file paths, and technical identifiers must remain in English "
        f"regardless of the chosen communication language."
    )


def _build_session_context(ctx: SectionBuildContext) -> str | None:  # noqa: ARG001
    """Advise the model about context-window management behavior."""
    return (
        "This conversation operates within a managed context window. "
        "Older portions of the exchange may be automatically condensed "
        "to preserve the most recent turns in full detail. Outputs from "
        "earlier tool calls may be abbreviated or removed entirely as the "
        "conversation grows. Because of this, you should record important "
        "findings and data points directly in your response text rather "
        "than relying on the ability to re-read previous tool results."
    )


def _build_tool_result_reminder(ctx: SectionBuildContext) -> str | None:  # noqa: ARG001
    """Remind the model to preserve essential information from tool calls."""
    return (
        "Tool outputs from prior turns may no longer appear in full due "
        "to context-window management. When a tool returns significant "
        "data -- file contents, search matches, command output -- capture "
        "the key details in your reply so they persist through any future "
        "context compression."
    )


def _build_scratchpad(ctx: SectionBuildContext) -> str | None:
    """Inform the model about the temporary workspace directory, if available."""
    if not ctx.scratchpad_dir:
        return None
    return (
        f"A temporary workspace is available at {ctx.scratchpad_dir} for "
        f"intermediate files, drafts, or scratch computations. Files placed "
        f"here are ephemeral and may be cleaned up between sessions."
    )


def _build_mcp_servers(ctx: SectionBuildContext) -> str | None:
    """List connected external tool providers, if any."""
    if not ctx.mcp_server_names:
        return None
    names = ", ".join(ctx.mcp_server_names)
    return (
        f"External tool providers are connected and available: {names}. "
        f"Tools supplied by these providers are fully integrated and should "
        f"be treated with the same confidence as built-in capabilities. "
        f"Invoke them whenever they are the best fit for the task."
    )


def _build_memory(ctx: SectionBuildContext) -> str | None:
    """Assemble the hierarchical instruction stack for this workspace.

    Delegates to :mod:`workspace_md_loader`, which walks the managed, user,
    project-ancestry, and local tiers and resolves @include directives.
    Returns ``None`` when the stack is empty so the assembler omits the
    section entirely instead of injecting a bare header.
    """
    # >>> HEADLESS SEATS DO NOT GET THE INSTRUCTION STACK. <<< MEASURED
    # 2026-08-31: this one section is 165,879 chars -- 83.6% of the whole
    # assembled prompt -- and a headless reviewer reads one file and cites
    # its lines. It never dispatches, never commits, never holds a seat, so
    # the loop's constitution is pure cost to it. Four free API keys were
    # exhausted in a single day paying for it.
    #
    # OPT-IN, so the interactive IDE path is untouched BY CONSTRUCTION: a
    # caller that does not set the flag gets exactly what it always got.
    # What a reviewer genuinely needs -- claim labels, cite-at-source, no
    # fabrication -- lives in its ROLE FILE, which is why suppressing this
    # removes cost rather than discipline.
    if ctx.session_context.get('suppress_workspace_md'):
        return None

    if not ctx.project_root:
        return None
    try:
        from server.engine_rebuild.workspace_md_loader import (
            format_memory_block,
            load_workspace_md,
        )
        # DI overrides flow through session_context so test fixtures can
        # redirect tier 1/2 lookups without mutating real $HOME or /etc.
        user_home_override = ctx.session_context.get("user_home_override")
        managed_etc_override = ctx.session_context.get("managed_etc_override")
        entries = load_workspace_md(
            ctx.project_root,
            user_home_override=user_home_override,
            managed_etc_override=managed_etc_override,
        )
        text = format_memory_block(entries)
        return text or None
    except Exception:
        logger.debug("memory builder failed -- skipping", exc_info=True)
        return None


def _build_user_rules(ctx: SectionBuildContext) -> str | None:
    """Load user-defined rules with .pinpals/ markdown as the primary source.

    Resolution order:
      1. ``.pinpals/customizations/rules.md`` body across all four tiers
         via :func:`load_customization`. This is the Sprint 1L-gamma
         post-migration canonical path.
      2. Legacy ``.pinpals/customizations.json`` / ``relay/config.json``
         via the Stable engine's ``get_user_rules``. Retained as a
         grace-window fallback for workspaces that have not yet run the
         one-time migration. TODO(Sprint 2 wave N post-Sprint 3):
         remove this fallback once the migration is confirmed universal.
    """
    # TODO: EXTRACT (sec-9: the split named in this module's docstring).
    # A seat's rules are its role file; .pinpals/customizations/rules.md is
    # the user's personal IDE rules, never the loop's (2026-11-06: an IDE test
    # line reached every headless API worker). Same opt-in as _build_memory.
    if ctx.session_context.get('suppress_workspace_md'):
        return None
    if not ctx.project_root and not ctx.relay_dir:
        return None
    try:
        if ctx.project_root:
            from server.engine_rebuild.customization_loader import load_customization
            user_home_override = ctx.session_context.get("user_home_override")
            managed_etc_override = ctx.session_context.get("managed_etc_override")
            bundle = load_customization(
                ctx.project_root,
                user_home_override=user_home_override,
                managed_etc_override=managed_etc_override,
            )
            pinpals_body = bundle.merged_body("rules")
            if pinpals_body:
                logger.debug("user_rules source=pinpals")
                return f"USER-DEFINED PROJECT RULES\n\n{pinpals_body}"
        from server.engine.prompt_builder import get_user_rules
        text = get_user_rules(ctx.project_root, ctx.relay_dir)
        if text:
            logger.debug("user_rules source=legacy_json")
            return f"USER-DEFINED PROJECT RULES\n\n{text}"
    except Exception:
        logger.debug("user_rules builder failed -- skipping", exc_info=True)
    return None


def _build_skills(ctx: SectionBuildContext) -> str | None:
    """Inject the active skill catalog into the system prompt.

    Uses the rebuild engine's skill loader (HyperRelay-original code)
    to discover and format skills from ``.pinpals/skills/``.
    """
    # >>> A SEAT WITH NO `skill` TOOL DOES NOT NEED THE SKILL CATALOGUE.
    # <<< MEASURED 2026-08-31: this block is 11,953 chars (~2,988 tokens),
    # 36.8% of a headless seat's entire remaining payload -- and headless
    # seats run a four-tool read-only allowlist that does not include
    # `skill`. It is a manual for a capability the reader does not have.
    #
    # Same opt-in flag as the instruction stack, for the same reason: the
    # interactive IDE, which DOES have the tool, is untouched unless a
    # caller deliberately asks.
    if ctx.session_context.get('suppress_workspace_md'):
        return None

    if not ctx.project_root:
        return None
    try:
        from server.engine_rebuild.skill_loader import (
            load_skills,
            get_or_build_snapshot,
        )
        loaded = load_skills(ctx.project_root)
        snapshot = get_or_build_snapshot(loaded, watcher_version=0)
        catalog_prompt = snapshot.catalog_prompt
        if catalog_prompt:
            return catalog_prompt
        # Fallback to legacy injection if snapshot catalog unavailable
        from server.engine_rebuild.skill_loader import get_skills_for_injection
        text = get_skills_for_injection(loaded, max_tokens=3000)
        return text or None
    except Exception:
        logger.debug("skills builder failed -- skipping", exc_info=True)
    return None


def _build_available_roles(ctx: SectionBuildContext) -> str | None:
    """The catalogue of every role there is to pick (``_build_agent_role`` injects the
    ACTIVE one): persona c2a, from the role files -- persona/role_catalogue.py."""
    from server.engine_rebuild.persona.role_catalogue import prompt_lines
    return prompt_lines(ctx.relay_dir, ctx.project_root)


def _build_token_budget(ctx: SectionBuildContext) -> str | None:  # noqa: ARG001
    """Token budget advisory -- stub until Sprint 2 wires live counting."""
    return None


# ---------------------------------------------------------------------------
# Default registry
# ---------------------------------------------------------------------------

def get_default_registry() -> list[SectionDescriptor]:
    """Return the default ordered list of dynamic section descriptors.

    Order matters: sections appear in the prompt in registry order.
    """
    return [
        SectionDescriptor(
            name="agent_identity",
            display_label="Agent Identity",
            builder=_build_agent_identity,
            cacheable=True,
        ),
        SectionDescriptor(
            name="agent_role",
            display_label="Agent Role",
            builder=_build_agent_role,
            cacheable=True,
        ),
        SectionDescriptor(
            name="available_roles",
            display_label="Available Roles",
            builder=_build_available_roles,
            cacheable=True,
        ),
        SectionDescriptor(
            name="user_rules",
            display_label="User Rules",
            builder=_build_user_rules,
            cacheable=True,
        ),
        *makeup_descriptors(SectionDescriptor),  # aimakeup-a: the five make-up sections
        SectionDescriptor(
            name="relay_protocol",
            display_label="Relay Protocol",
            builder=_build_relay_protocol,
            cacheable=True,
        ),
        SectionDescriptor(
            name="output_style",
            display_label="Output Style",
            builder=_build_output_style,
            cacheable=True,
        ),
        SectionDescriptor(
            name="environment_info",
            display_label="Environment Info",
            builder=_build_environment_info,
            # cacheable=False (C1 Task 1, flag CHANGED from True): this is the
            # only registry section whose rendered text carries mid-session
            # MUTABLE runtime state -- model_id, model_marketing_name,
            # knowledge_cutoff, is_fast_mode and working_dir all come straight
            # off EnvironmentFacts, and HyperRelay is a multi-model IDE where
            # the user swaps models and toggles fast mode inside one session.
            # Measurement said "identical" (it carries no timestamp), but the
            # reachable-mutation analysis says otherwise, and spec Sec 2.1
            # classes the environment snapshot as per-turn.  Three-way
            # disagreement -> the plan's DISAGREEMENT RULE takes the
            # conservative side.  Cost of being conservative here: ~290 chars
            # per turn.  Cost of being wrong the other way: every model swap
            # re-writes the whole cached prefix.
            cacheable=False,
        ),
        SectionDescriptor(
            name="language_preference",
            display_label="Language Preference",
            builder=_build_language_preference,
            cacheable=True,
        ),
        SectionDescriptor(
            name="skills",
            display_label="Skills",
            builder=_build_skills,
            cacheable=True,
        ),
        SectionDescriptor(
            name="self_improvement",
            display_label="Self Improvement",
            builder=build_self_improvement,
            # Changes only when the session's tool list changes (a mode switch), which
            # already changes the cached tool definitions ahead of it.
            cacheable=True,
        ),
        SectionDescriptor(
            name="session_context",
            display_label="Session Context",
            builder=_build_session_context,
            # cacheable=True (C1 Task 1, flag CHANGED from False):
            # _build_session_context returns a STRING LITERAL and ignores its
            # context argument entirely (see its `noqa: ARG001`).  It cannot
            # churn -- there is no input for it to churn on.  Measured
            # byte-identical across a wall-clock minute boundary.
            cacheable=True,
        ),
        SectionDescriptor(
            name="tool_result_reminder",
            display_label="Tool Result Reminder",
            builder=_build_tool_result_reminder,
            # cacheable=True (C1 Task 1, flag CHANGED from False): same shape
            # as session_context above -- a literal return that ignores ctx.
            # Together the two recover ~714 chars into the cached prefix, which
            # is exactly the forfeit the plan quantified when it deferred the
            # question to measurement.
            cacheable=True,
        ),
        SectionDescriptor(
            name="scratchpad",
            display_label="Scratchpad",
            builder=_build_scratchpad,
            cacheable=True,
        ),
        SectionDescriptor(
            name="mcp_servers",
            display_label="MCP Servers",
            builder=_build_mcp_servers,
            # cacheable=False: MCP server lists are session-specific -- each
            # session may connect to different servers with different tool sets.
            # Caching this section across sessions produces stale tool exposure
            # and breaks cache-hit accuracy for sessions with different MCP
            # configurations.  (SB-3.30, audit seal 79b1d31)
            cacheable=False,
        ),
        SectionDescriptor(
            name="memory",
            display_label="Memory",
            builder=_build_memory,
            cacheable=True,
        ),
        SectionDescriptor(
            name="saved_notes",
            display_label="Saved Notes",
            builder=build_saved_notes,
            # Changes only when the user saves a note (rare); rebuilt every turn anyway,
            # so the save shows on the next turn. Same class as memory and user_rules.
            # toolsfirst S1: placed AFTER memory, so saving a note rewrites only
            # itself and what follows, never the memory block behind it.
            cacheable=True,
        ),
        SectionDescriptor(
            name="token_budget",
            display_label="Token Budget",
            builder=_build_token_budget,
            cacheable=False,
        ),
    ]


# ---------------------------------------------------------------------------
# Registry evaluation
# ---------------------------------------------------------------------------

def evaluate_registry(
    registry: list[SectionDescriptor],
    context: SectionBuildContext,
) -> list[tuple[str, str]]:
    """Evaluate every descriptor in *registry* and collect non-None results.

    Returns a list of ``(name, content)`` pairs in registry order.
    Individual builder failures are logged and skipped -- the pipeline
    never crashes due to a single broken section.
    """
    results: list[tuple[str, str]] = []
    for descriptor in registry:
        try:
            content = descriptor.builder(context)
        except Exception:
            logger.warning(
                "Dynamic section builder '%s' (%s) raised an exception -- skipping",
                descriptor.name,
                descriptor.display_label,
                exc_info=True,
            )
            continue
        if content is not None:
            results.append((descriptor.name, content))
    return results
