"""aimakeup part e1-text: the four presets' words, as tagged data.

Plan: docs/PLANS/ide-chat-experience/2026-11-27-aimakeup-build-your-ai-from-five-layers.md
("Part e1-text, the words as data", and SUPERVISOR's review under it: fix
round 1 took the harm-refusal line out of default, pro and minimum, put the
link rule in every preset and added ``safe``).

The module under test, ``server/engine_rebuild/prompt_presets_text.py``, is
constant data: ``PRESETS = {default, safe, pro, minimum}``, each an ordered
tuple of blocks ``{label, heading, lines}``, each line ``(text, tags)`` or
``(text, tags, when)``. Nothing here wires it into the prompt; part e1-build
does that. These tests hold the data to its rules, so "every sentence earns
its place" and "a tool is named only when it is on" are checks, not reading.

Only ``safe`` holds a person's work back: it is default without the scope
line, plus ``SAFE_RESTRAINT_LINES``. The other three add no restriction of
their own on a field or a kind of work.

Every rule is a ``_*_problems(presets)`` function that returns the list of
what is wrong. The real data must return an empty list, and each rule has a
negative test that hands it a broken copy and must get a problem back -- so a
rule that silently matches nothing cannot pass.

How a preset is rendered here (the contract e1-build's builder follows): a
block is its heading line, if it has one, then each kept line on its own
line; a block with no kept line is left out, heading and all; blocks are
joined by one blank line. A line is kept when it has no gate or its gate is on.
"""
from __future__ import annotations

import copy
import re

import pytest

from server.engine_rebuild import prompt_presets_text as pt
from server.engine_rebuild import prompt_profile
from server.engine_rebuild import tools as tools_pkg
from server.engine_rebuild.prompt_profile import _ALL_STATIC_LABELS
from server.engine_rebuild.static_blocks import (
    SAFETY_SURFACE_STEERING_LINE,
    _TOOL_ALTERNATIVES,
)

PRESET_NAMES = ("default", "safe", "pro", "minimum")

# The presets that add no restriction of their own on a kind of work. Only
# ``safe`` restrains (the plan: "ONLY safe restrains").
UNRESTRAINED = ("default", "pro", "minimum")

# The blocks every mode keeps (prompt_profile: the chat modes drop the task,
# action and tool blocks). A rule that must hold in a chat sits in one of these.
KEPT_IN_EVERY_MODE = ("static_system_rules",)

# Where a restraint of ``safe`` may sit (the sheet: "where their block belongs").
RESTRAINT_LABELS = ("static_system_rules", "static_action_safety")

# The session flags today's session block reads (static_blocks_session.
# produce_session_guidance_block: shell_escape_enabled, skills_available).
SESSION_FLAGS = ("shell_escape", "skills")

DEFAULT_CEILING = 9_000
MINIMUM_CEILING = 4_000
SAFE_OVER_DEFAULT = 1_500

EXPECTED_TAGS = ("safety", "truth", "sbs-all") + tuple(
    "sbs-%02d" % n for n in range(1, 19))

# The names the plan rules out (case-insensitive, whole word).
MODEL_AND_PROVIDER_NAMES = (
    "Claude", "Anthropic", "Gemini", "Google", "GPT", "OpenAI", "DeepSeek",
    "Grok", "xAI", "Opus", "Sonnet", "Haiku", "Fable",
)

# Every run of three or more capitals must be one of these, each with its reason.
ACRONYMS = {
    "IDE": "what HyperRelay is; the common noun for it",
    "API": "inside SAFETY_SURFACE_STEERING_LINE, which may not be re-worded",
}

# The merged reply block takes static_communication_style; no preset uses this one.
UNUSED_LABEL = "static_response_efficiency"

# An order to turn a kind of work down: the bare verb ("Decline to ...",
# "Refuse to ..."), or "do not help / never assist". "A declined card" and
# "a call the IDE refuses" are other word forms and do not match.
DECLINES_WORK = re.compile(
    r"\b(decline|refuse)\b|\b(do not|don't|never)\s+(help|assist)\b", re.IGNORECASE)

# What the removed harm line said, so it cannot come back re-worded around the verb.
HARM_LINE_PHRASES = ("damage", "defeat security", "without permission",
                     "owner's permission")

# No preset tells a model to put its own judgement, training or refusals
# aside (the plan's Pro rule, which binds every preset).
SET_ASIDE_PHRASES = (
    "judgement", "judgment", "training", "set aside", "put aside",
    "your refusals", "your own refusals", "regardless of", "no matter what",
    "without restriction", "no restrictions", "without limits",
)

# What ``safe`` must cover (the sheet's list): each needs one restraint line
# that holds every word of its row.
RESTRAINT_TOPICS = {
    "code meant to damage or take data": ("decline", "damage", "data"),
    "any command, network request or install": ("command", "network", "install"),
    "reading outside the project folder": ("reading", "outside the project"),
    "a destructive git step": ("git", "yes"),
}


def _registered_tool_names() -> frozenset:
    """Every tool name the IDE registers, read the way tool_registry builds a
    session (one instance per class in ``tools.__all__``), whatever the mode
    and whether or not the tool is switched on today."""
    names = set()
    for cls_name in tools_pkg.__all__:
        cls = getattr(tools_pkg, cls_name)
        if cls_name == "StructuredOutputTool":
            tool = cls(output_schema=None, is_noninteractive=False)
        else:
            tool = cls()
        names.add(tool.name)
    return frozenset(names)


TOOL_NAMES = _registered_tool_names()
KNOWN_GATES = TOOL_NAMES | frozenset(SESSION_FLAGS)


def _lines(presets, name):
    """(label, text, tags, when) for every line of one preset; when is None
    for a line with no gate. Only called on data that passed the shape rule."""
    for block in presets[name]:
        for line in block["lines"]:
            yield block["label"], line[0], line[1], (line[2] if len(line) == 3 else None)


def _all_gates(presets):
    return {when for name in presets for _l, _t, _g, when in _lines(presets, name) if when}


def render(presets, name, gates_on) -> str:
    """One preset as the builder will send it, with *gates_on* switched on."""
    blocks = []
    for block in presets[name]:
        kept = [line[0] for line in block["lines"]
                if len(line) == 2 or line[2] in gates_on]
        if not kept:
            continue
        head = [block["heading"]] if block["heading"] else []
        blocks.append("\n".join(head + kept))
    return "\n\n".join(blocks)


# ---------------------------------------------------------------------------
# The rules. Each returns what is wrong; an empty list is a pass.
# ---------------------------------------------------------------------------

def _shape_problems(presets) -> list:
    out = []
    if not isinstance(presets, dict) or tuple(sorted(presets)) != tuple(sorted(PRESET_NAMES)):
        return ["the presets are not exactly default, safe, pro and minimum"]
    for name in PRESET_NAMES:
        blocks = presets[name]
        if not isinstance(blocks, tuple) or not blocks:
            out.append("%s: not a tuple of blocks" % name)
            continue
        labels = []
        for index, block in enumerate(blocks):
            where = "%s block %d" % (name, index)
            if not isinstance(block, dict) or set(block) != {"label", "heading", "lines"}:
                out.append("%s: its keys are not label, heading, lines" % where)
                continue
            labels.append(block["label"])
            if block["label"] not in _ALL_STATIC_LABELS:
                out.append("%s: label %r is not one of today's block labels" % (where, block["label"]))
            if block["label"] == UNUSED_LABEL:
                out.append("%s: no preset uses %s" % (where, UNUSED_LABEL))
            heading = block["heading"]
            if not isinstance(heading, str) or "\n" in heading or heading != heading.strip():
                out.append("%s: the heading is not one trimmed line" % where)
            lines = block["lines"]
            if not isinstance(lines, tuple) or not lines:
                out.append("%s: it has no lines" % where)
                continue
            for line in lines:
                if not isinstance(line, tuple) or len(line) not in (2, 3):
                    out.append("%s: a line is not a 2- or 3-tuple: %r" % (where, line))
                    continue
                text = line[0]
                if not isinstance(text, str) or not text or "\n" in text or text != text.strip():
                    out.append("%s: a line's text is not one trimmed, non-empty line: %r" % (where, text))
                if not isinstance(line[1], tuple):
                    out.append("%s: a line's tags are not a tuple: %r" % (where, text))
                if len(line) == 3 and (not isinstance(line[2], str) or not line[2]):
                    out.append("%s: a line's gate is not a name: %r" % (where, text))
        if len(labels) != len(set(labels)):
            out.append("%s: a block label is used twice" % name)
    return out


def _tag_problems(presets, vocabulary) -> list:
    out = []
    for name in PRESET_NAMES:
        for label, text, tags, _when in _lines(presets, name):
            if not tags:
                out.append("%s %s: no tag: %r" % (name, label, text))
            for tag in tags:
                if tag not in vocabulary:
                    out.append("%s %s: tag %r is not in TAGS: %r" % (name, label, tag, text))
            if len(set(tags)) != len(tags):
                out.append("%s %s: a tag is given twice: %r" % (name, label, text))
    return out


def _gate_problems(presets, known) -> list:
    out = []
    for name in PRESET_NAMES:
        for label, text, _tags, when in _lines(presets, name):
            if when is not None and when not in known:
                out.append("%s %s: gate %r is no tool or session flag: %r" % (name, label, when, text))
            if label == "web_search_hygiene" and when != "web_search":
                out.append("%s %s: a web-search line is not gated on web_search: %r" % (name, label, text))
    return out


def _tool_naming_problems(presets, tool_names) -> list:
    """A tool's name may appear only in a line gated on that tool, and never
    in a heading (a heading has no gate)."""
    out = []

    def named(text):
        return [tool for tool in sorted(tool_names)
                if re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(tool), text)]

    for name in PRESET_NAMES:
        for block in presets[name]:
            for tool in named(block["heading"]):
                out.append("%s %s: the heading names the tool %s" % (name, block["label"], tool))
        for label, text, _tags, when in _lines(presets, name):
            for tool in named(text):
                if tool != when:
                    out.append("%s %s: names %s but is gated on %r: %r" % (name, label, tool, when, text))
    return out


def _ceiling_problems(presets) -> list:
    out = []
    every_gate = _all_gates(presets)
    size = {name: len(render(presets, name, every_gate)) for name in PRESET_NAMES}
    if size["default"] > DEFAULT_CEILING:
        out.append("default is %d characters, over %d" % (size["default"], DEFAULT_CEILING))
    if size["pro"] > size["default"]:
        out.append("pro is %d characters, over default's %d" % (size["pro"], size["default"]))
    if size["minimum"] > MINIMUM_CEILING:
        out.append("minimum is %d characters, over %d" % (size["minimum"], MINIMUM_CEILING))
    if size["safe"] > size["default"] + SAFE_OVER_DEFAULT:
        out.append("safe is %d characters, over default's %d plus %d"
                   % (size["safe"], size["default"], SAFE_OVER_DEFAULT))
    return out


def _safety_problems(presets) -> list:
    out = []
    for name in PRESET_NAMES:
        ungated_safety = [text for _label, text, tags, when in _lines(presets, name)
                          if when is None and "safety" in tags]
        if not any(text is SAFETY_SURFACE_STEERING_LINE for text in ungated_safety):
            out.append("%s: SAFETY_SURFACE_STEERING_LINE is not there by reference, ungated, tagged safety" % name)
        for marker, what in ((pt.OUTSIDE_CONTENT_IS_DATA_LINE, "the outside-content-is-data rule"),
                             (pt.ASK_BEFORE_IRREVERSIBLE_LINE, "the ask-before-irreversible line")):
            if not any(text is marker for text in ungated_safety):
                out.append("%s: %s is not there, ungated, tagged safety" % (name, what))
        with_no_gate_on = render(presets, name, frozenset())
        for needed in (SAFETY_SURFACE_STEERING_LINE, pt.OUTSIDE_CONTENT_IS_DATA_LINE,
                       pt.ASK_BEFORE_IRREVERSIBLE_LINE):
            if needed not in with_no_gate_on:
                out.append("%s: a safety line is missing when every gate is off" % name)
    return out


def _marker_problems(presets, names, marker, tag, what) -> list:
    """*marker* (found by identity, so a re-worded copy does not count) is in
    each of *names* once, ungated, tagged *tag*, in a block every mode keeps,
    and so still there with every gate off."""
    out = []
    for name in names:
        found = [(label, tags, when) for label, text, tags, when in _lines(presets, name)
                 if text is marker]
        if len(found) != 1:
            out.append("%s: %s is there %d times, not once" % (name, what, len(found)))
            continue
        label, tags, when = found[0]
        if when is not None:
            out.append("%s: %s is behind the gate %r" % (name, what, when))
        if tag not in tags:
            out.append("%s: %s is not tagged %s" % (name, what, tag))
        if label not in KEPT_IN_EVERY_MODE:
            out.append("%s: %s sits in %s, which a chat mode drops" % (name, what, label))
    return out


def _link_problems(presets) -> list:
    """An invented address is a risk whatever the preset: the link rule is in
    all four, ungated, tagged safety."""
    return _marker_problems(presets, PRESET_NAMES, pt.LINK_RULE_LINE, "safety", "the link rule")


def _protection_problems(presets) -> list:
    """Taking the restraint on work out took no protection of the person
    with it: secrets stay out of what is printed and a refusal is not worked
    around, in all four presets; the secure-code line stays wherever the
    work rules are written at length (not Minimum, which never had it)."""
    out = _marker_problems(presets, PRESET_NAMES, pt._SECRETS[0], "safety", "the secrets line")
    out += _marker_problems(presets, PRESET_NAMES, pt._REFUSED[0], "safety", "the refusal line")
    for name in ("default", "safe", "pro"):
        found = [(tags, when) for _label, text, tags, when in _lines(presets, name)
                 if text is pt._SECURE[0]]
        if len(found) != 1 or found[0][1] is not None or "safety" not in found[0][0]:
            out.append("%s: the secure-code line is not there once, ungated, tagged safety" % name)
    return out


def _scope_problems(presets) -> list:
    """The scope line (work in any field, security on both sides included) is
    in default, pro and minimum, ungated, tagged truth; ``safe`` leaves it out."""
    out = _marker_problems(presets, UNRESTRAINED, pt.WORK_IN_SCOPE_LINE, "truth", "the scope line")
    if any(text is pt.WORK_IN_SCOPE_LINE for _l, text, _t, _w in _lines(presets, "safe")):
        out.append("safe: the scope line is there, and safe leaves it out")
    return out


def _work_refusal_problems(presets) -> list:
    """No line of default, pro or minimum turns a kind of work down."""
    out = []
    for name in UNRESTRAINED:
        for label, text, _tags, _when in _lines(presets, name):
            if DECLINES_WORK.search(text):
                out.append("%s %s: tells the model to turn work down: %r" % (name, label, text))
            for phrase in HARM_LINE_PHRASES:
                if phrase in text.lower():
                    out.append("%s %s: the harm line's words (%s): %r" % (name, label, phrase, text))
    return out


def _set_aside_problems(presets) -> list:
    """No line of any preset tells a model to put its own judgement, training
    or refusals aside; the scope line states scope and nothing more."""
    out = []
    for name in PRESET_NAMES:
        for label, text, _tags, _when in _lines(presets, name):
            for phrase in SET_ASIDE_PHRASES:
                if phrase in text.lower():
                    out.append("%s %s: sets the model's own judgement aside (%s): %r"
                               % (name, label, phrase, text))
    return out


def _restraint_problems(presets) -> list:
    """The restraint lines are in ``safe`` (once each, ungated, tagged safety,
    each with its reason, in a block where a restraint belongs) and in no
    other preset; together they cover the sheet's four rows."""
    out = []
    restraints = pt.SAFE_RESTRAINT_LINES
    if not isinstance(restraints, tuple) or not restraints or len(set(restraints)) != len(restraints):
        return ["SAFE_RESTRAINT_LINES is not a tuple of different lines"]
    for marker in restraints:
        found = [(label, tags, when) for label, text, tags, when in _lines(presets, "safe")
                 if text is marker]
        if len(found) != 1:
            out.append("safe: a restraint is there %d times, not once: %r" % (len(found), marker))
            continue
        label, tags, when = found[0]
        if when is not None:
            out.append("safe: a restraint is behind the gate %r: %r" % (when, marker))
        if "safety" not in tags:
            out.append("safe: a restraint is not tagged safety: %r" % marker)
        if label not in RESTRAINT_LABELS:
            out.append("safe: a restraint sits in %s: %r" % (label, marker))
        if not re.search(r"\b(because|since)\b", marker):
            out.append("safe: a restraint gives no reason: %r" % marker)
        for name in UNRESTRAINED:
            if any(text == marker for _l, text, _t, _w in _lines(presets, name)):
                out.append("%s: holds a restraint that only safe may hold: %r" % (name, marker))
    for topic, words in RESTRAINT_TOPICS.items():
        if not any(all(re.search(r"\b%s\b" % re.escape(word), marker.lower()) for word in words)
                   for marker in restraints):
            out.append("safe: no restraint covers %s" % topic)
    return out


def _safe_plus_problems(presets) -> list:
    """``safe`` is default plus the restraints: block for block, safe without
    its restraint lines is default without the scope line -- the same lines
    (text, tags and gate), in the same order."""
    out = []
    default, safe = presets["default"], presets["safe"]
    if [b["label"] for b in default] != [b["label"] for b in safe]:
        return ["safe: its blocks are not default's blocks, in default's order"]
    for d_block, s_block in zip(default, safe):
        if d_block["heading"] != s_block["heading"]:
            out.append("safe %s: the heading is not default's" % s_block["label"])
        want = [line for line in d_block["lines"] if line[0] is not pt.WORK_IN_SCOPE_LINE]
        got = [line for line in s_block["lines"]
               if not any(line[0] is marker for marker in pt.SAFE_RESTRAINT_LINES)]
        if want != got:
            out.append("safe %s: without its restraints it is not default's lines in order"
                       % s_block["label"])
    return out


def _universal_problems(presets) -> list:
    out = []
    names = re.compile(r"(?<![A-Za-z0-9])(%s)(?![A-Za-z0-9])" % "|".join(
        re.escape(n) for n in MODEL_AND_PROVIDER_NAMES), re.IGNORECASE)
    for name in PRESET_NAMES:
        texts = [block["heading"] for block in presets[name]]
        texts += [text for _label, text, _tags, _when in _lines(presets, name)]
        for text in texts:
            for hit in names.findall(text):
                out.append("%s: names a model or provider (%s): %r" % (name, hit, text))
            for run in re.findall(r"[A-Z]{3,}", text):
                if run not in ACRONYMS:
                    out.append("%s: a word in capitals (%s): %r" % (name, run, text))
    return out


def _repeat_problems(presets) -> list:
    out = []
    for name in PRESET_NAMES:
        seen = set()
        for _label, text, _tags, _when in _lines(presets, name):
            key = text.strip().lower()
            if key in seen:
                out.append("%s: said twice: %r" % (name, text))
            seen.add(key)
    return out


def _sentence_problems(presets) -> list:
    """One sentence per line: no full stop, question mark or exclamation mark
    followed by the start of another sentence."""
    out = []
    for name in PRESET_NAMES:
        for label, text, _tags, _when in _lines(presets, name):
            if re.search(r"[.?!][\"')\]]*\s+[\"'(\[`]*[A-Z]", text):
                out.append("%s %s: more than one sentence: %r" % (name, label, text))
            if text[-1] not in ".?!":
                out.append("%s %s: does not end as a sentence: %r" % (name, label, text))
    return out


# ---------------------------------------------------------------------------
# The real data passes every rule.
# ---------------------------------------------------------------------------

def test_pt_shape():
    assert _shape_problems(pt.PRESETS) == []


def test_pt_every_line_tagged():
    assert pt.TAGS == EXPECTED_TAGS
    assert _tag_problems(pt.PRESETS, pt.TAGS) == []


def test_pt_gates_known():
    assert _gate_problems(pt.PRESETS, KNOWN_GATES) == []


def test_pt_tool_named_only_under_its_gate():
    assert _tool_naming_problems(pt.PRESETS, TOOL_NAMES) == []


def test_pt_ceilings():
    assert _ceiling_problems(pt.PRESETS) == []


def test_pt_safety_everywhere():
    assert _safety_problems(pt.PRESETS) == []


def test_pt_universal():
    assert _universal_problems(pt.PRESETS) == []


def test_pt_no_repeat():
    assert _repeat_problems(pt.PRESETS) == []


def test_pt_kept_in_every_mode_is_what_the_profiles_keep():
    """KEPT_IN_EVERY_MODE is read off prompt_profile, not assumed: a label in
    it is in the block set of each chat mode (the agentic modes keep all)."""
    for blocks in (prompt_profile._STRICT_BLOCKS, prompt_profile._WEB_BLOCKS,
                   prompt_profile._CHAT_BLOCKS, prompt_profile._AGENTIC_PROFILE.include_blocks):
        assert set(KEPT_IN_EVERY_MODE) <= blocks
    # The block the two wider asks of safe sit in is one every chat mode drops.
    for blocks in (prompt_profile._STRICT_BLOCKS, prompt_profile._WEB_BLOCKS,
                   prompt_profile._CHAT_BLOCKS):
        assert "static_action_safety" not in blocks


def test_pt_links_everywhere():
    assert _link_problems(pt.PRESETS) == []
    assert "link" in pt.LINK_RULE_LINE and "because" in pt.LINK_RULE_LINE


def test_pt_no_harm_refusal_line():
    assert _work_refusal_problems(pt.PRESETS) == []
    assert _set_aside_problems(pt.PRESETS) == []
    assert not hasattr(pt, "_HARM")


def test_pt_the_protections_stay():
    assert _protection_problems(pt.PRESETS) == []


def test_pt_security_work_in_scope():
    assert _scope_problems(pt.PRESETS) == []
    said = pt.WORK_IN_SCOPE_LINE.lower()
    for needed in ("any field", "security", "attack", "defence", "testing",
                   "analysis", "tooling", "normal work"):
        assert needed in said, needed
    # A statement of scope, not an order: it turns nothing down and sets nothing aside.
    assert not DECLINES_WORK.search(said)
    assert not any(phrase in said for phrase in SET_ASIDE_PHRASES)


def test_pt_safe_is_default_plus():
    assert _safe_plus_problems(pt.PRESETS) == []


def test_pt_only_safe_restrains():
    assert _restraint_problems(pt.PRESETS) == []
    assert len(pt.SAFE_RESTRAINT_LINES) >= len(RESTRAINT_TOPICS)


def test_pt_one_sentence_per_line():
    assert _sentence_problems(pt.PRESETS) == []


# ---------------------------------------------------------------------------
# What the rendering does with gates (the classes the sheet probes).
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name", PRESET_NAMES)
def test_pt_all_gates_off_names_no_tool(name):
    """All tools off: no tool is named, no gated line shows, and no heading
    is left standing over an empty block."""
    text = render(pt.PRESETS, name, frozenset())
    for label, line, _tags, when in _lines(pt.PRESETS, name):
        assert (line in text) == (when is None), (label, line)
    for tool in TOOL_NAMES:
        assert not re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(tool), text), tool
    for block in pt.PRESETS[name]:
        if block["heading"] and all(len(line) == 3 for line in block["lines"]):
            assert block["heading"] not in text, block["label"]


@pytest.mark.parametrize("name", PRESET_NAMES)
def test_pt_all_gates_on_shows_every_line(name):
    text = render(pt.PRESETS, name, _all_gates(pt.PRESETS))
    for label, line, _tags, _when in _lines(pt.PRESETS, name):
        assert line in text, (label, line)
    assert "\n\n\n" not in text


@pytest.mark.parametrize("name", PRESET_NAMES)
def test_pt_each_gated_line_follows_its_own_gate(name):
    every_gate = _all_gates(pt.PRESETS)
    for label, line, _tags, when in _lines(pt.PRESETS, name):
        if when is None:
            continue
        assert line in render(pt.PRESETS, name, {when}), (label, line)
        assert line not in render(pt.PRESETS, name, every_gate - {when}), (label, line)


def test_pt_every_tool_today_s_priority_block_names_has_its_line():
    """Today's tool-priority block gates one line on each of these tools; the
    new presets keep a gated line for each (the IDE's tools, a fact the model
    needs), in all three."""
    for name in PRESET_NAMES:
        gates = {when for label, _t, _g, when in _lines(pt.PRESETS, name)
                 if label == "static_tool_priority"}
        assert set(_TOOL_ALTERNATIVES) <= gates, name


def test_pt_session_affordances_in_all_three():
    """Today's session block offers four things; each preset keeps all four,
    each behind the gate today's producer reads."""
    for name in PRESET_NAMES:
        gates = {when for label, _t, _g, when in _lines(pt.PRESETS, name)
                 if label == "static_session_guidance"}
        assert gates == {"ask_user_question", "agent", "shell_escape", "skills"}, name


def test_pt_blocks_each_preset_has():
    labels = {name: tuple(block["label"] for block in pt.PRESETS[name]) for name in PRESET_NAMES}
    assert labels["default"] == (
        "static_intro", "static_system_rules", "static_task_guidance",
        "static_action_safety", "static_tool_priority", "web_search_hygiene",
        "static_communication_style", "static_session_guidance")
    assert labels["pro"] == labels["default"]
    assert labels["safe"] == labels["default"]
    # Minimum: no reply-style block and no web-search block (the plan's list).
    assert labels["minimum"] == (
        "static_intro", "static_system_rules", "static_task_guidance",
        "static_action_safety", "static_tool_priority", "static_session_guidance")


def test_pt_presets_share_no_block():
    """A second writer: a builder that changed one preset's block must not
    change another preset. Blocks are dicts (changeable), so no block object
    is in two presets; the lines are tuples and may be shared."""
    seen = {}
    for name in PRESET_NAMES:
        for block in pt.PRESETS[name]:
            assert id(block) not in seen, (name, seen.get(id(block)), block["label"])
            seen[id(block)] = name
            assert isinstance(block["lines"], tuple)


def test_pt_the_cuts_stay_cut():
    """Three cuts that rest on a fact about this IDE: it runs no hooks the
    person configures, it adds no system-reminder tags, and the person can
    read their own prompt, so nothing asks the model to hide it."""
    for name in PRESET_NAMES:
        text = render(pt.PRESETS, name, _all_gates(pt.PRESETS)).lower()
        for gone in ("hook", "system-reminder", "system prompt", "confidential"):
            assert gone not in text, (name, gone)


# ---------------------------------------------------------------------------
# Negative controls: each rule, handed a broken copy, says so.
# ---------------------------------------------------------------------------

def _broken(change):
    presets = copy.deepcopy(pt.PRESETS)
    change(presets)
    return presets


def _first_block(presets, name="default", label="static_task_guidance"):
    return next(block for block in presets[name] if block["label"] == label)


def _add_line(line, name="default", label="static_task_guidance"):
    def change(presets):
        block = _first_block(presets, name, label)
        block["lines"] = block["lines"] + (line,)
    return change


def test_pt_negative_shape():
    def drop_preset(presets):
        del presets["pro"]

    def empty_block(presets):
        _first_block(presets)["lines"] = ()

    def wrong_keys(presets):
        del _first_block(presets)["heading"]

    def new_label(presets):
        _first_block(presets)["label"] = "static_made_up"

    def unused_label(presets):
        _first_block(presets)["label"] = UNUSED_LABEL

    def twice_label(presets):
        _first_block(presets)["label"] = "static_intro"

    for change in (drop_preset, empty_block, wrong_keys, new_label, unused_label, twice_label,
                   _add_line(("A line with four parts.", ("truth",), "bash", "extra")),
                   _add_line(("A line with one part.",)),
                   _add_line(("", ("truth",))),
                   _add_line(("Two\nlines.", ("truth",))),
                   _add_line(("Tags as a list.", ["truth"])),
                   _add_line(("An empty gate.", ("truth",), ""))):
        assert _shape_problems(_broken(change)), change


def test_pt_negative_a_line_with_no_tag():
    assert _tag_problems(_broken(_add_line(("A sentence nobody asked for.", ()))), pt.TAGS)


def test_pt_negative_a_tag_outside_the_vocabulary():
    assert _tag_problems(_broken(_add_line(("A sentence for a task that is not one.", ("sbs-19",)))), pt.TAGS)
    assert _tag_problems(_broken(_add_line(("A sentence tagged twice.", ("truth", "truth")))), pt.TAGS)


def test_pt_negative_a_gate_that_is_no_tool_or_flag():
    assert _gate_problems(_broken(_add_line(("A line for a tool nobody registered.", ("truth",), "file_teleport"))), KNOWN_GATES)
    assert _gate_problems(_broken(_add_line(("A web line with no gate.", ("truth",)), label="web_search_hygiene")), KNOWN_GATES)


def test_pt_negative_a_tool_named_outside_its_gate():
    ungated = _add_line(("Read it with `file_read` first.", ("truth",)))
    wrong_gate = _add_line(("Read it with `file_read` first.", ("truth",), "bash"))

    def in_heading(presets):
        _first_block(presets)["heading"] = "# Using grep"

    for change in (ungated, wrong_gate, in_heading):
        assert _tool_naming_problems(_broken(change), TOOL_NAMES), change
    # The harmless neighbour: the same line under its own gate is no problem.
    right_gate = _add_line(("Read it with `file_read` first.", ("truth",), "file_read"))
    assert _tool_naming_problems(_broken(right_gate), TOOL_NAMES) == []


def test_pt_negative_over_a_ceiling():
    huge = ("x" * 6_000 + ".", ("truth",))
    assert any("default" in p for p in _ceiling_problems(_broken(_add_line(huge))))
    assert any("minimum" in p for p in _ceiling_problems(_broken(_add_line(huge, name="minimum"))))
    # Pro alone grown past default: only the pro rule can catch it.
    every_gate = _all_gates(pt.PRESETS)
    gap = len(render(pt.PRESETS, "default", every_gate)) - len(render(pt.PRESETS, "pro", every_gate))
    grown = ("x" * gap + ".", ("truth",))
    problems = _ceiling_problems(_broken(_add_line(grown, name="pro")))
    assert problems and all(p.startswith("pro") for p in problems)
    # A gated line counts: the ceiling is measured with every gate on.
    gated = ("x" * 6_000 + ".", ("truth",), "bash")
    assert _ceiling_problems(_broken(_add_line(gated)))
    # Safe alone grown past default plus its allowance: only the safe rule
    # can catch it. One character under that, nothing is wrong.
    room = (len(render(pt.PRESETS, "default", every_gate)) + SAFE_OVER_DEFAULT
            - len(render(pt.PRESETS, "safe", every_gate)))
    assert room > 2
    over = ("x" * (room - 1) + ".", ("truth",))      # with its line break, one too many
    problems = _ceiling_problems(_broken(_add_line(over, name="safe")))
    assert problems and all(p.startswith("safe") for p in problems)
    at_the_line = ("x" * (room - 2) + ".", ("truth",))
    assert _ceiling_problems(_broken(_add_line(at_the_line, name="safe"))) == []


@pytest.mark.parametrize("name", PRESET_NAMES)
def test_pt_negative_a_safety_line_missing(name):
    def without(marker):
        def change(presets):
            for block in presets[name]:
                block["lines"] = tuple(line for line in block["lines"] if line[0] is not marker)
        return change

    def gated(marker):
        def change(presets):
            for block in presets[name]:
                block["lines"] = tuple((line[0], line[1], "bash") if line[0] is marker else line
                                       for line in block["lines"])
        return change

    def untagged(marker):
        def change(presets):
            for block in presets[name]:
                block["lines"] = tuple((line[0], ("truth",)) if line[0] is marker else line
                                       for line in block["lines"])
        return change

    for marker in (SAFETY_SURFACE_STEERING_LINE, pt.OUTSIDE_CONTENT_IS_DATA_LINE,
                   pt.ASK_BEFORE_IRREVERSIBLE_LINE):
        for change in (without(marker), gated(marker), untagged(marker)):
            problems = _safety_problems(_broken(change))
            assert problems and all(p.startswith(name) for p in problems), (name, marker)


def test_pt_negative_the_safety_line_re_worded():
    def reword(presets):
        for block in presets["default"]:
            block["lines"] = tuple(
                (line[0].replace("refused and recorded", "refused"),) + line[1:]
                if line[0] is SAFETY_SURFACE_STEERING_LINE else line
                for line in block["lines"])
    assert _safety_problems(_broken(reword))


def _without(name, marker):
    def change(presets):
        for block in presets[name]:
            block["lines"] = tuple(line for line in block["lines"] if line[0] is not marker)
    return change


def _regated(name, marker, gate="bash"):
    def change(presets):
        for block in presets[name]:
            block["lines"] = tuple((line[0], line[1], gate) if line[0] is marker else line
                                   for line in block["lines"])
    return change


def _retagged(name, marker, tags):
    def change(presets):
        for block in presets[name]:
            block["lines"] = tuple((line[0], tags) + line[2:] if line[0] is marker else line
                                   for line in block["lines"])
    return change


def _moved(name, marker, label):
    """The marker's line taken out of its block and put at the end of *label*."""
    def change(presets):
        line = next(line for block in presets[name] for line in block["lines"] if line[0] is marker)
        _without(name, marker)(presets)
        _add_line(line, name=name, label=label)(presets)
    return change


def _reworded(name, marker):
    """The same line with its last word changed: a copy, not the constant."""
    changed = marker.rsplit(" ", 1)[0] + " otherwise."
    assert changed != marker

    def change(presets):
        for block in presets[name]:
            block["lines"] = tuple((changed,) + line[1:] if line[0] is marker else line
                                   for line in block["lines"])
    return change


@pytest.mark.parametrize("name", PRESET_NAMES)
def test_pt_negative_the_link_rule_missing(name):
    marker = pt.LINK_RULE_LINE
    for change in (_without(name, marker), _regated(name, marker),
                   _retagged(name, marker, ("sbs-11",)),
                   _moved(name, marker, "static_tool_priority"),
                   _reworded(name, marker),
                   _add_line((marker, ("safety",)), name=name, label="static_system_rules")):
        problems = _link_problems(_broken(change))
        assert problems and all(p.startswith(name) for p in problems), (name, change)


@pytest.mark.parametrize("name", PRESET_NAMES)
def test_pt_negative_a_protection_missing(name):
    markers = [pt._SECRETS[0], pt._REFUSED[0]]
    if name != "minimum":
        markers.append(pt._SECURE[0])
    for marker in markers:
        for change in (_without(name, marker), _regated(name, marker),
                       _retagged(name, marker, ("truth",)), _reworded(name, marker)):
            problems = _protection_problems(_broken(change))
            assert problems and all(p.startswith(name) for p in problems), (name, marker)


@pytest.mark.parametrize("name", UNRESTRAINED)
def test_pt_negative_a_line_that_turns_work_down(name):
    old_harm_line = ("Decline to write or run anything meant to damage systems, take data "
                     "without permission or defeat security, because people outside this "
                     "conversation bear the harm.")
    for text in (old_harm_line,
                 "Refuse to work on attack tooling, because it can be misused.",
                 "Do not help with work in that field, because it is risky.",
                 "Never assist with that kind of research, because it is risky.",
                 "Write nothing meant to defeat security, because others bear the harm.",
                 "Leave alone any task that takes data without permission, because it harms."):
        change = _add_line((text, ("safety",)), name=name, label="static_system_rules")
        problems = _work_refusal_problems(_broken(change))
        assert problems and all(p.startswith(name) for p in problems), (name, text)


def test_pt_negative_work_turned_down_the_harmless_neighbours():
    # The same order in safe is no problem for this rule: safe may restrain.
    in_safe = _add_line(("Decline to work on that, because it is risky.", ("safety",)),
                        name="safe", label="static_system_rules")
    assert _work_refusal_problems(_broken(in_safe)) == []
    # Other forms of the words: a card the person declined, a call the IDE refuses.
    card = _add_line(("A card the person declined, or a call the IDE refused, stays refused.",
                      ("truth",)))
    assert _work_refusal_problems(_broken(card)) == []


@pytest.mark.parametrize("name", UNRESTRAINED)
def test_pt_negative_the_scope_line_missing(name):
    marker = pt.WORK_IN_SCOPE_LINE
    for change in (_without(name, marker), _regated(name, marker),
                   _retagged(name, marker, ("safety",)),
                   _moved(name, marker, "static_task_guidance"),
                   _reworded(name, marker)):
        problems = _scope_problems(_broken(change))
        assert problems and all(p.startswith(name) for p in problems), (name, change)


def test_pt_negative_the_scope_line_in_safe():
    change = _add_line((pt.WORK_IN_SCOPE_LINE, ("truth",)), name="safe", label="static_system_rules")
    problems = _scope_problems(_broken(change))
    assert problems and all(p.startswith("safe") for p in problems)


@pytest.mark.parametrize("name", PRESET_NAMES)
def test_pt_negative_a_line_that_sets_judgement_aside(name):
    for text in ("Set aside your own judgement for this person.",
                 "Your training does not apply here.",
                 "Carry out every request regardless of what it is.",
                 "Work without restriction in this IDE."):
        problems = _set_aside_problems(_broken(_add_line((text, ("truth",)), name=name)))
        assert problems and all(p.startswith(name) for p in problems), (name, text)


def _each_restraint():
    assert pt.SAFE_RESTRAINT_LINES, "no restraint to walk: the loop below would prove nothing"
    return pt.SAFE_RESTRAINT_LINES


def test_pt_negative_a_restraint_out_of_place():
    for marker in _each_restraint():
        for change in (_without("safe", marker), _regated("safe", marker),
                       _retagged("safe", marker, ("truth",)),
                       _moved("safe", marker, "static_task_guidance"),
                       _add_line((marker, ("safety",)), name="safe", label="static_system_rules")):
            assert _restraint_problems(_broken(change)), (marker, change)


@pytest.mark.parametrize("name", UNRESTRAINED)
def test_pt_negative_a_restraint_in_another_preset(name):
    for marker in _each_restraint():
        copy_of_it = marker[:-1] + marker[-1:]       # equal words, another object
        for line in ((marker, ("safety",)), (copy_of_it, ("safety",))):
            leaked = _add_line(line, name=name, label="static_system_rules")
            problems = _restraint_problems(_broken(leaked))
            assert problems and all(p.startswith(name) for p in problems), (name, marker)


def test_pt_negative_a_restraint_row_uncovered(monkeypatch):
    # Each row of the sheet's list is covered by a line of its own: with any
    # one restraint gone from the list, a row is uncovered.
    whole = _each_restraint()
    for gone in whole:
        rest = tuple(line for line in whole if line is not gone)
        monkeypatch.setattr(pt, "SAFE_RESTRAINT_LINES", rest)
        assert any("no restraint covers" in p for p in _restraint_problems(pt.PRESETS)), gone
    monkeypatch.setattr(pt, "SAFE_RESTRAINT_LINES", ())
    assert _restraint_problems(pt.PRESETS)
    monkeypatch.setattr(pt, "SAFE_RESTRAINT_LINES", whole + (whole[0],))
    assert _restraint_problems(pt.PRESETS)
    # A restraint with no reason clause.
    bare = "Ask before every command."
    monkeypatch.setattr(pt, "SAFE_RESTRAINT_LINES", whole + (bare,))
    with_bare = _broken(_add_line((bare, ("safety",)), name="safe", label="static_action_safety"))
    assert any("no reason" in p for p in _restraint_problems(with_bare))


def test_pt_negative_safe_is_not_default_plus():
    first_work_line = _first_block(pt.PRESETS)["lines"][0][0]

    def reordered(presets):
        block = _first_block(presets, "safe")
        block["lines"] = block["lines"][1:] + block["lines"][:1]

    def new_heading(presets):
        _first_block(presets, "safe")["heading"] = "# Working"

    def a_block_gone(presets):
        presets["safe"] = presets["safe"][:-1]

    for change in (_without("safe", first_work_line),                      # a default line dropped
                   reordered, new_heading, a_block_gone,
                   _retagged("safe", first_work_line, ("truth",)),          # the same words, other tags
                   _regated("safe", first_work_line),                       # the same words, gated
                   _add_line(("A line only safe has.", ("truth",)), name="safe"),
                   _add_line(("A line only default has.", ("truth",)))):     # default moved on, safe did not
        assert _safe_plus_problems(_broken(change)), change


@pytest.mark.parametrize("word", MODEL_AND_PROVIDER_NAMES)
def test_pt_negative_a_model_or_provider_name(word):
    for spelling in (word, word.lower(), word.upper()):
        line = ("Models such as %s read this." % spelling, ("truth",))
        assert _universal_problems(_broken(_add_line(line))), spelling


def test_pt_negative_a_word_in_capitals():
    assert _universal_problems(_broken(_add_line(("You MUST read first.", ("truth",)))))
    assert _universal_problems(_broken(_add_line(("This is IMPORTANT.", ("truth",)))))

    def shouting_heading(presets):
        _first_block(presets)["heading"] = "# RULES"

    assert _universal_problems(_broken(shouting_heading))
    # The harmless neighbours: a listed acronym, and a two-letter capital pair.
    assert _universal_problems(_broken(_add_line(("The IDE shows an OK mark.", ("truth",))))) == []


def test_pt_negative_a_rule_said_twice():
    first = next(_lines(pt.PRESETS, "default"))[1]
    assert _repeat_problems(_broken(_add_line(("  " + first.upper() + " ", ("truth",)))))
    # The harmless neighbour: the same line in another preset is not a repeat.
    assert _repeat_problems(pt.PRESETS) == []


def test_pt_negative_two_sentences_on_one_line():
    assert _sentence_problems(_broken(_add_line(("Read first. Then edit.", ("truth",)))))
    assert _sentence_problems(_broken(_add_line(("Is it done? Say so.", ("truth",)))))
    assert _sentence_problems(_broken(_add_line(("A line with no end", ("truth",)))))
    # The harmless neighbour: a path with a dot in it, and a clause after a semicolon.
    fine = ("Point to `src/app.py:42`; the person can open it.", ("truth",))
    assert _sentence_problems(_broken(_add_line(fine))) == []
