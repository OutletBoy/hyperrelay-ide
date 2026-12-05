"""SoulWriteTool -- the AI keeps saved notes about the project (soul.json; aimakeup C6 words)."""
from __future__ import annotations

import json
import logging
import re

from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)

__all__ = ["REPLACEABLE_SECTIONS", "SoulWriteTool"]

logger = logging.getLogger(__name__)

_VALID_ACTIONS = frozenset({"append", "replace_section"})

_PROTECTED_KEYS = frozenset({"version", "project"})

_RECOGNIZED_SECTIONS = frozenset({
    "facts", "do_not_repeat", "preferences",
    "communication_style", "values", "personality",
})

# The named sections a replace_section call rewrites whole. The saved-notes prompt section
# (section_builders.build_saved_notes) reads this set: a section in it is never shortened
# silently, or the AI would rewrite it from the short copy and erase the rest.
REPLACEABLE_SECTIONS = _RECOGNIZED_SECTIONS - _PROTECTED_KEYS

_MAX_TEXT_CHARS = 10_000
_MAX_SOUL_CHARS = 30_000

# B-13: the AI reads its notes back in the prompt with their "[AI]" mark on, and may write a
# line back as it read it. Every leading mark (and the spaces around it) is stripped before the
# one mark is added, so a line carries it once however it arrives. A mark mid-line is the
# note's own words and stays.
_AI_MARK = "[AI]"
_LEADING_MARKS = re.compile(r"^\s*(?:\[AI\]\s*)+")


def _unmarked(line: str) -> str:
    """The line with every leading "[AI]" mark removed, trimmed."""
    return _LEADING_MARKS.sub("", line).strip()


def _marked(line: str) -> str:
    """The line with exactly one leading "[AI]" mark."""
    return f"{_AI_MARK} {_unmarked(line)}"


def _heal_doubled_marks(soul: dict) -> None:
    """Collapse "[AI] [AI] x" saved before the fix to "[AI] x" in every list section.

    Runs on each write, so the file itself heals and every reader (the prompt, the
    panel) agrees. A line with no leading mark (the person's) is left as it is.
    """
    for key, value in soul.items():
        if key in _PROTECTED_KEYS or not isinstance(value, list):
            continue
        soul[key] = [
            _marked(item)
            if isinstance(item, str) and _LEADING_MARKS.match(item) and _unmarked(item)
            else item
            for item in value
        ]


def _replacement_lines(text: str, existing: list) -> list:
    """The new list for a replace_section call: the AI's lines marked once, and a line
    the person wrote (present unmarked in the section) copied back without a mark."""
    persons = {
        item.strip() for item in existing
        if isinstance(item, str) and not _LEADING_MARKS.match(item)
    }
    lines = []
    for raw in text.split("\n"):
        if not _unmarked(raw):
            continue
        plain = raw.strip()
        lines.append(plain if plain in persons else _marked(plain))
    return lines


class SoulWriteTool(BaseTool):
    """Append to or replace a section of the project's saved notes (stored as soul.json).

    The saved notes (soul.json, its old name) hold facts, preferences
    and things not to repeat for the project. Invariant K: the notes can
    never be emptied -- only appended to or refined.
    """

    @property
    def name(self) -> str:
        return "soul_write"

    def description(self) -> str:
        # aimakeup C6: the model-facing words say "saved notes" -- facts and preferences
        # about this project. Who the AI is (its own soul) is makeup_write's; the name,
        # the schema keys and soul.json stay, so old chats' calls still replay.
        return (
            "Keep saved notes about this project: durable facts, preferences and things "
            "not to repeat, which come back in later chats. Use 'append' to add one new "
            "fact, or 'replace_section' to rewrite a named section of the notes (facts, "
            "preferences, values, etc.). The saved notes can be refined but never emptied "
            "or deleted."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["append", "replace_section"],
                    "description": "The operation to perform.",
                },
                "section": {
                    "type": "string",
                    "description": (
                        "Section of the saved notes to rewrite. Required for "
                        "replace_section. Recognized: facts, do_not_repeat, "
                        "preferences, communication_style, values."
                    ),
                },
                "text": {
                    "type": "string",
                    "description": "The note to add, or the section's new text.",
                },
                "reason": {
                    "type": "string",
                    "description": "Why this change is being made.",
                },
            },
            "required": ["action", "text"],
        }

    def self_improvement_purpose(self) -> str:
        return (
            "save a durable project fact (append) or replace a standing section such "
            "as preferences or do_not_repeat (replace_section); saved notes come back "
            "in later chats"
        )

    def non_path_class(self) -> str:
        return (
            "saved-notes section fields; the notes file's location is the tool's own "
            "and is never caller-named"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        action = params.get("action", "")
        if action not in _VALID_ACTIONS:
            return ValidationResult.fail(
                f"action must be one of {sorted(_VALID_ACTIONS)}, got {action!r}"
            )

        text = params.get("text", "")
        if not isinstance(text, str) or not text.strip():
            return ValidationResult.fail("text is required and must be non-empty")

        if not _unmarked(text):
            return ValidationResult.fail(
                "text is empty once the [AI] mark is removed; write the note itself"
            )

        if len(text.strip()) > _MAX_TEXT_CHARS:
            return ValidationResult.fail(
                f"text exceeds {_MAX_TEXT_CHARS:,} chars ({len(text.strip()):,})"
            )

        if action == "replace_section":
            section = params.get("section", "")
            if not section or not section.strip():
                return ValidationResult.fail(
                    "section is required for replace_section action"
                )
            section_key = section.strip().lower()
            if section_key in _PROTECTED_KEYS:
                return ValidationResult.fail(
                    f"Cannot replace protected section {section_key!r}"
                )

        return ValidationResult.ok()

    def is_destructive(self, params: dict) -> bool:
        return True

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        from server.engine.soul import SoulLoader
        from server.engine.soul_audit import (
            create_soul_audit_entry,
            append_soul_audit_entry,
        )

        action = params["action"]
        text = params["text"].strip()
        section = (params.get("section") or "").strip().lower()
        reason = params.get("reason", "AI proposed soul update")

        loader = SoulLoader(ctx.working_dir)
        soul = loader.load()
        before_snapshot = json.dumps(soul, indent=2)
        # Heal what was saved before the fix; the line this call adds is marked once by
        # _marked itself (healing it afterwards would hide a regression there).
        _heal_doubled_marks(soul)

        if action == "append":
            if "facts" not in soul or not isinstance(soul["facts"], list):
                soul["facts"] = []

            current_size = len(json.dumps(soul, ensure_ascii=False))
            if current_size + len(text) > _MAX_SOUL_CHARS:
                return ToolResult(
                    content=(
                        f"The saved notes would exceed {_MAX_SOUL_CHARS:,} chars. "
                        f"Current: {current_size:,}, adding: {len(text):,}"
                    ),
                    is_error=True,
                )

            soul["facts"].append(_marked(text))

        elif action == "replace_section":
            if section not in soul and section not in _RECOGNIZED_SECTIONS:
                available = sorted(
                    k for k in soul.keys() if k not in _PROTECTED_KEYS
                )
                return ToolResult(
                    content=(
                        f"Section {section!r} not found in the saved notes. "
                        f"Available: {available}"
                    ),
                    is_error=True,
                )

            current_size = len(json.dumps(soul, ensure_ascii=False))
            old_section_size = len(
                json.dumps(soul.get(section, ""), ensure_ascii=False)
            )
            projected = current_size - old_section_size + len(text)
            if projected > _MAX_SOUL_CHARS:
                return ToolResult(
                    content=(
                        f"The saved notes would exceed {_MAX_SOUL_CHARS:,} chars "
                        f"after replacement. Projected: {projected:,}"
                    ),
                    is_error=True,
                )

            existing = soul.get(section)
            if isinstance(existing, list):
                soul[section] = _replacement_lines(text, existing)
            elif isinstance(existing, dict):
                soul[section] = {
                    "_ai_content": text,
                    "_modified_by": "ai",
                }
            else:
                soul[section] = text

        loader.save(soul)

        try:
            before_dict = json.loads(before_snapshot)
            audit_entry = create_soul_audit_entry(
                project_root=ctx.working_dir,
                actor="ai",
                action=f"soul_write_{action}",
                before=before_dict,
                after=soul,
                session_id=ctx.session_id,
                detail=f"{reason}. Section: {section or 'facts'}",
            )
            append_soul_audit_entry(ctx.working_dir, audit_entry)
        except Exception as audit_err:
            logger.warning("Soul audit log failed (non-fatal): %s", audit_err)

        label = (
            "Added to the saved notes"
            if action == "append"
            else f"Rewrote the saved notes section '{section}'"
        )
        preview = text[:100] + "..." if len(text) > 100 else text
        return ToolResult(
            content=f"{label}: {preview}",
            is_error=False,
        )
