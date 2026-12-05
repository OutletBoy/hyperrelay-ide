"""AskUserQuestionTool -- structured interactive prompt with pause/resume."""
from __future__ import annotations

import json
import unicodedata

from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)

__all__ = ["AskUserQuestionTool"]

_MAX_QUESTIONS = 4
_MIN_OPTIONS = 2
_MAX_OPTIONS = 4
_HEADER_MAX_LEN = 12

_ZWJ = "‍"


def _joins_previous(ch: str) -> bool:
    """A code point drawn as part of the character before it (accent, variation
    selector, skin tone, emoji tag), so the person does not see it as its own."""
    cp = ord(ch)
    return (
        unicodedata.category(ch) in ("Mn", "Me")
        or 0xFE00 <= cp <= 0xFE0F
        or 0x1F3FB <= cp <= 0x1F3FF
        or 0xE0020 <= cp <= 0xE007F
    )


def _visible_len(text: str) -> int:
    """Characters as the person sees them: an accented letter, a flag, a family emoji
    or a thumbs-up with a skin tone each count once (stdlib approximation of grapheme
    clusters; a header is a short chip label, so the common sequences are enough)."""
    count = 0
    after_zwj = False
    pending_flag = False
    for ch in text:
        if ch == _ZWJ:
            after_zwj = True
            continue
        if after_zwj or _joins_previous(ch):
            after_zwj = False
            continue
        if 0x1F1E6 <= ord(ch) <= 0x1F1FF:  # regional indicators pair into one flag
            if pending_flag:
                pending_flag = False
                continue
            pending_flag = True
        else:
            pending_flag = False
        count += 1
    return count


class AskUserQuestionTool(BaseTool):
    """Request clarification from the operator via structured question cards.

    The agent runner intercepts the returned payload, emits a
    ``UserQuestionEvent`` on the SSE stream, and suspends the turn until
    the operator submits answers through the IDE.
    """

    @property
    def name(self) -> str:
        return "ask_user_question"

    def description(self) -> str:
        return (
            "Present the operator with 1-4 structured questions, each "
            "carrying a short header chip, question text, and 2-4 answer "
            "options with labels and descriptions. An 'Other' free-text "
            "option is appended automatically. The turn pauses until the "
            "operator submits answers."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "questions": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": _MAX_QUESTIONS,
                    "items": {
                        "type": "object",
                        "properties": {
                            "question": {
                                "type": "string",
                                "description": "The question to ask the operator.",
                            },
                            "header": {
                                "type": "string",
                                "maxLength": _HEADER_MAX_LEN,
                                "description": "Short chip label (max 12 chars).",
                            },
                            "options": {
                                "type": "array",
                                "minItems": _MIN_OPTIONS,
                                "maxItems": _MAX_OPTIONS,
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "label": {
                                            "type": "string",
                                            "description": "Display text for this choice.",
                                        },
                                        "description": {
                                            "type": "string",
                                            "description": "Explanation of this choice.",
                                        },
                                    },
                                    "required": ["label", "description"],
                                },
                                "description": "Available choices.",
                            },
                            "multiSelect": {
                                "type": "boolean",
                                "default": False,
                                "description": "Allow multiple selections.",
                            },
                        },
                        "required": ["question", "header", "options"],
                    },
                    "description": "1-4 questions to present to the operator.",
                },
            },
            "required": ["questions"],
        }

    def non_path_class(self) -> str:
        return (
            "questions is a list of structured question objects rendered to the user"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        questions = params.get("questions")
        if not isinstance(questions, list) or not questions:
            return ValidationResult.fail(
                "'questions' must be a non-empty array"
            )
        if len(questions) > _MAX_QUESTIONS:
            return ValidationResult.fail(
                f"at most {_MAX_QUESTIONS} questions allowed"
            )
        for i, q in enumerate(questions):
            if not isinstance(q, dict):
                return ValidationResult.fail(
                    f"questions[{i}] must be an object"
                )
            text = q.get("question")
            if not isinstance(text, str) or not text.strip():
                return ValidationResult.fail(
                    f"questions[{i}].question must be a non-empty string"
                )
            header = q.get("header")
            if not isinstance(header, str) or not header.strip():
                return ValidationResult.fail(
                    f"questions[{i}].header must be a non-empty string"
                )
            header_len = _visible_len(header.strip())
            if header_len > _HEADER_MAX_LEN:
                return ValidationResult.fail(
                    f"questions[{i}].header is {header_len} characters; "
                    f"keep it to {_HEADER_MAX_LEN} or fewer"
                )
            options = q.get("options")
            if not isinstance(options, list):
                return ValidationResult.fail(
                    f"questions[{i}].options must be an array"
                )
            if len(options) < _MIN_OPTIONS:
                return ValidationResult.fail(
                    f"questions[{i}].options must have at least "
                    f"{_MIN_OPTIONS} entries"
                )
            if len(options) > _MAX_OPTIONS:
                return ValidationResult.fail(
                    f"questions[{i}].options must have at most "
                    f"{_MAX_OPTIONS} entries"
                )
            for j, opt in enumerate(options):
                if not isinstance(opt, dict):
                    return ValidationResult.fail(
                        f"questions[{i}].options[{j}] must be an object"
                    )
                if not isinstance(opt.get("label"), str) or not opt["label"].strip():
                    return ValidationResult.fail(
                        f"questions[{i}].options[{j}].label must be "
                        f"a non-empty string"
                    )
                if not isinstance(opt.get("description"), str):
                    return ValidationResult.fail(
                        f"questions[{i}].options[{j}].description must "
                        f"be a string"
                    )
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:
        return True

    def is_concurrency_safe(self, params: dict) -> bool:
        return False

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        questions = []
        for q in params["questions"]:
            questions.append({
                "question": q["question"],
                "header": q["header"].strip(),
                "options": [
                    {"label": o["label"], "description": o["description"]}
                    for o in q["options"]
                ],
                "multiSelect": bool(q.get("multiSelect", False)),
            })
        payload = {
            "kind": "user_question",
            "questions": questions,
        }
        return ToolResult(content=json.dumps(payload, ensure_ascii=False))
