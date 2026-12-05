"""liveout part a -- every shell command carries a one-line label of what it does.

Plan: docs/PLANS/ide-product/2026-11-26-liveout-every-command-says-what-it-does-and-shows-output-live.md
(Part a, A1-A6, and its Inputs table). Dispatch: docs/superpowers/dispatch-queue/2026-11-26-liveout-a-implement.md

Three groups:

* The tools (A1, A2): ``bash`` and ``powershell`` take a ``description`` the model fills
  with one plain line; the tool text asks for it and no longer asks for the reply to
  explain each command; the time-limit sentence is built from the person's TimeoutEntry,
  never a typed number. The label never reaches the shell, the A3 reviewer, or the
  dispatcher's refusal path.
* The providers (A6): every bridge's tool conversion carries the same ``required`` entry
  through, and none turns on strict mode (which is the only way a provider would reject
  a call that leaves a ``required`` field out).
* The page (A3-A5): tests/test_liveout_a_card.js, run here under node so this one check
  line covers the cards. A missing node is a FAILURE, not a skip.
"""
import hashlib
import json
import os
import re
import types
import shutil
import subprocess
from pathlib import Path

import pytest

from server.engine_rebuild import timeout_config as tc
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools import bash_tool as bash_mod
from server.engine_rebuild.tools import powershell_tool as ps_mod
from server.engine_rebuild.tools.bash_tool import BashTool
from server.engine_rebuild.tools.powershell_tool import PowerShellTool

REPO_ROOT = Path(__file__).resolve().parent.parent
CARD_TEST = REPO_ROOT / "tests" / "test_liveout_a_card.js"
# The page tests written for part a (tests/test_liveout_a_card.js); fewer ran = some were lost.
MIN_CARD_TESTS = 26

SHELL_TOOLS = [("bash", BashTool, bash_mod), ("powershell", PowerShellTool, ps_mod)]


def _ctx(tmp_path):
    return ToolContext(session_id="", agent_id="a", working_dir=str(tmp_path))


# ---------------------------------------------------------------------------
# A1 -- the schema
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key,cls,_mod", SHELL_TOOLS)
def test_lo_schema_has_a_required_string_description(key, cls, _mod):
    schema = cls().input_schema()
    prop = schema["properties"].get("description")
    assert prop is not None, f"{key}: no description property"
    assert prop["type"] == "string"
    assert "description" in schema["required"]
    # the command stays required beside it -- the label never replaces it
    assert "command" in schema["required"]
    # the schema's own words ask for the same one line the tool text does
    assert "5 to 12 words" in prop["description"]


@pytest.mark.parametrize("key,cls,_mod", SHELL_TOOLS)
def test_lo_text_asks_for_one_plain_line_with_the_two_examples(key, cls, _mod):
    text = cls().description()
    assert "description" in text
    assert "5 to 12 words" in text
    assert "Find how the relay loads its config" in text
    assert "Run the parser tests after the fix" in text
    assert "no command syntax" in text.lower()
    assert text.isascii()


@pytest.mark.parametrize("key,cls,_mod", SHELL_TOOLS)
def test_lo_text_drops_reply_explain(key, cls, _mod):
    text = cls().description()
    assert "say in the reply what it does and why" not in text
    assert "in the reply" not in text


@pytest.mark.parametrize("key,cls,mod", SHELL_TOOLS)
def test_lo_time_text_from_timeout_entry(key, cls, mod, monkeypatch):
    monkeypatch.setattr(tc, "_STATED", {})        # shellrecord caches the stated limit; an earlier test may have filled it
    shipped = tc.entry_for(key).default_timeout_seconds
    text = cls().description()
    assert f"{int(shipped)}s" in text, text
    assert "120s" not in text                     # the old, wrong number
    assert "setting" in text.lower()              # it is the person's to change
    # moving the registry row moves the sentence: the number is read, never typed
    moved = tc.TimeoutEntry(key=key, label="x", help_text="x",
                            default_timeout_seconds=777, tier=1)
    monkeypatch.setitem(tc._ENTRIES_BY_KEY, key, moved)
    assert "777s" in cls().description()
    assert f"{int(shipped)}s" not in cls().description()


@pytest.mark.parametrize("key,cls,mod", SHELL_TOOLS)
def test_lo_no_typed_time_limit_in_the_tool_file(key, cls, mod):
    src = Path(mod.__file__).read_text(encoding="utf-8")
    code = "\n".join(line for line in src.splitlines() if not line.lstrip().startswith("#"))
    assert not re.search(r"\b(120|180)\s*s\b", code), f"{key}: a typed time limit is back"


# ---------------------------------------------------------------------------
# A1 -- the label never decides anything
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key,cls,_mod", SHELL_TOOLS)
@pytest.mark.parametrize("label", [None, "", "   ", 42, {"a": 1}, "x" * 5000, "Run tests"])
def test_lo_validate_never_refuses_for_the_label(key, cls, _mod, label, tmp_path):
    params = {"command": "echo hi"}
    if label is not None:
        params["description"] = label
    assert cls().validate(params, _ctx(tmp_path)).result is True


@pytest.mark.parametrize("key,cls,_mod", SHELL_TOOLS)
def test_lo_validate_still_refuses_a_missing_command(key, cls, _mod, tmp_path):
    # the neighbour: the guard on the command is untouched by the label
    assert cls().validate({"description": "List the files"}, _ctx(tmp_path)).result is False


def _argv_reaching_the_os(monkeypatch, mod, tool, params, tmp_path):
    seen = {}

    class _Stop(Exception):
        pass

    def _fake_run(argv, **kwargs):
        seen["argv"] = list(argv)
        seen["kwargs"] = {k: v for k, v in kwargs.items() if k != "env"}
        raise _Stop()

    monkeypatch.setattr(mod, "run_command", _fake_run)
    if mod is ps_mod:
        monkeypatch.setattr(mod, "_pwsh_executable", lambda: "pwsh")
    else:
        monkeypatch.setattr(mod, "get_stoppable_bash_argv",
                            lambda command: (["bash", "-c", command], None))
    with pytest.raises(_Stop):
        tool.execute(dict(params), _ctx(tmp_path))
    return seen


@pytest.mark.parametrize("key,cls,mod", SHELL_TOOLS)
def test_lo_label_never_reaches_the_shell(key, cls, mod, monkeypatch, tmp_path):
    marker = "LABEL-MARKER-do-not-run"
    with_label = _argv_reaching_the_os(monkeypatch, mod, cls(),
                                       {"command": "echo hi", "description": marker}, tmp_path)
    without = _argv_reaching_the_os(monkeypatch, mod, cls(), {"command": "echo hi"}, tmp_path)
    assert with_label["argv"] == without["argv"]
    assert with_label["kwargs"] == without["kwargs"]
    assert marker not in " ".join(with_label["argv"])


@pytest.mark.parametrize("key", ["bash", "powershell"])
def test_lo_label_never_reaches_the_a3_reviewer(key):
    from server.engine_rebuild.confinement.a3_client import extract_reviewable_source
    got = extract_reviewable_source(key, {"command": "rm -rf build",
                                          "description": "List the files"})
    assert got == "rm -rf build"
    # with no command, the label is still not what the reviewer is shown
    assert extract_reviewable_source(key, {"description": "List the files"}) == ""


def test_lo_classifier_and_reviewer_sources_never_read_the_label():
    for rel in ("server/engine_rebuild/bash_command_classifier.py",
                "server/engine_rebuild/confinement/a3_client.py"):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert '"description"' not in src and "'description'" not in src, rel


# ---------------------------------------------------------------------------
# A6 -- one schema for every provider
# ---------------------------------------------------------------------------

def _engine_spec(tool):
    return {"name": tool.name, "description": tool.description(),
            "input_schema": tool.input_schema()}


def _params_per_provider(spec):
    from server.engine_rebuild import (deepseek_stream, google_stream, openai_stream,
                                       responses_stream_tools, vertex_stream, xai_stream)
    out = {"anthropic": spec["input_schema"]}       # anthropic_stream passes enabled_tools as-is
    out["openai"] = openai_stream._translate_tools((spec,))[0]["function"]["parameters"]
    out["deepseek"] = deepseek_stream._translate_tools((spec,))[0]["function"]["parameters"]
    out["xai"] = xai_stream._translate_tools((spec,))[0]["function"]["parameters"]
    resp = responses_stream_tools._translate_tools_responses(
        responses_stream_tools._engine_tools_to_cc((spec,)))[0]
    assert resp["strict"] is False, "Responses strict mode would make 'required' binding"
    out["openai-responses"] = resp["parameters"]
    out["gemini"] = google_stream._gemini_safe_schema(spec["input_schema"])
    out["vertex"] = vertex_stream._translate_tools_rest((spec,))[0]["functionDeclarations"][0]["parameters"]
    return out


@pytest.mark.parametrize("key,cls,_mod", SHELL_TOOLS)
def test_lo_every_provider_gets_the_same_schema(key, cls, _mod):
    for provider, params in _params_per_provider(_engine_spec(cls())).items():
        assert "description" in params["properties"], provider
        assert params["required"] == ["command", "description"], provider
        assert "strict" not in params, provider


def test_lo_no_bridge_turns_on_strict_tool_mode():
    for rel in ("openai_stream.py", "deepseek_stream.py", "xai_stream.py",
                "anthropic_stream.py", "google_stream.py", "vertex_stream.py"):
        src = (REPO_ROOT / "server" / "engine_rebuild" / rel).read_text(encoding="utf-8")
        assert not re.search(r"[\"']strict[\"']\s*:\s*True", src), rel


# ---------------------------------------------------------------------------
# fix 1 -- the model's label never decides whether a permission matches
# (dispatch 2026-11-26-liveout-a-fix1-implement.md). The Recently Blocked one-shot
# pass and the denial count key on the action fingerprint; the label is the model's
# own words about the action, not the action, so it is dropped before hashing --
# read from each tool's own `display_only_params` declaration, never a name list.
# ---------------------------------------------------------------------------

def _old_fingerprint(tool_name, params):
    """The fingerprint exactly as it was before fix 1 -- the oracle for 'unchanged'."""
    try:
        payload = json.dumps({"tool": tool_name, "params": params}, sort_keys=True, default=str)
    except Exception:
        payload = f"{tool_name}::{repr(params)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


_SID = "liveout-fix1"
_RELABELS = ["Remove old build output", "", "   ", 42, None, {"a": 1}, ["x"], "<b>x</b>", "w " * 3000]
_NO_LABEL = object()


def _with_label(command, label):
    params = {"command": command}
    if label is not _NO_LABEL:
        params["description"] = label
    return params


def _blocked_and_approved(tool, params):
    from server.engine_rebuild.confinement import auto_blocked
    entry = auto_blocked.record_block(_SID, tool, params, reason="the reviewer said no")
    ok, _ = auto_blocked.approve(_SID, entry.id)
    assert ok
    return auto_blocked


@pytest.fixture
def _clean_blocks():
    from server.engine_rebuild.confinement import auto_blocked
    auto_blocked._reset_for_tests(_SID)
    yield
    auto_blocked._reset_for_tests(_SID)


@pytest.mark.parametrize("key,cls,_mod", SHELL_TOOLS)
@pytest.mark.parametrize("relabel", _RELABELS + [_NO_LABEL], ids=lambda v: (
    "missing" if v is _NO_LABEL else type(v).__name__ + str(len(str(v)))))
def test_lo_fix_relabel_still_matches(key, cls, _mod, relabel, _clean_blocks):
    from server.engine_rebuild.permission_engine import _fingerprint
    first = _with_label("rm -rf build", "Clean the build folder")
    again = _with_label("rm -rf build", relabel)
    assert _fingerprint(key, first) == _fingerprint(key, again)
    ab = _blocked_and_approved(key, first)
    assert ab.has_pass(_SID, key, again)
    assert ab.consume_pass(_SID, key, again), "the person's approval did nothing"
    # one-shot still: the pass is gone once used, whatever the label
    assert not ab.consume_pass(_SID, key, first)


@pytest.mark.parametrize("key,cls,_mod", SHELL_TOOLS)
def test_lo_fix_other_command_never_matches(key, cls, _mod, _clean_blocks):
    from server.engine_rebuild.permission_engine import _fingerprint
    approved = _with_label("rm -rf build", "Clean the build folder")
    ab = _blocked_and_approved(key, approved)
    for other in ("rm -rf /", "rm -rf build ", "RM -RF build"):
        same_label = _with_label(other, "Clean the build folder")
        assert _fingerprint(key, same_label) != _fingerprint(key, approved), other
        assert not ab.consume_pass(_SID, key, same_label), f"{other!r} used a pass for another command"
    # another tool with the same command and label is another action
    twin = "powershell" if key == "bash" else "bash"
    assert not ab.consume_pass(_SID, twin, approved)
    # other inputs still count: a different time limit is a different action
    assert not ab.consume_pass(_SID, key, dict(approved, timeout_sec=999))
    # and the pass was never spent by any of those
    assert ab.consume_pass(_SID, key, approved)


@pytest.mark.parametrize("key,cls,_mod", SHELL_TOOLS)
def test_lo_fix_denial_counts_once(key, cls, _mod):
    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
    eng = PermissionEngine(SessionPermConfig(working_dir="."))
    eng.record_denial(key, _with_label("rm -rf build", "Clean the build folder"))
    eng.record_denial(key, _with_label("rm -rf build", "Remove old build output"))
    eng.record_denial(key, _with_label("rm -rf build", _NO_LABEL))
    assert eng.get_denial_count() == 1, "one action counted as several"
    eng.record_denial(key, _with_label("rm -rf dist", "Clean the build folder"))
    assert eng.get_denial_count() == 2


def test_lo_fix_undeclared_tool_unchanged():
    from server.engine_rebuild.permission_engine import _fingerprint
    # a tool with no declaration: byte-identical to before, and its `description` counts
    for tool, params in (("task_create", {"subject": "s", "description": "a"}),
                         ("write_file", {"path": "a.txt", "content": "x"}),
                         ("mcp__x__y", {"description": "the payload itself"})):
        assert _fingerprint(tool, params) == _old_fingerprint(tool, params), tool
    assert (_fingerprint("task_create", {"description": "a"})
            != _fingerprint("task_create", {"description": "b"}))
    # an old saved block from before the label existed keeps matching
    for key in ("bash", "powershell"):
        old = {"command": "rm -rf build", "timeout_sec": 30}
        assert _fingerprint(key, old) == _old_fingerprint(key, old), key
    # params that cannot be serialized (mixed key types): the label is still dropped,
    # and an undeclared tool falls back exactly as before
    odd = {1: "x", "command": "ls"}
    assert _fingerprint("bash", dict(odd, description="a")) == _fingerprint("bash", dict(odd, description="b"))
    assert _fingerprint("bash", odd) == _old_fingerprint("bash", odd)
    assert _fingerprint("task_create", odd) == _old_fingerprint("task_create", odd)
    # a non-dict never raises (callers pass {} for it, but the function holds on its own)
    assert _fingerprint("bash", None) == _old_fingerprint("bash", None)


def test_lo_fix_declaration_comes_from_each_tool():
    """The engine's display-only map is DERIVED from the tools' own declarations, so a
    future tool's label field is covered by declaring it; a declared field is always one
    the tool's schema has, and never the field the decision reads."""
    from server.engine_rebuild import action_fingerprint, permission_engine
    from server.engine_rebuild import tools as pkg
    from server.engine_rebuild.action_fingerprint import _display_only_map
    from server.engine_rebuild.confinement import auto_blocked
    # one fingerprint everywhere: the engine's name and the Recently Blocked path are the same function
    assert permission_engine._fingerprint is action_fingerprint._fingerprint
    assert (auto_blocked.action_fingerprint("bash", {"command": "ls", "description": "a"})
            == action_fingerprint._fingerprint("bash", {"command": "ls"}))
    assert BashTool.display_only_params == ("description",)
    assert PowerShellTool.display_only_params == ("description",)
    derived = _display_only_map(pkg)
    assert derived == {"bash": frozenset({"description"}), "powershell": frozenset({"description"})}
    for name in pkg.__all__:
        cls = getattr(pkg, name)
        declared = tuple(getattr(cls, "display_only_params", ()) or ())
        if not declared:
            continue
        tool = cls()
        props = tool.input_schema().get("properties", {})
        assert set(declared) <= set(props), name
        assert not set(declared) & ({"command", "cmd", "code"} | set(tool.path_params())), name

    # a future tool that declares its own label field is covered with no engine edit
    class _Future:
        display_only_params = ("note",)

        @property
        def name(self):
            return "future_tool"

    class _Odd:                       # a broken declaration is ignored, never a crash
        display_only_params = 7

        @property
        def name(self):
            return "odd_tool"

    class _Boom:                      # a tool that cannot be built is skipped
        display_only_params = ("x",)

        def __init__(self):
            raise RuntimeError("no")

    fake = types.SimpleNamespace(__all__=["_Future", "_Odd", "_Boom", "missing"],
                                 _Future=_Future, _Odd=_Odd, _Boom=_Boom)
    assert _display_only_map(fake) == {"future_tool": frozenset({"note"})}


def test_lo_fix_no_label_call_runs_through_the_real_dispatcher(tmp_path):
    """NIT-3: a bash call WITHOUT `description` goes through dispatch_tool_use and runs --
    the dispatcher never refuses it for the label it left out."""
    import asyncio

    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
    from server.engine_rebuild.stream_events import ToolUseBlock
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    tool = BashTool()
    registry = {tool.name: tool}
    perm = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path), yolo_mode=True,
                                              allowed_tool_ids=frozenset(registry)))
    for i, params in enumerate(({"command": "echo liveout-fix1"},
                                {"command": "echo liveout-fix1", "description": 42})):
        tid = f"tu-lo-fix-{i}"
        block, _ = asyncio.run(dispatch_tool_use(
            ToolUseBlock(tool_use_id=tid, name="bash", input=params),
            ToolContext(session_id="", agent_id="a", working_dir=str(tmp_path), tool_use_id=tid),
            registry, perm, approved_ids={tid}))
        assert block.is_error is False, block.content
        assert "liveout-fix1" in str(block.content), block.content


def test_lo_fix_stopped_prefix_is_the_servers_words():
    """NIT-2: the card's STOPPED_PREFIX is how tools/stoppable.py's command_result opens a
    person's Stop -- both Stop messages -- and never how a time limit or a done run opens."""
    from server.engine_rebuild.tools.stoppable import CommandRun, command_result
    src = (REPO_ROOT / "js" / "components" / "tool-card-title.js").read_text(encoding="utf-8")
    m = re.search(r"^const STOPPED_PREFIX = '([^']+)';", src, flags=re.M)
    assert m, "STOPPED_PREFIX is gone from tool-card-title.js"
    prefix = m.group(1)
    for run in (CommandRun(stopped=True, started=False), CommandRun(stopped=True, started=True)):
        assert command_result(run, what="bash command", timeout=180).content.startswith(prefix)
    for run in (CommandRun(timed_out=True), CommandRun(returncode=0), CommandRun(returncode=1)):
        assert not command_result(run, what="bash command", timeout=180).content.startswith(prefix)


# ---------------------------------------------------------------------------
# A3-A5 -- the page: wired, then run under node
# ---------------------------------------------------------------------------

def test_lo_title_module_is_loaded_before_the_card():
    app = (REPO_ROOT / "js" / "app.js").read_text(encoding="utf-8")
    title_at = app.find("import './components/tool-card-title.js';")
    card_at = app.find("import './components/tool-result-card.js';")
    assert title_at != -1, "tool-card-title.js is never loaded: an orphan module"
    assert card_at != -1 and title_at < card_at


def test_lo_only_the_live_tool_use_mount_claims_a_start_time():
    """The live tool_use handler knows the call just began; a history remount (a reloaded
    page) does not, so it passes no start time and its running card shows no timer."""
    live = (REPO_ROOT / "js" / "features" / "streaming" / "handlers" / "tool-execution.js").read_text(encoding="utf-8")
    mount = live.split("mountToolResultCard(state.contentDiv, {", 1)[1].split("});", 1)[0]
    assert "startedAt: Date.now()" in mount
    poller = (REPO_ROOT / "js" / "features" / "history-poller.js").read_text(encoding="utf-8")
    remount = poller.split("mountToolResultCard(anchor.parentNode, {", 1)[1].split("});", 1)[0]
    assert "startedAt" not in remount

def _node():
    node = shutil.which("node")
    assert node, ("node is not on PATH, so the command card is never executed by anything. "
                  "Install Node and re-run; this is not a skip.")
    return node


def test_lo_the_cards_pass_under_node():
    assert CARD_TEST.exists(), "the card test is missing: %s" % CARD_TEST
    done = subprocess.run([_node(), "--test", str(CARD_TEST)], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300, cwd=str(REPO_ROOT),
                          env=dict(os.environ))
    out = done.stdout + done.stderr
    failing = re.findall(r"^not ok \d+ - (.*)$", out, flags=re.M)
    assert done.returncode == 0, "node --test failed: %s\n%s" % (failing, out[-4000:])
    passed = re.search(r"^# pass (\d+)$", out, flags=re.M)
    assert passed and int(passed.group(1)) >= MIN_CARD_TESTS, out[-2000:]
    assert re.search(r"^# fail 0$", out, flags=re.M), out[-2000:]
    assert re.search(r"^# skipped 0$", out, flags=re.M), "a card test was skipped:\n" + out[-2000:]


def test_lo_fix_review_nits_exact_name_and_no_empty_cache(monkeypatch):
    """Review nits folded at the land (SUPERVISOR): the display-only map is keyed on the
    tool's exact name, so a differently cased name is another tool and drops nothing; and
    an empty map (a half-imported tools package) is never cached."""
    from server.engine_rebuild import action_fingerprint as af
    labelled = {"command": "ls", "description": "list it"}
    bare = {"command": "ls"}
    assert af._fingerprint("bash", labelled) == af._fingerprint("bash", bare)
    # another tool named "Bash" keeps its description in the hash
    assert af._fingerprint("Bash", labelled) != af._fingerprint("Bash", bare)
    assert af._display_only_fields("BASH") == frozenset()
    # an empty map is not kept: the next call reads the tools again
    monkeypatch.setattr(af, "_DISPLAY_ONLY", None)
    monkeypatch.setattr(af, "_display_only_map", lambda pkg: {})
    assert af._display_only_fields("bash") == frozenset()
    assert af._DISPLAY_ONLY is None
    monkeypatch.setattr(af, "_display_only_map",
                        lambda pkg: {"bash": frozenset({"description"})})
    assert af._display_only_fields("bash") == frozenset({"description"})
    assert af._DISPLAY_ONLY == {"bash": frozenset({"description"})}
