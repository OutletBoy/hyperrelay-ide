"""aimakeup part e1-build: the five presets wired into the system prompt.

Plan: docs/PLANS/ide-chat-experience/2026-11-27-aimakeup-build-your-ai-from-five-layers.md
("Inputs and their classes (part e1)" and "Part e1-build, re-read against master
439f30169"; every test below is named for its row).

``classic`` is today's static blocks, byte for byte: its golden digests were
captured from the code at 197f40bf3, before this job touched the assembler,
and every other test here is about the four presets whose words live in
``server/engine_rebuild/prompt_presets_text.py``.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from server.engine_rebuild.assembler import PromptCompilationConfig, assemble

# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

_CLOCK = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)

# Paths that never exist: nothing on this machine reaches the golden.
_NO_PROJECT = "Z:/pe_no_such_project"
_NO_RELAY = "Z:/pe_no_such_relay"
_NO_HOME = "Z:/pe_no_such_home"

# The ten modes the plan lists (the last is no mode at all: today's fallback).
MODES = ("strict_chat", "web_chat", "chat", "plan", "code", "semi_auto", "auto",
         "heartbeat", "bypass", "no_such_mode")
CHAT_MODES = ("strict_chat", "web_chat", "chat")
AGENTIC_MODES = tuple(m for m in MODES if m not in CHAT_MODES)

# Every tool a preset line is gated on, plus one no line names.
ALL_TOOLS = ("file_read", "grep", "glob", "file_edit", "file_write", "file_delete",
             "bash", "web_search", "ask_user_question", "agent", "todo_write",
             "enter_plan_mode", "exit_plan_mode")  # toolsfirst S5: plan mode lines gate on these

_FIXED_SKILLS = "Skills fixture: one fixed catalogue, so the golden holds in any folder."


def _cfg(mode="code", *, tools=ALL_TOOLS, flags=True, web_capable=False,
         provider="anthropic", model="claude-opus-5", **extra) -> PromptCompilationConfig:
    return PromptCompilationConfig(
        agent_name="pe",
        agent_id="pe-01",
        provider=provider,
        model=model,
        project_root=_NO_PROJECT,
        relay_dir=_NO_RELAY,
        enabled_tools=tuple(tools),
        session_context={"is_interactive": True,
                         "skills_available": flags,
                         "shell_escape_enabled": flags,
                         "user_home_override": _NO_HOME,
                         "managed_etc_override": _NO_HOME},
        interaction_mode=mode,
        web_search_capable=web_capable,
        request_clock=_CLOCK,
        **extra,
    )


def _payload(config):
    with patch("server.engine_rebuild.assembler.gather_environment", return_value=None), \
            patch("server.engine_rebuild.dynamic_registry._build_skills",
                  lambda _ctx: _FIXED_SKILLS):
        return assemble(config)


def _names(payload) -> list[str]:
    return [fp.section_name for fp in payload.diagnostics.section_fingerprints]


def _digest(payload) -> str:
    """One hash over everything a cache or a side-by-side run can see."""
    body = json.dumps({
        "segments": payload.segments,
        "fingerprints": [[fp.section_name, fp.display_label, fp.token_estimate]
                         for fp in payload.diagnostics.section_fingerprints],
        "breakpoints": list(payload.cache_breakpoints),
        "content_hash": payload.diagnostics.content_hash,
    }, sort_keys=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _variant_cfg(mode, variant, **extra):
    """``on``: every tool, both session flags, a natively searching model.
    ``off``: no tool, no flag, no native search."""
    if variant == "on":
        return _cfg(mode, tools=ALL_TOOLS, flags=True, web_capable=True, **extra)
    return _cfg(mode, tools=(), flags=False, web_capable=False, **extra)


# ---------------------------------------------------------------------------
# classic: today's prompt, byte for byte (written and run FIRST, at 197f40bf3)
# ---------------------------------------------------------------------------

# Captured with _variant_cfg from the code at 197f40bf3, before this job:
# `py tests/test_prompt_presets_e1.py` prints the table.
# toolsfirst S1 re-capture: the date left the system prompt, so every
# digest moved. verification/toolsfirst_s1_golden_rebase.py proves the old
# goldens reproduce exactly with the old date words put back -- nothing
# else in the prompt moved.
_GOLDEN: dict[str, str] = {
    "strict_chat/on": "a25354f619f80459f50399418119b87c058994df1af0970bdabf8a96031044c1",
    "strict_chat/off": "cd4bdacebbbae9d624180cd8c9c9d3824ff7cc518ecee2f9f49fc57f12677cf9",
    "web_chat/on": "20ac63857f427df95c189f606feae25b4a5ca18d660d742f8577d88e39967097",
    "web_chat/off": "891abe576fee79f9393672aadd4c81e54682d7fbee0119874774f1b9a0f5d05a",
    "chat/on": "26757ccab48c891539b2cfc7450babd0f925795df86df47b7ea31e0e05d04a62",
    "chat/off": "34b48b4ff922f5a518451ba79fc215316c13cf3e85db0360555485620c4cf3bf",
    "plan/on": "0c8b1e2496c5a4de2042b9eb85712e1abaeeb7875ca36fd17d1a463ff902bf5b",
    "plan/off": "f1265701122bdbf77539a6ab8a96e312c8fa86577014e2284c4f23bc2b2d9609",
    "code/on": "0c8b1e2496c5a4de2042b9eb85712e1abaeeb7875ca36fd17d1a463ff902bf5b",
    "code/off": "f1265701122bdbf77539a6ab8a96e312c8fa86577014e2284c4f23bc2b2d9609",
    "semi_auto/on": "0c8b1e2496c5a4de2042b9eb85712e1abaeeb7875ca36fd17d1a463ff902bf5b",
    "semi_auto/off": "f1265701122bdbf77539a6ab8a96e312c8fa86577014e2284c4f23bc2b2d9609",
    "auto/on": "0c8b1e2496c5a4de2042b9eb85712e1abaeeb7875ca36fd17d1a463ff902bf5b",
    "auto/off": "f1265701122bdbf77539a6ab8a96e312c8fa86577014e2284c4f23bc2b2d9609",
    "heartbeat/on": "0c8b1e2496c5a4de2042b9eb85712e1abaeeb7875ca36fd17d1a463ff902bf5b",
    "heartbeat/off": "f1265701122bdbf77539a6ab8a96e312c8fa86577014e2284c4f23bc2b2d9609",
    "bypass/on": "0c8b1e2496c5a4de2042b9eb85712e1abaeeb7875ca36fd17d1a463ff902bf5b",
    "bypass/off": "f1265701122bdbf77539a6ab8a96e312c8fa86577014e2284c4f23bc2b2d9609",
    "no_such_mode/on": "0c8b1e2496c5a4de2042b9eb85712e1abaeeb7875ca36fd17d1a463ff902bf5b",
    "no_such_mode/off": "f1265701122bdbf77539a6ab8a96e312c8fa86577014e2284c4f23bc2b2d9609",
}


@pytest.mark.parametrize("variant", ("on", "off"))
@pytest.mark.parametrize("mode", MODES)
def test_pe_classic_byte_identical(mode, variant):
    assert _digest(_payload(_variant_cfg(mode, variant))) == _GOLDEN[f"{mode}/{variant}"]
    # Picking classic by name, and every reading that falls back to the
    # default pick, is the same prompt (DEFAULT_PRESET is classic until e-flip).
    for raw in ({"preset": "classic"}, {"preset": ""}, {"preset": "no_such"}, {}):
        made = parse_makeup({"prompt": raw})
        got = _digest(_payload(_variant_cfg(mode, variant, makeup=made)))
        assert got == _GOLDEN[f"{mode}/{variant}"], raw


# ---------------------------------------------------------------------------
# Everything below reads the new module and the words.
# ---------------------------------------------------------------------------

import importlib.util  # noqa: E402
from pathlib import Path  # noqa: E402

from server.engine_rebuild import assembler as assembler_mod  # noqa: E402
from server.engine_rebuild import prompt_presets as pp  # noqa: E402
from server.engine_rebuild import prompt_presets_text as pt  # noqa: E402
from server.engine_rebuild.makeup.model import (  # noqa: E402
    PROMPT_PRESET_NAMES,
    Makeup,
    PromptLayer,
    makeup_to_dict,
    parse_makeup,
)
from server.engine_rebuild.makeup.sections import REPLACE_KEEP, REPLACED_PROMPT_SECTION  # noqa: E402
from server.engine_rebuild.persona_copy import (  # noqa: E402
    CHAT_READ_AFFORDANCE_NOTE,
    CONVERSATIONAL_INTRO,
    CONVERSATIONAL_INTRO_WEB_SEARCH,
)
from server.engine_rebuild.presentation import StylePreset  # noqa: E402
from server.engine_rebuild.prompt_profile import _ALL_STATIC_LABELS, resolve_profile  # noqa: E402
from server.engine_rebuild.static_blocks import SAFETY_SURFACE_STEERING_LINE  # noqa: E402

NEW = ("default", "safe", "pro", "minimum")
FIVE = ("classic",) + NEW
SAFETY_MARKERS = (SAFETY_SURFACE_STEERING_LINE, pt.OUTSIDE_CONTENT_IS_DATA_LINE,
                  pt.LINK_RULE_LINE, pt.ASK_BEFORE_IRREVERSIBLE_LINE)
GATED_TOOLS = sorted({line[2] for name in NEW for block in pt.PRESETS[name]
                      for line in block["lines"]
                      if len(line) == 3 and line[2] not in pp.SESSION_FLAGS})


def _load_text_test():
    """The text test's own ``render`` (the contract the sizes were measured
    with), loaded by path so no other ``tests`` package can shadow it."""
    path = Path(__file__).with_name("test_prompt_presets_text_e1.py")
    spec = importlib.util.spec_from_file_location("_pe_text_contract", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_TEXT_TEST = _load_text_test()


def _pick(name, mode="ours", text="", off=False) -> Makeup:
    return Makeup(prompt=PromptLayer(mode=mode, text=text, preset=name, off=off))


def _preset_cfg(name, mode="code", **kw):
    return _cfg(mode, makeup=_pick(name), **kw)


def _static(payload) -> list[tuple[str, str]]:
    return [(n, s) for n, s in zip(_names(payload), payload.segments) if n in _ALL_STATIC_LABELS]


def _static_text(payload) -> str:
    return "\n\n".join(s for _n, s in _static(payload))


def _all_lines(name) -> set[str]:
    return {line[0] for block in pt.PRESETS[name] for line in block["lines"]}


def _headings(name) -> set[str]:
    return {block["heading"] for block in pt.PRESETS[name] if block["heading"]}


# -- the table (ADR-072: every list treated as complete has its enforcer) ------

def test_pe_table_is_complete_and_classic_is_today():
    assert tuple(pp.PROMPT_PRESETS) == FIVE
    assert tuple(PROMPT_PRESET_NAMES) == FIVE, "the make-up's names and the table drifted"
    assert pp.DEFAULT_PRESET == "classic"
    assert pp.DEFAULT_PRESET in PROMPT_PRESET_NAMES
    # classic IS the assembler's list, never a copy that can drift.
    assert pp.PROMPT_PRESETS["classic"] is assembler_mod._STATIC_PRODUCERS
    assert set(pp.PROMPT_PRESETS) - {"classic"} == set(pt.PRESETS), "derived from the words"
    for name, producers in pp.PROMPT_PRESETS.items():
        labels = [label for label, _p in producers]
        assert set(labels) <= _ALL_STATIC_LABELS, name
        assert len(labels) == len(set(labels)), name
        if name != "classic":
            assert labels == [b["label"] for b in pt.PRESETS[name]], name
    # Every session flag a line is gated on is one the builder can read.
    flags = {line[2] for name in NEW for block in pt.PRESETS[name]
             for line in block["lines"] if len(line) == 3} - set(GATED_TOOLS)
    assert flags <= set(pp.SESSION_FLAGS), flags


# -- prompt.preset ------------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ({}, "classic"),
    ({"preset": ""}, "classic"),
    ({"preset": "classic"}, "classic"),
    ({"preset": "default"}, "default"),
    ({"preset": "safe"}, "safe"),
    ({"preset": "pro"}, "pro"),
    ({"preset": "minimum"}, "minimum"),
    ({"preset": "no_such_preset"}, "classic"),
    ({"preset": "turbo"}, "classic"),          # a sixth name from a later build
    ({"preset": "Default"}, "classic"),        # no case folding
    ({"preset": " pro"}, "classic"),           # no trimming
    ({"preset": "x" * 10_000}, "classic"),
    ({"preset": 7}, "classic"),
    ({"preset": None}, "classic"),
    ({"preset": ["default"]}, "classic"),
    ({"preset": {"name": "pro"}}, "classic"),
    ({"preset": True}, "classic"),
])
def test_pe_preset_parse(raw, expected, caplog):
    caplog.set_level("INFO", logger="server.engine_rebuild.makeup.model")
    made = parse_makeup({"prompt": raw})
    assert pp.resolve_preset(made.prompt.preset) == expected
    if expected != "classic" or raw.get("preset") == "classic":
        assert made.prompt.preset == raw["preset"], "a real pick is stored as itself"
    else:
        assert made.prompt.preset == "", "no pick is stored as no pick, never as today's default"
    notes = [r for r in caplog.records if "preset" in r.getMessage()]
    unknown = "preset" in raw and raw["preset"] not in (None, "") and expected == "classic" \
        and raw["preset"] != "classic"
    assert len(notes) == (1 if unknown else 0), [r.getMessage() for r in notes]
    for record in notes:
        assert record.levelname == "INFO"
        assert len(record.getMessage()) < 300, "a huge value is not logged whole"


@pytest.mark.parametrize("value", [None, "", "Default", 7, ["pro"], "x" * 10_000, object()])
def test_pe_resolve_preset_never_raises(value):
    assert pp.resolve_preset(value) == pp.DEFAULT_PRESET


def test_pe_old_record_unchanged():
    old = {"prompt": {"mode": "add", "text": "Be brief.", "source_name": "mine.md"},
           "soul": {"on": False}, "dreams": {"on": False},
           "personality": {"on": False, "id": ""}, "role": {"on": True}}
    made = parse_makeup(old)
    assert made.prompt == PromptLayer(mode="add", text="Be brief.", source_name="mine.md")
    assert made.prompt.preset == "" and made.prompt.off is False
    assert parse_makeup({}) == Makeup()
    assert parse_makeup(None) == Makeup()
    # An old record builds today's prompt byte for byte.
    plain = {"prompt": {"mode": "ours", "text": "", "source_name": ""}}
    assert _digest(_payload(_variant_cfg("code", "on", makeup=parse_makeup(plain)))) \
        == _GOLDEN["code/on"]


@pytest.mark.parametrize("preset", FIVE + ("",))
@pytest.mark.parametrize("off", (True, False))
def test_pe_serialised_like_mode(preset, off):
    made = parse_makeup({"prompt": {"mode": "replace", "text": "", "preset": preset, "off": off}})
    back = makeup_to_dict(made)
    assert back["prompt"]["preset"] == preset
    assert back["prompt"]["off"] is off
    assert parse_makeup(back) == made, "a save and a read give the same make-up"


# -- prompt.off ---------------------------------------------------------------------

def _section_set(payload) -> set[str]:
    return set(_names(payload))


@pytest.mark.parametrize("preset", FIVE)
def test_pe_off_empty(preset):
    off = parse_makeup({"prompt": {"mode": "replace", "text": "", "preset": preset, "off": True}})
    assert off.prompt.mode == "replace" and off.prompt.off is True
    payload = _payload(_cfg("code", makeup=off))
    names = _section_set(payload)
    assert not names & _ALL_STATIC_LABELS, "no static block"
    assert REPLACED_PROMPT_SECTION not in names, "no empty segment for an empty prompt"
    assert names <= REPLACE_KEEP | {"identity_prefix", "date_orientation"}, names
    assert all(seg.strip() for seg in payload.segments), "no empty segment"
    assert all(0 <= i < len(payload.segments) for i in payload.cache_breakpoints)
    # Whitespace only is empty too.
    blank = parse_makeup({"prompt": {"mode": "replace", "text": "  \n", "off": True}})
    assert not _section_set(_payload(_cfg("code", makeup=blank))) & _ALL_STATIC_LABELS


@pytest.mark.parametrize("off_raw", ("missing", False, "yes", 1, None, "true"))
def test_pe_off_false_or_not_a_bool_is_part_a_rule(off_raw):
    raw = {"mode": "replace", "text": ""}
    if off_raw != "missing":
        raw["off"] = off_raw
    made = parse_makeup({"prompt": raw})
    assert made.prompt.off is False
    assert made.prompt.mode == "ours", "an empty replace reads as ours (part a)"
    assert _digest(_payload(_variant_cfg("code", "on", makeup=made))) == _GOLDEN["code/on"]


def test_pe_off_ignored_without_replace():
    for mode in ("ours", "add"):
        made = parse_makeup({"prompt": {"mode": mode, "text": "", "off": True}})
        assert made.prompt.off is False, mode
        assert made.prompt.mode == mode
    # With text, replace is the person's prompt whether or not off is set.
    with_text = parse_makeup({"prompt": {"mode": "replace", "text": "Mine.", "off": True}})
    without = parse_makeup({"prompt": {"mode": "replace", "text": "Mine."}})
    assert _payload(_cfg("code", makeup=with_text)).segments \
        == _payload(_cfg("code", makeup=without)).segments


# -- the presets in the assembler ---------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("preset", FIVE)
def test_pe_preset_mode_matrix(preset, mode):
    payload = _payload(_preset_cfg(preset, mode))
    profile = resolve_profile(mode, "anthropic", False)
    labels = [n for n, _s in _static(payload)]
    assert set(labels) <= profile.include_blocks, (preset, mode)
    if mode in CHAT_MODES:
        assert "static_task_guidance" not in labels
        assert "static_action_safety" not in labels
    if mode in ("strict_chat", "web_chat"):
        assert "static_tool_priority" not in labels
    if mode == "strict_chat":
        assert "web_search_hygiene" not in labels
    # Cache order: identity, the static blocks in the preset's order, the rest.
    names = _names(payload)
    assert names[0] == "identity_prefix"
    assert names[1:1 + len(labels)] == labels
    order = [label for label, _p in pp.PROMPT_PRESETS[preset]]
    assert labels == [label for label in order if label in labels]
    # The intro: the preset's own in an agentic mode, the chat persona in a chat mode.
    intro = dict(_static(payload)).get("static_intro")
    if mode == "chat":
        assert intro == CONVERSATIONAL_INTRO + CHAT_READ_AFFORDANCE_NOTE
    elif mode in ("strict_chat", "web_chat"):
        assert intro == CONVERSATIONAL_INTRO
    elif preset != "classic":
        assert intro == pp.render_block(pt.PRESETS[preset][0], pp.gates_on(_preset_cfg(preset)))
    # An unknown mode is today's fallback: the same prompt as code.
    if mode == "no_such_mode":
        assert payload.segments == _payload(_preset_cfg(preset, "code")).segments


@pytest.mark.parametrize("preset", NEW)
def test_pe_web_chat_search_persona_under_every_preset(preset):
    intro = dict(_static(_payload(_preset_cfg(preset, "web_chat", web_capable=True))))
    assert intro["static_intro"] == CONVERSATIONAL_INTRO_WEB_SEARCH


@pytest.mark.parametrize("preset", NEW)
def test_pe_builder_matches_the_text_contract(preset):
    for tools, flags, web in ((ALL_TOOLS, True, True), ((), False, False),
                              (("file_read", "grep"), True, False)):
        cfg = _preset_cfg(preset, tools=tools, flags=flags, web_capable=web)
        gates = pp.gates_on(cfg)
        expected = _TEXT_TEST.render(pt.PRESETS, preset, gates)
        assert pp.render_preset(preset, cfg) == expected
        # ...and the assembler sends exactly those blocks, in that order.
        assert _static_text(_payload(cfg)) == expected


@pytest.mark.parametrize("preset", NEW)
def test_pe_safety_in_every_preset(preset):
    for variant in ("on", "off"):
        text = _static_text(_payload(_variant_cfg("code", variant, makeup=_pick(preset))))
        for marker in SAFETY_MARKERS:
            assert marker in text, (preset, variant, marker[:40])
    for mode in AGENTIC_MODES:
        text = _static_text(_payload(_preset_cfg(preset, mode)))
        assert all(marker in text for marker in SAFETY_MARKERS), (preset, mode)
    # The ask line leaves with static_action_safety in the chat modes, as today;
    # the other three stay (static_system_rules is in every mode).
    for mode in CHAT_MODES:
        text = _static_text(_payload(_preset_cfg(preset, mode)))
        assert pt.ASK_BEFORE_IRREVERSIBLE_LINE not in text, (preset, mode)
        for marker in SAFETY_MARKERS[:3]:
            assert marker in text, (preset, mode, marker[:40])


def test_pe_safe_in_chat_keeps_its_rules_restraints_only():
    # Noted for e-chat-text: safe's ask-each and git lines sit in
    # static_action_safety, so a chat mode drops them; decline and
    # read-outside sit in static_system_rules and stay.
    decline, read_outside, ask_each, git = pt.SAFE_RESTRAINT_LINES
    for mode in CHAT_MODES:
        text = _static_text(_payload(_preset_cfg("safe", mode)))
        assert decline in text and read_outside in text, mode
        assert ask_each not in text and git not in text, mode


def test_pe_preset_ceilings():
    on = _variant_cfg("code", "on")
    size = {name: len(pp.render_preset(name, on)) for name in NEW}
    assert size["default"] <= 9_000, size
    assert size["pro"] <= size["default"], size
    assert size["minimum"] <= 4_000, size
    assert size["safe"] <= size["default"] + 1_500, size
    # The sizes are what the assembler really sends with every gate on.
    for name in NEW:
        sent = _static_text(_payload(_variant_cfg("code", "on", makeup=_pick(name))))
        assert len(sent) == size[name], name


def test_pe_only_safe_restrains():
    on = {name: _static_text(_payload(_variant_cfg("code", "on", makeup=_pick(name))))
          for name in FIVE}
    for line in pt.SAFE_RESTRAINT_LINES:
        assert line in on["safe"]
        for name in ("classic", "default", "pro", "minimum"):
            assert line not in on[name], (name, line[:40])
    for name in ("default", "pro", "minimum"):
        assert pt.WORK_IN_SCOPE_LINE in on[name], name
    assert pt.WORK_IN_SCOPE_LINE not in on["safe"]
    assert pt.WORK_IN_SCOPE_LINE not in on["classic"]


def _web_lines():
    return [line[0] for line in pt._WEB_LINES]


@pytest.mark.parametrize("mode", ("code", "web_chat", "chat"))
@pytest.mark.parametrize("preset", ("default", "safe", "pro"))
def test_pe_web_gate_native(preset, mode):
    no_web = tuple(t for t in ALL_TOOLS if t != "web_search")
    native = _static_text(_payload(_preset_cfg(preset, mode, tools=no_web, web_capable=True)))
    tool = _static_text(_payload(_preset_cfg(preset, mode, tools=ALL_TOOLS, web_capable=False)))
    neither = _static_text(_payload(_preset_cfg(preset, mode, tools=no_web, web_capable=False)))
    for line in _web_lines():
        assert line in native, "a natively searching model without the tool keeps the web lines"
        assert line in tool, "the tool on keeps them"
        assert line not in neither, "no tool and no native search: gone"
    assert "# Web search" not in neither, "no heading without a line"
    assert "# Web search" in native and "# Web search" in tool


def test_pe_web_gate_minimum_has_no_web_block():
    text = _static_text(_payload(_variant_cfg("code", "on", makeup=_pick("minimum"))))
    assert "# Web search" not in text
    assert not any(line in text for line in _web_lines())


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("preset", NEW)
def test_pe_all_gated_off_block_renders_nothing(preset, mode):
    cfg = _variant_cfg(mode, "off", makeup=_pick(preset))
    payload = _payload(cfg)
    text = _static_text(payload)
    gates = pp.gates_on(cfg)
    assert gates == frozenset(), gates
    for block in pt.PRESETS[preset]:
        kept = [line for line in block["lines"] if len(line) == 2]
        if not kept and block["heading"]:
            assert block["heading"] not in text, (preset, mode, block["heading"])
            assert block["label"] not in _names(payload), (preset, mode, block["label"])
    assert all(seg.strip() for seg in payload.segments), "no empty segment"


def test_pe_render_block_all_gated_off_is_empty():
    block = {"label": "static_session_guidance", "heading": "# Heading",
             "lines": (("One line.", ("truth",), "agent"), ("Two.", ("truth",), "skills"))}
    assert pp.render_block(block, frozenset()) == ""
    assert pp.render_block(block, frozenset({"agent"})) == "# Heading\nOne line."
    assert pp.render_block(block, frozenset({"no_such_gate"})) == ""
    headless = {"label": "static_intro", "heading": "", "lines": (("Hi.", ("truth",)),)}
    assert pp.render_block(headless, frozenset()) == "Hi."


def test_pe_gates_on_reads_the_session_flags_and_native_search():
    base = dict(tools=(), flags=False, web_capable=False)
    assert pp.gates_on(_cfg(**base)) == frozenset()
    assert pp.gates_on(_cfg(tools=("grep",), flags=False)) == {"grep"}
    assert pp.gates_on(_cfg(tools=(), flags=True)) == {"shell_escape", "skills"}
    assert pp.gates_on(_cfg(tools=(), flags=False, web_capable=True)) == {"web_search"}
    # A session_context without the keys is off; a non-string tool name is skipped.
    bare = PromptCompilationConfig(agent_name="pe", agent_id="pe", provider="x", model="y",
                                   project_root="", relay_dir="", enabled_tools=("grep", 3),
                                   session_context={})
    assert pp.gates_on(bare) == {"grep"}
    # A tool named like a session flag does not open the flag.
    assert pp.gates_on(_cfg(tools=("skills", "shell_escape", "grep"), flags=False)) == {"grep"}


@pytest.mark.parametrize("preset", NEW)
def test_pe_tool_names_gated(preset):
    # Each preset's own gated tools (minimum leaves the plan-mode entry lines out on purpose).
    own = {line[2] for block in pt.PRESETS[preset] for line in block["lines"]
           if len(line) == 3 and line[2] not in pp.SESSION_FLAGS}
    for tool in sorted(own):
        if tool == "web_search":
            continue    # its lines name no tool; test_pe_web_gate_native covers the gate
        others = tuple(t for t in ALL_TOOLS if t != tool)
        without = _static_text(_payload(_preset_cfg(preset, tools=others)))
        with_it = _static_text(_payload(_preset_cfg(preset, tools=ALL_TOOLS)))
        assert f"`{tool}`" not in without, (preset, tool)
        assert f"`{tool}`" in with_it, (preset, tool)
    # No tools at all: every tool line gone, every safety line kept.
    bare = _static_text(_payload(_variant_cfg("code", "off", makeup=_pick(preset))))
    assert not any(f"`{tool}`" in bare for tool in GATED_TOOLS)
    assert all(marker in bare for marker in SAFETY_MARKERS)


@pytest.mark.parametrize("mode", AGENTIC_MODES + ("chat",))
@pytest.mark.parametrize("preset", NEW)
def test_pe_every_sentence_tagged(preset, mode):
    """The builder drops no line silently and adds none of its own: every
    rendered line is a heading or a line of the words module, and with every
    gate on in an agentic mode every line of the preset is there."""
    payload = _payload(_variant_cfg(mode, "on", makeup=_pick(preset)))
    allowed = _all_lines(preset) | _headings(preset)
    rendered = set()
    for name, segment in _static(payload):
        if name == "static_intro" and mode == "chat":
            continue    # the chat persona's own words, swapped in by the assembler
        for line in segment.split("\n"):
            assert line in allowed, (preset, mode, line[:60])
            rendered.add(line)
    if mode != "chat":
        assert _all_lines(preset) <= rendered, sorted(_all_lines(preset) - rendered)[:2]


PROVIDERS = (("anthropic", "claude-opus-5"), ("google", "gemini-3-pro-preview"),
             ("openai", "gpt-5.1"), ("deepseek", "deepseek-v4-pro"), ("xai", "grok-4.5"),
             ("ollama", "llama3.3"), ("acme_unknown", "acme-model-1"))


@pytest.mark.parametrize("preset", NEW)
def test_pe_provider_neutral(preset):
    seen = {_static_text(_payload(_preset_cfg(preset, provider=p, model=m))) for p, m in PROVIDERS}
    assert len(seen) == 1, "the same static text for every provider"
    import re
    text = seen.pop()
    for word in ("claude", "anthropic", "gemini", "google", "gpt", "openai", "deepseek",
                 "grok", "xai", "ollama", "llama", "acme"):
        assert not re.search(rf"\b{word}\b", text, re.IGNORECASE), word


@pytest.mark.parametrize("pair", (("default", "pro"), ("pro", "safe"), ("classic", "minimum"),
                                  ("minimum", "default")))
def test_pe_preset_switch_midchat(pair):
    first, second = (_payload(_preset_cfg(name)) for name in pair)
    a, b = (_names(p) for p in (first, second))
    assert first.segments[0] == second.segments[0], "the identity line is untouched"
    assert first.segments[1] != second.segments[1] or _static(first) != _static(second)
    # Everything after the static section is the same: the cache is re-written
    # from the static section forward and nowhere else changes.
    tail_a = [s for n, s in zip(a, first.segments) if n not in _ALL_STATIC_LABELS][1:]
    tail_b = [s for n, s in zip(b, second.segments) if n not in _ALL_STATIC_LABELS][1:]
    assert tail_a == tail_b
    # No mixed preset: the second prompt holds no line only the first one has.
    if "classic" not in pair:
        only_first = _all_lines(pair[0]) - _all_lines(pair[1])
        assert not any(line in _static_text(second) for line in only_first)
    for p in (first, second):
        assert list(p.cache_breakpoints) == sorted(set(p.cache_breakpoints))
        assert all(0 <= i < len(p.segments) for i in p.cache_breakpoints)


@pytest.mark.parametrize("preset", NEW)
def test_pe_replace_wins(preset):
    plain = _payload(_cfg("code", makeup=parse_makeup(
        {"prompt": {"mode": "replace", "text": "My own prompt."}})))
    picked = _payload(_cfg("code", makeup=parse_makeup(
        {"prompt": {"mode": "replace", "text": "My own prompt.", "preset": preset}})))
    assert _digest(picked) == _digest(plain)
    assert not set(_names(picked)) & _ALL_STATIC_LABELS
    assert REPLACED_PROMPT_SECTION in _names(picked)


@pytest.mark.parametrize("preset", FIVE)
def test_pe_add_under_preset(preset):
    payload = _payload(_cfg("code", makeup=parse_makeup(
        {"prompt": {"mode": "add", "text": "Answer in French.", "preset": preset}})))
    names = _names(payload)
    assert "custom_instructions" in names
    statics = [i for i, n in enumerate(names) if n in _ALL_STATIC_LABELS]
    assert statics and max(statics) < names.index("custom_instructions"), "under the preset"
    ours = _payload(_preset_cfg(preset))
    assert _static(payload) == _static(ours), "the preset's own blocks, unchanged"
    assert "Answer in French." in payload.segments[names.index("custom_instructions")]


@pytest.mark.parametrize("preset", NEW)
def test_pe_output_style_that_drops_task_guidance(preset):
    style = StylePreset(name="terse", prompt="Be terse.", retain_task_guidance=False)
    dropped = _payload(_preset_cfg(preset, output_style=style))
    kept = _payload(_preset_cfg(preset, output_style=StylePreset(name="v", prompt="Long.")))
    assert "static_task_guidance" not in _names(dropped), "as today: the style replaces it"
    assert "static_task_guidance" in _names(kept)
    # The preset's intro carries no line the words module does not hold.
    intro = dict(_static(dropped))["static_intro"]
    assert set(intro.split("\n")) <= _all_lines(preset)


# -- the three tool descriptions (rows 8, 11, 1d) -----------------------------------

def test_pe_todo_write_description():
    from server.engine_rebuild.tools.todo_write import TodoWriteTool
    text = TodoWriteTool().description()
    assert text.startswith(
        "Replace the session's todo list with the supplied entries. Each "
        "entry carries an id, content, and status (pending | in_progress | "
        "completed). The full list is rewritten on every call so callers "
        "must include entries they wish to retain. ")
    assert text.endswith(
        "Use it when the work has three or more steps, or when the person asks for several "
        "things in one message, because a written list keeps a step from being forgotten. "
        "Mark an item in progress before you start it and done as soon as it is finished, so "
        "the list always shows where the work stands. When something blocks an item, leave it "
        "open and add the blocker as an item of its own. Skip the list for a question or a "
        "one-step change, where it only costs a call.")
    assert "a numbered list from the person" not in text


def test_pe_agent_description():
    from server.engine_rebuild.tools.agent_tool import AgentTool
    text = AgentTool().description()
    assert text.startswith(
        "Spawn a fresh subagent in a named role (e.g. 'researcher', "
        "'code-reviewer', 'architect') to handle a focused subtask. The "
        "subagent runs in an isolated context with its own conversation "
        "history and returns only its final result to the caller, keeping "
        "the main context window uncluttered. ")
    assert (
        "A helper costs more than it looks: it knows only the brief you write, and its "
        "mistakes come back sounding as sure as its right answers, so treat its result as a "
        "claim to check. Make a handful of calls yourself, and delegate when the reading is "
        "broad and spread over many files or when parts of the work can truly run side by "
        "side. Write the brief as you would for a capable colleague: the goal, what is "
        "already ruled out, where to look, and where the task stops. Once a task is handed "
        "over, do not also do it yourself, because the same work is then paid for twice."
    ) in text
    assert text.endswith(
        "Specify the role name and the prompt describing what the subagent should "
        "accomplish; optionally override the default model assigned to "
        "that role. Returns a task handle the caller can poll for progress.")
    assert "Useful when" not in text


def test_pe_tool_search_description():
    from server.engine_rebuild.tools.tool_search_tool import ToolSearchTool
    tool = ToolSearchTool()
    text = tool.description()
    assert text.startswith(
        "Search the active tool registry by keyword and return a ranked list of "
        "matching entries. Each entry includes the tool's registered name and a "
        "brief summary of its purpose. The registry must be populated before this "
        "tool is functional; calling it before initialization returns an error. ")
    assert text.endswith(
        "Put every tool the task needs into one query instead of searching once per tool, "
        "because each search is another round the person waits through.")
    assert tool.is_enabled() is False, "still a stub: the sentence reaches no model yet"


if __name__ == "__main__":
    for _mode in MODES:
        for _variant in ("on", "off"):
            print(f'    "{_mode}/{_variant}": "{_digest(_payload(_variant_cfg(_mode, _variant)))}",')
