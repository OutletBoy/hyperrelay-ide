"""Real-browser probe for the chat-history file (pollhistmono).

NOT a test file and not collected: pytest collects ``test_*.py``. The node
suite ``tests/test_pollhistmono_globals.js`` runs this script and asserts on
the one ``RESULT {json}`` line it prints, so the check line carries the
browser pass.

WHAT IS REAL: the actual HyperRelay server (``lib_phone_shell_harness``, an
ephemeral port, never 8080), the actual index.html, the actual
``js/components/poll-history.js`` and everything it loads, in real Chromium,
clicked with real mouse events.

WHAT IS CHANGED, AND WHY:
  * ``window.__HYPERRELAY_SHELL__ = false`` before the page runs. In the
    default shell mode the chat history is drawn by
    ``js/features/history-poller.js``; the legacy mode is the path where
    THIS file's ``pollHistory`` / ``renderHistory`` draw the chat (the
    bootstrap polls it once a second), so it is the only way to watch this
    file's own rendering in a browser.
  * ``/api/history`` is answered by the probe, so "a new message arrives" is
    a fact the probe controls rather than a race with a live model.
  * ``/api/terminal``, ``/api/send`` and ``/api/external_ai`` are answered by
    the probe: a Run click must never execute a command on this machine or
    spend a model call. ``window.confirm`` answers what the probe says.

Run: py tests/lib_pollhistmono_browser.py [--evidence <folder>]
"""

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import lib_phone_shell_harness as harness  # noqa: E402

FILLER = 30  # enough turns that the chat scrolls at 1280x800

SHELL_TOOL_CMD = "echo pollhistmono-tool-widget"

# What the revert preview answers: one of each modal section, so every
# section builder the modal owns paints something checkable.
PREVIEW = {
    "status": "success",
    "impact": [{"file": "src/kept.py", "action": "MODIFY", "stats": "+3 -1"},
               {"file": "src/gone.py", "action": "DELETE"}],
    "checkpoints_affected": {"count": 2},
    "artifacts_affected": {"count": 1, "artifacts": [{"file": "plan.md", "action": "delete"}]},
}
REVERT_OK = {"status": "success", "files_restored": 1, "messages_removed": 3,
             "artifacts_deleted": 0, "draft_message": "pollhistmono draft"}

MODAL = "#revert-modal-overlay"


def _revert_modal(page, probe, result):
    """Open the revert confirm window three times: Escape, outside click, Confirm."""
    def open_modal():
        page.evaluate("() => { window.revertToMessage('fill-20'); }")
        page.wait_for_selector(MODAL, timeout=15000)
        page.wait_for_timeout(200)

    open_modal()
    result["modal_text"] = page.inner_text(MODAL)
    result["modal_overlays"] = page.evaluate("s => document.querySelectorAll(s).length", MODAL)
    probe.shot("07-revert-modal-open.png")
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    result["modal_closed_by_escape"] = page.query_selector(MODAL) is None

    open_modal()
    page.mouse.click(15, 15)  # the dimmed backdrop, outside the dialog
    page.wait_for_timeout(300)
    result["modal_closed_by_outside_click"] = page.query_selector(MODAL) is None

    open_modal()
    page.click("#revert-cancel-btn")
    page.wait_for_timeout(300)
    result["modal_closed_by_cancel"] = page.query_selector(MODAL) is None
    result["revert_calls_before_confirm"] = probe.hits["revert"]

    open_modal()
    page.click("#revert-confirm-btn")
    page.wait_for_function(
        "() => (document.getElementById('prompt-input') || {}).value === 'pollhistmono draft'",
        timeout=15000)
    result["revert_calls_after_confirm"] = probe.hits["revert"]
    result["modal_gone_after_confirm"] = page.query_selector(MODAL) is None
    result["preview_calls"] = probe.hits["revert_preview"]
    probe.wait_count(len(probe.history), timeout=15000)
    result["history_back_after_revert"] = probe.count()
    probe.shot("08-after-revert-confirm.png")


def _delete_fallback(page, result):
    """explorerpro-1 (ported from master e4d02c33f): the Recycle Bin refuses
    (409, can_delete_permanently), the person is asked, and only a yes sends
    the permanent delete."""
    bodies = []

    def handler(route):
        body = json.loads(route.request.post_data or "{}")
        bodies.append(body)
        if body.get("permanent"):
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"status": "success"}))
        else:
            route.fulfill(status=409, content_type="application/json",
                          body=json.dumps({"error": "No Recycle Bin here.",
                                           "can_delete_permanently": True}))

    page.route("**/api/files/delete", handler)
    for answer in ("yes", "no"):
        del bodies[:]
        label = page.evaluate(
            """async second => {
                const saved = window.confirm;
                const answers = [true, second];
                window.confirm = () => answers.shift();
                const btn = document.createElement('button');
                btn.className = 'bg-red-600';
                document.body.appendChild(btn);
                try { await window.deleteFile(btn, 'probe/gone.txt'); }
                finally { window.confirm = saved; }
                const text = btn.innerText;
                btn.remove();
                return text;
            }""", answer == "yes")
        result["delete_%s_bodies" % answer] = list(bodies)
        result["delete_%s_label" % answer] = label
    page.unroute("**/api/files/delete")


def _removals(page, probe, result):
    """Messages the server drops leave the page; an empty history empties it."""
    page.evaluate(
        "() => document.querySelectorAll('#chat-history [data-msg-id]')"
        ".forEach(e => { e.__probeTag = 'kept'; })")
    dropped = {"a-late", "fill-05"}
    probe.history = [m for m in probe.history if m["id"] not in dropped]
    probe.wait_count(len(probe.history), timeout=15000)
    result["after_drop_ids_ok"] = page.evaluate(
        "ids => JSON.stringify(Array.from(document.querySelectorAll("
        "'#chat-history [data-msg-id]')).map(e => e.dataset.msgId)) === JSON.stringify(ids)",
        [m["id"] for m in probe.history])
    result["after_drop_rest_kept"] = page.evaluate(
        "() => Array.from(document.querySelectorAll('#chat-history [data-msg-id]'))"
        ".every(e => e.__probeTag === 'kept')")
    probe.shot("09-two-messages-dropped.png")
    probe.history = []
    probe.wait_count(0, timeout=15000)
    page.wait_for_timeout(1500)  # two more polls of an empty history
    result["after_empty_count"] = probe.count()
    probe.shot("10-empty-history.png")


def _history():
    msgs = [
        {"id": "u-first", "sender": "User", "role": "user", "message": "first question"},
        {"id": "a-tool-shell", "sender": "Claude", "role": "assistant",
         "content": [
             {"type": "text", "text": "Tool shell:"},
             {"type": "tool_use", "id": "tool-shell-1", "name": "run_command",
              "input": {"command": SHELL_TOOL_CMD}},
         ]},
        {"id": "a-patch", "sender": "Claude", "role": "assistant",
         "message": 'Patch:\n<patch path="probe.txt"><search>alpha</search>'
                    "<replace>beta</replace></patch>"},
    ]
    for index in range(FILLER):
        sender = "User" if index % 2 == 0 else "Claude"
        msgs.append({"id": "fill-%02d" % index, "sender": sender,
                     "role": "user" if sender == "User" else "assistant",
                     "message": "filler turn %d\n\n" % index + ("line of text. " * 12)})
    return msgs


class Probe:
    def __init__(self, page, evidence):
        self.page = page
        self.evidence = evidence
        self.history = _history()
        self.hits = {"history": 0, "terminal": 0, "send": 0, "external_ai": 0,
                     "revert_preview": 0, "revert": 0}
        self.errors = []

    def shot(self, name):
        if self.evidence:
            os.makedirs(self.evidence, exist_ok=True)
            self.page.screenshot(path=os.path.join(self.evidence, name))

    def install_routes(self):
        page = self.page

        def history(route):
            self.hits["history"] += 1
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps(self.history))

        def canned(key, body):
            def handler(route):
                self.hits[key] += 1
                route.fulfill(status=200, content_type="application/json",
                              body=json.dumps(body))
            return handler

        page.route("**/api/history?*", history)
        page.route("**/api/terminal", canned("terminal", {"status": "success", "output": "probe-ok"}))
        page.route("**/api/send", canned("send", {"status": "ok"}))
        page.route("**/api/external_ai", canned("external_ai", {"status": "ok"}))
        page.route("**/api/revert/preview", canned("revert_preview", PREVIEW))
        page.route("**/api/revert", canned("revert", REVERT_OK))
        page.on("pageerror", lambda exc: self.errors.append(str(exc)))

    def count(self):
        return self.page.evaluate(
            "document.querySelectorAll('#chat-history [data-msg-id]').length")

    def wait_count(self, n, timeout=30000):
        self.page.wait_for_function(
            "n => document.querySelectorAll('#chat-history [data-msg-id]').length === n",
            arg=n, timeout=timeout)

    def settle(self, scroller, limit_ms=6000):
        """Wait until scrollTop stops moving (the chat scrolls smoothly)."""
        last = None
        waited = 0
        while waited < limit_ms:
            now = self.page.evaluate("el => el.scrollTop", scroller)
            if now == last:
                return now
            last = now
            self.page.wait_for_timeout(300)
            waited += 300
        return last

    def scroller(self):
        """The element that actually scrolls the chat (ScrollManager may wrap it)."""
        return self.page.evaluate_handle(
            """() => {
                let el = document.getElementById('chat-history');
                while (el && el !== document.body) {
                    const s = getComputedStyle(el);
                    if (/(auto|scroll)/.test(s.overflowY) && el.scrollHeight > el.clientHeight) return el;
                    el = el.parentElement;
                }
                return document.getElementById('chat-history');
            }""")


def _slow_load(browser, server, result):
    """Load the page over a slow link and count uncaught errors until the chat paints.

    The bootstrap starts a one-second poll timer as a classic script; the
    function it calls is published by an ES module, which a slow link can
    delay past the first tick. Each request gets 250 ms of added latency.
    """
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    page.add_init_script("window.__HYPERRELAY_SHELL__ = false;")
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    history = _history()
    page.route("**/api/history?*", lambda route: route.fulfill(
        status=200, content_type="application/json", body=json.dumps(history)))
    cdp = page.context.new_cdp_session(page)
    cdp.send("Network.enable")
    cdp.send("Network.emulateNetworkConditions", {
        "offline": False, "latency": 250, "downloadThroughput": -1, "uploadThroughput": -1})
    started = time.time()
    page.goto(server.url, wait_until="commit")
    page.wait_for_function(
        "n => document.querySelectorAll('#chat-history [data-msg-id]').length === n",
        arg=len(history), timeout=180000)
    page.wait_for_timeout(1500)
    result["slow_load_seconds_to_paint"] = round(time.time() - started, 1)
    result["slow_load_count"] = page.evaluate(
        "document.querySelectorAll('#chat-history [data-msg-id]').length")
    result["slow_load_errors"] = errors
    page.close()


def run(evidence):
    from playwright.sync_api import sync_playwright

    result = {"ok": False}
    project = harness.make_project()
    server = harness.Server(project)
    try:
        server.start()
        result["port"] = server.port
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            page.add_init_script(
                "window.__HYPERRELAY_SHELL__ = false;"
                "window.__probeConfirm = false;"
                "window.confirm = function () { return window.__probeConfirm; };")
            probe = Probe(page, evidence)
            probe.install_routes()
            page.goto(server.url)
            expected = len(probe.history)
            probe.wait_count(expected, timeout=120000)
            page.wait_for_timeout(400)  # widget init runs 50ms after a render
            result["first_paint_count"] = probe.count()
            result["first_paint_order_ok"] = page.evaluate(
                "ids => JSON.stringify(Array.from(document.querySelectorAll("
                "'#chat-history [data-msg-id]')).map(e => e.dataset.msgId)) === JSON.stringify(ids)",
                [m["id"] for m in probe.history])
            probe.shot("01-history-rendered.png")

            # --- scroll kept across idle polls (nothing new arrives) ---------
            scroller = probe.scroller()
            page.evaluate("el => { el.scrollTop = 0; el.dispatchEvent(new Event('scroll')); }", scroller)
            page.mouse.move(640, 300)
            page.mouse.wheel(0, -2000)
            top_before = probe.settle(scroller)
            polls_before = probe.hits["history"]
            page.evaluate(
                "() => document.querySelectorAll('#chat-history [data-msg-id]')"
                ".forEach(e => { e.__probeTag = 'kept'; })")
            page.wait_for_timeout(3200)
            result["idle_polls_seen"] = probe.hits["history"] - polls_before
            result["scroll_top_before_idle"] = top_before
            result["scroll_top_after_idle"] = probe.settle(scroller)
            result["scrollable"] = page.evaluate("el => el.scrollHeight > el.clientHeight + 50", scroller)
            probe.shot("02-scrolled-up-after-idle-polls.png")

            # --- a new message arrives and APPEARS ---------------------------
            probe.history = probe.history + [
                {"id": "a-late", "sender": "Claude", "role": "assistant",
                 "message": "late arrival pollhistmono-marker"}]
            probe.wait_count(expected + 1, timeout=15000)
            probe.settle(scroller)
            result["after_new_count"] = probe.count()
            result["new_is_last"] = page.evaluate(
                "() => { const all = document.querySelectorAll('#chat-history [data-msg-id]');"
                " const last = all[all.length - 1];"
                " return last.dataset.msgId === 'a-late' && last.textContent.includes('pollhistmono-marker'); }")
            result["old_nodes_kept"] = page.evaluate(
                "() => Array.from(document.querySelectorAll('#chat-history [data-msg-id]'))"
                ".filter(e => e.dataset.msgId !== 'a-late').every(e => e.__probeTag === 'kept')")
            # chatscroll (master e5297b91c): a reader above is not pulled down;
            # the "new messages" badge shows instead.
            result["scroll_top_after_new"] = probe.settle(scroller)
            result["badge_shown_after_new"] = page.evaluate(
                "() => { const b = document.getElementById('scroll-new-messages-badge');"
                " return !!b && !b.classList.contains('sm-hidden'); }")
            probe.shot("03-new-message-appeared.png")

            # --- a reader AT the bottom follows the next new message ----------
            page.evaluate("() => window.ScrollManager && window.ScrollManager.scrollToBottom(true)")
            probe.settle(scroller)
            probe.history = probe.history + [
                {"id": "a-late-2", "sender": "Claude", "role": "assistant",
                 "message": "second late arrival " + ("line of text. " * 40)}]
            probe.wait_count(expected + 2, timeout=15000)
            page.wait_for_timeout(400)
            probe.settle(scroller)
            result["follow_count"] = probe.count()
            result["at_bottom_after_follow"] = page.evaluate(
                "el => el.scrollHeight - el.scrollTop - el.clientHeight < 60", scroller)
            probe.shot("03b-reader-at-bottom-follows.png")

            # --- click counts: one shell Run click, one patch Apply click ------
            page.evaluate(
                """() => {
                    window.__rtc = [];
                    const orig = window.runTerminalCommand;
                    window.runTerminalCommand = function (...a) {
                        window.__rtc.push(a.map(x => (x && x.tagName) ? '<' + x.tagName + '>' : String(x)));
                        return orig.apply(this, a);
                    };
                    window.__patch = [];
                    window.applyPatch = function (...a) { window.__patch.push(a.length); };
                }""")

            def click_run(msg_id, confirm):
                page.evaluate("v => { window.__probeConfirm = v; window.__rtc = []; }", confirm)
                btn = page.locator('[data-msg-id="%s"] .shell-run-btn:not([disabled])' % msg_id).first
                btn.scroll_into_view_if_needed()
                btn.click()
                page.wait_for_timeout(800)
                return page.evaluate("() => window.__rtc")

            result["tool_shell_cancel_calls"] = click_run("a-tool-shell", False)
            probe.shot("04-shell-cancelled.png")

            terminal_before = probe.hits["terminal"]
            result["tool_shell_run_calls"] = click_run("a-tool-shell", True)
            page.wait_for_function(
                "() => { const o = document.querySelector('[data-msg-id=\"a-tool-shell\"] .terminal-output');"
                " return o && o.innerText.includes('probe-ok'); }", timeout=15000)
            result["tool_shell_terminal_hits"] = probe.hits["terminal"] - terminal_before
            result["tool_shell_output_shown"] = True
            probe.shot("05-shell-ran-once.png")

            patch_btn = page.locator('[data-msg-id="a-patch"] .apply-patch-btn').first
            patch_btn.scroll_into_view_if_needed()
            patch_btn.click()
            page.wait_for_timeout(500)
            result["patch_calls"] = page.evaluate("() => window.__patch.length")
            probe.shot("06-patch-clicked.png")

            _revert_modal(page, probe, result)
            _removals(page, probe, result)
            _delete_fallback(page, result)

            result["page_errors"] = probe.errors
            result["history_hits"] = probe.hits["history"]
            page.close()
            _slow_load(browser, server, result)
            result["ok"] = True
            browser.close()
    except Exception as exc:  # the node test reads ok:false plus the reason
        result["error"] = "%s: %s" % (type(exc).__name__, exc)
        result["server_tail"] = server.tail(20) if server.proc else ""
    finally:
        server.stop()
        harness.cleanup_project(project)
        try:
            os.remove(server.log_path)
        except (OSError, TypeError):
            pass
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", default=None)
    args = parser.parse_args()
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        print("RESULT " + json.dumps({"ok": False, "skip": "playwright not installed"}))
        return 0
    started = time.time()
    result = run(args.evidence)
    result["seconds"] = round(time.time() - started, 1)
    print("RESULT " + json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
