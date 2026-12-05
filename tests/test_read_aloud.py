"""readaloud polarity (g) and desktop 1280 except the new button.

Plan: docs/PLANS/done/ide-phone/2026-09-18-readaloud-a-play-button-reads-the-last-reply-with-the-devices-own-voice.md

(g) at 390x844 the Play button is visible without hover and is at least 44 px.
Desktop 1280 stays hover-only at 28px, with Play as the only new control.
"""
import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

PHONE = (390, 844)
DESKTOP = (1280, 800)
TAP_MIN = 44
DESKTOP_BTN = 28

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")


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


def _load(browser, server, size, mobile=True):
    expect_phone = size[0] <= 600 or (mobile and size[0] <= 900)
    browser.set_viewport(size[0], size[1], mobile=mobile)
    browser.navigate(server.url)
    browser.wait_for("window.PhoneShell !== undefined", timeout=45)
    browser.wait_for("document.getElementById('chat-history') !== null", timeout=45)
    browser.wait_for("window.ReadAloud !== undefined", timeout=15)
    browser.wait_for("window.MessageActions !== undefined", timeout=15)
    if expect_phone:
        browser.wait_for("document.body.getAttribute('data-shell') === 'phone'", timeout=15)
    return browser


def _rect(browser, selector):
    raw = browser.eval(
        "(function(){var n=document.querySelector(%s);"
        "return n ? JSON.stringify(n.getBoundingClientRect()) : null;})()" % json.dumps(selector)
    )
    return json.loads(raw) if raw else None


def _displayed(browser, selector):
    return browser.eval(
        "(function(){var n=document.querySelector(%s);"
        "if(!n) return false;"
        "var s=getComputedStyle(n);"
        "return s.display!=='none' && s.visibility!=='hidden' && s.opacity!=='0';})()"
        % json.dumps(selector)
    )


def _wait_selector(browser, selector, timeout=10.0):
    deadline = time.time() + timeout
    js = "!!document.querySelector(%s)" % json.dumps(selector)
    while time.time() < deadline:
        try:
            if browser.eval(js):
                return True
        except Exception:
            pass
        time.sleep(0.05)
    return False


@pytest.fixture
def phone(browser, server):
    _load(browser, server, PHONE)
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
    browser.eval("window.PhoneShell.show('chat')")
    return browser


def _plant_assistant(browser):
    return browser.eval(
        """(function(){
          var hist = document.getElementById('chat-history');
          if (!hist) return 'no-history';
          hist.innerHTML = '';
          var user = document.createElement('article');
          user.className = 'chat-turn chat-message user-msg';
          user.setAttribute('data-role', 'user');
          user.setAttribute('data-msg-id', 'ra-user-1');
          var ub = document.createElement('div');
          ub.className = 'chat-body';
          ub.textContent = 'please answer';
          user.appendChild(ub);
          hist.appendChild(user);

          var turn = document.createElement('article');
          turn.className = 'chat-turn chat-message ai-msg';
          turn.setAttribute('data-role', 'assistant');
          turn.setAttribute('data-msg-id', 'ra-assistant-1');
          var body = document.createElement('div');
          body.className = 'chat-body';
          var thought = document.createElement('details');
          thought.className = 'thought-accordion';
          var summary = document.createElement('summary');
          summary.textContent = 'Thinking Process';
          var thoughtBody = document.createElement('div');
          thoughtBody.className = 'thought-content';
          thoughtBody.textContent = 'secret chain of thought';
          thought.appendChild(summary);
          thought.appendChild(thoughtBody);
          var p = document.createElement('p');
          p.textContent = 'The sky is blue.';
          var pre = document.createElement('pre');
          var code = document.createElement('code');
          code.textContent = 'line one\\nline two\\nline three';
          pre.appendChild(code);
          body.appendChild(thought);
          body.appendChild(p);
          body.appendChild(pre);
          turn.appendChild(body);
          hist.appendChild(turn);
          if (window.MessageActions && window.MessageActions.mountTurn) {
            window.MessageActions.mountTurn(user);
            window.MessageActions.mountTurn(turn);
          }
          return window.ReadAloud ? 'planted' : 'no-readaloud';
        })()"""
    )


PLAY = '.chat-turn[data-role="assistant"] .hr-msg-actions [data-action="play"]'


def _force_hover(browser, selector, on=True):
    browser.send("DOM.enable")
    browser.send("CSS.enable")
    doc = browser.send("DOM.getDocument", {"depth": 0})
    node = browser.send(
        "DOM.querySelector",
        {"nodeId": doc["root"]["nodeId"], "selector": selector},
    )
    assert node.get("nodeId"), "no node for %s" % selector
    browser.send(
        "CSS.forcePseudoState",
        {"nodeId": node["nodeId"], "forcedPseudoClasses": ["hover"] if on else []},
    )
    if on:
        rect = _rect(browser, selector)
        if rect:
            browser.send(
                "Input.dispatchMouseEvent",
                {
                    "type": "mouseMoved",
                    "x": rect["x"] + min(24, max(rect["width"] / 2, 4)),
                    "y": rect["y"] + min(24, max(rect["height"] / 2, 4)),
                },
            )
    time.sleep(0.12)


def test_g_play_is_visible_without_hover_and_at_least_44px_at_390x844(phone, browser):
    """(g) at 390x844 the button is visible without hover and is at least 44 px."""
    assert _plant_assistant(browser) == "planted"
    assert _wait_selector(browser, PLAY, timeout=2.0), "Play is missing on the phone assistant row"
    assert _displayed(browser, PLAY), "Play is not visible without hover at 390x844"
    rect = _rect(browser, PLAY)
    assert rect, "Play has no box"
    assert rect["width"] >= TAP_MIN - 1, "Play width is %s px" % rect["width"]
    assert rect["height"] >= TAP_MIN - 1, "Play height is %s px" % rect["height"]
    disabled = browser.eval("document.querySelector(%s).disabled" % json.dumps(PLAY))
    title = browser.eval("document.querySelector(%s).getAttribute('title')" % json.dumps(PLAY))
    if disabled:
        assert title == "Read aloud is not available in this browser."


def test_desktop_1280_play_is_the_only_new_hover_button(browser, server):
    """Desktop 1280 unchanged except the new button: hover-only, 28px."""
    _load(browser, server, DESKTOP, mobile=False)
    assert browser.eval("document.body.getAttribute('data-shell')") != "phone"
    assert _plant_assistant(browser) == "planted"
    assert _wait_selector(browser, PLAY, timeout=2.0), "Play did not register on desktop"
    row = '.chat-turn[data-role="assistant"] .hr-msg-actions'
    assert not _displayed(browser, row), "desktop Play is visible without hover"
    _force_hover(browser, '.chat-turn[data-role="assistant"]', True)
    assert _displayed(browser, PLAY), "hovered desktop Play stayed hidden"
    rect = _rect(browser, PLAY)
    assert rect, "hovered Play has no box"
    assert DESKTOP_BTN - 1 <= rect["width"] <= DESKTOP_BTN + 1, "desktop Play width is %s" % rect["width"]
    assert DESKTOP_BTN - 1 <= rect["height"] <= DESKTOP_BTN + 1, "desktop Play height is %s" % rect["height"]


def _hook_speech(browser):
    return browser.eval(
        """(function(){
          if (!window.speechSynthesis || window.__hrRa5Hooked) return 'ready';
          window.__hrRa5Hooked = true;
          window.__hrRa5Spoken = [];
          var origSpeak = window.speechSynthesis.speak.bind(window.speechSynthesis);
          window.speechSynthesis.speak = function(u){
            window.__hrRa5Spoken.push({
              text: String(u && u.text || ''),
              rate: u && u.rate,
              pitch: u && u.pitch,
              volume: u && u.volume,
              voiceURI: u && u.voice && (u.voice.voiceURI || u.voice.name) || null,
              lang: u && u.lang || ''
            });
            try { return origSpeak(u); } catch (e) { return undefined; }
          };
          return 'hooked';
        })()"""
    )


def _spoken(browser):
    raw = browser.eval("JSON.stringify(window.__hrRa5Spoken || [])")
    return json.loads(raw) if raw else []


def _open_speech_controls(browser):
    # Prefer Model sheet Speech group on phone; fall back to fillControls host.
    browser.eval(
        """(function(){
          if (window.PhoneShell && window.PhoneShell.openSheet) {
            try { window.PhoneShell.openSheet('model'); } catch (e) {}
          }
          if (window.ReadAloud && window.ReadAloud.mountModelSheet) {
            window.ReadAloud.mountModelSheet();
          }
          return !!document.getElementById('hr-readaloud-speech');
        })()"""
    )
    assert _wait_selector(browser, "#hr-readaloud-speech", timeout=5.0), "Speech group missing"


def test_the_test_server_has_no_pc_voice_so_the_device_voice_reads(phone, browser):
    """The speech tests below watch the DEVICE voice. A PC with the PC voice set
    up (localvoice) reads with that instead, so the harness server must never
    see this PC's own install -- the nightly of 2026-10-09 went red on exactly
    that. The page's own choice is asserted, not just the server's report."""
    status = json.loads(browser.eval(
        "(function(){var x=new XMLHttpRequest();x.open('GET','/api/localvoice',false);"
        "x.send();return x.responseText;})()"))
    assert status.get("engine_found") is False and status.get("ready_here") is False, status
    browser.wait_for("window.PcVoice && typeof window.PcVoice.activeEngine === 'function'", timeout=10)
    assert browser.eval("window.PcVoice.activeEngine()") == "browser"


def test_phone_changed_pitch_and_speed_reach_next_utterance(phone, browser):
    """Decision 11: at 390x844 changed pitch and speed reach the next utterance."""
    assert _plant_assistant(browser) == "planted"
    assert _hook_speech(browser) in ("hooked", "ready")
    browser.eval(
        """(function(){
          if (window.ReadAloudSettings && window.ReadAloudSettings.set) {
            window.ReadAloudSettings.set({ rate: 1, pitch: 1 });
          }
          var turn = document.querySelector('.chat-turn[data-role="assistant"]');
          if (turn && window.ReadAloud) window.ReadAloud.play(turn);
          return (window.__hrRa5Spoken || []).length;
        })()"""
    )
    time.sleep(0.15)
    first = _spoken(browser)
    assert first, "first utterance missing"
    assert abs(float(first[-1]["rate"]) - 1.0) < 0.01
    assert abs(float(first[-1]["pitch"]) - 1.0) < 0.01
    browser.eval(
        """(function(){
          if (window.ReadAloud && window.ReadAloud.stop) window.ReadAloud.stop();
          if (window.speechSynthesis && window.speechSynthesis.cancel) window.speechSynthesis.cancel();
          window.ReadAloudSettings.set({ rate: 1.5, pitch: 1.7 });
          var turn = document.querySelector('.chat-turn[data-role="assistant"]');
          window.ReadAloud.play(turn);
          return true;
        })()"""
    )
    time.sleep(0.15)
    spoken = _spoken(browser)
    assert len(spoken) >= 2, "second utterance missing: %s" % spoken
    last = spoken[-1]
    assert abs(float(last["rate"]) - 1.5) < 0.01, "speed did not reach next utterance: %s" % last
    assert abs(float(last["pitch"]) - 1.7) < 0.01, "pitch did not reach next utterance: %s" % last


def test_phone_play_speaks_reply_not_preview_sentence(phone, browser):
    """Play speaks the reply, never the preview sentence (decision 5)."""
    assert _plant_assistant(browser) == "planted"
    assert _hook_speech(browser) in ("hooked", "ready")
    browser.eval("window.__hrRa5Spoken = []")
    _open_speech_controls(browser)
    browser.eval(
        """(function(){
          if (window.ReadAloud && window.ReadAloud.preview) window.ReadAloud.preview();
          return (window.__hrRa5Spoken || []).map(function(x){return x.text;});
        })()"""
    )
    time.sleep(0.1)
    preview_texts = [x["text"] for x in _spoken(browser)]
    assert preview_texts, "preview did not speak"
    assert any("current voice will sound" in t for t in preview_texts)
    before = len(_spoken(browser))
    browser.eval(
        """(function(){
          var turn = document.querySelector('.chat-turn[data-role="assistant"]');
          if (window.ReadAloud) window.ReadAloud.play(turn);
          return true;
        })()"""
    )
    time.sleep(0.15)
    spoken = _spoken(browser)
    assert len(spoken) > before, "Play did not speak after preview"
    last = spoken[-1]["text"]
    assert "current voice will sound" not in last, "Play spoke preview sentence: %s" % last
    assert "sky is blue" in last.lower() or "line one" in last.lower(), "Play did not speak reply: %s" % last


def test_desktop_play_speaks_reply_not_preview_sentence(browser, server):
    """Desktop 1280: Play speaks reply, never preview sentence."""
    _load(browser, server, DESKTOP, mobile=False)
    assert _plant_assistant(browser) == "planted"
    assert _hook_speech(browser) in ("hooked", "ready")
    browser.eval("window.__hrRa5Spoken = []")
    browser.eval(
        """(function(){
          if (window.ReadAloud && window.ReadAloud.preview) window.ReadAloud.preview();
          var turn = document.querySelector('.chat-turn[data-role="assistant"]');
          if (window.ReadAloud) window.ReadAloud.play(turn);
          return (window.__hrRa5Spoken || []).map(function(x){return x.text;});
        })()"""
    )
    time.sleep(0.2)
    spoken = _spoken(browser)
    assert spoken, "no speech captured"
    last = spoken[-1]["text"]
    assert "current voice will sound" not in last, "desktop Play spoke preview: %s" % last



# --- readaloud-5 CDP: preview vs reply + phone pitch/speed -----------------

def _diag_boxes(browser):
    raw = browser.eval(
        """(function(){
          var group = document.getElementById('hr-readaloud-speech');
          var diag = document.getElementById('hr-readaloud-diagnostics')
            || document.querySelector('.hr-speech-diagnostics');
          if (!group || !diag) return null;
          var g = group.getBoundingClientRect();
          var d = diag.getBoundingClientRect();
          return JSON.stringify({
            group: {left:g.left, top:g.top, right:g.right, bottom:g.bottom, width:g.width, height:g.height},
            diag: {left:d.left, top:d.top, right:d.right, bottom:d.bottom, width:d.width, height:d.height},
            text: String(diag.textContent || '')
          });
        })()"""
    )
    return json.loads(raw) if raw else None


def _assert_diag_inside(boxes, label):
    assert boxes, "diagnostics boxes missing (%s)" % label
    g = boxes["group"]
    d = boxes["diag"]
    # 1px tolerance for subpixel layout
    assert d["left"] >= g["left"] - 1, "%s diag left overflow: %s vs %s" % (label, d, g)
    assert d["right"] <= g["right"] + 1, "%s diag right overflow: %s vs %s" % (label, d, g)
    assert d["top"] >= g["top"] - 1, "%s diag top overflow: %s vs %s" % (label, d, g)
    assert d["bottom"] <= g["bottom"] + 1, "%s diag bottom overflow: %s vs %s" % (label, d, g)


def test_phone_diagnostics_contained_at_390x844(phone, browser):
    """readaloud-6 D4: diagnostics line stays inside its container at 390x844."""
    assert _plant_assistant(browser) == "planted"
    _open_speech_controls(browser)
    # Force a long diagnostics string like the LA screenshot.
    browser.eval(
        """(function(){
          var diag = document.getElementById('hr-readaloud-diagnostics')
            || document.querySelector('.hr-speech-diagnostics');
          if (!diag) return false;
          diag.textContent = 'Resolved voice: Spanish United States -- Google ? Language: es_US'
            + ' ? 92 voices on this device ? foreign-fallback from English (en) to Spanish (es)';
          return true;
        })()"""
    )
    before = _diag_boxes(browser)
    _assert_diag_inside(before, "before")
    # Change selection if a voice control exists, then re-check.
    browser.eval(
        """(function(){
          var sel = document.getElementById('hr-readaloud-voice');
          if (!sel || !sel.options || sel.options.length < 2) return false;
          sel.selectedIndex = Math.min(1, sel.options.length - 1);
          sel.dispatchEvent(new Event('change', { bubbles: true }));
          return true;
        })()"""
    )
    time.sleep(0.1)
    after = _diag_boxes(browser)
    _assert_diag_inside(after, "after")

