"""oneengine-a fix round, item 3: the browser walk, desktop 1280 and phone 390.

Drives the REAL server (tools/userwalk/ide.py: a throwaway data folder, port 0,
no keys, no route off this PC; the model is the stand-in provider) in headless
Chromium, the way a person does: pick the model, click the chat box, type, press
Enter. For each scenario it reads back:

  * the engine badge is absent (count of every badge selector == 0);
  * the send's request went to /api/engine-rebuild/chat (the response is awaited)
    and no request went to an old engine route;
  * the stand-in provider's reply appears in the chat;
  * no page error was thrown.

Scenarios: fresh data folder on desktop 1280; the same on phone 390 (phone shell);
a data folder whose settings say engine_mode 'stable' (desktop) -- the send still
reaches the new engine and the file is rewritten to 'rebuild'; an old cached tab
posting an old route (a page-side fetch, disclosed: it stands in for a script the
page no longer has) gets the plain 410 words.

Run:  py tests/oneengine_browser_walk.py <evidence-folder>   (pytest: tests/test_oneengine_browser.py)
Exit 0 = every check passed. Prints one line per check, then a SUMMARY line.
"""

import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools", "userwalk"))
sys.path.insert(0, os.path.join(REPO, "tools"))

from ide import Ide  # noqa: E402
from pages import Walker, poll, js  # noqa: E402
from stub import REPLY, Stub  # noqa: E402

OLD_ROUTES = ("/api/agent/v1/chat", "/api/agent/v1/approve", "/api/external_ai",
              "/api/relay/trigger")
BADGE = "#engine-toggle-mount, #engine-toggle-badge, [class*='engine-toggle']"
NEW_ROUTE = "/api/engine-rebuild/chat"

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print("%s  %s%s" % ("PASS" if ok else "FAIL", name, (" -- " + detail) if detail else ""))


COUNT_REPLIES = ("(function(t){return Array.from(document.querySelectorAll('.ai-msg'))"
                 ".filter(function(n){return n.innerText.indexOf(t) >= 0;}).length;})(%s)")


def send_and_read(walker, page, label, message):
    """Type and send *message* like a person; read back route, reply, old routes."""
    requests = []
    page.on("request", lambda r: requests.append(r.url))
    check(label + ": the engine badge is absent", page.locator(BADGE).count() == 0,
          "badge count %d" % page.locator(BADGE).count())
    if not page.locator("#target-selector").is_visible():
        page.get_by_role("button", name="More chat controls").click()   # the phone's More tray
        check(label + ": the More tray shows no engine switch", page.locator(BADGE).count() == 0)
    page.select_option("#target-selector", "walk-chat")
    if page.locator("#hr-phone-tools-btn").is_visible() and \
            page.evaluate("document.body.getAttribute('data-phone-tools')") == "open":
        page.get_by_role("button", name="More chat controls").click()   # fold the tray away
    # Count the replies already on screen: the phone opens the same chat the desktop just
    # answered in, so only a NEW reply after this page's own message counts.
    replies_before = page.evaluate(COUNT_REPLIES % js(REPLY))
    page.click("#prompt-input")
    page.keyboard.type(message)
    with page.expect_response(lambda r: NEW_ROUTE in r.url, timeout=30000) as resp:
        page.keyboard.press("Enter")
    check(label + ": the send went to the new engine", resp.value.status == 200,
          "%s -> HTTP %d" % (NEW_ROUTE, resp.value.status))
    reply = poll(lambda: page.evaluate(COUNT_REPLIES % js(REPLY)) > replies_before, timeout=60)
    check(label + ": a new reply appears in the chat after this page's message", reply,
          "replies before %d, after %d" % (replies_before, page.evaluate(COUNT_REPLIES % js(REPLY))))
    old = [u for u in requests if any(r in u for r in OLD_ROUTES)]
    check(label + ": no request to an old engine route", not old, ", ".join(old))
    poll(lambda: not page.locator("#stop-btn").is_visible(), timeout=20)
    return walker.shot(page, label.replace(" ", "-"))


def main(evidence):
    os.makedirs(evidence, exist_ok=True)
    from playwright.sync_api import sync_playwright
    stub = Stub().__enter__()
    ides = []
    pw = sync_playwright().start()
    browser = pw.chromium.launch(headless=True)
    try:
        # 1-2. A fresh data folder: no settings file at all.
        ide = Ide(stub.url)
        ides.append(ide)
        ide.start()
        walker = Walker(browser, ide, stub, evidence)
        desk = walker.page()
        print("shot", send_and_read(walker, desk, "desktop 1280 fresh", "Hello from the desktop walk."))
        phone = walker.page(phone=True)
        check("phone 390: the phone shell is showing",
              phone.evaluate("document.body.getAttribute('data-shell')") == "phone")
        print("shot", send_and_read(walker, phone, "phone 390 fresh", "Hello from the phone walk."))
        # The old cached tab: a page-side fetch to an old route (disclosed stand-in).
        answer = desk.evaluate(
            "fetch('/api/agent/v1/chat',{method:'POST',headers:{'Content-Type':'application/json'},"
            "body:JSON.stringify({message:'hi'})}).then(function(r){return r.json().then("
            "function(b){return [r.status,b.error];});})")
        check("old cached tab: /api/agent/v1/chat answers the plain refusal",
              answer[0] == 410 and "old engine is removed" in answer[1], "%s %s" % tuple(answer))
        if not os.path.exists(os.path.join(ide.data, "relay", "config.json")):
            check("fresh: no settings file was written for a missing setting", True)
        else:
            with open(os.path.join(ide.data, "relay", "config.json"), encoding="utf-8-sig") as fh:
                flags = (json.load(fh).get("feature_flags") or {})
            check("fresh: a missing engine setting is never written as anything but rebuild",
                  flags.get("engine_mode") in (None, "rebuild"), str(flags.get("engine_mode")))
        errors = list(walker.errors)
        walker.close_pages()
        ide.close()

        # 3. A settings file from an older version that says 'stable'.
        ide2 = Ide(stub.url)
        ides.append(ide2)
        cfg = os.path.join(ide2.data, "relay", "config.json")
        with open(cfg, "w", encoding="utf-8") as fh:
            json.dump({"feature_flags": {"engine_mode": "stable"}}, fh)
        ide2.start()
        walker2 = Walker(browser, ide2, stub, evidence)
        walker2.shots = walker.shots
        page = walker2.page()
        check("stored 'stable': the page's engine is rebuild",
              page.evaluate("window.engineMode") == "rebuild", str(page.evaluate("window.engineMode")))
        print("shot", send_and_read(walker2, page, "desktop 1280 stored stable", "Hello from an old settings file."))
        with open(cfg, encoding="utf-8-sig") as fh:
            stored = json.load(fh)["feature_flags"]["engine_mode"]
        check("stored 'stable': the settings file now says rebuild", stored == "rebuild", stored)
        errors += walker2.errors
        walker2.close_pages()
        check("no page error in any scenario", not errors, "; ".join(errors[:5]))
    finally:
        for i in ides:
            try:
                i.close()
            except Exception:  # noqa: BLE001
                pass
        browser.close()
        pw.stop()
        stub.close()
    print("SUMMARY: %d passed, %d failed" % (sum(results), len(results) - sum(results)))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
