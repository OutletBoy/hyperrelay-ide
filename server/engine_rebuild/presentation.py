"""Rebuild Prompt Engine -- Output Style Configuration."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StylePreset:
    """Immutable descriptor for an active output style override.

    ``prompt`` is injected into the dynamic section area.  When
    ``retain_task_guidance`` is False, the task guidance static block
    is suppressed -- the style prompt replaces it.
    """
    name: str
    prompt: str
    retain_task_guidance: bool = True


# -- Built-in style presets ------------------------------------------------

_BUILTIN_STYLES: dict[str, StylePreset] = {
    "concise": StylePreset(
        name="concise",
        prompt=(
            "Minimize prose. Lead with the answer or the action. "
            "Skip preamble, hedging, and restatement of the question. "
            "Prefer sentence fragments and bullet points when they "
            "communicate faster than full sentences."
        ),
    ),
    "verbose": StylePreset(
        name="verbose",
        prompt=(
            "Provide thorough explanations. Include your reasoning, "
            "alternatives you considered, trade-offs, and relevant "
            "background context. Aim for completeness over brevity."
        ),
    ),
    "code-only": StylePreset(
        name="code-only",
        prompt=(
            "Respond primarily with code. Limit natural language to "
            "brief inline comments or a single explanatory line only "
            "when the code's intent would otherwise be ambiguous. "
            "No preamble, no summary, no closing remarks."
        ),
        retain_task_guidance=False,
    ),
    "educational": StylePreset(
        name="educational",
        prompt=(
            "Teach as you work. Explain the reasoning behind each "
            "decision, define technical terms on first use, and "
            "connect new concepts to fundamentals the user likely "
            "already understands."
        ),
    ),
}


# -- Public helpers --------------------------------------------------------

def resolve_output_style(
    style_name: str | None,
    custom_styles: dict[str, dict] | None = None,
) -> StylePreset | None:
    """Resolve *style_name* via custom_styles first, then builtins, else None."""
    if style_name is None:
        return None

    if custom_styles and style_name in custom_styles:
        entry = custom_styles[style_name]
        return StylePreset(
            name=style_name,
            prompt=entry["prompt"],
            retain_task_guidance=entry.get("retain_task_guidance", True),
        )

    return _BUILTIN_STYLES.get(style_name)


def format_output_style_section(config: StylePreset) -> str:
    """Return a heading + prompt-text block for injection into the prompt."""
    return f"## Style Directive: {config.name}\n\n{config.prompt}"


def get_available_styles() -> list[str]:
    """Return a sorted list of built-in style names."""
    return sorted(_BUILTIN_STYLES)
