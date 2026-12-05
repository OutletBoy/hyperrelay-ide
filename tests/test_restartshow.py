"""keypool-c1a: a dropped attempt is told to the page and never saved.

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c1a-the-stream-split-and-the-dropped-attempt.md
(item 2 and plan check folds 1-4). When the retry wrapper (same key, or the
key pool) sends a model call again from the start, the turn handler sends
``AttemptDropped`` on, and the route's parts (``stream_parts.StreamParts``)
cut back to where that model call began and rewrite the saved draft.

Every test drives the real turn handler and/or the real pump
(``run_sse_loop``) over a scripted fake provider: no network, no key.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from server.engine_rebuild import api_client, stop_broker
from server.engine_rebuild.model_router import get_model_config
from server.engine_rebuild.refusal import make_refusal
from server.engine_rebuild.sse_format import format_sse_event
from server.engine_rebuild.steer_delivery import SteerDelivered
from server.engine_rebuild.stream_events import (
    AttemptDropped,
    InputTokensUsed,
    OutputTokensUsed,
    ProgressDelta,
    TextDelta,
    ThinkingDelta,
    ToolResultBlock,
    ToolUseBlock,
    TurnComplete,
    TurnError,
)
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import StreamRestarted, TurnContext, stream_turn
from server.routes.stream_parts import StreamParts

MODEL = "claude-opus-5-5"
SESSION = "restartshow"


# -- the turn handler over a scripted provider ------------------------------------

def _ctx():
    return TurnContext(
        messages=({"role": "user", "content": "hello"},),
        system_blocks=("system",),
        enabled_tools=(),
        model_config=get_model_config(MODEL),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED),
        session_id=SESSION,
        api_key="fixture-key",
    )


def _call(events):
    """One model call through the real ``stream_turn``: what the pump gets."""
    async def fake_stream(_ctx):
        for e in events:
            yield e

    async def collect():
        return [e async for e in stream_turn(_ctx(), fake_stream)]

    return asyncio.run(collect())


def _usage():
    return [InputTokensUsed(tokens=10), OutputTokensUsed(tokens=3)]


def _of(events, kind):
    return [e for e in events if isinstance(e, kind)]


def _result(events):
    return next(e for e in events if isinstance(e, TurnComplete)).result


@pytest.fixture(autouse=True)
def _no_stale_stop():
    stop_broker.clear_stop(SESSION)
    yield
    stop_broker.clear_stop(SESSION)


# -- the pump (run_sse_loop) with a chat file on disk ------------------------------

def _chat(tmp_path: Path) -> Path:
    path = tmp_path / "chat.json"
    path.write_text(json.dumps([
        {"id": "msg_user", "sender": "User", "message": "the ask"},
    ]), encoding="utf-8")
    return path


def _on_disk(chat_path: Path) -> list:
    from server.core.chat_io import load_chat_messages
    return load_chat_messages(chat_path)[1]


def _assistant(chat_path: Path) -> list:
    return [e for e in _on_disk(chat_path) if e.get("role") == "assistant"]


def _words(parts) -> str:
    return " ".join(p.get("text", "") for p in parts if p.get("type") in ("text", "thought", "progress"))


def _pump(events, chat_path, *, on_event=None, disk_log=None):
    """The real route loop over ``events``. ``on_event(e)`` runs as each event
    is pulled (a Stop press); ``disk_log`` collects the assistant drafts on
    disk after each event (what a reload would show then)."""
    from server.routes.engine_rebuild_stream import run_sse_loop

    async def agen():
        for e in events:
            if on_event is not None:
                on_event(e)
            yield e
            if disk_log is not None:
                disk_log.append((e, _assistant(chat_path)))

    handler = MagicMock()
    frames: list[str] = []
    handler.wfile.write = lambda b: frames.append(b.decode("utf-8"))
    config = MagicMock()
    config.model_config = get_model_config(MODEL)
    config.compilation_config = SimpleNamespace(provider="anthropic")
    config.base_url = ""
    tool_ctx = MagicMock()
    tool_ctx.session_id = SESSION
    with patch("server.routes.engine_rebuild_stream.run_agent_session", return_value=agen()):
        parts, entry_id, gone, stopped = run_sse_loop(
            handler=handler, config=config, tool_ctx=tool_ctx, dispatcher_fn=MagicMock(),
            chat_path=chat_path, agent_name="Claude", agent_id="claude-agent")
    return parts, entry_id, stopped, frames


def _tool_step():
    """A finished earlier step: a tool call, then its result."""
    return (_call([TextDelta(text="Reading the file. "),
                   ToolUseBlock(tool_use_id="toolu_1", name="read_file", input={"path": "a.py"}),
                   *_usage()])
            + [ToolResultBlock(tool_use_id="toolu_1", content="print(1)")])


# =================================================================================
# The turn handler sends the restart on (plan fold 1)
# =================================================================================

def test_a_restart_after_text_is_sent_on_as_attempt_dropped():
    out = _call([TextDelta(text="stale "), StreamRestarted(attempt=2),
                 TextDelta(text="whole"), *_usage()])
    dropped = _of(out, AttemptDropped)
    assert [(d.attempt, d.shown) for d in dropped] == [(2, True)]
    assert not _of(out, StreamRestarted)                      # still never passed on
    order = [type(e).__name__ for e in out if isinstance(e, (TextDelta, AttemptDropped))]
    assert order == ["TextDelta", "AttemptDropped", "TextDelta"]
    assert _result(out).response_text == "whole"             # the turn handler's own lists clear


def test_a_restart_before_any_output_says_nothing_was_shown():
    out = _call([StreamRestarted(attempt=2), TextDelta(text="whole"), *_usage()])
    assert [(d.attempt, d.shown) for d in _of(out, AttemptDropped)] == [(2, False)]


def test_negative_a_restart_after_only_receipts_and_a_captured_block_says_nothing_was_shown():
    """A usage receipt and a captured history block are never drawn."""
    from server.engine_rebuild.stream_events import ContentBlockCaptured
    out = _call([InputTokensUsed(tokens=5),
                 ContentBlockCaptured(index=0, block={"type": "text", "text": "x"}),
                 StreamRestarted(attempt=2), TextDelta(text="whole"), *_usage()])
    assert [d.shown for d in _of(out, AttemptDropped)] == [False]


def test_two_restarts_in_a_row_send_two_events():
    out = _call([TextDelta(text="one "), StreamRestarted(attempt=2),
                 ThinkingDelta(thinking="two"), StreamRestarted(attempt=3),
                 TextDelta(text="three"), *_usage()])
    assert [(d.attempt, d.shown) for d in _of(out, AttemptDropped)] == [(2, True), (3, True)]
    assert _result(out).response_text == "three"
    assert _result(out).thinking_text == ""


def test_an_ordinary_same_provider_retry_sends_the_same_event(monkeypatch):
    """Not pooled: today's same-key retry (api_client._retry_on_transient)."""
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    calls: list[int] = []

    async def bridge(_ctx):
        calls.append(1)
        if len(calls) == 1:
            yield TextDelta(text="half an ans")
            raise TurnError("connection_error", "dropped", retriable=True)
        yield TextDelta(text="the whole answer")
        for u in _usage():
            yield u

    async def collect():
        wrapped = lambda ctx: api_client._retry_on_transient(bridge, ctx)  # noqa: E731
        return [e async for e in stream_turn(_ctx(), wrapped)]

    out = asyncio.run(collect())
    assert len(calls) == 2
    assert [(d.attempt, d.shown) for d in _of(out, AttemptDropped)] == [(2, True)]
    assert _result(out).response_text == "the whole answer"


def test_the_event_is_a_general_wire_frame_with_its_fields():
    frame = format_sse_event(AttemptDropped(attempt=2, shown=True))
    head, data = frame.split("\n", 1)
    assert head == "event: attempt_dropped"
    payload = json.loads(data.split("data: ", 1)[1].strip())
    assert payload["attempt"] == 2 and payload["shown"] is True
    assert isinstance(payload["message"], str) and payload["message"].isascii()


def test_the_line_the_person_reads_is_true_whether_or_not_output_was_shown():
    shown = _of(_call([TextDelta(text="a"), StreamRestarted(attempt=2), *_usage()]), AttemptDropped)
    quiet = _of(_call([StreamRestarted(attempt=2), *_usage()]), AttemptDropped)
    assert "cleared" in shown[0].message
    assert "cleared" not in quiet[0].message and "starting again" in quiet[0].message


def test_a_restart_then_a_final_failure_keeps_only_the_last_attempt_and_the_error(tmp_path):
    chat = _chat(tmp_path)
    events = _call([TextDelta(text="stale "), StreamRestarted(attempt=2),
                    TextDelta(text="last try"),
                    TurnError("server_error", "The model is overloaded.", retriable=False)])
    parts, *_ = _pump(events, chat)
    assert parts == [{"type": "text", "text": "last try"}]
    saved = _on_disk(chat)
    assert "stale" not in json.dumps(saved)
    assert [e.get("role") for e in saved[1:]] == ["assistant", "error"]


def test_the_event_is_never_filed_with_the_key_pool_notices():
    """Plan fold 2: any provider's retry sends it, so it is not a key-pool notice."""
    from server.engine_rebuild import sse_event_catalog_notices, stream_events_notices
    assert not hasattr(stream_events_notices, "AttemptDropped")
    src = Path(sse_event_catalog_notices.__file__).read_text(encoding="utf-8")
    assert "AttemptDropped" not in src and "attempt_dropped" not in src


# =================================================================================
# The pump cuts the dropped attempt out of the parts and the draft
# =================================================================================

def test_a_restart_after_text_saves_none_of_the_dropped_text(tmp_path):
    chat = _chat(tmp_path)
    log: list = []
    events = _call([TextDelta(text="stale words "), StreamRestarted(attempt=2),
                    TextDelta(text="the whole answer"), *_usage()])
    parts, _id, _stopped, frames = _pump(events, chat, disk_log=log)
    assert _words(parts) == "the whole answer"
    assert "stale" not in json.dumps(_on_disk(chat))
    # the draft a reload reads right after the drop holds none of the dropped text
    after_drop = next(d for e, d in log if isinstance(e, AttemptDropped))
    assert "stale" not in json.dumps(after_drop)
    assert any(f.startswith("event: attempt_dropped") for f in frames)


def test_a_restart_before_any_text_saves_only_the_new_attempt(tmp_path):
    chat = _chat(tmp_path)
    events = _call([StreamRestarted(attempt=2), TextDelta(text="fresh"), *_usage()])
    parts, *_ = _pump(events, chat)
    assert parts == [{"type": "text", "text": "fresh"}]
    assert [e["content"] for e in _assistant(chat)] == [[{"type": "text", "text": "fresh"}]]


def test_a_reload_after_a_restart_that_empties_the_reply_finds_no_draft(tmp_path):
    """Plan fold 3: the draft is removed when the kept parts are empty, and the
    end of the stream never leaves the dropped text behind."""
    chat = _chat(tmp_path)
    log: list = []
    events = _call([ThinkingDelta(thinking="stale thought"), TextDelta(text="stale text"),
                    StreamRestarted(attempt=2), *_usage()])
    parts, *_ = _pump(events, chat, disk_log=log)
    assert parts == []
    before_drop = [d for e, d in log if isinstance(e, TextDelta)][-1]
    assert before_drop and "stale text" in json.dumps(before_drop)   # a draft was on disk
    assert _assistant(chat) == []                                    # and it is gone
    assert _on_disk(chat)[0]["id"] == "msg_user"                     # the ask stays


def test_negative_a_restart_with_nothing_written_does_not_touch_the_chat_file(tmp_path):
    chat = _chat(tmp_path)
    before = chat.read_bytes()
    parts, *_ = _pump([AttemptDropped(attempt=2, shown=False)], chat)
    assert parts == [] and chat.read_bytes() == before


def test_a_restart_after_a_finished_tool_step_keeps_that_step(tmp_path):
    chat = _chat(tmp_path)
    events = _tool_step() + _call([
        TextDelta(text="stale second step "),
        ToolUseBlock(tool_use_id="toolu_2", name="write_file", input={"path": "b.py"}),
        StreamRestarted(attempt=2),
        TextDelta(text="It prints 1."), *_usage()])
    parts, *_ = _pump(events, chat)
    assert [p["type"] for p in parts] == ["text", "tool_use", "tool_result", "text"]
    assert parts[1]["id"] == "toolu_1" and parts[2]["tool_use_id"] == "toolu_1"
    assert parts[3]["text"] == "It prints 1."
    saved = json.dumps(_on_disk(chat))
    assert "toolu_2" not in saved and "stale second step" not in saved   # the dropped tool request goes
    assert "toolu_1" in saved and "print(1)" in saved


def test_a_restart_that_empties_a_later_step_keeps_the_earlier_step_on_disk(tmp_path):
    chat = _chat(tmp_path)
    events = _tool_step() + _call([TextDelta(text="stale"), StreamRestarted(attempt=2), *_usage()])
    parts, *_ = _pump(events, chat)
    assert [p["type"] for p in parts] == ["text", "tool_use", "tool_result"]
    [entry] = _assistant(chat)
    assert entry["content"] == parts


def test_two_restarts_in_a_row_keep_only_the_third_attempt(tmp_path):
    chat = _chat(tmp_path)
    events = _call([TextDelta(text="first "), StreamRestarted(attempt=2),
                    ThinkingDelta(thinking="second"), ProgressDelta(text="note two"),
                    StreamRestarted(attempt=3), TextDelta(text="third"), *_usage()])
    parts, *_ = _pump(events, chat)
    assert parts == [{"type": "text", "text": "third"}]
    saved = json.dumps(_on_disk(chat))
    assert "first" not in saved and "second" not in saved and "note two" not in saved


def test_a_restart_then_a_refusal_saves_only_the_refusal_card(tmp_path):
    chat = _chat(tmp_path)
    events = _call([TextDelta(text="stale words "), StreamRestarted(attempt=2),
                    make_refusal("anthropic", "cyber", None, "stop_reason=refusal"), *_usage()])
    parts, *_ = _pump(events, chat)
    assert [p["type"] for p in parts] == ["refusal"]
    assert "stale" not in json.dumps(_on_disk(chat))


def test_a_restart_then_stop_keeps_todays_interrupted_path(tmp_path):
    chat = _chat(tmp_path)
    events = _call([TextDelta(text="stale "), StreamRestarted(attempt=2),
                    TextDelta(text="fresh half"), TextDelta(text=" never shown"), *_usage()])

    def press_stop_after_fresh(e):
        # Pressed after "fresh half" was shown, as the next word is pulled
        # (stopall-a-fix item 5: a word pulled after the cut is never shown).
        if isinstance(e, TextDelta) and e.text == " never shown":
            stop_broker.set_stop(SESSION)

    parts, _id, stopped, _f = _pump(events, chat, on_event=press_stop_after_fresh)
    assert stopped is True
    assert len(parts) == 1 and parts[0]["text"].startswith("fresh half")
    assert parts[0]["text"].endswith("[interrupted]")
    assert "stale" not in json.dumps(_on_disk(chat))


def test_a_restart_in_a_continued_model_call_keeps_the_earlier_calls_text(tmp_path):
    """A turn of two model calls with no tool between them (the loop continued
    a cut reply): a restart in the second call drops only the second call."""
    chat = _chat(tmp_path)
    events = (_call([TextDelta(text="The first half, "), *_usage()])
              + _call([TextDelta(text="stale "), StreamRestarted(attempt=2),
                       TextDelta(text="and the second half."), *_usage()]))
    parts, *_ = _pump(events, chat)
    assert _words(parts) == "The first half, and the second half."
    assert parts == [{"type": "text", "text": "The first half, and the second half."}]


def test_a_restart_in_a_continued_call_after_a_note_keeps_the_earlier_note(tmp_path):
    chat = _chat(tmp_path)
    events = (_call([ProgressDelta(text="Checking."), *_usage()])
              + _call([ProgressDelta(text=" stale"), StreamRestarted(attempt=2),
                       TextDelta(text="Done."), *_usage()]))
    parts, *_ = _pump(events, chat)
    assert parts == [{"type": "progress", "text": "Checking."}, {"type": "text", "text": "Done."}]


def test_a_restart_after_a_steer_seal_drops_only_the_new_entrys_attempt(tmp_path):
    chat = _chat(tmp_path)
    events = (_tool_step()
              + [SteerDelivered(messages=(), count=1)]
              + _call([TextDelta(text="stale one"),
                       ToolUseBlock(tool_use_id="toolu_s", name="read_file", input={}),
                       ThinkingDelta(thinking="stale two"), TextDelta(text="stale three"),
                       StreamRestarted(attempt=2),
                       TextDelta(text="After your note: done."), *_usage()]))
    parts, entry_id, *_ = _pump(events, chat)
    assert parts == [{"type": "text", "text": "After your note: done."}]
    entries = _assistant(chat)
    assert len(entries) == 2 and entries[0]["completed"] is True     # the sealed first part
    assert [p["type"] for p in entries[0]["content"]] == ["text", "tool_use", "tool_result"]
    assert entries[1]["id"] == entry_id and "stale" not in json.dumps(entries)


# =================================================================================
# The agent runner never runs a dropped attempt's tool call (review fix round 1)
# =================================================================================

def _runner_config(tmp_path):
    from server.engine_rebuild.agent_loop import AgentLoopConfig
    from server.engine_rebuild.assembler import PromptCompilationConfig
    from server.engine_rebuild.effort_system import EffortLevel
    from server.engine_rebuild.workload import WorkloadKind
    cc = PromptCompilationConfig(
        agent_name="Claude", agent_id="claude-agent", provider="anthropic", model=MODEL,
        project_root=str(tmp_path), relay_dir=str(tmp_path),
        enabled_tools=(), session_context={},
    )
    return AgentLoopConfig(
        compilation_config=cc, model_config=get_model_config(MODEL),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED),
        effort_level=EffortLevel.HIGH, workload_kind=WorkloadKind.INTERACTIVE,
        messages=({"role": "user", "content": "the ask"},),
        enabled_tools=(), session_id=SESSION, api_key="fixture-key",
    )


def _tu(tool_id, name="write_file"):
    return ToolUseBlock(tool_use_id=tool_id, name=name, input={"path": f"{tool_id}.py"})


def _run_session(tmp_path, monkeypatch, calls):
    """The real ``run_agent_session`` over the real agent loop and turn handler.
    ``calls`` holds what the fake provider streams for each model call (a call
    past the script answers in plain text). Returns (the runner's events, the
    tool ids the dispatcher ran, the history each model call was sent)."""
    import copy
    from server.engine_rebuild import agent_runner
    from server.engine_rebuild.agent_loop import run_agent_loop as real_loop
    from server.engine_rebuild.tool_base import ToolContext
    from server.engine_rebuild.tool_dispatcher import DispatchLogEntry
    sent: list = []

    async def fake_stream(ctx):
        sent.append(copy.deepcopy(ctx.messages))
        script = calls[len(sent) - 1] if len(sent) <= len(calls) else [TextDelta(text="done")]
        for e in [*script, *_usage()]:
            yield e

    monkeypatch.setattr(agent_runner, "run_agent_loop",
                        lambda cfg: real_loop(cfg, stream_fn=fake_stream))
    ran: list[str] = []

    async def dispatch(tu, _ctx, *, approved_ids=None):
        ran.append(tu.tool_use_id)
        return (ToolResultBlock(tool_use_id=tu.tool_use_id, content=f"ran {tu.tool_use_id}"),
                DispatchLogEntry(tool_name=tu.name, duration_ms=1.0, is_error=False, content_size=1))

    tool_ctx = ToolContext(session_id=SESSION, agent_id="claude-agent",
                           working_dir=str(tmp_path), staging_area=None)

    async def drain():
        return [e async for e in agent_runner.run_agent_session(
            _runner_config(tmp_path), tool_ctx, dispatch)]

    return asyncio.run(drain()), ran, sent


def _paired(parts) -> bool:
    """Every saved tool result has its request, and every request its result."""
    uses = [p["id"] for p in parts if p["type"] == "tool_use"]
    results = [p["tool_use_id"] for p in parts if p["type"] == "tool_result"]
    return sorted(uses) == sorted(results) and len(set(uses)) == len(uses)


def _history_tool_ids(messages) -> tuple[list, list]:
    """(tool_use ids in assistant turns, tool_result ids in user turns)."""
    uses, results = [], []
    for m in messages:
        if isinstance(m.get("content"), list):
            for b in m["content"]:
                if b.get("type") == "tool_use":
                    uses.append(b["id"])
                elif b.get("type") == "tool_result":
                    results.append(b["tool_use_id"])
    return uses, results


def test_runner_a_dropped_attempts_tool_call_never_runs_and_is_never_saved(tmp_path, monkeypatch):
    """The replay mints a fresh id (toolu_3), so the id guard alone never caught it."""
    events, ran, sent = _run_session(tmp_path, monkeypatch, [
        [TextDelta(text="stale "), _tu("toolu_2"), StreamRestarted(attempt=2),
         TextDelta(text="Writing it."), _tu("toolu_3")],
    ])
    assert ran == ["toolu_3"]
    assert _of(events, AttemptDropped), "the runner passes the event on"
    assert [e.tool_use_id for e in _of(events, ToolUseBlock)] == ["toolu_2", "toolu_3"]
    # the next model call is sent only the replay's call and its result
    assert _history_tool_ids(sent[1]) == (["toolu_3"], ["toolu_3"])
    chat = _chat(tmp_path)
    parts, *_ = _pump(events, chat)
    assert _paired(parts)
    saved = json.dumps(_on_disk(chat))
    assert "toolu_2" not in saved and "stale" not in saved
    assert "toolu_3" in saved and "ran toolu_3" in saved


def test_runner_a_replay_with_the_same_tool_id_runs_it_once_and_saves_its_request(tmp_path, monkeypatch):
    """A provider that replays the same id: the route cut the first request, so
    the replay's copy must reach it again, or the saved result has no request."""
    events, ran, sent = _run_session(tmp_path, monkeypatch, [
        [_tu("toolu_2"), StreamRestarted(attempt=2), _tu("toolu_2")],
    ])
    assert ran == ["toolu_2"]
    assert _history_tool_ids(sent[1]) == (["toolu_2"], ["toolu_2"])
    chat = _chat(tmp_path)
    parts, *_ = _pump(events, chat)
    assert [p["type"] for p in parts] == ["tool_use", "tool_result", "text"]
    assert _paired(parts)


def test_runner_a_drop_after_a_tool_call_in_an_earlier_model_call_keeps_that_call(tmp_path, monkeypatch):
    events, ran, sent = _run_session(tmp_path, monkeypatch, [
        [TextDelta(text="Reading the file. "), _tu("toolu_1", "read_file")],
        [TextDelta(text="stale "), _tu("toolu_2"), StreamRestarted(attempt=2),
         TextDelta(text="It prints 1.")],
    ])
    assert ran == ["toolu_1"]
    assert len(sent) == 2, "the replay asked for no tool, so the turn ends"
    chat = _chat(tmp_path)
    parts, *_ = _pump(events, chat)
    assert [p["type"] for p in parts] == ["text", "tool_use", "tool_result", "text"]
    assert parts[1]["id"] == "toolu_1" and parts[2]["tool_use_id"] == "toolu_1"
    assert parts[3]["text"] == "It prints 1."
    assert _paired(parts)
    saved = json.dumps(_on_disk(chat))
    assert "toolu_2" not in saved and "ran toolu_1" in saved


def test_runner_two_drops_in_a_row_run_only_the_last_attempts_call(tmp_path, monkeypatch):
    events, ran, sent = _run_session(tmp_path, monkeypatch, [
        [_tu("toolu_2"), StreamRestarted(attempt=2), _tu("toolu_3"),
         StreamRestarted(attempt=3), _tu("toolu_4")],
    ])
    assert ran == ["toolu_4"]
    assert [d.attempt for d in _of(events, AttemptDropped)] == [2, 3]
    assert _history_tool_ids(sent[1]) == (["toolu_4"], ["toolu_4"])
    chat = _chat(tmp_path)
    parts, *_ = _pump(events, chat)
    assert _paired(parts)
    saved = json.dumps(_on_disk(chat))
    assert "toolu_2" not in saved and "toolu_3" not in saved


def test_negative_runner_a_repeated_id_inside_one_attempt_still_runs_once(tmp_path, monkeypatch):
    """The fix clears the id guard only at a drop; inside one attempt it holds."""
    events, ran, _sent = _run_session(tmp_path, monkeypatch, [
        [_tu("toolu_5"), _tu("toolu_5")],
    ])
    assert ran == ["toolu_5"]
    assert [e.tool_use_id for e in _of(events, ToolUseBlock)] == ["toolu_5"]


def test_negative_runner_no_drop_runs_every_call_of_the_attempt(tmp_path, monkeypatch):
    _events, ran, _sent = _run_session(tmp_path, monkeypatch, [
        [_tu("toolu_6"), _tu("toolu_7")],
    ])
    assert ran == ["toolu_6", "toolu_7"]


# =================================================================================
# StreamParts directly: the start point and the draft
# =================================================================================

def test_parts_without_a_chat_file_still_roll_back():
    acc = StreamParts(chat_path=None, entry_id="msg_x", sender="s", target="t", config=None)
    for e in (TextDelta(text="kept"), TurnComplete(result=None)):
        acc.take(e)
    acc.take(TextDelta(text=" stale"))
    acc.take(AttemptDropped(attempt=2, shown=True))
    acc.take(TextDelta(text=" new"))
    acc.finish()
    assert acc.parts == [{"type": "text", "text": "kept new"}]


def test_negative_a_drop_with_nothing_new_since_the_start_does_not_rewrite_the_draft(tmp_path, monkeypatch):
    """A key rotated before any output: nothing to cut, so no write."""
    from server.routes import stream_parts
    chat = _chat(tmp_path)
    acc = StreamParts(chat_path=chat, entry_id="msg_x", sender="s", target="t", config=None)
    acc.take(TextDelta(text="kept"))
    acc.take(TurnComplete(result=None))
    writes: list = []
    monkeypatch.setattr(stream_parts, "_upsert_assistant_entry", lambda **k: writes.append(k))
    monkeypatch.setattr(stream_parts, "_drop_unfinished_entry", lambda *a: writes.append(a))
    acc.take(AttemptDropped(attempt=2, shown=False))
    assert writes == []
    acc.take(TextDelta(text=" more"))
    acc.take(AttemptDropped(attempt=3, shown=True))
    assert writes and writes[-1]["content"] == [{"type": "text", "text": "kept"}]


def test_a_draft_removal_that_fails_is_tried_again_at_the_stream_end(tmp_path, monkeypatch):
    """Fail closed: a disk error while removing the emptied draft never
    leaves the dropped text behind once the stream ends."""
    from server.routes import chat_history_writer, stream_parts
    chat = _chat(tmp_path)
    acc = StreamParts(chat_path=chat, entry_id="msg_x", sender="s", target="t", config=None)
    acc.take(TextDelta(text="stale"))
    real = chat_history_writer._drop_unfinished_entry
    tries: list = []

    def flaky(path, entry_id):
        tries.append(entry_id)
        if len(tries) == 1:
            raise OSError("disk busy")
        return real(path, entry_id)

    monkeypatch.setattr(stream_parts, "_drop_unfinished_entry", flaky)
    acc.take(AttemptDropped(attempt=2, shown=True))
    assert "stale" in json.dumps(_assistant(chat))                 # the first try failed
    acc.finish()
    assert len(tries) == 2 and _assistant(chat) == []
    acc.finish()                                                     # removed: not tried again
    assert len(tries) == 2


def test_negative_finish_with_parts_never_removes_the_draft(tmp_path):
    chat = _chat(tmp_path)
    acc = StreamParts(chat_path=chat, entry_id="msg_x", sender="s", target="t", config=None)
    acc.take(TextDelta(text="kept"))
    acc.finish()
    assert [e["content"] for e in _assistant(chat)] == [[{"type": "text", "text": "kept"}]]


def test_a_draft_removed_by_a_revert_is_not_recreated_empty(tmp_path):
    """The rollback never writes an empty entry; a draft another hand removed
    stays removed when the rollback empties the reply."""
    chat = _chat(tmp_path)
    acc = StreamParts(chat_path=chat, entry_id="msg_x", sender="s", target="t", config=None)
    acc.take(TextDelta(text="stale"))
    chat.write_text(json.dumps([{"id": "msg_user", "sender": "User", "message": "the ask"}]),
                    encoding="utf-8")                                 # a revert removed it
    acc.take(AttemptDropped(attempt=2, shown=True))
    assert _assistant(chat) == []


def test_negative_a_finished_entry_with_the_same_id_is_never_removed(tmp_path):
    from server.routes.chat_history_writer import _drop_unfinished_entry
    chat = _chat(tmp_path)
    data = json.loads(chat.read_text(encoding="utf-8"))
    data.append({"id": "msg_done", "role": "assistant", "content": [{"type": "text", "text": "x"}],
                 "completed": True})
    chat.write_text(json.dumps(data), encoding="utf-8")
    assert _drop_unfinished_entry(chat, "msg_done") is False
    assert [e["id"] for e in _assistant(chat)] == ["msg_done"]


def test_negative_the_drop_never_removes_a_user_or_error_entry(tmp_path):
    from server.routes.chat_history_writer import _drop_unfinished_entry
    chat = _chat(tmp_path)
    assert _drop_unfinished_entry(chat, "msg_user") is False
    assert _on_disk(chat)[0]["id"] == "msg_user"
    assert _drop_unfinished_entry(tmp_path / "missing.json", "msg_x") is False


def test_dataclass_fields_and_catalog_schema_agree():
    from server.engine_rebuild.sse_event_catalog import WireEventCatalog
    entry = next(e for e in WireEventCatalog.json_schema()["events"] if e["name"] == "attempt_dropped")
    fields = {f.name for f in dataclasses.fields(AttemptDropped)}
    assert set(entry["payload_schema"]["properties"]) == fields
    assert set(entry["payload_schema"]["required"]) == fields
