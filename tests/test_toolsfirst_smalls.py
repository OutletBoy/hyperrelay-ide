"""toolsfirst S6 smalls: soul_write marks a line "[AI]" exactly once (B-13);
ask_user_question refuses a header over 12 characters (A-12).

Plan: docs/PLANS/ide-product/2026-12-02-toolsfirst-the-ides-tools-work-like-claude-codes.md (S6).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools.ask_user_question import AskUserQuestionTool
from server.engine_rebuild.tools.soul_write import SoulWriteTool


def _ctx(tmp_path: Path) -> ToolContext:
    return ToolContext(session_id="s6", agent_id="s6-agent", working_dir=str(tmp_path))


def _seed_soul(tmp_path: Path, **sections) -> Path:
    path = tmp_path / ".pinpals" / "soul.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    soul = {"version": "1.0", "project": {"name": "p"}, "facts": [],
            "do_not_repeat": [], "preferences": {}}
    soul.update(sections)
    path.write_text(json.dumps(soul), encoding="utf-8")
    return path


def _write(tmp_path: Path, **params) -> dict:
    tool = SoulWriteTool()
    ctx = _ctx(tmp_path)
    verdict = tool.validate(params, ctx)
    assert verdict.result, verdict
    result = tool.execute(params, ctx)
    assert not result.is_error, result.content
    return json.loads((tmp_path / ".pinpals" / "soul.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- B-13 soul_write


@pytest.mark.parametrize("text", ["uses pnpm", "[AI] uses pnpm", "[AI] [AI] uses pnpm",
                                  "[AI][AI]  uses pnpm"])
def test_s6_ai_prefix_never_doubled(tmp_path, text):
    """Append: however the line arrives, it is saved with exactly one mark."""
    _seed_soul(tmp_path)
    soul = _write(tmp_path, action="append", text=text)
    assert soul["facts"][-1] == "[AI] uses pnpm"


def test_s6_ai_prefix_never_doubled_replace_list(tmp_path):
    """replace_section on a list section: lines the AI read back with the mark stay single."""
    _seed_soul(tmp_path, do_not_repeat=["[AI] no tabs", "[AI] [AI] no emoji"])
    soul = _write(tmp_path, action="replace_section", section="do_not_repeat",
                  text="[AI] no tabs\n[AI] [AI] no emoji\n\n   \nnew rule")
    assert soul["do_not_repeat"] == ["[AI] no tabs", "[AI] no emoji", "[AI] new rule"]


def test_s6_person_line_keeps_no_mark(tmp_path):
    """A line the person wrote, copied back by the AI, keeps no mark it did not have."""
    _seed_soul(tmp_path, do_not_repeat=["never push to main", "[AI] no tabs"])
    soul = _write(tmp_path, action="replace_section", section="do_not_repeat",
                  text="never push to main\nno tabs")
    assert soul["do_not_repeat"] == ["never push to main", "[AI] no tabs"]


def test_s6_mid_line_mark_untouched(tmp_path):
    """"[AI]" in the middle of a line is the note's own words, kept as written."""
    _seed_soul(tmp_path)
    soul = _write(tmp_path, action="append", text="the [AI] tag marks AI notes")
    assert soul["facts"][-1] == "[AI] the [AI] tag marks AI notes"


def test_s6_text_and_dict_sections_keep_shapes(tmp_path):
    """Text and dict sections keep today's shapes (no per-line mark)."""
    _seed_soul(tmp_path, values="old text", preferences={"tabs": "no"})
    soul = _write(tmp_path, action="replace_section", section="values", text="be kind")
    assert soul["values"] == "be kind"
    soul = _write(tmp_path, action="replace_section", section="preferences", text="dark theme")
    assert soul["preferences"] == {"_ai_content": "dark theme", "_modified_by": "ai"}


def test_s6_saved_doubles_heal_on_next_write(tmp_path):
    """Notes saved before the fix with "[AI] [AI]" come back with one mark at the next write."""
    _seed_soul(tmp_path, facts=["[AI] [AI] old fact", "person fact"],
               do_not_repeat=["[AI] [AI] [AI] old rule"])
    soul = _write(tmp_path, action="append", text="new fact")
    assert soul["facts"] == ["[AI] old fact", "person fact", "[AI] new fact"]
    assert soul["do_not_repeat"] == ["[AI] old rule"]


def test_s6_mark_only_text_refused(tmp_path):
    """Text that is only the mark is an empty note: refused, nothing saved."""
    tool = SoulWriteTool()
    verdict = tool.validate({"action": "append", "text": "[AI] [AI] "}, _ctx(tmp_path))
    assert not verdict.result
    assert "empty" in (verdict.message or "").lower()


# ---------------------------------------------------------- A-12 ask_user_question


def _q(header: str) -> dict:
    return {"questions": [{"question": "Which?", "header": header,
                           "options": [{"label": "A", "description": "a"},
                                       {"label": "B", "description": "b"}]}]}


@pytest.mark.parametrize("header,count", [("Thirteen chrs", 13),
                                          ("A fifteen chars", 15),
                                          ("中" * 13, 13),
                                          ("\U0001F1FA\U0001F1F8" * 13, 13),
                                          ("é" * 13, 13)])
def test_s6_header_over_12_refused(tmp_path, header, count):
    verdict = AskUserQuestionTool().validate(_q(header), _ctx(tmp_path))
    assert not verdict.result
    assert verdict.message == (
        f"questions[0].header is {count} characters; keep it to 12 or fewer"
    )


@pytest.mark.parametrize("header", ["Twelve chars", "  Twelve chars  ", "中" * 12,
                                    "\U0001F680" * 12, "Plan",
                                    # what the person sees as one character, many code points:
                                    # a family emoji (ZWJ), a flag (two regional indicators),
                                    # a thumbs-up with skin tone, an e with a combining accent
                                    "\U0001F468‍\U0001F469‍\U0001F467" * 12,
                                    "\U0001F1FA\U0001F1F8" * 12,
                                    "\U0001F44D\U0001F3FD" * 12,
                                    "é" * 12,
                                    "❤️" * 12])
def test_s6_header_at_12_kept(tmp_path, header):
    tool = AskUserQuestionTool()
    verdict = tool.validate(_q(header), _ctx(tmp_path))
    assert verdict.result, verdict.message
    payload = json.loads(tool.execute(_q(header), _ctx(tmp_path)).content)
    assert payload["questions"][0]["header"] == header.strip()


def test_s6_header_error_names_the_question(tmp_path):
    params = _q("ok")
    params["questions"].append(dict(params["questions"][0], header="Way too long header"))
    verdict = AskUserQuestionTool().validate(params, _ctx(tmp_path))
    assert verdict.message == "questions[1].header is 19 characters; keep it to 12 or fewer"
