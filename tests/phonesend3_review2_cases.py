"""phonesend-3 attempt 5, server level: the second review's fixes (dispatch
addendum 6, R2, R3, R5 and the second-page count). Imported at the end of
tests/test_phonesend3_steer.py so the dispatch's check line runs it; it reuses
that file's fixtures and helpers.

  R2  a waiting message leaves the inbox only when its delivery is saved:
      the inbox save and the chat save both fail closed (the words stay
      waiting, the model does not read them, the pages are told);
  R3  each project has its own inbox: a same-named chat in another project
      neither sees nor takes the first project's words;
  R5  an answer that ends with words waiting and no page to take them: the
      server starts the follow-up itself, on the same agent, a few seconds
      later -- never when a page took them first, while another answer runs,
      or after a project switch; an unattended follow-up that needs the
      person (a tool approval, a question) stops there instead of waiting
      for nobody;
  --  a follow-up's words are recorded as sent in it ("sent"), so a page that
      was away removes their waiting bubble instead of showing them twice.

Run: py -m pytest tests/test_phonesend3_steer.py -q -k review2
"""
from __future__ import annotations

import json
import os
import threading
import time

import pytest

import test_phonesend3_steer as steer  # noqa: E402 -- imported at its end, helpers defined

STEER = steer.STEER

__all__ = [
    "quick",
    "test_review2_r2_a_delivery_the_inbox_cannot_record_is_still_read",
    "test_review3_f3_a_crash_between_the_two_saves_loses_no_words",
    "test_review3_f3_a_failed_save_is_not_counted_as_a_step",
    "test_review3_f1_a_follow_up_stays_with_the_project_its_answer_ran_in",
    "test_review3_f1_control_the_follow_up_runs_when_its_project_is_open",
    "test_review2_r2_words_the_chat_cannot_save_are_not_read_by_the_model",
    "test_review2_r2_control_a_saved_delivery_is_read_once",
    "test_review2_r3_each_project_keeps_its_own_waiting_messages",
    "test_review2_r3_a_running_answer_reads_its_own_projects_inbox_after_a_switch",
    "test_review2_r5_the_server_starts_the_follow_up_when_no_page_takes_it",
    "test_review2_r5_control_no_server_follow_up_when_a_page_took_the_words",
    "test_review2_r5_no_server_follow_up_while_another_answer_runs",
    "test_review2_r5_no_server_follow_up_after_a_project_switch",
    "test_review2_r5_a_claim_whose_page_went_away_is_followed_up_by_the_server",
    "test_review2_r5_an_unattended_follow_up_stops_at_an_approval",
    "test_review2_r5_a_server_follow_up_that_keeps_failing_never_loops",
    "test_review2_words_sent_in_a_follow_up_read_as_sent",
    "test_review2_a_240k_steer_goes_whole_like_a_240k_send",
]


# ---------------------------------------------------------------- helpers

def _bind(chat, session="sess-1", steers=True):
    from server import chatsync_steer
    chatsync_steer.bind(session, chat, steers=steer._steers(steers))


def _pending_ids(chat):
    from server import chatsync_steer
    return [i["id"] for i in chatsync_steer.pending(chat)]


def _inbox():
    from server import chatsync_steer
    return chatsync_steer._inbox()


# ================================================================ R2

def test_review2_r2_a_delivery_the_inbox_cannot_record_is_still_read(env, monkeypatch):
    """Addendum 8 F3 (ruling: losing the words is worse than a duplicate). The
    chat is saved FIRST; the inbox's own record of the delivery then fails.
    The words are in the saved chat, so the model reads them (the saved chat
    matches what it read), they wait no more, and the pages hear them read.
    The inbox file on disk still lists them waiting; loaded again (a restart)
    it sees them in the chat and does not send them a second time."""
    from server import chatsync_steer
    from server.chatsync_steer import SteerInbox
    from server.engine_rebuild import steer_delivery
    chat = steer._new_chat(env, "r2a.json")
    steer._hold(chat)
    _bind(chat)
    steer._post(chat, STEER, "st-r2a")
    steer._post(chat, steer.STEER_2, "st-r2b")
    inbox = _inbox()
    real = inbox._persist_locked

    def broken(_chat_id):
        raise OSError("disk full")
    monkeypatch.setattr(inbox, "_persist_locked", broken)
    cfg = steer._config()
    _out, event = steer_delivery.deliver_pending(cfg)
    assert event is not None and STEER in json.dumps(event.messages[-1]), "saved in the chat, not read"
    monkeypatch.setattr(inbox, "_persist_locked", real)
    assert [m["message"] for m in steer._saved(env, chat)] == [STEER, steer.STEER_2]
    assert _pending_ids(chat) == [], "read, and still shown waiting"
    assert chatsync_steer.outcomes(chat).get("st-r2a") == "delivered"
    types_seen = steer._event_types(chat)
    assert "steer_delivered" in types_seen and "steer_not_read" not in types_seen, types_seen
    SteerInbox.reset_instance()                    # a restart reads the stale record
    assert _pending_ids(chat) == [], "the restart would send them a second time"
    assert chatsync_steer.outcomes(chat).get("st-r2b") == "delivered"
    assert [m["message"] for m in steer._saved(env, chat)] == [STEER, steer.STEER_2]


def test_review2_r2_words_the_chat_cannot_save_are_not_read_by_the_model(env, monkeypatch):
    """Saving the words into the chat fails: the saved chat must match what
    the model read, so the model does not read them now. They stay waiting,
    unread, and the pages are told."""
    from server import chatsync_steer
    from server.engine_rebuild import steer_delivery
    from server.routes import chat_history_writer
    chat = steer._new_chat(env, "r2b.json")
    steer._hold(chat)
    _bind(chat)
    steer._post(chat, STEER, "st-r2c")

    def broken(_path, _items):
        raise OSError("chat file locked")
    monkeypatch.setattr(chat_history_writer, "_append_user_entries", broken)
    cfg = steer._config()
    out, event = steer_delivery.deliver_pending(cfg)
    assert event is None and out is cfg, "the model read words the chat never saved"
    assert _pending_ids(chat) == ["st-r2c"]
    assert "st-r2c" not in chatsync_steer.outcomes(chat)
    assert "steer_delivered" not in steer._event_types(chat)
    assert "steer_not_read" in steer._event_types(chat)


def test_review2_r2_control_a_saved_delivery_is_read_once(env):
    from server import chatsync_steer
    from server.engine_rebuild import steer_delivery
    chat = steer._new_chat(env, "r2c.json")
    steer._hold(chat)
    _bind(chat)
    steer._post(chat, STEER, "st-r2d")
    _out, event = steer_delivery.deliver_pending(steer._config())
    assert event is not None and event.count == 1
    assert chatsync_steer.outcomes(chat).get("st-r2d") == "delivered"
    assert [m["message"] for m in steer._saved(env, chat)] == [STEER]
    assert "steer_not_read" not in steer._event_types(chat)


# ================================================================ R3

def _switch(monkeypatch, folder):
    from server.routes.shared_state import state
    monkeypatch.setattr(state, "chats_dir", str(folder), raising=False)


def _inbox_file_texts(folder):
    root = os.path.join(str(folder), ".steer")
    if not os.path.isdir(root):
        return ""
    return "".join(open(os.path.join(root, f), encoding="utf-8").read() for f in os.listdir(root))


def test_review2_r3_each_project_keeps_its_own_waiting_messages(env, monkeypatch):
    """Project A has words waiting in same.json; the person switches to
    project B and sends in B's same.json. B shows only B's words and A only
    A's, in memory, over the route, and on disk."""
    project_a = env
    project_b = env / "project-b"
    project_b.mkdir()
    steer._new_chat(project_a, "same.json")
    steer._hold("same.json")
    steer._post("same.json", "words-of-project-a", "st-pa")
    _switch(monkeypatch, project_b)
    steer._new_chat(project_b, "same.json")
    status, body = steer._route_post("/api/chatsync/steer", {"chat": "same.json",
                                                             "message": "words-of-project-b",
                                                             "action_id": "st-pb"})
    assert status == 200, body
    status, read = steer._route_get("/api/chatsync/steer", {"chat": ["same.json"]})
    assert [i["id"] for i in read["pending"]] == ["st-pb"], "project B sees: %s" % read["pending"]
    assert "st-pa" not in read["outcomes"]
    assert "words-of-project-a" not in _inbox_file_texts(project_b)
    assert "words-of-project-b" not in _inbox_file_texts(project_a)
    _switch(monkeypatch, project_a)
    status, read = steer._route_get("/api/chatsync/steer", {"chat": ["same.json"]})
    assert [i["id"] for i in read["pending"]] == ["st-pa"], "project A sees: %s" % read["pending"]


def test_review2_r3_a_running_answer_reads_its_own_projects_inbox_after_a_switch(env, monkeypatch):
    """The answer running in project A was bound there; the person switches to
    B mid-answer. The answer still reads A's words, never B's.

    B's send is held only because the chat hold is not yet scoped by project
    (addendum 8 F2, a follow-up slice); nothing here says that is right. What
    becomes of B's words when A's answer ends -- never sent on A's model --
    is test_review3_f1_a_follow_up_stays_with_the_project_its_answer_ran_in."""
    from server import chatsync_steer
    project_b = env / "project-b"
    project_b.mkdir()
    steer._new_chat(env, "same.json")
    steer._hold("same.json")
    _bind("same.json", session="sess-a")
    steer._post("same.json", "words-of-project-a", "st-pa")
    _switch(monkeypatch, project_b)
    steer._new_chat(project_b, "same.json")
    steer._post("same.json", "words-of-project-b", "st-pb")
    assert chatsync_steer.take_for_session("sess-a") == ["words-of-project-a"]
    assert _pending_ids("same.json") == ["st-pb"], "project B's words were taken or lost"
    assert "words-of-project-a" not in json.dumps(steer._saved(project_b, "same.json"))


# ================================================================ R5

class _Streams:
    """Records every Rebuild stream the server runs (the model call is not
    made), while the real /api/send, hold, binding and release all run."""

    def __init__(self, monkeypatch, on_stream=None):
        from server.routes import engine_rebuild_stream
        self.runs = []
        self.done = threading.Event()
        self.on_stream = on_stream

        def fake(handler, data):
            from server.chatsync import TurnGate
            held = TurnGate.get_instance().current(data.get("chat"))
            self.runs.append({"data": dict(data), "held": dict(held or {})})
            if self.on_stream:
                self.on_stream(handler, data)
            self.done.set()
            return True
        monkeypatch.setattr(engine_rebuild_stream, "_stream", fake)

    def wait(self, timeout=5.0):
        return self.done.wait(timeout)


@pytest.fixture
def quick(monkeypatch):
    """The server follow-up waits a short grace here, not the product's. The
    send route is imported up front (its first import can take seconds on a
    busy machine) and its search-index and heartbeat side paths are quiet
    (they would write outside the test folder)."""
    from server import chatsync_steer_followup
    from server.routes import chat as chat_route
    from server.routes import engine_rebuild_stream  # noqa: F401 -- imported before the timers
    monkeypatch.setattr(chatsync_steer_followup, "GRACE_S", 0.3)
    monkeypatch.setattr(chat_route, "index_saved_user_message", lambda **_kw: None)
    monkeypatch.setattr(chat_route, "request_user_preemption", lambda *_a, **_kw: None)
    yield chatsync_steer_followup
    chatsync_steer_followup.cancel_all()


def _settled(followup, timeout=20.0, quiet_s=0.0):
    """Every look the server scheduled has run and every follow-up it started
    has finished (then *quiet_s* more with nothing new). A control that
    asserts nothing happened is only read after the server has decided."""
    deadline = time.time() + timeout
    calm_since = None
    while time.time() < deadline:
        busy = bool(followup._timers) or any(
            t.name == "steer-follow-up" and t.is_alive() for t in threading.enumerate())
        if busy:
            calm_since = None
        elif calm_since is None:
            calm_since = time.time()
        elif time.time() - calm_since >= quiet_s:
            return True
        time.sleep(0.05)
    return False


def _answer_ends(chat, action_id="a1", agent_id="agent-7", during=None):
    """One owning Rebuild stream of *chat*, through the real turn_scope."""
    from server.routes.engine_rebuild_turn import turn_scope
    data = {"chat": chat, "action_id": action_id, "agent_id": agent_id,
            "message": "the question", "interaction_mode": "code", "session_id": None}
    with turn_scope(object(), data):
        if during:
            during()


def test_review2_r5_the_server_starts_the_follow_up_when_no_page_takes_it(env, monkeypatch, quick):
    chat = steer._new_chat(env, "r5a.json")
    steer._hold(chat, action_id="a1")
    streams = _Streams(monkeypatch)
    _answer_ends(chat, during=lambda: steer._post(chat, STEER, "st-r5a"))
    assert streams.wait(20.0), "no follow-up started with no page to take the words"
    assert _settled(quick)
    run = streams.runs[0]
    assert run["data"]["agent_id"] == "agent-7", "a different model: %s" % run["data"]
    assert run["data"]["message"] == STEER
    assert run["data"]["action_id"] not in (None, "a1")
    assert run["data"].get("session_id") is None
    assert run["held"].get("action_id") == run["data"]["action_id"], "the follow-up ran without the hold"
    saved = steer._saved(env, chat)
    assert saved[-1]["message"] == STEER and saved[-1]["sender"] == "User", saved
    from server import chatsync_steer
    assert chatsync_steer.outcomes(chat).get("st-r5a") == "sent"
    assert _pending_ids(chat) == []
    kinds = steer._event_types(chat)
    assert kinds.count("turn_started") >= 1 and "steer_claimed" in kinds, kinds
    from server.chatsync import TurnGate
    deadline = time.time() + 3
    while TurnGate.get_instance().live(chat) is not None and time.time() < deadline:
        time.sleep(0.05)
    assert TurnGate.get_instance().live(chat) is None, "the follow-up's hold was never let go"


def test_review2_r5_control_no_server_follow_up_when_a_page_took_the_words(env, monkeypatch, quick):
    from server import chatsync_steer
    chat = steer._new_chat(env, "r5b.json")
    steer._hold(chat, action_id="a1")
    streams = _Streams(monkeypatch)
    _answer_ends(chat, during=lambda: steer._post(chat, STEER, "st-r5b"))
    claimed = chatsync_steer.claim(chat)                     # a page, at once
    assert claimed["items"]
    chatsync_steer.release_claim(chat, claimed["claim"])    # ... and its send failed
    assert _settled(quick, quiet_s=0.5)
    assert not streams.runs, "the server sent words a page had already taken charge of"
    assert _pending_ids(chat) == ["st-r5b"]


def test_review2_r5_no_server_follow_up_while_another_answer_runs(env, monkeypatch, quick):
    chat = steer._new_chat(env, "r5c.json")
    steer._hold(chat, action_id="a1")
    streams = _Streams(monkeypatch)
    _answer_ends(chat, during=lambda: steer._post(chat, STEER, "st-r5c"))
    steer._hold(chat, action_id="a2")          # another page's answer began
    assert _settled(quick, quiet_s=0.5)
    assert not streams.runs
    assert _inbox().claims_made(chat) == 0, "the server took the words from under that answer"
    assert "steer_claimed" not in steer._event_types(chat)
    assert _pending_ids(chat) == ["st-r5c"], "that answer's first step reads them"


def test_review2_r5_no_server_follow_up_after_a_project_switch(env, monkeypatch, quick):
    chat = steer._new_chat(env, "r5d.json")
    steer._hold(chat, action_id="a1")
    streams = _Streams(monkeypatch)
    other = env / "project-b"
    other.mkdir()
    _answer_ends(chat, during=lambda: steer._post(chat, STEER, "st-r5d"))
    _switch(monkeypatch, other)
    assert _settled(quick, quiet_s=0.5)
    assert not streams.runs, "a follow-up ran in the other project"
    _switch(monkeypatch, env)
    assert _pending_ids(chat) == ["st-r5d"]
    assert not os.path.exists(os.path.join(str(other), chat))


def test_review2_r5_a_claim_whose_page_went_away_is_followed_up_by_the_server(env, monkeypatch, quick):
    from server import chatsync_steer
    chat = steer._new_chat(env, "r5e.json")
    steer._hold(chat, action_id="a1")
    streams = _Streams(monkeypatch)
    _answer_ends(chat, during=lambda: steer._post(chat, STEER, "st-r5e"))
    inbox = _inbox()
    inbox.lease_s = 0.3
    assert chatsync_steer.claim(chat)["items"]    # the page that took them went to sleep
    inbox.lease_s = 30.0                          # the server's own claim: a normal lease
    assert streams.wait(20.0), "the words came back and waited with nobody to send them"
    assert streams.runs[0]["data"]["message"] == STEER
    assert streams.runs[0]["data"]["agent_id"] == "agent-7"


def test_review2_r5_an_unattended_follow_up_stops_at_an_approval(env, monkeypatch, quick):
    """Nobody is there to answer a tool approval or a question: the unattended
    follow-up ends there (saved as interrupted, the hold let go) instead of
    holding the chat forever."""
    from server.chatsync_steer_followup import _Unattended
    sink = _Unattended().wfile
    sink.write(b"event: text_delta\ndata: {}\n\n")
    for name in (b"approval_request", b"user_question"):
        fresh = _Unattended().wfile
        with pytest.raises(BrokenPipeError):
            fresh.write(b"event: " + name + b"\ndata: {}\n\n")
    assert sink.frames == 1


def test_review2_r5_a_server_follow_up_that_keeps_failing_never_loops(env, monkeypatch, quick):
    """Its send is too slow every time (the claim runs out first): the server
    tries twice, then the words wait -- still there, never sent twice."""
    from server.routes import chat as chat_route
    chat = steer._new_chat(env, "r5f.json")
    steer._hold(chat, action_id="a1")
    streams = _Streams(monkeypatch)
    tries = []

    def slow_send(handler):
        tries.append(time.time())
        time.sleep(0.5)                                   # past the 0.3 s lease
        handler.send_response(409)
        return True
    monkeypatch.setattr(chat_route, "_post_send", slow_send)
    _inbox().lease_s = 0.3
    _answer_ends(chat, during=lambda: steer._post(chat, STEER, "st-r5f"))
    steer.wait_for(lambda: len(tries) >= 2, 20.0)
    # A third try would come a lease (0.3 s) plus a grace (0.3 s) later.
    assert _settled(quick, quiet_s=1.5)
    assert len(tries) == 2, "server tries: %d" % len(tries)
    assert not streams.runs
    assert _pending_ids(chat) == ["st-r5f"], "the words were lost"


def test_review2_words_sent_in_a_follow_up_read_as_sent(env):
    """Read mid-answer: "delivered" (the bubble is that message). Sent in a
    follow-up: "sent" (the follow-up is its own message, so a page removes
    the bubble instead of showing the words twice). Cancel after either
    changes nothing."""
    from server import chatsync_steer
    chat = steer._new_chat(env, "sent.json")
    steer._hold(chat)
    steer._post(chat, STEER, "st-s1")
    claimed = chatsync_steer.claim(chat)
    assert chatsync_steer.confirm_claim(chat, claimed["claim"]) is True
    assert chatsync_steer.outcomes(chat) == {"st-s1": "sent"}
    assert chatsync_steer.cancel(chat, "st-s1")["status"] == "sent"
    assert steer._post(chat, STEER, "st-s1")["status"] == "duplicate"


def test_review2_a_240k_steer_goes_whole_like_a_240k_send(env, quick):
    """The steer path has the length rule a normal send has: the same
    240,007-character message is saved whole by /api/send and by a steer."""
    from server import chatsync_steer
    from server.routes import chat as chat_route
    words = ("lorem ipsum " * 20000) + "END-9d3"
    assert len(words) == 240007
    chat = steer._new_chat(env, "long.json")
    handler = steer._Handler({"message": words, "target": "agent", "chat": chat,
                              "action_id": "a-long", "device_name": "Desk"})
    assert chat_route._post_send(handler) is True and handler.status == 200
    assert steer._saved(env, chat)[-1]["message"] == words
    status, body = steer._route_post("/api/chatsync/steer", {"chat": chat, "message": words,
                                                             "action_id": "st-long"})
    assert status == 200 and body["status"] == "queued", body
    _bind(chat)
    assert chatsync_steer.take_for_session("sess-1") == [words]
    assert steer._saved(env, chat)[-1]["message"] == words


# ================================================================ addendum 8

class _Crash(BaseException):
    """The process dies here (not an error anything may catch and go on)."""


def test_review3_f3_a_crash_between_the_two_saves_loses_no_words(env, monkeypatch):
    """F3: the answer takes the words and the process dies between the two
    saves (the chat's and the inbox's record), whichever comes second. After
    the restart the words are in the chat exactly once and wait no more:
    never lost, never sent twice."""
    from server import chatsync_steer
    from server.chatsync_steer import SteerInbox
    from server.routes import chat_history_writer
    chat = steer._new_chat(env, "f3crash.json")
    steer._hold(chat)
    _bind(chat)
    steer._post(chat, STEER, "st-f3a")
    inbox = _inbox()
    saves = []
    real_record, real_chat = inbox._persist_locked, chat_history_writer._append_user_entries

    def second_save_dies(real):
        def run(*args):
            saves.append(real)
            if len(saves) >= 2:
                raise _Crash()
            return real(*args)
        return run
    monkeypatch.setattr(inbox, "_persist_locked", second_save_dies(real_record))
    monkeypatch.setattr(chat_history_writer, "_append_user_entries", second_save_dies(real_chat))
    with pytest.raises(_Crash):
        chatsync_steer.take_for_session("sess-1")
    monkeypatch.setattr(chat_history_writer, "_append_user_entries", real_chat)
    assert len(saves) >= 2, "the second save never ran: %d" % len(saves)
    SteerInbox.reset_instance()                    # the restart
    in_chat = [m["message"] for m in steer._saved(env, chat)].count(STEER)
    waiting = _pending_ids(chat)
    assert in_chat == 1, "the words are lost: not in the chat (waiting: %s)" % waiting
    assert waiting == [], "in the chat AND waiting: they would be sent twice"


def test_review3_f3_a_failed_save_is_not_counted_as_a_step(env, monkeypatch):
    """F3: an answer whose model has no step boundary reads waiting words at
    its first step only. If that step's save fails, it was not the step that
    read them: the next step is still the first, and reads them."""
    from server import chatsync_steer
    from server.routes import chat_history_writer
    chat = steer._new_chat(env, "f3count.json")
    steer._hold(chat)
    _bind(chat, steers=False)
    steer._post(chat, STEER, "st-f3b")
    real = chat_history_writer._append_user_entries

    def broken(_path, _items):
        raise OSError("chat file locked")
    monkeypatch.setattr(chat_history_writer, "_append_user_entries", broken)
    assert chatsync_steer.take_for_session("sess-1") == []
    monkeypatch.setattr(chat_history_writer, "_append_user_entries", real)
    assert chatsync_steer.take_for_session("sess-1") == [STEER], "the failed step used up the first"
    assert chatsync_steer.take_for_session("sess-1") == [], "a later step read again"
    assert [m["message"] for m in steer._saved(env, chat)] == [STEER]


def test_review3_f1_a_follow_up_stays_with_the_project_its_answer_ran_in(env, monkeypatch, quick):
    """F1: an answer runs in project A's same.json; mid-answer the person
    switches to project B and sends in B's same.json. When A's answer ends
    (B still open), the server does not send B's words on A's model, and
    does not send A's words into B. Both stay waiting in their own project."""
    project_b = env / "project-b"
    project_b.mkdir()
    steer._new_chat(env, "same.json")
    steer._hold("same.json", action_id="a1")
    streams = _Streams(monkeypatch)

    def during():
        steer._post("same.json", "words-of-project-a", "st-f1a")
        _switch(monkeypatch, project_b)
        steer._new_chat(project_b, "same.json")
        steer._post("same.json", "words-of-project-b", "st-f1b")
    _answer_ends("same.json", during=during)
    assert _settled(quick, quiet_s=0.8)
    assert not streams.runs, "a follow-up ran across projects: %s" % [r["data"] for r in streams.runs]
    assert "words-of-project-b" not in json.dumps(steer._saved(project_b, "same.json"))
    assert "words-of-project-a" not in json.dumps(steer._saved(project_b, "same.json"))
    assert _pending_ids("same.json") == ["st-f1b"], "project B's words were lost"
    _switch(monkeypatch, env)
    assert _pending_ids("same.json") == ["st-f1a"], "project A's words were lost"


def test_review3_f1_control_the_follow_up_runs_when_its_project_is_open(env, monkeypatch, quick):
    """The other polarity: the person visits project B mid-answer and is back
    in A when it ends. A's words are followed up, in A's chat, on A's model;
    B's words are left alone."""
    project_b = env / "project-b"
    project_b.mkdir()
    steer._new_chat(env, "same.json")
    steer._hold("same.json", action_id="a1")
    streams = _Streams(monkeypatch)

    def during():
        steer._post("same.json", "words-of-project-a", "st-f1c")
        _switch(monkeypatch, project_b)
        steer._new_chat(project_b, "same.json")
        steer._post("same.json", "words-of-project-b", "st-f1d")
        _switch(monkeypatch, env)
    _answer_ends("same.json", during=during)
    assert streams.wait(20.0), "no follow-up for project A's words"
    assert _settled(quick)
    assert [r["data"]["message"] for r in streams.runs] == ["words-of-project-a"]
    assert streams.runs[0]["data"]["agent_id"] == "agent-7"
    assert steer._saved(env, "same.json")[-1]["message"] == "words-of-project-a"
    assert "words-of-project-a" not in json.dumps(steer._saved(project_b, "same.json"))
    _switch(monkeypatch, project_b)
    assert _pending_ids("same.json") == ["st-f1d"]
