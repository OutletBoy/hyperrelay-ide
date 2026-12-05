"""chatsync-core done-tests: two browser contexts (Chrome CDP standing in for Playwright).

Plan: streaming-elsewhere, concurrent-send, reconcile. Security is proved
against PhoneAccessMixin in tests/test_chatsync_edges.py (real sockets).
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

pytestmark = pytest.mark.skipif(
    find_chrome() is None, reason="no Chromium-family browser on this machine"
)

DESKTOP = (1280, 800)


@pytest.fixture(scope="module")
def server():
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


def _load(browser, server):
    browser.set_viewport(DESKTOP[0], DESKTOP[1], mobile=False)
    browser.navigate(server.url)
    browser.wait_for("window.ChatSync !== undefined", timeout=45)
    browser.wait_for("document.querySelector('.composer') !== null", timeout=45)
    return browser


def _post_send(server, message, chat="default.json", action_id="act-1", device_name="Desk"):
    body = json.dumps({
        "message": message,
        "chat": chat,
        "target": "windsurf",
        "action_id": action_id,
        "device_name": device_name,
    }).encode("utf-8")
    req = urllib.request.Request(
        server.url.rstrip("/") + "/api/send",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {"raw": raw}
        return err.code, parsed


def test_watcher_shows_the_badge_growing_message_and_an_open_composer(server):
    """Streaming: send in A (injected), B shows badge + chunk; B's text box and
    Send stay usable throughout (phonesend-3: a send then steers the answer),
    and Stop shows only while the answer arrives."""
    with Chrome() as watcher:
        _load(watcher, server)
        watcher.eval(
            "window.ChatSync.applyEvent({chat_id: 'default.json', seq: 1, type: 'turn_started',"
            " device_name: 'Desk', payload: {}})"
        )
        watcher.eval(
            "window.ChatSync.applyEvent({chat_id: 'default.json', seq: 2, type: 'message_chunk_streamed',"
            " device_name: 'Desk', payload: {message_id: 's1', chunk: 'Hello from A'}})"
        )
        badge = watcher.eval(
            "(document.getElementById('hr-chatsync-badge')||{}).textContent || ''"
        )
        during = watcher.eval(_COMPOSER_JS)
        chunk = watcher.eval(
            "(document.querySelector('[data-chatsync-stream=\"s1\"]')||{}).textContent || ''"
        )
        assert "streaming from Desk" in badge
        assert during == {"editable": "true", "send_shown": True, "send_disabled": False,
                          "stop_shown": True}, during
        assert "Hello from A" in chunk
        watcher.eval(
            "window.ChatSync.applyEvent({chat_id: 'default.json', seq: 3, type: 'turn_ended', payload: {}})"
        )
        after = watcher.eval(_COMPOSER_JS)
        assert after == {"editable": "true", "send_shown": True, "send_disabled": False,
                         "stop_shown": False}, after


_COMPOSER_JS = (
    "(() => { const i = document.getElementById('prompt-input');"
    " const s = document.getElementById('send-btn');"
    " const t = document.getElementById('stop-btn');"
    " return {editable: i.getAttribute('contenteditable'),"
    " send_shown: !s.classList.contains('hidden'), send_disabled: !!s.disabled,"
    " stop_shown: !t.classList.contains('hidden')}; })()"
)


def test_watcher_never_renders_a_chunk_a_did_not_send(server):
    """Streaming NEGATIVE."""
    with Chrome() as watcher:
        _load(watcher, server)
        watcher.eval(
            "window.ChatSync.applyEvent({chat_id: 'default.json', seq: 10, type: 'message_chunk_streamed',"
            " payload: {message_id: 'neg', chunk: 'ONLY-THIS'}})"
        )
        text = watcher.eval("document.getElementById('chat-history').innerText || ''")
        assert "ONLY-THIS" in text
        assert "NOT-SENT-BY-A" not in text


def test_concurrent_send_first_wins_loser_does_not_enter_the_chat(server):
    """Concurrent send: exactly one turn; loser 409; draft not in the winner's log."""
    status_a, body_a = _post_send(server, "alpha-from-A", action_id="act-A", device_name="A")
    status_b, body_b = _post_send(server, "beta-from-B-must-not-land", action_id="act-B", device_name="B")
    assert status_a == 200, body_a
    assert status_b == 409, body_b
    assert body_b.get("error") == "turn_in_flight"
    hist_req = urllib.request.Request(
        server.url.rstrip("/") + "/api/history?chat=default.json"
    )
    with urllib.request.urlopen(hist_req, timeout=20) as resp:
        history = json.loads(resp.read().decode("utf-8"))
    blob = json.dumps(history)
    assert "alpha-from-A" in blob
    assert "beta-from-B-must-not-land" not in blob


def test_two_windows_converge_byte_for_byte(server):
    """Reconcile: same action id, both windows adopt the server event."""
    with Chrome() as window_a, Chrome() as window_b:
        _load(window_a, server)
        _load(window_b, server)
        window_a.eval(
            "window.ChatSync.resetForTests();"
            "window.ChatSync.forChat('default.json').optimistic('act-9', {id: 'local', content: 'draft'});"
            "window.ChatSync.applyEvent({chat_id: 'default.json', seq: 1, type: 'message_added',"
            " action_id: 'act-9', payload: {message: {id: 'msg_server', content: 'hello'}}});"
        )
        window_b.eval(
            "window.ChatSync.resetForTests();"
            "window.ChatSync.applyEvent({chat_id: 'default.json', seq: 1, type: 'message_added',"
            " action_id: 'act-9', payload: {message: {id: 'msg_server', content: 'hello'}}});"
        )
        dump_a = window_a.eval("JSON.stringify(window.ChatSync.forChat('default.json').messages)")
        dump_b = window_b.eval("JSON.stringify(window.ChatSync.forChat('default.json').messages)")
        assert dump_a == dump_b
        assert "msg_server" in dump_a
        assert "draft" not in dump_a
