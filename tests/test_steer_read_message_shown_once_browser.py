"""A waiting message the AI read is shown ONCE (nightlyred-phone, the g1 red).

A read steer message is saved in the chat under its own id. The page hears
"read" and redraws the history in either order; whichever comes last, the chat
shows the saved copy and no second, read bubble beside it. The nightly g1 red
was the order "history redraw first, then read": both stayed on screen.

Guide: docs/Master-Project-Guide/rebuild/architecture/directory-structure.md (nightlyred-phone);
the behaviour is the one tests/test_phonesend3_steer.py::test_g1 asks for.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")

TEXT = "steer-once-5d2a please keep it short"

_SETUP = r"""
(function(id){
  var h = document.getElementById('chat-history');
  window.__steerSaved = function(){
    var a = document.createElement('div');
    a.className = 'chat-message user-msg';
    a.setAttribute('data-msg-id', id);
    var b = document.createElement('div'); b.className = 'msg-body'; b.textContent = %s;
    a.appendChild(b); h.appendChild(a);
  };
  window.__steerEvent = function(type, payload){
    window.ChatSteer.onEvent({chat_id: window.currentChat || 'default.json', type: type, payload: payload});
  };
  window.__steerShown = function(){
    var n = 0, bodies = h.querySelectorAll('.msg-body');
    for (var i = 0; i < bodies.length; i++) if (bodies[i].textContent.indexOf(%s) !== -1) n++;
    return JSON.stringify({bodies: n, bubbles: h.querySelectorAll('[data-steer-id="' + id + '"]').length});
  };
  return true;
})(%s)
"""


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


@pytest.fixture(scope="module")
def browser():
    with Chrome() as chrome:
        yield chrome


def _page(browser, server, steer_id):
    harness.load_at(browser, server.url, (1280, 800), mobile=False)
    browser.wait_for("!!window.ChatSteer && !!document.getElementById('chat-history')", timeout=45)
    browser.eval(_SETUP % (json.dumps(TEXT), json.dumps(TEXT), json.dumps(steer_id)))
    browser.eval("__steerEvent('steer_queued', {id: %s, text: %s, mode: 'wait'})"
                 % (json.dumps(steer_id), json.dumps(TEXT)))
    assert json.loads(browser.eval("__steerShown()")) == {"bodies": 1, "bubbles": 1}


def test_history_redraw_first_then_read_shows_the_message_once(browser, server):
    _page(browser, server, "s-redraw-first")
    browser.eval("__steerSaved()")
    browser.eval("__steerEvent('steer_delivered', {ids: ['s-redraw-first']})")
    browser.wait_for("JSON.parse(__steerShown()).bubbles === 0", timeout=5)
    assert json.loads(browser.eval("__steerShown()")) == {"bodies": 1, "bubbles": 0}


def test_read_first_then_history_redraw_shows_the_message_once(browser, server):
    _page(browser, server, "s-read-first")
    browser.eval("__steerEvent('steer_delivered', {ids: ['s-read-first']})")
    assert json.loads(browser.eval("__steerShown()")) == {"bodies": 1, "bubbles": 1}, "read, not yet saved"
    browser.eval("__steerSaved()")
    browser.wait_for("JSON.parse(__steerShown()).bubbles === 0", timeout=5)
    assert json.loads(browser.eval("__steerShown()")) == {"bodies": 1, "bubbles": 0}


def test_a_waiting_message_with_no_saved_copy_keeps_its_bubble(browser, server):
    _page(browser, server, "s-still-waiting")
    browser.eval("document.getElementById('chat-history').appendChild(document.createElement('div'))")
    assert json.loads(browser.eval("__steerShown()")) == {"bodies": 1, "bubbles": 1}
