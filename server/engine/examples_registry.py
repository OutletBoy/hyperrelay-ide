"""
Phase 12 — Dynamic Few-Shot Examples: Golden Example Registry

Pure data module containing curated few-shot examples that model correct
tool usage and code editing behavior. Each example is provider-agnostic,
concise (50-150 tokens), and contains NO fenced code blocks with JSON
to prevent accidental tool parsing.

Invariant D: No example body contains fenced code blocks with JSON.
"""

from dataclasses import dataclass, field
from typing import List, Literal

ExampleKind = Literal["tool_call", "patch_file", "artifact", "handoff"]


@dataclass(frozen=True)
class Example:
    """A single curated few-shot example for prompt injection."""
    example_id: str
    kind: ExampleKind
    title: str
    body: str
    tags: List[str] = field(default_factory=list)
    tokens_est: int = 0


def _estimate_tokens_simple(text: str) -> int:
    """Lightweight token estimate (chars/4 + 10% buffer). Avoids import cycle."""
    if not text:
        return 0
    return max(1, int(len(text) / 4 * 1.10))


# ════════════════════════════════════════════════════════════════════════════
# GOLDEN EXAMPLES — Curated, high-signal few-shot examples
# ════════════════════════════════════════════════════════════════════════════
# Guidelines:
#   - Each 50-150 tokens (3-8 lines of body text)
#   - No fenced code blocks, no JSON, no XML
#   - Provider-agnostic natural language
#   - Model CORRECT behavior, not just syntax
# ════════════════════════════════════════════════════════════════════════════

_RAW_EXAMPLES: List[Example] = [
    Example(
        example_id="tool_read_before_write",
        kind="tool_call",
        title="Read before writing",
        body=(
            "Before modifying a file, always read it first to understand the current state. "
            "Then make targeted edits to specific sections rather than rewriting the entire file."
        ),
        tags=["read", "write", "edit", "modify", "file"],
    ),
    Example(
        example_id="tool_verify_dont_reread",
        kind="tool_call",
        title="Don't re-read to verify",
        body=(
            "After writing or patching a file, do NOT immediately re-read it to verify. "
            "Trust your write operation succeeded. Move to the next step or finish."
        ),
        tags=["verify", "read", "write", "loop"],
    ),
    Example(
        example_id="patch_surgical_edit",
        kind="patch_file",
        title="Surgical edits",
        body=(
            "When editing code, change only the specific lines needed. Preserve all surrounding "
            "code, comments, and formatting. Never rewrite an entire file when a 3-line edit suffices."
        ),
        tags=["edit", "patch", "modify", "code", "file"],
    ),
    Example(
        example_id="artifact_when_to_create",
        kind="artifact",
        title="Artifact creation",
        body=(
            "Create an artifact when the user asks for a plan, checklist, or document that should "
            "persist across messages. Use update_artifact for modifications to existing artifacts."
        ),
        tags=["artifact", "plan", "checklist", "todo", "document"],
    ),
    Example(
        example_id="handoff_correct_format",
        kind="handoff",
        title="Relay handoff",
        body=(
            "To hand off to another agent, include the tag [!agent-slug] in your response text. "
            "Provide clear context about what was done and what remains. Do not hand off mid-task."
        ),
        tags=["handoff", "relay", "delegate", "agent"],
    ),
    Example(
        example_id="tool_one_step_at_a_time",
        kind="tool_call",
        title="One tool at a time",
        body=(
            "Execute one tool call, observe the result, then decide the next action. "
            "Do not plan multiple tool calls without seeing intermediate results."
        ),
        tags=["tool", "step", "sequential", "plan"],
    ),
    Example(
        example_id="tool_error_recovery",
        kind="tool_call",
        title="Error recovery",
        body=(
            "If a tool call fails, read the error message carefully. Try a different approach "
            "rather than retrying the exact same call. If stuck after 2 attempts, explain the "
            "issue to the user and ask for guidance."
        ),
        tags=["error", "fail", "retry", "stuck"],
    ),
    Example(
        example_id="patch_imports_top",
        kind="patch_file",
        title="Imports at top",
        body=(
            "When adding imports to a file, always place them at the top of the file with "
            "existing imports. Never add an import statement in the middle of a function or class."
        ),
        tags=["import", "edit", "code", "file", "top"],
    ),
]

# Auto-compute tokens_est for each example
GOLDEN_EXAMPLES: List[Example] = [
    Example(
        example_id=ex.example_id,
        kind=ex.kind,
        title=ex.title,
        body=ex.body,
        tags=list(ex.tags),
        tokens_est=_estimate_tokens_simple(ex.title + " " + ex.body),
    )
    for ex in _RAW_EXAMPLES
]
