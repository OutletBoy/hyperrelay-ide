"""keypool-b2a contact sheet: key pools on the API keys page and on a model card,
at 1280 x 800 and on the phone page (390 wide).

Pictures: 01-03 and 06-07 at 1280 (pool open, Make a key pool, a model card on
the pool, a key's "..." menu, Delete on a pool in use); 04-05 and 08-10 on the
phone (the same, and the model card). Fix round 1's design check reads them.

Not a test (pytest collects test_*.py). Run:
    py tests/settings_redesign/capture_keypool_contact_sheet.py
Writes PNGs and walk.txt into
docs/superpowers/handbacks/2026-10-28-keypool-b2a-evidence/.

A real HyperRelay server on its own port, with its own data folder (made-up
keys, the fake provider check of test_keypool_settings.py -- never a real key,
never the network). Every temp folder (the server's data and project, the
browser profile) is deleted when the run ends, pass or fail. Each picture is
checked for leaks first: no saved key may be in the page.
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_keypool_settings as t  # noqa: E402  (its stack, keys, fake check and helpers)
from test_api_keys import leaks, page_html_and_values  # noqa: E402

REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
OUT = os.path.join(REPO, "docs", "superpowers", "handbacks", "2026-10-28-keypool-b2a-evidence")


def say(walk, line):
    walk.append(line)
    print(line)


def shot(browser, walk, name, what):
    found = leaks(page_html_and_values(browser), tuple(t.MINE))
    if found:
        raise SystemExit("a key is in the page, no picture taken: %s" % found)
    path = os.path.join(OUT, name)
    browser.screenshot(path)
    say(walk, "%s -- %s" % (name, what))


def centre(browser, node_js):
    browser.eval("(function(){var n=%s; if(n) n.scrollIntoView({block:'center'}); return 1;})()" % node_js)
    time.sleep(0.3)


def desktop(stack, browser, walk, pid, mids, model_id):
    t.open_keys(browser, stack)
    browser.wait_for("%s !== null" % t.POOL(pid), timeout=20)
    t.open_pool(browser, pid)
    centre(browser, t.POOL(pid))
    shot(browser, walk, "01-desktop-1280-pool-open.png",
         "the pool row open: its keys in order, each with its state, the key in use marked, and its buttons")
    t.start_make(browser)
    shot(browser, walk, "02-desktop-1280-make-dialog.png",
         "Make a key pool: name, first key, key name, the notice and the box (unticked)")
    t.click(browser, t.CANCEL)
    t.wait_no_dialog(browser)
    card = "document.querySelector('[data-roster-card=\"%s\"]')" % model_id
    browser.wait_for("%s !== null" % card, timeout=20)
    centre(browser, card)
    shot(browser, walk, "03-desktop-1280-model-card.png", "a model on the pool: its card names the pool")
    t.open_pool(browser, pid)
    centre(browser, t.POOL(pid))
    t.open_more(browser, pid, mids[1])
    shot(browser, walk, "06-desktop-1280-key-menu.png",
         "a pool key's \"...\" open: Rename and Remove, as on the single keys")
    t.esc(browser)
    refused(browser, walk, pid, "07-desktop-1280-delete-refused.png")


def refused(browser, walk, pid, name, press=None):
    """Delete pool on a pool a model uses: one notice names the model, one button, nothing deleted."""
    (press or t.click)(browser, t.POOL(pid, "[data-pool-delete]"))
    t.wait_dialog(browser)
    shot(browser, walk, name, "Delete pool on a pool a model uses: a one-button notice naming the model; "
                              "nothing deleted")
    (press or t.click)(browser, t.CONFIRM)
    t.wait_no_dialog(browser)


def phone(stack, browser, walk, pid, mids, model_id):
    t.open_phone(browser, stack, "model-providers")
    t.wait_keys(browser)
    browser.wait_for("%s !== null" % t.POOL(pid), timeout=20)
    t.open_pool(browser, pid, press=t.tap)
    centre(browser, t.POOL(pid))
    shot(browser, walk, "04-phone-390-pool-open.png", "the same pool on the phone page: 44 px buttons, no sideways scroll")
    t.tap(browser, t.J("[data-keys-surface] [data-make-pool]"))
    t.wait_dialog(browser)
    shot(browser, walk, "05-phone-390-make-dialog.png", "Make a key pool in the phone sheet")
    t.tap(browser, t.CANCEL)
    t.wait_no_dialog(browser)
    t.open_more(browser, pid, mids[1], press=t.tap)
    shot(browser, walk, "08-phone-390-key-menu.png", "a pool key's \"...\" on the phone: 44 px rows")
    t.esc(browser)
    refused(browser, walk, pid, "09-phone-390-delete-refused.png", press=t.tap)
    card = "document.querySelector('[data-roster-card=\"%s\"]')" % model_id
    browser.wait_for("%s !== null" % card, timeout=20)
    centre(browser, card)
    shot(browser, walk, "10-phone-390-model-card.png", "the model on the pool on the phone: its card names the pool")


def main():
    os.makedirs(OUT, exist_ok=True)
    walk = []
    stack = t.kh.Stack(agents_fn=t.agents, prelude=t.PRELUDE).start()
    try:
        pid, mids = t.make_pool(stack, "Work Anthropic", [t.pk(), t.pk(), t.pk()])
        t.http_json(stack, "POST", "/api/key-pools/rename",
                    {"pool_id": pid, "member_id": mids[0], "name": "Laptop key"})
        t.rest_keys(stack, pid, [mids[1]], seconds=1800)
        model_id = "pool-sheet-model"
        status, ans = t.http_json(stack, "POST", "/api/agents/manage", {"action": "add", "agent": {
            "id": model_id, "name": "Claude on the pool", "provider": "anthropic", "model": "claude-sonnet-5",
            "api_key_pool": pid, "enabled": True, "parameters": {}}})
        assert status == 200, ans
        with t.Chrome() as browser:
            browser.send("Page.enable")
            browser.send("Page.addScriptToEvaluateOnNewDocument", {"source": t.RECORDER})
            browser.send("Page.addScriptToEvaluateOnNewDocument", {"source": t.REQUESTS})
            desktop(stack, browser, walk, pid, mids, model_id)
            phone(stack, browser, walk, pid, mids, model_id)
    finally:
        stack.stop()
    with open(os.path.join(OUT, "walk.txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("keypool-b2a contact sheet (made-up keys, fake provider check)\n\n")
        handle.write("\n".join(walk) + "\n")


if __name__ == "__main__":
    main()
