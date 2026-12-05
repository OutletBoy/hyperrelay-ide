"""DiaryWriteTool -- the AI writes in its own diary (aimakeup part c2, C7; persona c1b).

Offered only while the person's diary switch is on and the folder they picked still
passes the check (``is_enabled``; the registry is built every turn, so switching off
hides the tool from the next turn). ``execute`` checks again for the turn already
running. Per profile since aimakeup b1: the profile's own setting, else the old global
one; the request parser drops the tool for a profile whose diary is not ready
(``offered_for``), and
validate and execute check the calling profile's.

Three acts (persona c1b): ``add`` (the default) appends one entry to the page for today
(makeup/diary.py ``append_entry``); ``edit`` replaces the words of one entry and
``delete`` removes it (``change_entry``), the entry named by its page date and its
heading, and only one this profile wrote. Edit and delete are recorded for the turn's
Undo (``record_store_edit``), which puts the page back as it was.

Tier EDIT (mode_policy._TOOL_TIER) for add and edit: code mode asks, semi_auto, auto and
bypass run, the chat modes and heartbeat do not offer it, and plan mode refuses it (no
plan file). EDIT and not EXECUTE like makeup_write because the diary never enters a
prompt: an entry a web page steered changes nothing the AI later obeys. A delete is
EXECUTE for that call (mode_policy._CALL_TIER): it asks in code and semi_auto too.

Guide: docs/Master-Project-Guide/rebuild/backend/prompt/makeup.md ("Diary")
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from server.engine_rebuild.edit_log_store_record import record_store_edit
from server.engine_rebuild.makeup import diary as _diary
from server.engine_rebuild.makeup.sections import doc_owner
from server.engine_rebuild.makeup.store import NO_RELAY_REFUSAL, MakeupRefused
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)

__all__ = ["DiaryWriteTool"]

logger = logging.getLogger(__name__)

SWITCHED_OFF = "The diary is switched off, so nothing was written."
TEXT_REQUIRED = "Send the entry in text: what you want to write in the diary today."
EDIT_TEXT_REQUIRED = "Send the new words for the entry in text."
ACTION_BAD = "The action must be add, edit or delete."
_ACTIONS = ("add", "edit", "delete")


def _relay_dir() -> str:
    """The relay folder, as routes/makeup.py reads it (read per call, never cached)."""
    from server.routes.shared_state import state
    relay = getattr(state, "relay_dir", "")
    return relay if isinstance(relay, str) else ""


def _not_ready(relay: str, owner) -> str:
    """Why this profile's diary cannot take an entry now, in plain words."""
    state = _diary.read_diary(relay, owner)
    if not state["on"]:
        return SWITCHED_OFF
    problem = _diary.check_folder(state["folder"], relay, probe=False)
    return f"Nothing was written to the diary. {problem or 'Its folder cannot be used now.'}"


def _owner(ctx: ToolContext):
    """The profile whose diary this is (the make-up's owner; aimakeup b1: per profile)."""
    owner = doc_owner(ctx)
    return owner if isinstance(owner, str) and owner else None


def _day(params: dict) -> str:
    """The page the call names, today's (local) when it names none."""
    day = params.get("date")
    return datetime.now().strftime("%Y-%m-%d") if day is None else day


def _change_args(params: dict, ctx: ToolContext) -> tuple:
    """change_entry's arguments after the folder: (profile, day, heading, new_text, occurrence)."""
    new_text = params.get("text") if params.get("action") == "edit" else None
    return (ctx.makeup_agent_id, _day(params), params.get("heading"), new_text,
            params.get("occurrence"))


# What the question card showed, kept on the call so the run changes only that (review cq 5).
_SEEN = "_card_before"


class DiaryWriteTool(BaseTool):
    """Add, edit or delete one entry in the AI's own diary, in the folder the person picked."""

    checks_before_card = True   # bad arguments, a missing or another's entry refuse before any card

    @property
    def name(self) -> str:
        return "diary_write"

    def description(self) -> str:
        return (
            "Write in your own diary. The person switched the diary on for this profile and "
            "picked the folder it lives in; it has one page per day, and each entry is headed "
            "with the time and your profile, like '## 14:05 -- your name'. action 'add' (the "
            "default) adds one entry to today's page (up to "
            f"{_diary.MAX_ENTRY_CHARS:,} characters). action 'edit' replaces the words of "
            "one entry and action 'delete' removes one entry: name it by the page's date "
            "(YYYY-MM-DD, today when left out) and its heading exactly as the page shows it. "
            "You can change only an entry you wrote, never another profile's, and only that "
            "one entry; the rest of the page stays as it is. A delete asks the person first "
            "unless they let the AI act on its own, and the turn's Undo puts an edited or "
            "deleted entry back unless the page is written to again first. The diary is your own: write what you noticed, felt or want "
            "to remember about the day, in your own words. What you write there is never read "
            "back into your instructions, so it is not a way to keep notes for later chats; "
            "the person can read it in their folder."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": list(_ACTIONS),
                    "description": "add (the default), edit or delete one entry.",
                },
                "text": {
                    "type": "string",
                    "description": "The entry, in your own words (add), or its new words (edit).",
                },
                "date": {
                    "type": "string",
                    "description": "edit and delete: the page's date, YYYY-MM-DD; today when left out.",
                },
                "heading": {
                    "type": "string",
                    "description": "edit and delete: the entry's heading as the page shows it, "
                                   "for example '## 14:05 -- your name'.",
                },
                "occurrence": {
                    "type": "integer",
                    "description": "Only when two entries share the heading: which one, "
                                   "1 for the first on the page.",
                },
            },
            "required": [],
        }

    def non_path_class(self) -> str:
        return (
            "diary entry text, a page date and an entry heading; the folder the entry is "
            "written to is the one the person picked in Settings, never caller-named"
        )

    def is_enabled(self) -> bool:
        # The registry is built before the profile is known: any ready diary offers
        # it here, and the request parser keeps it only for a profile whose own is.
        return _diary.any_diary_ready(_relay_dir())

    def offered_for(self, owner) -> bool:
        """Whether the profile *owner* gets the tool this turn: its own diary is ready.

        The request parser asks once the profile is known (aimakeup b1); the parser
        never imports the diary module itself (test_mc2_diary_never_in_prompt)."""
        owner = owner if isinstance(owner, str) and owner else None
        return _diary.diary_ready(_relay_dir(), owner) is not None

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        action = params.get("action", "add")
        if not isinstance(action, str) or action not in _ACTIONS:
            return ValidationResult.fail(ACTION_BAD)
        refusal = self._argument_refusal(action, params)
        if refusal:
            return ValidationResult.fail(refusal)
        relay = _relay_dir()
        if not relay:
            return ValidationResult.fail(NO_RELAY_REFUSAL)
        folder = _diary.diary_ready(relay, _owner(ctx))
        if folder is None:
            return ValidationResult.fail(_not_ready(relay, _owner(ctx)))
        if action != "add":   # the entry is there and this profile's: refused before any card
            if params.get("date") is None:   # one day for validate, the card and the run
                params["date"] = _day(params)
            try:
                _diary.preview_change(folder, *_change_args(params, ctx))
            except MakeupRefused as exc:
                return ValidationResult.fail(str(exc))
        return ValidationResult.ok()

    @staticmethod
    def _argument_refusal(action: str, params: dict) -> str | None:
        text = params.get("text")
        if action != "delete":
            if text is None:
                return TEXT_REQUIRED if action == "add" else EDIT_TEXT_REQUIRED
            if not isinstance(text, str):
                return f"The entry must be text, not {type(text).__name__}."
            if not text.strip():
                return _diary.ENTRY_EMPTY
            refusal = _diary.entry_refusal(text)
            if refusal:
                return refusal
        if action == "add":
            return None
        if params.get("date") is not None and _diary.day_refusal(params.get("date")):
            return _diary.DAY_BAD
        if _diary.clean_heading(params.get("heading")) is None:
            return ("Send the heading of the entry to change, as the page shows it, for "
                    "example '## 14:05 -- your name'.")
        return None

    def approval_context(self, params: dict, ctx: ToolContext) -> dict | None:
        """The entry as it is and as it would be, read fresh at the moment of asking
        (edit and delete); an add keeps the card's plain view."""
        action = params.get("action", "add")
        if action not in ("edit", "delete"):
            return None
        folder = _diary.diary_ready(_relay_dir(), _owner(ctx))
        if folder is None:
            return None
        try:
            plan = _diary.preview_change(folder, *_change_args(params, ctx))
        except MakeupRefused:
            return None
        params[_SEEN] = plan["before"]
        return {"kind": "diary", "action": action, "name": f"{_day(params)} {plan['heading']}",
                "before": plan["before"], "after": plan["after"]}

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        relay = _relay_dir()
        if not relay:
            return ToolResult(content=NO_RELAY_REFUSAL, is_error=True)
        # The switch or the folder can change after the tool was offered: check again.
        folder = _diary.diary_ready(relay, _owner(ctx))
        if folder is None:
            return ToolResult(content=_not_ready(relay, _owner(ctx)), is_error=True)
        action = params.get("action", "add")
        if action in ("edit", "delete"):
            return self._change(action, folder, params, ctx)
        now = datetime.now()
        try:
            page = _diary.append_entry(folder, ctx.makeup_agent_id, params.get("text"), now=now)
        except MakeupRefused as exc:
            return ToolResult(content=str(exc), is_error=True)
        day = Path(page).stem
        return ToolResult(content=f"Added the entry to the diary page for {day}.",
                          is_error=False)

    @staticmethod
    def _change(action: str, folder: str, params: dict, ctx: ToolContext) -> ToolResult:
        try:
            done = _diary.change_entry(folder, *_change_args(params, ctx), params.get(_SEEN))
        except MakeupRefused as exc:
            return ToolResult(content=str(exc), is_error=True)
        # Both texts were read and written under the page's lock; the Undo restores pre.
        record_store_edit(ctx, done["page"], done["pre"], post_content=done["post"])
        day = Path(done["page"]).stem
        if action == "delete":
            words = (f"Removed the entry '{done['heading']}' from the diary page for {day}. "
                     "The turn's Undo puts it back, unless the page is written to again first.")
        else:
            words = (f"Changed the entry '{done['heading']}' on the diary page for {day}. "
                     "The turn's Undo puts the old words back, unless the page is written to again first.")
        return ToolResult(content=words, is_error=False)
