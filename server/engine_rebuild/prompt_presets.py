"""
Rebuild Prompt Engine -- the system-prompt presets (aimakeup part e1-build)
===========================================================================
``PROMPT_PRESETS`` maps each preset name to the ordered ``(label, producer)``
list the assembler walks for the static section of the prompt:

* ``classic`` IS ``assembler._STATIC_PRODUCERS`` (the same list object, not
  a copy): today's static blocks, byte for byte.
* ``default``, ``safe``, ``pro`` and ``minimum`` render the words in
  ``prompt_presets_text.PRESETS`` (data only; this module never changes
  them). Each block renders as its heading line, if it has one, then each
  kept line on its own line; a block with no kept line renders nothing,
  heading included (the contract the words' sizes were measured with).

A line gated on a tool name is kept only while that tool is in
``config.enabled_tools``. A line gated on ``web_search`` is also kept when
the model searches natively (``config.web_search_capable``): such a model has
no dispatched search tool, and it is the one the search lines most need to
reach. The two session flags read ``config.session_context`` exactly as the
classic session block does.

``DEFAULT_PRESET`` is the pick a make-up with no pick of its own gets. It is
``classic`` until the side-by-side rerun proves the new words (slice e-flip).

The labels are today's static labels, so the mode drop sets in
``prompt_profile`` and the cache order apply to every preset unchanged.

Pure module: no I/O.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

# classic is the assembler's own list. The assembler imports THIS module inside
# the function that builds the static section, never at its top, so importing
# it here has no cycle.
from server.engine_rebuild.assembler import _STATIC_PRODUCERS
from server.engine_rebuild.makeup.model import PROMPT_PRESET_NAMES
from server.engine_rebuild.prompt_presets_text import PRESETS

if TYPE_CHECKING:
    from server.engine_rebuild.assembler import PromptCompilationConfig

__all__ = [
    "DEFAULT_PRESET",
    "NATIVE_GATES",
    "PROMPT_PRESETS",
    "SESSION_FLAGS",
    "gates_on",
    "render_block",
    "render_preset",
    "resolve_preset",
]

_StaticProducer = Callable[["PromptCompilationConfig"], str]

# The one switch slice e-flip turns. Nobody's prompt changes until then.
DEFAULT_PRESET: str = "classic"


# ---------------------------------------------------------------------------
# The gates
# ---------------------------------------------------------------------------

# A gate that is a session flag -> the session_context key the classic session
# block reads for it (assembler/classic: shell_escape_enabled, skills_available).
SESSION_FLAGS: dict[str, str] = {
    "shell_escape": "shell_escape_enabled",
    "skills": "skills_available",
}

# Tool gates that a natively searching model also opens (it has no dispatched
# tool of that name; static_blocks_session.produce_web_search_hygiene_block).
NATIVE_GATES: frozenset[str] = frozenset({"web_search"})


def gates_on(config: "PromptCompilationConfig") -> frozenset[str]:
    """Every gate that is open for *config*: the enabled tool names, the
    session flags that are set, and ``web_search`` for a natively searching
    model. Anything missing or of the wrong type is closed. A tool that
    happens to be named like a session flag (an outside tool called
    "skills") never opens that flag: only the session says what it has."""
    tools = getattr(config, "enabled_tools", None) or ()
    on = {name for name in tools if isinstance(name, str) and name not in SESSION_FLAGS}
    ctx = getattr(config, "session_context", None)
    if isinstance(ctx, dict):
        on.update(flag for flag, key in SESSION_FLAGS.items() if ctx.get(key, False))
    if getattr(config, "web_search_capable", False) is True:
        on.update(NATIVE_GATES)
    return frozenset(on)


# ---------------------------------------------------------------------------
# Rendering the words
# ---------------------------------------------------------------------------

def render_block(block: dict, gates: frozenset[str]) -> str:
    """One block of the words: its heading (if any), then each kept line on
    its own line. A line is kept when it has no gate or its gate is open; a
    block with no kept line is ``""``, heading included."""
    kept = [line[0] for line in block["lines"] if len(line) == 2 or line[2] in gates]
    if not kept:
        return ""
    head = [block["heading"]] if block["heading"] else []
    return "\n".join(head + kept)


def _suppressed_by_style(label: str, config: "PromptCompilationConfig") -> bool:
    """An output style with ``retain_task_guidance`` False replaces the task
    block, in every preset as in classic (the person's own choice of style)."""
    style = getattr(config, "output_style", None)
    return (label == "static_task_guidance" and style is not None
            and not style.retain_task_guidance)


def _block_producer(block: dict) -> _StaticProducer:
    label = block["label"]

    def produce(config: "PromptCompilationConfig") -> str:
        if _suppressed_by_style(label, config):
            return ""
        return render_block(block, gates_on(config))

    return produce


PROMPT_PRESETS: dict[str, list[tuple[str, _StaticProducer]]] = {"classic": _STATIC_PRODUCERS}
PROMPT_PRESETS.update(
    (name, [(block["label"], _block_producer(block)) for block in PRESETS[name]])
    for name in PROMPT_PRESET_NAMES if name != "classic"
)


def resolve_preset(name: Any) -> str:
    """The preset a stored pick names: a known name as itself, anything else
    (no pick, "", unknown, not a string) ``DEFAULT_PRESET``. Never raises."""
    if isinstance(name, str) and name in PROMPT_PRESETS:
        return name
    return DEFAULT_PRESET


def render_preset(name: Any, config: "PromptCompilationConfig") -> str:
    """The whole static section of one preset for *config*, agentic intro and
    every block (no mode filter), joined by one blank line: what the
    ceilings are measured on."""
    producers = PROMPT_PRESETS[resolve_preset(name)]
    return "\n\n".join(text for text in (p(config) for _l, p in producers) if text)
