"""keypool-c1d -- Continue resumes the saved reply (GP7b job 4, part 1d).

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c1d-continue-resumes-the-saved-reply.md
(items 1-9, plan check folds 1-10). A fake provider and fixture keys drive every
test, in a temporary folder; no network. The stream tests go through the real
route loop (``run_sse_loop``), ``stream_turn``, ``api_client.stream_api_call``
and the pool's ``stream_pooled``; the claim, the final save and the boot scan
are the real chat_history_writer functions on a real chat file.
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from server.core.chat_io import load_chat_messages
from server.engine_rebuild import api_client, google_stream, key_pool_stream as kps, stop_broker
from server.engine_rebuild.key_pool_continue import (
    CONTINUE_INSTRUCTION, RESUMED_WORDS, continued_messages, kept_text_of,
)
from server.engine_rebuild.key_pool_errors import RATE
from server.engine_rebuild.key_pool_state import KeyPoolState
from server.engine_rebuild.model_router import get_model_config
from server.engine_rebuild.model_notes import clock_note, with_clock_note
from server.engine_rebuild.steer_delivery import SteerDelivered
from server.engine_rebuild.stream_events import (
    ContentBlockCaptured, PoolPaused, StreamContinued, TextDelta, ThinkingDelta, ToolUseBlock,
    TurnComplete, TurnError,
)
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import StreamRestarted, TurnContext, stream_turn
from server.key_pool_store import PoolMember, ResolvedPool
from server.routes import chat_history_writer as writer
from server.routes import stream_parts
from server.routes.shared_state import state

GEMINI = "gemini-2.5-flash"
SESSION = "kpcr-session"
AGENT = "gemini-agent"
PAUSED_ID = "msg_paused000"
ROOT = Path(__file__).resolve().parent.parent
GOOGLE_RATE = json.dumps({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                                    "message": "Resource has been exhausted (e.g. check quota)."}})


def _rate():
    return TurnError("client_error", "429 Too Many Requests", retriable=True,
                     upstream_body=GOOGLE_RATE, status=429)


def _bad_request():
    """An error every key would get (not the key's own, not passing)."""
    return TurnError("client_error", "400 the request is malformed", retriable=False, status=400)


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def _handle(tmp_path, clock, n=2):
    members = tuple(PoolMember("m%d" % i, "Key %d" % i, "fixture-key-%d" % i, "")
                    for i in range(1, n + 1))
    return kps.KeyPoolHandle(ResolvedPool("pool_w", "Work", "google", members),
                             KeyPoolState(str(tmp_path), clock=clock))


def _k(i):
    return "fixture-key-%d" % i


class Provider:
    """Each key answers from its own script, one step a call; a step is a
    list of events, ending in an exception to raise there. Every request's
    messages are kept, to read what the model was asked."""

    def __init__(self, **scripts):
        self.scripts = {k: list(v) for k, v in scripts.items()}
        self.keys: list = []
        self.asked: list = []

    async def __call__(self, context):
        self.keys.append(context.api_key)
        self.asked.append(context.messages)
        script = self.scripts.get(context.api_key) or [[TextDelta(text="(no script)")]]
        step = script.pop(0) if len(script) > 1 else script[0]
        for item in (step if isinstance(step, list) else [step]):
            if isinstance(item, BaseException):
                raise item
            yield item


HISTORY = ({"role": "user", "content": "the ask"},)


def _ctx(handle, model=GEMINI):
    return TurnContext(
        messages=HISTORY, system_blocks=("system",), enabled_tools=(),
        model_config=get_model_config(model),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED), session_id=SESSION,
        api_key=handle.current().api_key, key_pool=handle,
    )


@pytest.fixture(autouse=True)
def _no_stale_stop():
    stop_broker.clear_stop(SESSION)
    yield
    stop_broker.clear_stop(SESSION)


def _card(**extra):
    card = {"type": stream_parts.POOL_CARD, "pool_id": "pool_w", "pool_name": "Work",
            "message": "Every key in Work is paused.", "reasons": [], "first_back_at": None,
            "stopped_by_you": False}
    card.update(extra)
    return card


def _paused_entry(content=None, **extra):
    entry = {"id": PAUSED_ID, "role": "assistant", "sender": "Gemini", "author": "Gemini",
             "agent_id": AGENT, "target": AGENT, "timestamp": "2026-10-28T10:00:00+00:00",
             "content": content if content is not None else [
                 {"type": "text", "text": "Hello wor"}, _card()],
             "completed": True, "interrupted": False, "turn_id": 2,
             "stop_reason": "pool_paused"}
    entry.update(extra)
    return entry


def _chat(tmp_path: Path, *entries, envelope=False) -> Path:
    path = tmp_path / "chat.json"
    rows = [{"id": "msg_user", "sender": "User", "message": "the ask", "turn_id": 1,
             "timestamp": "2026-10-28T09:59:00+00:00"}]
    rows += list(entries) if entries else [_paused_entry()]
    body = {"chat_uuid": "uuid-kpcr", "messages": rows} if envelope else rows
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def _entries(chat: Path) -> list:
    return load_chat_messages(chat)[1]


def _entry(chat: Path, entry_id=PAUSED_ID) -> dict:
    return next(e for e in _entries(chat) if e.get("id") == entry_id)


def _texts(parts):
    return [p["text"] for p in parts if p.get("type") == "text"]


def _cards(parts):
    return [p for p in parts if p.get("type") == stream_parts.POOL_CARD]


def _continue(tmp_path, monkeypatch, provider, *, chat=None, handle=None, clock=None,
              stop_on=None, fail_text_frame=None, fail_first_frame=False, on_event=None,
              extra_events=None, model=GEMINI):
    """One Continue through the route's own steps: the claim
    (``stream_parts.claim_continue``), ``run_sse_loop(resume=...)``, the final
    save and the release, exactly as ``engine_rebuild_stream._stream`` runs
    them. ``stop_on``: Stop as the route is handed the first event of that
    type. ``fail_text_frame``: the page is gone when the n-th text frame is
    written; ``fail_first_frame``: before any frame reaches it.
    ``extra_events``: ``{after_n_events: event}`` injected by the session."""
    from server.routes import engine_rebuild_stream as route
    clock = clock or Clock()
    handle = handle or _handle(tmp_path, clock)
    chat = chat or _chat(tmp_path)
    monkeypatch.setattr(google_stream, "stream_google", provider)
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)

    async def _sleep(seconds):
        clock.now += seconds
    monkeypatch.setattr(kps, "_sleep", _sleep)
    claim, refusal = stream_parts.claim_continue(chat, PAUSED_ID, AGENT, handle)
    assert refusal is None, refusal
    context = _ctx(handle, model)

    async def session(*a, **k):
        n = 0
        async for event in stream_turn(context, api_client.stream_api_call):
            if on_event is not None:
                on_event(event, chat)
            yield event
            # Stop is pressed once the event is shown (stopall-a-fix item 5:
            # an event pulled after the cut is never shown).
            if stop_on is not None and isinstance(event, stop_on):
                stop_broker.set_stop(SESSION)
            n += 1
            if extra_events and n in extra_events:
                yield extra_events[n]

    handler = MagicMock()
    frames: list = []
    texts = {"n": 0}

    def write(b):
        text = b.decode("utf-8")
        if fail_first_frame:
            raise BrokenPipeError("the page is gone")
        if text.startswith("event: text_delta"):
            texts["n"] += 1
            if fail_text_frame and texts["n"] >= fail_text_frame:
                raise BrokenPipeError("the page is gone")
        frames.append(text)
    handler.wfile.write = write
    config = SimpleNamespace(key_pool=handle, model_config=get_model_config(model))
    tool_ctx = MagicMock()
    tool_ctx.session_id = SESSION
    try:
        with patch.object(route, "run_agent_session", side_effect=session):
            parts, entry_id, gone, stopped = route.run_sse_loop(
                handler=handler, config=config, tool_ctx=tool_ctx, dispatcher_fn=MagicMock(),
                chat_path=chat, agent_name="Gemini", agent_id=AGENT, resume=claim["entry"])
        saved = stream_parts.save_reply(chat, entry_id, "Gemini", AGENT, parts, gone or stopped)
    finally:
        stream_parts.release_continue(chat, claim["entry"]["id"])
    return SimpleNamespace(parts=parts, entry_id=entry_id, saved=saved, chat=chat, frames=frames,
                           claim=claim, gone=gone, stopped=stopped)


# =================================================================================
# Item 1: size first
# =================================================================================

def test_the_parser_ends_no_longer_than_it_started_and_keeps_its_picture_names():
    from server.routes import stream_request_images as images
    from server.routes import stream_request_parser as parser
    lines = (ROOT / "server/routes/stream_request_parser.py").read_text(encoding="utf-8")
    assert len(lines.splitlines()) <= 704
    for name in ("_resolve_at_image_refs", "_inject_content_parts", "_inject_image_attachments",
                 "_IMAGE_EXTS", "_AT_FILE_RE", "_MIME_MAP"):
        assert getattr(parser, name) is getattr(images, name), name


def test_the_moved_picture_block_still_inlines_an_attachment():
    from server.routes.stream_request_parser import _inject_image_attachments
    out = _inject_image_attachments(({"role": "user", "content": "look"},),
                                    [{"data": "data:image/png;base64,QUJD"}])
    assert out[-1]["content"][0]["source"] == {"type": "base64", "media_type": "image/png",
                                               "data": "QUJD"}
    assert out[-1]["content"][-1] == {"type": "text", "text": "look"}


# =================================================================================
# Item 2 / 5 / 7: the request -- parse_stream_request
# =================================================================================

class FakeManager:
    def __init__(self, roster):
        self._roster = roster

    def _load_roster(self):
        pass


def _roster(*nums):
    members = [{"name": "Key %d" % i, "api_key": "fixture-key-%d" % i} for i in nums]
    return {"api_keys": [], "api_key_pools": [
        {"id": "pool_w", "name": "Work", "provider": "google", "members": members}]}


@pytest.fixture
def relay(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "relay_dir", str(tmp_path / "relay"))
    monkeypatch.setattr(state, "chats_dir", str(tmp_path))
    (tmp_path / "relay").mkdir()
    return tmp_path


def _parse(monkeypatch, body, *, roster=None, record=None, perm=None):
    import server.routes.stream_request_parser as parser_mod
    record = record or {"name": "Gem", "provider": "google", "model": GEMINI,
                        "api_key_pool": "pool_w"}
    manager = FakeManager(roster or _roster(1, 2))
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda data: record)
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m, *_a: False)
    monkeypatch.setattr(state, "get_agent_manager", lambda relay_dir: manager, raising=False)
    if perm is not None:
        real = parser_mod.SessionPermConfig

        def spy(**kw):
            perm.append(kw)
            return real(**kw)
        monkeypatch.setattr(parser_mod, "SessionPermConfig", spy)
    data = {"chat": "chat.json", "agent_id": AGENT}
    data.update(body)
    return parser_mod.parse_stream_request(data)


def test_a_continue_needs_no_message_and_adds_no_user_turn(relay, monkeypatch):
    _chat(relay)
    perm: list = []
    config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID}, perm=perm)
    assert err is None, err
    # The paused reply is left out (it is the kept text); no new user turn.
    # toolsfirst S1: the saved question replays behind its own clock note.
    assert config.messages == ({"role": "user", "content": with_clock_note(
        "the ask", "2026-10-28T09:59:00+00:00")},)
    assert isinstance(config.key_pool, kps.KeyPoolHandle)
    # fold 8: the permission engine reads the question that reply answers.
    assert perm[-1]["user_turn_text"] == "the ask"


def test_negative_a_send_without_a_message_or_a_continue_is_still_refused(relay, monkeypatch):
    _chat(relay)
    _config, _key, err = _parse(monkeypatch, {})
    assert err == {"error": "missing_field", "field": "message"}


def test_negative_an_ordinary_send_still_carries_the_paused_reply_in_its_history(relay,
                                                                                 monkeypatch):
    _chat(relay)
    config, _key, err = _parse(monkeypatch, {"message": "go on"})
    assert err is None
    assert [m["role"] for m in config.messages] == ["user", "assistant", "user"]
    assert config.messages[1]["content"] == "Hello wor"         # the card is never read
    # toolsfirst S1 fix-1: words never saved carry the request clock's note
    assert re.fullmatch(r"\[Sent [^\]\n]+\]\ngo on", config.messages[-1]["content"])


@pytest.mark.parametrize("entries,reason", [
    ((_paused_entry(), {"id": "msg_new", "sender": "User", "message": "another"}), "not_last"),
    ((_paused_entry(), {"id": "msg_new2", "role": "assistant", "agent_id": AGENT,
                        "content": [{"type": "text", "text": "later"}], "completed": True}),
     "not_last"),
    ((_paused_entry(id="msg_err", role="error"),), "error_entry"),
    ((_paused_entry(agent_id="claude-agent"),), "other_agent"),
    ((_paused_entry(content=[{"type": "text", "text": "All done."}], stop_reason=None),),
     "finished"),
    ((_paused_entry(completed=False, interrupted=True, stop_reason=None),), "unfinished"),
], ids=["a_newer_question", "a_newer_reply", "an_error_notice", "another_agents_reply",
        "a_reply_that_finished_normally", "an_interrupted_reply"])
def test_only_the_last_paused_reply_of_this_agent_can_be_continued(relay, monkeypatch, entries,
                                                                    reason):
    _chat(relay, *entries)
    target = "msg_err" if reason == "error_entry" else PAUSED_ID
    _config, _key, err = _parse(monkeypatch, {"continue_of": target})
    assert err["error"] == "continue_refused" and err["reason"] == reason
    assert err["message"] == writer.CONTINUE_REFUSALS[reason]
    assert _entry(relay / "chat.json", target)["content"] == entries[0]["content"]  # untouched


def test_a_reply_that_used_tools_is_continued_with_its_tool_steps(relay, monkeypatch):
    """keypool-c1f item 3 (moved on purpose from the ``used_tools`` refusal
    case above): the same reply now continues, its tool step sent back after
    the question as the turn's own exchange. The step carries its record
    (saved from this build on), so the model's need for one is met.
    keypool-c1f-fix (moved on purpose): the record says thinking was on when
    the step was saved -- a step without its signature and without that word
    is refused now (item 4; test_keypool_continue_tools covers both)."""
    _chat(relay, _paused_entry(content=[
        {"type": "text", "text": "Hello"},
        {"type": "tool_use", "id": "t1", "name": "file_read", "input": {},
         "step": {"provider": "google", "blocks": [], "thinking": True}},
        {"type": "tool_result", "tool_use_id": "t1", "content": "x", "is_error": False},
        _card()]))
    config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID})
    assert err is None, err
    assert [m["role"] for m in config.messages] == ["user", "assistant", "user"]
    assert config.messages[1]["content"] == [
        {"type": "text", "text": "Hello"},
        {"type": "tool_use", "id": "t1", "name": "file_read", "input": {}}]
    assert config.messages[2]["content"] == [
        {"type": "tool_result", "tool_use_id": "t1", "content": "x", "is_error": False}]


def test_an_error_notice_after_the_paused_reply_does_not_hide_it(relay, monkeypatch):
    """An error entry is skipped when finding the chat's last entry."""
    _chat(relay, _paused_entry(), {"id": "msg_e", "role": "error", "content": []})
    _config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID})
    assert err is None


@pytest.mark.parametrize("value", ["msg_gone", "", 7, None, ["x"]],
                         ids=["unknown_id", "empty", "a_number", "null", "a_list"])
def test_a_continue_of_nothing_real_is_refused_in_words(relay, monkeypatch, value):
    _chat(relay)
    _config, _key, err = _parse(monkeypatch, {"continue_of": value, "message": "x"}
                                if value is None else {"continue_of": value})
    if value is None:            # null is no Continue at all: an ordinary send
        assert err is None
        return
    assert err["reason"] == "not_found"
    assert "cannot be continued" in err["message"]


def test_a_paused_reply_with_no_question_before_it_is_refused(relay, monkeypatch):
    (relay / "chat.json").write_text(json.dumps([_paused_entry()]), encoding="utf-8")
    _config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID})
    assert err["reason"] == "no_question"


def test_a_chat_file_from_an_older_build_is_read_both_ways(relay, monkeypatch):
    """The wrapped envelope reads the same; an entry with no stop reason (an
    older build never wrote one) is a finished reply."""
    _chat(relay, envelope=True)
    _config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID})
    assert err is None
    _chat(relay, _paused_entry(stop_reason=None))
    _config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID})
    assert err["reason"] == "finished"


def test_a_continue_on_a_model_without_a_pool_is_refused(relay, monkeypatch):
    _chat(relay)
    record = {"name": "Gem", "provider": "google", "model": GEMINI, "api_key": "single-key"}
    _config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID}, record=record)
    assert err["reason"] == "no_pool"
    assert err["message"] == writer.CONTINUE_REFUSALS["no_pool"]


def test_continue_on_a_chosen_member_key_sends_its_first_call_there(relay, monkeypatch):
    _chat(relay)
    probe, _k1, _e = _parse(monkeypatch, {"message": "x"})
    second = probe.key_pool.member_ids()[1]
    config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID, "continue_key": second})
    assert err is None and config.key_pool._prefer == second


@pytest.mark.parametrize("key", ["removed", "never_a_member", 5],
                         ids=["a_key_removed_since", "a_made_up_id", "not_text"])
def test_a_chosen_key_not_in_the_pool_read_now_is_refused(relay, monkeypatch, key):
    _chat(relay)
    probe, _k1, _e = _parse(monkeypatch, {"message": "x"})
    if key == "removed":
        key = probe.key_pool.member_ids()[1]
    # The roster is read fresh for this send: key 2 is gone from it now.
    _config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID, "continue_key": key},
                                roster=_roster(1))
    assert err["reason"] == "key_removed" and err["field"] == "continue_key"
    assert err["message"] == ("The key you chose is no longer in Work. Choose another key, or "
                              "press Continue to use the first key that is back.")


# =================================================================================
# Item 6: one Continue at a time -- the locked claim and the chat's hold
# =================================================================================

def test_the_claim_marks_the_reply_unfinished_and_keeps_its_card(tmp_path):
    chat = _chat(tmp_path)
    claim, reason = writer._claim_paused_reply(chat, PAUSED_ID, AGENT)
    assert reason == "" and claim["question"] == "the ask"
    entry = _entry(chat)
    assert entry["completed"] is False and entry["interrupted"] is False
    assert entry["content"] == [{"type": "text", "text": "Hello wor"}]       # card off
    assert entry["paused_card"] == _card()                                     # kept
    assert entry["stop_reason"] == "pool_paused"
    assert claim["entry"]["content"] == entry["content"]


def test_two_devices_continuing_at_once_one_wins(tmp_path):
    chat = _chat(tmp_path)
    results: list = []
    barrier = threading.Barrier(8)

    def claim():
        barrier.wait()
        results.append(writer._claim_paused_reply(chat, PAUSED_ID, AGENT)[1])
    threads = [threading.Thread(target=claim) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [""] + ["busy"] * 7
    assert writer.CONTINUE_REFUSALS["busy"] == ("This reply is already being continued. "
                                                "Wait for it to finish.")


def test_a_continue_during_a_new_send_is_refused(tmp_path):
    """The new send's message is in the chat: the paused reply is no longer last."""
    chat = _chat(tmp_path, _paused_entry(), {"id": "msg_u2", "sender": "User", "message": "new"})
    assert writer._claim_paused_reply(chat, PAUSED_ID, AGENT) == (None, "not_last")


def _gate():
    from server.chatsync import TurnGate
    TurnGate.reset_instance()
    return TurnGate.get_instance()


def test_a_continue_takes_the_chats_hold_and_every_page_hears_it(tmp_path, monkeypatch):
    from server import chatsync
    from server.routes import engine_rebuild_turn as turn
    gate = _gate()
    heard: list = []
    # stopall-e-fix3: the announcement is made with the hold, in chatsync.
    monkeypatch.setattr(chatsync, "record_mutation", lambda chat, kind, *a, **k: heard.append(kind))
    data, refused = turn.take_continue_hold(MagicMock(), {"chat": "c.json",
                                                          "continue_of": PAUSED_ID})
    assert refused is False and data["action_id"].startswith("continue_")
    assert gate.current("c.json")["action_id"] == data["action_id"]
    assert heard == ["turn_started"]


def test_a_continue_while_the_chat_is_answering_is_refused_in_words(tmp_path, monkeypatch):
    from server.routes import engine_rebuild_turn as turn
    gate = _gate()
    gate.try_begin("c.json", action_id="send-1")
    sent: list = []
    monkeypatch.setattr("server.routes.handler_utils.send_json_response",
                        lambda h, body, status=200: sent.append((status, body)))
    data, refused = turn.take_continue_hold(MagicMock(), {"chat": "c.json",
                                                          "continue_of": PAUSED_ID})
    assert refused is True
    assert sent[0][0] == 409 and sent[0][1]["message"] == turn.CONTINUE_BUSY
    assert gate.current("c.json")["action_id"] == "send-1"       # the send keeps its hold


def test_negative_a_continue_that_owns_the_hold_and_any_other_request_are_unchanged():
    from server.routes import engine_rebuild_turn as turn
    gate = _gate()
    gate.try_begin("c.json", action_id="page-1")
    owned = {"chat": "c.json", "continue_of": PAUSED_ID, "action_id": "page-1"}
    assert turn.take_continue_hold(MagicMock(), owned) == (owned, False)
    plain = {"chat": "c.json", "message": "hi"}
    assert turn.take_continue_hold(MagicMock(), plain) == (plain, False)


def test_the_steer_follow_up_after_a_continue_is_a_new_message_not_a_continue(monkeypatch):
    from server import chatsync_steer, chatsync_steer_followup
    from server.routes import engine_rebuild_turn as turn
    gate = _gate()
    followed: list = []
    monkeypatch.setattr(chatsync_steer, "bind", lambda *a, **k: None)
    monkeypatch.setattr(chatsync_steer, "unbind", lambda *a, **k: None)
    monkeypatch.setattr(chatsync_steer, "inbox_of", lambda sid: None)
    monkeypatch.setattr(chatsync_steer_followup, "after_turn",
                        lambda chat, data, inbox: followed.append(dict(data)))
    monkeypatch.setattr(turn, "release", lambda *a, **k: None)
    monkeypatch.setattr(turn, "_bind_session", lambda data, chat, action: "sid-1")
    data = {"chat": "c.json", "continue_of": PAUSED_ID, "continue_key": "m2",
            "action_id": "continue_x"}
    gate.try_begin("c.json", action_id="continue_x")
    with turn.turn_scope(MagicMock(), data):
        pass
    assert "continue_of" not in followed[0] and "continue_key" not in followed[0]
    assert followed[0]["chat"] == "c.json"


def test_the_route_refuses_a_lost_claim_and_continues_with_the_original_question(tmp_path,
                                                                                 monkeypatch):
    from server.routes import engine_rebuild_stream as route
    chat = _chat(tmp_path)
    monkeypatch.setattr(state, "chats_dir", str(tmp_path))
    handle = _handle(tmp_path, Clock())
    monkeypatch.setattr(route, "parse_stream_request",
                        lambda data: (SimpleNamespace(key_pool=handle), "k", None))
    seen: list = []

    def parsed(handler, data, config, api_key, resume):
        seen.append((data["message"], resume["id"], _entry(chat)["completed"]))
        raise RuntimeError("the stream broke before its final save")
    monkeypatch.setattr(route, "_stream_parsed", parsed)
    sent: list = []
    monkeypatch.setattr(route, "send_json_response",
                        lambda h, body, status=200: sent.append((status, body)))
    body = {"chat": "chat.json", "agent_id": AGENT, "continue_of": PAUSED_ID}
    with pytest.raises(RuntimeError):
        route._stream(MagicMock(), dict(body))
    assert seen == [("the ask", PAUSED_ID, False)]       # claimed; fold 8's question
    entry = _entry(chat)                                   # put back to paused anyway
    assert entry["completed"] is True and entry["content"][-1] == _card()
    assert "paused_card" not in entry
    # A claim already taken (another device) is refused with 409, nothing run.
    writer._claim_paused_reply(chat, PAUSED_ID, AGENT)
    assert route._stream(MagicMock(), dict(body)) is True
    assert sent[-1][0] == 409 and sent[-1][1]["reason"] == "busy"
    assert len(seen) == 1


# =================================================================================
# Items 2-4: the stream starts from the saved reply -- the done-test
# =================================================================================

def test_done_test_continue_resumes_that_same_reply_as_one_message(tmp_path, monkeypatch):
    """Every key failed, then one is back: Continue carries the SAME reply on;
    a reload shows one message with no seam space."""
    provider = Provider(**{_k(1): [[TextDelta(text="ld. Done.")]]})
    run = _continue(tmp_path, monkeypatch, provider)
    entries = _entries(run.chat)
    assert [e.get("id") for e in entries] == ["msg_user", PAUSED_ID]   # no new entry or turn
    entry = entries[-1]
    assert entry["content"] == [{"type": "text", "text": "Hello world. Done."}]
    assert entry["completed"] is True and entry["interrupted"] is False
    assert "stop_reason" not in entry and "paused_card" not in entry
    # The first send already carries the saved text as the model's own turn.
    assert provider.asked[0] == continued_messages(HISTORY, "Hello wor")
    assert provider.asked[0][-1]["content"][0]["text"] == CONTINUE_INSTRUCTION
    assert any("stream_continued" in f and RESUMED_WORDS in f for f in run.frames)


# A reply Stop saved during the wait (the card marked stopped by you) is a
# paused reply too; an unknown model (no manifest row: the safe floor) the same.
@pytest.mark.parametrize("card,model", [
    (_card(stopped_by_you=True, next_try_s=12.0, waiting_message="w"), GEMINI),
    (_card(), "gemini-future-9"),
], ids=["stopped_by_you_in_the_wait", "unknown_model"])
def test_continue_resumes_a_stopped_in_wait_reply_and_on_an_unknown_model(tmp_path, monkeypatch,
                                                                          card, model):
    chat = _chat(tmp_path, _paused_entry(content=[{"type": "text", "text": "Hello wor"}, card]))
    run = _continue(tmp_path, monkeypatch, Provider(**{_k(1): [[TextDelta(text="ld.")]]}),
                    chat=chat, model=model)
    assert _entry(run.chat)["content"] == [{"type": "text", "text": "Hello world."}]


def test_a_continue_with_no_chats_folder_is_refused_in_words(relay, monkeypatch):
    monkeypatch.setattr(state, "chats_dir", None)
    _config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID})
    assert err["reason"] == "not_found"
    assert stream_parts.claim_continue(None, PAUSED_ID, AGENT, None)[1]["reason"] == "not_found"


def test_the_seam_is_trimmed_from_the_first_send(tmp_path, monkeypatch):
    provider = Provider(**{_k(1): [[TextDelta(text="Hello world. Done.")]]})
    run = _continue(tmp_path, monkeypatch, provider)
    assert _entry(run.chat)["content"] == [{"type": "text", "text": "Hello world. Done."}]


def test_a_key_cut_during_the_continue_is_carried_on_by_the_next_key(tmp_path, monkeypatch):
    provider = Provider(**{_k(1): [[TextDelta(text="ld, and"), _rate()]],
                           _k(2): [[TextDelta(text=" more.")]]})
    run = _continue(tmp_path, monkeypatch, provider)
    assert _entry(run.chat)["content"] == [{"type": "text", "text": "Hello world, and more."}]
    assert provider.asked[1] == continued_messages(HISTORY, "Hello world, and")


def test_the_continuation_after_a_reasoning_part_keeps_both_in_order(tmp_path, monkeypatch):
    chat = _chat(tmp_path, _paused_entry(content=[{"type": "thought", "text": "plan"},
                                                  {"type": "text", "text": "Step one"}, _card()]))
    provider = Provider(**{_k(1): [[TextDelta(text=", step two.")]]})
    run = _continue(tmp_path, monkeypatch, provider, chat=chat)
    assert _entry(run.chat)["content"] == [{"type": "thought", "text": "plan"},
                                           {"type": "text", "text": "Step one, step two."}]


def test_a_paused_reply_with_no_text_starts_afresh_in_the_same_entry(tmp_path, monkeypatch):
    chat = _chat(tmp_path, _paused_entry(content=[_card()]))
    provider = Provider(**{_k(1): [[TextDelta(text="A fresh answer.")]]})
    run = _continue(tmp_path, monkeypatch, provider, chat=chat)
    assert provider.asked[0] == HISTORY                                  # nothing kept to send
    assert not any("stream_continued" in f for f in run.frames)
    assert [e["id"] for e in _entries(chat)] == ["msg_user", PAUSED_ID]
    assert _entry(chat)["content"] == [{"type": "text", "text": "A fresh answer."}]


def test_the_chosen_key_takes_the_first_call_even_while_resting(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    handle.state.record_failure("pool_w", "m2", RATE)          # key 2 is resting
    assert handle.prefer("m2") is True
    provider = Provider(**{_k(1): [[TextDelta(text="ld (key 1).")]],
                           _k(2): [[TextDelta(text="ld (key 2).")]]})
    run = _continue(tmp_path, monkeypatch, provider, handle=handle, clock=clock)
    assert provider.keys == [_k(2)]
    assert _texts(_entry(run.chat)["content"]) == ["Hello world (key 2)."]


def test_negative_without_a_choice_the_pool_picks_the_first_key_back(tmp_path, monkeypatch):
    clock = Clock()
    handle = _handle(tmp_path, clock)
    handle.state.record_failure("pool_w", "m2", RATE)
    assert handle.prefer("not-a-member") is False and handle._prefer is None
    provider = Provider(**{_k(1): [[TextDelta(text="ld.")]], _k(2): [[TextDelta(text="x")]]})
    _continue(tmp_path, monkeypatch, provider, handle=handle, clock=clock)
    assert provider.keys == [_k(1)]


def test_the_saved_text_reaches_the_tool_loops_history_first(tmp_path):
    """A continuation that calls a tool: the turn's blocks start with the
    saved text, so the next tool turn's history holds the whole reply."""
    clock = Clock()
    handle = _handle(tmp_path, clock)
    handle.resume("Hello wor")

    async def provider(context):
        yield TextDelta(text="ld.")
        yield ContentBlockCaptured(index=0, block={"type": "text", "text": "ld."})
        yield ToolUseBlock(tool_use_id="t1", name="read_file", input={"path": "a"})
        yield ContentBlockCaptured(index=1, block={"type": "tool_use", "id": "t1",
                                                   "name": "read_file", "input": {"path": "a"}})

    async def drain():
        return [e async for e in stream_turn(_ctx(handle), lambda ctx: kps.stream_pooled(
            provider, ctx, handle, retry=api_client._retry_on_transient))]
    events = asyncio.run(drain())
    result = next(e.result for e in events if isinstance(e, TurnComplete))
    assert [b.get("text") or b.get("name") for b in result.content_blocks] == [
        "Hello wor", "ld.", "read_file"]
    assert handle._seed == ""                         # only the turn's first model call


def test_kept_text_is_the_text_after_the_last_tool_result():
    parts = [{"type": "text", "text": "a"}, {"type": "tool_result", "tool_use_id": "t"},
             {"type": "thought", "text": "x"}, {"type": "text", "text": "b"},
             {"type": "progress", "text": "n"}, {"type": "text", "text": "c"}, _card()]
    assert kept_text_of(parts) == "bc"
    assert kept_text_of([_card()]) == ""
    assert kept_text_of(["junk", None]) == ""


# =================================================================================
# Plan check folds 2-4: how a Continue ends
# =================================================================================

def test_a_continued_reply_that_finishes_cannot_be_continued_again(tmp_path, monkeypatch):
    run = _continue(tmp_path, monkeypatch, Provider(**{_k(1): [[TextDelta(text="ld.")]]}))
    assert writer._claim_paused_reply(run.chat, PAUSED_ID, AGENT) == (None, "finished")


def test_a_continue_that_pauses_again_with_nothing_new_shows_the_new_card(tmp_path, monkeypatch):
    provider = Provider(**{_k(1): [_rate()], _k(2): [_rate()]})
    run = _continue(tmp_path, monkeypatch, provider)
    entry = _entry(run.chat)
    assert _texts(entry["content"]) == ["Hello wor"]
    assert len(_cards(entry["content"])) == 1 and entry["content"][-1]["type"] == "key_pool_paused"
    assert entry["content"][-1]["message"] != _card()["message"]      # this pause's card
    assert entry["stop_reason"] == "pool_paused" and entry["completed"] is True
    assert "paused_card" not in entry
    assert writer._claim_paused_reply(run.chat, PAUSED_ID, AGENT)[1] == ""   # again


def test_a_continue_that_pauses_again_after_new_text_keeps_it_then_the_card(tmp_path,
                                                                            monkeypatch):
    provider = Provider(**{_k(1): [[TextDelta(text="ld, then"), _rate()], [_rate()]],
                           _k(2): [_rate()]})
    run = _continue(tmp_path, monkeypatch, provider)
    entry = _entry(run.chat)
    assert _texts(entry["content"]) == ["Hello world, then"]
    assert entry["content"][-1]["type"] == "key_pool_paused" and entry["stop_reason"] == "pool_paused"


def _assert_back_to_paused(chat):
    entry = _entry(chat)
    assert entry["content"] == [{"type": "text", "text": "Hello wor"}, _card()]
    assert entry["completed"] is True and entry["interrupted"] is False
    assert entry["stop_reason"] == "pool_paused" and "paused_card" not in entry
    assert writer._claim_paused_reply(chat, PAUSED_ID, AGENT)[1] == ""   # Continue again


def _assert_ended_with_new_text(chat, *, interrupted):
    entry = _entry(chat)
    assert entry["content"][0]["text"].startswith("Hello world")
    assert not _cards(entry["content"]) and "paused_card" not in entry
    assert "stop_reason" not in entry
    assert entry["interrupted"] is interrupted and entry["completed"] is (not interrupted)
    assert ("[interrupted]" in entry["content"][-1]["text"]) is interrupted
    assert writer._claim_paused_reply(chat, PAUSED_ID, AGENT)[1] != ""


def test_stop_before_any_new_text_puts_the_reply_back_paused(tmp_path, monkeypatch):
    provider = Provider(**{_k(1): [[TextDelta(text="ld.")]]})
    run = _continue(tmp_path, monkeypatch, provider, stop_on=StreamContinued)
    assert run.stopped
    _assert_back_to_paused(run.chat)


def test_stop_after_new_text_ends_interrupted_the_ordinary_way(tmp_path, monkeypatch):
    provider = Provider(**{_k(1): [[TextDelta(text="ld"), TextDelta(text=" and on")]]})
    run = _continue(tmp_path, monkeypatch, provider, stop_on=TextDelta)
    assert run.stopped
    _assert_ended_with_new_text(run.chat, interrupted=True)


def test_a_closed_tab_before_any_frame_puts_the_reply_back_paused(tmp_path, monkeypatch):
    provider = Provider(**{_k(1): [[TextDelta(text="ld.")]]})
    run = _continue(tmp_path, monkeypatch, provider, fail_first_frame=True)
    assert run.gone
    _assert_back_to_paused(run.chat)


def test_a_closed_tab_after_new_text_ends_interrupted_the_ordinary_way(tmp_path, monkeypatch):
    provider = Provider(**{_k(1): [[TextDelta(text="ld"), TextDelta(text=" and"),
                                    TextDelta(text=" on")]]})
    run = _continue(tmp_path, monkeypatch, provider, fail_text_frame=2)
    assert run.gone
    _assert_ended_with_new_text(run.chat, interrupted=True)


def test_an_error_every_key_gets_before_new_text_puts_the_reply_back_paused(tmp_path,
                                                                           monkeypatch):
    provider = Provider(**{_k(1): [[_bad_request()]]})
    run = _continue(tmp_path, monkeypatch, provider)
    entries = _entries(run.chat)
    assert entries[-1]["role"] == "error"                 # the notice, as today
    _assert_back_to_paused(run.chat)                       # the paused reply is still last


def test_an_error_every_key_gets_after_new_text_leaves_the_reply_paused(tmp_path, monkeypatch):
    """keypool-c1f item 4 (moved on purpose: c1d saved it finished, concern
    1): the text the Continue added is kept, the error notice is shown after
    it, and the card offers Continue again -- a second Continue starts from
    the longer text."""
    provider = Provider(**{_k(1): [[TextDelta(text="ld, then"), _bad_request()]]})
    run = _continue(tmp_path, monkeypatch, provider)
    entries = _entries(run.chat)
    assert [e.get("role") for e in entries[1:]] == ["assistant", "error"]   # notice after it
    entry = _entry(run.chat)
    assert entry["content"] == [{"type": "text", "text": "Hello world, then"}, _card()]
    assert entry["stop_reason"] == "pool_paused" and entry["completed"] is True
    assert entry["interrupted"] is False and "paused_card" not in entry
    again = Provider(**{_k(1): [[TextDelta(text=" more.")]]})
    second = _continue(tmp_path, monkeypatch, again, chat=run.chat)
    assert again.asked[0] == continued_messages(HISTORY, "Hello world, then")
    assert _entry(second.chat)["content"] == [{"type": "text", "text": "Hello world, then more."}]


def test_negative_an_ordinary_reply_that_ends_on_an_error_is_still_finished(tmp_path):
    """Item 4 is the Continue's alone: a new reply that wrote text and then
    hit an error ends finished, as today, with no card added."""
    acc = stream_parts.StreamParts(chat_path=None, entry_id="msg_new", sender="Gemini",
                                   target=AGENT, config=None)
    acc.take(TextDelta(text="partial"))
    acc.take(TurnError("client_error", "400 bad", retriable=False, status=400))
    acc.finish()
    acc.end_continue(shown=True)
    assert acc.parts == [{"type": "text", "text": "partial"}]


def test_reasoning_alone_is_not_new_and_goes_with_the_put_back(tmp_path, monkeypatch):
    provider = Provider(**{_k(1): [[ThinkingDelta(thinking="hmm"), TextDelta(text="ld.")]]})
    run = _continue(tmp_path, monkeypatch, provider, stop_on=ThinkingDelta)
    _assert_back_to_paused(run.chat)


def test_a_dropped_attempt_during_a_continue_never_removes_the_saved_reply(tmp_path, monkeypatch):
    """The key's own attempt is dropped (a restart from the start) -- the
    reused entry stays on disk with its saved text throughout."""
    chat = _chat(tmp_path)
    claim, _r = writer._claim_paused_reply(chat, PAUSED_ID, AGENT)
    acc = stream_parts.StreamParts(chat_path=chat, entry_id=PAUSED_ID, sender="Gemini",
                                   target=AGENT, config=None, resume=claim["entry"])
    from server.engine_rebuild.stream_events import AttemptDropped
    acc.take(StreamContinued(attempt=1, kept_chars=9, dropped_thinking=False, message="m"))
    acc.take(TextDelta(text="ld, dropped"))
    acc.take(AttemptDropped(attempt=2, shown=True, message="m"))
    assert _entry(chat)["content"] == [{"type": "text", "text": "Hello wor"}]
    acc.take(TextDelta(text="ld."))
    acc.finish()
    assert acc.parts == [{"type": "text", "text": "Hello world."}]


def test_a_dropped_attempt_on_a_card_only_reply_leaves_the_entry_in_place(tmp_path):
    chat = _chat(tmp_path, _paused_entry(content=[_card()]))
    claim, _r = writer._claim_paused_reply(chat, PAUSED_ID, AGENT)
    acc = stream_parts.StreamParts(chat_path=chat, entry_id=PAUSED_ID, sender="Gemini",
                                   target=AGENT, config=None, resume=claim["entry"])
    from server.engine_rebuild.stream_events import AttemptDropped
    acc.take(TextDelta(text="dropped"))
    acc.take(AttemptDropped(attempt=2, shown=True, message="m"))
    acc.finish()
    assert PAUSED_ID in [e.get("id") for e in _entries(chat)]
    acc.end_continue(shown=True)
    assert acc.parts == [_card()]                          # nothing new: back as it was


def test_negative_a_new_replys_emptied_draft_is_still_removed(tmp_path):
    """Only an entry this request created is removed (today's rule holds)."""
    chat = _chat(tmp_path)
    acc = stream_parts.StreamParts(chat_path=chat, entry_id="msg_mine", sender="Gemini",
                                   target=AGENT, config=None)
    from server.engine_rebuild.stream_events import AttemptDropped
    acc.take(TextDelta(text="dropped"))
    assert "msg_mine" in [e.get("id") for e in _entries(chat)]
    acc.take(AttemptDropped(attempt=2, shown=True, message="m"))
    assert "msg_mine" not in [e.get("id") for e in _entries(chat)]


def test_a_retry_from_the_start_during_a_continue_keeps_the_saved_text(tmp_path, monkeypatch):
    """The real path: a passing provider error mid-continuation restarts the
    same key; the saved reply and the final text are whole."""
    from server.engine_rebuild.stream_events import TurnError as TE
    passing = TE("server_error", "503 unavailable", retriable=True, status=503)
    provider = Provider(**{_k(1): [[TextDelta(text="ld, half"), passing], [TextDelta(text="ld.")]]})
    run = _continue(tmp_path, monkeypatch, provider)
    assert _entry(run.chat)["content"] == [{"type": "text", "text": "Hello world."}]


# =================================================================================
# Reload, restart (fold 3), steer (fold 5), undo
# =================================================================================

def test_a_reload_mid_continue_reads_one_unfinished_entry_with_the_saved_text_first(tmp_path,
                                                                                   monkeypatch):
    seen: list = []

    def snap(event, chat):
        if isinstance(event, TextDelta):
            seen.append(_entry(chat))
    provider = Provider(**{_k(1): [[TextDelta(text="ld"), TextDelta(text=" more.")]]})
    _continue(tmp_path, monkeypatch, provider, on_event=snap)
    mid = seen[-1]
    assert mid["completed"] is False and mid["paused_card"] == _card()
    assert mid["content"][0]["text"].startswith("Hello wor")
    assert not _cards(mid["content"])


def _restart(tmp_path, chat):
    relay = tmp_path / "relay_boot"
    (relay / "chats").mkdir(parents=True)
    target = relay / "chats" / "chat.json"
    target.write_text(chat.read_text(encoding="utf-8"), encoding="utf-8")
    writer._recovery_scan_at_boot(relay)
    return target


def test_a_restart_during_a_continue_with_nothing_added_leaves_it_paused(tmp_path):
    chat = _chat(tmp_path)
    writer._claim_paused_reply(chat, PAUSED_ID, AGENT)
    _assert_back_to_paused(_restart(tmp_path, chat))


def test_a_restart_during_a_continue_keeps_what_it_added_and_stays_paused(tmp_path):
    chat = _chat(tmp_path)
    writer._claim_paused_reply(chat, PAUSED_ID, AGENT)
    writer._upsert_assistant_entry(chat, PAUSED_ID, "Gemini", AGENT,
                                   [{"type": "text", "text": "Hello world, and"}], completed=False)
    entry = _entry(_restart(tmp_path, chat))
    assert entry["content"] == [{"type": "text", "text": "Hello world, and"}, _card()]
    assert entry["completed"] is True and entry["interrupted"] is False
    assert entry["stop_reason"] == "pool_paused" and "paused_card" not in entry


@pytest.mark.parametrize("entry", [
    {"id": "m", "role": "assistant", "completed": False, "content": [{"type": "text", "text": "x"}]},
    {"id": "m", "role": "assistant", "completed": False, "stop_reason": "pool_paused",
     "content": [{"type": "text", "text": "x"}, _card()]},
], ids=["an_ordinary_unfinished_reply", "a_paused_draft_without_a_saved_card"])
def test_negative_any_other_unfinished_entry_is_still_marked_interrupted(tmp_path, entry):
    chat = _chat(tmp_path, entry)
    fixed = _entry(_restart(tmp_path, chat), "m")
    assert fixed["interrupted"] is True


def test_a_steer_during_a_continue_closes_the_reply_finished_then_answers_on(tmp_path,
                                                                            monkeypatch):
    steer = SteerDelivered(messages=HISTORY, count=1)
    provider = Provider(**{_k(1): [[TextDelta(text="ld."), TextDelta(text=" After.")]]})

    def add_words(event, chat):
        if isinstance(event, TextDelta) and event.text == "ld.":
            writer._append_user_entries(chat, [{"id": "msg_steer", "sender": "User",
                                                 "message": "also this"}])
    run = _continue(tmp_path, monkeypatch, provider, on_event=add_words,
                    extra_events={2: steer})
    entries = _entries(run.chat)
    first = _entry(run.chat)
    assert first["completed"] is True and "stop_reason" not in first
    assert "paused_card" not in first
    assert _texts(first["content"]) == ["Hello world."]
    assert [e.get("id") for e in entries][:3] == ["msg_user", PAUSED_ID, "msg_steer"]
    assert run.entry_id != PAUSED_ID and _texts(_entry(run.chat, run.entry_id)["content"]) == [
        " After."]
    after = _restart(tmp_path, run.chat)
    assert all(e.get("interrupted") is not True for e in _entries(after))   # never flagged


def test_undo_after_a_continued_reply_anchors_the_same_turn(tmp_path, monkeypatch):
    """The per-turn undo anchors on the reply's place and time in the chat:
    a Continue keeps the entry's id, turn, timestamp and position, so the
    files the continuation changed are undone with the turn."""
    from server.routes.revert_preview_compute import _anchor_timestamp_at_message
    chat = _chat(tmp_path)
    before = _entries(chat)
    run = _continue(tmp_path, monkeypatch, Provider(**{_k(1): [[TextDelta(text="ld.")]]}),
                    chat=chat)
    after = _entries(run.chat)
    assert [e.get("id") for e in after] == [e.get("id") for e in before]
    for key in ("turn_id", "timestamp", "agent_id"):
        assert after[1][key] == before[1][key]
    for index in (0, 1):
        assert (_anchor_timestamp_at_message("chat.json", str(tmp_path), index)
                == before[index]["timestamp"])


def test_after_a_steer_the_new_entry_is_this_requests_own_and_follows_todays_rules(tmp_path):
    """The answer after the steer goes on in a NEW entry: a dropped attempt
    there removes its emptied draft, as for any new reply; the closed
    continued entry is left finished."""
    from server.engine_rebuild.stream_events import AttemptDropped
    chat = _chat(tmp_path)
    claim, _r = writer._claim_paused_reply(chat, PAUSED_ID, AGENT)
    acc = stream_parts.StreamParts(chat_path=chat, entry_id=PAUSED_ID, sender="Gemini",
                                   target=AGENT, config=None, resume=claim["entry"])
    acc.take(TextDelta(text="ld."))
    acc.take(SteerDelivered(messages=HISTORY, count=1))
    assert acc.entry_id != PAUSED_ID and acc.reused is False
    acc.take(TextDelta(text="dropped"))
    assert acc.entry_id in [e.get("id") for e in _entries(chat)]
    acc.take(AttemptDropped(attempt=2, shown=True, message="m"))
    assert acc.entry_id not in [e.get("id") for e in _entries(chat)]
    assert _entry(chat)["completed"] is True and _texts(_entry(chat)["content"]) == ["Hello world."]


# =================================================================================
# keypool-c1g item 10: the paused reply keeps its model
# =================================================================================

OTHER = "gemini-2.5-pro"


def _paused_on(relay, model, name=None):
    card = _card(model=model) if model is not None else _card()
    if name is not None:
        card["model_name"] = name
    return _chat(relay, _paused_entry(content=[{"type": "text", "text": "Hello wor"}, card]))


def test_a_continue_on_the_model_the_reply_paused_on_runs(relay, monkeypatch):
    _paused_on(relay, GEMINI)
    _config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID})
    assert err is None, err


def test_a_continue_on_another_model_is_refused_model_changed(relay, monkeypatch):
    _paused_on(relay, OTHER, "Gemini 2.5 Pro")
    _config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID})
    assert err["reason"] == "model_changed" and writer.refusal_status(err) == 409
    assert err["message"] == ("This reply paused on Gemini 2.5 Pro, and this agent now uses "
                              "another model, so it cannot go on. Switch the agent back to Gemini "
                              "2.5 Pro to continue it, or send your question again.")
    assert "model_changed" in writer.CONTINUE_REFUSALS


def test_a_card_saved_before_has_no_model_and_continues_on_the_agents_model(relay, monkeypatch):
    _paused_on(relay, None)
    config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID})
    assert err is None, err
    assert config.model_config.model_id == GEMINI


def test_a_live_continue_that_names_the_paused_model_runs_after_the_default_changed(relay,
                                                                                   monkeypatch):
    """The page's live card sends the model it paused on (keypool-c2b): the
    agent's default moved on, the named model is the paused one -- runs."""
    _paused_on(relay, OTHER)
    config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID, "model": OTHER})
    assert err is None, err
    assert config.model_config.model_id == OTHER


@pytest.mark.parametrize("bad", ["", "   ", 7, None, ["x"]], ids=repr)
def test_a_card_whose_model_is_not_a_name_is_read_as_an_older_card(relay, monkeypatch, bad):
    _paused_on(relay, bad)
    _config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID})
    assert err is None, err


def test_an_unknown_model_gets_the_safe_floor_and_its_own_card_continues(relay, monkeypatch):
    record = {"name": "Gem", "provider": "google", "model": "mystery-model-9",
              "api_key_pool": "pool_w"}
    _paused_on(relay, "mystery-model-9")
    _config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID}, record=record)
    assert err is None, err
    _paused_on(relay, GEMINI)
    _config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID}, record=record)
    assert err["reason"] == "model_changed"


def test_a_name_from_the_file_is_named_safely_in_the_refusal(relay, monkeypatch):
    _paused_on(relay, OTHER, "  Gemini\n2.5   Pro" + "x" * 200)
    _config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID})
    assert "Gemini 2.5 Pro" in err["message"] and "\n" not in err["message"]
    assert len(err["message"]) < 400
    _paused_on(relay, OTHER)                                       # no name saved: its id
    _config, _key, err = _parse(monkeypatch, {"continue_of": PAUSED_ID})
    assert "paused on gemini-2.5-pro," in err["message"]


def test_the_card_records_the_model_the_paused_send_used(tmp_path, monkeypatch):
    """A Continue that paused again: its saved card names the model it ran."""
    clock = Clock()
    handle = _handle(tmp_path, clock)
    provider = Provider(**{_k(1): [_rate()], _k(2): [_rate()]})
    run = _continue(tmp_path, monkeypatch, provider, handle=handle, clock=clock)
    card = _entry(run.chat)["content"][-1]
    assert card["type"] == stream_parts.POOL_CARD and card["model"] == GEMINI
    assert card["model_name"]


def test_a_new_reply_that_pauses_records_its_model_on_the_card(tmp_path, monkeypatch):
    from test_keypool_reply_persist import Clock as ReplyClock, Provider as ReplyProvider
    from test_keypool_reply_persist import _handle as reply_handle, _rate as reply_rate
    from test_keypool_reply_persist import _reply as new_reply
    clock = ReplyClock()
    handle = reply_handle(tmp_path, clock)
    provider = ReplyProvider(**{_k(1): [reply_rate()], _k(2): [reply_rate()]})
    run = new_reply(tmp_path, monkeypatch, handle, clock, provider)
    card = run.entry["content"][-1]
    assert card["type"] == stream_parts.POOL_CARD and card["model"] == GEMINI


def test_a_final_save_that_fails_still_leaves_the_model_on_the_drafted_card(tmp_path,
                                                                             monkeypatch):
    """The draft is what a failed final save leaves on disk, so it carries the
    card's model too -- else the reply would read as an older card."""
    from test_keypool_reply_persist import Clock as ReplyClock, Provider as ReplyProvider
    from test_keypool_reply_persist import _assistant, _reply as new_reply
    from test_keypool_reply_persist import _handle as reply_handle, _rate as reply_rate
    clock = ReplyClock()
    handle = reply_handle(tmp_path, clock)
    provider = ReplyProvider(**{_k(1): [reply_rate()], _k(2): [reply_rate()]})
    real = stream_parts._upsert_assistant_entry

    def fail_final(**kw):
        if kw.get("allow_create") is False:
            raise OSError("disk full")
        return real(**kw)
    monkeypatch.setattr(stream_parts, "_upsert_assistant_entry", fail_final)
    run = new_reply(tmp_path, monkeypatch, handle, clock, provider)
    (entry,) = _assistant(run.chat)
    assert entry["content"][-1]["type"] == stream_parts.POOL_CARD
    assert entry["content"][-1]["model"] == GEMINI


def test_negative_a_reply_that_did_not_pause_gets_no_card_model(tmp_path, monkeypatch):
    from server.routes.stream_request_continue import with_card_model
    parts = [{"type": "text", "text": "done"}]
    assert with_card_model(parts, {"model": GEMINI, "model_name": "Gemini"}) == parts
    card = _card(model="kept")
    assert with_card_model([card], {"model": GEMINI})[-1]["model"] == "kept"   # never rewritten
    assert with_card_model([_card()], {})[-1].get("model") is None              # no model named
