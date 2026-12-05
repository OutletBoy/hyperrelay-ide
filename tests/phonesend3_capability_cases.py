"""phonesend-3 attempt 3, server level: steering only where the model can take
it (dispatch addendum 3, F1-F4), Cancel (addendum 4, C1-C4) and the claim
lease (addendum 5, G2). Imported at the end of tests/test_phonesend3_steer.py
so the dispatch's check line runs it; it reuses that file's fixtures.

Every capability here comes from a RESOLVED profile: a model id nobody lists
("zeta-...") with the person's per-agent override ``tool_calling`` true or
false, or with nothing (the floor). No test names a model list as the rule.

Run: py -m pytest tests/test_phonesend3_steer.py -q
"""
from __future__ import annotations

import io
import json
import threading
import time
import types

import pytest

import test_phonesend3_steer as steer  # noqa: E402 -- imported at its end, helpers defined

STEER = steer.STEER
UNLISTED = "zeta-9-never-listed-model"

__all__ = [
    "test_f1_a_profile_that_calls_tools_steers_at_the_next_step",
    "test_f1_a_profile_without_tools_waits_for_the_reply_to_end",
    "test_f1_tools_switched_off_for_the_turn_means_wait",
    "test_f1_the_stream_binds_with_the_capability_of_its_own_model",
    "test_f2_an_unlisted_model_resolves_to_the_floor_and_a_send_still_works",
    "test_f2_a_resolver_that_fails_is_the_floor_never_a_crash",
    "test_f1_a_waiting_message_opens_the_next_answer_whatever_its_model",
    "test_c1_cancel_before_delivery_removes_it_everywhere",
    "test_c1_cancel_that_loses_to_delivery_changes_nothing",
    "test_c1_cancel_that_loses_to_a_claim_changes_nothing",
    "test_c1_cancel_and_claim_at_once_have_exactly_one_winner",
    "test_c4_cancel_the_middle_of_three_keeps_the_order_of_the_others",
    "test_c4_cancel_before_the_send_arrives_refuses_the_late_send",
    "test_c4_a_cancel_that_cannot_be_saved_cancels_nothing",
    "test_c4_cancel_after_stop_is_still_possible_until_claimed",
    "test_c4_the_cancel_route",
    "test_c4_a_blank_message_is_not_a_steer_and_a_long_one_goes_whole",
    "test_g1_the_state_read_says_what_became_of_each_message",
    "test_g2_a_claim_nobody_sends_comes_back_and_its_late_send_is_refused",
    "test_g2_the_lease_runs_out_with_no_read_at_all",
    "test_g2_a_restart_puts_unconfirmed_claims_back",
    "test_g2_the_send_route_confirms_a_live_claim_and_refuses_a_dead_one",
]


def _profile(tool_calling=None):
    """An agent record: the person's override, or none (the floor decides)."""
    if tool_calling is None:
        return {}
    return {"capability_overrides": {"tool_calling": tool_calling}}


def _can(tool_calling=None, **kw):
    from server.engine_rebuild.steer_capability import turn_can_steer
    return turn_can_steer(UNLISTED, _profile(tool_calling), **kw)


def _run_session(cfg, dispatcher):
    """steer._run_session on a fresh event loop in its own thread: in a whole
    file run these cases come after the browser cases, whose page driver keeps
    an event loop running in this thread (asyncio.run refuses to nest)."""
    box = {}

    def run():
        try:
            box["out"] = steer._run_session(cfg, dispatcher)
        except BaseException as exc:  # noqa: BLE001 -- raised again below
            box["err"] = exc
    worker = threading.Thread(target=run)
    worker.start()
    worker.join(60)
    assert not worker.is_alive(), "the agent session did not finish"
    if "err" in box:
        raise box["err"]
    return box["out"]


def _run_with_steer_during_the_tool(env, monkeypatch, chat, tool_calling):
    """One answer with a tool step; the person sends STEER while the tool runs."""
    from server import chatsync_steer
    steer._hold(chat)
    chatsync_steer.bind("sess-1", chat, steers=_can(tool_calling))
    model = steer._FakeModel(tool_steps=1)
    steer._patch_loop(monkeypatch, model)
    posted = {}
    _run_session(steer._config(), steer._dispatcher(
        lambda: posted.setdefault("r", steer._post(chat, STEER, "st-f1"))))
    return model, posted["r"]


# ================================================================ F1 / F2 / F4

def test_f1_a_profile_that_calls_tools_steers_at_the_next_step(env, monkeypatch):
    from server import chatsync_steer
    chat = steer._new_chat(env, "f1s.json")
    model, posted = _run_with_steer_during_the_tool(env, monkeypatch, chat, True)
    assert posted["item"]["mode"] == "steer", posted
    assert len(model.requests) == 2
    assert STEER in json.dumps(model.requests[1]), "the next step's request carries it"
    assert chatsync_steer.pending(chat) == []


def test_f1_a_profile_without_tools_waits_for_the_reply_to_end(env, monkeypatch):
    from server import chatsync_steer
    chat = steer._new_chat(env, "f1w.json")
    model, posted = _run_with_steer_during_the_tool(env, monkeypatch, chat, False)
    assert posted["item"]["mode"] == "wait", posted
    assert all(STEER not in json.dumps(r) for r in model.requests), (
        "a model with no step boundary must not be handed words mid-answer")
    assert [p["id"] for p in chatsync_steer.pending(chat)] == ["st-f1"]
    assert [i["text"] for i in chatsync_steer.claim(chat)["items"]] == [STEER], (
        "it runs as the follow-up the moment the reply ends")


def test_f1_tools_switched_off_for_the_turn_means_wait():
    assert _can(True) is True
    assert _can(True, tools_offered=False) is False
    from server.engine_rebuild.steer_capability import request_can_steer
    import server.routes.stream_request_parser as parser
    record = dict(_profile(True), model=UNLISTED)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(parser, "_resolve_agent_config", lambda data: record)
        assert request_can_steer({"agent_id": "a"}) is True
        assert request_can_steer({"agent_id": "a", "enabled_tools": []}) is False
        assert request_can_steer({"agent_id": "a", "enabled_tools": ["glob"]}) is True


@pytest.mark.parametrize("tool_calling,mode", [(True, "steer"), (False, "wait"), (None, "wait")])
def test_f1_the_stream_binds_with_the_capability_of_its_own_model(env, monkeypatch, tool_calling, mode):
    import server.routes.engine_rebuild_stream as route
    import server.routes.stream_request_parser as parser
    record = dict(_profile(tool_calling), model=UNLISTED)
    monkeypatch.setattr(parser, "_resolve_agent_config", lambda data: record)
    seen = {}

    def body(handler, data):
        seen["r"] = steer._post("fb.json", STEER, "st-fb")
        return True
    monkeypatch.setattr(route, "_stream", body)
    steer._hold("fb.json")
    route.handle_stream(steer._Handler(), {"chat": "fb.json", "action_id": "a1", "agent_id": "x"})
    assert seen["r"]["item"]["mode"] == mode, seen


def test_f2_an_unlisted_model_resolves_to_the_floor_and_a_send_still_works(env, monkeypatch):
    from server.engine_rebuild.capabilities import resolve
    from server.engine_rebuild.capabilities.profile import Layer
    profile = resolve(UNLISTED, {})
    assert profile.tool_calling is False and profile.provenance["tool_calling"] is Layer.FLOOR
    assert _can(None) is False
    from server import chatsync_steer
    chat = steer._new_chat(env, "f2.json")
    model, posted = _run_with_steer_during_the_tool(env, monkeypatch, chat, None)
    assert posted["status"] == "queued" and posted["item"]["mode"] == "wait"
    assert [i["text"] for i in chatsync_steer.claim(chat)["items"]] == [STEER]
    for odd in (None, "", "   ", "x" * 5000, "../../etc", "model with spaces"):
        assert steer_capability_is_bool(odd)


def steer_capability_is_bool(model_id):
    from server.engine_rebuild.steer_capability import turn_can_steer
    return isinstance(turn_can_steer(model_id, {}), bool)


def test_f2_a_resolver_that_fails_is_the_floor_never_a_crash(monkeypatch):
    import server.engine_rebuild.capabilities as caps

    def broken(*_a, **_k):
        raise RuntimeError("manifest unreadable")
    monkeypatch.setattr(caps, "resolve", broken)
    assert _can(True) is False


def test_f1_a_waiting_message_opens_the_next_answer_whatever_its_model(env, monkeypatch):
    """The model changed between answers (or the follow-up could not start):
    a message still waiting is part of the next answer's OPENING, which any
    model reads -- nothing has been sent to it yet."""
    from server import chatsync_steer
    chat = steer._new_chat(env, "f1n.json")
    steer._hold(chat)
    steer._post(chat, STEER, "st-left")                       # the earlier answer's
    chatsync_steer.bind("sess-1", chat, steers=_can(False))   # the next answer cannot steer
    model = steer._FakeModel(tool_steps=1)
    steer._patch_loop(monkeypatch, model)
    posted = {}
    _run_session(steer._config(), steer._dispatcher(
        lambda: posted.setdefault("r", steer._post(chat, "later words", "st-later"))))
    assert STEER in json.dumps(model.requests[0]), "the first request carries the waiting words"
    assert all("later words" not in json.dumps(r) for r in model.requests)
    assert [p["id"] for p in chatsync_steer.pending(chat)] == ["st-later"]


# ================================================================ C1 / C4

def _types(chat):
    return steer._event_types(chat)


def test_c1_cancel_before_delivery_removes_it_everywhere(env, monkeypatch):
    from server import chatsync_steer
    chat = steer._new_chat(env, "c1.json")
    steer._hold(chat)
    steer._post(chat, STEER, "st-c1")
    out = chatsync_steer.cancel(chat, "st-c1")
    assert out["status"] == "cancelled" and out["item"]["text"] == STEER, out
    assert chatsync_steer.pending(chat) == []
    assert "steer_cancelled" in _types(chat), "every page removes the bubble"
    chatsync_steer.bind("sess-1", chat, steers=_can(True))
    assert chatsync_steer.take_for_session("sess-1") == [], "a cancelled message is never read"
    assert steer._post(chat, STEER, "st-c1")["status"] == "duplicate", "a late retry adds nothing"
    assert chatsync_steer.pending(chat) == []


def test_c1_cancel_that_loses_to_delivery_changes_nothing(env):
    from server import chatsync_steer
    chat = steer._new_chat(env, "c1d.json")
    steer._hold(chat)
    steer._post(chat, STEER, "st-c1d")
    chatsync_steer.bind("sess-1", chat, steers=_can(True))
    assert chatsync_steer.take_for_session("sess-1") == [STEER]
    out = chatsync_steer.cancel(chat, "st-c1d")
    assert out == {"status": "delivered", "item": None}, out
    assert "steer_cancelled" not in _types(chat)


def test_c1_cancel_that_loses_to_a_claim_changes_nothing(env):
    from server import chatsync_steer
    chat = steer._new_chat(env, "c1c.json")
    steer._hold(chat)
    steer._post(chat, STEER, "st-c1c")
    claimed = chatsync_steer.claim(chat)
    assert chatsync_steer.cancel(chat, "st-c1c")["status"] == "claimed"
    assert chatsync_steer.confirm_claim(chat, claimed["claim"]) is True
    # sent in the follow-up (review 2: "sent", so a page removes the bubble)
    assert chatsync_steer.cancel(chat, "st-c1c")["status"] == "sent"
    assert "steer_cancelled" not in _types(chat)


def test_c1_cancel_and_claim_at_once_have_exactly_one_winner(env):
    """Two devices: one presses Cancel as the other takes the follow-up."""
    from server import chatsync_steer
    chat = steer._new_chat(env, "c1r.json")
    steer._hold(chat)
    for round_no in range(40):
        sid = "st-race-%d" % round_no
        steer._post(chat, STEER, sid)
        gate = threading.Barrier(2)
        got = {}

        def cancel():
            gate.wait()
            got["cancel"] = chatsync_steer.cancel(chat, sid)["status"]

        def claim():
            gate.wait()
            got["claim"] = [i["id"] for i in chatsync_steer.claim(chat)["items"]]
        workers = [threading.Thread(target=cancel), threading.Thread(target=claim)]
        for w in workers:
            w.start()
        for w in workers:
            w.join(10)
        cancelled = got["cancel"] == "cancelled"
        claimed = sid in got["claim"]
        assert cancelled != claimed, (round_no, got)
        assert got["cancel"] in ("cancelled", "claimed"), got
        assert chatsync_steer.pending(chat) == []


def test_c4_cancel_the_middle_of_three_keeps_the_order_of_the_others(env):
    from server import chatsync_steer
    chat = steer._new_chat(env, "c4m.json")
    steer._hold(chat)
    for n, word in enumerate(("one", "two", "three")):
        steer._post(chat, word, "st-m%d" % n)
    assert chatsync_steer.cancel(chat, "st-m1")["status"] == "cancelled"
    assert [p["text"] for p in chatsync_steer.pending(chat)] == ["one", "three"]
    assert [i["text"] for i in chatsync_steer.claim(chat)["items"]] == ["one", "three"]


def test_c4_cancel_before_the_send_arrives_refuses_the_late_send(env):
    """Offline, the page's send may still be on its way when Cancel lands."""
    from server import chatsync_steer
    chat = steer._new_chat(env, "c4e.json")
    steer._hold(chat)
    assert chatsync_steer.cancel(chat, "st-early") == {"status": "cancelled", "item": None}
    late = steer._post(chat, STEER, "st-early")
    assert late["status"] == "duplicate" and late["item"] is None, late
    assert chatsync_steer.pending(chat) == []


def test_c4_a_cancel_that_cannot_be_saved_cancels_nothing(env, monkeypatch):
    from server import chatsync_steer
    from server.chatsync_steer import SteerInbox
    chat = steer._new_chat(env, "c4s.json")
    steer._hold(chat)
    steer._post(chat, STEER, "st-c4s")
    inbox = SteerInbox.get_instance()

    def broken(_chat_id):
        raise OSError("disk full")
    with monkeypatch.context() as patch:
        patch.setattr(inbox, "_persist_locked", broken)
        status, body = steer._route_post("/api/chatsync/steer/cancel", {"chat": chat, "id": "st-c4s"})
        assert status == 500 and body["error"] == "could_not_save", body
    assert [p["id"] for p in chatsync_steer.pending(chat)] == ["st-c4s"]
    assert "steer_cancelled" not in _types(chat)
    assert chatsync_steer.cancel(chat, "st-c4s")["status"] == "cancelled"


def test_c4_cancel_after_stop_is_still_possible_until_claimed(env):
    from server import chatsync_steer
    from server.chatsync import TurnGate
    chat = steer._new_chat(env, "c4t.json")
    steer._hold(chat)
    steer._post(chat, "one", "st-t1")
    steer._post(chat, "two", "st-t2")
    TurnGate.get_instance().end_if(chat, "a1")                # Stop: the answer is over
    assert chatsync_steer.cancel(chat, "st-t1")["status"] == "cancelled"
    assert [i["text"] for i in chatsync_steer.claim(chat)["items"]] == ["two"], (
        "the rest still runs as the follow-up")


def test_c4_the_cancel_route(env):
    chat = steer._new_chat(env, "c4r.json")
    steer._hold(chat)
    steer._post(chat, STEER, "st-c4r")
    status, body = steer._route_post("/api/chatsync/steer/cancel", {"chat": chat, "id": "st-c4r"})
    assert status == 200 and body["status"] == "cancelled" and body["item"]["text"] == STEER
    status, body = steer._route_post("/api/chatsync/steer/cancel", {"chat": chat, "id": "st-c4r"})
    assert body["status"] == "cancelled" and body["item"] is None, "a second press is harmless"
    status, _ = steer._route_post("/api/chatsync/steer/cancel", {"chat": chat, "id": "a b"})
    assert status == 400


def test_c4_a_blank_message_is_not_a_steer_and_a_long_one_goes_whole(env, monkeypatch):
    """The steer path has the same length rule as a normal send, which has
    none of its own: a very long message is held and read whole."""
    from server import chatsync_steer
    chat = steer._new_chat(env, "c4l.json")
    steer._hold(chat)
    for blank in ("", "   ", "\n\t \n"):
        status, _ = steer._route_post("/api/chatsync/steer", {"chat": chat, "message": blank,
                                                              "action_id": "st-blank"})
        assert status == 400
    assert chatsync_steer.pending(chat) == []
    long_words = ("lorem ipsum " * 20000) + "END-9d3"
    status, body = steer._route_post("/api/chatsync/steer", {"chat": chat, "message": long_words,
                                                             "action_id": "st-long"})
    assert status == 200 and body["status"] == "queued", body
    chatsync_steer.bind("sess-1", chat, steers=_can(True))
    assert chatsync_steer.take_for_session("sess-1") == [long_words]
    assert steer._saved(env, chat)[-1]["message"] == long_words


# ================================================================ G1

def test_g1_the_state_read_says_what_became_of_each_message(env):
    from server import chatsync_steer
    chat = steer._new_chat(env, "g1.json")
    steer._hold(chat)
    for sid in ("st-a", "st-b", "st-c", "st-d"):
        steer._post(chat, sid, sid)
    chatsync_steer.cancel(chat, "st-b")
    chatsync_steer.bind("sess-1", chat, steers=_can(True))
    chatsync_steer.take_for_session("sess-1")                 # a, c, d read
    steer._post(chat, "e", "st-e")
    chatsync_steer.claim(chat)                                # e claimed
    status, body = steer._route_get("/api/chatsync/steer", {"chat": [chat]})
    assert body["outcomes"] == {"st-a": "delivered", "st-b": "cancelled", "st-c": "delivered",
                                "st-d": "delivered", "st-e": "claimed"}, body
    assert body["pending"] == []


# ================================================================ G2

class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_g2_a_claim_nobody_sends_comes_back_and_its_late_send_is_refused(env):
    from server import chatsync_steer
    from server.chatsync_steer import SteerInbox
    chat = steer._new_chat(env, "g2.json")
    inbox = SteerInbox.get_instance()
    inbox.clock = _Clock()
    steer._hold(chat)
    steer._post(chat, "one", "st-g1", device="Phone")
    steer._post(chat, "two", "st-g2", device="Phone")
    token = chatsync_steer.claim(chat)["claim"]               # the phone slept right here
    assert chatsync_steer.pending(chat) == []
    inbox.clock.now += inbox.lease_s - 1
    assert chatsync_steer.pending(chat) == [], "not before the lease runs out"
    inbox.clock.now += 2
    assert [p["text"] for p in chatsync_steer.pending(chat)] == ["one", "two"], "nothing is lost"
    back = [e for e in chatsync_steer._inbox()._pending.get(chat, [])]
    assert len(back) == 2
    from server.chatsync import ChatEventLog
    restored = [e for e in ChatEventLog.get_instance().events_after(chat, 0)
                if e["type"] == "steer_queued" and e["payload"].get("restored") == "lease_expired"]
    assert [e["payload"]["id"] for e in restored] == ["st-g1", "st-g2"], "every page shows them again"
    assert chatsync_steer.hold_claim(chat, token) is False, "the late send is refused"
    assert chatsync_steer.confirm_claim(chat, token) is False
    assert chatsync_steer.release_claim(chat, token) == [], "and puts back no second copy"
    fresh = chatsync_steer.claim(chat)
    assert [i["text"] for i in fresh["items"]] == ["one", "two"] and fresh["claim"] != token
    assert chatsync_steer.hold_claim(chat, fresh["claim"]) is True
    inbox.clock.now += inbox.lease_s - 1                      # the send takes its time
    assert chatsync_steer.hold_claim(chat, fresh["claim"]) is True, "a held claim's lease restarts"
    inbox.clock.now += inbox.lease_s - 1
    assert chatsync_steer.confirm_claim(chat, fresh["claim"]) is True
    inbox.clock.now += inbox.lease_s * 3
    assert chatsync_steer.pending(chat) == [], "a sent claim never comes back"


def test_g2_the_lease_runs_out_with_no_read_at_all(env):
    from server import chatsync_steer
    from server.chatsync import ChatEventLog
    from server.chatsync_steer import SteerInbox
    chat = steer._new_chat(env, "g2t.json")
    SteerInbox.get_instance().lease_s = 0.2
    steer._hold(chat)
    steer._post(chat, STEER, "st-g2t")
    chatsync_steer.claim(chat)

    def restored():
        return [e for e in ChatEventLog.get_instance().events_after(chat, 0)
                if e["type"] == "steer_queued" and e["payload"].get("restored")]
    assert steer.wait_for(restored, 5.0), "no page would hear the words are waiting again"


def test_g2_a_restart_puts_unconfirmed_claims_back(env):
    from server import chatsync_steer
    from server.chatsync_steer import SteerInbox
    chat = steer._new_chat(env, "g2r.json")
    steer._hold(chat)
    steer._post(chat, "one", "st-r1")
    chatsync_steer.claim(chat)
    steer._post(chat, "two", "st-r2")
    chatsync_steer.cancel(chat, "st-r2")
    SteerInbox.reset_instance()
    SteerInbox.get_instance(persist_dir=str(env))
    assert [p["text"] for p in chatsync_steer.pending(chat)] == ["one"]
    assert chatsync_steer.outcomes(chat).get("st-r2") == "cancelled", "outcomes survive too"


def _send(env, chat, token, action_id):
    import server.routes.chat as chat_route
    handler = steer._Handler({"message": "one", "chat": chat, "target": "phonesend-fake",
                              "action_id": action_id, "device_name": "Phone",
                              "steer_claim": token})
    chat_route._post_send(handler)
    return handler.status, handler.json()


def test_g2_the_send_route_confirms_a_live_claim_and_refuses_a_dead_one(env):
    from server import chatsync_steer
    from server.chatsync import TurnGate
    from server.chatsync_steer import SteerInbox
    chat = steer._new_chat(env, "g2s.json")
    inbox = SteerInbox.get_instance()
    inbox.clock = _Clock()
    steer._hold(chat)
    steer._post(chat, "one", "st-s1")
    TurnGate.get_instance().end_if(chat, "a1")
    dead = chatsync_steer.claim(chat)["claim"]
    inbox.clock.now += inbox.lease_s + 1                      # it came back; another page may send it
    before = len(steer._saved(env, chat))
    status, body = _send(env, chat, dead, "act-late")
    assert status == 409 and body["error"] == "claim_expired", body
    assert len(steer._saved(env, chat)) == before, "nothing is saved: the words would go twice"
    assert TurnGate.get_instance().current(chat) is None, "the hold the send took is let go"
    assert "turn_started" not in steer._event_types(chat)[-3:]
    live = chatsync_steer.claim(chat)["claim"]
    status, body = _send(env, chat, live, "act-good")
    assert status == 200, body
    assert chatsync_steer.outcomes(chat).get("st-s1") == "sent"      # review 2: its own message
    inbox.clock.now += inbox.lease_s * 3
    assert chatsync_steer.pending(chat) == [], "a sent follow-up never comes back"
    TurnGate.get_instance().end_if(chat, "act-good")
    status, body = _send(env, chat, None, "act-plain")
    assert status == 200, "an ordinary send carries no claim and is not refused"
