"""resultorder -- a long result is kept whole, and a cut says so.

Plan: docs/PLANS/ide-product/2026-11-19-resultorder-a-long-result-is-kept-whole-and-a-cut-says-so.md

What the model reads is either the whole result, or a text that says plainly
what is missing and how to get it:
  O1 the dispatcher stores the WHOLE result before any cut (result_show);
  O2 a cut keeps the head and the tail around one marker line;
  O3 an error over the limit is shown head-and-tail and stored whole;
  O4 a stored result gets a short handle ("r1") every model can name;
  O5 a timed-out command returns what it printed;
  O6 a command's output never fails to decode;
  O7 the output reader keeps at most the first and last KEEP_BYTES per stream.

Temp folders only; every child process is a short local Python.
"""
from __future__ import annotations

import asyncio
import re
import sys
import tempfile
import threading
import tracemalloc
import types
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from server.engine_rebuild import result_show
from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
from server.engine_rebuild.stream_events import ToolResultBlock, ToolUseBlock
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
from server.engine_rebuild.tool_result_storage import ToolResultStorage
from server.engine_rebuild.tools import stoppable
from server.engine_rebuild.tools.result_fetch import ResultFetchTool
from server.engine_rebuild.turn_budget import TurnBudget, apply_turn_budget

_MARKER = re.compile(r"\[\.\.\. (\d+) characters cut from the middle")
_SESSION = "resultorder-session"


# -- helpers ------------------------------------------------------------------

def _storage(root: Path | None = None) -> ToolResultStorage:
    return ToolResultStorage(root or Path(tempfile.mkdtemp(prefix="resultorder_")) / "results")


def _ctx(storage, session: str = _SESSION, cancel=None, working_dir: str = ".") -> ToolContext:
    return ToolContext(session_id=session, agent_id="resultorder-agent",
                       working_dir=working_dir, result_storage=storage, cancel=cancel)


class _FixedTool(BaseTool):
    """Returns one fixed body; the knobs are the class attributes under test."""

    def __init__(self, body: str, *, is_error: bool = False, offload: bool = True,
                 name: str = "fixed_tool") -> None:
        self._body, self._is_error, self._name = body, is_error, name
        self.allow_offload = offload

    @property
    def name(self) -> str:
        return self._name

    def description(self) -> str:
        return "returns a fixed body"

    def input_schema(self) -> dict:
        return {"type": "object", "properties": {}}

    def validate(self, params, ctx) -> ValidationResult:
        return ValidationResult.ok()

    def execute(self, params, ctx) -> ToolResult:
        return ToolResult(content=self._body, is_error=self._is_error)


class _CommandTool(_FixedTool):
    """Runs a real short Python child through the shell tools' own runner."""

    def __init__(self, code: str) -> None:
        super().__init__("", name="command_tool")
        self._code = code

    def execute(self, params, ctx) -> ToolResult:
        run = stoppable.run_command([sys.executable, "-c", self._code], cwd=ctx.working_dir,
                                    env=None, timeout=30, cancel=ctx.cancel)
        return stoppable.command_result(run, what="test command", timeout=30)


class _RaisingStorage(ToolResultStorage):
    def store_result(self, session_id, tool_use_id, content):  # noqa: ARG002
        raise OSError("the disk said no")


def _dispatch(tool: BaseTool, storage, tool_use_id: str = "tu-ro-1", params: dict | None = None,
              session: str = _SESSION, extra: dict | None = None):
    fetch = ResultFetchTool()
    registry = {tool.name: tool, fetch.name: fetch, **(extra or {})}
    perm = PermissionEngine(SessionPermConfig(
        working_dir=".", yolo_mode=True, allowed_tool_ids=frozenset(registry.keys())))
    return asyncio.run(dispatch_tool_use(
        ToolUseBlock(tool_use_id=tool_use_id, name=tool.name, input=params or {}),
        _ctx(storage, session), registry, perm, storage=storage))


def _fetch(storage, key: str, session: str = _SESSION, **more):
    params = {"handle": key, **more}
    return ResultFetchTool().execute(params, _ctx(storage, session))


def _ends(n_head: int, n_mid: int, n_tail: int) -> str:
    return "HEAD-START" + "h" * n_head + "m" * n_mid + "t" * n_tail + "TAIL-END"


def _assert_cut(text: str, original: str, limit: int) -> int:
    """A cut text: within the limit, both ends kept, one true marker line."""
    assert len(text) <= limit
    assert text.startswith("HEAD-START") and text.endswith("TAIL-END")
    found = _MARKER.findall(text)
    assert len(found) == 1, found
    marker_line = next(line for line in text.split("\n") if _MARKER.search(line))
    kept = len(text) - len(marker_line) - 2
    assert int(found[0]) == len(original) - kept, "the marker counts what was cut"
    return int(found[0])


# =============================================================================
# O1-O3: the dispatcher stores first, then shows
# =============================================================================

def test_no_store_cut_says_so():
    body = _ends(30_000, 10_000, 30_000)
    block, _ = _dispatch(_FixedTool(body), storage=None)
    assert not block.is_error and block.storage_ref is None
    _assert_cut(block.content, body, 50_000)
    assert "result_fetch" not in block.content, "no store, so no handle is named"


def test_store_failure_still_shows_both_ends():
    body = _ends(30_000, 10_000, 30_000)
    root = Path(tempfile.mkdtemp(prefix="resultorder_raise_"))
    block, log = _dispatch(_FixedTool(body), storage=_RaisingStorage(root))
    assert not block.is_error and log.error_reason is None and block.storage_ref is None
    _assert_cut(block.content, body, 50_000)
    assert "result_fetch" not in block.content


def test_an_empty_result_is_unchanged():
    block, _ = _dispatch(_FixedTool(""), storage=_storage())
    assert block.content == "" and block.storage_ref is None and not block.is_error


def test_a_long_result_is_stored_whole():
    body = _ends(60_000, 0, 60_000)
    st = _storage()
    block, _ = _dispatch(_FixedTool(body), storage=st)
    ref = block.storage_ref
    assert ref is not None and ref.char_count == len(body) == 120_018
    assert st.load_by_ids(_SESSION, "tu-ro-1") == body, "the WHOLE body is stored"
    page = _fetch(st, ref.handle)
    assert not page.is_error
    assert f"of {len(body)};" in page.content, page.content[:200]


def test_over_the_store_ceiling_says_so():
    ceiling = result_show.STORE_CEILING
    assert ceiling == 2_000_000
    body = _ends(1_200_000, 600_000, 1_200_000)
    st = _storage()
    block, _ = _dispatch(_FixedTool(body), storage=st)
    ref = block.storage_ref
    assert ref is not None and ref.dropped_chars > 0
    stored = st.load_by_ids(_SESSION, "tu-ro-1")
    half = ceiling // 2
    assert stored.startswith(body[:half]) and stored.endswith(body[-half:])
    dropped = int(_MARKER.findall(stored)[0])
    assert dropped == len(body) - 2 * half == ref.dropped_chars
    assert "nothing was lost" not in block.content
    assert "were not kept" in block.content and f"{dropped}" in block.content
    assert ref.handle in block.content


def test_the_limit_edge():
    exact = _FixedTool("x" * 50_000)
    block, _ = _dispatch(exact, storage=None)
    assert block.content == "x" * 50_000, "exactly at the limit is shown as it is"
    body = _ends(25_000, 0, 24_983)            # 50,001 characters: one over
    assert len(body) == 50_001
    block, _ = _dispatch(_FixedTool(body), storage=None)
    assert _assert_cut(block.content, body, 50_000) >= 1
    # The tool base's own cut is the same cut (truncated stays true).
    cut = _FixedTool(body)._enforce_result_limit(ToolResult(content=body))
    assert cut.truncated and _MARKER.search(cut.content) and len(cut.content) <= 50_000


def test_an_opted_out_tool_is_cut_not_stored():
    from server.engine_rebuild.tools.file_read import FileReadTool
    from server.engine_rebuild.tools.web_search import WebSearchTool
    for cls in (FileReadTool, WebSearchTool, ResultFetchTool):
        assert cls.allow_offload is False, cls
    body = _ends(30_000, 10_000, 30_000)
    root = Path(tempfile.mkdtemp(prefix="resultorder_opt_"))
    st = _storage(root)
    block, _ = _dispatch(_FixedTool(body, offload=False), storage=st)
    assert block.storage_ref is None
    _assert_cut(block.content, body, 50_000)
    assert not any(p.is_file() for p in root.rglob("*")), "nothing was written to the store"


_FAILING = ("import sys\n"
            "sys.stdout.write('OUT-START' + 'o' * 80000 + 'OUT-END\\n')\n"
            "sys.stdout.flush()\n"
            "sys.stderr.write('BOOM-REASON: the build broke here\\n')\n"
            "sys.exit(3)\n")


def test_a_failing_command_keeps_its_end():
    st = _storage()
    block, _ = _dispatch(_CommandTool(_FAILING), storage=st)
    assert block.is_error, "an error stays an error"
    assert block.content.startswith("STDOUT:\nOUT-START"), "never replaced by a placeholder"
    assert "BOOM-REASON: the build broke here" in block.content
    assert block.content.rstrip().endswith("EXIT CODE: 3")
    assert len(block.content) <= 50_000
    assert _MARKER.search(block.content)
    ref = block.storage_ref
    assert ref is not None and ref.handle in block.content, "the marker names the handle"
    whole = st.load_by_ids(_SESSION, "tu-ro-1")
    assert "o" * 80_000 in whole and "BOOM-REASON" in whole, "stored whole"


def test_an_error_without_a_store_still_keeps_its_end():
    block, _ = _dispatch(_CommandTool(_FAILING), storage=None)
    assert block.is_error and "BOOM-REASON" in block.content and "EXIT CODE: 3" in block.content
    assert block.storage_ref is None and "result_fetch" not in block.content


def test_a_short_error_is_never_stored():
    root = Path(tempfile.mkdtemp(prefix="resultorder_shorterr_"))
    st = _storage(root)
    block, _ = _dispatch(_FixedTool("e" * 20_000, is_error=True), storage=st)
    assert block.is_error and block.content == "e" * 20_000 and block.storage_ref is None
    assert not any(p.is_file() for p in root.rglob("*"))


# =============================================================================
# O4: the handle
# =============================================================================

def test_an_unknown_handle():
    st = _storage()
    res = _fetch(st, "r5")
    assert res.is_error and "no stored result" in res.content.lower()


def test_a_handle_is_never_a_path():
    root = Path(tempfile.mkdtemp(prefix="resultorder_path_"))
    st = _storage(root / "results")
    ref = st.store_result(session_id=_SESSION, tool_use_id="tu-a", content="BODY-A")
    assert ref.handle == "r1"
    for good in ("r1", "R1", " r1 "):
        res = _fetch(st, good)
        assert not res.is_error and "BODY-A" in res.content, good
    (root / "results" / "r1").write_text("OUTSIDE", encoding="utf-8")
    for bad in ("../r1", "r1/..", "r1\x00", "r01", "r0", "r-1", "r1.5", "r999999999999",
                "..\\r1", "/r1"):
        assert st.load_by_handle(_SESSION, bad) is None, bad
        res = _fetch(st, bad)
        assert res.is_error and "OUTSIDE" not in res.content and "BODY-A" not in res.content, bad
    assert ResultFetchTool().validate({"handle": ""}, _ctx(st)).result is False
    assert ResultFetchTool().validate({}, _ctx(st)).result is False
    # A tool_use_id that happens to start with "r" still reads as an id.
    st.store_result(session_id=_SESSION, tool_use_id="rtoolu_7", content="BODY-R")
    res = _fetch(st, "rtoolu_7")
    assert not res.is_error and "BODY-R" in res.content


def test_paging_reaches_the_end():
    st = _storage()
    body = "".join(chr(65 + (i % 26)) for i in range(2_000_000))
    ref = st.store_result(session_id=_SESSION, tool_use_id="tu-page", content=body)
    assert ref.dropped_chars == 0
    got, offset = [], 0
    for _ in range(200):
        res = _fetch(st, ref.handle, offset=offset)
        header, _, chunk = res.content.partition("\n")
        got.append(chunk)
        offset += len(chunk)
        if "more=no" in header:
            break
    assert "".join(got) == body


def test_an_offset_past_the_end():
    st = _storage()
    ref = st.store_result(session_id=_SESSION, tool_use_id="tu-end", content="12345")
    res = _fetch(st, ref.handle, offset=10 ** 9)
    assert not res.is_error and "more=no" in res.content
    assert res.content.partition("\n")[2] == ""


def test_a_handle_from_another_chat():
    st = _storage()
    st.store_result(session_id="chat-a", tool_use_id="tu-a", content="SECRET-OF-A")
    res = _fetch(st, "r1", session="chat-b")
    assert res.is_error and "SECRET-OF-A" not in res.content
    mine = st.store_result(session_id="chat-b", tool_use_id="tu-b", content="BODY-OF-B")
    assert mine.handle == "r1", "handles count per chat"
    assert "BODY-OF-B" in _fetch(st, "r1", session="chat-b").content
    assert "SECRET-OF-A" in _fetch(st, "r1", session="chat-a").content


def test_a_handle_survives_a_restart():
    root = Path(tempfile.mkdtemp(prefix="resultorder_restart_")) / "results"
    first = ToolResultStorage(root)
    assert first.store_result(session_id=_SESSION, tool_use_id="tu-1", content="ONE").handle == "r1"
    again = ToolResultStorage(root)             # a new server, the same folder
    assert "ONE" in _fetch(again, "r1").content
    assert again.store_result(session_id=_SESSION, tool_use_id="tu-2", content="TWO").handle == "r2"


def test_the_same_call_keeps_its_handle():
    st = _storage()
    a = st.store_result(session_id=_SESSION, tool_use_id="tu-same", content="v1")
    b = st.store_result(session_id=_SESSION, tool_use_id="tu-same", content="v2")
    assert a.handle == b.handle == "r1"


def test_two_stores_at_once():
    root = Path(tempfile.mkdtemp(prefix="resultorder_race_")) / "results"
    stores = [ToolResultStorage(root), ToolResultStorage(root)]   # one per request, as live
    handles: list[str] = []
    lock = threading.Lock()
    start = threading.Barrier(16)

    def _one(i: int) -> None:
        start.wait()
        ref = stores[i % 2].store_result(session_id=_SESSION, tool_use_id=f"tu-{i}",
                                         content=f"BODY-{i}")
        with lock:
            handles.append(ref.handle)

    threads = [threading.Thread(target=_one, args=(i,)) for i in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(handles) == 16 and len(set(handles)) == 16, handles
    for i in range(16):
        assert f"BODY-{i}" in _fetch(stores[0], f"tu-{i}").content


def test_the_id_still_reads():
    st = _storage()
    ref = st.store_result(session_id=_SESSION, tool_use_id="tu-id", content="BY-ID")
    res = ResultFetchTool().execute({"tool_use_id": "tu-id"}, _ctx(st))
    assert not res.is_error and "BY-ID" in res.content
    assert res.content.startswith(f"[stored result {ref.handle}:")
    # The handle given in the old field reads too.
    res = ResultFetchTool().execute({"tool_use_id": ref.handle}, _ctx(st))
    assert not res.is_error and "BY-ID" in res.content


def test_the_turn_budget_uses_the_handle():
    st = _storage()
    block = ToolResultBlock(tool_use_id="tu-turn", content="q" * 5_000, is_error=False)
    out = apply_turn_budget(block, session_id=_SESSION, tool=_FixedTool(""), storage=st,
                            budget=TurnBudget(1_000))
    assert out.storage_ref is not None and out.storage_ref.handle in out.content
    assert "nothing was lost" in out.content
    # A body that was already cut is never called whole.
    cut = result_show.cut_middle(_ends(30_000, 10_000, 30_000), 50_000)
    block = ToolResultBlock(tool_use_id="tu-turn2", content=cut, is_error=False)
    out = apply_turn_budget(block, session_id=_SESSION, tool=_FixedTool(""), storage=st,
                            budget=TurnBudget(1_000))
    assert out.storage_ref is not None and "nothing was lost" not in out.content


# =============================================================================
# The five tools hand back what they got (the dispatcher is the one cut)
# =============================================================================

_BIG = 60_000


def test_the_tools_hand_back_what_they_got(tmp_path, monkeypatch):
    from server.engine_rebuild.tools import bash_tool, powershell_tool, task_output, web_fetch
    from server.engine_rebuild.tools.repl_tool import ReplTool
    ctx = ToolContext(session_id="", agent_id="a", working_dir=str(tmp_path))
    code = f"import sys; sys.stdout.write('p' * {_BIG})"

    res = ReplTool().execute({"code": code}, ctx)
    assert res.content.count("p") == _BIG and not res.truncated

    monkeypatch.setattr(bash_tool, "get_stoppable_bash_argv",
                        lambda command: ([sys.executable, "-c", code], None))
    res = bash_tool.BashTool().execute({"command": "ignored"}, ctx)
    assert res.content.count("p") == _BIG

    monkeypatch.setattr(powershell_tool, "_pwsh_executable", lambda: "pwsh")
    monkeypatch.setattr(powershell_tool, "run_command",
                        lambda *a, **k: stoppable.CommandRun(stdout="p" * _BIG, returncode=0))
    res = powershell_tool.PowerShellTool().execute({"command": "ignored"}, ctx)
    assert res.content.count("p") == _BIG

    fake = types.SimpleNamespace(get=lambda task_id: types.SimpleNamespace(output="p" * _BIG))
    monkeypatch.setattr(task_output.task_manager, "get_session_registry", lambda sid: fake)
    res = task_output.TaskOutputTool().execute({"task_id": "t1"}, ctx)
    assert res.content == "p" * _BIG

    monkeypatch.setattr("server.engine_rebuild.utils.ssrf_guard._resolve_host",
                        lambda host: "93.184.216.34")
    monkeypatch.setattr(web_fetch, "_get_egress_policy", lambda: None)

    def _handler(request):  # noqa: ARG001
        return httpx.Response(200, headers={"content-type": "text/plain"}, text="p" * _BIG)

    client = httpx.Client(transport=httpx.MockTransport(_handler), follow_redirects=False)
    with patch("server.engine_rebuild.tools.web_fetch._build_client", return_value=client):
        res = web_fetch.WebFetchTool().execute({"url": "https://example.com/big"}, ctx)
    assert res.content.count("p") == _BIG, res.content[:200]


# =============================================================================
# O5-O7: a command's output
# =============================================================================

def _repl(code: str, tmp_path, timeout: int = 1, cancel=None) -> ToolResult:
    from server.engine_rebuild.tools.repl_tool import ReplTool
    ctx = ToolContext(session_id="", agent_id="a", working_dir=str(tmp_path), cancel=cancel)
    return ReplTool().execute({"code": code, "timeout_sec": timeout}, ctx)


def test_a_timeout_with_no_output(tmp_path):
    res = _repl("import time; time.sleep(30)", tmp_path)
    assert res.is_error
    first = res.content.split("\n", 1)[0]
    assert "time limit" in first.lower() and "1s" in first
    assert "STDOUT:\n\n" in res.content


def test_a_timeout_returns_the_output(tmp_path):
    res = _repl("import sys, time\nprint('PARTIAL-LINE', flush=True)\ntime.sleep(30)\n", tmp_path)
    assert res.is_error
    assert res.content.split("\n", 1)[0].lower().startswith("time limit")
    assert "PARTIAL-LINE" in res.content


def test_stop_still_returns_the_output(tmp_path):
    class _Stop:
        cancelled = False

    stop = _Stop()
    timer = threading.Timer(1.0, lambda: setattr(stop, "cancelled", True))
    timer.start()
    try:
        res = _repl("import time\nprint('BEFORE-STOP', flush=True)\ntime.sleep(30)\n",
                    tmp_path, timeout=30, cancel=stop)
    finally:
        timer.cancel()
    assert res.is_error and res.content.startswith("Stopped by the person")
    assert "BEFORE-STOP" in res.content


def _run(code: str, tmp_path) -> stoppable.CommandRun:
    return stoppable.run_command([sys.executable, "-c", code], cwd=str(tmp_path), env=None,
                                 timeout=30)


def test_an_undefined_byte_decodes(tmp_path):
    run = _run("import sys; sys.stdout.buffer.write(b'before\\x8fafter\\r\\nnext')", tmp_path)
    assert run.returncode == 0
    assert "before" in run.stdout and "after\nnext" in run.stdout
    assert stoppable.decode_output(b"caf\xc3\xa9") == "caf\u00e9", "UTF-8 first"
    assert stoppable.decode_output(b"a\r\nb\rc") == "a\nb\nc", "universal newlines"


def test_a_split_character_decodes(tmp_path, monkeypatch):
    monkeypatch.setattr(stoppable, "KEEP_BYTES", 11)
    run = _run("import sys; sys.stdout.buffer.write(('\\u00e9' * 100).encode('utf-8'))", tmp_path)
    assert run.returncode == 0
    assert "\ufffd" in run.stdout, "the split character is a replacement mark"
    assert "\u00e9" in run.stdout and "\u00c3" not in run.stdout, "read as UTF-8, not the locale"


_FLOOD = ("import sys\n"
          "out = getattr(sys, {stream!r}).buffer\n"
          "out.write(b'START-' + b'\\n')\n"
          "block = b'x' * 65535 + b'\\n'\n"
          "for _ in range(320):\n"
          "    out.write(block)\n"
          "out.write(b'-END\\n')\n")


def test_a_flood_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(stoppable, "KEEP_BYTES", 256 * 1024)
    tracemalloc.start()
    try:
        run = _run(_FLOOD.format(stream="stdout"), tmp_path)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert run.returncode == 0, "the command ran to its end; its pipe never blocked"
    assert peak < 6 * 1024 * 1024, f"peak {peak} bytes for a 20 MB flood"
    assert run.stdout.startswith("START-") and run.stdout.rstrip().endswith("-END")
    assert any("bytes of output were dropped from the middle" in n for n in run.notes), run.notes


def test_two_streams_flood(tmp_path, monkeypatch):
    monkeypatch.setattr(stoppable, "KEEP_BYTES", 256 * 1024)
    code = _FLOOD.format(stream="stdout") + _FLOOD.format(stream="stderr").replace(
        "import sys\n", "")
    tracemalloc.start()
    try:
        run = _run(code, tmp_path)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert run.returncode == 0
    assert peak < 8 * 1024 * 1024, f"peak {peak} bytes for two 20 MB floods"
    for text in (run.stdout, run.stderr):
        assert text.startswith("START-") and text.rstrip().endswith("-END")
        assert len(text) <= 2 * 256 * 1024 + 200
    note = " ".join(run.notes)
    assert "STDOUT" in note and "STDERR" in note


# =============================================================================
# The words the person (and the AI) sees
# =============================================================================

def test_the_words_are_true(tmp_path):
    # A whole store: "nothing was lost", the handle, how to read it.
    st = _storage()
    body = _ends(60_000, 0, 60_000)
    block, _ = _dispatch(_FixedTool(body), storage=st)
    handle = block.storage_ref.handle
    assert "nothing was lost" in block.content and "whole" in block.content
    assert f'result_fetch tool with handle "{handle}"' in block.content
    # A cut with no store: the marker says what was cut and that it is not stored.
    cut, _ = _dispatch(_FixedTool(body), storage=None)
    line = next(x for x in cut.content.split("\n") if _MARKER.search(x))
    assert "not stored" in line and "result_fetch" not in line
    # A cut error with a store: the marker names the handle.
    err, _ = _dispatch(_FixedTool(body, is_error=True), storage=st, tool_use_id="tu-ro-2")
    line = next(x for x in err.content.split("\n") if _MARKER.search(x))
    assert f'handle "{err.storage_ref.handle}"' in line and "whole" in line
    # The page header names the handle.
    assert _fetch(st, handle).content.startswith(f"[stored result {handle}: chars 0-")
    # The timeout and drop notes.
    res = stoppable.command_result(stoppable.CommandRun(stdout="so far", timed_out=True,
                                                        returncode=None),
                                   what="bash command", timeout=7)
    assert res.content.startswith("Time limit reached: this bash command ran past its limit "
                                  "of 7s and was ended.")
    assert "so far" in res.content


def test_no_handle_never_claims_a_whole_body():
    """Review nit 2: a store with no handle and a cut body never says nothing was lost."""
    from server.engine_rebuild import result_show
    for kw in ({"dropped": 5}, {"pre_cut": True}):
        words = result_show._offload_placeholder(100_000, handle="", **kw)
        assert "nothing was lost" not in words
        assert "not whole" in words
    assert "nothing was lost" in result_show._offload_placeholder(100_000, handle="")
