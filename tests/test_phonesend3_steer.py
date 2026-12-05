"""phonesend-3 slice A -- the text box never locks; a send during an answer STEERS it.

Plan: docs/PLANS/ide-phone/2026-09-24-phonesend3-type-and-send-while-a-reply-streams.md
(slice A, items 1-6).

WHAT THIS MEASURES

Server (no browser):
  * a send with no answer in flight is not held as a steer message: the steer
    route says so and nothing is queued, so the page sends it normally;
  * a send during a tool step is delivered at the NEXT step of the SAME turn:
    one run of the agent session, and the model's next request carries the
    text, merged into the tool-result message (strict alternation). Control:
    the same run with nothing sent carries only the tool result;
  * a send during a reply with no further step stays pending after the turn
    ends, ready for the follow-up turn (the claim hands it over once);
  * two quick steer messages keep their order, in the model's request, in the
    saved chat, and in the claim;
  * a steer message left over from an earlier turn reaches the next turn at its
    first step;
  * the merged history keeps strict alternation for the Anthropic, OpenAI and
    Gemini shapes (the OpenAI shape puts the tool rows straight after the tool
    call, then the person's words);
  * the Rebuild stream binds its session to the chat only while it owns the
    chat's hold (that is how the agent loop finds the chat's steer messages);
  * the routes: queue, read back, claim, refuse empty text.

Browser (real server, real index.html in Chromium; phone 390 x 844 touch and
desktop 1280 x 800):
  * while an answer arrives the text box takes typing and Send is shown and
    enabled; Send posts a steer message, which shows at once as the person's
    message marked with PENDING_MARK (below);
  * a reply with no tool step: when it ends, the follow-up turn starts at once
    with the steer message (no second press), and the mark goes;
  * a reply with a tool step, two devices: the steer message sent from the
    other device shows pending on both, is delivered inside the SAME answer
    (one stream on the answering page, the model's second request carries it),
    and the mark goes on both.

DISCLOSED SUBSTITUTIONS: the model is a tiny fake on 127.0.0.1 (keyless
"ollama" agent, the PS-2 launcher and page helpers from
tests/test_phonesend_edges.py); in "tool" mode it asks for the read-only
`glob` tool once and holds that request open until the test lets it finish;
it records every request body so the test can read what the model was sent.
The agent loop's model call is faked in the server tests (stream_turn,
assemble and the turn context), the rest of the agent session is real.

Run: py -m pytest tests/test_phonesend3_steer.py -q
     (set PHONESEND3_SHOTS=<folder> to save the screenshots)
"""
import asyncio
import dataclasses
import io
import json
import os
import sys
import time
import types

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from lib_phonesend3_browser import (  # noqa: E402,F401 -- tests/ is on sys.path above
    SERVER_FOLLOWUP_S, _SHOWN_JS, _edges, bodies_with, describe_bodies, shot, shown_as_ordinary, steer_bubbles,
    steer_diag,
    drop_turn_ended, wait_for, watch_steer, chromium, model, server, steer_model)  # fixtures by name

PENDING_MARK = "The AI will read this at its next step, or right after this reply"
STEER = "steer-text-9c41 please use bullet points"
STEER_2 = "steer-second-5d20 and keep it short"
READY_S = 3.0


# ================================================================ server level

@pytest.fixture
def env(tmp_path, monkeypatch):
    """Fresh hold, event log and steer inbox, all persisted under tmp_path."""
    from server.chatsync import ChatEventLog, TurnGate
    from server.chatsync_steer import SteerInbox
    from server.routes.shared_state import state
    ChatEventLog.reset_instance()
    TurnGate.reset_instance()
    SteerInbox.reset_instance()
    monkeypatch.setattr(state, "chats_dir", str(tmp_path), raising=False)
    ChatEventLog.get_instance(persist_dir=str(tmp_path))
    SteerInbox.get_instance(persist_dir=str(tmp_path))
    yield tmp_path
    ChatEventLog.reset_instance()
    TurnGate.reset_instance()
    SteerInbox.reset_instance()


def _new_chat(folder, name, messages=None):
    with open(os.path.join(str(folder), name), "w", encoding="utf-8") as handle:
        json.dump(messages or [], handle)
    return name


def _saved(folder, name):
    with open(os.path.join(str(folder), name), encoding="utf-8") as handle:
        raw = json.load(handle)
    return raw if isinstance(raw, list) else raw.get("messages", [])


def _event_types(chat):
    from server.chatsync import ChatEventLog
    return [e["type"] for e in ChatEventLog.get_instance().events_after(chat, 0)]


def _hold(chat, action_id="a1", device="Phone"):
    from server.chatsync import TurnGate
    ok, _held = TurnGate.get_instance().try_begin(chat, action_id=action_id, device_name=device)
    assert ok


@dataclasses.dataclass(frozen=True)
class _Cfg:
    """Stand-in for AgentLoopConfig: the fields run_agent_loop and the runner
    read. The prompt compile, the turn context and the model call are faked."""
    messages: tuple
    session_id: object = None
    compilation_config: object = None
    model_config: object = None
    token_budget: object = None
    max_turns: int = 10
    source_slug: object = None
    session: object = None
    agent_manager: object = None


def _complete(stop_reason, tool_calls=()):
    from server.engine_rebuild.stream_events import TurnComplete, TurnResult
    from server.engine_rebuild.workload import WorkloadKind
    return TurnComplete(result=TurnResult(
        response_text="", thinking_text="", tool_calls=tuple(tool_calls),
        input_tokens=0, output_tokens=0, stop_reason=stop_reason,
        workload_kind=WorkloadKind.INTERACTIVE,
    ))


class _FakeModel:
    """Records the messages of every model request; the first request asks for
    one tool when `tool_steps` is 1, every later one answers in plain text."""

    def __init__(self, tool_steps=1):
        self.requests = []
        self.tool_steps = tool_steps

    async def stream_turn(self, ctx, stream_fn):
        from server.engine_rebuild.stream_events import TextDelta, ToolUseBlock
        self.requests.append(tuple(ctx.messages))
        if len(self.requests) <= self.tool_steps:
            block = ToolUseBlock(tool_use_id="t%d" % len(self.requests), name="glob",
                                 input={"pattern": "*"})
            yield block
            yield _complete("tool_use", (block,))
        else:
            yield TextDelta(text="done")
            yield _complete("end_turn")


def _patch_loop(monkeypatch, model):
    from server.engine_rebuild import agent_loop
    monkeypatch.setattr(agent_loop, "assemble",
                        lambda cfg: types.SimpleNamespace(segments=("system",), cache_breakpoints=()))
    monkeypatch.setattr(agent_loop, "_build_turn_context",
                        lambda config, blocks, bps=(): types.SimpleNamespace(messages=config.messages))
    monkeypatch.setattr(agent_loop, "stream_turn", model.stream_turn)


def _dispatcher(on_tool=None):
    from server.engine_rebuild.tool_dispatcher import DispatchLogEntry, ToolResultBlock

    async def dispatch(tu, ctx, *, approved_ids=None):
        if on_tool is not None:
            on_tool()
        return (ToolResultBlock(tool_use_id=tu.tool_use_id, content="a.md\nb.md", is_error=False),
                DispatchLogEntry(tool_name=tu.name, duration_ms=0.0, is_error=False,
                                 content_size=9, error_reason=None))
    return dispatch


def _run_session(cfg, dispatcher):
    from server.engine_rebuild.agent_runner import run_agent_session
    from server.engine_rebuild.tool_base import ToolContext

    async def go():
        out = []
        ctx = ToolContext(session_id=cfg.session_id or "none", agent_id="agent", working_dir=".")
        async for event in run_agent_session(cfg, ctx, dispatcher):
            out.append(event)
        return out
    return asyncio.run(go())


def _config(session_id="sess-1", text="list the files"):
    from server.engine_rebuild.model_router import Provider
    return _Cfg(messages=({"role": "user", "content": text},), session_id=session_id,
                model_config=types.SimpleNamespace(provider=Provider.OPENAI, model_id="fake"))


def _post(chat, text, steer_id, device="Desk"):
    from server import chatsync_steer
    return chatsync_steer.post(chat, text, steer_id=steer_id, device_name=device)


def _steers(tool_calling):
    """Whether an answer steers, from a RESOLVED capability profile (the
    person's per-agent override on a model id nobody lists), never a name."""
    from server.engine_rebuild.steer_capability import turn_can_steer
    return turn_can_steer("zeta-unlisted-model",
                          {"capability_overrides": {"tool_calling": tool_calling}})


def _noted(env, chat, steer_id):
    """toolsfirst S1: a steer message reaches the model behind the clock note
    of the entry it was saved as -- the bytes every later request replays."""
    from server.engine_rebuild.model_notes import with_clock_note
    entry = [m for m in _saved(env, chat) if m.get("id") == steer_id][0]
    return with_clock_note(entry["message"], entry["timestamp"])


def _texts(message):
    content = message.get("content")
    if isinstance(content, str):
        return [content]
    return [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"]


def test_a_send_with_no_answer_in_flight_is_not_held(env):
    chat = _new_chat(env, "s0.json")
    answer = _post(chat, STEER, "st-0")
    assert answer["status"] == "no_turn"
    from server import chatsync_steer
    assert chatsync_steer.pending(chat) == []
    assert "steer_queued" not in _event_types(chat)


def test_a_send_during_a_tool_step_is_delivered_at_the_next_step_of_the_same_turn(env, monkeypatch):
    from server import chatsync_steer
    chat = _new_chat(env, "s1.json", [{"id": "u1", "sender": "User", "message": "list the files",
                                        "turn_id": 1}])
    _hold(chat)
    chatsync_steer.bind("sess-1", chat, steers=_steers(True))
    model = _FakeModel(tool_steps=1)
    _patch_loop(monkeypatch, model)
    events = _run_session(_config(), _dispatcher(on_tool=lambda: _post(chat, STEER, "st-1")))

    assert len(model.requests) == 2, "one turn, two model requests"
    first, second = model.requests
    assert all(STEER not in json.dumps(m) for m in first), "the first request cannot carry it"
    last = second[-1]
    assert last["role"] == "user"
    kinds = [b.get("type") for b in last["content"]]
    assert kinds == ["tool_result", "text"], "tool result first, then the person's words: %s" % kinds
    assert last["content"][1]["text"] == _noted(env, chat, "st-1")
    assert last["content"][1]["text"].endswith("]\n" + STEER)
    roles = [m["role"] for m in second]
    assert all(a != b for a, b in zip(roles, roles[1:])), "strict alternation: %s" % roles
    # handed on once, so the stream splits the saved answer there; it never
    # reaches the wire (phonesend3_review_cases.py, B1)
    from server.engine_rebuild.steer_delivery import SteerDelivered
    assert sum(isinstance(e, SteerDelivered) for e in events) == 1
    # saved as the person's message, and every page is told it was delivered
    saved = [m for m in _saved(env, chat) if m.get("id") == "st-1"]
    assert len(saved) == 1 and saved[0]["sender"] == "User" and saved[0]["message"] == STEER
    types_ = _event_types(chat)
    assert types_.index("steer_queued") < types_.index("steer_delivered")
    assert chatsync_steer.pending(chat) == []


def test_control_the_same_turn_with_nothing_sent_carries_only_the_tool_result(env, monkeypatch):
    from server import chatsync_steer
    chat = _new_chat(env, "s2.json")
    _hold(chat)
    chatsync_steer.bind("sess-1", chat, steers=_steers(True))
    model = _FakeModel(tool_steps=1)
    _patch_loop(monkeypatch, model)
    _run_session(_config(), _dispatcher())
    last = model.requests[1][-1]
    assert [b.get("type") for b in last["content"]] == ["tool_result"]
    assert "steer_delivered" not in _event_types(chat)


def test_a_session_not_bound_to_the_chat_takes_nothing(env, monkeypatch):
    from server import chatsync_steer
    chat = _new_chat(env, "s3.json")
    _hold(chat)
    model = _FakeModel(tool_steps=1)
    _patch_loop(monkeypatch, model)
    _run_session(_config(session_id="another-session"),
                 _dispatcher(on_tool=lambda: _post(chat, STEER, "st-3")))
    assert STEER not in json.dumps(model.requests[1])
    assert [p["id"] for p in chatsync_steer.pending(chat)] == ["st-3"]


def test_a_send_during_a_reply_with_no_step_left_waits_for_the_follow_up(env, monkeypatch):
    from server import chatsync_steer
    chat = _new_chat(env, "s4.json")
    _hold(chat)
    chatsync_steer.bind("sess-1", chat, steers=_steers(True))
    model = _FakeModel(tool_steps=0)

    original = model.stream_turn

    async def reply_then_send(ctx, stream_fn):
        async for event in original(ctx, stream_fn):
            if getattr(event, "text", None) == "done":
                _post(chat, STEER, "st-4")      # the person sends while the reply streams
            yield event
    model.stream_turn = reply_then_send
    _patch_loop(monkeypatch, model)
    _run_session(_config(), _dispatcher())
    assert len(model.requests) == 1
    assert [p["text"] for p in chatsync_steer.pending(chat)] == [STEER]
    claimed = chatsync_steer.claim(chat)["items"]
    assert [c["text"] for c in claimed] == [STEER]
    assert chatsync_steer.claim(chat)["items"] == [], "a claim hands it over once"
    assert "steer_claimed" in _event_types(chat)


def test_two_quick_steers_keep_their_order(env, monkeypatch):
    from server import chatsync_steer
    chat = _new_chat(env, "s5.json")
    _hold(chat)
    chatsync_steer.bind("sess-1", chat, steers=_steers(True))
    model = _FakeModel(tool_steps=1)
    _patch_loop(monkeypatch, model)

    def both():
        _post(chat, STEER, "st-5a")
        _post(chat, STEER_2, "st-5b")
    _run_session(_config(), _dispatcher(on_tool=both))
    last = model.requests[1][-1]
    assert _texts(last) == [_noted(env, chat, "st-5a") + "\n\n" + _noted(env, chat, "st-5b")]
    ids = [m.get("id") for m in _saved(env, chat)]
    assert ids.index("st-5a") < ids.index("st-5b")
    # the claim keeps the order too
    _post(chat, "one", "st-5c")
    _post(chat, "two", "st-5d")
    assert [c["text"] for c in chatsync_steer.claim(chat)["items"]] == ["one", "two"]


def test_a_steer_left_from_an_earlier_turn_reaches_the_next_turn_at_its_first_step(env, monkeypatch):
    from server import chatsync_steer
    chat = _new_chat(env, "s6.json")
    _hold(chat)
    _post(chat, STEER, "st-6")          # nobody claimed it (the phone slept)
    chatsync_steer.bind("sess-1", chat, steers=_steers(True))
    model = _FakeModel(tool_steps=0)
    _patch_loop(monkeypatch, model)
    _run_session(_config(text="the next question"), _dispatcher())
    first = model.requests[0]
    assert len(first) == 1 and _texts(first[0]) == ["the next question\n\n" + _noted(env, chat, "st-6")]


def test_the_steer_inbox_survives_a_restart(env):
    from server import chatsync_steer
    from server.chatsync_steer import SteerInbox
    chat = _new_chat(env, "s7.json")
    _hold(chat)
    _post(chat, STEER, "st-7")
    SteerInbox.reset_instance()
    SteerInbox.get_instance(persist_dir=str(env))
    assert [p["id"] for p in chatsync_steer.pending(chat)] == ["st-7"]
    assert not any(n.startswith("s7") and n != "s7.json" and n.endswith(".json")
                   and not n.endswith(".chatsync.json") for n in os.listdir(str(env))), (
        "the inbox file must not look like a chat in the chat list")


# -- history shapes (strict alternation on every provider)

def _steered_history():
    return (
        {"role": "user", "content": "list the files"},
        {"role": "assistant", "content": [
            {"type": "text", "text": "Looking."},
            {"type": "tool_use", "id": "t1", "name": "glob", "input": {"pattern": "*"}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "a.md", "is_error": False},
            {"type": "text", "text": STEER}]},
    )


def test_merge_puts_the_text_in_the_tool_result_message_and_appends_after_an_assistant():
    from server.engine_rebuild.steer_delivery import merge_steer
    base = _steered_history()[:2] + ({"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "a.md", "is_error": False}]},)
    merged = merge_steer(base, [STEER])
    assert merged == _steered_history()
    assert base[2]["content"][-1]["type"] == "tool_result", "the input is not mutated"
    after_assistant = merge_steer(base[:2], [STEER])
    assert after_assistant[-1] == {"role": "user", "content": STEER}
    assert merge_steer(base, []) is base


def test_alternation_holds_for_the_anthropic_shape():
    from server.engine_rebuild.anthropic_cache_markers import normalize_message_content
    out = normalize_message_content(_steered_history())
    assert [m["role"] for m in out] == ["user", "assistant", "user"]
    assert [b["type"] for b in out[2]["content"]] == ["tool_result", "text"]


def test_alternation_holds_for_the_openai_shape():
    from server.engine_rebuild.openai_compat_history import translate_messages
    out = translate_messages(("system",), _steered_history())
    roles = [m["role"] for m in out]
    assert roles == ["system", "user", "assistant", "tool", "user"], roles
    assert out[-1]["content"] == [{"type": "text", "text": STEER}]


def test_alternation_holds_for_the_gemini_shape():
    from server.engine_rebuild.google_stream import _translate_messages
    out = _translate_messages(_steered_history())
    assert [c.role for c in out] == ["user", "model", "user"]
    last = out[-1].parts
    assert last[0].function_response is not None and last[0].function_response.name == "glob"
    assert last[1].text == STEER


def test_alternation_holds_for_the_vertex_gemini_shape():
    from server.engine_rebuild.vertex_stream import _translate_messages
    out = _translate_messages(_steered_history())
    assert [c["role"] for c in out] == ["user", "model", "user"]
    assert "functionResponse" in out[-1]["parts"][0]
    assert out[-1]["parts"][1] == {"text": STEER}


# -- the stream binds its session to the chat only while it owns the hold

def test_the_owning_stream_binds_its_session_to_the_chat_while_it_runs(env, monkeypatch):
    from server import chatsync_steer
    import server.routes.engine_rebuild_stream as route
    from server.routes.stream_request_parser import _resolve_session_id
    seen = {}

    def body(handler, data):
        seen["chat"] = chatsync_steer.bound_chat(_resolve_session_id(data))
        return True
    monkeypatch.setattr(route, "_stream", body)
    _hold("b1.json")
    data = {"chat": "b1.json", "action_id": "a1", "agent_id": "x"}
    route.handle_stream(_Handler(), data)
    assert seen["chat"] == "b1.json"
    assert chatsync_steer.bound_chat(_resolve_session_id(data)) is None


def test_a_stream_without_the_hold_binds_nothing(env, monkeypatch):
    from server import chatsync_steer
    import server.routes.engine_rebuild_stream as route
    from server.routes.stream_request_parser import _resolve_session_id
    seen = {}

    def body(handler, data):
        seen["chat"] = chatsync_steer.bound_chat(_resolve_session_id(data))
        return True
    monkeypatch.setattr(route, "_stream", body)
    _hold("b2.json")
    route.handle_stream(_Handler(), {"chat": "b2.json", "agent_id": "x"})
    assert seen["chat"] is None


# -- the routes

class _Handler:
    def __init__(self, body=None):
        raw = json.dumps(body or {}).encode("utf-8")
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status = None

    def send_response(self, status):
        self.status = status

    def send_header(self, *_args):
        pass

    def end_headers(self):
        pass

    def json(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _route_post(path, body):
    from server.routes import chatsync as route
    handler = _Handler(body)
    assert route.handle_post(handler, path) is True
    return handler.status, handler.json()


def _route_get(path, query):
    from server.routes import chatsync as route
    handler = _Handler()
    assert route.handle_get(handler, path, query) is True
    return handler.status, handler.json()


def test_the_steer_route_queues_during_an_answer_and_reads_back(env):
    _new_chat(env, "r1.json")
    status, body = _route_post("/api/chatsync/steer", {"chat": "r1", "message": "no answer yet",
                                                       "action_id": "st-r0"})
    assert status == 409 and body["error"] == "no_turn"
    _hold("r1.json")
    status, body = _route_post("/api/chatsync/steer", {"chat": "r1", "message": STEER,
                                                       "action_id": "st-r1", "device_name": "Phone"})
    assert status == 200 and body["status"] == "queued" and body["id"] == "st-r1"
    status, body = _route_get("/api/chatsync/steer", {"chat": ["r1.json"]})
    assert status == 200 and body["held"] is True
    assert [(p["id"], p["text"], p["device_name"]) for p in body["pending"]] == [
        ("st-r1", STEER, "Phone")]
    status, body = _route_post("/api/chatsync/steer/claim", {"chat": "r1.json"})
    assert status == 200 and [c["text"] for c in body["items"]] == [STEER]
    status, body = _route_get("/api/chatsync/steer", {"chat": ["r1.json"]})
    assert body["pending"] == []


def test_the_steer_route_refuses_empty_text(env):
    _hold("r2.json")
    status, body = _route_post("/api/chatsync/steer", {"chat": "r2", "message": "   ",
                                                       "action_id": "st-r2"})
    assert status == 400
    from server import chatsync_steer
    assert chatsync_steer.pending("r2.json") == []


def test_the_post_table_routes_the_steer_paths():
    from server.routes import _POST_DISPATCH, chatsync
    for path in ("/api/chatsync/steer", "/api/chatsync/steer/claim",
                 "/api/chatsync/steer/cancel", "/api/chatsync/steer/release"):
        assert any(path.startswith(prefix) and module is chatsync
                   for prefix, module in _POST_DISPATCH), path


def test_the_fake_model_counts_only_model_turns(model):
    """The server's capability read (Ollama POST /api/show) is not a turn: the
    nightly of 2026-10-09 failed 'one answer, N requests' whenever the
    capability cache refreshed mid-test. A turn (it carries messages) counts."""
    import urllib.error
    import urllib.request

    def post(path, payload):
        req = urllib.request.Request(model.base_url + path, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, b""

    before = list(model.other_posts)
    status, _ = post("/api/show", {"model": "fake-model"})
    assert status == 404 and model.bodies == []
    assert model.other_posts[len(before):] == ["/api/show"]
    status, raw = post("/v1/chat/completions", {"model": "fake-model", "stream": True,
                                                "messages": [{"role": "user", "content": "hi"}]})
    assert status == 200 and b"[DONE]" in raw
    assert len(model.bodies) == 1


# ================================================================ browser

WIDTHS = [pytest.param({"width": 390, "height": 844}, id="phone"),
          pytest.param({"width": 1280, "height": 800}, id="desktop")]


@pytest.mark.parametrize("viewport", WIDTHS)
def test_type_and_send_during_a_reply_then_the_follow_up_runs_at_once(chromium, server, model, viewport):
    edges = _edges()
    chat = edges.new_chat(server)
    page = edges.open_page(chromium, server.url, viewport, chat, "Test Device")
    label = "phone" if edges.is_phone(viewport) else "desktop"
    watch_steer(page)
    try:
        model.mode = "drip"
        edges.type_and_send(page, "tell me something long", viewport)
        edges.wait_stream(page, 0, "arriving")
        state = edges.state_of(page)
        assert state["input_editable"], "the text box is locked while the answer arrives: %s" % state
        assert state["send_shown"] and not state["send_disabled"], (
            "Send is not available while the answer arrives: %s" % state)
        assert "Test Device" in state["badge"], "the streaming badge stays as information: %s" % state
        edges.type_and_send(page, STEER, viewport)
        pending = wait_for(lambda: [b for b in steer_bubbles(page, STEER)
                                    if b["state"] == "pending" and b["mark"]], 5.0)
        assert pending and pending[0]["mark"] == PENDING_MARK, (
            steer_bubbles(page, STEER), steer_diag(page, chat))
        assert page.evaluate("window.__ps.streams.length") == 1, "a steer message starts no new answer"
        assert page.evaluate("window.getComposerText ? window.getComposerText().trim() : ''") == "", (
            "the text box is cleared after the send")
        shot(page, "%s-pending-no-tool" % label, viewport)
        model.mode = "short"
        model.release.set()
        edges.wait_stream(page, 0)
        started = wait_for(lambda: page.evaluate("window.__ps.streams.length") >= 2, READY_S)
        assert started, "the follow-up turn did not start at once after the answer ended: %s" % (
            steer_diag(page, chat),)
        edges.wait_stream(page, 1)
        assert bodies_with(model, STEER), "the model was never sent the steer message"
        assert 0 not in bodies_with(model, STEER), "the first request could not carry it"
        gone = wait_for(lambda: shown_as_ordinary(page, STEER), 5.0)
        assert gone, "not shown once and unmarked after delivery: %s" % page.evaluate(_SHOWN_JS, STEER)
        assert page.evaluate("window.__ps.sends") == [200, 200]
        ok, state, _ = edges.wait_state(page, edges.ready, READY_S)
        assert ok, "the page did not finish ready: %s" % state
        shot(page, "%s-delivered-no-tool" % label, viewport)
        assert not page.__errors, page.__errors
    finally:
        model.release.set()
        edges.close_page(page)


@pytest.mark.parametrize("viewport", WIDTHS)
def test_stop_still_stops_and_the_unread_steer_stays_shown_not_sent(chromium, server, model, viewport):
    """Decision 5, as amended by stopall-b item 4 and stopall-a item 5
    (2026-10-29): Stop ends the answer, and the steer message it never read
    stays shown as the person's words -- no follow-up turn starts on its own."""
    edges = _edges()
    chat = edges.new_chat(server)
    page = edges.open_page(chromium, server.url, viewport, chat, "Test Device")
    try:
        model.mode = "drip"
        edges.type_and_send(page, "tell me something long", viewport)
        edges.wait_stream(page, 0, "arriving")
        edges.type_and_send(page, STEER, viewport)
        assert wait_for(lambda: [b for b in steer_bubbles(page, STEER) if b["mark"]], 5.0), (
            steer_bubbles(page, STEER))
        assert not bodies_with(model, STEER), "nothing reads it before a step"
        model.mode = "short"
        edges.press_stop(page, viewport)
        edges.wait_stream(page, 0)
        started = wait_for(lambda: page.evaluate("window.__ps.streams.length") >= 2, READY_S * 2)
        assert not started, "a follow-up started on its own after Stop"
        # wait past the server's follow-up timer itself, not a page-ready margin
        sent = wait_for(lambda: bodies_with(model, STEER), SERVER_FOLLOWUP_S + 3.0)
        assert not sent, "no request carries the steer message after Stop"
        assert steer_bubbles(page, STEER), "the person's words stay shown after Stop"
        assert not page.__errors, page.__errors
    finally:
        model.release.set()
        edges.close_page(page)


@pytest.mark.parametrize("viewport", WIDTHS)
def test_the_follow_up_starts_even_when_the_page_misses_the_answer_ended_event(
        chromium, server, model, viewport):
    """The page that sent it saw its own answer end; it needs no broadcast."""
    edges = _edges()
    chat = edges.new_chat(server)
    page = edges.open_page(chromium, server.url, viewport, chat, "Test Device")
    watch_steer(page)
    drop_turn_ended(page)
    try:
        model.mode = "drip"
        edges.type_and_send(page, "tell me something long", viewport)
        edges.wait_stream(page, 0, "arriving")
        edges.type_and_send(page, STEER, viewport)
        assert wait_for(lambda: [b for b in steer_bubbles(page, STEER) if b["mark"]], 5.0)
        model.mode = "short"
        model.release.set()
        edges.wait_stream(page, 0)
        started = wait_for(lambda: page.evaluate("window.__ps.streams.length") >= 2, READY_S)
        assert started, "no follow-up without the broadcast: %s" % (steer_diag(page, chat),)
        edges.wait_stream(page, 1)
        assert bodies_with(model, STEER), "the model was never sent the steer message"
    finally:
        model.release.set()
        edges.close_page(page)


@pytest.mark.parametrize("sender_vp,steerer_vp", [
    pytest.param(WIDTHS[1].values[0], WIDTHS[0].values[0], id="desktop-answers-phone-steers"),
    pytest.param(WIDTHS[0].values[0], WIDTHS[1].values[0], id="phone-answers-desktop-steers"),
])
def test_a_steer_from_another_device_is_delivered_inside_the_same_answer(
        chromium, server, model, sender_vp, steerer_vp):
    edges = _edges()
    chat = edges.new_chat(server)
    sender = edges.open_page(chromium, server.url, sender_vp, chat, "Answering Device")
    steerer = edges.open_page(chromium, server.url, steerer_vp, chat, "Steering Device")
    s_label = "phone" if edges.is_phone(steerer_vp) else "desktop"
    a_label = "phone" if edges.is_phone(sender_vp) else "desktop"
    try:
        model.mode = "tool"
        edges.type_and_send(sender, "list the markdown files", sender_vp)
        assert model.first_seen.wait(30), "the model was never asked"
        ok, state, _ = edges.wait_state(steerer, lambda s: "Answering Device" in s["badge"], 5.0)
        assert ok, "the other device does not show the answer arriving: %s" % state
        assert state["input_editable"] and state["send_shown"] and not state["send_disabled"], state
        edges.type_and_send(steerer, STEER, steerer_vp)
        for page, name in ((steerer, "steering page"), (sender, "answering page")):
            pending = wait_for(lambda: [b for b in steer_bubbles(page, STEER)
                                        if b["state"] == "pending" and b["mark"] == PENDING_MARK], 5.0)
            assert pending, "%s does not show the steer message pending: %s" % (
                name, steer_bubbles(page, STEER))
        shot(steerer, "%s-pending-steer-from-this-device" % s_label, steerer_vp)
        shot(sender, "%s-pending-steer-from-other-device" % a_label, sender_vp)
        model.release.set()
        edges.wait_stream(sender, 0)
        assert len(model.bodies) == 2, "one answer, two model requests: %s" % describe_bodies(model)
        second = model.bodies[1]["messages"]
        roles = [m["role"] for m in second]
        assert roles[-2:] == ["tool", "user"], roles
        assert STEER in json.dumps(second[-1]), second[-1]
        assert STEER not in json.dumps(model.bodies[0])
        for page, name in ((steerer, "steering page"), (sender, "answering page")):
            gone = wait_for(lambda: shown_as_ordinary(page, STEER), 5.0)
            assert gone, "%s: not shown once and unmarked after delivery: %s" % (
                name, page.evaluate(_SHOWN_JS, STEER))
        # delivered in the same answer: no follow-up turn starts
        time.sleep(READY_S)
        assert sender.evaluate("window.__ps.streams.length") == 1
        assert steerer.evaluate("window.__ps.streams.length") == 0
        assert len(model.bodies) == 2
        shot(steerer, "%s-delivered-steer-from-this-device" % s_label, steerer_vp)
        shot(sender, "%s-delivered-steer-from-other-device" % a_label, sender_vp)
        assert not sender.__errors and not steerer.__errors, (sender.__errors, steerer.__errors)
    finally:
        model.release.set()
        edges.close_page(sender)
        edges.close_page(steerer)


from phonesend3_review_cases import *  # noqa: E402,F401,F403
from phonesend3_capability_cases import *  # noqa: E402,F401,F403
from phonesend3_cancel_browser_cases import *  # noqa: E402,F401,F403
from phonesend3_review2_cases import *  # noqa: E402,F401,F403
from phonesend3_review2_browser_cases import *  # noqa: E402,F401,F403
