"""prompttruth -- the IDE's prompt names only tools that exist.

Plan: docs/PLANS/ide-product/2026-11-21-prompttruth-the-ide-prompt-names-only-tools-that-exist.md
One test per cell of the plan's Inputs table, plus the guard's own word rule.

The guard (P3): the system prompt is assembled for every IDE mode and for each provider (the five,
an unknown one, and none), and it may not name a tool the session's registry does not hold. A
"tool name" is the name of any registered tool class, or one of the twelve old names the closed
engine's dialect text used. The session registry is the only truth. The word rule and the list of
sections that carry the person's own words (never scanned) live in tools/ide-audit/measure.py, so
the measure (P4) and this guard read the prompt the same way.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_SPEC = importlib.util.spec_from_file_location(
    "ide_audit_measure_prompttruth", ROOT / "tools" / "ide-audit" / "measure.py")
measure = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(measure)

from server.engine_rebuild import dynamic_registry  # noqa: E402
from server.engine_rebuild.assembler import PromptCompilationConfig, assemble  # noqa: E402
from server.engine_rebuild.mode_policy import CANONICAL_MODES  # noqa: E402
from server.engine_rebuild.permission_engine import SessionPermConfig  # noqa: E402
from server.engine_rebuild.tool_registry import build_session_registry  # noqa: E402

PROVIDERS = (
    ("anthropic", "claude-opus-5-5"), ("google", "gemini-3-flash"), ("openai", "gpt-5"),
    ("deepseek", "deepseek-chat"), ("xai", "grok-4"),
    ("acme-labs", "acme-model-9"),   # a provider and model no table knows
)
CLOCK = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)

# Product text OFF this job's map that names a tool some mode's session lacks. Each row names the
# section, the tool, and who owns the fix; the guard tolerates exactly these, and fails when a row
# is no longer seen anywhere, so the list can only shrink. Measured 2026-11-21 with the dialect gone.
KNOWN_ELSEWHERE = {
    ("skills", "read_file"):
        "the skill directive the closed engine's skill loader writes ('use read_file to load the "
        "SKILL.md'); the loader import is the engineimports job (docs/PLANS/ide-product/NOTES.md)",
    ("skills", "soul_write"):
        "the bundled memory skill's description names soul_write in the chat modes, which lack it; "
        "the catalog is not filtered by the session's tools (the skill loader, engineimports)",
}
NO_TOOLS = "(no tools)"   # a session whose registry is empty, assembled as strict_chat


def _quiet_assemble(cfg):
    with contextlib.redirect_stdout(io.StringIO()):   # the skill loader prints its counts
        return assemble(cfg)


def _registry(mode: str, root: Path) -> dict:
    return build_session_registry(SessionPermConfig(working_dir=str(root)), output_schema=None,
                                  is_noninteractive=False, mode=mode)


def _context(home: Path, **extra) -> dict:
    # The person's home and the machine's managed folder point at an empty folder, so no file of
    # this machine's user lands in the prompt.
    ctx = {"user_home_override": str(home), "managed_etc_override": str(home)}
    ctx.update(extra)
    return ctx


def _sections(provider: str, model: str, registry: dict, project: Path, *, mode: str = "code",
              relay_dir: str = "", **extra) -> list:
    cfg = PromptCompilationConfig(
        agent_name="prompttruth", agent_id="prompttruth-01", provider=provider, model=model,
        project_root=str(project), relay_dir=relay_dir, enabled_tools=tuple(registry),
        session_context=_context(project, **extra), interaction_mode=mode,
        web_search_capable=True, session_registry=registry, request_clock=CLOCK)
    payload = _quiet_assemble(cfg)
    return [(fp.section_name, seg) for fp, seg in
            zip(payload.diagnostics.section_fingerprints, payload.segments)]


def _all_names() -> set:
    return set(measure.all_tools())


def _absent(sections: list, registry: dict) -> list:
    return measure.absent_tool_mentions(sections, set(registry), _all_names())


def _unexpected(found: list) -> list:
    return [hit for hit in found if hit not in KNOWN_ELSEWHERE]


@pytest.fixture(scope="module")
def matrix(tmp_path_factory):
    """Every mode (and a session with no tools) x every provider (and no provider):
    (mode, provider) -> (sections, registry)."""
    project = tmp_path_factory.mktemp("prompttruth-project")
    out = {}
    for mode in CANONICAL_MODES + (NO_TOOLS,):
        registry = {} if mode == NO_TOOLS else _registry(mode, project)
        as_mode = "strict_chat" if mode == NO_TOOLS else mode
        for provider, model in PROVIDERS + (("", ""),):
            out[(mode, provider)] = (_sections(provider, model, registry, project, mode=as_mode),
                                     registry)
    return out


# -- the guard's word rule -----------------------------------------------------------------

def test_tool_mentions_spelling():
    names = {"read_file", "patch_file", "write_file", "agent", "bash", "grep"}
    text = ("Call `read_file`, then 'patch_file'; use write_file/patch_file. Reserve bash for "
            "shell work.")
    assert measure.tool_mentions(text, names) == ["bash", "patch_file", "read_file", "write_file"]
    # Not a mention: part of a longer word, a hyphenated word, a file name, another case.
    for prose in ("an agentic IDE", "a sub-agent run", "Shell: bash.exe", "Agent Identity",
                  "read_files and write_file_v2", "pre-grep step", r"C:\code\grep\SKILL.md"):
        assert measure.tool_mentions(prose, names) == [], prose
    # At the end of a sentence or line it is still a mention.
    assert measure.tool_mentions("then run grep.\nand `agent`", names) == ["agent", "grep"]
    assert measure.tool_mentions("", names) == []


def test_tool_mentions_case_and_paths():
    # CQ review finding 1 (2026-11-21): a name with an underscore has no English twin, so it
    # counts in any case; a name inside a path (a run holding ":/" or starting with "/") is a
    # folder or file, not a tool. Slash-joined names outside a path still count.
    names = {"read_file", "write_file", "patch_file", "bash", "grep"}
    assert measure.tool_mentions("call READ_FILE or Write_File", names) == [
        "read_file", "write_file"]
    for path in ("C:/code/grep/SKILL.md", "see /usr/bin/bash", "D:/x/read_file/y"):
        assert measure.tool_mentions(path, names) == [], path
    assert measure.tool_mentions("use write_file/patch_file", names) == [
        "patch_file", "write_file"]
    # A name without an underscore keeps its case rule: Bash (a proper noun) is not bash.
    assert measure.tool_mentions("the Bash shell", names) == []


def test_english_word_names_need_a_mark():
    # P5 (fix round 1): a tool whose name is an everyday English word counts only when marked as
    # a tool -- in backticks or quotes, or followed by the word "tool".
    names = {"agent", "skill", "bash", "read_file"}
    assert measure.tool_mentions("", names) == []
    assert measure.tool_mentions("no such words here", names) == []
    prose = ("Hand the turn to a peer agent; the next agent reads it. If a skill matches, "
             "load it. ") * 50
    assert measure.tool_mentions(prose, names) == []
    # Every other name keeps today's rule: plain words still count.
    assert measure.tool_mentions(prose + " then run bash and read_file.", names) == [
        "bash", "read_file"]
    # The set is closed: each member is a registered tool name with no underscore, and says why.
    english = measure.ENGLISH_WORD_TOOL_NAMES
    assert set(english) == {"agent", "skill"}
    assert set(english) <= _all_names()
    assert all("_" not in n and len(why) > 20 for n, why in english.items())


def test_marked_english_word_is_a_mention():
    names = {"agent", "skill"}
    for text, want in (("use `agent` to delegate", ["agent"]), ("call 'skill' now", ["skill"]),
                       ('the "agent" tool', ["agent"]), ("use the agent tool", ["agent"]),
                       ("`Agent`", ["agent"]), ("the Skill tool", ["skill"]),
                       ("the skill tools", ["skill"]), ("an agent toolkit", []),
                       ("`agent' half-quoted", []), ("C:/x/`agent`/y", [])):
        assert measure.tool_mentions(text, names) == want, text
    # A real mention in a mode without the tool still fails the guard.
    found = measure.absent_tool_mentions([("token_budget", "use the agent tool")], set(), names)
    assert found == [("token_budget", "agent")]


def test_sections_not_scanned_are_the_persons_words():
    sections = [("memory", "use read_file"), ("user_rules", "use read_file"),
                ("saved_notes", "use read_file"), ("environment_info", "Shell: bash"),
                ("token_budget", "use read_file")]
    found = measure.absent_tool_mentions(sections, set(), {"bash"})
    assert found == [("token_budget", "read_file")]
    assert set(measure.NOT_SCANNED_SECTIONS) == {"memory", "user_rules", "saved_notes",
                                                 "environment_info"}
    assert all(len(why) > 20 for why in measure.NOT_SCANNED_SECTIONS.values())


def test_old_tool_names_are_the_audits_twelve():
    assert measure.OLD_TOOL_NAMES == frozenset({
        "list_directory", "patch_file", "read_file", "run_terminal", "set_task_boundary",
        "write_file", "create_artifact", "execute_web_search", "list_artifacts", "memory_write",
        "read_artifact", "update_artifact"})
    # An old name is never the name of a tool that exists, or the guard would contradict itself.
    assert not measure.OLD_TOOL_NAMES & _all_names()


# -- P3: the guard over every mode and provider --------------------------------------------

def test_prompt_names_only_session_tools(matrix):
    offenders = {}
    for key, (sections, registry) in matrix.items():
        found = _absent(sections, registry)
        if _unexpected(found):
            offenders[key] = _unexpected(found)
    assert offenders == {}, f"the prompt names tools the session does not have: {offenders}"


def test_known_elsewhere_still_seen(matrix):
    # The tolerated list only shrinks: a row nobody trips any more is deleted.
    seen = set()
    for sections, registry in matrix.values():
        seen.update(_absent(sections, registry))
    stale = sorted(set(KNOWN_ELSEWHERE) - seen)
    assert stale == [], f"KNOWN_ELSEWHERE rows no longer seen -- delete them: {stale}"


def test_no_old_tool_names_any_provider(matrix):
    offenders = {}
    for key, (sections, registry) in matrix.items():
        old = [(sec, name) for sec, name in _absent(sections, registry)
               if name in measure.OLD_TOOL_NAMES and (sec, name) not in KNOWN_ELSEWHERE]
        if old:
            offenders[key] = old
    assert offenders == {}, f"old tool names in the prompt: {offenders}"


def test_provider_dialect_section_is_gone(matrix):
    assert all(name != "provider_dialect"
               for sections, _ in matrix.values() for name, _text in sections)
    assert "provider_dialect" not in {d.name for d in dynamic_registry.get_default_registry()}
    assert not hasattr(dynamic_registry, "_build_provider_dialect")
    assert not hasattr(dynamic_registry, "_strip_handoff_paragraphs")


# -- the Inputs table: the assembled prompt ------------------------------------------------

def test_prompt_builds_without_provider(matrix):
    sections, registry = matrix[("code", "")]
    names = [n for n, _ in sections]
    assert "static_system_rules" in names and "provider_dialect" not in names
    assert _unexpected(_absent(sections, registry)) == []


def test_guard_mode_without_tools(matrix):
    for provider, _model in PROVIDERS + (("", ""),):
        sections, registry = matrix[(NO_TOOLS, provider)]
        assert registry == {} and "static_system_rules" in [n for n, _ in sections], provider
        found = _absent(sections, registry)
        assert _unexpected(found) == [], (provider, found)


def test_unknown_provider_prompt_is_true(matrix):
    for mode in CANONICAL_MODES:
        sections, registry = matrix[(mode, "acme-labs")]
        assert "static_system_rules" in [n for n, _ in sections]
        assert _unexpected(_absent(sections, registry)) == [], mode


def test_hidden_tool_not_named(monkeypatch, tmp_path):
    monkeypatch.delenv("HYPERRELAY_EXPOSE_PENDING_STUBS", raising=False)
    registry = _registry("code", tmp_path)
    hidden = _all_names() - set(registry)
    assert {"mcp", "cron_schedule", "remote_trigger"} <= hidden, "precondition: stubs hidden"
    for provider, model in PROVIDERS:
        sections = _sections(provider, model, registry, tmp_path)
        named = {name for _sec, name in _unexpected(_absent(sections, registry))}
        assert not named & hidden, (provider, named & hidden)
    # With the flag on the stubs join the session, and the prompt is still true.
    monkeypatch.setenv("HYPERRELAY_EXPOSE_PENDING_STUBS", "1")
    shown = _registry("code", tmp_path)
    assert "mcp" in shown
    assert _unexpected(_absent(_sections("anthropic", "claude-opus-5-5", shown, tmp_path),
                               shown)) == []


def test_relay_toggle_prompt_is_true(tmp_path):
    relays = []
    for label, enabled in (("peer", True), ("no-peer", False)):   # a peer; none to hand to
        relay = tmp_path / f"relay-{label}"
        relay.mkdir()
        (relay / "roster.json").write_text(json.dumps({"agents": [
            {"id": "peer-01", "name": "Gemini", "slug": "gem", "enabled": enabled,
             "provider": "google"}]}), encoding="utf-8")
        relays.append(relay)
    for mode in ("code", "strict_chat"):
        registry = _registry(mode, tmp_path)
        for relay in relays:
            for relay_on in (True, False):
                for provider, model in PROVIDERS:
                    sections = _sections(provider, model, registry, tmp_path, mode=mode,
                                         relay_dir=str(relay), relay_enabled=relay_on)
                    names = [n for n, _ in sections]
                    key = (mode, relay.name, relay_on, provider)
                    assert ("relay_protocol" in names) is relay_on, key
                    found = _unexpected(_absent(sections, registry))
                    assert found == [], (key, found)


def test_section_raise_still_guarded(monkeypatch, tmp_path):
    def boom(ctx):
        raise RuntimeError("a section builder broke")

    monkeypatch.setattr(dynamic_registry, "_build_language_preference", boom)
    registry = _registry("code", tmp_path)
    sections = _sections("anthropic", "claude-opus-5-5", registry, tmp_path)
    assert "static_system_rules" in [n for n, _ in sections], "the rest still assembles"
    assert _unexpected(_absent(sections, registry)) == []
    # The guard still sees a lie in a section that did build.
    monkeypatch.setattr(dynamic_registry, "_build_token_budget",
                        lambda ctx: "Use run_terminal to run a command.")
    lying = _sections("anthropic", "claude-opus-5-5", registry, tmp_path)
    assert ("token_budget", "run_terminal") in _absent(lying, registry)


# -- the Inputs table: a tool description that took a rule (P1) -----------------------------

# Each moved rule, by the tool it moved to and a phrase only that rule carries.
MOVED_RULES = {
    "file_edit": "do not fall back to rewriting the whole file",
    "file_read": "says a file has changed",
    "bash": "Give every call a description",
    "powershell": "Give every call a description",
    "todo_write": "three or more steps",
}


def test_moved_rules_short():
    tools = measure.all_tools()
    for tool_name, phrase in MOVED_RULES.items():
        text = tools[tool_name].description()
        assert phrase in text, (tool_name, phrase)
        sentence = next(s for s in text.split(". ") if phrase in s)
        assert len(sentence) <= 240, (tool_name, len(sentence))   # at most 3 lines of 80
        assert sentence.isascii(), tool_name
    # No tool's own description names an old tool.
    for name, tool in tools.items():
        assert measure.tool_mentions(tool.description(), measure.OLD_TOOL_NAMES) == [], name


# -- staticgate: fixed lines and tool descriptions name only tools the session has ----------
# Plan: docs/PLANS/ide-product/2026-11-21-staticgate-the-ides-fixed-lines-and-tool-descriptions-
# name-only-tools-the-session-has.md

BASH_FALLBACK = "fall back to bash"


def _offered(registry: dict, model: str) -> tuple:
    # The names the chat route offers for this model -- the route's own function (web_search is
    # dropped for a model that can neither search natively nor call a tool).
    from server.routes.stream_request_parser import _offered_tool_names
    return _offered_tool_names({}, registry, model, None)[0]


def _schema_descriptions(node) -> list:
    """Every "description" string inside a tool's input schema, depth first."""
    out = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "description" and isinstance(value, str):
                out.append(value)
            else:
                out.extend(_schema_descriptions(value))
    elif isinstance(node, list):
        for value in node:
            out.extend(_schema_descriptions(value))
    return out


def _description_mentions(tools: dict, offered) -> tuple:
    """(hits, skipped): (tool, name) for every absent tool an offered tool's text names, through
    the prompt guard's own rule; and the offered tools with no description at all."""
    texts, skipped = [], []
    for name in offered:
        tool = tools[name]
        description = tool.description() or ""
        if not description.strip():
            skipped.append(name)
        texts.append((f"tool:{name}", description))
        texts.extend((f"tool:{name}", s) for s in _schema_descriptions(tool.input_schema()))
    hits = measure.absent_tool_mentions(texts, set(offered), _all_names())
    return sorted(set(hits)), skipped


# S1 -- the split

def test_old_import_path_still_works():
    from server.engine_rebuild import assembler, static_blocks, static_blocks_session
    for name in ("produce_session_guidance_block", "produce_web_search_hygiene_block"):
        moved = getattr(static_blocks_session, name)
        assert getattr(static_blocks, name) is moved, name
        assert getattr(assembler, name) is moved, name


def test_static_blocks_under_cap():
    folder = ROOT / "server" / "engine_rebuild"
    for file_name in ("static_blocks.py", "static_blocks_session.py"):
        lines = (folder / file_name).read_text(encoding="utf-8").count("\n")
        assert lines < 700, (file_name, lines)


# The two moved producers' text, for every mode x provider and every flag they read, as the code
# made it BEFORE the split (sha256, recorded at 93ea1565f). A deliberate change to either block
# later recomputes it from _moved_text and says so in its commit.
PRE_SPLIT_MOVED_DIGEST = "f47c706657a3f19309bd80a1124bba97475682ecc6e82034d5de8ab2bcf11586"


def _moved_text(matrix) -> str:
    from server.engine_rebuild import static_blocks
    parts = []
    for key in sorted(matrix):
        sections = dict(matrix[key][0])
        for name in ("static_session_guidance", "web_search_hygiene"):
            parts.append(f"{key}|{name}|{sections.get(name, '<absent>')}")
    for tools in ((), ("ask_user_question",), ("agent",), ("ask_user_question", "agent")):
        for shell in (False, True):
            for skills in (False, True):
                parts.append(f"{tools}|{shell}|{skills}|" + static_blocks.
                             produce_session_guidance_block(list(tools), shell, skills))
    parts.append(static_blocks.produce_web_search_hygiene_block(None))
    return "\n\x00".join(parts)


def test_split_changes_no_byte(matrix):
    import hashlib
    digest = hashlib.sha256(_moved_text(matrix).encode("utf-8")).hexdigest()
    assert digest == PRE_SPLIT_MOVED_DIGEST, digest


# S2 -- the steering line

def test_steering_line_names_no_tool(matrix):
    from server.engine_rebuild.static_blocks import SAFETY_SURFACE_STEERING_LINE as line
    assert measure.tool_mentions(line, _all_names() | measure.OLD_TOOL_NAMES) == []
    assert "by writing a file, using any tool, or requesting the local API" in line
    assert "\n" not in line
    for key, (sections, _registry) in matrix.items():
        rules = dict(sections)["static_system_rules"]
        assert rules.count(line) == 1, key


# S3 -- the tool-priority footer

def test_no_tools_no_bash_line():
    from server.engine_rebuild.static_blocks import produce_tool_priority_block
    for tools in ([], ()):
        assert measure.tool_mentions(produce_tool_priority_block(tools), {"bash"}) == []


def test_bash_on_line_once():
    from server.engine_rebuild.static_blocks import produce_tool_priority_block
    assert produce_tool_priority_block(sorted(_all_names())).count(BASH_FALLBACK) == 1


def test_unknown_tool_name_ignored():
    from server.engine_rebuild.static_blocks import produce_tool_priority_block as build
    assert build(["acme_tool"]) == build([])
    assert build(["acme_tool", "bash"]) == build(["bash"])


def test_bash_line_only_with_bash():
    from server.engine_rebuild.static_blocks import produce_tool_priority_block as build
    for tools in (["file_read"], ["file_read", "grep", "glob", "file_edit", "file_write",
                                  "file_delete"], ["powershell", "file_read"]):
        assert measure.tool_mentions(build(tools), {"bash"}) == [], tools
    assert build(["file_read", "bash"]).count(BASH_FALLBACK) == 1


def test_each_mode_its_own_footer(matrix):
    with_bash = without_bash = 0
    for key, (sections, registry) in matrix.items():
        footer = dict(sections).get("static_tool_priority")
        if footer is None:
            continue
        has_bash = "bash" in registry
        assert (BASH_FALLBACK in footer) is has_bash, key
        with_bash += has_bash
        without_bash += not has_bash
    assert with_bash and without_bash, "precondition: modes with and without bash both checked"


# S4 -- every on tool's description, every mode x provider

def test_no_description_names_an_absent_tool(tmp_path):
    tools = measure.all_tools()
    offenders, skipped, checked = {}, set(), 0
    for mode in CANONICAL_MODES:
        registry = _registry(mode, tmp_path)
        for provider, model in PROVIDERS:
            offered = _offered(registry, model)
            hits, empty = _description_mentions({**tools, **registry}, offered)
            skipped.update(empty)
            checked += len(offered)
            if hits:
                offenders[(mode, provider)] = hits
    assert checked, "precondition: some tool was offered"
    assert offenders == {}, (f"tool descriptions name tools the session lacks: {offenders}; "
                             f"skipped, no description: {sorted(skipped)}")


def test_description_scan_skips_empty():
    class Blank:
        def description(self):
            return ""

        def input_schema(self):
            return {"type": "object", "properties": {}}

    class Silent(Blank):
        def description(self):
            return None

    hits, skipped = _description_mentions({"blank_tool": Blank(), "silent": Silent()},
                                          ("blank_tool", "silent"))
    assert hits == [] and skipped == ["blank_tool", "silent"]


class _FakeTool:
    def __init__(self, text, param_text="the command to run"):
        self.text, self.param_text = text, param_text

    def description(self):
        return self.text

    def input_schema(self):
        return {"type": "object", "properties": {"command": {
            "type": "string", "description": self.param_text}}}


def test_a_tool_may_name_itself():
    hits, _ = _description_mentions({"bash": _FakeTool("Run bash commands.",
                                                       "the command bash runs")}, ("bash",))
    assert hits == []
    # Its neighbour: another tool's text naming bash, where bash is off, is a mention -- in the
    # description and in a parameter's description alike.
    hits, _ = _description_mentions({"grep": _FakeTool("or use bash.")}, ("grep",))
    assert hits == [("tool:grep", "bash")]
    hits, _ = _description_mentions({"grep": _FakeTool("Search files.", "as bash would")},
                                    ("grep",))
    assert hits == [("tool:grep", "bash")]
