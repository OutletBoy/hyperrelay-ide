"""settingslift S5 captures: a model's defaults, walked the way a beginner meets them.

Not a test (pytest collects test_*.py). Run:  py tests/settings_redesign/capture_settingslift_s5.py
Writes docs/superpowers/handbacks/2026-09-24-settingslift-s5-OPUS-1/: PNG frames,
side-by-side sheets against the mockup-v2 Model & providers frame, and walk.txt
(every real click or tap and what it did).

Order: the model list a new person sees first; opening a model; the Defaults
panel; choosing Extra high; Longest reply Custom; More options with the Coming
soon rows; Save, and the saved values read back on reopen; Reset to follow the
model again; a model whose effort is Coming soon; Add a model's defaults -- at
1280x800 with the mouse and 390x844 with touch.

Real server on a port the PC picks (tests/lib_phone_shell_harness.py), real
Chromium through Playwright, the in-page fake roster (no roster file, no key:
every key preview is "fake***000N"). A frame whose visible text holds this
computer's user or machine name is WITHHELD, never written; the guard is
proved to fire by a planted positive control at the start.
"""
import json
import os
import pathlib
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "tests"))

import lib_phone_shell_harness as harness  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

OUT = os.path.join(REPO, "docs", "superpowers", "handbacks", "2026-09-24-settingslift-s5-OPUS-1")
MOCK = pathlib.Path(REPO, "docs", "superpowers", "audits", "2026-09-22", "settingslift",
                    "mockup-v2.html").as_uri()
FAKE = os.path.join(HERE, "browser-helpers", "sf1c-fake-roster.js")
DESKTOP = {"width": 1280, "height": 800}
PHONE = {"width": 390, "height": 844}
PRIVATE = [v for v in (os.environ.get("USERNAME"), os.environ.get("COMPUTERNAME")) if v and len(v) > 2]
OPUS = '[data-card-edit-view="claude-opus"]'

walk = []
withheld = []
page_errors = []


def say(line):
    walk.append(line)
    print(line)


def leaks(page):
    text = page.evaluate("document.body.innerText").lower()
    return [p for p in PRIVATE if p.lower() in text]


def shot(page, name, selector=None):
    page.wait_for_timeout(300)
    if leaks(page):
        withheld.append(name)
        say("WITHHELD %s (private text on screen)" % name)
        return None
    path = os.path.join(OUT, name + ".png")
    if selector:
        page.locator(selector).first.screenshot(path=path)
    else:
        page.screenshot(path=path)
    say("frame %s" % name)
    return path


def point(page, selector):
    loc = page.locator(selector).first
    loc.scroll_into_view_if_needed()
    box = loc.bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def click(page, selector, what):
    x, y = point(page, selector)
    page.mouse.click(x, y)
    say("click: %s at (%d,%d)" % (what, x, y))
    page.wait_for_timeout(250)


def tap(page, selector, what):
    x, y = point(page, selector)
    page.touchscreen.tap(x, y)
    say("tap: %s at (%d,%d)" % (what, x, y))
    page.wait_for_timeout(250)


def text(page, selector):
    return page.evaluate("(function(s){var n=document.querySelector(s);return n?n.innerText.trim():null;})(%s)"
                         % json.dumps(selector))


def checked(page, selector):
    return page.evaluate("(function(s){return Array.from(document.querySelectorAll(s))"
                         ".filter(function(b){return b.getAttribute('aria-checked')==='true';})"
                         ".map(function(b){return b.textContent.trim();});})(%s)" % json.dumps(selector))


def last_update(page, agent_id):
    return page.evaluate("(function(id){var l=window.__sf1cFake.log.filter(function(b){"
                         "return b.action==='update'&&b.agent_id===id;});return l.length?l[l.length-1]:null;})(%s)"
                         % json.dumps(agent_id))


def open_roster(page, url, phone):
    page.goto(url)
    page.wait_for_function("window.settingsModal !== undefined && window.SettingsShell !== undefined",
                           timeout=60000)
    page.evaluate(open(FAKE, encoding="utf-8").read())
    if phone:
        page.wait_for_function("document.body.getAttribute('data-shell') === 'phone'", timeout=45000)
        page.evaluate("window.PhoneShell.openSheet('settings');"
                      " window.SettingsPhoneSheet.showLevelB('model-providers')")
    else:
        page.evaluate("window.settingsModal.open({section: 'model-providers'})")
    page.wait_for_function("document.querySelectorAll('[data-roster-card]').length > 2", timeout=20000)
    page.wait_for_timeout(500)


def wait_panel(page, dlg):
    page.wait_for_function("(function(s){return document.querySelector(s)!==null;})(%s)"
                           % json.dumps(dlg + ' [data-knobs-loaded="1"]'), timeout=20000)
    page.wait_for_timeout(300)


def walk_one(page, url, tag, press, phone):
    open_roster(page, url, phone)
    page.evaluate("(function(){var r=document.querySelector('[data-roster]');"
                  "if(r) r.scrollIntoView({block:'start'});})()")
    say("  list: %s; add button: %r" % (text(page, "[data-roster-count]"), text(page, "[data-add-model]")))
    shot(page, "%s-01-your-models" % tag)

    press(page, '[data-roster-card="claude-opus"] [data-card-open]', "Claude Opus row")
    wait_panel(page, OPUS)
    say("  -> title %r; line %r" % (text(page, OPUS + " [data-defaults-title]"),
                                    text(page, OPUS + " [data-defaults-line]")))
    say("  -> effort checked %r; default tag in row: %r" % (
        checked(page, OPUS + " [data-effort-level]"),
        "Default for Claude Opus 5.5" in (text(page, OPUS + ' [data-knob="thinking"]') or "")))
    page.locator(OPUS + " [data-defaults-title]").scroll_into_view_if_needed()
    shot(page, "%s-02-defaults-panel" % tag)

    press(page, OPUS + ' [data-effort-level="xhigh"]', "Effort: Extra high")
    say("  -> checked %r; meaning %r" % (checked(page, OPUS + " [data-effort-level]"),
                                         text(page, OPUS + " [data-effort-meaning]")))
    shot(page, "%s-03-extra-high" % tag)

    press(page, OPUS + ' [data-reply-mode="max"]', "Longest reply: Max")
    say("  -> %r" % text(page, OPUS + " [data-reply-help]"))
    press(page, OPUS + ' [data-reply-mode="custom"]', "Longest reply: Custom")
    page.locator(OPUS + " [data-reply-custom]").fill("4000")
    say("  typed 4000 into the Longest reply box")
    say("  -> %r" % text(page, OPUS + " [data-reply-help]"))
    shot(page, "%s-04-longest-reply-custom" % tag)

    press(page, OPUS + " [data-knob-more]", "More options")
    say("  -> fold expanded %r; parked rows %d" % (
        page.get_attribute(OPUS + " [data-knob-more]", "aria-expanded"),
        page.locator(OPUS + ' [data-knob-parked="1"]').count()))
    page.locator(OPUS + ' [data-knob="system_prompt"]').scroll_into_view_if_needed()
    say("  -> custom instructions row: %r" % text(page, OPUS + ' [data-knob="system_prompt"]'))
    shot(page, "%s-05-more-options-coming-soon" % tag)
    page.locator(OPUS + ' [data-knob="streaming"]').scroll_into_view_if_needed()
    say("  -> parked switches: tool use %r / streaming %r; track colours %r" % (
        text(page, OPUS + ' [data-knob="tool_use"] [data-knob-state]'),
        text(page, OPUS + ' [data-knob="streaming"] [data-knob-state]'),
        page.evaluate("Array.from(document.querySelectorAll('%s .hr-roster-knob-switch')).map(function(n){"
                      "return getComputedStyle(n).backgroundColor;})" % OPUS)))
    shot(page, "%s-05b-parked-switches-grey" % tag)

    before = len(page.evaluate("window.__sf1cFake.log"))
    press(page, OPUS + " [data-edit-save]", "Save changes")
    page.wait_for_function("window.__sf1cFake.log.length > %d" % before, timeout=10000)
    sent = last_update(page, "claude-opus")
    say("  -> POST /api/agents/manage update claude-opus parameters=%s" % json.dumps(sent["agent"]["parameters"],
                                                                                   sort_keys=True))
    page.wait_for_timeout(600)
    press(page, '[data-roster-card="claude-opus"] [data-card-open]', "Claude Opus row again")
    wait_panel(page, OPUS)
    say("  -> reopened: effort %r; reply %r; box %r" % (
        checked(page, OPUS + " [data-effort-level]"), checked(page, OPUS + " [data-reply-mode]"),
        page.input_value(OPUS + " [data-reply-custom]")))
    page.locator(OPUS + " [data-defaults-title]").scroll_into_view_if_needed()
    shot(page, "%s-06-saved-and-reopened" % tag)

    page.locator(OPUS + " [data-reply-custom]").fill("100")
    say("  typed 100 into the Longest reply box")
    say("  -> invalid %r; %r" % (page.get_attribute(OPUS + ' [data-knob="max_tokens"]', "data-invalid"),
                                text(page, OPUS + " [data-reply-help]")))
    page.locator(OPUS + ' [data-knob="max_tokens"]').scroll_into_view_if_needed()
    shot(page, "%s-06b-longest-reply-under-256" % tag)
    press(page, OPUS + ' [data-knob="max_tokens"] [data-knob-reset]', "Longest reply Reset")
    say("  -> reply %r; %r" % (checked(page, OPUS + " [data-reply-mode]"),
                              text(page, OPUS + " [data-reply-help]")))
    shot(page, "%s-06c-longest-reply-reset" % tag)

    press(page, OPUS + ' [data-knob="thinking"] [data-knob-reset]', "Effort Reset")
    say("  -> checked %r (the model default)" % checked(page, OPUS + " [data-effort-level]"))
    shot(page, "%s-07-effort-reset" % tag)
    before = len(page.evaluate("window.__sf1cFake.log"))
    press(page, OPUS + " [data-edit-save]", "Save changes")
    page.wait_for_function("window.__sf1cFake.log.length > %d" % before, timeout=10000)
    params = last_update(page, "claude-opus")["agent"]["parameters"]
    say("  -> saved; reasoning_effort present: %s (absent = follows the model)" % ("reasoning_effort" in params))
    say("  -> saved; max_tokens_mode present: %s, max_tokens present: %s (absent = Automatic)" % (
        "max_tokens_mode" in params, "max_tokens" in params))
    page.wait_for_timeout(600)
    press(page, '[data-roster-card="claude-opus"] [data-card-open]', "Claude Opus row again")
    wait_panel(page, OPUS)
    say("  -> reopened: effort %r; reply %r" % (checked(page, OPUS + " [data-effort-level]"),
                                               checked(page, OPUS + " [data-reply-mode]")))
    page.locator(OPUS + ' [data-knob="max_tokens"]').scroll_into_view_if_needed()
    shot(page, "%s-07b-reset-saved-and-reopened" % tag)
    press(page, OPUS + " [data-edit-cancel]", "Cancel")
    page.wait_for_timeout(400)

    gpt = '[data-card-edit-view="gpt-main"]'
    press(page, '[data-roster-card="gpt-main"] [data-card-open]', "GPT main row")
    wait_panel(page, gpt)
    say("  -> effort row: %r" % text(page, gpt + ' [data-knob="thinking"]'))
    page.locator(gpt + " [data-defaults-title]").scroll_into_view_if_needed()
    shot(page, "%s-08-effort-coming-soon-for-gpt" % tag)
    press(page, gpt + " [data-edit-cancel]", "Cancel")

    press(page, "[data-add-model]", "Add a model")
    page.wait_for_selector("[data-add-dialog] [data-add-provider]", timeout=5000)
    page.select_option("[data-add-provider]", "anthropic")
    say("  chose provider anthropic")
    page.wait_for_function("document.querySelector('[data-add-model-select] option[value=\"claude-opus-5-5\"]')"
                           " !== null", timeout=8000)
    page.select_option("[data-add-model-select]", "claude-opus-5-5")
    say("  chose model claude-opus-5-5")
    press(page, "[data-add-dialog] .hr-roster-advanced-summary", "Defaults for this model")
    page.wait_for_selector("[data-add-knobs] [data-effort-seg]", timeout=8000)
    say("  -> add dialog effort default: %r" % page.evaluate(
        "Array.from(document.querySelectorAll('[data-add-knobs] [data-effort-default]'))"
        ".map(function(b){return b.textContent.trim();})"))
    page.locator("[data-add-knobs] [data-effort-seg]").scroll_into_view_if_needed()
    shot(page, "%s-09-add-a-model-defaults" % tag)
    press(page, "[data-add-dialog] [data-add-cancel], [data-add-dialog] .hr-roster-dialog-close", "Close")


def mock_frames(browser):
    page = browser.new_page(viewport={"width": 1400, "height": 900})
    page.goto(MOCK)
    frames = page.query_selector_all("#model-providers .frame")
    out = {}
    for i, kind in enumerate(("d", "p")):
        path = os.path.join(OUT, "_mock-model-providers-%s.png" % kind)
        frames[i].scroll_into_view_if_needed()
        frames[i].screenshot(path=path)
        out[kind] = path
    page.close()
    return out


def sheet(ours, mock, name):
    a, b = Image.open(ours), Image.open(mock)
    h = max(a.height, b.height) + 28
    img = Image.new("RGB", (a.width + b.width + 24, h), (24, 24, 27))
    img.paste(a, (0, 28))
    img.paste(b, (a.width + 24, 28))
    d = ImageDraw.Draw(img)
    d.text((8, 8), "BUILT (this run)", fill=(228, 228, 231))
    d.text((a.width + 32, 8), "MOCKUP-V2 AFTER", fill=(228, 228, 231))
    img.save(os.path.join(OUT, name + ".png"))
    say("sheet %s" % name)


def main():
    os.makedirs(OUT, exist_ok=True)
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    server = harness.Server(project)
    server.start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            mocks = mock_frames(browser)
            dctx = browser.new_context(viewport=DESKTOP, device_scale_factor=1)
            page = dctx.new_page()
            page.on("pageerror", lambda e: page_errors.append("desktop: %s" % e))
            page.goto(server.url)
            if PRIVATE:
                page.evaluate("(function(t){var d=document.createElement('div');d.id='cap-plant';"
                              "d.textContent=t;document.body.appendChild(d);})(%s)" % json.dumps(PRIVATE[0]))
                assert leaks(page), "privacy guard did not see planted text"
                page.evaluate("document.getElementById('cap-plant').remove()")
                say("privacy guard: positive control fired on planted text")
            say("== computer 1280x800 ==")
            walk_one(page, server.url, "d", click, False)
            dctx.close()
            pctx = browser.new_context(viewport=PHONE, device_scale_factor=2, is_mobile=True, has_touch=True)
            page = pctx.new_page()
            page.on("pageerror", lambda e: page_errors.append("phone: %s" % e))
            say("== phone 390x844 ==")
            walk_one(page, server.url, "p", tap, True)
            pctx.close()
            for tag in ("d", "p"):
                for n in ("01-your-models", "02-defaults-panel"):
                    ours = os.path.join(OUT, "%s-%s.png" % (tag, n))
                    if os.path.exists(ours):
                        sheet(ours, mocks[tag], "%s-%s-beside-mockup" % (tag, n))
            browser.close()
    finally:
        server.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)
    for path in pathlib.Path(OUT).glob("_mock-*.png"):
        path.unlink()
    say("page errors: %d %s" % (len(page_errors), json.dumps(page_errors)))
    say("withheld frames: %d %s" % (len(withheld), json.dumps(withheld)))
    with open(os.path.join(OUT, "walk.txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("settingslift S5 capture walk, %s\n" % time.strftime("%Y-%m-%d %H:%M"))
        handle.write("\n".join(walk) + "\n")
    return 1 if (page_errors or withheld) else 0


if __name__ == "__main__":
    sys.exit(main())
