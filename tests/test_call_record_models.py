"""ideaudit part a2 -- one content-free row per model call (R6a-R6d).

Plan: docs/PLANS/ide-product/2026-11-21-ideaudit-the-ide-records-every-tool-
call-and-is-measured.md, "Revision 2026-11-21 08:03". Every test drives the
real ``turn_handler.stream_turn`` with a rig stream (no network, no key) or
calls the recorder directly, and writes to a temporary records folder.
"""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import logging
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from server.engine_rebuild import call_record  # noqa: E402
from server.engine_rebuild.context_stats import _reset_stats_stores_for_tests  # noqa: E402
from server.engine_rebuild.model_router import ModelConfig, Provider  # noqa: E402
from server.engine_rebuild.stream_events import (  # noqa: E402
    CacheTokensUsed, InputTokensUsed, OutputTokensUsed, TextDelta, ThinkingDelta,
    ToolUseBlock, TurnComplete, TurnError,
)
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec  # noqa: E402
from server.engine_rebuild.turn_cancel import STOP_REASON  # noqa: E402
from server.engine_rebuild.turn_handler import (  # noqa: E402
    StreamRestarted, TurnContext, stream_turn,
)
from server.engine_rebuild.workload import WorkloadKind  # noqa: E402

MODEL_KEYS = {"time", "session", "mode", "model", "provider", "prompt", "input",
              "output", "cache_read", "cache_write", "stop_reason", "tools"}
NOW = datetime(2026, 11, 21, 10, 30, 0, tzinfo=timezone(timedelta(hours=-7)))


# ----------------------------------------------------------------------
# the rig
# ----------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _clean():
    call_record._reset_for_tests()
    _reset_stats_stores_for_tests()
    yield
    call_record._reset_for_tests()
    _reset_stats_stores_for_tests()


def _ctx(session="ideaudit-a2-test", provider=Provider.ANTHROPIC,
         model="claude-opus-5-5", messages=None, system=("You are a test agent.",),
         tools=()):
    """*tools*: the names OFFERED to the model on this call (fix1 F2)."""
    return TurnContext(
        messages=messages or ({"role": "user", "content": "hello"},),
        system_blocks=system,
        enabled_tools=tuple({"name": n, "description": "d", "input_schema": {}}
                            for n in tools),
        model_config=ModelConfig(
            model_id=model, provider=provider, max_output_tokens=4096,
            supports_thinking=False, supports_vision=False,
            supports_effort=False, context_window=200_000),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED),
        workload_kind=WorkloadKind.INTERACTIVE,
        session_id=session,
    )


def _cache(read=0, written=0, uncached=0):
    return CacheTokensUsed(
        cache_written_tokens=written, cache_read_tokens=read,
        uncached_input_tokens=uncached,
        source_fields=("cache_creation_input_tokens", "cache_read_input_tokens",
                       "input_tokens"))


def _call(ctx, events, raise_at_end=None):
    """One provider call through the real stream_turn; every event out."""
    async def stream_fn(_context):
        for event in events:
            yield event
        if raise_at_end is not None:
            raise raise_at_end

    async def run():
        return [e async for e in stream_turn(ctx, stream_fn)]

    return asyncio.run(run())


def _digest(session: str) -> str:
    return hashlib.sha256(session.encode("utf-8")).hexdigest()[:12]


def _rows(folder: Path) -> list[dict]:
    rows = []
    for path in sorted(folder.glob("models-*.jsonl")):
        for line in path.read_text(encoding="ascii").splitlines():
            rows.append(json.loads(line))
    return rows


def _usage(prompt=100, out=40):
    return [TextDelta(text="ok"), InputTokensUsed(tokens=prompt),
            OutputTokensUsed(tokens=out)]


def _stub_call(session="s", provider="anthropic", prompt=10, output=3,
               stop="end_turn", tools=()):
    """A direct recorder call's arguments: (context, usage, stop, refusal, parts)."""
    context = SimpleNamespace(
        session_id=session,
        model_config=SimpleNamespace(model_id="claude-opus-5-5", provider=provider))
    usage = SimpleNamespace(prompt=prompt, cache=None, output=output)
    parts = SimpleNamespace(carried=0, tools=[SimpleNamespace(name=n) for n in tools])
    return context, usage, stop, None, parts


# ----------------------------------------------------------------------
# a model call's row (R6a)
# ----------------------------------------------------------------------

def test_model_row_without_usage(tmp_path):
    call_record.configure(tmp_path)
    _call(_ctx(), [TextDelta(text="hi")])
    [row] = _rows(tmp_path)
    assert set(row) == MODEL_KEYS
    for key in ("prompt", "input", "output", "cache_read", "cache_write"):
        assert row[key] is None, key           # not given: null, never 0
    assert row["stop_reason"] == "end_turn" and row["tools"] == []


def test_model_row_bad_number_is_null(tmp_path):
    call_record.configure(tmp_path)
    _call(_ctx(provider=Provider.OPENAI),
          [InputTokensUsed(tokens=-5), OutputTokensUsed(tokens=1.5),
           _cache(read=True, written="7")])
    [row] = _rows(tmp_path)
    for key in ("prompt", "input", "output", "cache_read", "cache_write"):
        assert row[key] is None, key
    assert row["stop_reason"] == "end_turn"     # the row kept


def test_model_row_figures(tmp_path):
    """The whole row of a normal Anthropic call: prompt is the fill reading
    (cache outside the prompt: read + write + uncached), input as sent."""
    call_record.configure(tmp_path)
    _call(_ctx(), [TextDelta(text="ok"), InputTokensUsed(tokens=200),
                   OutputTokensUsed(tokens=40), _cache(read=1000, written=300)])
    [row] = _rows(tmp_path)
    assert (row["prompt"], row["input"], row["output"]) == (1500, 200, 40)
    assert (row["cache_read"], row["cache_write"]) == (1000, 300)
    assert row["provider"] == "anthropic" and row["model"] == "claude-opus-5-5"
    assert row["session"] == _digest("ideaudit-a2-test") and row["mode"] == "code"


def test_model_row_tool_names_capped(tmp_path):
    call_record.configure(tmp_path)
    names = ["tool_%d" % i for i in range(100)]
    blocks = [ToolUseBlock(tool_use_id="t%d" % i, name=n, input={})
              for i, n in enumerate(names)]
    _call(_ctx(tools=names), blocks + _usage())
    [row] = _rows(tmp_path)
    assert row["tools"] == ["tool_%d" % i for i in range(64)]
    assert row["stop_reason"] == "tool_use"


def test_model_row_odd_names_written_as_other(tmp_path):
    # Separate folders keep today's wall-clock stream row and the fixed-date
    # direct row independent of file-date sort order.
    call_record.configure(tmp_path / "stream")
    _call(_ctx(tools=("read /etc/passwd", "grep")),
          [ToolUseBlock(tool_use_id="a", name="read /etc/passwd", input={}),
                   ToolUseBlock(tool_use_id="b", name="x" * 300, input={}),
                   ToolUseBlock(tool_use_id="c", name="grep", input={})])
    [first] = _rows(tmp_path / "stream")
    call_record.configure(tmp_path / "direct")
    context, usage, _stop, refusal, parts = _stub_call()
    call_record.record_model_call(context, usage, "stop: C:/key sk-123", refusal,
                                  parts, now=NOW)
    [direct] = _rows(tmp_path / "direct")
    assert first["tools"] == ["other", "other", "grep"]
    assert direct["stop_reason"] == "other"


def test_retried_call_one_row(tmp_path):
    call_record.configure(tmp_path)
    _call(_ctx(provider=Provider.OPENAI),
          [InputTokensUsed(tokens=100), OutputTokensUsed(tokens=5), _cache(read=60),
           StreamRestarted(attempt=2),
           InputTokensUsed(tokens=200), OutputTokensUsed(tokens=7)])
    [row] = _rows(tmp_path)
    assert (row["prompt"], row["input"], row["output"]) == (200, 200, 7)
    assert row["cache_read"] is None   # the dropped request's receipt never mixes in


def test_continued_call_sums_output(tmp_path):
    """Another key carried the reply on: one row, the output of both keys,
    the final request's prompt."""
    from server.engine_rebuild.stream_events_notices import StreamContinued
    call_record.configure(tmp_path)
    _call(_ctx(provider=Provider.OPENAI),
          [InputTokensUsed(tokens=100), TextDelta(text="a"), OutputTokensUsed(tokens=5),
           StreamContinued(attempt=2),
           InputTokensUsed(tokens=150), TextDelta(text="b"), OutputTokensUsed(tokens=7)])
    [row] = _rows(tmp_path)
    assert (row["input"], row["output"]) == (150, 12)


_WRITER = """
import sys
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
from server.engine_rebuild import call_record
call_record.configure(sys.argv[2])
ctx = SimpleNamespace(session_id=sys.argv[3],
                      model_config=SimpleNamespace(model_id="m" * 64, provider="p" * 64))
parts = SimpleNamespace(carried=0, tools=[SimpleNamespace(name="t" * 64)] * 64)
for i in range(300):
    usage = SimpleNamespace(prompt=i, cache=None, output=i)
    call_record.record_model_call(ctx, usage, "end_turn", None, parts)
"""


def test_model_rows_two_writers_whole_lines(tmp_path):
    procs = [subprocess.Popen([sys.executable, "-c", _WRITER, str(_ROOT),
                               str(tmp_path), "writer-%d" % n])
             for n in range(2)]
    assert [p.wait(timeout=120) for p in procs] == [0, 0]
    lines = []
    for path in tmp_path.glob("models-*.jsonl"):
        lines.extend(path.read_bytes().split(b"\n")[:-1])
    assert len(lines) == 600
    rows = [json.loads(line) for line in lines]
    assert sorted(r["output"] for r in rows
                  if r["session"] == _digest("writer-0")) == list(range(300))


def test_error_call_still_one_row(tmp_path):
    """Every end: a raised error, a yielded error, a bridge that breaks, a
    refusal and a Stop -- one row each, its stop reason, the usage so far."""
    call_record.configure(tmp_path)
    _call(_ctx(), [InputTokensUsed(tokens=50)],
          raise_at_end=TurnError(code="overloaded", message="busy"))
    _call(_ctx(), [InputTokensUsed(tokens=60),
                   TurnError(code="overloaded", message="busy")])
    with pytest.raises(RuntimeError):
        _call(_ctx(), [InputTokensUsed(tokens=70)], raise_at_end=RuntimeError("bug"))

    async def stopped():
        async def stream_fn(_context):
            yield InputTokensUsed(tokens=80)
            yield TextDelta(text="part")
            yield TextDelta(text="never")
        gen = stream_turn(_ctx(), stream_fn)
        async for event in gen:
            if isinstance(event, TextDelta):
                break                     # the pull is cut, as a Stop does
        await gen.aclose()

    asyncio.run(stopped())
    rows = _rows(tmp_path)
    assert [(r["stop_reason"], r["input"]) for r in rows] == [
        ("error", 50), ("error", 60), ("error", 70), (STOP_REASON, 80)]


def test_refused_call_row(tmp_path):
    """A refusal stands over a broken connection after it (refusalnotice RN-1)."""
    from server.engine_rebuild.refusal_event import ModelRefusal
    call_record.configure(tmp_path)
    refusal = ModelRefusal(provider="anthropic", category="other", area="",
                           explanation="", message="declined", vendor_signal="refusal")
    _call(_ctx(), [InputTokensUsed(tokens=30), refusal, OutputTokensUsed(tokens=2)],
          raise_at_end=TurnError(code="closed", message="gone"))
    [row] = _rows(tmp_path)
    assert (row["stop_reason"], row["input"], row["output"]) == ("refusal", 30, 2)


def test_ended_by():
    assert call_record.ended_by(GeneratorExit()) == STOP_REASON
    assert call_record.ended_by(asyncio.CancelledError()) == STOP_REASON
    assert call_record.ended_by(RuntimeError("x")) == "error"


def test_refusal_never_stands_over_a_stop():
    context, usage, _stop, _refusal, parts = _stub_call()
    held = object()
    row = call_record.build_model_row(context, usage, STOP_REASON, held, parts, NOW)
    assert row["stop_reason"] == STOP_REASON
    row = call_record.build_model_row(context, usage, "error", held, parts, NOW)
    assert row["stop_reason"] == "refusal"


def test_close_after_turn_complete_one_row(tmp_path):
    """The caller stops pulling once it has the TurnComplete (before the
    stats event): the call already has its row, and no second one."""
    call_record.configure(tmp_path)

    async def run():
        async def stream_fn(_context):
            for event in _usage(prompt=90):
                yield event
        gen = stream_turn(_ctx(), stream_fn)
        async for event in gen:
            if isinstance(event, TurnComplete):
                break
        await gen.aclose()

    asyncio.run(run())
    [row] = _rows(tmp_path)
    assert (row["stop_reason"], row["input"]) == ("end_turn", 90)


def _pull_to_error_then_close(ctx, events):
    """The IDE's real chain (agent_loop.py:288, ``aclosing(stream_turn)``):
    the runner takes the yielded TurnError and returns, so the generator is
    CLOSED at that yield, never drained (fix1 F1)."""
    async def stream_fn(_context):
        for event in events:
            yield event

    async def run():
        gen = stream_turn(ctx, stream_fn)
        async for event in gen:
            if isinstance(event, TurnError):
                break
        await gen.aclose()

    asyncio.run(run())


def test_yielded_error_then_close_is_error(tmp_path):
    call_record.configure(tmp_path)
    _pull_to_error_then_close(_ctx(), [InputTokensUsed(tokens=60),
                                       TurnError(code="overloaded", message="busy")])
    [row] = _rows(tmp_path)
    assert (row["stop_reason"], row["input"]) == ("error", 60)


def test_close_before_any_event_is_stopped(tmp_path):
    """The person's Stop lands while the provider has sent nothing yet."""
    call_record.configure(tmp_path)

    async def run():
        started = asyncio.Event()

        async def stream_fn(_context):
            started.set()
            await asyncio.Event().wait()      # the provider never answers
            yield TextDelta(text="never")

        async def pull():
            return [e async for e in stream_turn(_ctx(), stream_fn)]

        task = asyncio.ensure_future(pull())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    [row] = _rows(tmp_path)
    assert (row["stop_reason"], row["input"]) == (STOP_REASON, None)


def test_unknown_exception_ends_by(tmp_path):
    """No reason set yet: the exception names it, as ``ended_by`` says."""
    call_record.configure(tmp_path)
    with pytest.raises(KeyError):
        _call(_ctx(), [InputTokensUsed(tokens=5)], raise_at_end=KeyError("k"))
    [row] = _rows(tmp_path)
    assert (row["stop_reason"], row["input"]) == (call_record.ended_by(KeyError("k")), 5)
    assert row["stop_reason"] == "error"


def test_summary_counts_yielded_errors(tmp_path):
    """Three provider failures through the real chain: the rows the summary
    reads say ``error`` -- never the person's Stop."""
    call_record.configure(tmp_path)
    for _ in range(3):
        _pull_to_error_then_close(_ctx(), [InputTokensUsed(tokens=10),
                                           TurnError(code="overloaded", message="x")])
    rows = list(call_record._records(str(next(tmp_path.glob("models-*.jsonl"))),
                                     "stop_reason"))
    assert [r["stop_reason"] for r in rows if isinstance(r, dict)] == ["error"] * 3
    [code] = call_record.summarize_models(str(tmp_path)).modes
    assert code["calls"] == 3


# ----------------------------------------------------------------------
# a model-asked tool name: kept only when it was offered (fix1 F2)
# ----------------------------------------------------------------------

_GOOGLE_KEY_SHAPE = "AIza" + "Sy" + "B" * 33                # 39 characters
_OPENAI_KEY_SHAPE = "sk-" + "a1B2c3D4" * 6                 # 51 characters


def test_no_offered_tools_all_other(tmp_path):
    call_record.configure(tmp_path)
    _call(_ctx(), [ToolUseBlock(tool_use_id="a", name="grep", input={}),
                   ToolUseBlock(tool_use_id="b", name="file_read", input={})] + _usage())
    [row] = _rows(tmp_path)
    assert row["tools"] == ["other", "other"]


def test_non_string_name_is_other():
    context = SimpleNamespace(
        session_id="s", enabled_tools=({"name": "grep"},),
        model_config=SimpleNamespace(model_id="m", provider="anthropic"))
    usage = SimpleNamespace(prompt=1, cache=None, output=1)
    parts = SimpleNamespace(carried=0, tools=[SimpleNamespace(name=n)
                                              for n in (None, 7, b"grep", ["grep"], "grep")])
    row = call_record.build_model_row(context, usage, "tool_use", None, parts, NOW)
    assert row["tools"] == ["other", "other", "other", "other", "grep"]


def test_unoffered_name_is_other(tmp_path):
    """A key shape or a path the model asked for but was never offered never
    reaches the row, whatever its length."""
    call_record.configure(tmp_path)
    asked = [_GOOGLE_KEY_SHAPE, _OPENAI_KEY_SHAPE, "C:/Users/x/.env",
             "../secrets/api-keys.txt", "grep_", "grep"]
    _call(_ctx(tools=("grep", "file_read")),
          [ToolUseBlock(tool_use_id="t%d" % i, name=n, input={})
           for i, n in enumerate(asked)] + _usage())
    [path] = tmp_path.glob("models-*.jsonl")
    text = path.read_text(encoding="ascii")
    for word in (_GOOGLE_KEY_SHAPE, _OPENAI_KEY_SHAPE, ".env", "secrets"):
        assert word not in text
    [row] = _rows(tmp_path)
    assert row["tools"] == ["other"] * 5 + ["grep"]


def test_offered_mcp_name_kept(tmp_path):
    """An MCP tool is offered by name, so its name is kept; an OpenAI-shaped
    schema (``function.name``) is read too."""
    call_record.configure(tmp_path)
    ctx = dataclasses.replace(_ctx(), enabled_tools=(
        {"name": "mcp__github__list_issues", "input_schema": {}},
        {"type": "function", "function": {"name": "web_fetch"}},
        "not-a-schema", None))
    _call(ctx, [ToolUseBlock(tool_use_id="a", name="mcp__github__list_issues", input={}),
                ToolUseBlock(tool_use_id="b", name="web_fetch", input={}),
                ToolUseBlock(tool_use_id="c", name="mcp__github__delete_repo", input={})]
          + _usage())
    [row] = _rows(tmp_path)
    assert row["tools"] == ["mcp__github__list_issues", "web_fetch", "other"]


def test_model_row_holds_no_content(tmp_path):
    call_record.configure(tmp_path)
    ctx = _ctx(messages=({"role": "user", "content": "SECRET-PROMPT"},),
               system=("SECRET-SYSTEM",), tools=("file_write",))
    _call(ctx, [ThinkingDelta(thinking="SECRET-THINKING"),
                TextDelta(text="SECRET-RESPONSE"),
                ToolUseBlock(tool_use_id="x", name="file_write",
                             input={"path": "C:/private/SECRET-PATH",
                                    "content": "SECRET-INPUT"})] + _usage())
    [path] = tmp_path.glob("models-*.jsonl")
    text = path.read_text(encoding="ascii")
    for word in ("SECRET", "private", "hello"):
        assert word not in text
    [row] = _rows(tmp_path)
    assert set(row) == MODEL_KEYS and row["tools"] == ["file_write"]


# ----------------------------------------------------------------------
# the record site (R6b)
# ----------------------------------------------------------------------

def test_no_folder_no_model_rows(tmp_path):
    with mock.patch.object(call_record, "_append") as append:
        _call(_ctx(), _usage())
    append.assert_not_called()
    assert list(tmp_path.iterdir()) == []


def test_unknown_provider_model_row(tmp_path):
    call_record.configure(tmp_path)
    _call(_ctx(provider="acme-ai", model="acme-1"),
          _usage(prompt=321) + [_cache(read=100)])
    _call(_ctx(provider="acme ai/x", model="acme-1"), _usage(prompt=5))
    first, odd = _rows(tmp_path)
    assert (first["provider"], first["prompt"], first["input"]) == ("acme-ai", 321, 321)
    assert first["cache_read"] == 100
    assert odd["provider"] == "other"


def test_two_sessions_two_digests(tmp_path):
    call_record.configure(tmp_path)
    _call(_ctx(session="session-a"), _usage())
    _call(_ctx(session="session-b"), _usage())
    _call(_ctx(session=None), _usage())
    a, b, none = _rows(tmp_path)
    assert (a["session"], b["session"]) == (_digest("session-a"), _digest("session-b"))
    assert (none["session"], none["mode"]) == ("", "")


def test_model_record_failure_never_changes_the_turn(tmp_path, caplog):
    script = [ToolUseBlock(tool_use_id="a", name="grep", input={"p": 1})] + _usage()
    baseline = _call(_ctx(session=None), script)
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("a file where the folder should be", encoding="ascii")
    call_record.configure(blocker)
    with caplog.at_level(logging.WARNING, logger=call_record.__name__):
        events = _call(_ctx(session=None), script)
        again = _call(_ctx(session=None), script)
    assert repr(events) == repr(baseline) == repr(again)
    assert any(isinstance(e, TurnComplete) for e in events)
    warnings = [r for r in caplog.records if r.name == call_record.__name__
                and r.levelno == logging.WARNING]
    assert len(warnings) == 1


# ----------------------------------------------------------------------
# the day files (R6c)
# ----------------------------------------------------------------------

def _day_file(folder: Path, kind: str, day: date) -> Path:
    path = folder / ("%s-%s.jsonl" % (kind, day.strftime("%Y-%m-%d")))
    path.write_text("", encoding="ascii")
    return path


def _record_now(now=NOW, session="s"):
    context, usage, stop, refusal, parts = _stub_call(session=session)
    call_record.record_model_call(context, usage, stop, refusal, parts, now=now)


def test_old_model_days_deleted(tmp_path):
    call_record.configure(tmp_path)
    _record_now()                      # no other files: the clean-up does nothing
    tomorrow = NOW + timedelta(days=1)
    old = _day_file(tmp_path, "models", tomorrow.date() - timedelta(days=31))
    edge = _day_file(tmp_path, "models", tomorrow.date() - timedelta(days=30))
    old_tools = _day_file(tmp_path, "tools", tomorrow.date() - timedelta(days=40))
    _record_now(now=tomorrow)          # the day change: the clean-up runs
    assert not old.exists() and not old_tools.exists()
    assert edge.exists()
    assert len(_rows(tmp_path)) == 2


def test_old_model_day_gone_before_delete(tmp_path):
    """A second deleter removed the file first: the clean-up goes on."""
    call_record.configure(tmp_path)
    old = _day_file(tmp_path, "models", NOW.date() - timedelta(days=45))
    real_remove = os.remove

    def _race(path):
        real_remove(path)
        real_remove(path)              # the file is gone: FileNotFoundError
    with mock.patch.object(call_record.os, "remove", _race):
        _record_now()
    assert not old.exists() and len(_rows(tmp_path)) == 1


def test_foreign_model_file_untouched(tmp_path):
    call_record.configure(tmp_path)
    names = ["models-2020-13-45.jsonl", "models-2020-01-01.jsonl.bak",
             "models-2020-01-01.txt", "my-models-2020-01-01.jsonl", "notes.txt"]
    for name in names:
        (tmp_path / name).write_text("x", encoding="ascii")
    _record_now()
    for name in names:
        assert (tmp_path / name).read_text(encoding="ascii") == "x"


def test_future_model_file_kept(tmp_path):
    call_record.configure(tmp_path)
    future = _day_file(tmp_path, "models", NOW.date() + timedelta(days=40))
    _record_now()
    assert future.exists()


def test_model_delete_failure_still_records(tmp_path, caplog):
    call_record.configure(tmp_path)
    old = _day_file(tmp_path, "models", NOW.date() - timedelta(days=90))

    def _refuse(_path):
        raise PermissionError("in use")
    with mock.patch.object(call_record.os, "remove", _refuse), \
            caplog.at_level(logging.WARNING, logger=call_record.__name__):
        _record_now()
    assert old.exists() and len(_rows(tmp_path)) == 1
    assert not [r for r in caplog.records if r.levelno == logging.WARNING]


# ----------------------------------------------------------------------
# the summary's model table (R6d)
# ----------------------------------------------------------------------

def _mrow(mode="code", prompt=100, output=10, cache_read=None):
    return {"time": "t", "session": "s", "mode": mode, "model": "m", "provider": "p",
            "prompt": prompt, "input": prompt, "output": output,
            "cache_read": cache_read, "cache_write": None,
            "stop_reason": "end_turn", "tools": []}


def _write(folder: Path, kind: str, day: str, rows: list[dict], tail: str = ""):
    with open(folder / ("%s-%s.jsonl" % (kind, day)), "a", encoding="ascii") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")
        fh.write(tail)


def _tool_row(tool="grep"):
    return {"time": "t", "session": "s", "mode": "code", "model": "m",
            "provider": "p", "tool": tool, "ms": 1.0, "is_error": False,
            "size": 5, "reason": ""}


def test_summary_without_model_rows(tmp_path, capsys):
    _write(tmp_path, "tools", "2026-11-21", [_tool_row()])
    assert call_record.summarize_models(str(tmp_path)).modes == []
    assert call_record.main(["summary", "--folder", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[2].split()[0] == "grep"
    assert "no model calls recorded" in out


def test_summary_only_model_rows(tmp_path, capsys):
    _write(tmp_path, "models", "2026-11-21", [_mrow("chat")])
    assert call_record.main(["summary", "--folder", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "no tool calls recorded" in out and "no records" not in out
    assert "chat" in out


def test_summary_skips_torn_model_line(tmp_path, capsys):
    _write(tmp_path, "models", "2026-11-21", [_mrow(), _mrow()],
           tail='{"time": "t", "mode": "co')
    _write(tmp_path, "models", "2026-11-20", [_mrow()], tail="[1, 2]\n")
    summary = call_record.summarize_models(str(tmp_path))
    assert summary.unreadable == 2 and summary.rows == 3
    assert summary.modes[0]["calls"] == 3
    assert call_record.main(["summary", "--folder", str(tmp_path)]) == 0
    assert "2 unreadable lines" in capsys.readouterr().out


def test_summary_large_model_folder(tmp_path):
    rows = [_mrow(mode=("code", "chat", "plan")[i % 3], prompt=i, output=i % 50,
                  cache_read=i // 2) for i in range(100000)]
    _write(tmp_path, "models", "2026-11-20", rows[:50000])
    _write(tmp_path, "models", "2026-11-21", rows[50000:])
    summary = call_record.summarize_models(str(tmp_path))
    assert sum(m["calls"] for m in summary.modes) == 100000
    assert summary.unreadable == 0 and summary.files == 2


def test_summary_not_read_calls(tmp_path):
    _write(tmp_path, "models", "2026-11-21",
           [_mrow(prompt=100, output=10, cache_read=50),
            _mrow(prompt=300, output=30, cache_read=None),
            _mrow(prompt=None, output=999, cache_read=999),
            _mrow(prompt="12", output=None, cache_read=None)])
    [code] = call_record.summarize_models(str(tmp_path)).modes
    assert (code["calls"], code["not_read"]) == (4, 2)
    assert (code["median_prompt"], code["median_output"]) == (200, 20)
    assert code["cache_share"] == 0.5          # 50 of 100: the read rows with a receipt


def test_summary_model_table_columns(tmp_path, capsys):
    _write(tmp_path, "models", "2026-11-21",
           [_mrow("code", 1000, 10, 900), _mrow("code", 3000, 30, 2100),
            _mrow("code", 2000, 20, 1000), _mrow("chat", 400, 4, None),
            _mrow("", None, None, None)])
    _write(tmp_path, "tools", "2026-11-21", [_tool_row()])
    assert call_record.main(["summary", "--folder", str(tmp_path)]) == 0
    lines = capsys.readouterr().out.splitlines()
    [at] = [i for i, line in enumerate(lines) if line.startswith("mode")]
    for column in ("mode", "calls", "not read", "median prompt", "median output",
                   "cache share"):
        assert column in lines[at]
    body = [line.split() for line in lines[at + 2:at + 5]]
    assert body[0] == ["code", "3", "0", "2000", "20", "67%"]
    assert body[1] == ["(none)", "1", "1", "-", "-", "-"]   # ties: by mode name
    assert body[2] == ["chat", "1", "0", "400", "4", "-"]


def test_rig_turn_row_and_summary(tmp_path, capsys):
    """Done-test: a rig turn through stream_turn writes one models row and the
    summary prints its mode."""
    from server.engine_rebuild import mode_state
    mode_state.set_mode("rig-session", "plan")
    try:
        call_record.configure(tmp_path)
        _call(_ctx(session="rig-session"), _usage(prompt=1234, out=56))
    finally:
        mode_state.clear("rig-session")
    [row] = _rows(tmp_path)
    assert row["mode"] == "plan" and row["prompt"] == 1234
    assert call_record.main(["summary", "--folder", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert [l.split()[:3] for l in out.splitlines() if l.startswith("plan")] == [
        ["plan", "1", "0"]]
