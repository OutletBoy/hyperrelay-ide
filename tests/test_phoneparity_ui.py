"""phoneparity-ui -- on the phone, the IDE does everything it does on the PC.

Plan: docs/PLANS/ide-phone/2026-09-23-phoneparity-the-phone-is-the-desktop.md
      (the "phoneparity-ui (phone screen)" half)
Census: docs/superpowers/handbacks/2026-09-24-phoneparity-ui/census.md

A real browser at 390x844 against the real server on a port this PC hands
out (never 8080), serving a throwaway project. Every interaction under test is
a FINGER: Input.dispatchTouchEvent at the centre of the control, after
checking the control is what a finger there would actually hit. JS in the page
only READS state. Two responses are stubbed in the page, and each test that
does it says so: the model list (so reordering never writes this tree's own
roster) and the phone-mode state (so no test ever turns phone mode on and
puts this PC on the wifi).

Both polarities throughout: the phone shows it, AND the thing the fix could
have broken still holds (the closed tray still keeps the bar clear, the PC
layout is unchanged, a tap that does not move does not reorder).
"""
import json
import os
import re
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

PHONE = (390, 844)
DESKTOP = (1280, 900)
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MID_FILE = "mid_500_lines.py"          # over 400 lines, under 256 KB
FOLD_FILE = "fold_me.py"

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")


# ============================================================ 0. the census
#
# Every phone-scoped hide in the stylesheets, and why it is allowed. A new
# hide that is not in this table fails the test: that is the enforcer the
# census needs (ADR-072), and the denominator is printed on every run.

_HIDE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden")
_NARROW = re.compile(r"max-width:\s*(3\d\d|4\d\d|5\d\d|6[0-4]\d)px")

ALLOWED_PHONE_HIDES = {
    # the More tray, CLOSED: the same rows show the moment More is tapped
    '.composer-chips': 'closed More tray',
    '.composer-hint': 'closed More tray',
    # realauto-b fix1 (496b2a0d5): the Recently Blocked root stays on the row too
    '.composer-controls > :not(#mode-select):not(#bypass-badge-root):not(#auto-blocked-root)'
    ':not(#hr-phone-tools-btn)': 'closed More tray',
    '#composer-token-budget': 'the chat head carries the same meter on the phone',
    '#hr-phone-tools-ide': 'closed More tray (phone-only row)',
    # the status row shows under an open file (Viewer); on the chat it would
    # sit on the composer
    '.status-bar': 'shown on the Viewer tab only',
    '#status-bar-token-budget': 'the chat head carries the same meter on the phone',
    # replaced by a phone control (census rows 12-16)
    '#chat-switcher-host': 'replaced: chat strip',
    '#new-chat-btn': 'replaced: + chip on the chat strip',
    '#mode-control-hub': 'replaced: Mode sheet',
    '.hover-tray': 'replaced: message actions row + sheet (PF-7)',
    '.rac-card[data-pin-mirrored="1"] .rac-actions .rac-btn': 'replaced: pinned approval bar',
    '.activity-rail': 'replaced: bottom bar (Files, Settings); 3 rail buttons have no handler on the PC',
    '#ide-toolbar': 'replaced: More > Phone mode; the two hide toggles have no job on one column',
    '.editor-pane': 'shown on the Viewer tab',
    '#chat-pane.cascade-panel': 'hidden on the Viewer tab only (tabs)',
    # no job on one column
    '#splitter-explorer': 'no side-by-side panes to resize',
    '#splitter-cascade': 'no side-by-side panes to resize',
    '.chat-artifact-splitter': 'artifacts open full screen on the phone',
    '#hr-chat-strip-list::-webkit-scrollbar': 'cosmetic, phone-only element',
    '#hr-sheet-hint.is-showing': 'phone-only hint on a sheet with no outside',
    # census rows 30-31 (phoneparity-refresh, after the 2026-09-25 master merge)
    '.hr-set-dialog .modal-shortcut': 'keyboard legend (Esc / Enter); every key it names is a button on the phone',
    '.hr-roster-mark': 'below 360 px only: decorative provider tile; the provider name is on the row',
    # keypool-b2a fix 1 (11b45829f): the move arrows go icon-only so a key's
    # buttons share one line; each keeps its aria-label "Move <key> up/down"
    '.hr-pool-key-actions [data-pool-key-up] .hr-pool-btn-text': 'icon-only arrow; the aria-label names it',
    '.hr-pool-key-actions [data-pool-key-down] .hr-pool-btn-text': 'icon-only arrow; the aria-label names it',
    # toolsfirst S4/S5 (64a18acba, eeb50a2a9), carded by the nightly 2026-12-04
    '.pac-words-hint': 'keyboard legend (Ctrl+Enter / Esc); every key it names is a button on the phone',
    '.wp .wp-body': 'replaced: the work panel chip opens #wp-sheet with the same list',
}


def _phone_hides():
    found = []
    for base in ("js", "styles"):
        for dirpath, _dirs, files in os.walk(os.path.join(REPO, base)):
            for name in files:
                if not name.endswith(".css"):
                    continue
                path = os.path.join(dirpath, name)
                with open(path, encoding="utf-8") as handle:
                    text = handle.read()
                clean = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
                stack, start = [], 0
                for match in re.finditer(r"[{}]", clean):
                    if match.group(0) == "{":
                        stack.append((clean[start:match.start()].strip(), match.end()))
                        start = match.end()
                        continue
                    if not stack:
                        continue
                    selector, body_at = stack.pop()
                    body = clean[body_at:match.start()]
                    start = match.end()
                    if "{" in body or not _HIDE.search(body):
                        continue
                    context = " ".join(s for s, _ in stack)
                    for one in selector.split(","):
                        one = " ".join(one.split())
                        phone = 'data-shell="phone"]' in one and ':not([data-shell="phone"])' not in one
                        if not (phone or _NARROW.search(context)):
                            continue
                        rel = os.path.relpath(path, REPO).replace("\\", "/")
                        found.append((rel, text.count("\n", 0, body_at) + 1, one))
    return found


def _target_of(selector):
    """The part of a phone-scoped selector after the body scope."""
    return re.sub(r"^body(\.ide)?(\[[^\]]*\]|:not\(\[[^\]]*\]\)|:has\([^)]*\))*\s*", "", selector)


def test_census_every_phone_hide_is_accounted_for():
    hides = _phone_hides()
    print("\nphone-scoped hides found: %d" % len(hides))
    unexplained = []
    for rel, line, selector in hides:
        target = _target_of(selector)
        reason = ALLOWED_PHONE_HIDES.get(target)
        print("  %s:%d  %s  -> %s" % (rel, line, target, reason or "UNEXPLAINED"))
        if reason is None:
            unexplained.append("%s:%d %s" % (rel, line, selector))
    assert not unexplained, "phone-only hides with no phone path:\n  " + "\n  ".join(unexplained)


def test_census_the_tray_hides_are_conditional_on_a_closed_tray():
    """Polarity: a composer hide that is NOT gated on the closed tray is a
    capability the phone can never reach again."""
    for rel, line, selector in _phone_hides():
        target = _target_of(selector)
        if ALLOWED_PHONE_HIDES.get(target, "").startswith("closed More tray"):
            assert ':not([data-phone-tools="open"])' in selector, "%s:%d %s" % (rel, line, selector)
        if target == ".status-bar":
            assert ':not([data-tab="viewer"])' in selector, "%s:%d %s" % (rel, line, selector)


def test_census_negative_an_unlisted_hide_is_caught():
    """The census check must be able to fail: a planted hide is unexplained."""
    planted = 'body.ide[data-shell="phone"] #send-btn'
    assert ALLOWED_PHONE_HIDES.get(_target_of(planted)) is None


# ====================================================== fixtures + fingers

@pytest.fixture(scope="module")
def project():
    root = harness.make_project()
    with open(os.path.join(root, MID_FILE), "w", encoding="utf-8", newline="\n") as handle:
        for index in range(500):
            handle.write("VALUE_%03d = %d\n" % (index, index))
    with open(os.path.join(root, FOLD_FILE), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(
            "class Folded:\n"
            "    def first(self):\n"
            "        a = 1\n"
            "        b = 2\n"
            "        return a + b\n"
            "\n"
            "    def second(self):\n"
            "        return 'fold-marker-second'\n"
        )
    yield root
    harness.cleanup_project(root)


@pytest.fixture(scope="module")
def server(project):
    previous = harness.point_workspace_at(project)
    instance = harness.Server(project)
    try:
        instance.start()
        yield instance
    finally:
        instance.stop()
        harness.restore_workspace(previous)


@pytest.fixture(scope="module")
def browser():
    with Chrome() as chrome:
        yield chrome


def _boot(browser, server, size=PHONE, mobile=True):
    harness.load_at(browser, server.url, size, mobile=mobile)
    browser.wait_for("window.PhoneShell !== undefined", timeout=45)
    if mobile:
        browser.wait_for("typeof window.PhoneShell.__nativeOpenFileInEditor === 'function'", timeout=45)
        browser.wait_for("document.body.getAttribute('data-shell') === 'phone'", timeout=15)
    return browser


@pytest.fixture
def phone(browser, server):
    return _boot(browser, server)


def _box(browser, selector):
    raw = browser.eval(
        """(function(sel){
          var n = document.querySelector(sel);
          if (!n) return null;
          n.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
          var r = n.getBoundingClientRect();
          var s = getComputedStyle(n);
          var x = r.left + r.width / 2, y = r.top + r.height / 2;
          var hit = document.elementFromPoint(x, y);
          return JSON.stringify({x: x, y: y, w: r.width, h: r.height,
            top: r.top, bottom: r.bottom, left: r.left, right: r.right,
            shown: s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0,
            hit: !!hit && (hit === n || n.contains(hit)),
            hitWhat: hit ? (hit.id || String(hit.className) || hit.tagName) : ''});
        })(%s)""" % json.dumps(selector))
    return json.loads(raw) if raw else None


def tap(browser, selector):
    """A finger on the control's centre -- only if a finger there hits it."""
    box = _box(browser, selector)
    assert box is not None, "no element %s" % selector
    assert box["shown"], "%s is not on the screen: %s" % (selector, box)
    assert box["hit"], "a finger on %s lands on %s instead" % (selector, box["hitWhat"])
    point = {"x": box["x"], "y": box["y"]}
    browser.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
    browser.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    return box


def _rect(browser, selector):
    """Where a control is NOW, without scrolling anything into view."""
    return json.loads(browser.eval(
        "(function(n){var r=n.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2,"
        "h=document.elementFromPoint(x,y);return JSON.stringify({x:x,y:y,"
        "hit:!!h&&(h===n||n.contains(h)),hitWhat:h?(h.id||String(h.className)||h.tagName):''});})"
        "(document.querySelector(%s))" % json.dumps(selector)))


def tap_in_place(browser, selector):
    """A finger on a control exactly where it is drawn. For the editor's text:
    scrollIntoView on Monaco's 9,000 px line layer scrolls the editor's own
    hidden scroller and the tap then misses the text (measured: 5 of 10 runs)."""
    box = _rect(browser, selector)
    assert box["hit"], "a finger on %s lands on %s instead" % (selector, box["hitWhat"])
    point = {"x": box["x"], "y": box["y"]}
    browser.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
    browser.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    return box


def drag(browser, from_selector, to_selector, steps=8):
    # Bring the start into view, THEN measure both ends as they sit: measuring
    # one with a scroll and then the other lets the first go stale.
    _box(browser, from_selector)
    start = _rect(browser, from_selector)
    end = _rect(browser, to_selector)
    assert start["hit"], "a finger on %s lands on %s" % (from_selector, start["hitWhat"])
    assert end["hit"], "the drop point %s is covered by %s" % (to_selector, end["hitWhat"])
    browser.send("Input.dispatchTouchEvent", {"type": "touchStart",
                                              "touchPoints": [{"x": start["x"], "y": start["y"]}]})
    for index in range(1, steps + 1):
        y = start["y"] + (end["y"] - start["y"]) * index / steps
        browser.send("Input.dispatchTouchEvent", {"type": "touchMove",
                                                  "touchPoints": [{"x": start["x"], "y": y}]})
    browser.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})


def key(browser, name, code, modifiers=0):
    """modifiers: the DevTools bit mask (1 = Alt)."""
    for kind in ("rawKeyDown", "keyUp"):
        browser.send("Input.dispatchKeyEvent", {"type": kind, "key": name, "code": code,
                                                "modifiers": modifiers,
                                                "windowsVirtualKeyCode": {"ArrowDown": 40, "ArrowUp": 38}.get(name, 0)})


def _displayed(browser, selector):
    box = _box(browser, selector)
    return bool(box and box["shown"])


SHELL_STATE = (
    "JSON.stringify({tab: document.body.getAttribute('data-tab'),"
    " sheet: document.body.getAttribute('data-sheet'),"
    " open: (document.getElementById('active-tab-name') || {}).textContent,"
    " explorer: document.querySelector('.file-explorer').getBoundingClientRect().toJSON(),"
    " explorerClass: document.querySelector('.file-explorer').className,"
    " bar: document.getElementById('hr-phone-bar').getBoundingClientRect().top})")


def _open_file_by_finger(browser, path):
    tap(browser, "#hr-bar-files")
    try:
        browser.wait_for(
            "Math.abs(document.querySelector('.file-explorer').getBoundingClientRect().bottom"
            " - document.getElementById('hr-phone-bar').getBoundingClientRect().top) < 2", timeout=10)
    except Exception as exc:
        raise AssertionError("the Files sheet did not come up: %s -- %s"
                             % (browser.eval(SHELL_STATE), exc))
    selector = '.file-explorer [data-path=%s]' % json.dumps(path)
    browser.wait_for("document.querySelector(%s) !== null" % json.dumps(selector), timeout=20)
    time.sleep(0.25)  # the sheet's slide is 180 ms (--motion-modal); a tap mid-slide lands short
    tap(browser, selector)


def _read(project_root, name):
    with open(os.path.join(project_root, name), encoding="utf-8") as handle:
        return handle.read()


# ============================================== 1. the More tray (rows 1-3)

PARITY_PROBE = """(function(scope){
  var out = [];
  document.querySelectorAll(scope + ' button, ' + scope + ' select, ' + scope + ' input, '
      + scope + ' [role="button"], ' + scope + ' .tb-count, ' + scope + ' .sb-value, '
      + scope + ' #connection-status, ' + scope + ' #last-updated').forEach(function (n) {
    var s = getComputedStyle(n), r = n.getBoundingClientRect();
    var hiddenUp = false;
    for (var p = n; p; p = p.parentElement) {
      var ps = getComputedStyle(p);
      if (ps.display === 'none' || ps.visibility === 'hidden') { hiddenUp = true; break; }
    }
    if (hiddenUp || r.width < 1 || r.height < 1) return;
    var name = n.id || n.getAttribute('aria-label') || n.getAttribute('title') || (n.textContent || '').trim();
    out.push({name: name, h: r.height, w: r.width, tag: n.tagName.toLowerCase(),
              top: r.top, bottom: r.bottom,
              meter: !!n.closest('#composer-token-budget, #chat-head-context-meter')});
  });
  return JSON.stringify(out);
})(%s)"""


def _visible_controls(browser, scope):
    return json.loads(browser.eval(PARITY_PROBE % json.dumps(scope)))


def test_every_composer_control_the_pc_shows_is_in_the_open_tools_tray(browser, server):
    _boot(browser, server, DESKTOP, mobile=False)
    browser.wait_for("document.body.getAttribute('data-shell') !== 'phone'", timeout=10)
    desk_all = _visible_controls(browser, ".composer")
    desk = {c["name"] for c in desk_all}
    print("\ncomposer controls on the PC: %d -- %s" % (len(desk), sorted(desk)))
    assert len(desk) >= 8, desk

    _boot(browser, server)
    closed = {c["name"] for c in _visible_controls(browser, ".composer")}
    tap(browser, "#hr-phone-tools-btn")
    browser.wait_for("document.body.getAttribute('data-phone-tools') === 'open'", timeout=5)
    opened = _visible_controls(browser, ".composer")
    names = {c["name"] for c in opened}
    # the token meter rides in the chat head on the phone (census row 1): it
    # is excused ONLY if that meter is really on screen on the phone
    desk_meter = {c["name"] for c in _visible_controls(browser, "#chat-head-context-meter")}
    assert desk_meter, "the chat head's token meter is not on screen on the phone"
    missing = sorted(n for n in desk - names - desk_meter)
    print("in the closed tray: %d, in the open tray: %d, missing: %s" % (len(closed), len(names), missing))
    assert not missing, "the PC shows these in the composer and the phone cannot reach them: %s" % missing
    assert len(closed) < len(names), "More opened nothing"

    small = ["%s %.0fx%.0f" % (c["name"], c["w"], c["h"]) for c in opened
             if c["tag"] in ("button", "select") and (c["h"] < 44 or c["w"] < 44)]
    assert not small, "controls in the open tray under 44 px: %s" % small
    bar = _box(browser, "#hr-phone-bar")
    over = [c["name"] for c in opened if c["bottom"] > bar["top"] + 1]
    assert not over, "open-tray controls sit on the bottom bar: %s" % over


_AFTER = "getComputedStyle(document.getElementById(%s), '::after').content"


def test_icon_only_chips_say_their_name_in_the_open_tray(browser, server):
    """No hover on a phone: the cube and the arrows carry words in the tray.
    The other polarity: the PC keeps its icon-only chips as they were."""
    _boot(browser, server)
    tap(browser, "#hr-phone-tools-btn")
    browser.wait_for("document.body.getAttribute('data-phone-tools') === 'open'", timeout=5)
    assert browser.eval(_AFTER % json.dumps("toggle-artifacts")) == '"Artifacts"'
    assert browser.eval(_AFTER % json.dumps("chip-compaction-settings")) == '"Compaction"'
    # the words sit INSIDE the chip: the PC's fixed icon width must not hold
    for cid in ("toggle-artifacts", "chip-compaction-settings"):
        spill = browser.eval("(function(b){return b.scrollWidth - b.clientWidth;})"
                             "(document.getElementById(%s))" % json.dumps(cid))
        assert spill <= 1, "%s: its name runs %s px past the chip's edge" % (cid, spill)
    spilled = browser.eval("""Array.from(document.querySelectorAll(
        '.composer-chips button, .composer-controls button')).filter(function(b){
        return b.offsetParent && b.scrollWidth - b.clientWidth > 1;
      }).map(function(b){ return b.id || b.className; })""")
    assert not spilled, "open-tray buttons whose words run past their edge: %s" % spilled
    _boot(browser, server, DESKTOP, mobile=False)
    assert browser.eval(_AFTER % json.dumps("toggle-artifacts")) in ("none", "normal")


def test_the_closed_tray_keeps_the_composer_to_one_row(phone, browser):
    """Negative polarity: the rows are hidden again once More is closed."""
    assert not _displayed(browser, ".composer-chips")
    tap(browser, "#hr-phone-tools-btn")
    browser.wait_for("document.body.getAttribute('data-phone-tools') === 'open'", timeout=5)
    assert _displayed(browser, ".composer-chips")
    assert browser.eval("document.getElementById('hr-phone-tools-btn').getAttribute('aria-expanded')") == "true"
    tap(browser, "#hr-phone-tools-btn")
    browser.wait_for("document.body.getAttribute('data-phone-tools') !== 'open'", timeout=5)
    assert not _displayed(browser, ".composer-chips")
    assert browser.eval("document.getElementById('hr-phone-tools-btn').getAttribute('aria-expanded')") == "false"


def test_a_moved_chip_works_by_finger_tree_and_artifacts(phone, browser):
    tap(browser, "#hr-phone-tools-btn")
    browser.wait_for("document.body.getAttribute('data-phone-tools') === 'open'", timeout=5)
    # The chip says on/off by its colour class only (relay-orchestrator.js
    # toggleContextOption; its aria-pressed never moves -- a PC gap, reported).
    is_on = "document.getElementById('toggle-tree').classList.contains('bg-green-600')"
    before = browser.eval(is_on)
    tap(browser, "#toggle-tree")
    browser.wait_for("%s !== %s" % (is_on, json.dumps(before)), timeout=5)
    tap(browser, "#toggle-tree")   # put it back
    browser.wait_for("%s === %s" % (is_on, json.dumps(before)), timeout=5)
    tap(browser, "#toggle-artifacts")
    browser.wait_for("!document.getElementById('artifacts-sidebar').classList.contains('hidden')", timeout=5)
    assert _displayed(browser, "#artifacts-sidebar")
    # it covers the screen on a phone, so its X must be a thumb's worth, and
    # closing it puts the test back (the panel is remembered per chat)
    close = '#artifacts-sidebar button[title="Close"]'
    box = _box(browser, close)
    assert box["w"] >= 44 and box["h"] >= 44, box
    tap(browser, close)
    browser.wait_for("document.getElementById('artifacts-sidebar').classList.contains('hidden')", timeout=5)


# ======================================= 2. phone mode (rows 4, 5, 11)

PHONEMODE_STUB = """(function(atThisPc){
  if (!window.__pmRealFetch) { window.__pmRealFetch = window.fetch; }
  var real = window.__pmRealFetch;
  window.__pmStubAtThisPc = atThisPc;
  window.fetch = function (url, opts) {
    var u = String(url && url.url || url);
    if (/\\/api\\/phonemode(\\?|$)/.test(u) && !(opts && opts.method && opts.method !== 'GET')) {
      return real(url, opts).then(function (r) { return r.json(); }).then(function (body) {
        body.on = true;
        body.locked_by_launcher = false;
        body.wifi_url = 'http://phone-fixture.test:4321/?k=fixture-key';
        body.anywhere_url = '';
        body.loop_url = '';
        body.loop_problem = '';
        body.tailscale = {installed: false, ready: false};
        body.at_this_pc = window.__pmStubAtThisPc;
        return new Response(JSON.stringify(body), {status: 200, headers: {'Content-Type': 'application/json'}});
      });
    }
    return real(url, opts);
  };
  return window.PhoneMode.refresh().then(function () { return true; });
})(%s)"""


def _stub_phone_mode(browser, at_this_pc):
    """Install the stub only after the page's own first read has landed, then
    wait for the stubbed state itself: a real read still in flight would land
    last and put the real "off" back (measured: 1 run in 3 before this)."""
    browser.wait_for("window.PhoneMode && window.PhoneMode.get() !== null", timeout=15)
    browser.eval(PHONEMODE_STUB % ("true" if at_this_pc else "false"))
    browser.wait_for("(function(s){return !!s && s.on === true && s.at_this_pc === %s;})(window.PhoneMode.get())"
                     % ("true" if at_this_pc else "false"), timeout=10)


def _open_phone_mode_panel(browser, at_this_pc):
    # STUB, disclosed: /api/phonemode is read for real and re-shaped to "on",
    # with a fixture address, so no test turns phone mode on for this PC.
    _stub_phone_mode(browser, at_this_pc)
    tap(browser, "#hr-phone-tools-btn")
    browser.wait_for("document.body.getAttribute('data-phone-tools') === 'open'", timeout=5)
    browser.wait_for("document.getElementById('hr-phone-mode-open').textContent.trim() === 'Phone mode: on'",
                     timeout=5)
    tap(browser, "#hr-phone-mode-open")
    browser.wait_for("window.PhoneModePanel.isOpen()", timeout=5)
    browser.wait_for("document.getElementById('phone-mode-wifi-url') !== null", timeout=10)
    # the panel opens with a short scale-in; measure it at rest
    browser.wait_for("document.getElementById('phone-mode-panel').getAnimations()"
                     ".every(function (a) { return a.playState === 'finished'; })", timeout=5)


def test_phone_mode_panel_opens_on_the_phone_and_fits(phone, browser):
    _open_phone_mode_panel(browser, at_this_pc=False)
    panel = _box(browser, "#phone-mode-panel")
    bar = _box(browser, "#hr-phone-bar")
    assert panel["left"] >= 0 and panel["right"] <= PHONE[0] + 0.5, panel
    assert panel["bottom"] <= bar["top"] + 1, "the panel runs under the bottom bar: %s" % panel
    assert _displayed(browser, "#phone-mode-switch-btn"), "Off is not reachable on the phone"
    assert browser.eval("document.getElementById('phone-mode-switch-btn').getBoundingClientRect().height") >= 44
    # the close X is thumb-sized AND sits on the title's line, not below it
    title, close = _box(browser, "#phone-mode-panel-title"), _box(browser, "#phone-mode-panel-close")
    assert close["bottom"] - close["top"] >= 44, close
    mid = lambda b: (b["top"] + b["bottom"]) / 2.0
    assert abs(mid(title) - mid(close)) <= 2, "the X sits %.0f px off the title's line" % (mid(close) - mid(title))


def test_on_the_phone_the_panel_draws_no_code_and_says_so(phone, browser):
    _open_phone_mode_panel(browser, at_this_pc=False)
    assert browser.eval("document.querySelectorAll('#phone-mode-panel .pm-qr, #phone-mode-panel img').length") == 0
    here = browser.eval("(document.querySelector('#phone-mode-panel [data-pm-on-phone]') || {}).textContent || ''")
    assert "You are already on your phone" in here, here
    assert browser.eval("document.getElementById('phone-mode-wifi-url').textContent").startswith("http://phone-fixture.test")


def test_at_the_pc_the_panel_still_draws_the_code(phone, browser):
    """The other polarity: at_this_pc true keeps the code and says nothing about phones."""
    _open_phone_mode_panel(browser, at_this_pc=True)
    assert browser.eval("document.querySelectorAll('#phone-mode-panel .pm-qr').length") >= 1
    assert browser.eval("document.querySelector('#phone-mode-panel [data-pm-on-phone]') === null")


def _chip_shown(browser):
    return browser.eval("(function(c){return !!c && !c.hidden && getComputedStyle(c).display !== 'none';})"
                        "(document.getElementById('phone-mode-chip'))")


def test_the_chip_follows_the_server_when_the_page_is_on_the_phone(phone, browser):
    """Addendum 1, item 2: the chip decides by address (this server is on
    127.0.0.1, so it is mounted here); the server's at_this_pc has the last
    word, so a phone on a localhost tunnel does not get the PC's warning."""
    _stub_phone_mode(browser, at_this_pc=False)
    assert not _chip_shown(browser), "the PC's warning chip shows on the phone"


def test_the_chip_still_shows_at_the_pc(phone, browser):
    """The other polarity: at_this_pc true and phone mode on -- the chip is there."""
    _stub_phone_mode(browser, at_this_pc=True)
    browser.wait_for("!!document.getElementById('phone-mode-chip') && !document.getElementById('phone-mode-chip').hidden",
                     timeout=10)
    assert _chip_shown(browser)


# =================================================== 3. the status row (row 6)

def test_the_status_row_shows_under_an_open_file_and_not_on_the_chat(phone, browser, project):
    assert not _displayed(browser, ".status-bar"), "the status row sits on the chat composer"
    _open_file_by_finger(browser, harness.FIXTURE_FILE)
    browser.wait_for("document.body.getAttribute('data-tab') === 'viewer'", timeout=15)
    browser.wait_for("document.getElementById('active-tab-name').getAttribute('data-full-path') === %s"
                     % json.dumps(harness.FIXTURE_FILE), timeout=30)
    for selector in ("#cursor-position", "#lang-status", "#connection-status"):
        assert _displayed(browser, selector), selector
    status = _box(browser, ".status-bar")
    bar = _box(browser, "#hr-phone-bar")
    editor = _box(browser, ".editor-pane")
    assert status["bottom"] <= bar["top"] + 1, (status, bar)
    assert editor["bottom"] <= status["top"] + 1, "the editor runs under the status row"


# ===================================================== 4. files (rows 7, 8, 10)

def test_a_big_file_asks_then_opens_edits_and_saves(phone, browser, project):
    _open_file_by_finger(browser, harness.BIG_FILE)
    browser.wait_for("document.getElementById('hr-phone-bigfile').classList.contains('is-showing')", timeout=30)
    note = browser.eval("document.getElementById('hr-phone-bigfile').textContent")
    assert "This file is large -- open it anyway?" in note, note
    assert "on the computer" not in note, "still sends the person to the PC: %s" % note
    open_btn = tap(browser, "#hr-bigfile-open")
    assert open_btn["h"] >= 44 and open_btn["w"] >= 44, open_btn
    browser.wait_for("!document.getElementById('hr-phone-bigfile').classList.contains('is-showing')", timeout=30)
    browser.wait_for("window.editorInstance && window.editorInstance.getModel()"
                     " && window.editorInstance.getModel().getLineCount() >= %d" % harness.BIG_LINE_COUNT,
                     timeout=60)
    _type_and_save(browser, project, harness.BIG_FILE, "# edited on the phone, big file\n")


def test_the_big_file_question_names_the_file_and_holds_save(phone, browser, project):
    """Found in the screenshot walk: under the question the path line said no
    file was selected and Save was live -- while the editor beneath still held
    the LAST file. The question names its file and Save waits for the answer."""
    _open_file_by_finger(browser, harness.FIXTURE_FILE)
    browser.wait_for("document.getElementById('active-tab-name').getAttribute('data-full-path') === %s"
                     % json.dumps(harness.FIXTURE_FILE), timeout=30)
    assert browser.eval("document.getElementById('save-file-btn').disabled") is False
    _open_file_by_finger(browser, harness.BIG_FILE)
    browser.wait_for("document.getElementById('hr-phone-bigfile').classList.contains('is-showing')", timeout=30)
    crumb = browser.eval("document.getElementById('breadcrumb-path').textContent")
    assert harness.BIG_FILE in crumb, "the path line does not name the large file: %r" % crumb
    assert browser.eval("document.getElementById('save-file-btn').disabled") is True,         "Save is live while the editor still holds the last file"
    assert float(browser.eval("getComputedStyle(document.getElementById('save-file-btn')).opacity")) < 0.6,         "Save is off but still looks ready"
    # the preview wraps like the editor: nothing runs off the side
    overflow = browser.eval("(function(b){return b.scrollWidth - b.clientWidth;})"
                            "(document.getElementById('hr-bigfile-body'))")
    assert overflow <= 1, "the preview scrolls sideways by %s px" % overflow
    # the other polarity: answered, Save is live again
    tap(browser, "#hr-bigfile-open")
    browser.wait_for("!document.getElementById('hr-phone-bigfile').classList.contains('is-showing')", timeout=30)
    browser.wait_for("document.getElementById('save-file-btn').disabled === false", timeout=10)


EDITOR_LAID_OUT = """(function(){
  var e = window.editorInstance; if (!e) return false;
  var r = e.getDomNode().getBoundingClientRect(), l = e.getLayoutInfo();
  return r.width > 0 && r.height > 0 && Math.abs(l.width - r.width) < 2 && Math.abs(l.height - r.height) < 2;
})()"""


def _type_and_save(browser, project, name, text):
    # The editor was hidden until the Viewer came up; a tap before it has
    # measured its new size maps to no line and focuses nothing (1 run in 3).
    # A person's tap comes long after; the test waits for the same moment.
    browser.wait_for(EDITOR_LAID_OUT, timeout=10)
    box = tap_in_place(browser, ".editor-pane .monaco-editor .view-line")
    try:
        browser.wait_for("document.activeElement && document.activeElement.tagName === 'TEXTAREA'", timeout=10)
    except Exception as exc:
        raise AssertionError("a tap on the text did not bring up typing: tapped %s; focus is on %s; %s; "
                             "editor layout %s -- %s" % (
            box, browser.eval("(function(a){return a ? a.tagName + '.' + String(a.className) : 'none';})"
                              "(document.activeElement)"), browser.eval(SHELL_STATE),
            browser.eval("JSON.stringify([window.editorInstance.getLayoutInfo().width,"
                         " window.editorInstance.getLayoutInfo().height,"
                         " window.editorInstance.getDomNode().getBoundingClientRect().toJSON()])"), exc))
    browser.send("Input.insertText", {"text": text})
    browser.wait_for("window.editorInstance.getModel().getValue().indexOf(%s) !== -1" % json.dumps(text.strip()),
                     timeout=10)
    tap(browser, "#save-file-btn")
    deadline = time.time() + 20
    while time.time() < deadline and text.strip() not in _read(project, name):
        time.sleep(0.2)
    assert text.strip() in _read(project, name), "the save never reached the disk"


def test_a_500_line_file_opens_straight_into_the_editor(phone, browser, project):
    """Polarity: a long but small file is never stopped by the question."""
    _open_file_by_finger(browser, MID_FILE)
    browser.wait_for("document.getElementById('active-tab-name').getAttribute('data-full-path') === %s"
                     % json.dumps(MID_FILE), timeout=30)
    browser.wait_for("window.editorInstance.getModel().getLineCount() >= 500", timeout=30)
    assert not browser.eval("document.getElementById('hr-phone-bigfile').classList.contains('is-showing')")
    _type_and_save(browser, project, MID_FILE, "# edited on the phone, 500 lines\n")


def test_folding_works_by_finger(phone, browser):
    _open_file_by_finger(browser, FOLD_FILE)
    browser.wait_for("document.getElementById('active-tab-name').getAttribute('data-full-path') === %s"
                     % json.dumps(FOLD_FILE), timeout=30)
    browser.wait_for("window.editorInstance.getModel().getValue().indexOf('fold-marker-second') !== -1", timeout=30)
    assert browser.eval("window.editorInstance.getOption(monaco.editor.EditorOption.folding)") is True
    browser.wait_for("document.querySelectorAll('.editor-pane .codicon-folding-expanded').length > 0", timeout=10)
    visible_before = browser.eval("document.querySelectorAll('.editor-pane .view-line').length")
    tap(browser, ".editor-pane .codicon-folding-expanded")
    browser.wait_for("document.querySelectorAll('.editor-pane .codicon-folding-collapsed').length > 0", timeout=10)
    visible_after = browser.eval("document.querySelectorAll('.editor-pane .view-line').length")
    assert visible_after < visible_before, (visible_before, visible_after)


def test_the_tab_x_closes_the_file_and_back_does_not(phone, browser):
    _open_file_by_finger(browser, harness.FIXTURE_FILE)
    browser.wait_for("document.body.getAttribute('data-tab') === 'viewer'", timeout=15)
    # back: the file stays open (the other polarity)
    tap(browser, "#hr-phone-back")
    browser.wait_for("document.body.getAttribute('data-tab') === 'chat'", timeout=5)
    assert browser.eval("window.PhoneShell.openFile()") == harness.FIXTURE_FILE
    _open_file_by_finger(browser, harness.FIXTURE_FILE)
    browser.wait_for("document.body.getAttribute('data-tab') === 'viewer'", timeout=15)
    close = tap(browser, ".editor-pane .editor-tab .tab-close")
    assert close["h"] >= 44 and close["w"] >= 44, close
    browser.wait_for("document.body.getAttribute('data-tab') === 'chat'", timeout=5)
    assert browser.eval("window.PhoneShell.openFile()") == ""
    assert browser.eval("document.getElementById('active-tab-name').getAttribute('data-full-path')") in ("", None)
    # and it STAYS closed: the load the X interrupted finishes after it and
    # must not bring the file back, not even for a moment (found red, 1 run in 3)
    time.sleep(1.5)
    assert browser.eval("window.PhoneShell.openFile()") == ""
    assert browser.eval("document.body.getAttribute('data-tab')") == "chat"


_SLOW_SIZE_CHECK = """(function(path){
  var real = window.fetch;
  window.fetch = function(url){
    var args = arguments;
    if (String(url).indexOf('/api/files/read?path=' + encodeURIComponent(path)) === 0) {
      return new Promise(function(r){ setTimeout(r, 1500); }).then(function(){ return real.apply(window, args); });
    }
    return real.apply(window, arguments);
  };
})(%s)"""

_UI_STATE_FILE = ("(function(){var x=new XMLHttpRequest();x.open('GET','/api/project/ui-state',false);"
                  "x.send();try{return JSON.parse(x.responseText).lastOpenFile||'';}catch(e){return 'ERR';}})()")


def test_an_x_during_the_size_check_never_hands_the_file_to_the_editor(phone, browser):
    """Found red in a full check run (1 in 3): the X landed while the phone was
    still asking how big the file was, and the editor opened the file anyway
    afterwards -- relabelling the tab and recording it as the last open file,
    so a reload brought back a file the person had closed. STUB, disclosed:
    the size check is slowed in the page so the X lands inside it every run."""
    browser.eval(_SLOW_SIZE_CHECK % json.dumps(harness.FIXTURE_FILE))
    _open_file_by_finger(browser, harness.FIXTURE_FILE)
    browser.wait_for("document.body.getAttribute('data-tab') === 'viewer'", timeout=15)
    browser.eval("""window.__tabPaths = [];
      new MutationObserver(function(){
        window.__tabPaths.push(document.getElementById('active-tab-name').getAttribute('data-full-path') || '');
      }).observe(document.getElementById('active-tab-name'), {attributes: true});""")
    tap(browser, ".editor-pane .editor-tab .tab-close")
    browser.wait_for("document.body.getAttribute('data-tab') === 'chat'", timeout=5)
    time.sleep(3)  # the slowed check (1.5 s) and any open it would start have finished
    seen = browser.eval("window.__tabPaths")
    assert harness.FIXTURE_FILE not in seen, "the closed file was handed to the editor: %s" % seen
    assert browser.eval("document.getElementById('active-tab-name').getAttribute('data-full-path')") in ("", None)
    assert browser.eval("window.PhoneShell.openFile()") == ""
    assert browser.eval(_UI_STATE_FILE) != harness.FIXTURE_FILE, "the closed file would come back on reload"


def test_a_closed_file_does_not_come_back_on_reload_and_a_backed_out_one_does(phone, browser):
    """The X means closed: the IDE's "reopen the last file" record forgets it.
    The other polarity: the back arrow only leaves the file, so it is kept."""
    _open_file_by_finger(browser, harness.FIXTURE_FILE)
    browser.wait_for("document.body.getAttribute('data-tab') === 'viewer'", timeout=15)
    browser.wait_for("%s === %s" % (_UI_STATE_FILE, json.dumps(harness.FIXTURE_FILE)), timeout=10)
    tap(browser, "#hr-phone-back")
    browser.wait_for("document.body.getAttribute('data-tab') === 'chat'", timeout=5)
    time.sleep(0.5)
    assert browser.eval(_UI_STATE_FILE) == harness.FIXTURE_FILE, "back forgot the file"
    _open_file_by_finger(browser, harness.FIXTURE_FILE)
    browser.wait_for("document.body.getAttribute('data-tab') === 'viewer'", timeout=15)
    browser.wait_for("window.editorInstance.getModel().getValue().length > 0", timeout=30)
    tap(browser, ".editor-pane .editor-tab .tab-close")
    browser.wait_for("document.body.getAttribute('data-tab') === 'chat'", timeout=5)
    browser.wait_for("%s === ''" % _UI_STATE_FILE, timeout=10)


def test_a_late_reopen_does_not_move_the_person_or_replace_their_file(phone, browser):
    """The IDE reopens yesterday's file after Monaco loads -- which on a phone
    can be AFTER the first touch. Found by this suite (7 of 10 runs red before
    the fix): the late reopen shut the Files sheet and took over the screen."""
    tap(browser, "#hr-bar-files")
    browser.wait_for(
        "Math.abs(document.querySelector('.file-explorer').getBoundingClientRect().bottom"
        " - document.getElementById('hr-phone-bar').getBoundingClientRect().top) < 2", timeout=10)
    browser.eval("void window.openFileInEditor(%s, {restore: true})" % json.dumps(FOLD_FILE))
    browser.wait_for("document.getElementById('active-tab-name').getAttribute('data-full-path') === %s"
                     % json.dumps(FOLD_FILE), timeout=30)
    assert browser.eval("document.body.getAttribute('data-tab')") == "chat", "a reopen moved the person"
    assert browser.eval("document.body.getAttribute('data-sheet')") == "files", "a reopen shut the Files sheet"

    # the other polarity: a file the person taps DOES open and move them
    time.sleep(0.25)  # the sheet's 180 ms slide
    tap(browser, '.file-explorer [data-path=%s]' % json.dumps(MID_FILE))
    browser.wait_for("document.getElementById('active-tab-name').getAttribute('data-full-path') === %s"
                     % json.dumps(MID_FILE), timeout=30)
    browser.wait_for("document.body.getAttribute('data-tab') === 'viewer'", timeout=10)

    # and a reopen after that is dropped, not laid over their file
    dropped = browser.eval("window.openFileInEditor(%s, {restore: true})" % json.dumps(FOLD_FILE))
    assert dropped is False, dropped
    assert browser.eval("document.getElementById('active-tab-name').getAttribute('data-full-path')") == MID_FILE


# ============================================== 5. the roster grip (row 9)

ROSTER_STUB = """(function(){
  // STUB, disclosed: the model list is served from here and every save is
  // recorded here, so reordering never writes this tree's own roster.
  if (!window.__rosterRealFetch) { window.__rosterRealFetch = window.fetch; }
  var real = window.__rosterRealFetch;
  function agent(id, name) {
    return {id: id, name: name, provider: 'anthropic', model: 'fixture-model', api_key: '',
            enabled: true, parameters: {}};
  }
  window.__roster = [agent('fx-a', 'Alpha'), agent('fx-b', 'Bravo'), agent('fx-c', 'Charlie')];
  window.__rosterPosts = [];
  function json(body) {
    return Promise.resolve(new Response(JSON.stringify(body),
      {status: 200, headers: {'Content-Type': 'application/json'}}));
  }
  window.fetch = function (url, opts) {
    var u = String(url && url.url || url);
    if (u.indexOf('/api/agents/reorder') !== -1) {
      // rosterdrag: one save carries the whole order
      var order = JSON.parse(opts.body).order;
      window.__rosterPosts.push({action: 'reorder', order: order});
      window.__roster.sort(function (a, b) { return order.indexOf(a.id) - order.indexOf(b.id); });
      window.__roster.forEach(function (a, n) { a.parameters.roster_order = n; });
      return json({status: 'success', order: order, seq: window.__rosterPosts.length});
    }
    if (u.indexOf('/api/agents/manage') !== -1) {
      var body = JSON.parse(opts.body);
      window.__rosterPosts.push(body);
      window.__roster.forEach(function (a) {
        if (a.id === body.agent_id && body.agent && body.agent.parameters) {
          Object.assign(a.parameters, body.agent.parameters);
        }
      });
      return json({ok: true});
    }
    if (u.indexOf('/api/agents/keys') !== -1) { return json({keys: []}); }
    if (/\\/api\\/agents(\\?|$)/.test(u)) { return json({agents: JSON.parse(JSON.stringify(window.__roster))}); }
    return real(url, opts);
  };
  return true;
})()"""


def _roster_names(browser):
    return json.loads(browser.eval(
        "JSON.stringify(Array.prototype.map.call(document.querySelectorAll('#hr-sheet-body .hr-roster-row'),"
        " function(r){ return r.querySelector('.hr-roster-row-name').textContent; }))"))


def _open_roster(browser):
    browser.eval(ROSTER_STUB)
    tap(browser, "#hr-bar-settings")
    browser.wait_for("document.querySelector('#hr-sheet-body [data-settings-section=\"model-providers\"]') !== null",
                     timeout=15)
    time.sleep(0.25)  # the sheet's 180 ms slide
    tap(browser, '#hr-sheet-body [data-settings-section="model-providers"]')
    browser.wait_for("document.querySelectorAll('#hr-sheet-body .hr-roster-row').length === 3", timeout=15)
    assert _roster_names(browser) == ["Alpha", "Bravo", "Charlie"]


def _grip(name):
    return '#hr-sheet-body .hr-roster-row[data-roster-card="%s"] .hr-roster-grip' % name


def test_the_roster_grip_shows_and_reorders_by_finger(phone, browser):
    _open_roster(browser)
    grip = _box(browser, _grip("fx-c"))
    assert grip["shown"], "the reorder grip is hidden on the phone"
    assert grip["w"] >= 44 and grip["h"] >= 44, grip
    assert browser.eval("getComputedStyle(document.querySelector(%s)).opacity" % json.dumps(_grip("fx-c"))) == "1"

    # a tap that does not move reorders nothing (the other polarity)
    tap(browser, _grip("fx-c"))
    time.sleep(0.4)
    assert browser.eval("window.__rosterPosts.length") == 0

    drag(browser, _grip("fx-c"), '#hr-sheet-body .hr-roster-row[data-roster-card="fx-a"]')
    browser.wait_for("window.__rosterPosts.length >= 1", timeout=10)
    assert browser.eval("window.__rosterPosts.length") == 1, "one save for the whole order"
    browser.wait_for("document.querySelector('#hr-sheet-body .hr-roster-row .hr-roster-row-name')"
                     ".textContent === 'Charlie'", timeout=10)
    assert _roster_names(browser) == ["Charlie", "Alpha", "Bravo"]


def test_the_roster_grip_moves_a_model_with_the_arrow_keys(phone, browser):
    _open_roster(browser)
    browser.eval("document.querySelector(%s).focus()" % json.dumps(_grip("fx-a")))
    # rosterdrag: a plain arrow moves nothing (a focused grip must not move a
    # model when the person meant to scroll) ...
    key(browser, "ArrowDown", "ArrowDown")
    time.sleep(0.4)
    assert browser.eval("window.__rosterPosts.length") == 0
    # ... Alt+Down does
    key(browser, "ArrowDown", "ArrowDown", modifiers=1)
    browser.wait_for("window.__rosterPosts.length >= 1", timeout=10)
    browser.wait_for("document.querySelector('#hr-sheet-body .hr-roster-row .hr-roster-row-name')"
                     ".textContent === 'Bravo'", timeout=10)
    assert _roster_names(browser) == ["Bravo", "Alpha", "Charlie"]


# ======================================================= 6. the PC is unchanged

def test_the_pc_layout_is_unchanged(browser, server):
    _boot(browser, server, DESKTOP, mobile=False)
    assert not _displayed(browser, "#hr-phone-tools-btn"), "the phone's More button shows on the PC"
    assert _displayed(browser, ".composer-chips")
    assert _displayed(browser, ".status-bar")
    assert browser.eval("document.body.hasAttribute('data-phone-tools')") is False
