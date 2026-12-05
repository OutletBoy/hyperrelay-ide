"""toolsfirst S5 planexit -- the AI proposes a plan, the person approves it on a card.

Plan: docs/PLANS/ide-product/2026-12-02-toolsfirst-the-ides-tools-work-like-claude-codes.md
(the "S5 planexit" block and "Inputs and their classes (S5 planexit)").

Server half: the two plan tools run THROUGH the permission engine in plan mode (the
gate used to BLOCK them before they ran), the runner's plan pause on the approval
broker, who may leave plan mode (only the person's Approve, or their own selector),
the per-request re-seed that no longer undoes an AI-entered plan mode, and the
`mode_changed` chat event. Browser half (bottom of the file): the plan card at
1280x800 and 390x844, and the page's selector following the event.
"""
import asyncio
import dataclasses
import json
import os
import sys

import pytest

from server.engine_rebuild import (
    agent_runner, approval_broker, mode_state, plan_exit, plan_mode_state, turn_cancel,
)
from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
from server.engine_rebuild.stream_events import (
    ApprovalRequestEvent, ToolResultBlock, ToolUseBlock, TurnComplete, TurnResult,
)
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
from server.engine_rebuild.tools.enter_plan_mode import EnterPlanModeTool
from server.engine_rebuild.tools.exit_plan_mode import ExitPlanModeTool
from server.engine_rebuild.workload import WorkloadKind


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    mode_state._reset_for_tests()
    plan_mode_state._reset_for_tests()
    plan_exit._reset_for_tests()
    events = []

    def fake_record(chat_id, event_type, payload=None, **kw):
        events.append((chat_id, event_type, dict(payload or {})))
        return {"chat_id": chat_id, "type": event_type, "payload": payload}

    from server import chatsync
    monkeypatch.setattr(chatsync, "record_mutation", fake_record)
    yield events
    mode_state._reset_for_tests()
    plan_mode_state._reset_for_tests()
    plan_exit._reset_for_tests()


@pytest.fixture
def bound(monkeypatch):
    """Bind a session to a chat the way a running reply is bound."""
    from server import chatsync_steer
    chats = {"s-bound": "plan-chat.json"}

    class _Inbox:
        persist_dir = None

        def bound_chat(self, session_id):
            return chats.get(str(session_id))

    monkeypatch.setattr(chatsync_steer, "inbox_of", lambda sid: _Inbox())
    return chats


def _ctx(sid="s1", root="."):
    return ToolContext(session_id=sid, agent_id="a1", working_dir=str(root))


def _enter(sid="s1", reason="look first"):
    return EnterPlanModeTool().execute({"reason": reason}, _ctx(sid))


# ---------------------------------------------------------------------------
# 1. Both plan tools run through the permission engine in plan mode
# ---------------------------------------------------------------------------

def _dispatch(tmp_path, sid, name, params):
    registry = {"exit_plan_mode": ExitPlanModeTool(), "enter_plan_mode": EnterPlanModeTool()}
    engine = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path), yolo_mode=False))
    tu = ToolUseBlock(tool_use_id="tu-1", name=name, input=params)
    return asyncio.run(dispatch_tool_use(tu, _ctx(sid, tmp_path), registry, engine))


def test_pe_exit_runs_through_the_engine_in_plan(tmp_path):
    mode_state.set_mode("s1", "plan")
    block, log = _dispatch(tmp_path, "s1", "exit_plan_mode", {"plan": "1. read\n2. change"})
    assert log.error_reason is None, (log.error_reason, block.content)
    assert plan_exit.is_plan_card("exit_plan_mode", block), block.content
    assert mode_state.get_mode("s1") == "plan"          # running it changes nothing yet


def test_pe_enter_runs_through_the_engine_in_plan(tmp_path):
    mode_state.set_mode("s1", "plan")
    block, log = _dispatch(tmp_path, "s1", "enter_plan_mode", {"reason": "again"})
    assert log.error_reason is None, (log.error_reason, block.content)
    assert "already" in block.content.lower()


def test_pe_both_plan_tools_are_read_only():
    assert EnterPlanModeTool().is_read_only({}) is True
    assert ExitPlanModeTool().is_read_only({"plan": "x"}) is True


# ---------------------------------------------------------------------------
# 2. enter_plan_mode -- saves the mode it left
# ---------------------------------------------------------------------------

def test_pe_enter_saves_the_mode_it_left(_clean, bound):
    mode_state.seed_from_page("s-bound", "auto")
    res = _enter("s-bound")
    assert mode_state.get_mode("s-bound") == "plan"
    assert mode_state.approve_target("s-bound") == ("auto", "")
    assert "plan mode" in res.content.lower()
    assert _clean == [("plan-chat.json", "mode_changed", {"mode": "plan", "by": "ai"})]


def test_pe_enter_no_chat(_clean):
    res = _enter("s-loose")
    assert mode_state.get_mode("s-loose") == "plan"
    assert not res.is_error
    assert _clean == []                                    # no chat bound: no event


def test_pe_enter_empty_reason():
    res = _enter("s1", reason="")
    assert mode_state.get_mode("s1") == "plan"
    assert "reason" not in res.content.lower()


def test_pe_enter_twice_keeps_saved(_clean, bound):
    mode_state.seed_from_page("s-bound", "semiauto")
    _enter("s-bound")
    again = _enter("s-bound")                               # a replayed call after a retry
    assert "already" in again.content.lower()
    assert mode_state.approve_target("s-bound") == ("semi_auto", "")   # never overwritten with plan
    assert [e for e in _clean if e[1] == "mode_changed"] == [
        ("plan-chat.json", "mode_changed", {"mode": "plan", "by": "ai"})]   # one entry, one event


def test_pe_person_wins_race():
    mode_state.seed_from_page("s1", "code")
    mode_state.set_mode("s1", "auto")                       # the person's live switch, mid-reply
    res = _enter("s1")
    assert mode_state.get_mode("s1") == "auto"
    assert "auto" in res.content and "not" in res.content.lower()
    # the next request (the page now sends auto) lets the AI enter again
    mode_state.seed_from_page("s1", "auto")
    _enter("s1")
    assert mode_state.get_mode("s1") == "plan"


def test_pe_event_failure_mode_kept(monkeypatch, bound):
    from server import chatsync

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(chatsync, "record_mutation", boom)
    res = _enter("s-bound")
    assert not res.is_error
    assert mode_state.get_mode("s-bound") == "plan"


# ---------------------------------------------------------------------------
# 3. exit_plan_mode -- the tool's own refusals
# ---------------------------------------------------------------------------

def test_pe_exit_not_in_plan():
    mode_state.set_mode("s1", "code")
    res = ExitPlanModeTool().execute({"plan": "do it"}, _ctx())
    assert "not on" in res.content.lower()
    assert not plan_exit.is_plan_card("exit_plan_mode", ToolResultBlock("t", res.content, False))
    assert mode_state.get_mode("s1") == "code"


@pytest.mark.parametrize("plan", ["", "   \n  ", None])
def test_pe_exit_empty_plan(plan):
    mode_state.set_mode("s1", "plan")
    params = {} if plan is None else {"plan": plan}
    verdict = ExitPlanModeTool().validate(params, _ctx())
    assert not verdict.result
    assert "write" in verdict.message.lower() and "plan" in verdict.message.lower()


def test_pe_exit_huge_plan(tmp_path):
    mode_state.set_mode("s1", "plan")
    huge = "\n".join("- step %d: %s" % (i, "x" * 80) for i in range(4000))   # ~350 KB
    events, _ = _run_exit("s1", huge, tmp_path, answer={"action": "accept"})
    card = [e for e in events if isinstance(e, ApprovalRequestEvent)][0]
    assert card.context["plan"] == huge                     # nothing cut from the card
    assert card.input == {"plan": huge}


# ---------------------------------------------------------------------------
# 4. The runner's plan pause
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class _FakeConfig:
    messages: tuple = ()


def _turn_complete(stop_reason):
    return TurnComplete(result=TurnResult(
        response_text="", thinking_text="", tool_calls=(), input_tokens=0, output_tokens=0,
        stop_reason=stop_reason, workload_kind=WorkloadKind.INTERACTIVE))


def _fake_loop(blocks):
    state = {"calls": 0}

    async def loop(config):
        state["calls"] += 1
        if state["calls"] == 1:
            for b in blocks:
                yield b
            yield _turn_complete("tool_use")
        else:
            yield _turn_complete("end_turn")
    return loop


def _session(sid, tmp_path, blocks, monkeypatch=None):
    registry = {"exit_plan_mode": ExitPlanModeTool(), "enter_plan_mode": EnterPlanModeTool()}
    engine = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path), yolo_mode=False))

    async def dispatcher(tu, ctx, *, approved_ids=None):
        return await dispatch_tool_use(tu, ctx, registry, engine, approved_ids=approved_ids)

    agent_runner.run_agent_loop = _fake_loop(blocks)
    return agent_runner.run_agent_session(_FakeConfig(), _ctx(sid, tmp_path), dispatcher,
                                          registry=registry)


def _run_exit(sid, plan, tmp_path, answer, second=None):
    """Run one exit_plan_mode call; answer its card; return (events, result block)."""
    original = agent_runner.run_agent_loop
    tu = ToolUseBlock(tool_use_id="tu-plan", name="exit_plan_mode", input={"plan": plan})

    async def go():
        agen = _session(sid, tmp_path, [tu])
        out = []
        while True:
            ev = await agen.__anext__()
            out.append(ev)
            if isinstance(ev, ApprovalRequestEvent):
                break
        first = approval_broker.resolve_decision(sid, answer) if answer else None
        late = approval_broker.resolve_decision(sid, second) if second else None
        if answer is None:
            turn_cancel_stop(sid)
        try:
            while True:
                out.append(await agen.__anext__())
        except StopAsyncIteration:
            pass
        return out, first, late

    try:
        out, first, late = asyncio.run(go())
    finally:
        agent_runner.run_agent_loop = original
    results = [e for e in out if isinstance(e, ToolResultBlock) and e.tool_use_id == "tu-plan"]
    assert len(results) == 1, out
    _run_exit.answers = (first, late)
    return out, results[0]


def turn_cancel_stop(sid):
    """Stop while the card waits: the Stop route's own cancel of the open card."""
    approval_broker.cancel_approval(sid, reason=turn_cancel.STOP_REASON)


def test_pe_approve_returns_to_saved_mode(_clean, bound, tmp_path):
    mode_state.seed_from_page("s-bound", "auto")
    _enter("s-bound")
    events, result = _run_exit("s-bound", "1. read\n2. edit", tmp_path, {"action": "accept"})
    card = [e for e in events if isinstance(e, ApprovalRequestEvent)][0]
    assert card.decision_card_kind == "plan"
    assert card.context["plan"] == "1. read\n2. edit"
    assert mode_state.get_mode("s-bound") == "auto"
    assert not result.is_error and "approved" in result.content.lower() and "auto" in result.content
    assert _clean[-1] == ("plan-chat.json", "mode_changed", {"mode": "auto", "by": "ai"})
    assert not plan_exit.card_open("s-bound")


def test_pe_reject_words_reach_ai(_clean, bound, tmp_path):
    words = "Split step 2 in two -- and keep the <old> API, \"exactly\".\nSecond line."
    mode_state.seed_from_page("s-bound", "code")
    _enter("s-bound")
    _, result = _run_exit("s-bound", "1. rewrite all", tmp_path,
                          {"action": "steer", "steer_text": words})
    assert words in result.content                         # verbatim
    assert mode_state.get_mode("s-bound") == "plan"         # Keep planning stays in plan mode
    assert mode_state.approve_target("s-bound") == ("code", "")   # the saved mode survives
    assert not result.is_error
    assert [e for e in _clean if e[2].get("mode") != "plan"] == []   # no leave event


def test_pe_first_answer_wins(tmp_path):
    mode_state.seed_from_page("s1", "code")
    _enter("s1")
    _, result = _run_exit("s1", "the plan", tmp_path,
                          {"action": "steer", "steer_text": "not yet"},
                          second={"action": "accept"})
    first, late = _run_exit.answers
    assert first is True and late is False                  # the other device sees it answered
    assert mode_state.get_mode("s1") == "plan"
    assert "not yet" in result.content


def test_pe_stop_keeps_plan(tmp_path):
    mode_state.seed_from_page("s1", "code")
    _enter("s1")
    _, result = _run_exit("s1", "the plan", tmp_path, answer=None)
    assert mode_state.get_mode("s1") == "plan"
    assert result.is_error and "plan mode is still on" in result.content.lower()
    assert not plan_exit.card_open("s1")
    assert "s1" not in approval_broker._pending


def test_pe_one_card_at_a_time():
    mode_state.set_mode("s1", "plan")
    plan_exit._open.add("s1")                               # a card is open for this chat
    res = ExitPlanModeTool().execute({"plan": "again"}, _ctx())
    assert "already" in res.content.lower() and "card" in res.content.lower()
    assert not plan_exit.is_plan_card("exit_plan_mode", ToolResultBlock("t", res.content, False))


def test_pe_dropped_stream_keeps_plan(tmp_path):
    mode_state.set_mode("s1", "plan")
    tu = ToolUseBlock(tool_use_id="tu-plan", name="exit_plan_mode", input={"plan": "p"})
    original = agent_runner.run_agent_loop

    async def go():
        agen = _session("s1", tmp_path, [tu])
        while not isinstance(await agen.__anext__(), ApprovalRequestEvent):
            pass
        await agen.aclose()                                 # the page went away

    try:
        asyncio.run(go())
    finally:
        agent_runner.run_agent_loop = original
    assert mode_state.get_mode("s1") == "plan"
    assert not plan_exit.card_open("s1") and "s1" not in approval_broker._pending


# ---------------------------------------------------------------------------
# 5. The saved mode
# ---------------------------------------------------------------------------

def test_pe_approve_without_saved_mode(tmp_path):
    mode_state.seed_from_page("s1", "semiauto")             # the page's last committed mode
    mode_state.seed_from_page("s1", "plan")                 # then the person picked Plan
    assert mode_state.approve_target("s1") == ("semi_auto", "")
    _run_exit("s1", "p", tmp_path, {"action": "accept"})
    assert mode_state.get_mode("s1") == "semi_auto"
    mode_state._reset_for_tests()
    mode_state.set_mode("s2", "plan")                       # nothing known before plan
    assert mode_state.approve_target("s2") == ("code", "")


def test_pe_never_restores_bypass(tmp_path):
    mode_state.seed_from_page("s1", "bypass")               # entered with the typed consent
    _enter("s1")
    mode_state.seed_from_page("s1", "plan")
    target, held = mode_state.approve_target("s1")
    assert (target, held) == ("code", "bypass")
    events, result = _run_exit("s1", "p", tmp_path, {"action": "accept"})
    card = [e for e in events if isinstance(e, ApprovalRequestEvent)][0]
    assert card.context["return_mode"] == "code" and card.context["held_mode"] == "bypass"
    assert mode_state.get_mode("s1") == "code"
    assert "bypass" in result.content.lower()


def test_pe_restart_falls_back_to_page(tmp_path):
    mode_state.seed_from_page("s1", "auto")
    _enter("s1")
    mode_state._reset_for_tests()                           # the server restarted
    # The page still shows (and sends) the plan mode it followed; nothing before it is known.
    assert mode_state.seed_from_page("s1", "plan") == "plan"
    assert mode_state.approve_target("s1") == ("code", "")   # never "plan", never the lost "auto"
    events, _ = _run_exit("s1", "p", tmp_path, {"action": "accept"})
    card = [e for e in events if isinstance(e, ApprovalRequestEvent)][0]
    assert card.context["return_mode"] == "code" and card.context["held_mode"] == ""
    assert mode_state.get_mode("s1") == "code"


def test_pe_card_names_return_mode(tmp_path):
    mode_state.seed_from_page("s1", "semiauto")
    _enter("s1")
    events, _ = _run_exit("s1", "p", tmp_path, {"action": "accept"})
    card = [e for e in events if isinstance(e, ApprovalRequestEvent)][0]
    assert card.context["return_mode"] == "semiauto"        # the page's own word for it
    assert card.context["held_mode"] == ""


def test_pe_person_switch_while_card_waits_is_kept(tmp_path):
    mode_state.seed_from_page("s1", "code")
    _enter("s1")
    tu = ToolUseBlock(tool_use_id="tu-plan", name="exit_plan_mode", input={"plan": "p"})
    original = agent_runner.run_agent_loop

    async def go():
        agen = _session("s1", tmp_path, [tu])
        while not isinstance(await agen.__anext__(), ApprovalRequestEvent):
            pass
        mode_state.set_mode("s1", "chat")                   # the person's own selector
        approval_broker.resolve_decision("s1", {"action": "accept"})
        return [e async for e in agen]

    try:
        out = asyncio.run(go())
    finally:
        agent_runner.run_agent_loop = original
    result = [e for e in out if isinstance(e, ToolResultBlock)][0]
    assert mode_state.get_mode("s1") == "chat"
    assert "chat" in result.content


# ---------------------------------------------------------------------------
# 6. The per-request re-seed
# ---------------------------------------------------------------------------

def test_pe_seed_absent():
    mode_state.seed_from_page("s1", "auto")
    _enter("s1")
    assert mode_state.seed_from_page("s1", None) == "code"   # as today: the safe default
    assert mode_state.get_mode("s1") == "code"


def test_pe_seed_unknown():
    assert mode_state.seed_from_page("s1", "warp-speed") == "code"
    assert mode_state.get_mode("s1") == "code"


def test_pe_seed_keeps_ai_plan():
    mode_state.seed_from_page("s1", "code")
    _enter("s1")
    assert mode_state.seed_preview("s1", "code") == "plan"
    assert mode_state.seed_from_page("s1", "code") == "plan"  # the page's unchanged mode
    assert mode_state.get_mode("s1") == "plan"
    assert mode_state.seed_from_page("s1", "plan") == "plan"  # the page followed the event
    assert mode_state.approve_target("s1") == ("code", "")


def test_pe_seed_person_change_wins():
    mode_state.seed_from_page("s1", "code")
    _enter("s1")
    assert mode_state.seed_preview("s1", "auto") == "auto"
    assert mode_state.seed_from_page("s1", "auto") == "auto"
    assert mode_state.get_mode("s1") == "auto"
    assert mode_state.approve_target("s1") == ("auto", "")   # nothing saved is left


def test_pe_seed_keeps_ai_exit_after_missed_event():
    mode_state.seed_from_page("s1", "code")
    _enter("s1")
    mode_state.seed_from_page("s1", "plan")                  # the page followed the enter
    mode_state.leave_plan("s1")                              # Approve
    assert mode_state.seed_from_page("s1", "plan") == "code"  # the page missed the leave event


def test_pe_request_seed_and_offer_agree(monkeypatch):
    # The tools a request is offered (the parser's preview) and the mode it runs in (the
    # seed) are the same answer, before and after the AI entered plan mode, counter or not.
    from server.routes import stream_request_parser as srp
    mark = {"page": "pg-1", "seq": 0}
    cases = [
        {"session_id": "s1", "interaction_mode": "code"},                       # before
        {"session_id": "s1", "interaction_mode": "code"},                       # after: plan kept
        {"session_id": "s1", "interaction_mode": "chat", "mode_change": mark},  # unmoved counter
        {"session_id": "s1", "interaction_mode": "auto",
         "mode_change": {"page": "pg-1", "seq": 1}},                            # the person's change
    ]
    want = ["code", "plan", "plan", "auto"]
    for i, data in enumerate(cases):
        offered = srp._seed_session_mode(data, preview=True)
        assert offered == srp._seed_session_mode(data) == want[i], (i, data)
        assert mode_state.get_mode("s1") == want[i]
        if i == 0:
            _enter("s1")


# ---------------------------------------------------------------------------
# 6b. fix-1 -- only the person ends plan mode; plan mode never widens
# ---------------------------------------------------------------------------

def test_pe_counter_not_word():
    # Two devices, each with its own person-change counter. A stale mode word from either
    # keeps the AI's plan mode; only a counter the person moved ends it.
    a, b = {"page": "dev-a", "seq": 0}, {"page": "dev-b", "seq": 0}
    mode_state.seed_from_page("s1", "code", a)
    mode_state.seed_from_page("s1", "code", b)
    _enter("s1")
    assert mode_state.seed_from_page("s1", "code", b) == "plan"     # B missed the event
    assert mode_state.seed_from_page("s1", "plan", a) == "plan"     # A followed it
    assert mode_state.seed_from_page("s1", "chat", b) == "plan"     # a new word, same counter
    assert mode_state.seed_preview("s1", "auto", {"page": "dev-b", "seq": 1}) == "auto"
    assert mode_state.seed_from_page("s1", "auto", {"page": "dev-b", "seq": 1}) == "auto"
    assert mode_state.get_mode("s1") == "auto"


def test_pe_counter_replayed_or_bad_is_not_a_change():
    mode_state.seed_from_page("s1", "code", {"page": "dev-a", "seq": 3})
    _enter("s1")
    # A replayed older request (a lower count) is not the person's change.
    assert mode_state.seed_from_page("s1", "code", {"page": "dev-a", "seq": 2}) == "plan"
    assert mode_state.seed_from_page("s1", "code", {"page": "dev-a", "seq": 3}) == "plan"
    # A torn counter is no counter: the request behaves as before this round (the word).
    for bad in ({"page": "", "seq": 9}, {"page": "x" * 200, "seq": 9}, {"page": "dev-a", "seq": -1},
                {"page": "dev-a", "seq": True}, {"page": "dev-a", "seq": "9"}, "dev-a:9", 7):
        assert mode_state.seed_from_page("s1", "code", bad) == "plan", bad   # unchanged word
    assert mode_state.seed_from_page("s1", "auto", {"page": "dev-a", "seq": "9"}) == "auto"


def test_pe_counter_new_device_that_never_picked():
    # A page that has never committed a mode (count 0) is never "the person's change".
    mode_state.seed_from_page("s1", "code", {"page": "dev-a", "seq": 0})
    _enter("s1")
    assert mode_state.seed_from_page("s1", "code", {"page": "dev-new", "seq": 0}) == "plan"
    # ...but a new page whose person did pick before its first send is.
    assert mode_state.seed_from_page("s1", "auto", {"page": "dev-new2", "seq": 1}) == "auto"


def test_pe_counter_memory_is_bounded():
    for n in range(mode_state._MAX_PAGES + 50):
        mode_state.seed_from_page("s1", "code", {"page": "p%d" % n, "seq": 1})
    assert len(mode_state._page_marks) == mode_state._MAX_PAGES


@pytest.mark.parametrize("mode", ["strict_chat", "web_chat", "chat", "heartbeat"])
def test_pe_enter_never_widens(_clean, bound, mode):
    mode_state.seed_from_page("s-bound", mode)
    res = _enter("s-bound")
    assert mode_state.get_mode("s-bound") == mode            # nothing widened
    assert plan_mode_state.snapshot("s-bound") is None
    assert _clean == []                                      # no mode_changed event
    text = res.content
    assert mode in text and "not turned on" in text and "the person" in text, text
    assert not res.is_error


@pytest.mark.parametrize("mode", ["code", "semiauto", "auto", "bypass"])
def test_pe_enter_allowed_where_plan_is_narrower(mode):
    mode_state.seed_from_page("s1", mode)
    _enter("s1")
    assert mode_state.get_mode("s1") == "plan"


def test_pe_exit_refused_in_heartbeat():
    # heartbeat runs with nobody watching: a card there would wait forever.
    mode_state.seed_from_page("s1", "code", {"page": "dev-a", "seq": 0})
    _enter("s1")
    mode_state.seed_from_page("s1", "heartbeat", {"page": "dev-a", "seq": 0})   # plan kept
    assert mode_state.get_mode("s1") == "plan"
    res = ExitPlanModeTool().execute({"plan": "1. do it"}, _ctx())
    assert not plan_exit.is_plan_card("exit_plan_mode", ToolResultBlock("t", res.content, False))
    assert "heartbeat" in res.content and "nobody" in res.content.lower(), res.content
    mode_state._reset_for_tests()
    mode_state.set_mode("s1", "heartbeat")
    res = ExitPlanModeTool().execute({"plan": "1. do it"}, _ctx())
    assert "heartbeat" in res.content and "nobody" in res.content.lower(), res.content


def test_pe_reenter_fresh_record():
    mode_state.seed_from_page("s1", "code")
    _enter("s1", reason="first look")
    mode_state.set_mode("s1", "code")                        # the person left with the selector
    mode_state.seed_from_page("s1", "code")                  # the next request
    _enter("s1", reason="second look")
    snap = plan_mode_state.snapshot("s1")
    assert snap is not None and snap.reason == "second look"


@pytest.mark.parametrize("answer,outcome", [
    ({"action": "accept"}, "accepted"),
    ({"action": "steer", "steer_text": "smaller"}, "steered"),
    ({"action": "deny"}, "denied"),
    (None, "interrupted"),
])
def test_pe_card_answer_audited(monkeypatch, tmp_path, answer, outcome):
    seen = []
    monkeypatch.setattr(plan_exit, "record_card_decision",
                        lambda sid, tool, entry, out: seen.append((sid, tool, out)))
    mode_state.seed_from_page("s1", "code")
    _enter("s1")
    _run_exit("s1", "the plan", tmp_path, answer)
    assert seen == [("s1", "exit_plan_mode", outcome)]


def test_pe_open_reads_server_mode_route(_clean, bound):
    from server.routes import session_mode, stream_request_parser as srp
    sid = srp._resolve_session_id({"chat": "open-me.json", "agent_id": "a1"})
    status, body = session_mode.mode_body({"chat": ["open-me.json"], "agent_id": ["a1"]})
    assert (status, body) == (200, {"ok": True, "mode": "", "by": ""})      # nothing known yet
    mode_state.seed_from_page(sid, "semiauto")
    assert session_mode.mode_body({"chat": ["open-me.json"], "agent_id": ["a1"]})[1] == \
        {"ok": True, "mode": "semiauto", "by": "page"}
    _enter(sid)
    assert session_mode.mode_body({"chat": ["open-me.json"], "agent_id": ["a1"]})[1] == \
        {"ok": True, "mode": "plan", "by": "ai"}
    mode_state.set_mode(sid, "code")
    assert session_mode.mode_body({"chat": ["open-me.json"], "agent_id": ["a1"]})[1]["by"] == "person"
    for bad in ({}, {"chat": [""]}, {"chat": ["  "]}, {"chat": ["x" * 600]}):
        status, body = session_mode.mode_body(bad)
        assert status == 400 and body["ok"] is False and body["error"], bad


def test_pe_open_reads_server_mode_is_routed():
    from server import routes
    from server.routes import session_mode
    path = "/api/engine-rebuild/session-mode"
    first = next(m for prefix, m in routes._GET_DISPATCH if path.startswith(prefix))
    assert first is session_mode


# ---------------------------------------------------------------------------
# 7. The words the AI reads
# ---------------------------------------------------------------------------

def test_pe_prompt_line_and_descriptions():
    from server.engine_rebuild import prompt_presets_text as pt
    line = pt._PLAN_MODE[0]
    assert "approv" in line.lower()
    propose = [l for l in pt._ACTION_LINES if len(l) == 3 and l[2] == "exit_plan_mode"]
    assert propose and "card" in propose[0][0]
    enter = [l for l in pt._ACTION_LINES if len(l) == 3 and l[2] == "enter_plan_mode"]
    assert enter
    exit_desc = ExitPlanModeTool().description()
    assert "approve" in exit_desc.lower() and "card" in exit_desc.lower()
    assert "cannot be exited" not in exit_desc
    assert "(never Bypass; the default instead)" in exit_desc
    assert "heartbeat" in exit_desc and "refused" in exit_desc
    enter_desc = EnterPlanModeTool().description()
    assert "exit_plan_mode" in enter_desc and "plans/" in enter_desc
    assert "allows less than plan mode" in enter_desc and "refused" in enter_desc.lower()


# ===========================================================================
# Browser half: the real page at 1280x800 and 390x844 (tools/cdp/driver.py).
# The card is drawn the way a running reply draws it (RebuildApprovalCard, into
# #chat-history); answers go to a fetch stub, so nothing reaches the server's
# broker. The `mode_changed` event is fed through ChatSync.applyEvent, the same
# door the server's event feed uses on every device.
# ===========================================================================

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

DESKTOP = (1280, 800)
PHONE = (390, 844)
SHOTS = os.environ.get("PLANEXIT_SHOTS", "C:/tmp/toolsfirst-s5-shots")
_browser_only = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")

SAMPLE_PLAN = """## Add a dark-mode toggle to Settings

1. Read `js/components/settings.js` and the theme tokens.
2. Add a **Theme** row with Light / Dark / System.
3. Save the choice per device; default to System.

- Files: `settings.js`, `theme.css`
- Risk: low -- nothing else reads the theme yet.

Done when the toggle survives a reload on desktop and phone.
"""

# The fetch spy: records every call; answers the mode and approve routes itself
# (reply or a dropped connection), and passes everything else to the real fetch.
_SPY = r"""
(function () {
  if (!window.__peRealFetch) window.__peRealFetch = window.fetch;
  window.__pe = { calls: [], fail: false, reply: { resolved: true },
                  modes: {}, modeFail: false, sends: [], sse: '' };
  window.fetch = function (url, opts) {
    var u = String((url && url.url) || url);
    window.__pe.calls.push({ url: u, body: (opts && opts.body) || null });
    if (/\/api\/engine-rebuild\/session-mode/.test(u)) {
      if (window.__pe.modeFail) return Promise.reject(new TypeError('Failed to fetch'));
      var chat = decodeURIComponent((u.match(/[?&]chat=([^&]*)/) || [])[1] || '');
      var m = window.__pe.modes[chat] || { mode: '', by: '' };
      return Promise.resolve(new Response(JSON.stringify({ ok: true, mode: m.mode, by: m.by }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    if (/\/api\/engine-rebuild\/chat(\?|$)/.test(u)) {
      window.__pe.sends.push(JSON.parse(opts.body));
      return Promise.resolve(new Response(window.__pe.sse,
        { status: 200, headers: { 'Content-Type': 'text/event-stream' } }));
    }
    if (/\/api\/engine-rebuild\/(approve|set-mode)|\/api\/ide\/state/.test(u)) {
      if (window.__pe.fail) return Promise.reject(new TypeError('Failed to fetch'));
      var body = /set-mode/.test(u) ? { mode: JSON.parse(opts.body).interaction_mode } : window.__pe.reply;
      return Promise.resolve(new Response(JSON.stringify(body),
        { status: 200, headers: { 'Content-Type': 'application/json' } }));
    }
    return window.__peRealFetch.apply(this, arguments);
  };
  window.__peWarn = [];
  if (!window.__peRealWarn) window.__peRealWarn = console.warn;
  console.warn = function () {
    window.__peWarn.push(Array.prototype.join.call(arguments, ' '));
    return window.__peRealWarn.apply(console, arguments);
  };
  document.querySelectorAll('.pe-test-host').forEach(function (n) { n.remove(); });
  return true;
})()
"""


@pytest.fixture(scope="module")
def page_server():
    if find_chrome() is None:
        pytest.skip("no Chromium-family browser on this machine")
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    instance = harness.Server(project)
    try:
        instance.start()
        yield instance
    finally:
        instance.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)


@pytest.fixture(scope="module")
def page_browser(page_server):
    with Chrome() as chrome:
        chrome.__dict__["_pe_size"] = None
        yield chrome


def _page(browser, server, size):
    """The IDE at *size*, loaded once per size, with a fresh spy and no test cards."""
    if browser.__dict__.get("_pe_size") != size:
        harness.load_at(browser, server.url, size, mobile=size[0] <= 600)
        browser.wait_for("window.RebuildApprovalCard && window.PlanApprovalCard"
                         " && window.ChatSync && typeof window.followServerMode === 'function'"
                         " && document.getElementById('chat-history')", timeout=60)
        if size[0] <= 600:
            browser.wait_for("window.PhoneShell && window.PhoneShell.isPhone()"
                             " && window.PinnedApproval", timeout=45)
        browser.__dict__["_pe_size"] = size
    browser.send("Emulation.setEmulatedMedia",
                 {"features": [{"name": "prefers-color-scheme", "value": "dark"}]})
    browser.eval(_SPY)
    browser.eval("window.__pe.sse = %s; true" % json.dumps(_stream_end()))
    # The person's pick back to Ask First, and no followed mode on the open chat (an event
    # naming the person's own pick is not followed).
    browser.eval("localStorage.setItem('hyperrelay_interaction_mode', 'code'); window.interactionMode = 'code';"
                 "window.followServerMode('code', window.currentChat || 'default.json');"
                 "window.__pe.calls = []; true")
    return browser


def _stream_end():
    from server.engine_rebuild.sse_format import format_sse_stream_end
    return format_sse_stream_end()


def _fresh_chat(tag):
    return "pe-%s-%s.json" % (tag, os.urandom(4).hex())


def _settle_js(browser, ms=150):
    browser.eval("new Promise(function(r){setTimeout(function(){r(true);}, %d);})" % ms)


def _switch(browser, chat):
    """Open *chat* the way the chat list does, and wait for its mode read to answer."""
    reads = "window.__pe.calls.filter(function(c){return c.url.indexOf('session-mode') !== -1" \
            " && c.url.indexOf(%s) !== -1;}).length" % json.dumps("chat=" + chat)
    before = browser.eval(reads)
    browser.eval("window.switchChat(%s); true" % json.dumps(chat))
    browser.wait_for("window.currentChat === %s" % json.dumps(chat), timeout=30)
    browser.wait_for("%s > %d" % (reads, before), timeout=30)
    _settle_js(browser)


def _send(browser, words="hello"):
    """Send from the composer's own send path; returns the request body the stream got."""
    n = browser.eval("window.__pe.sends.length")
    browser.eval("window.engineMode = 'rebuild'; window.sendMessageStreaming(%s); true" % json.dumps(words))
    browser.wait_for("window.__pe.sends.length > %d" % n, timeout=30)
    _settle_js(browser, 300)
    return browser.eval("window.__pe.sends[window.__pe.sends.length - 1]")


def _card(browser, plan=SAMPLE_PLAN, return_mode="code", held_mode=None, tool_use_id="tu-1"):
    ev = {
        "type": "approval_request", "session_id": "pe-session", "tool_use_id": tool_use_id,
        "tool_name": "exit_plan_mode", "decision_card_kind": "plan",
        "decision_reason": "The AI's plan is ready for you to review.",
        "context": {"kind": "plan", "plan": plan, "return_mode": return_mode, "held_mode": held_mode},
    }
    return browser.eval(
        "(function(){var host=document.createElement('div');host.className='pe-test-host';"
        "document.getElementById('chat-history').appendChild(host);"
        "var card=window.RebuildApprovalCard.renderApprovalCard(%s, host);"
        "var c=host.querySelector('.pac-card');if(c)c.scrollIntoView({block:'start'});"
        "return c ? c.id : null;})()" % json.dumps(ev))


def _event(browser, mode, chat=None, seq=None):
    """Feed one mode_changed event; returns the seq used."""
    return browser.eval(
        "(function(){var c=%s||window.currentChat||'default.json';"
        "var v=window.ChatSync.forChat(c);var seq=%s||(v.lastSeq+1);"
        "window.ChatSync.applyEvent({chat_id:c,seq:seq,type:'mode_changed',"
        "payload:{mode:%s,by:'ai'}});return seq;})()"
        % (json.dumps(chat), json.dumps(seq), json.dumps(mode)))


def _selector(browser):
    return browser.eval("({mode: window.interactionMode,"
                        " label: (document.getElementById('mode-current')||{}).textContent || ''})")


def _posts(browser):
    return [c for c in browser.eval("window.__pe.calls")
            if "/api/ide/state" in c["url"] or "/set-mode" in c["url"] or "/approve" in c["url"]]


def _click(browser, selector):
    browser.eval("document.querySelector(%s).click(); true" % json.dumps(selector))


def _shot(browser, name):
    os.makedirs(SHOTS, exist_ok=True)
    path = os.path.join(SHOTS, name)
    browser.screenshot(path)
    return path


@_browser_only
@pytest.mark.parametrize("size", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_pe_selector_follows_event(page_server, page_browser, size):
    b = _page(page_browser, page_server, size)
    _event(b, "plan")
    assert _selector(b) == {"mode": "plan", "label": "Planning"}
    # fix-1: the followed mode belongs to this chat; the person's saved pick is untouched.
    assert b.eval("localStorage.getItem('hyperrelay_interaction_mode')") == "code"
    _event(b, "semi_auto")            # the server's word for the page's semiauto
    assert _selector(b)["mode"] == "semiauto"
    _event(b, "code")
    assert _selector(b) == {"mode": "code", "label": "Ask First"}


@_browser_only
def test_pe_event_other_chat_ignored(page_server, page_browser):
    b = _page(page_browser, page_server, DESKTOP)
    _event(b, "plan", chat="some-other-chat.json")
    assert _selector(b)["mode"] == "code"


@_browser_only
def test_pe_event_bad_mode_ignored(page_server, page_browser):
    b = _page(page_browser, page_server, DESKTOP)
    _event(b, "warp-speed")
    assert _selector(b)["mode"] == "code"
    _event(b, "bypass")               # only the person's typed consent turns it on
    assert _selector(b)["mode"] == "code"
    warns = [w for w in b.eval("window.__peWarn") if "mode_changed ignored" in w]
    assert len(warns) == 2, warns     # one console line per ignored event


@_browser_only
def test_pe_event_no_repost(page_server, page_browser):
    b = _page(page_browser, page_server, DESKTOP)
    seq = _event(b, "plan")
    _event(b, "plan", seq=seq)        # the same event again (a catch-up replay)
    assert _selector(b)["mode"] == "plan"
    assert _posts(b) == [], "following the server must post the mode nowhere"


@_browser_only
def test_pe_pick_after_follow_tells_server(page_server, page_browser):
    # The person picks a mode while the selector shows the AI's plan mode: the pick
    # reaches the server at once, so the next send is never read as the page's old mode.
    b = _page(page_browser, page_server, DESKTOP)
    _event(b, "plan")
    seq = b.eval("window.modeChangeMark().seq")
    assert b.eval("window.setInteractionMode('code', {skipConfirmations: true, suppressToast: true})"
                  ".then(function(r){return r;})") is True
    sets = [json.loads(c["body"]) for c in _posts(b) if "/set-mode" in c["url"]]
    assert sets and sets[0]["interaction_mode"] == "code"
    assert b.eval("window.modeChangeMark().seq") == seq + 1, "the person's own pick moves the counter"
    assert _selector(b)["mode"] == "code"
    b.eval("window.__pe.calls = []; true")
    b.eval("window.setInteractionMode('chat', {skipConfirmations: true, suppressToast: true})")
    assert not [c for c in _posts(b) if "/set-mode" in c["url"]], "an idle pick stays local as before"
    b.eval("window.setInteractionMode('code', {skipConfirmations: true, suppressToast: true})")


# ---------------------------------------------------------------------------
# fix-1, the page: the followed mode belongs to one chat; only the person ends plan mode
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def second_browser(page_server):
    """A second device: its own browser profile (its own saved pick and counter)."""
    with Chrome() as chrome:
        chrome.__dict__["_pe_size"] = None
        yield chrome


def _remote_state(browser, delta):
    """Another window's state, delivered the way the server's state feed delivers it."""
    browser.eval("document.dispatchEvent(new CustomEvent('hyperrelay:bridge_state_delta',"
                 " {detail: {delta: %s}})); true" % json.dumps(delta))
    _settle_js(browser, 300)


@_browser_only
def test_pe_follow_not_saved(page_server, page_browser):
    b = _page(page_browser, page_server, DESKTOP)
    before = b.eval("localStorage.getItem('hyperrelay_last_non_heartbeat_interaction_mode')")
    _event(b, "plan")
    assert _selector(b)["mode"] == "plan"
    assert b.eval("localStorage.getItem('hyperrelay_interaction_mode')") == "code"
    assert b.eval("localStorage.getItem('hyperrelay_last_non_heartbeat_interaction_mode')") == before
    # A reload never brings a followed mode back: the page asks the server on open, and
    # the server (nothing set this chat's mode) says so.
    harness.load_at(b, page_server.url, DESKTOP, mobile=False)
    b.wait_for("typeof window.followServerMode === 'function' && window.ModeCatalogue"
               " && document.getElementById('mode-current')", timeout=60)
    _settle_js(b, 500)
    assert _selector(b) == {"mode": "code", "label": "Ask First"}
    b.__dict__["_pe_size"] = None                     # the next test loads afresh


@_browser_only
def test_pe_follow_is_per_chat(page_server, page_browser):
    b = _page(page_browser, page_server, DESKTOP)
    home = b.eval("window.currentChat || 'default.json'")
    chat_a, chat_b = _fresh_chat("a"), _fresh_chat("b")
    mark = b.eval("window.modeChangeMark()")
    try:
        _switch(b, chat_a)
        _event(b, "plan")                              # the AI entered plan mode in chat A
        assert _selector(b) == {"mode": "plan", "label": "Planning"}
        sent_a = _send(b, "plan this")
        assert sent_a["chat"] == chat_a and sent_a["interaction_mode"] == "plan"
        assert sent_a["mode_change"] == mark, "following the AI is not the person's change"
        _switch(b, chat_b)                             # chat B never entered plan mode
        assert _selector(b) == {"mode": "code", "label": "Ask First"}
        sent_b = _send(b, "just do it")
        assert sent_b["chat"] == chat_b and sent_b["interaction_mode"] == "code"
        assert sent_b["mode_change"] == mark
        b.eval("window.__pe.modes[%s] = {mode: 'plan', by: 'ai'}; true" % json.dumps(chat_a))
        _switch(b, chat_a)                             # back to A: still planning there
        assert _selector(b)["mode"] == "plan"
        assert not [c for c in _posts(b) if "/set-mode" in c["url"]]
    finally:
        _switch(b, home)
    assert _selector(b)["mode"] == "code"


@_browser_only
def test_pe_open_reads_server_mode(page_server, page_browser):
    b = _page(page_browser, page_server, DESKTOP)
    home = b.eval("window.currentChat || 'default.json'")
    x, y = _fresh_chat("x"), _fresh_chat("y")
    reads_y = ("window.__pe.calls.filter(function(c){return c.url.indexOf('session-mode') !== -1"
               " && c.url.indexOf(%s) !== -1;}).length" % json.dumps("chat=" + y))
    try:
        # A device that missed the event: the chat's server mode, set by the AI, is shown.
        b.eval("window.__pe.modes[%s] = {mode: 'plan', by: 'ai'}; true" % json.dumps(x))
        _switch(b, x)
        assert _selector(b) == {"mode": "plan", "label": "Planning"}
        # (the chat switch's own window-state post names the chat and the saved pick only)
        assert not [c for c in _posts(b) if "/set-mode" in c["url"] or '"plan"' in (c["body"] or "")], \
            "a mode read from the server is posted nowhere"
        # A mode the person or a page set is not followed: the selector keeps the person's pick.
        b.eval("window.__pe.modes[%s] = {mode: 'auto', by: 'person'}; true" % json.dumps(y))
        _switch(b, y)
        assert _selector(b)["mode"] == "code"
        # A failed read keeps the shown mode...
        b.eval("window.__pe.modeFail = true; window.__pe.modes[%s] = {mode: 'plan', by: 'ai'}; true"
               % json.dumps(y))
        _switch(b, x)
        assert _selector(b)["mode"] == "plan"          # x's own followed mode, kept
        _switch(b, y)
        assert _selector(b)["mode"] == "code"          # y: the person's pick, kept
        tries = b.eval(reads_y)
        # ...and the next open reads again.
        b.eval("window.__pe.modeFail = false; true")
        _switch(b, x)
        _switch(b, y)
        assert b.eval(reads_y) == tries + 1
        assert _selector(b)["mode"] == "plan"
        # An answer naming a mode the selector does not follow is ignored, one console line.
        b.eval("window.__pe.modes[%s] = {mode: 'bypass', by: 'ai'}; window.__peWarn = []; true"
               % json.dumps(x))
        _switch(b, x)
        assert _selector(b)["mode"] == "plan"
        assert [w for w in b.eval("window.__peWarn") if "ignored" in w]
    finally:
        b.eval("window.__pe.modeFail = false; true")
        _switch(b, home)
    # The real route answers on the real server (nothing has set this chat's mode).
    real = b.eval("window.__peRealFetch('/api/engine-rebuild/session-mode?chat=default.json')"
                  ".then(function(r){return r.json();})")
    assert real == {"ok": True, "mode": "", "by": ""}


@_browser_only
def test_pe_remote_never_ends_plan(page_server, page_browser, second_browser):
    b = _page(page_browser, page_server, DESKTOP)
    other = _page(second_browser, page_server, DESKTOP)
    _event(b, "plan")                                  # this device follows the AI's plan mode
    # The person on the other device picks Chat; its window state goes out as every pick's does.
    other.eval("window.setInteractionMode('chat', {skipConfirmations: true, suppressToast: true}); true")
    other.wait_for("window.__pe.calls.some(function(c){return c.url.indexOf('/api/ide/state') !== -1;})")
    state = json.loads([c for c in _posts(other) if "/api/ide/state" in c["url"]][-1]["body"])
    assert state["mode"] == "chat"
    seq = b.eval("window.modeChangeMark().seq")
    _remote_state(b, state)
    b.wait_for("localStorage.getItem('hyperrelay_interaction_mode') === 'chat'")   # mirrored as before
    assert not [c for c in _posts(b) if "/set-mode" in c["url"]], "another window never ends plan mode"
    assert _selector(b)["mode"] == "plan"
    assert b.eval("window.modeChangeMark().seq") == seq, "another window's pick is not this page's"
    # ...nor mid-reply.
    b.eval("import('/js/core/state.js').then(function(m){m.state.isStreaming = true; return true;})")
    try:
        _remote_state(b, {"mode": "code"})
        b.wait_for("localStorage.getItem('hyperrelay_interaction_mode') === 'code'")
        assert not [c for c in _posts(b) if "/set-mode" in c["url"]]
        assert _selector(b)["mode"] == "plan"
    finally:
        b.eval("import('/js/core/state.js').then(function(m){m.state.isStreaming = false; return true;})")
    other.eval("window.setInteractionMode('code', {skipConfirmations: true, suppressToast: true}); true")


@_browser_only
def test_pe_remote_bad_mode_ignored(page_server, page_browser):
    b = _page(page_browser, page_server, DESKTOP)
    for bad in ("warp-speed", "bypass", "", 7):
        _remote_state(b, {"mode": bad})
    assert b.eval("localStorage.getItem('hyperrelay_interaction_mode')") == "code"
    assert _selector(b)["mode"] == "code"
    assert not _posts(b)


@_browser_only
def test_pe_counter_not_word_two_pages(page_server, page_browser, second_browser):
    # Two real pages give their own counters; the server keeps the AI's plan mode for the
    # device that missed the event and ends it only on that device's person's own pick.
    b = _page(page_browser, page_server, DESKTOP)
    other = _page(second_browser, page_server, DESKTOP)
    ma, mb = b.eval("window.modeChangeMark()"), other.eval("window.modeChangeMark()")
    assert ma["page"] != mb["page"]
    mode_state.seed_from_page("two", "code", ma)
    mode_state.seed_from_page("two", "code", mb)
    _enter("two")
    _event(b, "plan")                                  # device A follows; its counter stays
    assert b.eval("window.modeChangeMark()") == ma
    stale = other.eval("window.interactionMode")       # device B missed the event
    assert stale == "code"
    assert mode_state.seed_from_page("two", stale, other.eval("window.modeChangeMark()")) == "plan"
    assert mode_state.seed_from_page("two", b.eval("window.interactionMode"), ma) == "plan"
    other.eval("window.setInteractionMode('semiauto', {skipConfirmations: true, suppressToast: true}); true")
    other.wait_for("window.interactionMode === 'semiauto'")
    mb2 = other.eval("window.modeChangeMark()")
    assert mb2["seq"] == mb["seq"] + 1
    assert mode_state.seed_from_page("two", "semiauto", mb2) == "semi_auto"
    other.eval("window.setInteractionMode('code', {skipConfirmations: true, suppressToast: true}); true")


@_browser_only
def test_pe_card_no_raw_html(page_server, page_browser):
    b = _page(page_browser, page_server, DESKTOP)
    hostile = ("## Plan\n\n<script>window.__pwn=1</script>\n\n"
               "<img src=x onerror=\"window.__pwn=2\">\n\n"
               "<iframe src=\"javascript:window.__pwn=3\"></iframe>\n\n"
               "<shell>rm -rf /</shell>\n\n<file path=\"a.py\">x</file>\n\n"
               "&lt;patch&gt;evil&lt;/patch&gt;\n\n"
               "[click](javascript:window.__pwn=4) and <a href=\"javascript:window.__pwn=5\">here</a>\n\n"
               "[data](data:text/html;base64,PHNjcmlwdD53aW5kb3cuX19wd249Njwvc2NyaXB0Pg==)\n\n"
               "![pic](https://example.invalid/x.png \"img\")\n\n"
               "Use `<b onclick=\"window.__pwn=7\">bold</b>` in a code span.\n\n"
               "- step one\n- step **two**\n")
    cid = _card(b, plan=hostile)
    # the card adds its stylesheet on its first render; read styles only once it has loaded
    # (the list-marker check raced it -- red once at the persona-b2 merge, green on re-run)
    b.wait_for("(function(){var l=document.getElementById('plan-approval-card-css');"
               "return !!(l && l.sheet);})()", timeout=30)
    got = b.eval(
        "(function(){var c=document.getElementById(%s);var p=c.querySelector('.pac-plan');"
        "var bad=p.querySelectorAll('script,img,iframe,object,embed,svg,style,link,form,input,button,"
        "[onerror],[onclick],[onload],[style]');"
        "var hrefs=Array.from(p.querySelectorAll('a')).map(function(a){return a.getAttribute('href')||'';});"
        "return {bad: bad.length, buttons: c.querySelectorAll('button').length,"
        " widgets: p.querySelectorAll('.shell-block,.file-block,[data-shell],[data-run]').length,"
        " hrefs: hrefs, pwn: window.__pwn || null, text: p.textContent,"
        " imgs: c.querySelectorAll('img').length,"
        " codeText: Array.from(p.querySelectorAll('code')).map(function(x){return x.textContent;}),"
        " codeKids: Array.from(p.querySelectorAll('code')).reduce(function(n,x){return n + x.children.length;}, 0),"
        " marker: p.querySelector('ul') ? getComputedStyle(p.querySelector('ul')).listStyleType : '',"
        " li: p.querySelectorAll('li').length, strong: p.querySelectorAll('strong').length,"
        " h2: p.querySelectorAll('h1,h2,h3').length};})()" % json.dumps(cid))
    assert got["bad"] == 0 and got["widgets"] == 0 and got["pwn"] is None
    assert got["buttons"] == 2, "only Approve and Keep planning"
    assert all(not h.lower().startswith("javascript") for h in got["hrefs"]), got["hrefs"]
    assert all(not h.lower().startswith("data:") for h in got["hrefs"]), got["hrefs"]   # a data: link
    assert got["imgs"] == 0, "a markdown image is not drawn (it would fetch a page the AI chose)"
    assert '<b onclick="window.__pwn=7">bold</b>' in got["codeText"] and got["codeKids"] == 0, got
    assert "rm -rf /" in got["text"], "a disarmed tag stays readable as text"
    assert got["li"] == 2 and got["strong"] >= 1 and got["h2"] >= 1, \
        b.eval("document.querySelector('#%s .pac-plan').innerHTML" % cid)
    assert got["marker"] == "disc", "a list shows its bullets"


@_browser_only
@pytest.mark.parametrize("size", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_pe_card_huge_plan_scrolls(page_server, page_browser, size):
    # A huge plan scrolls inside the card; nothing is cut and the answer stays in reach.
    b = _page(page_browser, page_server, size)
    plan = "\n".join("%d. step %d of the long plan" % (i, i) for i in range(1, 401))
    cid = _card(b, plan=plan)
    got = b.eval("(function(){var c=document.getElementById(%s);var s=c.querySelector('.pac-plan-scroll');"
                 "return {scrolls: s.scrollHeight > s.clientHeight + 50, boxH: s.clientHeight,"
                 " last: s.textContent.indexOf('step 400 of') !== -1, items: s.querySelectorAll('li').length,"
                 " vh: window.innerHeight};})()" % json.dumps(cid))
    assert got["scrolls"] and got["last"] and got["items"] == 400, got
    assert got["boxH"] <= 0.55 * got["vh"], got


@_browser_only
def test_pe_card_page_names_return_mode(page_server, page_browser):
    b = _page(page_browser, page_server, DESKTOP)
    cid = _card(b, return_mode="code", held_mode="bypass")
    got = b.eval("(function(){var c=document.getElementById(%s);return {"
                 "yes: c.querySelector('.rac-btn-yes').textContent,"
                 "head: c.querySelector('.pac-return').textContent,"
                 "note: c.querySelector('.pac-note').textContent};})()" % json.dumps(cid))
    assert got["yes"] == "Approve, back to Ask First"
    assert got["head"] == "Then Ask First"
    assert "returns this chat to Ask First mode" in got["note"]
    assert "Bypass" in got["note"] and "typed consent" in got["note"]


@_browser_only
def test_pe_card_approve_walk(page_server, page_browser):
    b = _page(page_browser, page_server, DESKTOP)
    cid = _card(b)
    _click(b, "#%s .rac-btn-yes" % cid)
    b.wait_for("document.getElementById(%s).getAttribute('data-pac-state') === 'answered'" % json.dumps(cid))
    body = json.loads([c for c in _posts(b) if "/approve" in c["url"]][0]["body"])
    assert body == {"session_id": "pe-session", "action": "accept"}
    status = b.eval("document.querySelector('#%s .pac-status').textContent" % cid)
    assert "Approved. Back to Ask First mode." in status
    assert b.eval("document.querySelectorAll('#%s button').length" % cid) == 0


@_browser_only
def test_pe_card_keep_planning_walk(page_server, page_browser):
    b = _page(page_browser, page_server, DESKTOP)
    cid = _card(b)
    _click(b, "#%s .rac-btn-other" % cid)
    got = b.eval("(function(){var c=document.getElementById(%s);return {"
                 "open: !c.querySelector('.pac-words').hidden,"
                 "focused: document.activeElement === c.querySelector('textarea'),"
                 "label: c.querySelector('.rac-btn-other').textContent,"
                 "expanded: c.querySelector('.rac-btn-other').getAttribute('aria-expanded')};})()"
                 % json.dumps(cid))
    assert got == {"open": True, "focused": True, "label": "Send", "expanded": "true"}
    _click(b, "#%s .rac-btn-other" % cid)            # Send with nothing typed
    assert b.eval("document.querySelector('#%s textarea').getAttribute('aria-invalid')" % cid) == "true"
    assert not _posts(b), "an empty reply is not sent"
    # Esc closes the box and keeps what was typed; Keep planning opens it again.
    b.eval("(function(){var t=document.querySelector('#%s textarea');t.value='draft';"
           "t.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));return true;})()" % cid)
    assert b.eval("(function(){var c=document.getElementById(%s);return [c.querySelector('.pac-words').hidden,"
                  "c.querySelector('.rac-btn-other').textContent, c.querySelector('textarea').value];})()"
                  % json.dumps(cid)) == [True, "Keep planning", "draft"]
    _click(b, "#%s .rac-btn-other" % cid)
    words ="  Use the existing\ntoken file -- don't add <b>new</b> ones \u00e9  "
    b.eval("(function(){var t=document.querySelector('#%s textarea');t.value=%s;"
           "t.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',ctrlKey:true,bubbles:true}));"
           "return true;})()" % (cid, json.dumps(words)))
    b.wait_for("document.getElementById(%s).getAttribute('data-pac-state') === 'answered'" % json.dumps(cid))
    body = json.loads([c for c in _posts(b) if "/approve" in c["url"]][0]["body"])
    assert body == {"session_id": "pe-session", "action": "steer", "steer_text": words}
    assert "Still planning" in b.eval("document.querySelector('#%s .pac-status').textContent" % cid)


@_browser_only
def test_pe_card_failed_send_keeps_words(page_server, page_browser):
    b = _page(page_browser, page_server, DESKTOP)
    cid = _card(b)
    b.eval("window.__pe.fail = true; true")
    _click(b, "#%s .rac-btn-other" % cid)
    b.eval("document.querySelector('#%s textarea').value = 'smaller steps please'; true" % cid)
    _click(b, "#%s .rac-btn-other" % cid)
    b.wait_for("!document.querySelector('#%s .pac-error').hidden" % cid)
    got = b.eval("(function(){var c=document.getElementById(%s);return {"
                 "words: c.querySelector('textarea').value,"
                 "disabled: Array.from(c.querySelectorAll('.rac-actions button')).some(function(x){return x.disabled;}),"
                 "state: c.getAttribute('data-pac-state')};})()" % json.dumps(cid))
    assert got == {"words": "smaller steps please", "disabled": False, "state": None}
    b.eval("window.__pe.fail = false; true")
    _click(b, "#%s .rac-btn-other" % cid)            # try again: it goes
    b.wait_for("document.getElementById(%s).getAttribute('data-pac-state') === 'answered'" % json.dumps(cid))


@_browser_only
def test_pe_card_answered_elsewhere(page_server, page_browser):
    # Two devices: the other one answered first; this one is told, not left waiting.
    b = _page(page_browser, page_server, DESKTOP)
    cid = _card(b)
    b.eval("window.__pe.reply = {resolved: false}; true")
    _click(b, "#%s .rac-btn-yes" % cid)
    b.wait_for("document.getElementById(%s).getAttribute('data-pac-state') === 'answered'" % json.dumps(cid))
    assert "Already answered" in b.eval("document.querySelector('#%s .pac-status').textContent" % cid)


@_browser_only
def test_pe_card_closes_when_reply_ends(page_server, page_browser):
    # Stop, or a dropped stream: the turn ends, plan mode stays, the card closes.
    b = _page(page_browser, page_server, DESKTOP)
    cid = _card(b)
    b.eval("(function(){var c=window.currentChat||'default.json';var v=window.ChatSync.forChat(c);"
           "window.ChatSync.applyEvent({chat_id:c,seq:v.lastSeq+1,type:'turn_ended',payload:{}});"
           "return true;})()")
    b.wait_for("document.getElementById(%s).getAttribute('data-pac-state') === 'answered'" % json.dumps(cid))
    assert "Plan mode is still on" in b.eval("document.querySelector('#%s .pac-status').textContent" % cid)


def _words_state(browser, cid):
    return browser.eval(
        "(function(){var c=document.getElementById(%s);var t=c.querySelector('textarea');"
        "var copy=c.querySelector('.pac-copy');var box=c.querySelector('.pac-words');"
        "return {open: !box.hidden && box.getBoundingClientRect().height > 0, value: t.value,"
        " readOnly: t.readOnly, copy: copy ? copy.textContent : null,"
        " copyH: copy ? copy.getBoundingClientRect().height : 0,"
        " label: c.querySelector('.pac-words-label').textContent,"
        " state: c.getAttribute('data-pac-state')};})()" % json.dumps(cid))


def _reply_ends(browser):
    browser.eval("(function(){var c=window.currentChat||'default.json';var v=window.ChatSync.forChat(c);"
                 "window.ChatSync.applyEvent({chat_id:c,seq:v.lastSeq+1,type:'turn_ended',payload:{}});"
                 "return true;})()")


@_browser_only
@pytest.mark.parametrize("size", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_pe_card_words_kept_on_close(page_server, page_browser, size):
    b = _page(page_browser, page_server, size)
    b.eval("document.getElementById('prompt-input').value = ''; true")
    # 1. Another device answered first: this device's words stay, read-only, with Copy.
    cid = _card(b)
    b.eval("window.__pe.reply = {resolved: false}; true")
    _click(b, "#%s .rac-btn-other" % cid)
    long_words = ("Keep the token file; " * 400) + "end."
    b.eval("document.querySelector('#%s textarea').value = %s; true" % (cid, json.dumps(long_words)))
    _click(b, "#%s .rac-btn-other" % cid)
    b.wait_for("document.getElementById(%s).getAttribute('data-pac-state') === 'answered'" % json.dumps(cid))
    got = _words_state(b, cid)
    assert got["open"] and got["readOnly"] and got["value"] == long_words, got   # whole, not cut
    assert got["copy"] == "Copy to message box" and "not sent" in got["label"].lower(), got
    if size == PHONE:
        assert got["copyH"] >= 44, got
    _click(b, "#%s .pac-copy" % cid)
    assert b.eval("document.getElementById('prompt-input').value") == long_words
    _click(b, "#%s .pac-copy" % cid)                   # a second press adds nothing twice
    assert b.eval("document.getElementById('prompt-input').value") == long_words
    b.eval("document.getElementById('prompt-input').value = ''; window.__pe.reply = {resolved: true}; true")
    # 2. The reply ends while the person is typing (box open).
    cid2 = _card(b)
    _click(b, "#%s .rac-btn-other" % cid2)
    b.eval("document.querySelector('#%s textarea').value = 'half a thought'; true" % cid2)
    _reply_ends(b)
    b.wait_for("document.getElementById(%s).getAttribute('data-pac-state') === 'answered'" % json.dumps(cid2))
    got = _words_state(b, cid2)
    assert got["open"] and got["readOnly"] and got["value"] == "half a thought" and got["copy"], got
    # 3. Words typed, box closed with Esc, then the reply ends: they come back into view.
    cid3 = _card(b)
    _click(b, "#%s .rac-btn-other" % cid3)
    b.eval("(function(){var t=document.querySelector('#%s textarea');t.value='kept draft';"
           "t.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));return true;})()" % cid3)
    _reply_ends(b)
    b.wait_for("document.getElementById(%s).getAttribute('data-pac-state') === 'answered'" % json.dumps(cid3))
    got = _words_state(b, cid3)
    assert got["open"] and got["value"] == "kept draft" and got["copy"], got
    # 4. Nothing typed: the card closes as before, no words box and no Copy.
    cid4 = _card(b)
    _reply_ends(b)
    b.wait_for("document.getElementById(%s).getAttribute('data-pac-state') === 'answered'" % json.dumps(cid4))
    got = _words_state(b, cid4)
    assert not got["open"] and got["copy"] is None, got
    b.eval("document.querySelectorAll('.pac-card').forEach(function(c){"
           "if(c.id!==%s)c.closest('.pe-test-host').remove();}); true" % json.dumps(cid2))
    _settle_js(b, 300)                                 # the chat's own scroll settles first
    b.eval("document.querySelector('#%s .pac-words').scrollIntoView({block:'center'}); true" % cid2)
    _settle_js(b, 150)
    path = _shot(b, "plan-card-%dx%d-words-kept.png" % size)
    assert os.path.getsize(path) > 10000


@_browser_only
def test_pe_shell_card_background_note(page_server, page_browser):
    # S3's nit: a shell call that will keep running says so on its approval card.
    b = _page(page_browser, page_server, DESKTOP)

    def card(inp):
        ev = {"type": "approval_request", "session_id": "pe-session", "tool_use_id": "tu-sh",
              "tool_name": "bash", "input": inp, "decision_reason": "Asks first."}
        return b.eval(
            "(function(){var host=document.createElement('div');host.className='pe-test-host';"
            "document.getElementById('chat-history').appendChild(host);"
            "window.RebuildApprovalCard.renderApprovalCard(%s, host);"
            "var c=host.querySelector('.rac-card');var n=c.querySelector('.rac-bg-note');"
            "var says=c.querySelector('.rac-model-says');"
            "return {note: n ? n.textContent : null, says: says ? says.textContent : null,"
            " noteBeforePayload: !!(n && n.nextElementSibling && n.nextElementSibling.classList.contains('rac-payload'))"
            " || !!(n && c.querySelector('.rac-payload') && (n.compareDocumentPosition(c.querySelector('.rac-payload')) & 4))};})()"
            % json.dumps(ev))

    got = card({"command": "npm run dev", "description": "Start the dev server", "run_in_background": True})
    assert got["note"] and "keeps running in the background" in got["note"], got
    assert got["noteBeforePayload"], "said before the command it qualifies"
    assert got["says"] == "The model says: Start the dev server", got   # the label line is still there
    for inp in ({"command": "ls", "run_in_background": False}, {"command": "ls"},
                {"command": "ls", "run_in_background": "true"}):
        assert card(inp)["note"] is None, inp

@_browser_only
def test_pe_phone_pinned_mirrors_card(page_server, page_browser):
    b = _page(page_browser, page_server, PHONE)
    cid = _card(b)
    b.wait_for("document.getElementById('hr-pinned-approval') && "
               "document.getElementById('hr-pinned-approval').classList.contains('is-showing')")
    got = b.eval(
        "(function(){var h=document.getElementById('hr-pinned-approval');"
        "var btns=Array.from(h.querySelectorAll('.hr-pin-btn'));"
        "var card=Array.from(document.querySelectorAll('#%s .rac-actions .rac-btn'));"
        "return {head: h.querySelector('.hr-pin-head').textContent,"
        " pinned: btns.map(function(x){return x.textContent;}),"
        " real: card.map(function(x){return x.textContent;}),"
        " heights: btns.map(function(x){return x.getBoundingClientRect().height;}),"
        " realHeights: card.map(function(x){return x.getBoundingClientRect().height;}),"
        " sideways: document.documentElement.scrollWidth - window.innerWidth,"
        " cardWide: document.getElementById(%s).getBoundingClientRect().right - window.innerWidth};})()"
        % (cid, json.dumps(cid)))
    assert got["head"].startswith("Plan ready"), got["head"]
    assert got["pinned"] == got["real"] == ["Approve, back to Ask First", "Keep planning"]
    assert min(got["heights"]) >= 44, got
    assert got["realHeights"] == [0, 0], "the card's own buttons hide while the pinned ones answer"
    assert got["sideways"] <= 0 and got["cardWide"] <= 0.5, got
    # Tapping the pinned Keep planning opens the words box in the card; the pinned row follows.
    b.eval("document.querySelector('#hr-pinned-approval .hr-pin-btn[data-pin-role=\"other\"]').click(); true")
    b.wait_for("!document.querySelector('#%s .pac-words').hidden" % cid)
    b.wait_for("Array.from(document.querySelectorAll('#hr-pinned-approval .hr-pin-btn'))"
               ".some(function(x){return x.textContent === 'Send';})")
    assert b.eval("parseFloat(getComputedStyle(document.querySelector('#%s textarea')).fontSize)" % cid) >= 14


@_browser_only
@pytest.mark.parametrize("size", [DESKTOP, PHONE], ids=["desktop", "phone"])
@pytest.mark.parametrize("scheme", ["dark", "light"])
def test_pe_card_screenshots(page_server, page_browser, size, scheme):
    # The IDE draws one (dark) theme; the light shots prove the card holds under a
    # light system setting rather than half-switching.
    b = _page(page_browser, page_server, size)
    b.send("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": scheme}]})
    cid = _card(b, held_mode=None)
    b.eval("document.querySelectorAll('.pac-card').forEach(function(c){"
           "if(c.id!==%s)c.closest('.pe-test-host').remove();}); true" % json.dumps(cid))
    b.eval("document.getElementById(%s).scrollIntoView({block:'start'}); true" % json.dumps(cid))
    path = _shot(b, "plan-card-%dx%d-%s.png" % (size[0], size[1], scheme))
    assert os.path.getsize(path) > 10000
    if scheme == "dark":
        _click(b, "#%s .rac-btn-other" % cid)
        b.eval("document.querySelector('#%s textarea').value = 'Keep the old token file.'; true" % cid)
        path = _shot(b, "plan-card-%dx%d-keep-planning.png" % size)
        assert os.path.getsize(path) > 10000
    b.send("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": "dark"}]})
