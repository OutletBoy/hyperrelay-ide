"""Capture the sf-1c before/after contact sheet: Settings > Model & providers,
the model list at rest, the Add model flow at each step, and one model's edit
view, at 1280x800 (desktop) and 390x844 (phone shell).

Run:  py tests/settings_redesign/capture_sf1c_contact_sheet.py before   (on master code)
      py tests/settings_redesign/capture_sf1c_contact_sheet.py after    (on sf-1c code)
      py tests/settings_redesign/capture_sf1c_contact_sheet.py sheet    (write the HTML)

Real server on an ephemeral port (never 8080), real page. The roster routes
are answered by tests/settings_redesign/browser-helpers/sf1c-fake-roster.js inside the page:
every key shown is the literal "fake***000N" and no roster file is read or
written, so no real key ever reaches a screenshot.
"""
import html
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, os.path.join(REPO, "tests"))

from cdp.driver import Chrome  # noqa: E402
import lib_phone_shell_harness as harness  # noqa: E402

OUT = os.path.join(REPO, "docs", "superpowers", "handbacks", "sf-1c-evidence")
FAKE = os.path.join(HERE, "browser-helpers", "sf1c-fake-roster.js")
LAYOUTS = [("desktop", (1280, 800), False), ("phone", (390, 844), True)]

# Each step: (file stem, caption, js to run before the shot or None).
BEFORE_STEPS = [
    ("rest", "Model list at rest", None),
    ("add-opened", "After clicking Add model (what the LA saw: nothing moves)",
     "document.querySelector('[data-add-model]').click()"),
    ("add-form", "The Add form, scrolled to by hand (it was painted under every card)",
     "document.querySelector('[data-add-form]').scrollIntoView({block:'start'})"),
    ("add-provider", "Add form, provider chosen",
     "(function(){var p=document.querySelector('[data-add-provider]');p.value='openai';"
     "p.dispatchEvent(new Event('change'));})()"),
    ("model-detail", "One model (every knob is on the card)",
     "document.querySelector('[data-roster-card]').scrollIntoView({block:'start'})"),
]

AFTER_STEPS = [
    ("rest", "Model list at rest", None),
    ("add-1-provider", "Add model, step 1: provider (focused on open)",
     "document.querySelector('[data-add-model]').click()"),
    ("add-2-key", "Step 2: key -- saved keys by name, never by value",
     "(function(){var p=document.querySelector('[data-add-provider]');p.value='openai';"
     "p.dispatchEvent(new Event('change',{bubbles:true}));})()"),
    ("add-3-model", "Step 3: model, searched",
     "(function(){var k=document.querySelector('[data-add-key-select]');"
     "var o=k.querySelector('option[data-key-agent]');k.value=o.value;"
     "k.dispatchEvent(new Event('change',{bubbles:true}));"
     "var s=document.querySelector('[data-add-model-search]');s.value='mini';"
     "s.dispatchEvent(new Event('input',{bubbles:true}));})()"),
    ("add-4-name", "Step 4: optional display name, ready to save",
     "(function(){var m=document.querySelector('[data-add-model-select]');m.value='gpt-5.2-mini';"
     "m.dispatchEvent(new Event('change',{bubbles:true}));"
     "var n=document.querySelector('[data-add-name]');n.value='GPT mini';"
     "n.dispatchEvent(new Event('input',{bubbles:true}));})()"),
    ("add-5-saved", "Saved: the new model is in the list",
     "document.querySelector('[data-add-save]').click()"),
    ("row-menu", "A model's ... menu",
     "document.querySelector('[data-roster-card=\"deepseek\"] [data-card-menu]').click()"),
    ("row-edit", "A model's edit view",
     "document.querySelector('[data-roster-card=\"deepseek\"] [data-card-edit]').click()"),
]


def open_settings(browser, mobile):
    if mobile:
        browser.eval("window.PhoneShell.openSheet('settings');"
                     " window.SettingsPhoneSheet.showLevelB('model-providers')")
    else:
        browser.eval("window.settingsModal.open({section: 'model-providers'})")
    browser.wait_for("document.querySelectorAll('[data-roster-card]').length > 0", timeout=20)


def capture(browser, server, mode):
    steps = BEFORE_STEPS if mode == "before" else AFTER_STEPS
    fake = open(FAKE, encoding="utf-8").read()
    tiles = []
    for layout, size, mobile in LAYOUTS:
        harness.load_at(browser, server.url, size, mobile=mobile)
        if mobile:
            browser.wait_for("window.PhoneShell !== undefined && document.body.getAttribute('data-shell') === 'phone'",
                             timeout=45)
        else:
            browser.wait_for("window.SettingsShell !== undefined && window.settingsModal !== undefined",
                             timeout=45)
        browser.set_viewport(size[0], size[1], mobile=mobile, scale_factor=1)
        browser.eval(fake)
        open_settings(browser, mobile)
        time.sleep(1.0)
        for stem, caption, js in steps:
            if js:
                browser.eval(js)
            time.sleep(1.0)
            name = "%s--%s--%s.png" % (mode, layout, stem)
            browser.screenshot(os.path.join(OUT, name))
            tiles.append({"mode": mode, "layout": layout, "caption": caption, "file": name})
    with open(os.path.join(OUT, "tiles-%s.json" % mode), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(tiles, fh, indent=1)
    return tiles


def write_sheet():
    rows = []
    for mode in ("before", "after"):
        path = os.path.join(OUT, "tiles-%s.json" % mode)
        if not os.path.isfile(path):
            continue
        tiles = json.load(open(path, encoding="utf-8"))
        rows.append("<h2>%s</h2>" % ("Before (master)" if mode == "before" else "After (sf-1c)"))
        for layout in ("desktop", "phone"):
            rows.append("<h3>%s</h3><div>" % ("Desktop 1280x800" if layout == "desktop" else "Phone 390x844"))
            for t in tiles:
                if t["layout"] != layout:
                    continue
                rows.append('<figure><img src="%s" alt="%s"><figcaption>%s</figcaption></figure>'
                            % (html.escape(t["file"]), html.escape(t["caption"]), html.escape(t["caption"])))
            rows.append("</div>")
    page = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>sf-1c contact sheet</title>
<style>body{background:#18181b;color:#e4e4e7;font:13px system-ui;margin:24px}
figure{display:inline-block;vertical-align:top;margin:0 16px 24px 0}
img{max-width:480px;max-height:720px;border:1px solid #3f3f46;display:block}
figcaption{margin-top:6px;color:#a1a1aa;max-width:480px}</style></head><body>
<h1>sf-1c: Add model, and the model list -- before and after</h1>
<p>Captured by tests/settings_redesign/capture_sf1c_contact_sheet.py against the real server
on an ephemeral port. The model list is a fake in the page: every key is "fake***000N".</p>
%s
</body></html>
""" % "\n".join(rows)
    with open(os.path.join(OUT, "contact-sheet.html"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(page)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "after"
    os.makedirs(OUT, exist_ok=True)
    if mode == "sheet":
        write_sheet()
        print("sheet written")
        return
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    server = harness.Server(project)
    try:
        server.start()
        with Chrome() as browser:
            tiles = capture(browser, server, mode)
    finally:
        server.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)
    for t in tiles:
        print("%-70s %s %d" % (t["caption"][:70], t["file"], os.path.getsize(os.path.join(OUT, t["file"]))))
    print("tiles=%d" % len(tiles))
    write_sheet()


if __name__ == "__main__":
    main()
