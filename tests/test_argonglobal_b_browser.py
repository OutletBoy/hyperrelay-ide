"""argonglobal slice B -- the Google Cloud project on Vertex models, walked in a
real browser.

Plan: docs/PLANS/rebuild-engine/2026-10-25-argonglobal-argon-on-vertex-in-the-global-region.md
(items 7-8, folds B1-B2, round 7 folds 1-4 and minors 5 and 8).

WHAT THIS RUNS AGAINST. The real server on an ephemeral port (never 8080),
the real index.html, headless Chrome (tools/cdp: no window ever appears). The
roster, key-list, share-key, probe and model-list routes are answered in the
page by tests/settings_redesign/browser-helpers/argonglobal-b-fake.js with
RECORDED probe answers, so no roster file is touched and no Google or model
call is made. The server side of every route is proved in
tests/test_argonglobal_b_settings.py.

Clicks on buttons are REAL pointer events (desktop) or touches (phone) at the
control's on-screen centre, so a covered or off-screen control fails here the
way it fails for a person. Text goes in through the input's own value and
input/blur events; the keyboard walk uses real key events.

Run: py -m pytest tests/test_argonglobal_b_browser.py -q
     (set ARGONGLOBAL_B_SHOTS=<folder> to save the screenshots)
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

FAKE = os.path.join(HERE, "settings_redesign", "browser-helpers", "argonglobal-b-fake.js")
DESKTOP = (1280, 800)
PHONE = (390, 844)
LAYOUTS = {"desktop": (DESKTOP, False), "phone": (PHONE, True)}
NUMBER_WORDS = ("Use your Google Cloud project ID (the name with letters, shown in the "
                "console's project picker), not the project number.")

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


# ------------------------------------------------------------------ helpers

def _open_roster(browser, server, layout):
    size, mobile = LAYOUTS[layout]
    harness.load_at(browser, server.url, size, mobile=mobile)
    if mobile:
        browser.wait_for("window.PhoneShell !== undefined"
                         " && document.body.getAttribute('data-shell') === 'phone'", timeout=45)
    else:
        browser.wait_for("window.SettingsShell !== undefined && window.settingsModal !== undefined",
                         timeout=45)
    browser.set_viewport(size[0], size[1], mobile=mobile, scale_factor=1)
    if not mobile:
        browser.send("Emulation.setEmitTouchEventsForMouse", {"enabled": False})
    with open(FAKE, encoding="utf-8") as fh:
        browser.eval(fh.read())
    if mobile:
        browser.eval("window.PhoneShell.openSheet('settings');"
                     " window.SettingsPhoneSheet.showLevelB('model-providers')")
    else:
        browser.eval("window.settingsModal.open({section: 'model-providers'})")
    browser.wait_for("document.querySelectorAll('[data-roster-card]').length === 3", timeout=20)
    time.sleep(0.4)
    return mobile


def _press(browser, selector, mobile=False):
    """A real tap or pointer press at the control's visible centre."""
    box = json.loads(browser.eval(
        "(function(){var e=document.querySelector(%s);if(!e) return 'null';"
        "e.scrollIntoView({block:'center', inline:'nearest'});"
        "var r=e.getBoundingClientRect();var cx=r.left+r.width/2, cy=r.top+r.height/2;"
        "var hit=document.elementFromPoint(cx, cy);"
        "return JSON.stringify({x:cx,y:cy,vw:innerWidth,vh:innerHeight,"
        "under:!!hit && (hit===e || e.contains(hit))});})()" % json.dumps(selector)))
    assert box, "nothing matches " + selector
    assert 0 <= box["x"] <= box["vw"] and 0 <= box["y"] <= box["vh"], (selector, box)
    assert box["under"], "%s is covered at its centre: %r" % (selector, box)
    if mobile:
        browser.send("Input.dispatchTouchEvent", {"type": "touchStart",
                                                  "touchPoints": [{"x": box["x"], "y": box["y"], "id": 1}]})
        browser.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        return
    for kind in ("mousePressed", "mouseReleased"):
        browser.send("Input.dispatchMouseEvent", {"type": kind, "x": box["x"], "y": box["y"],
                                                  "button": "left", "clickCount": 1})


def _set(browser, selector, value, event="change"):
    browser.eval("(function(){var e=document.querySelector(%s);e.value=%s;"
                 "e.dispatchEvent(new Event(%s,{bubbles:true}));})()"
                 % (json.dumps(selector), json.dumps(value), json.dumps(event)))


def _type_project(browser, scope, value):
    """Type into the project field, then leave it (blur), as a person does."""
    sel = scope + " [data-vertex-project]"
    browser.eval("(function(){var e=document.querySelector(%s);e.focus();e.value=%s;"
                 "e.dispatchEvent(new Event('input',{bubbles:true}));e.blur();})()"
                 % (json.dumps(sel), json.dumps(value)))


def _log(browser):
    return json.loads(browser.eval("JSON.stringify(window.__agbFake.log)"))


def _js(browser, expr):
    return json.loads(browser.eval("JSON.stringify(%s)" % expr))


FIELD_STATE = """(function(scope){
  var w = document.querySelector(scope + ' [data-vertex-project-field]');
  if (!w) return {exists: false, shown: false};
  var i = w.querySelector('[data-vertex-project]');
  var m = w.querySelector('[data-vertex-project-msg]');
  var n = w.querySelector('[data-vertex-project-note]');
  var r = w.getBoundingClientRect();
  return {exists: true, shown: !w.hidden && r.width > 0 && r.height > 0,
    value: i.value, focused: document.activeElement === i,
    invalid: i.getAttribute('aria-invalid') === 'true', state: w.getAttribute('data-state') || '',
    msg: m.hidden ? '' : m.textContent, note: n.hidden ? '' : n.textContent,
    hint: (w.querySelector('[data-vertex-project-hint]') || {}).textContent || '',
    label: (w.querySelector('label') || {}).textContent || '',
    labelFor: (w.querySelector('label') || {htmlFor: ''}).htmlFor === i.id,
    top: r.top, left: r.left, right: r.right, vw: innerWidth};
})"""


def _field(browser, scope="[data-add-dialog]"):
    return _js(browser, "(%s)(%s)" % (FIELD_STATE, json.dumps(scope)))


def _shot(browser, name):
    folder = os.environ.get("ARGONGLOBAL_B_SHOTS")
    if not folder:
        return
    os.makedirs(folder, exist_ok=True)
    time.sleep(0.3)
    browser.screenshot(os.path.join(folder, name + ".png"))


def _open_add(browser, mobile, provider="vertex"):
    _press(browser, "[data-add-model]", mobile)
    browser.wait_for("document.querySelector('[data-add-dialog]') !== null", timeout=5)
    _set(browser, "[data-add-provider]", provider)
    browser.wait_for("document.querySelector('[data-add-key-select] option[value=\"key-work\"]') !== null"
                     " || document.querySelector('[data-add-key-select] option[value=\"key-openai\"]')"
                     " !== null", timeout=5)


def _choose_key(browser, key_id):
    _set(browser, "[data-add-key-select]", key_id)


def _choose_model(browser, model_id):
    browser.wait_for("document.querySelector('[data-add-model-select] option[value=\"%s\"]') !== null"
                     % model_id, timeout=8)
    _set(browser, "[data-add-model-select]", model_id)


def _adds(browser):
    return [e["agent"] for e in _log(browser) if e.get("action") == "add"]


def _probes(browser):
    return [e["body"] for e in _log(browser) if e.get("action") == "probe"]


# ------------------------------------------------------- the add flow (B1, B2)

@pytest.mark.parametrize("layout", ["desktop", "phone"])
def test_add_a_vertex_model_asks_for_the_project_in_place_then_saves(browser, server, layout):
    mobile = _open_roster(browser, server, layout)
    _open_add(browser, mobile)
    field = _field(browser)
    assert field["shown"], "no Google Cloud project field on a Vertex model: %r" % field
    assert field["label"] == "Google Cloud project" and field["labelFor"], field
    assert "project picker" in field["hint"] and "not the number" in field["hint"], field
    assert 0 <= field["left"] and field["right"] <= field["vw"] + 1, "field runs off screen: %r" % field
    # round 7 fold 3: the project box comes BEFORE the model pick
    model_top = _js(browser, "document.querySelector('[data-add-step=\"model\"]').getBoundingClientRect().top")
    assert field["top"] < model_top, (field["top"], model_top)

    _choose_key(browser, "key-work")
    _choose_model(browser, "gemini-4-argon")
    _press(browser, "[data-add-save]", mobile)
    browser.wait_for("(function(){var m=document.querySelector('[data-add-dialog] "
                     "[data-vertex-project-msg]');return m && !m.hidden;})()", timeout=8)
    field = _field(browser)
    assert "Gemini 4 Argon runs only in Google's global region" in field["msg"], field
    assert field["state"] == "needs" and field["invalid"] and field["focused"], field
    assert _adds(browser) == [], "saved without a project"
    _shot(browser, "%s-1-needs-project" % layout)

    _type_project(browser, "[data-add-dialog]", "123456789012")
    _press(browser, "[data-add-save]", mobile)
    browser.wait_for("(function(){var m=document.querySelector('[data-add-dialog] "
                     "[data-vertex-project-msg]');return m && m.textContent.indexOf('project number')>-1;})()",
                     timeout=8)
    assert _field(browser)["msg"] == NUMBER_WORDS
    assert _adds(browser) == []
    _shot(browser, "%s-2-project-number" % layout)

    _type_project(browser, "[data-add-dialog]", "  Good-Proj-1 ")
    assert _field(browser)["value"] == "good-proj-1", "stray space and capitals not tidied"
    # the list is asked again with the typed project for the chosen key
    browser.wait_for("window.__agbFake.log.some(function(e){return e.action==='live'"
                     " && e.body.vertex_project==='good-proj-1' && e.body.api_key_id==='key-work';})",
                     timeout=8)
    browser.wait_for("(function(){var o=document.querySelector('[data-add-model-select]"
                     " option[value=\"gemini-4-argon\"]');return o && o.textContent.indexOf('Vertex')>-1;})()",
                     timeout=8)
    assert _js(browser, "document.querySelector('[data-add-model-select]').value") == "gemini-4-argon", \
        "re-listing lost the chosen model"
    _shot(browser, "%s-3-project-typed" % layout)
    _press(browser, "[data-add-save]", mobile)
    browser.wait_for("document.querySelector('[data-add-dialog]') === null", timeout=8)
    adds = _adds(browser)
    assert len(adds) == 1, adds
    agent = adds[0]
    assert agent["provider"] == "vertex", agent
    assert agent["model"] == "publishers/google/models/gemini-4-argon", agent
    assert agent["vertex_project"] == "good-proj-1" and agent["api_key_id"] == "key-work", agent
    assert "api_key" not in agent, "the page sent a key value"
    probe = _probes(browser)[-1]
    assert probe == {"api_key_id": "key-work", "model": "gemini-4-argon",
                     "vertex_project": "good-proj-1"}, probe
    toasts = _js(browser, "window.__agbFake.toasts")
    assert any("billing and quota are not checked" in t for t in toasts), toasts
    assert not any("billing" in t and "verified" in t for t in toasts), toasts
    browser.wait_for("[].some.call(document.querySelectorAll('[data-roster-card]'),"
                     "function(c){return c.textContent.indexOf('gemini-4-argon')>-1;})", timeout=8)
    _shot(browser, "%s-4-saved" % layout)


def test_switching_away_from_vertex_hides_the_project_and_never_sends_it(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    _type_project(browser, "[data-add-dialog]", "good-proj-1")
    _set(browser, "[data-add-provider]", "openai")
    browser.wait_for("document.querySelector('[data-add-key-select] option[value=\"key-openai\"]') !== null",
                     timeout=5)
    assert not _field(browser)["shown"], "project still shown for OpenAI"
    _choose_key(browser, "key-openai")
    _choose_model(browser, "gpt-5.2-mini")
    _press(browser, "[data-add-save]", mobile)
    browser.wait_for("document.querySelector('[data-add-dialog]') === null", timeout=8)
    agent = _adds(browser)[-1]
    assert agent["provider"] == "openai" and "vertex_project" not in agent, agent
    assert _probes(browser) == [], "an OpenAI save ran the Google probe"


def test_a_project_the_key_does_not_belong_to_is_named_plainly(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    _type_project(browser, "[data-add-dialog]", "wrong-proj-1")
    _choose_model(browser, "gemini-4-argon")
    _press(browser, "[data-add-save]", mobile)
    browser.wait_for("(function(){var m=document.querySelector('[data-add-dialog] "
                     "[data-vertex-project-msg]');return m && !m.hidden;})()", timeout=8)
    field = _field(browser)
    assert 'refused this key for the project "wrong-proj-1"' in field["msg"], field
    assert field["state"] == "error" and field["focused"], field
    assert _adds(browser) == []


def test_an_ai_studio_answer_is_never_saved_onto_a_vertex_model(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    _type_project(browser, "[data-add-dialog]", "studio-proj-1")
    _choose_model(browser, "gemini-4-argon")
    _press(browser, "[data-add-save]", mobile)
    browser.wait_for("(function(){var m=document.querySelector('[data-add-dialog] "
                     "[data-vertex-project-msg]');return m && !m.hidden;})()", timeout=8)
    msg = _field(browser)["msg"]
    assert "answers Google AI Studio, not Google Cloud" in msg and "AI Studio model" in msg, msg
    assert _adds(browser) == []


def test_offline_during_the_check_saves_nothing_and_says_so(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    _type_project(browser, "[data-add-dialog]", "good-proj-1")
    _choose_model(browser, "gemini-4-argon")
    browser.eval("window.__agbFake.offline = true")
    _press(browser, "[data-add-save]", mobile)
    browser.wait_for("(function(){var e=document.querySelector('[data-add-error]');"
                     "return e && !e.hidden;})()", timeout=8)
    text = _js(browser, "document.querySelector('[data-add-error]').textContent")
    assert "did not answer" in text, text
    assert _adds(browser) == []
    assert _js(browser, "document.querySelector('[data-add-save]').disabled") is False, \
        "Add model stayed disabled after the failed check"
    assert _field(browser)["value"] == "good-proj-1", "the typed project was lost"
    assert _js(browser, "document.querySelector('[data-add-model-select]').value") == "gemini-4-argon"


KEY_GONE = "That saved key is gone -- choose another key."


def _error_line(browser, selector):
    return _js(browser, "(function(){var e=document.querySelector(%s);"
                        "return e && !e.hidden ? e.textContent : '';})()" % json.dumps(selector))


@pytest.mark.parametrize("layout", ["desktop", "phone"])
def test_a_saved_key_deleted_elsewhere_is_said_in_the_dialog_line(browser, server, layout):
    """CQ fix 3: the key was deleted on another device after it was chosen.
    The dialog's error line says so plainly (never a field name, never under
    the project box), nothing is saved, and the gone key leaves the list."""
    mobile = _open_roster(browser, server, layout)
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    _type_project(browser, "[data-add-dialog]", "good-proj-1")
    _choose_model(browser, "gemini-4-argon")
    browser.eval("window.__agbFake.dropKey('key-work')")
    _press(browser, "[data-add-save]", mobile)
    browser.wait_for("(function(){var e=document.querySelector('[data-add-error]');"
                     "return e && !e.hidden;})()", timeout=8)
    assert _error_line(browser, "[data-add-error]") == KEY_GONE
    field = _field(browser)
    assert field["msg"] == "" and not field["invalid"], field
    assert _adds(browser) == []
    browser.wait_for("document.querySelector('[data-add-key-select] option[value=\"key-work\"]') === null",
                     timeout=8)
    assert field["value"] == "good-proj-1", "the typed project was lost"
    browser.eval("(function(){var e=document.querySelector('[data-add-error]');"
                 "e.scrollIntoView({block:'center'});})()")
    _shot(browser, "%s-7-saved-key-gone" % layout)


def test_edit_a_saved_key_deleted_elsewhere_is_said_in_the_panel_line(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    scope = _open_edit(browser, "vertex-argon", mobile)
    browser.eval("window.__agbFake.dropKey('key-team')")
    _type_project(browser, scope, "new-proj-2")
    _press(browser, scope + " [data-edit-save]", mobile)
    browser.wait_for("(function(){var e=document.querySelector('%s [data-edit-error]');"
                     "return e && !e.hidden;})()" % scope.replace("'", "\\'"), timeout=8)
    assert _error_line(browser, scope + " [data-edit-error]") == KEY_GONE
    field = _field(browser, scope)
    assert field["msg"] == "" and field["value"] == "new-proj-2", field
    assert not [e for e in _log(browser) if e.get("action") in ("share", "update")], _log(browser)
    browser.wait_for("document.querySelector('%s [data-edit-key-select] option[value=\"key-team\"]')"
                     " === null" % scope.replace("'", "\\'"), timeout=8)


def test_edit_a_vertex_model_with_no_key_is_told_to_choose_one(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    scope = _open_edit(browser, "vertex-old", mobile)
    browser.eval("window.__agbFake.agents.filter(function(a){return a.id==='vertex-old';})[0]"
                 ".api_key = ''")
    _type_project(browser, scope, "good-proj-1")
    _press(browser, scope + " [data-edit-save]", mobile)
    browser.wait_for("(function(){var e=document.querySelector('%s [data-edit-error]');"
                     "return e && !e.hidden;})()" % scope.replace("'", "\\'"), timeout=8)
    text = _error_line(browser, scope + " [data-edit-error]")
    assert text == "This model has no saved key -- choose a key, then save again.", text
    assert "api_key" not in text and _field(browser, scope)["msg"] == ""
    assert not [e for e in _log(browser) if e.get("action") in ("share", "update")], _log(browser)


def test_a_double_press_of_save_saves_once(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    _type_project(browser, "[data-add-dialog]", "good-proj-1")
    _choose_model(browser, "gemini-4-argon")
    browser.eval("window.__agbFake.probeDelayMs = 400")
    browser.eval("(function(){var b=document.querySelector('[data-add-save]');b.click();b.click();})()")
    browser.wait_for("document.querySelector('[data-add-dialog]') === null", timeout=8)
    assert len(_adds(browser)) == 1 and len(_probes(browser)) == 1, _log(browser)


def test_a_saved_key_brings_the_project_saved_with_it(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    _open_add(browser, mobile)
    _choose_key(browser, "key-team")
    assert _field(browser)["value"] == "old-proj-1", "the key's saved project was not offered"
    _choose_key(browser, "key-spare")
    assert _field(browser)["value"] == "", "another key's project stayed"
    _type_project(browser, "[data-add-dialog]", "mine-proj-1")
    _choose_key(browser, "key-team")
    assert _field(browser)["value"] == "mine-proj-1", "a typed project was overwritten"


def test_the_project_field_is_reached_by_keyboard(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    _open_add(browser, mobile)
    browser.eval("document.querySelector('[data-add-key-select]').focus()")
    for kind in ("keyDown", "keyUp"):
        browser.send("Input.dispatchKeyEvent", {"type": kind, "key": "Tab", "code": "Tab",
                                                "windowsVirtualKeyCode": 9})
    assert _field(browser)["focused"], "Tab from the key does not reach the project field"


def _pick_during_a_held_refresh(browser, project, model_id):
    """Type the project so the list is asked again, hold Google's answer back,
    pick ``model_id`` while it waits, then let the answer arrive and wait for
    the list to be rebuilt (the marked option is gone once it is)."""
    browser.eval("window.__agbFake.holdLive = true")
    _type_project(browser, "[data-add-dialog]", project)
    browser.wait_for("window.__agbFake.held.length > 0", timeout=8)
    browser.eval("document.querySelector('[data-add-model-select] option')"
                 ".setAttribute('data-stale', '1')")
    _set(browser, "[data-add-model-select]", model_id)
    browser.eval("window.__agbFake.releaseLive()")
    browser.wait_for("document.querySelector('[data-add-model-select] [data-stale]') === null", timeout=8)
    time.sleep(0.2)
    return _js(browser, "document.querySelector('[data-add-model-select]').value")


def test_a_pick_made_while_the_list_refreshes_is_kept(browser, server):
    """CQ fix 1: the chosen model is read AFTER the list answer lands."""
    mobile = _open_roster(browser, server, "desktop")
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    browser.wait_for("document.querySelector('[data-add-model-select] option[value=\"gemini-4-argon\"]')"
                     " !== null", timeout=8)
    # no earlier pick: the pick made while waiting is not cleared
    assert _js(browser, "document.querySelector('[data-add-model-select]').value") == ""
    assert _pick_during_a_held_refresh(browser, "good-proj-1", "gemini-3.8-flash") == "gemini-3.8-flash"
    # an earlier pick: the newer pick made while waiting is not put back
    assert _pick_during_a_held_refresh(browser, "good-proj-2", "gemini-4-argon") == "gemini-4-argon"
    _press(browser, "[data-add-save]", mobile)
    browser.wait_for("document.querySelector('[data-add-dialog]') === null", timeout=8)
    assert _adds(browser)[-1]["model"] == "publishers/google/models/gemini-4-argon"


def _live_calls(browser):
    return len([e for e in _log(browser) if e.get("action") == "live"])


def test_typing_the_project_with_a_new_key_does_not_ask_the_list_again(browser, server):
    """CQ fix 5: with "Add a new key" chosen the project is not sent with the
    list ask, so typing it must not ask Google the same question again."""
    mobile = _open_roster(browser, server, "desktop")
    _open_add(browser, mobile)
    _choose_key(browser, "__new__")
    time.sleep(1.0)
    before = _live_calls(browser)
    _type_project(browser, "[data-add-dialog]", "good-proj-1")
    time.sleep(1.4)   # well past the 600 ms pause the list waits for
    assert _live_calls(browser) == before, "typing the project asked the list again for a new key"
    # control: with a saved key chosen the typed project is sent, so it asks
    _choose_key(browser, "key-work")
    _type_project(browser, "[data-add-dialog]", "good-proj-2")
    browser.wait_for("window.__agbFake.log.some(function(e){return e.action==='live'"
                     " && e.body.vertex_project==='good-proj-2';})", timeout=8)


def test_a_model_with_no_location_saves_without_a_project(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    _choose_model(browser, "gemini-3.8-flash")
    _press(browser, "[data-add-save]", mobile)
    browser.wait_for("document.querySelector('[data-add-dialog]') === null", timeout=8)
    agent = _adds(browser)[-1]
    assert agent["provider"] == "vertex" and agent["model"] == "publishers/google/models/gemini-3.8-flash"
    assert not agent.get("vertex_project"), agent


# ------------------------------------------------ the edit view (round 7.2)

def _open_edit(browser, agent_id, mobile):
    _press(browser, "[data-roster-card=\"%s\"] .hr-roster-row-main" % agent_id, mobile)
    browser.wait_for("(function(){var d=document.querySelector('[data-card-edit-view=\"%s\"]');"
                     "return d && d.open;})()" % agent_id, timeout=5)
    browser.wait_for("document.querySelector('[data-card-edit-view=\"%s\"] [data-edit-key-select]"
                     " option[value=\"key-spare\"]') !== null" % agent_id, timeout=8)
    return "[data-card-edit-view=\"%s\"]" % agent_id


@pytest.mark.parametrize("layout", ["desktop", "phone"])
def test_edit_a_key_change_clears_the_project_unless_one_is_given(browser, server, layout):
    mobile = _open_roster(browser, server, layout)
    scope = _open_edit(browser, "vertex-argon", mobile)
    field = _field(browser, scope)
    assert field["shown"] and field["value"] == "old-proj-1", field
    _set(browser, scope + " [data-edit-key-select]", "key-spare")
    field = _field(browser, scope)
    assert "different key clears it" in field["note"] and field["value"] == "", field
    _shot(browser, "%s-5-edit-key-change" % layout)
    _press(browser, scope + " [data-edit-save]", mobile)
    browser.wait_for("(function(){var m=document.querySelector('%s [data-vertex-project-msg]');"
                     "return m && !m.hidden;})()" % scope.replace("'", "\\'"), timeout=8)
    assert "needs your Google Cloud project" in _field(browser, scope)["msg"]
    assert not [e for e in _log(browser) if e.get("action") in ("share", "update")], \
        "a change was saved while the project was missing"
    _type_project(browser, scope, "new-proj-2")
    _press(browser, scope + " [data-edit-save]", mobile)
    browser.wait_for("(function(){var d=document.querySelector('[data-card-edit-view=\"vertex-argon\"]');"
                     "return !d || !d.open;})()", timeout=8)
    writes = [e for e in _log(browser) if e.get("action") in ("share", "update")]
    assert [w["action"] for w in writes] == ["share", "update"], writes   # the key FIRST
    assert writes[0]["body"] == {"to_agent_id": "vertex-argon", "key_id": "key-spare",
                                 "vertex_project": "new-proj-2"}, writes[0]
    assert "vertex_project" not in writes[1]["agent"], writes[1]
    probe = _probes(browser)[-1]
    assert probe["api_key_id"] == "key-spare" and probe["vertex_project"] == "new-proj-2", probe
    assert probe.get("use_saved_project") is False, probe


@pytest.mark.parametrize("layout", ["desktop", "phone"])
def test_edit_same_key_type_the_project_and_save(browser, server, layout):
    """Spec fix 2: the action the LA is told to do at merge -- open the Vertex
    model, keep its key, type the project, Save. A refusal stays in place and
    saves nothing; the right project is checked (never borrowing the old one)
    and saved with the other fields, with no key change."""
    mobile = _open_roster(browser, server, layout)
    scope = _open_edit(browser, "vertex-argon", mobile)
    current = _js(browser, "document.querySelector('%s [data-edit-key-select]').value"
                  % scope.replace("'", "\\'"))
    assert current == "key-team", current
    _type_project(browser, scope, "wrong-proj-1")
    _press(browser, scope + " [data-edit-save]", mobile)
    browser.wait_for("(function(){var m=document.querySelector('%s [data-vertex-project-msg]');"
                     "return m && !m.hidden;})()" % scope.replace("'", "\\'"), timeout=8)
    field = _field(browser, scope)
    assert 'refused this key for the project "wrong-proj-1"' in field["msg"], field
    assert field["state"] == "error" and field["focused"], field
    assert not [e for e in _log(browser) if e.get("action") in ("share", "update")], _log(browser)
    _shot(browser, "%s-6-edit-same-key-refused" % layout)

    _type_project(browser, scope, "new-proj-2")
    _press(browser, scope + " [data-edit-save]", mobile)
    browser.wait_for("(function(){var d=document.querySelector('[data-card-edit-view=\"vertex-argon\"]');"
                     "return !d || !d.open;})()", timeout=8)
    probes = _probes(browser)
    assert len(probes) == 2, probes
    assert probes[-1] == {"api_key_id": "key-team", "model": "publishers/google/models/gemini-4-argon",
                          "vertex_project": "new-proj-2", "use_saved_project": False}, probes[-1]
    assert not [e for e in _log(browser) if e.get("action") == "share"], "a same-key save changed the key"
    updates = [e for e in _log(browser) if e.get("action") == "update"]
    assert len(updates) == 1 and updates[0]["agent_id"] == "vertex-argon", updates
    assert updates[0]["agent"]["vertex_project"] == "new-proj-2", updates[0]
    agent = _js(browser, "window.__agbFake.agents.filter(function(a){return a.id==='vertex-argon';})[0]")
    assert agent["vertex_project"] == "new-proj-2" and agent["api_key"] == "fake***0002", agent


def test_edit_a_failed_key_change_saves_nothing_else(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    scope = _open_edit(browser, "vertex-argon", mobile)
    browser.eval("window.__agbFake.failShare = 'The key was not changed.'")
    _set(browser, scope + " [data-edit-key-select]", "key-spare")
    _type_project(browser, scope, "new-proj-2")
    _press(browser, scope + " [data-edit-save]", mobile)
    browser.wait_for("(function(){var e=document.querySelector('%s [data-edit-error]');"
                     "return e && !e.hidden;})()" % scope.replace("'", "\\'"), timeout=8)
    assert [e for e in _log(browser) if e.get("action") == "update"] == [], \
        "the other fields were saved after the key change failed"
    assert _field(browser, scope)["value"] == "new-proj-2", "the typed project was lost"
    agent = _js(browser, "window.__agbFake.agents.filter(function(a){return a.id==='vertex-argon';})[0]")
    assert agent["vertex_project"] == "old-proj-1" and agent["api_key"] == "fake***0002", agent
    save = _js(browser, "(function(b){return {text: b.textContent, disabled: b.disabled};})"
                        "(document.querySelector(%s))" % json.dumps(scope + " [data-edit-save]"))
    assert save == {"text": "Save changes", "disabled": False}, save   # ready to try again


def test_edit_an_old_record_without_a_project_changes_nothing_when_untouched(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    scope = _open_edit(browser, "vertex-old", mobile)
    field = _field(browser, scope)
    assert field["shown"] and field["value"] == "", field
    _press(browser, scope + " [data-edit-save]", mobile)
    browser.wait_for("(function(){var d=document.querySelector('[data-card-edit-view=\"vertex-old\"]');"
                     "return !d || !d.open;})()", timeout=8)
    updates = [e for e in _log(browser) if e.get("action") == "update"]
    assert updates and "vertex_project" not in updates[-1]["agent"], updates
    assert _probes(browser) == [] and not [e for e in _log(browser) if e.get("action") == "share"]


def test_edit_a_model_that_is_not_vertex_has_no_project_field(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    _press(browser, "[data-roster-card=\"claude-sonnet\"] .hr-roster-row-main", mobile)
    browser.wait_for("(function(){var d=document.querySelector('[data-card-edit-view=\"claude-sonnet\"]');"
                     "return d && d.open;})()", timeout=5)
    assert not _field(browser, "[data-card-edit-view=\"claude-sonnet\"]")["exists"]


# ---------------------------- round 7 fold 4: a 400 is read, not thrown

def test_the_check_reads_a_400_and_only_an_unreadable_answer_is_generic(browser, server):
    """The page refuses a project number itself, so the server's 400 is
    reached directly through the module: its words come back for the field;
    only no answer or an unreadable one gives the generic message."""
    _open_roster(browser, server, "desktop")
    browser.eval("window.__agbOut = null; import('/js/components/settings/roster-vertex-project.js')"
                 ".then(function (m) { return Promise.all(["
                 " m.probeVertex({keyId: 'key-work', model: 'gemini-4-argon', project: '123456789012'}),"
                 " (window.__agbFake.garbage = true, m.probeVertex({keyId: 'key-work',"
                 "  model: 'gemini-4-argon', project: 'good-proj-1'}))]); })"
                 ".then(function (r) { window.__agbFake.garbage = false; window.__agbOut = r; })")
    browser.wait_for("window.__agbOut !== null", timeout=8)
    number, garbage = _js(browser, "window.__agbOut")
    browser.eval("window.__agbHuge = null; import('/js/components/settings/roster-vertex-project.js')"
                 ".then(function (m) { window.__agbHuge = [m.readProject({input: {value: "
                 "'a'.repeat(300)}}), m.readProject({input: {value: '  My-Proj-1 '}})]; })")
    browser.wait_for("window.__agbHuge !== null", timeout=8)
    huge, tidy = _js(browser, "window.__agbHuge")
    assert "not a Google Cloud project ID" in huge["error"], huge   # huge input refused, never sent
    assert tidy == {"value": "my-proj-1", "error": ""}, tidy
    assert number["ok"] is False and number["kind"] == "error" and number["text"] == NUMBER_WORDS, number
    # r2 3: HyperRelay did answer (a 502 page), so it is never "did not answer"
    assert garbage["ok"] is False and garbage["text"] == UNREAD % 502, garbage


# Recorded shape of agent_probe.py for a model listed in a region HyperRelay
# cannot reach: Vertex is NOT asked (status 0), the note says why.
REGION_NOTE = ("Gemini 9 Test is listed as served in a Google Cloud region HyperRelay "
               "cannot reach yet, so nothing was sent.")


def _probe_with(browser, answer, status=200):
    """The check, answered with a recorded body and status; returns what the
    page makes of it, plus ``inDialog`` (said in the dialog's line, not under
    the project)."""
    browser.eval("window.__agbFake.probeAnswer = %s; window.__agbFake.probeStatus = %d;"
                 " window.__agbOut = null;"
                 " import('/js/components/settings/roster-vertex-project.js')"
                 ".then(function (m) { return m.probeVertex({keyId: 'key-work', model: 'gemini-9-test',"
                 " project: 'good-proj-1'}).then(function (r) { r.inDialog = m.inDialog(r);"
                 " return r; }); })"
                 ".then(function (r) { window.__agbFake.probeAnswer = null;"
                 " window.__agbFake.probeStatus = 200; window.__agbOut = r; })"
                 % (json.dumps(answer), status))
    browser.wait_for("window.__agbOut !== null", timeout=8)
    return _js(browser, "window.__agbOut")


def test_a_region_hyperrelay_cannot_reach_shows_the_servers_note(browser, server):
    """CQ fix 4: the server skipped the Google Cloud check (status 0) and
    said why; the page shows that note -- never "check your connection", and
    never "this key answers AI Studio" (Vertex was not asked)."""
    _open_roster(browser, server, "desktop")
    none = _probe_with(browser, {"ai_studio_status": 403, "vertex_status": 0, "recommended": "none",
                                 "resolved_model": None, "resolved_base_url": None,
                                 "vertex_note": REGION_NOTE, "error": REGION_NOTE})
    studio = _probe_with(browser, {"ai_studio_status": 200, "vertex_status": 0,
                                   "recommended": "ai_studio", "resolved_model": "gemini-9-test",
                                   "resolved_base_url": "https://generativelanguage.googleapis.com/v1beta",
                                   "vertex_note": REGION_NOTE, "error": None})
    for r in (none, studio):
        assert r["ok"] is False and r["kind"] == "error" and r["text"] == REGION_NOTE, r
    # control: no note and no answer from Google is still the connection advice
    silent = _probe_with(browser, {"ai_studio_status": 0, "vertex_status": 0, "recommended": "none",
                                   "resolved_model": None, "resolved_base_url": None, "error": "x"})
    assert "Check your connection" in silent["text"], silent


# ------------------------------------------- fix round 2: closed mid-check

def _escape(browser):
    for kind in ("keyDown", "keyUp"):
        browser.send("Input.dispatchKeyEvent", {"type": kind, "key": "Escape", "code": "Escape",
                                                "windowsVirtualKeyCode": 27})


def _writes(browser):
    return [e for e in _log(browser) if e.get("action") in ("add", "share", "update")]


def _close_during_the_check(browser, mobile, how, close_selector, save_selector, shot=None):
    """Press Save with the check held, wait for "Checking...", close the
    dialog (Cancel, X or Escape), then let the check answer."""
    browser.eval("window.__agbFake.holdProbe = true; window.__agbFake.toasts.length = 0")
    _press(browser, save_selector, mobile)
    browser.wait_for("window.__agbFake.heldProbes.length > 0", timeout=8)
    assert _js(browser, "document.querySelector(%s).textContent" % json.dumps(save_selector)) \
        == "Checking...", "Save does not say it is checking"
    if shot:
        _shot(browser, shot)
    if how == "escape":
        _escape(browser)
    else:
        _press(browser, close_selector, mobile)
    browser.eval("window.__agbFake.releaseProbe()")
    time.sleep(1.0)   # the answer lands, and anything it would have saved goes out


def _settings_still_open(browser, mobile):
    if mobile:
        return _js(browser, "(function(){var c=document.querySelector('[data-roster-card]');"
                            "return !!c && c.getBoundingClientRect().width > 0;})()")
    return _js(browser, "!document.getElementById('settings-modal').classList.contains('hidden')")


@pytest.mark.parametrize("how, layout", [("cancel", "desktop"), ("x", "desktop"),
                                         ("escape", "desktop"), ("escape", "phone")])
def test_closing_the_add_dialog_during_the_check_saves_nothing(browser, server, how, layout):
    """CQ r2 1: a person who gives up on a slow check gets no new model.
    Escape closes the dialog only, never Settings behind it, even though
    focus fell to the page when Save was disabled."""
    mobile = _open_roster(browser, server, layout)
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    _type_project(browser, "[data-add-dialog]", "good-proj-1")
    _choose_model(browser, "gemini-4-argon")
    close = "[data-add-cancel]" if how == "cancel" else "[data-add-dialog] .hr-roster-dialog-close"
    _close_during_the_check(browser, mobile, how, close, "[data-add-save]")
    assert _js(browser, "document.querySelector('[data-add-dialog]') === null"), "the dialog stayed"
    assert _writes(browser) == [], _log(browser)
    assert _js(browser, "window.__agbFake.toasts") == [], "a success message was shown"
    assert _settings_still_open(browser, mobile), "closing the dialog closed Settings too"


@pytest.mark.parametrize("how, layout", [("cancel", "desktop"), ("escape", "desktop"),
                                         ("escape", "phone")])
def test_closing_the_edit_view_during_the_check_saves_nothing(browser, server, how, layout):
    """CQ r2 1: the edit view shows "Checking..." too, and a close while it
    checks changes neither the key nor the other fields; opened again it is
    ready to save."""
    mobile = _open_roster(browser, server, layout)
    scope = _open_edit(browser, "vertex-argon", mobile)
    _set(browser, scope + " [data-edit-key-select]", "key-spare")
    _type_project(browser, scope, "new-proj-2")
    _close_during_the_check(browser, mobile, how, scope + " .hr-roster-btn[data-edit-cancel]",
                            scope + " [data-edit-save]",
                            shot="%s-8-edit-checking" % layout if how == "escape" else None)
    assert _js(browser, "document.querySelector(%s).open" % json.dumps(scope)) is False
    assert _settings_still_open(browser, mobile), "closing the view closed Settings too"
    assert _writes(browser) == [], _log(browser)
    assert _js(browser, "window.__agbFake.toasts") == [], "a success message was shown"
    agent = _js(browser, "window.__agbFake.agents.filter(function(a){return a.id==='vertex-argon';})[0]")
    assert agent["vertex_project"] == "old-proj-1" and agent["api_key"] == "fake***0002", agent
    scope = _open_edit(browser, "vertex-argon", mobile)
    save = _js(browser, "(function(b){return {text: b.textContent, disabled: b.disabled};})"
                        "(document.querySelector(%s))" % json.dumps(scope + " [data-edit-save]"))
    assert save == {"text": "Save changes", "disabled": False}, save


# ------------------------- fix round 2 items 2, 3, 8: what each answer says

def _google(status):
    """Recorded agent_probe.py shape: Google Cloud answered ``status``."""
    return {"ai_studio_status": 403, "vertex_status": status, "recommended": "none",
            "resolved_model": None, "resolved_base_url": None, "error": "x"}


BUSY = "Google Cloud is busy or over its limit -- try again in a minute."


@pytest.mark.parametrize("status", [429, 500, 503])
def test_a_busy_google_is_never_blamed_on_the_key(browser, server, status):
    """CQ r2 2: a per-minute limit or an outage is not the key's fault."""
    _open_roster(browser, server, "desktop")
    r = _probe_with(browser, _google(status))
    assert r["ok"] is False and r["text"] == BUSY, r
    assert "key" not in r["text"], r
    assert r["inDialog"] is True, "a busy Google was put under the project field"


UNREAD = "HyperRelay could not read the answer to the check (status %d). Try again."


@pytest.mark.parametrize("status, body", [(500, {"ok": False}), (400, {"ok": False, "reason": "x"}),
                                          (200, ["not", "an", "object"])])
def test_an_answer_without_words_is_not_called_no_answer(browser, server, status, body):
    """CQ r2 3: a non-OK answer with no ``error`` (or a body that is not an
    answer at all) came FROM HyperRelay: it says it could not read it, with
    the status -- never that HyperRelay did not answer."""
    _open_roster(browser, server, "desktop")
    r = _probe_with(browser, body, status)
    assert r["ok"] is False and r["text"] == UNREAD % status, r
    assert "did not answer" not in r["text"] and r["inDialog"] is True, r


def test_closing_the_dialog_drops_a_pending_list_ask(browser, server):
    """CQ r2 4: the project's 600 ms pause is cleared when the dialog closes,
    so no model-list ask (which checks saved Vertex keys) goes out after the
    dialog is gone."""
    mobile = _open_roster(browser, server, "desktop")
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    time.sleep(1.0)
    before = _live_calls(browser)
    _type_project(browser, "[data-add-dialog]", "good-proj-1")
    _press(browser, "[data-add-cancel]", mobile)
    assert _js(browser, "document.querySelector('[data-add-dialog]') === null")
    time.sleep(1.4)   # well past the 600 ms pause
    assert _live_calls(browser) == before, "a list ask went out after the dialog closed"
    # control: left open, the same typing asks once the pause is over
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    _type_project(browser, "[data-add-dialog]", "good-proj-2")
    browser.wait_for("window.__agbFake.log.some(function(e){return e.action==='live'"
                     " && e.body.vertex_project==='good-proj-2';})", timeout=8)


# --------------------- fix round 2 item 5: a refresh keeps a typed model id

LIST_STATE = """(function(){
  var d = document.querySelector('[data-add-dialog]');
  var sel = d.querySelector('[data-add-model-select]');
  var free = d.querySelectorAll('[data-model-free-text]');
  return {free: free.length, typed: free.length ? free[0].value : null, value: sel.value,
    options: Array.prototype.map.call(sel.options, function(o){return o.value;})};
})()"""


def _relist_with_project(browser, project):
    """Type the project (the list is asked again after its pause) and wait
    until that answer has been painted."""
    _type_project(browser, "[data-add-dialog]", project)
    browser.wait_for("window.__agbFake.log.some(function(e){return e.action==='live'"
                     " && e.body.vertex_project===%s;})" % json.dumps(project), timeout=8)
    time.sleep(0.5)
    return _js(browser, LIST_STATE)


def _type_model_id(browser, model_id):
    browser.wait_for("document.querySelector('[data-model-free-text]') !== null", timeout=8)
    _set(browser, "[data-model-free-text]", model_id, event="input")


def test_a_refresh_keeps_a_model_id_typed_in_the_fallback(browser, server):
    """CQ r2 5: nothing is listed, so the person types the model id; typing
    the project then asks the list again -- the typed id stays, alone."""
    mobile = _open_roster(browser, server, "desktop")
    browser.eval("window.__agbFake.noModels = true")
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    _type_model_id(browser, "my-model-1")
    state = _relist_with_project(browser, "good-proj-1")
    assert state["free"] == 1 and state["typed"] == "my-model-1", state
    assert state["options"] == [""], state
    # the list now answers: the typed id is kept as the pick, marked unverified
    browser.eval("window.__agbFake.noModels = false")
    state = _relist_with_project(browser, "good-proj-2")
    assert state["value"] == "my-model-1" and state["free"] == 0, state
    label = _js(browser, "document.querySelector('[data-add-model-select]').selectedOptions[0].textContent")
    assert "typed, not verified" in label, label
    _press(browser, "[data-add-save]", mobile)
    browser.wait_for("document.querySelector('[data-add-dialog]') === null", timeout=8)
    assert _adds(browser)[-1]["model"].endswith("my-model-1"), _adds(browser)[-1]
    browser.eval("window.__agbFake.noModels = false")


def test_a_typed_model_id_the_list_now_has_is_picked(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    browser.eval("window.__agbFake.noModels = true")
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    _type_model_id(browser, "gemini-4-argon")
    browser.eval("window.__agbFake.noModels = false")
    state = _relist_with_project(browser, "good-proj-1")
    assert state["value"] == "gemini-4-argon" and state["free"] == 0, state
    assert state["options"].count("gemini-4-argon") == 1, state


def test_an_empty_refresh_leaves_no_old_options_beside_the_fallback(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    _choose_model(browser, "gemini-3.8-flash")
    browser.eval("window.__agbFake.noModels = true")
    state = _relist_with_project(browser, "good-proj-1")
    browser.eval("window.__agbFake.noModels = false")
    assert state["options"] == [""] and state["free"] == 1, state
    # the pick is not lost: it waits in the model-id box, unverified now
    assert state["typed"] == "gemini-3.8-flash", state
    notes =_js(browser, "document.querySelectorAll('[data-add-dialog] [data-model-list-note]').length")
    assert notes == 0, "an old list note stayed beside the fallback"


# ------------------- fix round 2 item 8 (spec nits 2-3): the untested branches

def test_a_double_press_of_the_edit_views_save_saves_once(browser, server):
    mobile = _open_roster(browser, server, "desktop")
    scope = _open_edit(browser, "vertex-argon", mobile)
    _type_project(browser, scope, "new-proj-2")
    browser.eval("window.__agbFake.probeDelayMs = 400")
    browser.eval("(function(){var b=document.querySelector(%s);b.click();b.click();})()"
                 % json.dumps(scope + " [data-edit-save]"))
    browser.wait_for("!document.querySelector(%s).open" % json.dumps(scope), timeout=8)
    time.sleep(0.6)
    browser.eval("window.__agbFake.probeDelayMs = 0")
    updates = [e for e in _log(browser) if e.get("action") == "update"]
    assert len(updates) == 1 and len(_probes(browser)) == 1, _log(browser)


def test_google_finding_no_such_model_in_the_project_is_said_plainly(browser, server):
    _open_roster(browser, server, "desktop")
    r = _probe_with(browser, _google(404))
    assert r["ok"] is False and r["kind"] == "error" and r["inDialog"] is False, r
    assert r["text"] == ('Google Cloud could not find this model in the project "good-proj-1". Check '
                         'that the Vertex AI API is turned on in that project, or pick another model.'), r


@pytest.mark.parametrize("status", [400, 401])
def test_any_other_refusal_names_googles_answer(browser, server, status):
    _open_roster(browser, server, "desktop")
    r = _probe_with(browser, _google(status))
    assert r["ok"] is False and r["kind"] == "error" and r["inDialog"] is False, r
    assert r["text"] == ("Google Cloud did not accept this key (it answered %d). Check the key and "
                         "the project, then try again." % status), r



@pytest.mark.parametrize("layout", ["desktop", "phone"])
def test_a_busy_google_is_said_in_the_dialog_line_and_saves_nothing(browser, server, layout):
    """CQ r2 2 walked in the dialog: the busy words show in the error line,
    the project field stays clean, nothing is saved, and Add model is ready
    to press again."""
    mobile = _open_roster(browser, server, layout)
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    _relist_with_project(browser, "good-proj-1")   # the list as a person sees it then
    _choose_model(browser, "gemini-4-argon")
    browser.eval("window.__agbFake.probeAnswer = %s" % json.dumps(_google(429)))
    _press(browser, "[data-add-save]", mobile)
    browser.wait_for("(function(){var e=document.querySelector('[data-add-error]');"
                     "return e && !e.hidden;})()", timeout=8)
    browser.eval("window.__agbFake.probeAnswer = null")
    assert _error_line(browser, "[data-add-error]") == BUSY
    field = _field(browser)
    assert field["msg"] == "" and not field["invalid"] and field["value"] == "good-proj-1", field
    assert _adds(browser) == []
    save = _js(browser, "(function(b){return {text: b.textContent, disabled: b.disabled};})"
                        "(document.querySelector('[data-add-save]'))")
    assert save == {"text": "Add model", "disabled": False}, save
    browser.eval("document.querySelector('[data-add-error]').scrollIntoView({block:'center'})")
    _shot(browser, "%s-9-google-busy" % layout)



def test_a_closed_edit_save_never_finishes_after_a_new_one(browser, server):
    """CQ r2 1, the race: close during the check, open the view again and
    save; when both checks answer, only the NEW save writes -- one key change
    and one update, never two."""
    mobile = _open_roster(browser, server, "desktop")
    scope = _open_edit(browser, "vertex-argon", mobile)
    _set(browser, scope + " [data-edit-key-select]", "key-spare")
    _type_project(browser, scope, "new-proj-2")
    browser.eval("window.__agbFake.holdProbe = true")
    _press(browser, scope + " [data-edit-save]", mobile)
    browser.wait_for("window.__agbFake.heldProbes.length === 1", timeout=8)
    _press(browser, scope + " .hr-roster-btn[data-edit-cancel]", mobile)
    scope = _open_edit(browser, "vertex-argon", mobile)
    _set(browser, scope + " [data-edit-key-select]", "key-spare")
    _type_project(browser, scope, "new-proj-3")
    browser.eval("window.__agbFake.holdProbe = true")
    _press(browser, scope + " [data-edit-save]", mobile)
    browser.wait_for("window.__agbFake.heldProbes.length === 2", timeout=8)
    browser.eval("window.__agbFake.releaseProbe()")
    browser.wait_for("!document.querySelector(%s).open" % json.dumps(scope), timeout=8)
    time.sleep(0.6)
    writes = _writes(browser)
    assert [w["action"] for w in writes] == ["share", "update"], writes
    assert writes[0]["body"]["vertex_project"] == "new-proj-3", writes[0]


def test_a_dialog_taken_off_the_page_during_the_check_saves_nothing(browser, server):
    """CQ r2 1: a dialog removed without a close (a re-drawn page) stops its
    save the same way."""
    mobile = _open_roster(browser, server, "desktop")
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    _type_project(browser, "[data-add-dialog]", "good-proj-1")
    _choose_model(browser, "gemini-4-argon")
    browser.eval("window.__agbFake.holdProbe = true; window.__agbFake.toasts.length = 0")
    _press(browser, "[data-add-save]", mobile)
    browser.wait_for("window.__agbFake.heldProbes.length > 0", timeout=8)
    browser.eval("document.querySelector('[data-add-dialog]').remove()")
    browser.eval("window.__agbFake.releaseProbe()")
    time.sleep(1.0)
    assert _writes(browser) == [] and _js(browser, "window.__agbFake.toasts") == [], _log(browser)


# ------------- fix round 3 item 1: after a key change the view holds the server's project

def _server_agent(browser, agent_id):
    return _js(browser, "window.__agbFake.agents.filter(function(a){return a.id===%s;})[0]"
               % json.dumps(agent_id))


def _reopened_holds_the_servers_project(browser, mobile, project, retype):
    """Open the view again: the field shows ``project`` (what the server now
    holds) and no key-change note; then typing ``retype`` and saving checks
    and saves it, with no second key change."""
    scope = _open_edit(browser, "vertex-argon", mobile)
    field = _field(browser, scope)
    assert field["value"] == project, ("the view shows a project the server no longer holds", field)
    assert field["note"] == "", field
    assert _js(browser, "document.querySelector(%s).getAttribute('data-current-key')"
               % json.dumps(scope + " [data-edit-key-select]")) == "key-spare"
    before = len(_log(browser))
    _type_project(browser, scope, retype)
    _press(browser, scope + " [data-edit-save]", mobile)
    browser.wait_for("!document.querySelector(%s).open" % json.dumps(scope), timeout=8)
    after = _log(browser)[before:]
    probes = [e["body"] for e in after if e.get("action") == "probe"]
    assert len(probes) == 1 and probes[0]["vertex_project"] == retype, after
    assert probes[0]["api_key_id"] == "key-spare", probes[0]
    assert not [e for e in after if e.get("action") == "share"], "the key was changed a second time"
    updates = [e for e in after if e.get("action") == "update"]
    assert len(updates) == 1 and updates[0]["agent"].get("vertex_project") == retype, updates
    assert _server_agent(browser, "vertex-argon")["vertex_project"] == retype


@pytest.mark.parametrize("layout", ["desktop", "phone"])
def test_closing_during_the_key_change_then_reopening_shows_the_servers_project(
        browser, server, layout):
    """CQ r3 1 path A: the key change went through while the view was being
    closed; opened again, the field shows the project the server now holds,
    and a different project typed then is a change that is sent."""
    mobile = _open_roster(browser, server, layout)
    scope = _open_edit(browser, "vertex-argon", mobile)
    _set(browser, scope + " [data-edit-key-select]", "key-spare")
    _type_project(browser, scope, "new-proj-2")
    browser.eval("window.__agbFake.holdShare = true")
    _press(browser, scope + " [data-edit-save]", mobile)
    browser.wait_for("window.__agbFake.heldShares.length === 1", timeout=8)
    _press(browser, scope + " .hr-roster-btn[data-edit-cancel]", mobile)
    browser.eval("window.__agbFake.releaseShare()")
    time.sleep(0.8)
    assert not [e for e in _log(browser) if e.get("action") == "update"], "saved behind the close"
    agent = _server_agent(browser, "vertex-argon")
    assert agent["api_key"] == "fake***0005" and agent["vertex_project"] == "new-proj-2", agent
    _reopened_holds_the_servers_project(browser, mobile, "new-proj-2", "other-proj-3")


@pytest.mark.parametrize("layout", ["desktop", "phone"])
def test_a_failed_update_after_the_key_change_then_reopening_shows_the_servers_project(
        browser, server, layout):
    """CQ r3 1 path B: the key changed but the update failed, and the person
    closes the view. Opened again it shows the server's project -- and typing
    the OLD project, which the server no longer holds, is sent, never taken
    as "unchanged"."""
    mobile = _open_roster(browser, server, layout)
    scope = _open_edit(browser, "vertex-argon", mobile)
    _set(browser, scope + " [data-edit-key-select]", "key-spare")
    _type_project(browser, scope, "new-proj-2")
    browser.eval("window.__agbFake.failUpdate = true")
    _press(browser, scope + " [data-edit-save]", mobile)
    browser.wait_for("(function(){var e=document.querySelector(%s);return e && !e.hidden;})()"
                     % json.dumps(scope + " [data-edit-error]"), timeout=8)
    assert "The key was changed, but the other changes were not saved" in _js(
        browser, "document.querySelector(%s).textContent" % json.dumps(scope + " [data-edit-error]"))
    assert _field(browser, scope)["note"] == "", "the view still says a different key clears it"
    browser.eval("document.querySelector(%s).scrollIntoView({block:'center'})"
                 % json.dumps(scope + " [data-edit-error]"))
    _shot(browser, "%s-r3-1-key-changed-update-failed" % layout)
    browser.eval("window.__agbFake.failUpdate = false")
    _press(browser, scope + " .hr-roster-btn[data-edit-cancel]", mobile)
    agent = _server_agent(browser, "vertex-argon")
    assert agent["api_key"] == "fake***0005" and agent["vertex_project"] == "new-proj-2", agent
    _reopened_holds_the_servers_project(browser, mobile, "new-proj-2", "old-proj-1")


# ------ fix round 3 item 2: a save decides from the model it is saving, not the dropdown now

def _save_with_a_held_new_key(browser, mobile, switch_to):
    """Type a new key, press Save, and change the provider dropdown while
    the key is being saved; then let the key save answer."""
    _choose_key(browser, "__new__")
    _set(browser, "[data-add-key-value]", "fake-typed-key-value", "input")
    _set(browser, "[data-add-key-name]", "Typed", "input")
    browser.eval("window.__agbFake.holdKeyAdd = true; window.__agbFake.toasts.length = 0")
    before = len(_log(browser))
    _press(browser, "[data-add-save]", mobile)
    browser.wait_for("window.__agbFake.heldKeyAdds.length === 1", timeout=8)
    _set(browser, "[data-add-provider]", switch_to)
    browser.eval("window.__agbFake.releaseKeyAdd()")
    browser.wait_for("document.querySelector('[data-add-dialog]') === null", timeout=8)
    return _log(browser)[before:]


@pytest.mark.parametrize("layout", ["desktop", "phone"])
def test_a_vertex_model_is_still_checked_when_the_provider_changes_mid_save(
        browser, server, layout):
    """CQ r3 2: switching the dropdown away from Vertex while a typed key
    saves never saves a Vertex model unchecked or without its project."""
    mobile = _open_roster(browser, server, layout)
    _open_add(browser, mobile)
    _type_project(browser, "[data-add-dialog]", "good-proj-1")
    _choose_model(browser, "gemini-4-argon")
    after = _save_with_a_held_new_key(browser, mobile, "openai")
    probes = [e["body"] for e in after if e.get("action") == "probe"]
    assert len(probes) == 1, ("the Vertex model was saved without its check", after)
    assert probes[0]["vertex_project"] == "good-proj-1", probes[0]
    assert probes[0]["api_key_id"].startswith("key-new-"), probes[0]
    added = [e["agent"] for e in after if e.get("action") == "add"]
    assert len(added) == 1, after
    assert added[0]["provider"] == "vertex", added[0]
    assert added[0]["model"] == "publishers/google/models/gemini-4-argon", added[0]
    assert added[0]["vertex_project"] == "good-proj-1", added[0]


@pytest.mark.parametrize("layout", ["desktop", "phone"])
def test_a_model_that_is_not_vertex_is_not_checked_when_switched_to_vertex_mid_save(
        browser, server, layout):
    """CQ r3 2, the other way: a model started as another provider is never
    checked as Vertex nor rewritten to a Google model address."""
    mobile = _open_roster(browser, server, layout)
    _open_add(browser, mobile, provider="openai")
    _choose_model(browser, "gpt-5.2")
    after = _save_with_a_held_new_key(browser, mobile, "vertex")
    assert not [e for e in after if e.get("action") == "probe"], after
    added = [e["agent"] for e in after if e.get("action") == "add"]
    assert len(added) == 1, after
    assert added[0]["provider"] == "openai" and added[0]["model"] == "gpt-5.2", added[0]
    assert "vertex_project" not in added[0], added[0]


def test_a_refusal_after_switching_away_is_said_in_the_dialog_line(browser, server):
    """CQ r3 2: the project field is hidden once the dropdown left Vertex,
    so the check's "needs your project" answer is said in the dialog's
    error line, and nothing is added."""
    mobile = _open_roster(browser, server, "desktop")
    _open_add(browser, mobile)
    _choose_model(browser, "gemini-4-argon")
    _choose_key(browser, "__new__")
    _set(browser, "[data-add-key-value]", "fake-typed-key-value", "input")
    _set(browser, "[data-add-key-name]", "Typed", "input")
    browser.eval("window.__agbFake.holdKeyAdd = true")
    _press(browser, "[data-add-save]", mobile)
    browser.wait_for("window.__agbFake.heldKeyAdds.length === 1", timeout=8)
    _set(browser, "[data-add-provider]", "openai")
    browser.eval("window.__agbFake.releaseKeyAdd()")
    browser.wait_for("(function(){var e=document.querySelector('[data-add-error]');"
                     "return e && !e.hidden;})()", timeout=8)
    assert "needs your Google Cloud project" in _error_line(browser, "[data-add-error]")
    assert not _field(browser)["shown"], "the hidden project field took the message"
    assert _adds(browser) == [], _log(browser)


# ------------- fix round 3 item 3: a failed refresh never keeps a pick it could not re-list

def _note(browser):
    return _js(browser, "(function(){var n=document.querySelector('[data-add-dialog] [data-model-list-note]');"
                        "return n ? {state: n.getAttribute('data-model-list-note'), text: n.textContent}"
                        " : null;})()")


@pytest.mark.parametrize("layout", ["desktop", "phone"])
def test_a_failed_refresh_clears_a_pick_from_the_old_list(browser, server, layout):
    """CQ r3 nit 1: the project changed and the list could not be asked
    again, so the model picked from the old list is cleared and the note
    says to choose again; a refresh that answers keeps the person's pick."""
    mobile = _open_roster(browser, server, layout)
    _open_add(browser, mobile)
    _choose_key(browser, "key-work")
    _type_project(browser, "[data-add-dialog]", "good-proj-1")
    browser.wait_for("(function(){var o=document.querySelector('[data-add-model-select]"
                     " option[value=\"gemini-4-argon\"]');return !!o && !!o.getAttribute('data-sources');})()",
                     timeout=8)
    _set(browser, "[data-add-model-select]", "gemini-4-argon")
    browser.eval("window.__agbFake.failLive = true")
    _type_project(browser, "[data-add-dialog]", "good-proj-2")
    browser.wait_for("(function(){var n=document.querySelector('[data-add-dialog] [data-model-list-note]');"
                     "return !!n && n.getAttribute('data-model-list-note') === 'failed';})()", timeout=8)
    assert _js(browser, "document.querySelector('[data-add-model-select]').value") == "", \
        "a model never re-listed for this project is still picked"
    note = _note(browser)
    assert "Choose the model again" in note["text"], note
    _shot(browser, "%s-r3-3-refresh-failed" % layout)
    # Save with nothing picked asks for a model, and saves nothing
    _press(browser, "[data-add-save]", mobile)
    assert "Choose a provider and a model first." in _error_line(browser, "[data-add-error]")
    assert _adds(browser) == [] and _probes(browser) == []
    # the list answers again: the person picks, and a good refresh keeps it
    browser.eval("window.__agbFake.failLive = false")
    _type_project(browser, "[data-add-dialog]", "good-proj-3")
    browser.wait_for("(function(){var n=document.querySelector('[data-add-dialog] [data-model-list-note]');"
                     "return !!n && n.getAttribute('data-model-list-note') === 'live';})()", timeout=8)
    assert "Choose the model again" not in _note(browser)["text"]
    _set(browser, "[data-add-model-select]", "gemini-4-argon")
    _type_project(browser, "[data-add-dialog]", "good-proj-4")
    browser.wait_for("window.__agbFake.log.some(function(e){return e.action==='live'"
                     " && e.body.vertex_project==='good-proj-4';})", timeout=8)
    time.sleep(0.4)
    assert _js(browser, "document.querySelector('[data-add-model-select]').value") == "gemini-4-argon"
