"""sf-1c -- "Add model does nothing", measured in a real browser.

Plan: docs/PLANS/done/ide-phone/2026-09-22-sf1c-add-model-does-nothing-and-the-roster-looks-bad.md

THE BUG (D1, measured on master 3d545689): the click handler ran and built
the Add form, but appended it AFTER every model card with no scroll and no
focus. With eight models the form's top sat at 11,462 px on desktop (the
settings pane ends at 719 px) and 15,666 px in the phone sheet (ends at
788 px). From the chair, nothing happened.

WHAT THIS RUNS AGAINST. The real server on an ephemeral port (never 8080),
the real index.html. The roster routes are answered in the page by
tests/settings_redesign/browser-helpers/sf1c-fake-roster.js, so no roster file is touched
and every key is "fake***000N".

The clicks are REAL pointer events at the button's on-screen centre, so a
button covered by something else, or off screen, fails here the way it fails
for a person.

Run: py -m pytest tests/test_sf1c_add_model_browser.py -v
"""

import json
import os
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
sys.path.insert(0, HERE)

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness  # noqa: E402

FAKE = os.path.join(HERE, "settings_redesign", "browser-helpers", "sf1c-fake-roster.js")
DESKTOP = (1280, 800)
PHONE = (390, 844)
TYPED_SECRET = "typed-test-value-0000-not-a-key"

pytestmark = pytest.mark.skipif(find_chrome() is None,
                                reason="no Chromium-family browser on this machine")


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


def _open_roster(browser, server, size, mobile):
    harness.load_at(browser, server.url, size, mobile=mobile)
    if mobile:
        browser.wait_for("window.PhoneShell !== undefined"
                         " && document.body.getAttribute('data-shell') === 'phone'", timeout=45)
    else:
        browser.wait_for("window.SettingsShell !== undefined && window.settingsModal !== undefined",
                         timeout=45)
    browser.set_viewport(size[0], size[1], mobile=mobile, scale_factor=1)
    if not mobile:
        # A phone test before this one left mouse-to-touch emulation on.
        browser.send("Emulation.setEmitTouchEventsForMouse", {"enabled": False})
    with open(FAKE, encoding="utf-8") as fh:
        browser.eval(fh.read())
    if mobile:
        browser.eval("window.PhoneShell.openSheet('settings');"
                     " window.SettingsPhoneSheet.showLevelB('model-providers')")
    else:
        browser.eval("window.settingsModal.open({section: 'model-providers'})")
    browser.wait_for("document.querySelectorAll('[data-roster-card]').length === 8", timeout=20)
    time.sleep(0.5)


def _real_click(browser, selector, mobile=False):
    """A real tap (phone) or pointer press and release (desktop) at the
    element's visible centre: Chrome hit-tests it like a person's.

    The person scrolls to it first: since settingslift S4 the API keys sit
    ABOVE the models ("a model cannot be added without one"), so Add a model
    is below the first screen of Model & providers. It must then be on
    screen and the thing under its own centre -- a covered button fails here
    the way it fails for a person (nightlyred 2026-10-09: this helper used to
    measure without scrolling, and pressed the backdrop below the pane)."""
    box = json.loads(browser.eval(
        "(function(){var e=document.querySelector(%s);if(!e) return 'null';"
        "e.scrollIntoView({block:'nearest', inline:'nearest'});"
        "var r=e.getBoundingClientRect();var cx=r.left+r.width/2, cy=r.top+r.height/2;"
        "var hit=document.elementFromPoint(cx, cy);"
        "return JSON.stringify({x:cx,y:cy,w:r.width,h:r.height,vw:innerWidth,vh:innerHeight,"
        "under:!!hit && (hit===e || e.contains(hit))});})()" % json.dumps(selector)))
    assert box, "nothing matches " + selector
    assert 0 <= box["x"] <= box["vw"] and 0 <= box["y"] <= box["vh"], \
        "%s is off screen: %r" % (selector, box)
    assert box["under"], "%s is covered at its centre: %r" % (selector, box)
    if mobile:
        browser.send("Input.dispatchTouchEvent", {"type": "touchStart",
                                                  "touchPoints": [{"x": box["x"], "y": box["y"], "id": 1}]})
        browser.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        return
    for kind in ("mousePressed", "mouseReleased"):
        browser.send("Input.dispatchMouseEvent", {"type": kind, "x": box["x"], "y": box["y"],
                                                  "button": "left", "clickCount": 1})


DIALOG_STATE = """(function(){
  var d = document.querySelector('[data-add-dialog]');
  if (!d) return JSON.stringify({dialog: false,
      form: !!document.querySelector('[data-add-form]'),
      focused: document.activeElement ? document.activeElement.tagName : null});
  var r = d.getBoundingClientRect();
  var cs = getComputedStyle(d);
  var p = document.querySelector('[data-add-provider]');
  var pr = p ? p.getBoundingClientRect() : null;
  var hit = pr ? document.elementFromPoint(pr.left + pr.width / 2, pr.top + pr.height / 2) : null;
  return JSON.stringify({dialog: true, open: d.open === true || d.hasAttribute('open'),
    top: r.top, bottom: r.bottom, left: r.left, right: r.right, vw: innerWidth, vh: innerHeight,
    shown: cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0 && r.height > 0,
    providerFocused: !!p && document.activeElement === p,
    providerReachable: !!hit && (hit === p || p.contains(hit))});
})()"""


def _dialog_state(browser):
    return json.loads(browser.eval(DIALOG_STATE))


@pytest.mark.parametrize("layout", ["desktop", "phone"])
def test_add_model_opens_a_dialog_on_screen_with_focus_in_it(browser, server, layout):
    size, mobile = (DESKTOP, False) if layout == "desktop" else (PHONE, True)
    _open_roster(browser, server, size, mobile)
    _real_click(browser, "[data-add-model]", mobile)
    try:
        browser.wait_for("document.querySelector('[data-add-dialog]') !== null", timeout=3)
    except Exception:
        pass
    time.sleep(0.4)
    state = _dialog_state(browser)
    assert state["dialog"], "Add model opened no dialog: %r" % state
    assert state["open"] and state["shown"], "dialog not shown: %r" % state
    assert state["top"] >= 0 and state["left"] >= 0, "dialog starts off screen: %r" % state
    assert state["bottom"] <= state["vh"] + 1 and state["right"] <= state["vw"] + 1, \
        "dialog runs off screen: %r" % state
    assert state["providerFocused"], "focus is not on the provider step: %r" % state
    assert state["providerReachable"], "the provider control is covered: %r" % state


def _set(browser, selector, value, event="change"):
    browser.eval("(function(){var e=document.querySelector(%s);e.value=%s;"
                 "e.dispatchEvent(new Event(%s,{bubbles:true}));})()"
                 % (json.dumps(selector), json.dumps(value), json.dumps(event)))


def _fake_log(browser):
    return json.loads(browser.eval("JSON.stringify(window.__sf1cFake.log)"))


def test_add_model_end_to_end_with_a_saved_key(browser, server):
    _open_roster(browser, server, DESKTOP, False)
    _real_click(browser, "[data-add-model]")
    browser.wait_for("document.querySelector('[data-add-dialog]') !== null", timeout=3)
    _set(browser, "[data-add-provider]", "openai")
    # settingslift S4: the saved keys are offered BY NAME, valued by key id
    # (never by the model that holds them, never by value)
    saved_key = "[data-add-key-select] option:not([value='']):not([value='__new__'])"
    browser.wait_for("document.querySelector(%s) !== null" % json.dumps(saved_key), timeout=5)
    labels = json.loads(browser.eval(
        "JSON.stringify([].map.call(document.querySelectorAll('[data-add-key-select] option'),"
        "function(o){return o.textContent;}))"))
    assert not any("fake***" in label for label in labels), "a key value is painted: %r" % labels
    assert "OpenAI key" in labels and "Choose a key" in labels, labels
    key_id = browser.eval("(function(){var k=document.querySelector('[data-add-key-select]');"
                          "k.value=document.querySelector(%s).value;"
                          "k.dispatchEvent(new Event('change',{bubbles:true}));return k.value;})()"
                          % json.dumps(saved_key))
    browser.wait_for("document.querySelector('[data-add-model-select] option[value=\"gpt-5.2-mini\"]') !== null",
                     timeout=5)
    _set(browser, "[data-add-model-search]", "mini", event="input")
    visible = json.loads(browser.eval(
        "JSON.stringify([].filter.call(document.querySelectorAll('[data-add-model-select] option'),"
        "function(o){return o.value && !o.hidden;}).map(function(o){return o.value;}))"))
    assert visible == ["gpt-5.2-mini"], "search did not narrow the list: %r" % visible
    _set(browser, "[data-add-model-select]", "gpt-5.2-mini")
    _set(browser, "[data-add-name]", "GPT mini", event="input")
    _real_click(browser, "[data-add-save]")
    browser.wait_for("document.querySelector('[data-add-dialog]') === null"
                     " && [].some.call(document.querySelectorAll('[data-roster-card]'),"
                     " function(c){return c.textContent.indexOf('GPT mini') !== -1;})", timeout=8)
    adds = [e for e in _fake_log(browser) if e.get("action") == "add"]
    assert adds, "nothing was saved"
    agent = adds[-1]["agent"]
    assert agent["provider"] == "openai" and agent["model"] == "gpt-5.2-mini", agent
    assert agent["name"] == "GPT mini", agent
    assert key_id and agent.get("api_key_id") == key_id, agent
    assert "api_key" not in agent, "the page sent a key value: %r" % agent
    chip = browser.eval("(function(){var c=[].filter.call(document.querySelectorAll('[data-roster-card]'),"
                        "function(c){return c.textContent.indexOf('GPT mini')!==-1;})[0];"
                        "var s=c&&c.querySelector('[data-card-chip]');return s?s.getAttribute('data-state'):null;})()")
    assert chip == "ready", chip


def test_add_model_end_to_end_with_a_typed_key_on_the_phone(browser, server):
    _open_roster(browser, server, PHONE, True)
    _real_click(browser, "[data-add-model]", True)
    browser.wait_for("document.querySelector('[data-add-dialog]') !== null", timeout=3)
    _set(browser, "[data-add-provider]", "xai")
    browser.wait_for("document.querySelector('[data-add-key-select] option[value=\"__new__\"]') !== null",
                     timeout=5)
    _set(browser, "[data-add-key-select]", "__new__")
    _set(browser, "[data-add-key-name]", "Work key", event="input")
    _set(browser, "[data-add-key-value]", TYPED_SECRET, event="input")
    browser.wait_for("document.querySelector('[data-add-model-select] option[value=\"grok-4-fast\"]') !== null",
                     timeout=5)
    _set(browser, "[data-add-model-select]", "grok-4-fast")
    _real_click(browser, "[data-add-save]", True)
    browser.wait_for("document.querySelector('[data-add-dialog]') === null"
                     " && [].some.call(document.querySelectorAll('[data-roster-card]'),"
                     " function(c){return c.textContent.indexOf('grok-4-fast') !== -1;})", timeout=8)
    log = _fake_log(browser)
    adds = [e["agent"] for e in log if e.get("action") == "add"]
    # settingslift S4: the key typed in the dialog is saved to the key list
    # under its name, then the ONE model added names it by id; no disabled
    # "key holder" model lands in the roster.
    assert len(adds) == 1, "expected exactly one model added, got %r" % adds
    model = adds[0]
    assert model.get("model") == "grok-4-fast" and model.get("enabled") is True, model
    keys_added = [e["key"] for e in log if e.get("action") == "key-add"]
    assert len(keys_added) == 1, keys_added
    assert keys_added[0]["name"] == "Work key" and keys_added[0]["provider"] == "xai", keys_added
    assert model.get("api_key_id") == keys_added[0]["id"], model
    assert "api_key" not in model, "the model's save carried the key value: %r" % model
    assert browser.eval("window.__sf1cFake.typedKey(%s)" % json.dumps(keys_added[0]["id"])) == TYPED_SECRET, \
        "the typed key did not reach the key list"
    chip = browser.eval("(function(){var c=document.querySelector('[data-roster-card=\"%s\"]');"
                        "var s=c&&c.querySelector('[data-card-chip]');return s?s.getAttribute('data-state'):null;})()"
                        % model["id"])
    assert chip == "ready", chip
    leaked = browser.eval(
        "document.documentElement.outerHTML.indexOf(%s) !== -1"
        " || [].some.call(document.querySelectorAll('input'), function(i){return i.value === %s;})"
        % (json.dumps(TYPED_SECRET), json.dumps(TYPED_SECRET)))
    assert leaked is False, "the typed key is still in the page"
