"""keypool-c1c -- the reply is saved across keys (GP7b job 4, part 1c).

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c1c-the-reply-is-saved-across-keys.md
(items 1-3; items 4-5 are in tests/test_keypool_continue.py). A fake provider
drives every test: fixture keys, a temporary folder, no network.

* Item 1: ``PoolPaused`` ends the reply FINISHED -- stop reason ``pool_paused``,
  the keys-paused card saved as the reply's last part, the entry marked
  ``stop_reason: "pool_paused"``; the finish check never auto-continues it,
  a token budget set or not.
* Item 2: a Stop while every key rests saves the same way, the card marked
  stopped by you, with no text yet as well; a Stop at any other moment is
  today's interrupt.
* Item 3: the route's interrupt helpers and final save moved to stream_parts.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from server.core.chat_io import load_chat_messages
from server.engine_rebuild import api_client, google_stream, key_pool_stream as kps, stop_broker
from server.engine_rebuild.completion_detector import (
    ACTION_AUTO_CONTINUE, ACTION_POOL_PAUSED, evaluate_turn_result,
)
from server.engine_rebuild.key_pool_errors import CREDIT, RATE
from server.engine_rebuild.key_pool_state import KeyPoolState
from server.engine_rebuild.model_router import get_model_config
from server.engine_rebuild.stream_events import (
    KeyWaiting, PoolPaused, TextDelta, TurnComplete, TurnError, TurnResult,
)
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.token_budget import TokenBudget
from server.engine_rebuild.turn_handler import TurnContext, stream_turn
from server.engine_rebuild.workload import WorkloadKind
from server.key_pool_store import PoolMember, ResolvedPool
from server.routes import stream_parts
from server.routes.chat_history_writer import _upsert_assistant_entry

GEMINI = "gemini-2.5-flash"
SESSION = "kprp-session"
GOOGLE_RATE = json.dumps({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                                    "message": "Resource has been exhausted (e.g. check quota)."}})


def _rate(retry_after=None):
    return TurnError("client_error", "429 Too Many Requests", retriable=True,
                     upstream_body=GOOGLE_RATE, status=429, retry_after_s=retry_after)


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def _handle(tmp_path, clock, n=2, state=None):
    members = tuple(PoolMember("m%d" % i, "Key %d" % i, "fixture-key-%d" % i, "")
                    for i in range(1, n + 1))
    state = state or KeyPoolState(str(tmp_path), clock=clock)
    return kps.KeyPoolHandle(ResolvedPool("pool_w", "Work", "google", members), state)


def _k(i):
    return "fixture-key-%d" % i


class Provider:
    """Each key answers from its own script, one step a call; a step is a
    list of events, ending in an exception to raise there."""

    def __init__(self, **scripts):
        self.scripts = {k: list(v) for k, v in scripts.items()}
        self.keys: list = []

    async def __call__(self, context):
        self.keys.append(context.api_key)
        script = self.scripts.get(context.api_key) or [[TextDelta(text="(no script)")]]
        step = script.pop(0) if len(script) > 1 else script[0]
        for item in (step if isinstance(step, list) else [step]):
            if isinstance(item, BaseException):
                raise item
            yield item


def _ctx(handle, model=GEMINI):
    return TurnContext(
        messages=({"role": "user", "content": "hello"},),
        system_blocks=("system",),
        enabled_tools=(),
        model_config=get_model_config(model),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED),
        session_id=SESSION,
        api_key=handle.current().api_key if handle else "single-fixture-key",
        key_pool=handle,
    )


@pytest.fixture(autouse=True)
def _no_stale_stop():
    stop_broker.clear_stop(SESSION)
    yield
    stop_broker.clear_stop(SESSION)


def _chat(tmp_path: Path, extra=()) -> Path:
    path = tmp_path / "chat.json"
    path.write_text(json.dumps([{"id": "msg_user", "sender": "User", "message": "the ask"},
                                *extra]), encoding="utf-8")
    return path


def _assistant(chat_path: Path) -> list:
    return [e for e in load_chat_messages(chat_path)[1] if e.get("role") == "assistant"]


def _reply(tmp_path, monkeypatch, handle, clock, provider, *, model=GEMINI, chat=None,
           stop_on=None, on_tick=None, fail_on=None):
    """One reply through the real route loop (run_sse_loop) and the route's own
    final save (stream_parts.save_reply), exactly as ``_stream`` calls them.

    ``stop_on``: press Stop as the route is handed the first event of this
    type (the pump sees it before its next pull). ``on_tick``: called on each
    wait tick (a Stop pressed during the wait's sleep). ``fail_on``: the page
    is gone when this frame name is written (a closed tab)."""
    from server.routes import engine_rebuild_stream as route
    monkeypatch.setattr(google_stream, "stream_google", provider)
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)

    async def _sleep(seconds):
        clock.now += seconds
        if on_tick is not None:
            on_tick()
    monkeypatch.setattr(kps, "_sleep", _sleep)
    context = _ctx(handle, model)

    async def session(*a, **k):
        async for event in stream_turn(context, api_client.stream_api_call):
            yield event
            # Stop is pressed once the event is shown (stopall-a-fix item 5:
            # an event pulled after the cut is never shown).
            if stop_on is not None and isinstance(event, stop_on):
                stop_broker.set_stop(SESSION)

    handler = MagicMock()
    frames: list = []

    def write(b):
        text = b.decode("utf-8")
        if fail_on and text.startswith("event: %s" % fail_on):
            raise BrokenPipeError("the page is gone")
        frames.append(text)
    handler.wfile.write = write
    config = SimpleNamespace(key_pool=handle, model_config=get_model_config(model))
    tool_ctx = MagicMock()
    tool_ctx.session_id = SESSION
    chat = chat or _chat(tmp_path)
    with patch.object(route, "run_agent_session", side_effect=session):
        parts, entry_id, gone, stopped = route.run_sse_loop(
            handler=handler, config=config, tool_ctx=tool_ctx, dispatcher_fn=MagicMock(),
            chat_path=chat, agent_name="Gemini", agent_id="gemini-agent")
    entry = stream_parts.save_reply(chat, entry_id, "Gemini", "gemini-agent", parts, gone or stopped)
    return SimpleNamespace(parts=parts, stopped=stopped, gone=gone, entry=entry, chat=chat,
                           frames=frames)


def _card(parts):
    cards = [p for p in parts if p.get("type") == stream_parts.POOL_CARD]
    assert len(cards) == 1, parts
    assert parts[-1] is cards[0]                              # the card is the last part
    return cards[0]


def _texts(parts):
    return [p["text"] for p in parts if p.get("type") == "text"]


# =================================================================================
# Item 1: the finish check -- a paused reply never restarts by itself
# =================================================================================

def _result(stop_reason):
    return TurnResult("kept", "", (), 10, 5, stop_reason, WorkloadKind.INTERACTIVE)


@pytest.mark.parametrize("budget", [TokenBudget(target_tokens=100_000), None],
                         ids=["budget_set", "no_budget"])
def test_a_paused_reply_is_terminal_with_or_without_a_token_budget(budget):
    verdict = evaluate_turn_result(_result("pool_paused"), turn_count=1, max_turns=50,
                                   token_budget=budget)
    assert verdict.should_continue is False
    assert verdict.next_action == ACTION_POOL_PAUSED


def test_negative_the_same_budget_continues_a_finished_reply():
    """The budget is live: without the paused branch it would restart."""
    verdict = evaluate_turn_result(_result("end_turn"), turn_count=1, max_turns=50,
                                   token_budget=TokenBudget(target_tokens=100_000))
    assert verdict.should_continue is True and verdict.next_action == ACTION_AUTO_CONTINUE


def _loop_config(budget):
    from server.engine_rebuild.agent_loop import AgentLoopConfig
    from server.engine_rebuild.assembler import PromptCompilationConfig
    return AgentLoopConfig(
        compilation_config=PromptCompilationConfig(
            agent_name="alpha", agent_id="agent-alpha", provider="google", model=GEMINI,
            project_root=".", relay_dir="relay", enabled_tools=(),
            session_context={"is_interactive": True}, interaction_mode="code"),
        model_config=get_model_config(GEMINI),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED),
        effort_level=None,
        workload_kind=WorkloadKind.INTERACTIVE,
        messages=({"role": "user", "content": "start"},),
        enabled_tools=(),
        token_budget=budget,
        session_id=SESSION,
        max_turns=4,
    )


@pytest.mark.parametrize("ends,calls", [
    ([PoolPaused("pool_w", "Work", "All keys in Work are paused.")], 1),
    ([TextDelta(text="more")], 4),                            # negative: the budget restarts it
], ids=["paused_is_sent_once", "negative_a_finished_reply_is_auto_continued"])
def test_the_real_loop_with_a_token_budget_never_restarts_a_paused_reply(ends, calls):
    from server.engine_rebuild.agent_loop import run_agent_loop
    sent: list = []

    async def stream_fn(ctx):
        sent.append(ctx)
        for e in ends:
            yield e

    async def drain():
        return [e async for e in run_agent_loop(
            _loop_config(TokenBudget(target_tokens=1_000_000)), stream_fn=stream_fn)]

    out = asyncio.run(drain())
    assert len(sent) == calls
    results = [e.result for e in out if isinstance(e, TurnComplete)]
    assert results[-1].stop_reason == ("pool_paused" if calls == 1 else "end_turn")


# =================================================================================
# Item 1: every key resting -- the reply is saved finished, with the card
# =================================================================================

# An unknown model (no manifest row: the safe floor) on the same pool behaves the same.
@pytest.mark.parametrize("model", [GEMINI, "gemini-future-9"], ids=["gemini", "unknown_model"])
def test_every_key_resting_saves_one_finished_reply_with_the_card(tmp_path, monkeypatch, model):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(**{_k(1): [_rate()], _k(2): [_rate()]})
    run = _reply(tmp_path, monkeypatch, handle, clock, provider, model=model)

    card = _card(run.parts)
    assert card["stopped_by_you"] is False
    assert [(r["key"], r["kind"]) for r in card["reasons"]] == [("Key 1", RATE), ("Key 2", RATE)]
    assert [r["id"] for r in card["reasons"]] == ["m1", "m2"]      # keypool-c2b item 1
    assert card["first_back_at"] and "Both keys in Work are paused" in card["message"]
    assert run.stopped is False
    # The reload: one assistant entry, finished, marked paused, no interrupt.
    saved = _assistant(run.chat)
    assert len(saved) == 1
    entry = saved[0]
    assert entry["completed"] is True and entry["interrupted"] is False
    assert entry["stop_reason"] == "pool_paused"
    assert entry["content"] == run.parts
    disk = run.chat.read_text(encoding="utf-8")
    assert "[interrupted]" not in disk and "fixture-key" not in disk
    assert "event: pool_paused" in "".join(run.frames)


def test_text_kept_then_every_key_resting_saves_the_text_then_the_card(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(**{_k(1): [[TextDelta(text="Hello wor"), _rate()]], _k(2): [_rate()]})
    run = _reply(tmp_path, monkeypatch, handle, clock, provider)
    assert [p["type"] for p in run.parts] == ["text", stream_parts.POOL_CARD]
    assert _texts(run.parts) == ["Hello wor"]
    (entry,) = _assistant(run.chat)
    assert entry["stop_reason"] == "pool_paused" and entry["completed"] is True
    assert entry["content"][0] == {"type": "text", "text": "Hello wor"}


def test_a_pool_paused_before_any_send_still_saves_the_card(tmp_path, monkeypatch):
    """No text, no request: the card alone is drafted before the save, so the
    final save (which never creates an entry) has one to finish."""
    clock = Clock()
    state = KeyPoolState(str(tmp_path), clock=clock)
    for mid in ("m1", "m2"):
        for _lap in range(3):
            state.record_failure("pool_w", mid, CREDIT)
            clock.now += 50
    handle = _handle(tmp_path, clock, state=state)
    provider = Provider(**{_k(1): [[TextDelta(text="never")]]})
    run = _reply(tmp_path, monkeypatch, handle, clock, provider)
    assert provider.keys == []
    assert [p["type"] for p in run.parts] == [stream_parts.POOL_CARD]
    (entry,) = _assistant(run.chat)
    assert entry["stop_reason"] == "pool_paused" and entry["completed"] is True
    assert run.entry is not None and run.entry["id"] == entry["id"]


def test_the_card_is_never_read_to_the_model_on_the_next_turn(tmp_path, monkeypatch):
    from server.routes import stream_request_parser as parser
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(**{_k(1): [[TextDelta(text="Hello wor"), _rate()]], _k(2): [_rate()]})
    run = _reply(tmp_path, monkeypatch, handle, clock, provider)
    monkeypatch.setattr(parser.state, "chats_dir", str(tmp_path))
    history = parser._load_chat_history(run.chat.name, "gemini-agent")
    sent = json.dumps(history)
    assert "Hello wor" in sent
    assert "paused" not in sent and "Key 1" not in sent and "Work" not in sent


# =================================================================================
# Item 2: Stop while every key rests
# =================================================================================

def _stop():
    stop_broker.set_stop(SESSION)


@pytest.mark.parametrize("where", ["pump", "wait"], ids=["seen_by_the_pump", "seen_by_the_wait"])
def test_stop_during_the_wait_with_no_text_yet_saves_the_card_stopped_by_you(
        tmp_path, monkeypatch, where):
    clock = Clock()
    handle = _handle(tmp_path, clock, n=1)
    provider = Provider(**{_k(1): [_rate(retry_after=600), [TextDelta(text="never")]]})
    run = _reply(tmp_path, monkeypatch, handle, clock, provider,
                 stop_on=KeyWaiting if where == "pump" else None,
                 on_tick=_stop if where == "wait" else None)
    assert provider.keys == [_k(1)]                          # no request after the Stop
    assert run.stopped is True
    card = _card(run.parts)
    assert card["stopped_by_you"] is True
    assert card["message"].startswith("You stopped this reply while the only key in Work")
    # What the waiting notice carried, and the pool read at the Stop.
    assert card["pool_id"] == "pool_w" and card["pool_name"] == "Work"
    assert card["next_try_s"] > 0 and "resting" in card["waiting_message"]
    (reason,) = card["reasons"]
    assert reason["key"] == "Key 1" and reason["kind"] == RATE
    assert reason["id"] == "m1"                                   # keypool-c2b item 1
    assert reason["back_at"] > clock.now and card["first_back_at"] == reason["back_at"]
    (entry,) = _assistant(run.chat)
    assert entry["completed"] is True and entry["interrupted"] is False
    assert entry["stop_reason"] == "pool_paused"
    assert "[interrupted]" not in run.chat.read_text(encoding="utf-8")


@pytest.mark.parametrize("where", ["pump", "wait"], ids=["seen_by_the_pump", "seen_by_the_wait"])
def test_stop_during_the_wait_with_text_kept_saves_the_text_then_the_card(
        tmp_path, monkeypatch, where):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(**{_k(1): [[TextDelta(text="Hello wor"), _rate(retry_after=600)]],
                           _k(2): [_rate(retry_after=600)]})
    run = _reply(tmp_path, monkeypatch, handle, clock, provider,
                 stop_on=KeyWaiting if where == "pump" else None,
                 on_tick=_stop if where == "wait" else None)
    assert [p["type"] for p in run.parts] == ["text", stream_parts.POOL_CARD]
    assert _texts(run.parts) == ["Hello wor"]                # nothing added, nothing lost
    card = run.parts[-1]
    assert card["stopped_by_you"] is True
    assert card["message"].startswith("You stopped this reply while every key in Work")
    assert [r["key"] for r in card["reasons"]] == ["Key 1", "Key 2"]
    assert [r["id"] for r in card["reasons"]] == ["m1", "m2"]      # keypool-c2b item 1
    assert all(r["back_at"] and r["back_at"] > clock.now for r in card["reasons"])
    assert card["first_back_at"] == min(r["back_at"] for r in card["reasons"])
    (entry,) = _assistant(run.chat)
    assert entry["stop_reason"] == "pool_paused" and entry["interrupted"] is False


def test_a_key_this_reply_rested_but_the_state_forgot_still_shows_its_return_time(
        tmp_path, monkeypatch):
    """The card takes the later of the shared state's rest and this reply's
    own (another chat's good answer can clear the state mid-wait)."""
    clock = Clock()
    handle = _handle(tmp_path, clock, n=1)

    def forget_then_stop():
        handle.state.record_success("pool_w", "m1", GEMINI)
        _stop()
    provider = Provider(**{_k(1): [_rate(), [TextDelta(text="never")]]})
    run = _reply(tmp_path, monkeypatch, handle, clock, provider, on_tick=forget_then_stop)
    (reason,) = _card(run.parts)["reasons"]
    assert reason["back_at"] is not None and reason["back_at"] > clock.now


def test_negative_stop_while_a_key_sends_is_todays_interrupt(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(**{_k(1): [[TextDelta(text="Hello"), TextDelta(text=" there"),
                                    TextDelta(text=" friend.")]]})
    run = _reply(tmp_path, monkeypatch, handle, clock, provider, stop_on=TextDelta)
    assert run.stopped is True
    assert not [p for p in run.parts if p.get("type") == stream_parts.POOL_CARD]
    assert _texts(run.parts)[-1].endswith("[interrupted]")
    (entry,) = _assistant(run.chat)
    assert entry["interrupted"] is True and entry["completed"] is False
    assert "stop_reason" not in entry


class _SecondKeyTextMeta(type):
    """isinstance(event, _SecondKeyText): the text the key sends once back."""

    def __instancecheck__(cls, event):
        return isinstance(event, TextDelta) and "Zed" in event.text


class _SecondKeyText(metaclass=_SecondKeyTextMeta):
    pass


def test_negative_stop_after_a_key_came_back_is_todays_interrupt(tmp_path, monkeypatch):
    """The wait ended (the key is back and sending): the reply is no longer
    waiting, so a Stop now is an interrupt, never the card."""
    clock = Clock()
    handle = _handle(tmp_path, clock, n=1)
    provider = Provider(**{_k(1): [[TextDelta(text="Hello."), _rate()],
                                   [TextDelta(text=" Zed one."), TextDelta(text=" Two.")]]})
    run = _reply(tmp_path, monkeypatch, handle, clock, provider, stop_on=_SecondKeyText)
    assert provider.keys == [_k(1), _k(1)] and run.stopped is True
    assert handle.waiting is None
    assert not [p for p in run.parts if p.get("type") == stream_parts.POOL_CARD]
    assert _texts(run.parts)[-1].endswith("[interrupted]")
    (entry,) = _assistant(run.chat)
    assert entry["interrupted"] is True and "stop_reason" not in entry


def test_negative_a_stop_after_the_pool_paused_adds_no_second_card(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(**{_k(1): [_rate()], _k(2): [_rate()]})
    run = _reply(tmp_path, monkeypatch, handle, clock, provider, stop_on=PoolPaused)
    assert run.stopped is True
    card = _card(run.parts)
    assert card["stopped_by_you"] is False
    (entry,) = _assistant(run.chat)
    assert entry["interrupted"] is False and entry["stop_reason"] == "pool_paused"


def test_negative_a_reply_already_on_its_card_never_takes_a_second_one(tmp_path):
    """Guard proved directly: even with the handle still marked waiting, a
    reply that already ended on the card is left as it is."""
    clock = Clock()
    handle = _handle(tmp_path, clock)
    handle.waiting = KeyWaiting("pool_w", "Work", 5.0, "Every key in Work is resting.")
    acc = stream_parts.StreamParts(chat_path=None, entry_id="e", sender="s", target="t",
                                   config=None)
    acc.take(PoolPaused("pool_w", "Work", "Both keys in Work are paused."))
    assert acc.stop_in_wait(handle) is False
    assert [p["stopped_by_you"] for p in acc.parts] == [False]


def test_negative_a_closed_tab_during_the_wait_is_todays_interrupt(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(**{_k(1): [[TextDelta(text="Hello wor"), _rate(retry_after=600)]],
                           _k(2): [_rate(retry_after=600)]})
    run = _reply(tmp_path, monkeypatch, handle, clock, provider, fail_on="key_waiting")
    assert run.gone is True and run.stopped is False
    assert not [p for p in run.parts if p.get("type") == stream_parts.POOL_CARD]
    assert _texts(run.parts)[-1].endswith("[interrupted]")
    (entry,) = _assistant(run.chat)
    assert entry["interrupted"] is True and "stop_reason" not in entry


def test_negative_a_single_key_send_has_no_pool_and_keeps_todays_stop(tmp_path, monkeypatch):
    acc = stream_parts.StreamParts(chat_path=None, entry_id="e", sender="s", target="t",
                                   config=None)
    acc.take(TextDelta(text="Hi"))
    assert acc.stop_in_wait(None) is False and acc.stop_in_wait(MagicMock()) is False
    assert acc.parts == [] and acc.paused is False


def test_a_pool_that_cannot_be_read_at_the_stop_falls_back_to_todays_interrupt(
        tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock)

    def unreadable(*_a, **_k):
        raise OSError("state file locked")
    provider = Provider(**{_k(1): [[TextDelta(text="Hello wor"), _rate(retry_after=600)]],
                           _k(2): [_rate(retry_after=600)]})

    def break_then_stop():
        monkeypatch.setattr(handle.state, "snapshot", unreadable)
        _stop()
    run = _reply(tmp_path, monkeypatch, handle, clock, provider, on_tick=break_then_stop)
    assert run.stopped is True
    assert not [p for p in run.parts if p.get("type") == stream_parts.POOL_CARD]
    assert _texts(run.parts)[-1].endswith("[interrupted]")      # the text is kept
    (entry,) = _assistant(run.chat)
    assert entry["interrupted"] is True and "stop_reason" not in entry


def test_negative_a_handle_that_never_waited_adds_nothing(tmp_path):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    assert handle.waiting is None and handle.stopped_in_wait() is None
    acc = stream_parts.StreamParts(chat_path=None, entry_id="e", sender="s", target="t",
                                   config=None)
    assert acc.stop_in_wait(handle) is False and acc.parts == []


# =================================================================================
# The saved entry: stop_reason, and entries written by an older build
# =================================================================================

def test_the_writer_records_leaves_and_removes_the_stop_reason(tmp_path):
    chat = _chat(tmp_path)
    kw = dict(chat_path=chat, entry_id="msg_a", sender="G", target="g",
              content=[{"type": "text", "text": "x"}])
    _upsert_assistant_entry(completed=False, **kw)
    assert "stop_reason" not in _assistant(chat)[0]          # a draft never sets it
    _upsert_assistant_entry(completed=True, stop_reason="pool_paused", **kw)
    assert _assistant(chat)[0]["stop_reason"] == "pool_paused"
    _upsert_assistant_entry(completed=True, **kw)             # None leaves it
    assert _assistant(chat)[0]["stop_reason"] == "pool_paused"
    _upsert_assistant_entry(completed=True, stop_reason="", **kw)
    assert "stop_reason" not in _assistant(chat)[0]


def test_a_chat_written_by_an_older_build_reloads_unchanged(tmp_path, monkeypatch):
    from server.routes import stream_request_parser as parser
    old = {"id": "msg_old", "role": "assistant", "sender": "Gemini", "author": "Gemini",
           "agent_id": "gemini-agent", "target": "gemini-agent", "timestamp": "2026-01-01T00:00:00",
           "content": [{"type": "text", "text": "An old answer."}], "completed": True,
           "interrupted": False, "turn_id": 1}
    chat = _chat(tmp_path, extra=[old])
    monkeypatch.setattr(parser.state, "chats_dir", str(tmp_path))
    before = parser._load_chat_history(chat.name, "gemini-agent")
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(**{_k(1): [_rate()], _k(2): [_rate()]})
    run = _reply(tmp_path, monkeypatch, handle, clock, provider, chat=chat)
    saved = _assistant(run.chat)
    assert saved[0] == old                                    # byte for byte, no stop_reason added
    assert saved[1]["stop_reason"] == "pool_paused"
    assert stream_parts.reply_stop_reason(old["content"]) is None
    assert parser._load_chat_history(chat.name, "gemini-agent") == before   # the card adds nothing


def test_a_final_save_that_fails_ends_the_stream_cleanly_and_keeps_the_draft(tmp_path, monkeypatch):
    """The card was drafted before the save; a failing final write is logged,
    never raised, and the drafted reply (text and card) stays on disk."""
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(**{_k(1): [[TextDelta(text="Hello wor"), _rate()]], _k(2): [_rate()]})

    def broken(**_k):
        raise OSError("disk full")
    real = stream_parts._upsert_assistant_entry
    calls = {"n": 0}

    def fail_final(**kw):
        calls["n"] += 1
        if kw.get("allow_create") is False:
            return broken(**kw)
        return real(**kw)
    monkeypatch.setattr(stream_parts, "_upsert_assistant_entry", fail_final)
    run = _reply(tmp_path, monkeypatch, handle, clock, provider)
    assert run.entry is None and calls["n"] > 1
    (entry,) = _assistant(run.chat)
    assert entry["content"] == run.parts                       # text, then the card
    assert [p["type"] for p in entry["content"]] == ["text", stream_parts.POOL_CARD]


def test_an_ordinary_finished_reply_records_no_stop_reason(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(**{_k(1): [[TextDelta(text="All done.")]]})
    run = _reply(tmp_path, monkeypatch, handle, clock, provider)
    (entry,) = _assistant(run.chat)
    assert entry["completed"] is True and "stop_reason" not in entry


# =================================================================================
# Item 3: the route's size, and the moved helpers still answer at the route
# =================================================================================

def test_the_route_ends_shorter_than_it_started_and_keeps_its_helpers():
    from server.routes import engine_rebuild_stream as route
    root = Path(__file__).resolve().parents[1]
    lines = (root / "server" / "routes" / "engine_rebuild_stream.py").read_text(
        encoding="utf-8").count("\n")
    assert lines <= 700                                      # was 710 (sec-9 soft limit 700)
    assert route._apply_interrupt_marker is stream_parts._apply_interrupt_marker
    assert route._pair_dangling_tool_use is stream_parts._pair_dangling_tool_use
    assert route.save_reply is stream_parts.save_reply
