"""settingslift S6 -- Behaviour & permissions and Advanced, drawn as C4 rows.

Spec: docs/superpowers/audits/2026-09-22/settingslift/spec.md (S6 row of
"## Slices", C4, C9, C15, "## Revision 2"). Plan and rulings:
docs/PLANS/ide-phone/2026-09-22-settingslift-build-the-eight-slices.md
(settingssave rulings 1, 2 and 7; the S6 census build input; GROK-2's panel
defects marked S6; the S2 gate-read note on the custom-instructions panel).

Every check drives the real page against the real server (a port this PC
hands out) with real mouse, touch and keyboard input, and reads the result
back from the server's own route. Two responses are answered by the test,
and each says so where it happens: the web-search delegate list and the
skill-scan provider list, because a fresh project has no models that could
fill them, so a filled dropdown needs a list the test controls.
"""
import json
import os
import re
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(HERE)
REPO = os.path.dirname(TESTS)
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, TESTS)
sys.path.insert(0, HERE)

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402
import test_row_states as rs                 # noqa: E402  (helpers only; its tests are not re-collected)

TIMEOUTS_URL = "/api/engine-rebuild/tool-timeouts"
A3_URL = "/api/engine-rebuild/a3-config"

# The files S6 touches whose colour classes the spec's done-test counts
# (spec "## Slices" S6 row, widened to every product file this slice edits).
S6_FILES = [
    "js/components/settings-tabs/a3-overseer-settings.js",
    "js/components/settings-tabs/security-tab.js",
    "js/components/settings-tabs/roles-editor.js",
    "js/components/settings-tabs/tool-timeout-settings.js",
    "js/components/settings-tabs/presets-tab.js",
    "js/components/settings/settings-registry.js",
    "js/components/settings/settings-descriptors.js",
    "js/components/settings/settings-derive.js",
    "js/components/settings/settings-stores.js",
    "js/components/settings/settings-controls.js",
    "js/components/settings/settings-surfaces.js",
    "js/components/settings/settings-review-status.js",
    "js/components/settings-tabs/customizations/sections/instructions-section.js",
]
# The families the July spec bans (spec F1, plus violet: Revision 2 lets the
# accent in only through the --set-accent* tokens, never as a class).
OFF_PALETTE = re.compile(
    r"\b(?:text|bg|border|ring|from|to|via|outline|divide|placeholder|accent|fill|stroke|"
    r"shadow|decoration|caret)-(?:purple|red|emerald|blue|indigo|yellow|amber|orange|cyan|"
    r"pink|violet|fuchsia|lime|teal|sky)-\d{2,3}")
# The one closed set that is DATA, not chrome: the colours a person picks for
# a role's icon (roles-editor.js P20_ROLE_COLORS). The chosen class is stored
# with the role and painted in chat; restyling Settings must not change it.
ROLE_COLOUR_TABLE = re.compile(r"const P20_ROLE_COLORS = \[.*?\];", re.S)

pytestmark = pytest.mark.skipif(
    find_chrome() is None, reason="no Chromium-family browser on this machine"
)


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


row_js = rs.row_js
click = rs.click
tap = rs.tap
key = rs.key
server_get = rs.server_get
wait_save = rs.wait_save
st = rs.st


def post(browser, url, body):
    return json.loads(browser.eval(
        "(window.__rsReal||fetch)(%s,{method:'POST',headers:{'Content-Type':'application/json'},"
        "body:%s}).then(function(r){return r.text();})" % (json.dumps(url), json.dumps(json.dumps(body)))))


def timeouts(browser):
    return {r["key"]: r for r in server_get(browser, TIMEOUTS_URL)["timeouts"]}


def ctl(sid, inner):
    return "%s.querySelector(%s)" % (row_js(sid), json.dumps(inner))


def type_into(browser, selector_js, text):
    """Focus the field, select what is there, and type -- as a person does."""
    rs.aim(browser, selector_js)
    browser.eval("(function(){var n=%s; n.focus(); n.select && n.select(); return 1;})()" % selector_js)
    key(browser, "Backspace", "Backspace", 8)
    browser.send("Input.insertText", {"text": text})


def tab_away(browser):
    key(browser, "Tab", "Tab", 9)


# ------------------------------------------------------------ the done-test grep

def test_touched_files_carry_no_off_palette_colour_classes():
    found = {}
    for rel in S6_FILES:
        path = os.path.join(REPO, rel)
        assert os.path.isfile(path), "S6 file missing: " + rel
        with open(path, encoding="utf-8") as handle:
            src = handle.read()
        src = ROLE_COLOUR_TABLE.sub("", src)
        hits = OFF_PALETTE.findall(src)
        if hits:
            found[rel] = hits
    assert found == {}, found


def test_the_grep_sees_a_planted_off_palette_class():
    """Positive control: the same pattern counts a planted class."""
    assert OFF_PALETTE.findall("x.className = 'text-amber-400 bg-purple-600/30';") == [
        "text-amber-400", "bg-purple-600"]
    assert ROLE_COLOUR_TABLE.sub("", "const P20_ROLE_COLORS = [ 'text-red-400' ];") == ""


# ------------------------------------------------------------ Advanced: timeouts

def test_the_thirteen_timeout_rows_match_the_legacy_panel(browser, server):
    rs.open_desktop(browser, server, "advanced")
    server_rows = server_get(browser, TIMEOUTS_URL)["timeouts"]
    assert len(server_rows) == 13
    drawn = json.loads(browser.eval("""(function(){
      var out = [];
      document.querySelectorAll('#settings-modal [data-setting-id^="advanced.timeout."]').forEach(function(r){
        var num = r.querySelector('input[type=number]');
        var nl = r.querySelector('[data-timeout-nolimit]');
        out.push({id: r.getAttribute('data-setting-id'),
          folded: !!r.closest('[data-more-body]'),
          min: num ? num.getAttribute('min') : null, step: num ? num.getAttribute('step') : null,
          unit: (r.querySelector('.hr-setting-unit')||{}).textContent || null,
          noLimit: nl ? {role: nl.getAttribute('role'), label: nl.getAttribute('aria-label')} : null,
          help: (r.querySelector('.hr-setting-help')||{}).getAttribute ? r.querySelector('.hr-setting-help').getAttribute('title') : ''});
      });
      return JSON.stringify(out);})()"""))
    assert [d["id"] for d in drawn] == ["advanced.timeout." + r["key"] for r in server_rows]
    for d, r in zip(drawn, server_rows):
        assert d["min"] == "1" and d["step"] == "1", d
        assert d["unit"] == "seconds", d
        assert d["noLimit"] and d["noLimit"]["role"] == "switch", d
        assert ("The default is %d seconds." % r["default_seconds"]) in d["help"], d
        # the tier split: tier 1 open, tier 2 behind More options
        assert d["folded"] is (r["tier"] != 1), d
    # the old panel is gone and its one section-wide warning lives on
    # (the old panel drew each timeout on its own .bg-black/20 card)
    group = "#settings-modal [data-settings-group=\"timeouts\"]"
    assert browser.eval("document.querySelectorAll(%s).length" % json.dumps(group + " .bg-black\\/20")) == 0
    assert browser.eval("document.querySelectorAll(%s).length" % json.dumps(group + " [data-setting-id]")) == 14  # 13 + the note
    note =browser.eval("(document.querySelector('#settings-modal [data-timeout-note]')||{}).textContent || ''")
    assert "does not stop work already running" in note


def test_a_timeout_saves_on_blur_refuses_zero_and_resets(browser, server):
    rs.open_desktop(browser, server, "advanced")
    sid = "advanced.timeout.bash"
    num = ctl(sid, "input[type=number]")
    before = timeouts(browser)["bash"]
    assert before["source"] == "default"
    # 0 is refused in words and nothing is written
    type_into(browser, num, "0")
    tab_away(browser)
    wait_save(browser, sid, "error")
    assert "Enter a whole number of 1 or more." in (st(browser, sid)["error"] or "")
    assert timeouts(browser)["bash"]["source"] == "default"
    # a real number saves when the field is left
    type_into(browser, num, "240")
    tab_away(browser)
    wait_save(browser, sid, "saved")
    after = timeouts(browser)["bash"]
    assert after["seconds"] == 240 and after["source"] == "user"
    assert st(browser, sid)["changed"] and st(browser, sid)["reset"]
    # Reset puts the shipped default back as the default, not as a typed number
    click(browser, ctl(sid, "[data-row-reset]"))
    wait_save(browser, sid, "saved")
    back = timeouts(browser)["bash"]
    assert back["source"] == "default" and back["seconds"] == before["default_seconds"]
    assert browser.eval("%s.value" % num) == str(before["default_seconds"])


def test_no_limit_is_its_own_switch_and_turning_it_off_resets(browser, server):
    rs.open_desktop(browser, server, "advanced")
    sid = "advanced.timeout.powershell"
    sw = ctl(sid, "[data-timeout-nolimit]")
    num = ctl(sid, "input[type=number]")
    click(browser, sw)
    wait_save(browser, sid, "saved")
    row = timeouts(browser)["powershell"]
    assert row["no_limit"] is True and row["seconds"] is None
    assert browser.eval("%s.getAttribute('aria-checked')" % sw) == "true"
    # an unbounded row shows no number: a disabled default would read as in force
    assert browser.eval("%s.disabled && %s.value === ''" % (num, num)) is True
    click(browser, sw)
    wait_save(browser, sid, "saved")
    row = timeouts(browser)["powershell"]
    assert row["no_limit"] is False and row["source"] == "default"
    assert browser.eval("%s.disabled" % num) is False


def test_the_tier_two_timeouts_fold_opens_by_keyboard(browser, server):
    rs.open_desktop(browser, server, "advanced")
    toggle = "document.querySelector('#settings-modal [data-more-toggle=\"timeouts\"]')"
    assert browser.eval("%s.getAttribute('aria-expanded')" % toggle) == "false"
    rs.aim(browser, toggle)
    browser.eval("%s.focus(); 1" % toggle)
    key(browser, "Enter", "Enter", 13, text="\r")
    browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % toggle, timeout=5)
    assert browser.eval("%s.getClientRects().length > 0" % row_js("advanced.timeout.a3_review"))


def test_prompt_version_and_the_ceiling_override_are_coming_soon(browser, server):
    for section, sid in (("advanced", "advanced.prompt-version"),
                         ("behaviour", "behaviour.tool-ceiling-override")):
        rs.open_desktop(browser, server, section)
        state = st(browser, sid)
        assert state["rowState"] == "later", (sid, state)
        assert state["pill"] == "Coming soon", (sid, state)
        assert browser.eval("%s.querySelector('.hr-setting-control select, .hr-setting-control button[role=switch]').disabled"
                            % row_js(sid)) is True


def test_switches_no_engine_reads_are_parked_as_coming_soon(browser, server):
    """Review B2 / B3: only the Stable engine reads tools.terminal_enabled and
    customizations workflows.enabled, so a working switch would promise a
    protection (or a change) the assistant does not give."""
    rs.open_desktop(browser, server, "behaviour")
    for sid in ("behaviour.terminal-tool", "behaviour.workflows-enabled"):
        browser.wait_for("%s !== null" % row_js(sid), timeout=10)
        state = st(browser, sid)
        assert state["rowState"] == "later", (sid, state)
        assert state["pill"] == "Coming soon", (sid, state)
        assert browser.eval("%s.querySelector('.hr-setting-control button[role=switch]').disabled"
                            % row_js(sid)) is True, sid
        help_text = browser.eval("%s.querySelector('.hr-setting-copy').textContent" % row_js(sid))
        assert "does not work yet" in help_text, (sid, help_text)
        assert "Off until you need it" not in help_text, (sid, help_text)


# ------------------------------------------------------------ Advanced: presets

# The S3 Settings dialog (js/components/settings/settings-dialog.js), and a spy
# that records every browser confirm / alert / prompt the page asks for and
# answers "no", so a path that still calls one is seen and cannot act.
DLG = "document.querySelector('#modal-root [data-set-dialog]')"
NATIVE_SPY = """(function(){
  window.__s6Native = [];
  ['confirm','alert','prompt'].forEach(function(k){
    window[k] = function(msg){ window.__s6Native.push(k + ': ' + msg); return k === 'prompt' ? null : false; };
  });
  return 1;
})()"""
# Records every request the page sends, by method and url, beside the real fetch.
FETCH_SPY = """(function(){
  if (!window.__s6Fetch) { window.__s6Fetch = window.fetch; }
  window.__s6Sent = [];
  window.fetch = function(url, init){
    window.__s6Sent.push(((init && init.method) || 'GET') + ' ' + String(url));
    return window.__s6Fetch.apply(this, arguments);
  };
  return 1;
})()"""


def _sent(browser):
    return json.loads(browser.eval("JSON.stringify(window.__s6Sent || [])"))


def _ask_and_keep(browser, selector_js):
    """A real click on a control that must ask first; reads the Settings dialog
    it opens, presses its Cancel, and returns what the dialog said."""
    browser.eval(NATIVE_SPY)
    click(browser, selector_js)
    try:
        browser.wait_for("%s !== null" % DLG, timeout=10)
    except Exception:
        raise AssertionError("no Settings dialog opened; browser boxes asked for: %s"
                             % browser.eval("JSON.stringify(window.__s6Native)"))
    browser.wait_for("(function(){var d=%s; return !!d && (!d.getAnimations ||"
                     " d.getAnimations().every(function(a){return a.playState !== 'running';}));})()" % DLG,
                     timeout=8)
    said = json.loads(browser.eval("""(function(){var d=%s;
      var t=document.getElementById(d.getAttribute('aria-labelledby'));
      var q=function(s){var n=d.querySelector(s); return n ? n.textContent.trim() : null;};
      return JSON.stringify({theme: d.getAttribute('data-set-dialog'), title: t ? t.textContent.trim() : null,
        consequence: q('[data-dialog-consequence]'), confirm: q('[data-dialog-confirm]'),
        cancel: q('[data-dialog-cancel]'),
        focus: document.activeElement === d.querySelector('[data-dialog-cancel]') ? 'cancel' : 'other'});})()""" % DLG))
    click(browser, "%s.querySelector('[data-dialog-cancel]')" % DLG)
    browser.wait_for("%s === null" % DLG, timeout=8)
    said["native"] = json.loads(browser.eval("JSON.stringify(window.__s6Native)"))
    return said


def test_presets_paint_into_the_shell_host_and_ask_before_they_overwrite(browser, server):
    rs.open_desktop(browser, server, "advanced")
    # mockup v2 Starter kits: two rows, each with its button where a control sits
    host = "document.querySelector('#settings-modal [data-panel-id=\"advanced.preset-pinpals\"]')"
    skills = "document.querySelector('#settings-modal [data-panel-id=\"advanced.preset-skills\"]')"
    browser.wait_for("%s && %s.querySelector('[data-preset-apply]') !== null" % (host, host), timeout=10)
    browser.wait_for("%s && %s.querySelector('[data-preset-copy]') !== null" % (skills, skills), timeout=10)
    assert browser.eval("document.querySelectorAll('#settings-tab-content #preset-select').length") == 0
    info = json.loads(browser.eval("""(function(){var h=%s, k=%s;
      var sel=h.querySelector('select'), a=h.querySelector('[data-preset-apply]'), c=k.querySelector('[data-preset-copy]');
      var rows=[h.closest('.hr-setting-row'), k.closest('.hr-setting-row')];
      return JSON.stringify({options: sel ? sel.options.length : 0, apply: a && a.textContent.trim(),
        copy: c && c.textContent.trim(), inControl: !!h.closest('.hr-setting-control') && !!k.closest('.hr-setting-control'),
        saves: rows[0].querySelectorAll('[data-surface-save]').length + rows[1].querySelectorAll('[data-surface-save]').length});})()"""
        % (host, skills)))
    assert info["options"] >= 1 and info["apply"] == "Apply" and info["copy"] == "Copy skills", info
    assert info["inControl"], info
    assert info["saves"] == 0, info  # the rows act on their buttons; no card Save beside them
    # Both overwrite files: each asks in the Settings dialog (danger, S3), says in
    # plain words what is lost, starts on Keep files, and Keep files sends nothing.
    browser.eval(FETCH_SPY)
    said = _ask_and_keep(browser, "%s.querySelector('[data-preset-apply]')" % host)
    assert said["theme"] == "danger" and said["native"] == [], said
    assert "pinpals.md" in said["consequence"] and "overwritten" in said["consequence"], said
    assert said["confirm"] == "Overwrite pinpals.md" and said["cancel"] == "Keep files", said
    assert said["focus"] == "cancel", said
    said = _ask_and_keep(browser, "%s.querySelector('[data-preset-copy]')" % skills)
    assert said["theme"] == "danger" and said["native"] == [], said
    assert "BUNDLED-SKILLS" in said["consequence"] and "lost" in said["consequence"], said
    assert said["confirm"] == "Replace the folder", said
    assert [u for u in _sent(browser) if "/api/presets/apply" in u] == [], _sent(browser)


# The Old chat files panel S6 built is now the Chats "Clean up" button row
# (S7 owns the Chats section; the S7 merge kept one row, one module). Its
# dialog, Keep them and not-empty checks live in test_chats_appearance.py:
# test_clean_up_asks_in_the_settings_dialog_and_keep_them_sends_nothing and
# test_clean_up_with_nothing_to_remove_says_so_and_asks_nothing.


# -------------------------------------------------- Behaviour: review reasons

def test_the_five_review_reasons_toggle_warn_and_save(browser, server):
    rs.open_desktop(browser, server, "behaviour")
    groups = server_get(browser, A3_URL)["review_classes"]
    switchable = [g for g in groups if g["toggleable"]]
    assert len(switchable) == 5
    ids = json.loads(browser.eval(
        "JSON.stringify(Array.prototype.map.call(document.querySelectorAll("
        "'#settings-modal [data-setting-id^=\"behaviour.review.\"]'),function(r){"
        "return [r.getAttribute('data-setting-id'), r.getAttribute('data-security-class-row'),"
        "!!r.querySelector('[role=switch]')];}))"))
    assert ids == [["behaviour.review." + g["group_id"], g["group_id"], True] for g in switchable]
    target = next(g for g in switchable if len(g["markers"]) > 1)  # the command family: one switch, many checks
    sid = "behaviour.review." + target["group_id"]
    click(browser, "document.querySelector('#settings-modal [data-more-toggle=\"overseer\"]')")
    click(browser, rs.SWITCH(sid))
    browser.wait_for("document.querySelector('[data-sec-warn-action=\"confirm\"]') !== null", timeout=10)
    click(browser, "document.querySelector('[data-sec-warn-action=\"confirm\"]')")
    wait_save(browser, sid, "saved")
    off = set(server_get(browser, A3_URL)["disabled_classes"])
    assert set(target["markers"]) <= off
    # back on: adding a protection asks nothing
    click(browser, rs.SWITCH(sid))
    wait_save(browser, sid, "saved")
    assert not (set(target["markers"]) & set(server_get(browser, A3_URL)["disabled_classes"]))


def test_turning_the_overseer_off_still_needs_the_typed_words(browser, server):
    rs.open_desktop(browser, server, "behaviour")
    sid = "behaviour.overseer-enabled"
    assert server_get(browser, A3_URL)["enabled"] is True
    click(browser, rs.SWITCH(sid))
    browser.wait_for("document.getElementById('a3dm-input') !== null", timeout=10)
    confirm = "document.querySelector('.a3dm-btn-confirm')"
    assert browser.eval("%s.disabled" % confirm) is True
    browser.eval("document.getElementById('a3dm-input').focus(); 1")
    browser.send("Input.insertText", {"text": "disable overseer"})
    browser.wait_for("!%s.disabled" % confirm, timeout=5)
    click(browser, confirm)
    wait_save(browser, sid, "saved")
    assert server_get(browser, A3_URL)["enabled"] is False
    click(browser, rs.SWITCH(sid))  # on again needs no words
    wait_save(browser, sid, "saved")
    assert server_get(browser, A3_URL)["enabled"] is True


def test_how_strict_is_two_buttons_that_save_on_click(browser, server):
    """mockup v2: a choice of two short words is a row of buttons, not a dropdown."""
    rs.open_desktop(browser, server, "behaviour")
    sid = "behaviour.overseer-sensitivity"
    radios = json.loads(browser.eval(
        "JSON.stringify(Array.prototype.map.call(%s.querySelectorAll('[role=radiogroup] [role=radio]'),"
        "function(b){return [b.getAttribute('data-value'), b.getAttribute('aria-checked')];}))" % row_js(sid)))
    assert [v for v, _ in radios] == ["standard", "strict"]
    assert browser.eval("%s.querySelector('select') === null" % row_js(sid)) is True
    before = server_get(browser, A3_URL)["sensitivity"]
    assert dict(radios)[before] == "true"
    other = "strict" if before == "standard" else "standard"
    click(browser, ctl(sid, '[role=radio][data-value="%s"]' % other))
    wait_save(browser, sid, "saved")
    assert server_get(browser, A3_URL)["sensitivity"] == other
    assert browser.eval("%s.getAttribute('aria-checked')" % ctl(sid, '[data-value="%s"]' % other)) == "true"
    click(browser, ctl(sid, '[role=radio][data-value="%s"]' % before))  # and back, as it was
    wait_save(browser, sid, "saved")
    assert server_get(browser, A3_URL)["sensitivity"] == before


def test_how_strict_off_its_default_says_changed_and_resets(browser, server):
    """A two-button row is a row like any other: off its default it says Changed
    and offers Reset; Reset puts Standard back on the server and on screen."""
    rs.open_desktop(browser, server, "behaviour")
    sid = "behaviour.overseer-sensitivity"
    if server_get(browser, A3_URL)["sensitivity"] != "strict":
        click(browser, ctl(sid, '[role=radio][data-value="strict"]'))
        wait_save(browser, sid, "saved")
    assert server_get(browser, A3_URL)["sensitivity"] == "strict"
    browser.wait_for("%s.getAttribute('data-modified') === '1'" % row_js(sid), timeout=5)
    assert browser.eval("%s.querySelector('[data-setting-changed]') !== null" % row_js(sid)) is True
    click(browser, ctl(sid, "[data-row-reset]"))
    wait_save(browser, sid, "saved")
    assert server_get(browser, A3_URL)["sensitivity"] == "standard"
    assert browser.eval("%s.getAttribute('aria-checked')" % ctl(sid, '[data-value="standard"]')) == "true"
    assert browser.eval("%s.getAttribute('data-modified')" % row_js(sid)) is None


def test_cancelling_the_typed_words_keeps_the_overseer_on(browser, server):
    rs.open_desktop(browser, server, "behaviour")
    sid = "behaviour.overseer-enabled"
    click(browser, rs.SWITCH(sid))
    browser.wait_for("document.querySelector('.a3dm-btn-cancel') !== null", timeout=10)
    click(browser, "document.querySelector('.a3dm-btn-cancel')")
    # a person who says no made no mistake: the row says kept, not "Not saved"
    wait_save(browser, sid, "kept")
    assert st(browser, sid)["error"] in (None, "")
    assert browser.eval("%s.getAttribute('aria-checked')" % rs.SWITCH(sid)) == "true"
    assert server_get(browser, A3_URL)["enabled"] is True


# -------------------------------------------- the two dropdowns (ruling 7)

LISTS = """(function(){
  if (!window.__rsReal) window.__rsReal = window.fetch.bind(window);
  var answers = {
    '/api/engine-rebuild/web-search-delegates': {delegates: [
        {agent_id: 'fx-search-a', display_name: 'Fixture Search A'},
        {agent_id: 'fx-search-b', display_name: 'Fixture Search B'}], current: ''},
    '/api/skills/scan-settings': {llm_review_enabled: true, scan_provider_id: '', available_providers: [
        {id: 'fx-scan', display_name: 'Fixture Scanner', model: 'fx-model', provider: 'fixture', source: 'roster', has_key: true}]}
  };
  window.fetch = function (input, init) {
    var u = typeof input === 'string' ? input : (input && input.url) || '';
    var get = !init || String(init.method || 'GET').toUpperCase() === 'GET';
    var path = u.split('?')[0];
    if (get && answers[path]) {
      return Promise.resolve(new Response(JSON.stringify(answers[path]),
        {status: 200, headers: {'Content-Type': 'application/json'}}));
    }
    return window.__rsReal(input, init);
  };
  return true;})()"""


def _options(browser, sid):
    return json.loads(browser.eval(
        "JSON.stringify(Array.prototype.map.call(%s.querySelector('select').options,"
        "function(o){return [o.value,o.textContent];}))" % row_js(sid)))


def test_the_delegate_and_scan_provider_lists_come_from_the_server(browser, server):
    harness.load_at(browser, server.url, rs.DESKTOP, mobile=False)
    browser.send("Emulation.setEmitTouchEventsForMouse", {"enabled": False})
    browser.wait_for("window.SettingsShell !== undefined && window.settingsModal !== undefined", timeout=45)
    browser.eval(LISTS)  # answered by the test: a fresh project has no model to list
    browser.eval("window.settingsModal.open({section: 'model-providers'})")
    browser.wait_for("window.SettingsSave && window.SettingsSave.isPrimed()", timeout=20)
    browser.wait_for("%s !== null" % row_js("model-providers.web-search-delegate"), timeout=10)
    assert _options(browser, "model-providers.web-search-delegate") == [
        ["", "Off"], ["fx-search-a", "Fixture Search A"], ["fx-search-b", "Fixture Search B"]]
    assert _options(browser, "behaviour.skill-scan-provider") == [
        ["", "Automatic"], ["fx-scan", "Fixture Scanner (fx-model)"]]
    for sid in ("model-providers.web-search-delegate", "behaviour.skill-scan-provider"):
        assert browser.eval("%s.querySelector('select').disabled" % row_js(sid)) is False


def test_the_dropdowns_list_exactly_what_this_server_offers(browser, server):
    """No answer faked: the lists are the server's own, with Off / Automatic first."""
    rs.open_desktop(browser, server, "model-providers")
    delegates = server_get(browser, "/api/engine-rebuild/web-search-delegates")["delegates"]
    providers = server_get(browser, "/api/skills/scan-settings")["available_providers"]
    assert _options(browser, "model-providers.web-search-delegate") == [["", "Off"]] + [
        [a["agent_id"], a["display_name"] or a["agent_id"]] for a in delegates]
    assert _options(browser, "behaviour.skill-scan-provider") == [["", "Automatic"]] + [
        [p["id"], ("%s (%s)" % (p["display_name"] or p["id"], p["model"])) if p.get("model")
         else (p["display_name"] or p["id"])] for p in providers]


# ------------------------------------------------ panels that were empty or doubled

def test_the_rules_panel_has_one_save(browser, server):
    rs.open_desktop(browser, server, "behaviour")
    row = row_js("behaviour.rules")
    browser.wait_for("%s !== null && %s.querySelector('#cust-rules-text') !== null" % (row, row), timeout=10)
    # what a person can see and press: one Save (the card's; it presses the panel's own)
    saves = json.loads(browser.eval(
        "JSON.stringify(Array.prototype.filter.call(%s.querySelectorAll('button'),function(b){"
        "return b.getClientRects().length > 0 && /save/i.test(b.textContent + ' ' + (b.getAttribute('aria-label')||''));})"
        ".map(function(b){return b.textContent.trim();}))" % row))
    assert len(saves) == 1, saves
    # and no second Enabled box beside the "Use project rules" switch row
    assert browser.eval("%s.querySelector('#cust-rules-enabled') === null" % row)


def test_the_workflows_panel_is_not_empty(browser, server):
    rs.open_desktop(browser, server, "behaviour")
    host = "document.querySelector('#settings-modal [data-panel-id=\"behaviour.workflows\"]')"
    browser.wait_for("%s !== null" % host, timeout=10)
    browser.wait_for("%s.querySelector('textarea, input, button') !== null" % host, timeout=10)


# ------------------------------------------------------------------ phone

def test_phone_timeout_rows_and_cleanup_are_drawn(browser, server):
    rs.open_phone(browser, server, "advanced")
    n = browser.eval("document.querySelectorAll('#hr-sheet-body [data-setting-id^=\"advanced.timeout.\"]').length")
    assert n == 13
    sid = "advanced.timeout.question"
    num = ctl(sid, "input[type=number]")
    rs.aim(browser, num)
    tap(browser, num)
    browser.eval("(function(){var n=%s; n.select(); return 1;})()" % num)
    browser.send("Input.insertText", {"text": "301"})
    tap(browser, "%s.querySelector('.hr-setting-label')" % row_js(sid))  # tapping away leaves the field
    wait_save(browser, sid, "saved")
    assert timeouts(browser)["question"]["seconds"] == 301
    post(browser, TIMEOUTS_URL, {"key": "question", "reset": True})
