"""b1-fix -- the speech diagnostics line never lands on <body> (desktop 1280x800).

Plan: docs/PLANS/done/ide-phone/2026-09-22-b1-fix-the-diagnostics-line-lands-in-the-page-grid.md
Reproduction: docs/superpowers/handbacks/2026-09-22-b1-desktop-collapse-repro.md

`body.ide` is a CSS grid. A paragraph appended straight to <body> is
auto-placed into an implicit grid row and the row carrying the rail,
explorer, editor and chat drops to 248 px. Opening Settings used to do
exactly that: the voice <select> had no parent when its voice list was
painted, and the host fell back to document.body.

This test is the reproduction made a test: a real browser, the real
server on a port this PC hands out, a stubbed speechSynthesis whose
voices arrive 250 ms after load (the Chrome-on-Windows shape), then
Settings opened the way the user opens it.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

DESKTOP = (1280, 800)
ROW_TOLERANCE_PX = 2

VOICES = [
    {"name": "Microsoft David - English (United States)", "voiceURI": "Microsoft David - English (United States)",
     "lang": "en-US", "localService": True, "default": True},
    {"name": "Microsoft Zira - English (United States)", "voiceURI": "Microsoft Zira - English (United States)",
     "lang": "en-US", "localService": True, "default": False},
    {"name": "Google US English", "voiceURI": "Google US English",
     "lang": "en-US", "localService": False, "default": False},
    {"name": "Google UK English Female", "voiceURI": "Google UK English Female",
     "lang": "en-GB", "localService": False, "default": False},
    {"name": "Google Deutsch", "voiceURI": "Google Deutsch",
     "lang": "de-DE", "localService": False, "default": False},
]

VOICE_STUB = """
(() => {
  const list = %s;
  class FakeSynth extends EventTarget {
    constructor() { super(); this._ready = false; this.speaking = false; this.pending = false;
                    this.paused = false; this.onvoiceschanged = null; }
    getVoices() { return this._ready ? list.map(v => Object.assign({}, v)) : []; }
    speak(_u) {} cancel() {} pause() {} resume() {}
  }
  const s = new FakeSynth();
  Object.defineProperty(window, 'speechSynthesis', { value: s, configurable: true, writable: true });
  setTimeout(() => {
    s._ready = true;
    const e = new Event('voiceschanged');
    s.dispatchEvent(e);
    if (typeof s.onvoiceschanged === 'function') s.onvoiceschanged(e);
  }, 250);
})();
""" % json.dumps(VOICES)

LAYOUT = r"""
(() => {
  const h = (sel) => { const e = document.querySelector(sel);
                       return e ? Math.round(e.getBoundingClientRect().height) : null; };
  const onBody = Array.from(document.body.children)
    .filter((c) => c.classList && c.classList.contains('hr-speech-diagnostics'))
    .map((c) => c.tagName.toLowerCase() + (c.id ? '#' + c.id : ''));
  const lines = Array.from(document.querySelectorAll('.hr-speech-diagnostics'));
  return {
    editor: h('.editor-pane'),
    chat: h('#chat-pane'),
    explorer: h('.file-explorer'),
    rows: getComputedStyle(document.body).gridTemplateRows,
    diagnostics_on_body: onBody,
    diagnostics_total: lines.length,
    diagnostics_in_settings: lines.filter((l) => !!l.closest('#settings-modal')).length,
    diagnostics_text: lines.length ? lines[0].textContent : null,
  };
})()
"""

# Where the line sits once the Speech tab is showing: under the voice picker,
# never beside it (a line beside the picker cut the voice name off).
PLACEMENT = r"""
(() => {
  const line = document.querySelector('#settings-modal .hr-speech-diagnostics');
  const sel = line && line.parentElement ? line.parentElement.querySelector('select') : null;
  const r = (e) => { const b = e.getBoundingClientRect();
                     return [Math.round(b.x), Math.round(b.y), Math.round(b.width), Math.round(b.height)]; };
  return {
    line: line ? r(line) : null,
    select: sel ? r(sel) : null,
  };
})()
"""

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


@pytest.fixture
def desktop(browser, server):
    browser.send("Page.addScriptToEvaluateOnNewDocument", {"source": VOICE_STUB})
    harness.load_at(browser, server.url, DESKTOP, mobile=False)
    browser.wait_for("document.body.classList.contains('ide')", timeout=45)
    browser.wait_for("window.settingsModal && typeof window.settingsModal.open === 'function'", timeout=45)
    browser.wait_for("window.ReadAloudSettings !== undefined", timeout=15)
    browser.wait_for("document.querySelector('.editor-pane') !== null", timeout=45)
    # The stub's voices arrive at 250 ms; Settings opens after they are in.
    browser.wait_for("window.speechSynthesis.getVoices().length === %d" % len(VOICES), timeout=15)
    return browser


def _open_settings_and_wait(browser):
    browser.eval("Promise.resolve(window.settingsModal.open()).then(() => true)")
    browser.wait_for("document.querySelector('.hr-speech-diagnostics') !== null", timeout=15)
    # One frame for layout to settle after the insertion.
    browser.eval("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))")
    return browser.eval(LAYOUT)


def test_read_aloud_settings_diagnostics_never_on_body_and_ide_row_holds(desktop):
    before = desktop.eval(LAYOUT)
    assert before["diagnostics_total"] == 0, before
    assert before["editor"] and before["editor"] > 400, before

    after_open = _open_settings_and_wait(desktop)
    report = json.dumps({"before": before, "after_open": after_open})

    # The bug itself: the diagnostics paragraph is a direct child of <body>.
    assert after_open["diagnostics_on_body"] == [], report
    # The line still exists, and it lives inside the speech settings surface.
    assert after_open["diagnostics_total"] == 1, report
    assert after_open["diagnostics_in_settings"] == 1, report
    # speechdiag D4: plain wording; a 1280x800 desktop names "this computer".
    assert "voices on this computer" in (after_open["diagnostics_text"] or ""), report
    # What the user sees: the IDE row keeps its full height.
    for key in ("editor", "chat", "explorer"):
        assert abs(after_open[key] - before[key]) <= ROW_TOLERANCE_PX, report

    desktop.eval("document.querySelector('#settings-modal [data-section-id=\"speech\"]').click(), true")
    desktop.eval("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))")
    placed = desktop.eval(PLACEMENT)
    report = json.dumps({"after_open": after_open, "placement": placed})
    assert placed["line"] and placed["select"], report
    assert placed["line"][2] > 0 and placed["line"][3] > 0, report
    # Under the picker, not beside it.
    assert placed["line"][1] >= placed["select"][1] + placed["select"][3] - 1, report

    desktop.eval("Promise.resolve(window.settingsModal.close()).then(() => true)")
    desktop.eval("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))")
    after_close = desktop.eval(LAYOUT)
    report = json.dumps({"before": before, "after_open": after_open, "after_close": after_close})
    assert after_close["diagnostics_on_body"] == [], report
    for key in ("editor", "chat", "explorer"):
        assert abs(after_close[key] - before[key]) <= ROW_TOLERANCE_PX, report
