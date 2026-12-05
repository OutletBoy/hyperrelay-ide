"""tools/ide-audit/measure.py -- the IDE's static audit (ideaudit part b, S1-S5).

One test per row of the plan's Inputs table, "the static measure":
docs/PLANS/ide-product/2026-11-21-ideaudit-the-ide-records-every-tool-call-and-is-measured.md
"""
from __future__ import annotations

import importlib.util
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_SPEC = importlib.util.spec_from_file_location(
    "ide_audit_measure", ROOT / "tools" / "ide-audit" / "measure.py")
measure = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(measure)

from server.engine_rebuild.tool_base import BaseTool, ToolResult, ValidationResult  # noqa: E402


class _FakeTool(BaseTool):
    def __init__(self, name, schema=None, execute=None):
        self._name = name
        self._schema = schema if schema is not None else {"type": "object", "properties": {}}
        self._execute = execute

    @property
    def name(self):
        return self._name

    def description(self):
        return "a fake tool for the measure's tests"

    def input_schema(self):
        return self._schema

    def validate(self, params, ctx):
        return ValidationResult.ok()

    def execute(self, params, ctx):
        if self._execute is not None:
            return self._execute(params, ctx)
        return ToolResult(content="ok")


def _to_schema(tool):
    return {"name": tool.name, "description": tool.description(),
            "input_schema": tool.input_schema()}


# -- the static measure: missing ------------------------------------------

def test_measure_mode_without_tools():
    tool = _FakeTool("ideaudit_fake_a")
    registries = {"code": {tool.name: tool}, "strict_chat": {}}
    result = measure.measure_tools(registries, {tool.name: tool}, to_schema=_to_schema)
    assert result["per_mode"]["strict_chat"] == {"count": 0, "bytes": 0, "tokens": 0}
    assert result["per_mode"]["code"]["count"] == 1
    text = measure.render_tools(result)
    assert "strict_chat" in text and "| 0 |" in text


# -- the static measure: torn or corrupt ----------------------------------

def test_measure_bad_schema_listed():
    good = _FakeTool("ideaudit_fake_good")
    bad = _FakeTool("ideaudit_fake_bad", schema={"type": "object", "default": object()})
    registries = {"code": {good.name: good, bad.name: bad}}
    result = measure.measure_tools(registries, {good.name: good, bad.name: bad},
                                   to_schema=_to_schema)
    rows = {r["name"]: r for r in result["tools"]}
    assert rows["ideaudit_fake_bad"]["error"].startswith("schema error: ")
    assert rows["ideaudit_fake_bad"]["bytes"] == 0
    assert rows["ideaudit_fake_good"]["error"] == ""
    assert rows["ideaudit_fake_good"]["bytes"] > 0
    assert result["per_mode"]["code"]["count"] == 2
    assert result["per_mode"]["code"]["bytes"] == rows["ideaudit_fake_good"]["bytes"]
    assert "schema error: " in measure.render_tools(result)


# -- the static measure: reuse or a second writer (a new tool) ------------

def test_every_tool_probed_or_reasoned():
    names = set(measure.all_tools())
    assert len(names) == 45
    assert measure.census(names) == []
    # A new tool with no probe decision: the census is red and names it.
    assert measure.census(names | {"ideaudit_brand_new"}) == ["ideaudit_brand_new"]
    # Every reason is a real sentence, and no tool is both probed and reasoned.
    assert not set(measure.PROBES) & set(measure.NOT_PROBED)
    assert all(len(why) > 10 for why in measure.NOT_PROBED.values())


# -- the static measure: failure part-way ---------------------------------

def test_probe_raise_flagged(tmp_path):
    def boom(params, ctx):
        raise RuntimeError("probe went wrong")

    def fails(params, ctx):
        return ToolResult(content="not built yet", is_error=True)

    tools = {
        "ideaudit_raiser": _FakeTool("ideaudit_raiser", execute=boom),
        "ideaudit_stub": _FakeTool("ideaudit_stub", execute=fails),
        "ideaudit_fine": _FakeTool("ideaudit_fine"),
        "ideaudit_skipped": _FakeTool("ideaudit_skipped"),
    }
    probes = {"ideaudit_raiser": lambda ws: {}, "ideaudit_stub": lambda ws: {},
              "ideaudit_fine": lambda ws: {}}
    reasons = {"ideaudit_skipped": "writes to disk, so it is never probed"}
    rows = {r["name"]: r for r in measure.probe_tools(tools, probes=probes, reasons=reasons)}
    assert rows["ideaudit_raiser"]["status"] == "raised"
    assert "probe went wrong" in rows["ideaudit_raiser"]["detail"]
    assert rows["ideaudit_stub"]["status"] == "error"
    assert rows["ideaudit_fine"]["status"] == "ok"
    assert rows["ideaudit_skipped"]["status"] == "not probed"
    assert rows["ideaudit_skipped"]["detail"] == "writes to disk, so it is never probed"


# -- the static measure: the words the person sees -------------------------

def test_old_tool_names_listed():
    sections = [("static_tool_priority", "Call `read_file` to read, then file_read again; the "
                 "reply is a tool_use block and run_terminal runs a command.")]
    found = measure.absent_tool_mentions(sections, {"file_read", "bash"}, {"file_read", "bash"})
    assert found == [("static_tool_priority", "read_file"),
                     ("static_tool_priority", "run_terminal")]
    assert measure.absent_tool_mentions([("skills", "")], {"file_read"}, {"file_read"}) == []


def test_measure_old_names_whole_prompt():
    tail = "x" * 6016 + " then call patch_file."   # longer than the old Google dialect
    prompts = {"anthropic": [("static_intro", "Use file_read.")],
               "google": [("static_intro", "Use file_read."), ("skills", tail)],
               "openai": [],
               "deepseek": None,                    # its assembly raises
               "xai": [("static_intro", "Use file_read; bash is off here.")]}

    def build(provider, model):
        if prompts[provider] is None:
            raise RuntimeError("assembly broke")
        return prompts[provider]

    report = measure.prompt_old_names({"file_read": object()}, {"file_read", "bash"},
                                      providers=measure.PROMPT_PROVIDERS, build=build)
    assert set(report) == {p for p, _m in measure.PROMPT_PROVIDERS}
    assert report["anthropic"]["names"] == [] and report["anthropic"]["old_names"] == 0
    assert report["google"]["names"] == ["patch_file (skills)"]
    assert report["google"]["old_names"] == 1 and report["google"]["chars"] > 6016
    assert report["openai"] == {"chars": 0, "tokens": 0, "names": [], "old_names": 0,
                                "error": ""}
    assert report["deepseek"]["error"] == "RuntimeError: assembly broke"
    assert report["xai"]["names"] == ["bash (static_intro)"] and report["xai"]["old_names"] == 0
    rows = {line.split(" | ")[0].lstrip("| "): line for line in measure.render(
        {"tools": {"per_mode": {}, "tools": []},
         "prompt": {"code": {"sections": [], "total_chars": 0, "total_tokens": 0}},
         "probes": [], "old_names": report, "skills": {"count": 0, "chars": 0, "tokens": 0},
         "census": []}).splitlines() if line.startswith("| ")}
    assert rows["anthropic"].endswith("| 0 | none |")
    assert "assembly failed: RuntimeError: assembly broke" in rows["deepseek"]


# -- the done-test: no network, no key, the whole report -------------------

def test_measure_runs_offline_and_reports(monkeypatch, tmp_path):
    def no_network(*args, **kwargs):
        raise AssertionError("the measure made a network call")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    for key in ("ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY",
                "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "XAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    report = measure.run(str(ROOT))
    assert set(report["tools"]["per_mode"]) == set(measure.MODES)
    assert {r["name"] for r in report["probes"]} == set(measure.all_tools())
    assert report["prompt"]["code"]["total_tokens"] > 0
    assert all({"name", "chars", "tokens", "cacheable"} <= set(s)
               for s in report["prompt"]["code"]["sections"])
    assert report["skills"]["count"] >= 0
    # The whole prompt is scanned per provider; the dialect section is gone, so no old name
    # is left outside the skills section (prompttruth, tests/test_prompttruth.py KNOWN_ELSEWHERE).
    assert set(report["old_names"]) == {p for p, _m in measure.PROMPT_PROVIDERS}
    for provider, row in report["old_names"].items():
        assert row["error"] == "" and row["chars"] > 0, provider
        assert all(n.endswith("(skills)") for n in row["names"]), (provider, row["names"])
    assert all(s["name"] != "provider_dialect" for s in report["prompt"]["code"]["sections"])
    out = tmp_path / "report.md"
    assert measure.main(["--project-root", str(ROOT), "--out", str(out)]) == 0
    text = out.read_text(encoding="ascii")
    for heading in ("## Tools ranked by schema tokens", "## Prompt sections",
                    "## Probes", "## Old tool names", "## Skills section"):
        assert heading in text
