"""Tests for the skill-authoring meta-skill: its SKILL.md, its eval sets, and its eval runner.

The runner (BUNDLED-SKILLS/universal-skill-authoring/scripts/skill_eval.py) is never allowed to
call the real `claude` here: every child is a fake Python script written into tmp_path, started
through the runner's real subprocess path (so timeouts, stdin and the environment are real).
"""
import sys

sys.dont_write_bytecode = True  # round-2 fold 1: nothing may leave a __pycache__ under the skill

import importlib.util
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
ROOT = REPO / "BUNDLED-SKILLS"
SKILL = ROOT / "universal-skill-authoring"
SKILL_MD = SKILL / "SKILL.md"
SCRIPT = SKILL / "scripts" / "skill_eval.py"
NAME = "universal-skill-authoring"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look their module up while the class is built
    spec.loader.exec_module(mod)
    return mod


def _frontmatter(text):
    m = re.match(r"\A---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
    assert m, "SKILL.md must open with frontmatter"
    import yaml
    return yaml.safe_load(m.group(1)), text[m.end():]


# ------------------------------------------------------------------ decision 1: the SKILL.md

def test_skill_md_passes_the_lint_strict_with_no_finding_naming_it():
    lint = _load("skill_lint_for_eval_tests", REPO / "tools" / "skill_lint.py")
    rep = lint.lint_root(ROOT, strict=True)
    mine = [f.line() for f in rep.findings if NAME in f.path]
    assert mine == []


def test_skill_md_is_under_300_lines():
    text = SKILL_MD.read_text(encoding="utf-8")
    assert text.count("\n") < 300


def test_skill_md_sections_in_the_decided_order():
    _, body = _frontmatter(SKILL_MD.read_text(encoding="utf-8"))
    heads = [h.lower() for h in re.findall(r"^## (.+)$", body, re.M)]
    wanted = ["shape", "description", "body", "security", "test", "registration", "gotchas"]
    pos = []
    for word in wanted:
        hits = [i for i, h in enumerate(heads) if word in h]
        assert hits, "no section heading mentions %r: %r" % (word, heads)
        pos.append(hits[0])
    assert pos == sorted(pos), "sections out of order: %r" % heads


def test_skill_md_keeps_the_red_green_pressure_test_by_skill_type():
    _, body = _frontmatter(SKILL_MD.read_text(encoding="utf-8"))
    m = re.search(r"^## [^\n]*[Tt]est[^\n]*\n(.*?)(?=^## )", body, re.S | re.M)
    assert m, "no testing section"
    section = m.group(1)
    for word in ("RED", "GREEN", "REFACTOR"):
        assert word in section
    for kind in ("Discipline", "Technique", "Pattern", "Reference"):
        assert re.search(r"\*\*%s" % kind, section), kind


def test_skill_md_description_is_what_then_when_within_the_limit():
    meta, body = _frontmatter(SKILL_MD.read_text(encoding="utf-8"))
    desc = meta["description"]
    assert isinstance(desc, str) and len(desc) <= 1024
    what, sep, when = desc.partition("Use when")
    assert sep, "no 'Use when' clause"
    assert what.strip() and not what.lower().startswith("use "), "the what-sentence comes first"
    assert "even if" in when
    assert meta["name"] == NAME
    assert all(isinstance(v, str) for v in meta.get("metadata", {}).values())
    # nothing about "when" left in the body (the description carries it)
    assert not re.search(r"^## [^\n]*(when to use|when it fires)", body, re.I | re.M)


@pytest.mark.parametrize("leak", [
    r"agent-forge", r"vendored/", r"0\.1\.1", r"ADR-\d", r"HyperRelay", r"CLAUDE-CORE",
    r"cognitive group", r"claude-opus", r"Lead Architect", r"\bSprint \d",
])
def test_skill_md_carries_no_project_leakage(leak):
    assert not re.search(leak, SKILL_MD.read_text(encoding="utf-8")), leak


def test_skill_md_points_at_its_own_reference_and_script():
    text = SKILL_MD.read_text(encoding="utf-8")
    assert "`references/eval-format.md`" in text
    assert "`scripts/skill_eval.py`" in text


# ------------------------------------------------------------------ decisions 2 + 5: the eval sets

# ADR-072: the eval-format keys are a closed set, closed by the open Agent Skills evaluation
# format (evals.json case keys; triggers.json query keys); the runner validates the same sets.
EVAL_CASE_KEYS = {"id", "prompt", "expected_output", "files", "assertions"}
TRIGGER_KEYS = {"query", "should_trigger"}
# ADR-072: the standard's six frontmatter keys (tools/skill_lint.py ALLOWED_KEYS is the enforcer).
FRONTMATTER_KEYS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}


def test_skill_md_frontmatter_uses_only_the_standard_keys():
    meta, _ = _frontmatter(SKILL_MD.read_text(encoding="utf-8"))
    assert set(meta) <= FRONTMATTER_KEYS


def test_trigger_set_has_ten_of_each_polarity():
    data = json.loads((SKILL / "evals" / "triggers.json").read_text(encoding="utf-8"))
    assert all(set(q) == TRIGGER_KEYS for q in data)
    pos = [q for q in data if q["should_trigger"] is True]
    neg = [q for q in data if q["should_trigger"] is False]
    assert len(pos) == 10 and len(neg) == 10
    assert len({q["query"] for q in data}) == 20


def test_output_set_has_three_cases_with_real_files_and_an_edge_case():
    data = json.loads((SKILL / "evals" / "evals.json").read_text(encoding="utf-8"))
    assert data["skill_name"] == NAME
    assert len(data["evals"]) == 3
    for case in data["evals"]:
        assert set(case) == EVAL_CASE_KEYS
        for rel in case["files"]:
            assert (SKILL / "evals" / rel).is_file(), rel
    ids = [c["id"] for c in data["evals"]]
    assert "rewrite-flat-skill" in ids and "not-a-skill" in ids


def test_rewrite_fixture_is_the_old_flat_shape_under_80_lines():
    text = (SKILL / "evals" / "files" / "flat-for-rewrite.md").read_text(encoding="utf-8")
    assert text.count("\n") < 80
    assert "version: 1.3" in text            # an unquoted number: the drift the rewrite must fix
    assert "## Changelog" in text            # a changelog tail
    assert "## 1 -- When to use" in text     # "when" left in the body


def test_eval_format_reference_documents_both_files_and_the_workspace():
    text = (SKILL / "references" / "eval-format.md").read_text(encoding="utf-8")
    for word in ("evals.json", "triggers.json", "timing.json", "grading.json", "benchmark.json",
                 "with_skill", "without_skill", "should_trigger", "expected_output", "assertions"):
        assert word in text, word


# ------------------------------------------------------------------ decisions 3 + 4: the runner

se = _load("skill_eval_under_test", SCRIPT)

FAKE_CHILD = r'''
import json, os, sys, time
sys.dont_write_bytecode = True
args = sys.argv[1:]
prompt = args[-1]
def opt(flag):
    return args[args.index(flag) + 1] if flag in args else None
plugin = opt("--plugin-dir")
skills = []
if plugin and os.path.isdir(plugin) and not os.environ.get("FAKE_HIDE"):
    for n in sorted(os.listdir(plugin)):
        if os.path.isfile(os.path.join(plugin, n, "SKILL.md")):
            skills.append("pinpals-skills:" + n)
info = {"argv": args, "env": sorted(os.environ), "cwd": os.getcwd(), "cwd_files": sorted(os.listdir(".")),
        "plugin": plugin,
        "plugin_listing": sorted(os.listdir(plugin)) if plugin and os.path.isdir(plugin) else None,
        "manifest": bool(plugin) and os.path.isfile(os.path.join(plugin, ".claude-plugin", "plugin.json"))}
if "STDIN" in prompt:
    t0 = time.time()
    info["stdin"] = sys.stdin.read()
    info["stdin_secs"] = time.time() - t0
# one file per call: appends from parallel children to one shared file can interleave on Windows
with open(os.path.join(os.environ["FAKE_RECORD"], "%d-%d.json" % (os.getpid(), time.time_ns())),
          "w", encoding="utf-8") as fh:
    fh.write(json.dumps(info))
def emit(ev):
    print(json.dumps(ev), flush=True)
def done(subtype="success", code=0, result="final answer"):
    emit({"type": "result", "subtype": subtype, "is_error": subtype != "success", "duration_ms": 40,
          "result": result, "modelUsage": {"fake": {"inputTokens": 10, "outputTokens": 5,
          "cacheReadInputTokens": 100, "cacheCreationInputTokens": 20}}})
    sys.exit(code)
if "SLEEP" in prompt:
    time.sleep(120)
if "GARBAGE" in prompt:
    print("this is not json")
    sys.exit(1)
emit({"type": "system", "subtype": "init", "skills": skills, "plugins": []})
if prompt.startswith("You grade"):
    done(result=os.environ.get("FAKE_GRADER", ""))
if "RATELIMIT" in prompt:
    done("error_during_execution", 1, result="API Error: rate limit reached")
if "TRIGGER" in prompt:
    emit({"type": "assistant", "message": {"id": "m1", "content": [
        {"type": "tool_use", "id": "t1", "name": "Skill",
         "input": {"skill": os.environ.get("FAKE_SKILL", "pinpals-skills:demo-skill")}}]}})
if "WRITEFILE" in prompt:
    with open("made.txt", "w") as fh:
        fh.write("made")
if "MAXTURNS" in prompt:
    done("error_max_turns", 1)
emit({"type": "assistant", "message": {"id": "m2", "content": [{"type": "text", "text": "ok"}]}})
done()
'''


class Fake:
    def __init__(self, tmp_path, monkeypatch):
        self.script = tmp_path / "fake_claude.py"
        self.script.write_text(FAKE_CHILD, encoding="utf-8")
        self.record = tmp_path / "calls"
        self.record.mkdir()
        monkeypatch.setattr(se, "find_claude", lambda environ=None: [sys.executable, str(self.script)])
        monkeypatch.setenv("FAKE_RECORD", str(self.record))
        monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
        for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "FAKE_HIDE", "FAKE_GRADER"):
            monkeypatch.delenv(name, raising=False)

    def calls(self):
        files = sorted(self.record.iterdir(), key=lambda p: p.stat().st_mtime_ns)
        return [json.loads(p.read_text(encoding="utf-8")) for p in files]


@pytest.fixture
def fake(tmp_path, monkeypatch):
    return Fake(tmp_path, monkeypatch)


def _queries(pos, neg, pos_word="TRIGGER", neg_word=""):
    return ([{"query": "positive %d %s" % (i, pos_word), "should_trigger": True} for i in range(pos)]
            + [{"query": "negative %d %s" % (i, neg_word), "should_trigger": False} for i in range(neg)])


def _set_queries(plugin_root, queries):
    (plugin_root / "demo-skill" / "evals" / "triggers.json").write_text(json.dumps(queries), encoding="utf-8")


@pytest.fixture
def plugin(tmp_path):
    """A skills root with a space in its path: a manifest, the skill under test, and a sibling."""
    root = tmp_path / "skills root"
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text('{"name": "pinpals-skills"}', encoding="utf-8")
    for name in ("demo-skill", "other-skill"):
        (root / name).mkdir()
        (root / name / "SKILL.md").write_text(
            "---\nname: %s\ndescription: Does a thing. Use when a thing.\n---\n\n# %s\n" % (name, name),
            encoding="utf-8")
    skill = root / "demo-skill"
    (skill / "evals" / "files").mkdir(parents=True)
    (skill / "evals" / "files" / "input.txt").write_text("input", encoding="utf-8")
    _set_queries(root, _queries(6, 6))
    (skill / "evals" / "evals.json").write_text(json.dumps({"skill_name": "demo-skill", "evals": [
        {"id": "make", "prompt": "please WRITEFILE", "expected_output": "a file",
         "files": ["files/input.txt"], "assertions": ["made.txt exists"]}]}), encoding="utf-8")
    return root


def _run(plugin_root, tmp_path, *extra, sub="triggers"):
    ws = tmp_path / "ws"
    code = se.main([sub, str(plugin_root / "demo-skill"), "--plugin-dir", str(plugin_root),
                    "--workspace", str(ws)] + list(extra))
    return code, ws


def _out(capsys):
    return json.loads(capsys.readouterr().out)


def _assistant(*parts):
    return {"type": "assistant", "message": {"content": list(parts)}}


def _skill_use(value, tool="Skill"):
    return {"type": "tool_use", "name": tool, "input": {"skill": value}}


# --- counting a trigger, both polarities

def test_triggered_counts_skill_tool_use_naming_the_skill():
    assert se.triggered([_assistant(_skill_use("demo-skill"))], "demo-skill")


def test_triggered_accepts_plugin_prefixed_name_and_rejects_lookalikes():
    assert se.triggered([_assistant(_skill_use("pinpals-skills:demo-skill"))], "demo-skill")
    assert se.triggered([_assistant(_skill_use("any-plugin:demo-skill"))], "demo-skill")
    assert not se.triggered([_assistant(_skill_use("demo-skill-two"))], "demo-skill")
    assert not se.triggered([_assistant(_skill_use("pinpals-skills:not-demo-skill"))], "demo-skill")
    assert not se.triggered([_assistant(_skill_use("xdemo-skill"))], "demo-skill")


def test_triggered_ignores_other_tools_text_and_other_skills():
    assert not se.triggered([_assistant(_skill_use("demo-skill", tool="Read"))], "demo-skill")
    assert not se.triggered([_assistant({"type": "text", "text": "use demo-skill"})], "demo-skill")
    assert not se.triggered([_assistant(_skill_use("other-skill"))], "demo-skill")
    assert not se.triggered([{"type": "user", "message": {"content": [_skill_use("demo-skill")]}}],
                            "demo-skill")


def test_query_passes_rate_threshold_exactly_half_fails_both_polarities():
    assert se.query_passes(0.67, True) and not se.query_passes(0.67, False)
    assert se.query_passes(0.33, False) and not se.query_passes(0.33, True)
    assert not se.query_passes(0.5, True)
    assert not se.query_passes(0.5, False)


def test_triggers_end_to_end_counts_both_polarities(fake, plugin, tmp_path, capsys):
    code, ws = _run(plugin, tmp_path, "--runs", "1", "--jobs", "3")
    out = _out(capsys)
    assert code == 0
    assert out["summary"]["passed"] == 12 and out["summary"]["failed"] == 0
    assert len(fake.calls()) == 12
    rows = {r["query"]: r for r in out["queries"]}
    assert rows["positive 0 TRIGGER"]["rate"] == 1.0 and rows["negative 0 "]["rate"] == 0.0
    saved = json.loads((ws / "demo-skill" / "iteration-1" / "triggers" / "results.json").read_text())
    assert saved["summary"]["passed"] == 12


def test_triggers_rate_over_three_runs(fake, plugin, tmp_path, capsys):
    code, _ = _run(plugin, tmp_path, "--yes")
    out = _out(capsys)
    assert code == 0 and len(fake.calls()) == 36
    assert all(r["runs"] == 3 for r in out["queries"])


def test_triggers_negative_that_triggers_fails_the_run(fake, plugin, tmp_path, capsys):
    _set_queries(plugin, _queries(6, 6, neg_word="TRIGGER"))
    code, _ = _run(plugin, tmp_path, "--runs", "1")
    assert code == 1 and _out(capsys)["summary"]["failed"] == 6


# --- errors: counted as no-trigger, logged, never a crash

def test_errored_run_counts_as_no_trigger_and_is_logged(fake, plugin, tmp_path, capsys):
    qs = _queries(6, 6)
    qs[6]["query"] = "negative GARBAGE"
    _set_queries(plugin, qs)
    code, ws = _run(plugin, tmp_path, "--runs", "1")
    out = _out(capsys)
    assert code == 0 and out["summary"]["errors"] == 1
    row = [r for r in out["queries"] if r["query"] == "negative GARBAGE"][0]
    assert row["errors"] == 1 and row["triggers"] == 0
    log = (ws / "demo-skill" / "iteration-1" / "triggers" / "q07-run1.log").read_text(encoding="utf-8")
    assert log.splitlines()[0] == "exit_code: 1" and "not json" in log


def test_skill_used_then_max_turns_error_counts_as_trigger(fake, plugin, tmp_path, capsys):
    _set_queries(plugin, _queries(6, 6, pos_word="TRIGGER MAXTURNS"))
    code, _ = _run(plugin, tmp_path, "--runs", "1")
    assert code == 0 and _out(capsys)["summary"]["passed"] == 12


def test_error_without_skill_use_counts_as_none(fake, plugin, tmp_path, capsys):
    qs = _queries(6, 6)
    qs[0]["query"] = "positive MAXTURNS"
    _set_queries(plugin, qs)
    code, _ = _run(plugin, tmp_path, "--runs", "1")
    row = [r for r in _out(capsys)["queries"] if r["query"] == "positive MAXTURNS"][0]
    assert code == 1 and row["triggers"] == 0 and row["passed"] is False


def test_timeout_kills_the_child_logs_and_continues(fake, plugin, tmp_path, capsys):
    import time
    qs = _queries(6, 6)
    qs[11]["query"] = "negative SLEEP"
    _set_queries(plugin, qs)
    t0 = time.time()
    code, ws = _run(plugin, tmp_path, "--runs", "1", "--call-timeout", "3")
    assert time.time() - t0 < 60
    out = _out(capsys)
    assert code == 0 and out["summary"]["errors"] == 1
    log = (ws / "demo-skill" / "iteration-1" / "triggers" / "q12-run1.log").read_text(encoding="utf-8")
    assert "timeout" in log


def test_rate_limit_result_is_an_error_logged_and_the_batch_continues(fake, plugin, tmp_path, capsys):
    qs = _queries(6, 6)
    qs[7]["query"] = "negative RATELIMIT"
    _set_queries(plugin, qs)
    code, ws = _run(plugin, tmp_path, "--runs", "1")
    out = _out(capsys)
    assert code == 0 and out["summary"]["errors"] == 1 and len(fake.calls()) == 12
    log = (ws / "demo-skill" / "iteration-1" / "triggers" / "q08-run1.log").read_text(encoding="utf-8")
    assert "rate limit" in log.splitlines()[1]


def test_interrupt_kills_the_child_and_removes_its_folder(fake, plugin, tmp_path, monkeypatch, capsys):
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setattr(se.tempfile, "tempdir", str(temp))
    killed, real_kill, real_popen = [], se.kill_tree, se.subprocess.Popen

    class Interrupted(real_popen):
        fired = []

        def communicate(self, *a, **k):
            if not self.fired:   # only the eval call; taskkill's own run() must still work
                self.fired.append(1)
                raise KeyboardInterrupt
            return super().communicate(*a, **k)

    monkeypatch.setattr(se.subprocess, "Popen", Interrupted)
    monkeypatch.setattr(se, "kill_tree", lambda p: (killed.append(p), real_kill(p)))
    with pytest.raises(KeyboardInterrupt):
        _run(plugin, tmp_path, "--runs", "1")
    assert len(killed) == 1
    assert killed[0].wait(timeout=30) is not None
    assert [p.name for p in temp.iterdir()] == []


def test_build_argv_keeps_a_dash_prompt_from_reading_as_a_flag():
    argv = se.build_argv(["claude"], "m", "medium", 2, "-p is a flag?", None)
    assert argv[-1] == " -p is a flag?" and "--plugin-dir" not in argv
    assert se.build_argv(["claude"], "m", "medium", 2, "plain", "root")[-1] == "plain"


@pytest.mark.parametrize("flag,value", [("--runs", "0"), ("--jobs", "0"), ("--call-timeout", "0")])
def test_out_of_range_numbers_are_refused(fake, plugin, tmp_path, capsys, flag, value):
    code, _ = _run(plugin, tmp_path, flag, value)
    assert code == 2 and fake.calls() == []


def test_child_stdin_is_at_eof_at_once(fake, plugin, tmp_path, capsys):
    qs = _queries(6, 6)
    qs[6]["query"] = "negative STDIN"
    _set_queries(plugin, qs)
    _run(plugin, tmp_path, "--runs", "1", "--call-timeout", "30")
    rec = [c for c in fake.calls() if c["argv"][-1] == "negative STDIN"][0]
    assert rec["stdin"] == "" and rec["stdin_secs"] < 5


# --- the child's environment and isolation

def test_child_env_strips_session_names_and_keeps_pass_through(fake, plugin, tmp_path, monkeypatch, capsys):
    stripped = ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "ANTHROPIC_BASE_URL", "GIT_DIR", "AI_AGENT")
    for name in stripped:
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    _run(plugin, tmp_path, "--runs", "1")
    env = set(fake.calls()[0]["env"])
    for name in stripped:
        assert name not in env
    assert "CLAUDE_CONFIG_DIR" in env and "FAKE_RECORD" in env


def test_child_runs_isolated_in_an_empty_temp_folder_that_is_deleted(fake, plugin, tmp_path, capsys):
    _run(plugin, tmp_path, "--runs", "1")
    first = fake.calls()[0]
    assert first["cwd_files"] == []
    assert not Path(first["cwd"]).exists()
    argv = first["argv"]
    for flag in ("-p", "--verbose", "--strict-mcp-config"):
        assert flag in argv
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    assert argv[argv.index("--setting-sources") + 1] == "project"
    assert argv[argv.index("--model") + 1] == "claude-opus-5-5"
    assert argv[argv.index("--effort") + 1] == "medium"
    assert argv[argv.index("--max-turns") + 1] == "2"
    assert Path(argv[argv.index("--plugin-dir") + 1]).resolve() == plugin.resolve()


def test_api_key_refusal_exit_2_before_any_call(fake, plugin, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    code, _ = _run(plugin, tmp_path, "--runs", "1")
    assert code == 2 and fake.calls() == []
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_missing_claude_is_a_clear_error(fake, plugin, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(se, "find_claude", lambda environ=None: None)
    code, _ = _run(plugin, tmp_path, "--runs", "1")
    assert code == 2 and "claude" in capsys.readouterr().err.lower()


# --- the cost guard: each operand of (calls over --max-runs AND no --yes)

def test_max_runs_refusal_without_yes(fake, plugin, tmp_path, capsys):
    code, _ = _run(plugin, tmp_path, "--runs", "1", "--max-runs", "11")
    assert code == 2 and fake.calls() == []
    assert "--yes" in capsys.readouterr().err


def test_max_runs_over_the_limit_with_yes_runs(fake, plugin, tmp_path, capsys):
    code, _ = _run(plugin, tmp_path, "--runs", "1", "--max-runs", "11", "--yes")
    assert code == 0 and len(fake.calls()) == 12


def test_max_runs_at_the_limit_without_yes_runs(fake, plugin, tmp_path, capsys):
    code, _ = _run(plugin, tmp_path, "--runs", "1", "--max-runs", "12")
    assert code == 0 and len(fake.calls()) == 12


def test_dry_run_prints_planned_calls_and_runs_none(fake, capsys):
    code = se.main(["triggers", str(SKILL), "--dry-run"])
    out = _out(capsys)
    assert code == 0 and out["planned_calls"] == 60 and fake.calls() == []
    code = se.main(["outputs", str(SKILL), "--baseline", "--dry-run"])
    out = _out(capsys)
    assert code == 0 and out["planned_calls"] == 6 and fake.calls() == []


# --- refusals over a bad or missing set

def test_no_evals_folder_exit_1(fake, plugin, tmp_path, capsys):
    import shutil
    shutil.rmtree(plugin / "demo-skill" / "evals")
    code, _ = _run(plugin, tmp_path, "--runs", "1")
    assert code == 1 and "evals" in capsys.readouterr().err


def test_trigger_set_with_fewer_than_6_of_a_polarity_is_refused(fake, plugin, tmp_path, capsys):
    _set_queries(plugin, _queries(6, 5))
    code, _ = _run(plugin, tmp_path, "--runs", "1")
    assert code == 1 and fake.calls() == []
    _set_queries(plugin, _queries(5, 6))
    code, _ = _run(plugin, tmp_path, "--runs", "1")
    assert code == 1 and fake.calls() == []


def test_trigger_set_with_6_of_each_is_accepted(fake, plugin, tmp_path, capsys):
    code, _ = _run(plugin, tmp_path, "--runs", "1")
    assert code == 0


def test_long_query_is_allowed_with_a_warning(fake, plugin, tmp_path, capsys):
    qs = _queries(6, 6)
    qs[6]["query"] = "negative " + "x" * 1001
    _set_queries(plugin, qs)
    code, _ = _run(plugin, tmp_path, "--runs", "1")
    assert code == 0 and "1,000" in capsys.readouterr().err


def test_skill_outside_the_plugin_dir_is_refused(fake, plugin, tmp_path, capsys):
    code = se.main(["triggers", str(plugin / "demo-skill"), "--plugin-dir", str(tmp_path / "elsewhere"),
                    "--workspace", str(tmp_path / "ws"), "--runs", "1"])
    assert code == 2 and fake.calls() == []


def test_plugin_not_loaded_stops_after_the_first_call(fake, plugin, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_HIDE", "1")
    code, _ = _run(plugin, tmp_path, "--runs", "1")
    assert code == 1 and len(fake.calls()) == 1
    assert "not loaded" in capsys.readouterr().err


def test_skill_never_used_across_the_positive_set_is_named_not_a_zero(fake, plugin, tmp_path, capsys):
    _set_queries(plugin, _queries(6, 6, pos_word=""))
    code, _ = _run(plugin, tmp_path, "--runs", "1")
    assert code == 1 and "never" in capsys.readouterr().err


# --- the baseline arm: a temp copy without the skill; the live skill is never touched

def test_baseline_copy_excludes_the_skill_keeps_manifest_and_siblings(fake, plugin, tmp_path, capsys):
    before = sorted(p.relative_to(plugin).as_posix() for p in plugin.rglob("*"))
    code, ws = _run(plugin, tmp_path, "--baseline", sub="outputs")
    assert code == 0
    calls = [c for c in fake.calls() if not c["argv"][-1].startswith("You grade")]
    by_dir = {Path(c["plugin"]).resolve() == plugin.resolve(): c for c in calls}
    base = by_dir[False]
    assert "demo-skill" not in base["plugin_listing"] and "other-skill" in base["plugin_listing"]
    assert base["manifest"] is True and by_dir[True]["manifest"] is True
    assert not Path(base["plugin"]).exists()
    assert sorted(p.relative_to(plugin).as_posix() for p in plugin.rglob("*")) == before


def test_baseline_copy_is_deleted_even_on_an_exception(plugin):
    seen = {}
    with pytest.raises(RuntimeError):
        with se.baseline_plugin_dir(plugin, plugin / "demo-skill") as copy:
            seen["copy"] = copy
            assert (copy / ".claude-plugin" / "plugin.json").is_file()
            raise RuntimeError("boom")
    assert not seen["copy"].exists()
    assert (plugin / "demo-skill" / "SKILL.md").is_file()


# --- workspace layout, timing, grading, benchmark

def test_outputs_workspace_layout_and_timing(fake, plugin, tmp_path, capsys):
    code, ws = _run(plugin, tmp_path, "--baseline", sub="outputs")
    it = ws / "demo-skill" / "iteration-1"
    for arm in ("with_skill", "without_skill"):
        d = it / "eval-make" / arm
        assert json.loads((d / "timing.json").read_text()) == {"total_tokens": 135, "duration_ms": 40}
        assert (d / "outputs" / "made.txt").read_text() == "made"
        assert (d / "outputs" / "input.txt").is_file()
        assert (d / "run.log").read_text(encoding="utf-8").splitlines()[0] == "exit_code: 0"
        assert (d / "raw.jsonl").is_file()
        assert (d / "answer.md").read_text(encoding="utf-8") == "final answer"
    assert (it / "benchmark.json").is_file()


def test_outputs_runs_over_one_use_run_folders(fake, plugin, tmp_path, capsys):
    code, ws = _run(plugin, tmp_path, "--runs", "2", sub="outputs")
    d = ws / "demo-skill" / "iteration-1" / "eval-make" / "with_skill"
    assert (d / "run-1" / "timing.json").is_file() and (d / "run-2" / "timing.json").is_file()


def test_outputs_grading_json_from_a_separate_grader_call(fake, plugin, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_GRADER", 'Here: {"assertions": [{"text": "made.txt exists", '
                       '"passed": true, "evidence": "made.txt: made"}]}')
    code, ws = _run(plugin, tmp_path, sub="outputs")
    g = json.loads((ws / "demo-skill" / "iteration-1" / "eval-make" / "with_skill" / "grading.json").read_text())
    assert g["assertions"] == [{"text": "made.txt exists", "passed": True, "evidence": "made.txt: made"}]
    assert g["pass_rate"] == 1.0
    grader = [c for c in fake.calls() if c["argv"][-1].startswith("You grade")][0]
    assert "--plugin-dir" not in grader["argv"] and "made.txt exists" in grader["argv"][-1]


def test_grader_reply_that_is_not_json_fails_every_assertion(fake, plugin, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_GRADER", "looks fine to me")
    code, ws = _run(plugin, tmp_path, sub="outputs")
    g = json.loads((ws / "demo-skill" / "iteration-1" / "eval-make" / "with_skill" / "grading.json").read_text())
    assert g["pass_rate"] == 0.0 and g["assertions"][0]["passed"] is False


def test_benchmark_arithmetic():
    rows = [
        {"arm": "with_skill", "pass_rate": 1.0, "total_tokens": 100, "duration_ms": 10, "error": None},
        {"arm": "with_skill", "pass_rate": 0.5, "total_tokens": 300, "duration_ms": 30, "error": None},
        {"arm": "without_skill", "pass_rate": 0.25, "total_tokens": 50, "duration_ms": 20, "error": None},
        {"arm": "without_skill", "pass_rate": None, "total_tokens": None, "duration_ms": None,
         "error": "timeout"},
    ]
    b = se.benchmark(rows)
    w, wo = b["arms"]["with_skill"], b["arms"]["without_skill"]
    assert w["runs"] == 2 and w["errors"] == 0 and w["pass_rate_mean"] == 0.75
    assert w["pass_rate_stdev"] == pytest.approx(0.353553, rel=1e-4)
    assert w["tokens_mean"] == 200 and w["duration_ms_mean"] == 20
    assert wo["runs"] == 2 and wo["errors"] == 1 and wo["pass_rate_mean"] == 0.25
    assert b["delta"] == {"pass_rate_mean": 0.5, "tokens_mean": 150, "duration_ms_mean": 0}
    assert se.benchmark(rows[:2])["delta"] is None


def test_next_iteration_never_overwrites(tmp_path):
    first = se.next_iteration(tmp_path, "demo-skill")
    second = se.next_iteration(tmp_path, "demo-skill")
    assert first.name == "iteration-1" and second.name == "iteration-2"
    assert first.is_dir() and second.is_dir()


def test_usage_reader_sums_model_usage_and_reads_duration():
    events = [{"type": "result", "duration_ms": 77, "modelUsage": {
        "a": {"inputTokens": 1, "outputTokens": 2, "cacheReadInputTokens": 3, "cacheCreationInputTokens": 4},
        "b": {"inputTokens": 10}}}]
    assert se.usage_of(events) == {"total_tokens": 20, "duration_ms": 77}
    assert se.usage_of([]) == {"total_tokens": None, "duration_ms": None}


def test_workspace_root_for_this_repo_is_gitignored():
    path = "docs/superpowers/working-context/skill-evals/universal-skill-authoring/iteration-1/x.json"
    r = subprocess.run(["git", "check-ignore", "-q", path], cwd=str(REPO))
    assert r.returncode == 0


# --- the trigger calls' tool set (skills-dispatch-a fold 2: tool definitions were the removable
# share of every trigger call's input; measured 73K -> 38K tokens per call on a 2-query sample)

def _tools_args(call):
    return [a for a in call["argv"] if a == "--tools" or a.startswith("--tools=")]


def test_trigger_calls_offer_only_the_core_tools_by_default(fake, plugin, tmp_path, capsys):
    code, _ = _run(plugin, tmp_path, "--runs", "1")
    assert code == 0
    for call in fake.calls():
        assert _tools_args(call) == ["--tools=" + ",".join(se.TRIGGER_TOOLS)]
        assert "Skill" in se.TRIGGER_TOOLS
        assert call["argv"][-1].startswith(("positive", "negative"))   # the prompt is still last


def test_trigger_tools_all_passes_no_tools_flag(fake, plugin, tmp_path, capsys):
    code, _ = _run(plugin, tmp_path, "--runs", "1", "--tools", "all")
    assert code == 0
    assert all(_tools_args(c) == [] for c in fake.calls())


def test_trigger_tools_custom_list_is_passed_as_one_argument(fake, plugin, tmp_path, capsys):
    code, _ = _run(plugin, tmp_path, "--runs", "1", "--tools", "Skill,Read")
    assert code == 0
    assert all(_tools_args(c) == ["--tools=Skill,Read"] for c in fake.calls())


def test_trigger_tools_without_skill_is_refused_before_any_call(fake, plugin, tmp_path, capsys):
    code, _ = _run(plugin, tmp_path, "--runs", "1", "--tools", "Read,Grep")
    assert code == 2 and fake.calls() == []


def test_output_calls_keep_the_full_tool_set(fake, plugin, tmp_path, capsys):
    code, _ = _run(plugin, tmp_path, sub="outputs")
    assert code == 0
    assert fake.calls() and all(_tools_args(c) == [] for c in fake.calls())


def test_trigger_dry_run_shows_the_tools_flag(fake, plugin, capsys):
    code = se.main(["triggers", str(plugin / "demo-skill"), "--plugin-dir", str(plugin), "--dry-run"])
    assert code == 0
    cmds = _out(capsys)["commands"]
    assert all("--tools=" + ",".join(se.TRIGGER_TOOLS) in c for c in cmds)


def test_trigger_module_stays_under_the_700_line_limit():
    path = SCRIPT.parent / "skill_eval_triggers.py"
    assert path.read_text(encoding="utf-8").count("\n") < 700


def test_default_plugin_dir_is_two_parents_up_from_the_script():
    assert se.DEFAULT_PLUGIN_DIR == ROOT.resolve()


def test_help_exits_0():
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run([sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True, env=env)
    assert r.returncode == 0 and "triggers" in r.stdout and "outputs" in r.stdout


def test_runner_stays_under_the_700_line_limit():
    assert SCRIPT.read_text(encoding="utf-8").count("\n") < 700


def test_every_file_in_the_skill_is_ascii():
    for path in SKILL.rglob("*"):
        if path.is_file():
            assert all(b < 128 for b in path.read_bytes()), path


def test_zz_no_bytecode_left_under_the_skill():
    """Runs last in this file: nothing above may have dropped a __pycache__ inside the skill."""
    assert not list(SKILL.rglob("__pycache__"))
