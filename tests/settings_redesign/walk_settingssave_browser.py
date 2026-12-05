"""settingssave real-browser walk: one row per store, change -> reload -> still
there AND in the file the server keeps it in; a forced server failure shows the
error state; Usage & cost renders; Memories add refreshes the list; the sound
toggle takes effect at once; the phone sheet paints the stored value.

Own server on a port this PC hands out (never 8080), own throwaway project,
the worktree's own relay/ folder (never the LA's). Every change is made by
clicking or typing on the real control; page JS only READS state, except the
three disclosed openers (the phone sheet, and the welcome overlay hidden the
same way as walk_qrstep_phone_path.py).

Run from the worktree root:
    py tests/settings_redesign/walk_settingssave_browser.py <evidence-dir>
"""
import json
import os
import stat
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "tests"))
sys.path.insert(0, REPO)

from playwright.sync_api import sync_playwright  # noqa: E402
import lib_phone_shell_harness as harness  # noqa: E402

RELAY = os.path.join(REPO, "relay")
CONFIG = os.path.join(RELAY, "config.json")
TIMEOUTS = os.path.join(RELAY, "tool_timeouts.json")


def a3_file():
    from server.engine_rebuild.confinement.a3_config import _config_path
    return str(_config_path(RELAY))


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def dig(blob, dotted):
    cur = blob
    for part in dotted.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


class Walk:
    def __init__(self, page, server, out):
        self.page, self.server, self.out = page, server, out
        self.n = 0
        self.log = []
        self.errors = []
        self.verdicts = []
        page.on("pageerror", lambda e: self.errors.append("pageerror: %s" % e))
        page.on("console", lambda m: self.errors.append("console.%s: %s" % (m.type, m.text))
                if m.type == "error" else None)
        # name the address behind every failed load, so a console error is attributable
        page.on("response", lambda r: self.errors.append("  http %d %s %s" % (
            r.status, r.request.method, r.url.split("?")[0].replace(server.url, "/")))
            if r.status >= 400 else None)

    def note(self, text):
        self.log.append(text)
        print(text, flush=True)

    def shot(self, name, what):
        self.n += 1
        fname = "%02d-%s.png" % (self.n, name)
        self.page.screenshot(path=os.path.join(self.out, fname))
        self.note("[%s] %s" % (fname, what))
        return fname

    def verdict(self, name, ok, detail):
        self.verdicts.append((name, ok, detail))
        self.note("  %s %s: %s" % ("PASS" if ok else "FAIL", name, detail))

    # -- page helpers ---------------------------------------------------------

    def boot(self):
        self.page.goto(self.server.url)
        self.page.wait_for_function(
            "window.SettingsShell !== undefined && window.settingsModal !== undefined", timeout=60000)
        self.page.evaluate("(function(){var w=document.getElementById('welcome-screen');"
                           "if(w){w.classList.remove('active');w.style.display='none';}})()")

    def open_settings(self, section):
        self.page.click('button.rail-btn[aria-label="Settings"]')
        self.page.wait_for_selector("#settings-modal:not(.hidden) #settings-tab-%s" % section, timeout=20000)
        self.page.click("#settings-tab-%s" % section)
        self.page.wait_for_selector(
            '#settings-tab-%s[aria-selected="true"]' % section, timeout=10000)

    def row(self, sid):
        return self.page.locator('#settings-modal [data-setting-id="%s"]' % sid).first

    def scroll_to(self, sid):
        self.row(sid).scroll_into_view_if_needed()

    def switch_state(self, sid):
        return self.row(sid).locator('[role="switch"]').get_attribute("aria-checked")

    def wait_outcome(self, sid):
        self.page.wait_for_function(
            "(id) => { var r = document.querySelector('#settings-modal [data-setting-id=\"' + id + '\"]');"
            " var s = r && r.getAttribute('data-save-state'); return s && s !== 'saving'; }",
            arg=sid, timeout=15000)
        return self.row(sid).get_attribute("data-save-state")

    def reload_and_open(self, section):
        self.page.reload()
        self.boot()
        self.open_settings(section)


def toggle_store(w, section, sid, name, disk_read):
    w.open_settings(section)
    w.scroll_to(sid)
    before = w.switch_state(sid)
    w.shot(name + "-before", "%s before: switch %s; on disk %r" % (sid, before, disk_read()))
    w.row(sid).locator('[role="switch"]').click()
    state = w.wait_outcome(sid)
    after = w.switch_state(sid)
    disk = disk_read()
    w.shot(name + "-changed", "%s clicked: row says %s; switch %s; on disk %r" % (sid, state, after, disk))
    w.reload_and_open(section)
    w.scroll_to(sid)
    reloaded = w.switch_state(sid)
    w.shot(name + "-after-reload", "%s after reload: switch %s" % (sid, reloaded))
    want = "true" if before != "true" else "false"
    ok = state == "saved" and after == want and reloaded == want and str(disk).lower() == want
    w.verdict(name, ok, "before=%s after=%s reload=%s disk=%r state=%s" % (before, after, reloaded, disk, state))


def close_settings(w):
    w.page.click('#settings-modal button[aria-label="Close settings"]')
    w.page.wait_for_selector("#settings-modal.hidden", state="attached", timeout=10000)


def main():
    out = os.path.abspath(sys.argv[1])
    os.makedirs(out, exist_ok=True)
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    server = harness.Server(project)
    try:
        server.start()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                ctx = browser.new_context(viewport={"width": 1280, "height": 800}, device_scale_factor=1)
                page = ctx.new_page()
                w = Walk(page, server, out)
                w.note("server port %d (ephemeral); relay dir is the worktree's own" % server.port)
                w.boot()
                run(w, server)
                ctx.close()
                phone(browser, server, w)
            finally:
                browser.close()
    finally:
        server.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)
    w.note("")
    w.note("console/page errors during the walk: %d" % len(w.errors))
    for e in w.errors:
        w.note("  " + e)
    passed = sum(1 for v in w.verdicts if v[1])
    w.note("VERDICTS: %d/%d pass" % (passed, len(w.verdicts)))
    with open(os.path.join(out, "walk.txt"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(w.log) + "\n")
    sys.exit(0 if passed == len(w.verdicts) else 1)


def customizations_path(server):
    with urllib.request.urlopen(server.url + "api/customizations") as resp:
        return json.loads(resp.read().decode("utf-8")).get("storage_path")


def run(w, server):
    # 1 config
    toggle_store(w, "behaviour", "behaviour.terminal-tool", "config",
                 lambda: dig(read_json(CONFIG), "tools.terminal_enabled"))
    close_settings(w)
    # 2 customizations
    store = customizations_path(server)
    w.note("customizations file: %s" % os.path.basename(store or ""))
    toggle_store(w, "behaviour", "behaviour.rules-enabled", "customizations",
                 lambda: dig(read_json(store), "rules.enabled"))
    close_settings(w)
    # 3 rag
    toggle_store(w, "integrations", "advanced.rag-enabled", "rag",
                 lambda: dig(read_json(CONFIG), "rag.enabled"))
    close_settings(w)
    # 4 a3: a pair of buttons (settingslift S6; was a select)
    sid = "behaviour.overseer-sensitivity"
    w.open_settings("behaviour")
    w.scroll_to(sid)
    chosen = w.row(sid).locator('[role="radio"][aria-checked="true"]')
    before = chosen.get_attribute("data-value")
    target = "strict" if before != "strict" else "standard"
    w.shot("a3-before", "%s before: %s; on disk %r" % (sid, before, dig(read_json(a3_file()), "sensitivity")))
    w.row(sid).locator('[role="radio"][data-value="%s"]' % target).click()
    state = w.wait_outcome(sid)
    disk = dig(read_json(a3_file()), "sensitivity")
    w.shot("a3-changed", "%s picked %s: row says %s; on disk %r" % (sid, target, state, disk))
    w.reload_and_open("behaviour")
    w.scroll_to(sid)
    reloaded = w.row(sid).locator('[role="radio"][aria-checked="true"]').get_attribute("data-value")
    w.shot("a3-after-reload", "%s after reload: %s" % (sid, reloaded))
    w.verdict("a3", state == "saved" and disk == target and reloaded == target,
              "before=%s target=%s disk=%r reload=%s state=%s" % (before, target, disk, reloaded, state))
    close_settings(w)
    # 5 local + the live chime flag
    sid = "appearance.audio-notifications"
    w.open_settings("appearance")
    before_flag = w.page.evaluate("window.isAudioNotificationsEnabled()")
    w.row(sid).locator('[role="switch"]').click()
    state = w.wait_outcome(sid)
    flag = w.page.evaluate("window.isAudioNotificationsEnabled()")
    stored = w.page.evaluate("localStorage.getItem('audioNotificationsEnabled')")
    w.shot("local-sound-changed", "%s clicked: row says %s; chime flag now %s (was %s); browser storage %r"
           % (sid, state, flag, before_flag, stored))
    w.reload_and_open("appearance")
    reloaded = w.switch_state(sid)
    w.shot("local-sound-after-reload", "%s after reload: switch %s" % (sid, reloaded))
    w.verdict("local+sound", state == "saved" and flag is (not before_flag)
              and reloaded == ("true" if flag else "false"),
              "flag %s->%s at once; storage %r; reload %s" % (before_flag, flag, stored, reloaded))
    close_settings(w)
    # 6 readaloud
    sid = "speech.read-thinking"
    w.open_settings("speech")
    w.scroll_to(sid)
    before = w.switch_state(sid)
    w.row(sid).locator('[role="switch"]').click()
    state = w.wait_outcome(sid)
    stored = w.page.evaluate("JSON.parse(localStorage.getItem('hr.readAloud.settings')||'{}').includeThinking")
    w.shot("readaloud-changed", "%s clicked: row says %s; browser storage includeThinking=%r" % (sid, state, stored))
    w.reload_and_open("speech")
    w.scroll_to(sid)
    reloaded = w.switch_state(sid)
    w.shot("readaloud-after-reload", "%s after reload: switch %s" % (sid, reloaded))
    want = "true" if before != "true" else "false"
    w.verdict("readaloud", state == "saved" and reloaded == want and str(stored).lower() == want,
              "before=%s reload=%s storage=%r" % (before, reloaded, stored))
    close_settings(w)
    # 7 timeouts: since settingslift S6 every time limit is its own row
    # (advanced.timeout.<key>, derived from the server); the first one shown
    # without opening a fold is changed like a person would, then reloaded.
    first_row = ("() => { var rs = document.querySelectorAll("
                 "'#settings-modal [data-setting-id^=\"advanced.timeout.\"]');"
                 " for (var i = 0; i < rs.length; i++) { if (rs[i].getClientRects().length) "
                 "return rs[i].getAttribute('data-setting-id'); } return null; }")
    w.open_settings("advanced")
    w.page.wait_for_function(first_row, timeout=15000)
    sid = w.page.evaluate(first_row)
    w.scroll_to(sid)
    num = w.row(sid).locator('input[type="number"]').first
    before = num.input_value()
    target = str(int(float(before or "60")) + 7)
    num.click()
    num.press("Control+a")
    num.type(target)
    with w.page.expect_response(lambda r: "tool-timeouts" in r.url and r.request.method == "POST",
                                timeout=15000) as posted:
        num.press("Tab")
    w.note("  %s POST answered %d" % (sid, posted.value.status))
    state = w.wait_outcome(sid)
    disk = read_json(TIMEOUTS)
    w.shot("timeouts-changed", "%s %s -> %s (%s); tool_timeouts.json %r" % (sid, before, target, state, disk))
    w.reload_and_open("advanced")
    w.page.wait_for_function(first_row, timeout=15000)
    w.scroll_to(sid)
    reloaded = w.row(sid).locator('input[type="number"]').first.input_value()
    w.shot("timeouts-after-reload", "%s after reload: %s" % (sid, reloaded))
    w.verdict("timeouts(row)", state == "saved" and reloaded == target and isinstance(disk, dict)
              and target in json.dumps(disk),
              "sid=%s before=%s target=%s reload=%s disk=%r" % (sid, before, target, reloaded, disk))
    close_settings(w)
    # 8 forced failure: the config file is made read-only, so the server's write fails
    sid = "behaviour.terminal-tool"
    os.chmod(CONFIG, stat.S_IREAD)
    try:
        w.open_settings("behaviour")
        w.scroll_to(sid)
        before = w.switch_state(sid)
        disk_before = dig(read_json(CONFIG), "tools.terminal_enabled")
        w.row(sid).locator('[role="switch"]').click()
        state = w.wait_outcome(sid)
        after = w.switch_state(sid)
        msg = w.row(sid).locator(".hr-setting-error").inner_text()
        disk_after = dig(read_json(CONFIG), "tools.terminal_enabled")
        w.shot("forced-failure", "config file read-only; %s clicked: row says %s; switch %s->%s; message %r; disk %r->%r"
               % (sid, state, before, after, msg, disk_before, disk_after))
        w.verdict("failure-shows-error", state == "error" and after == before and msg.startswith("Not saved")
                  and disk_after == disk_before and ":\\" not in msg and "Users" not in msg,
                  "state=%s switch %s->%s msg=%r" % (state, before, after, msg))
    finally:
        os.chmod(CONFIG, stat.S_IREAD | stat.S_IWRITE)
    # the same row saves again once the file is writable (both polarities, same row)
    w.row(sid).locator('[role="switch"]').click()
    w.page.wait_for_function(
        "(id) => document.querySelector('#settings-modal [data-setting-id=\"' + id + '\"]')"
        ".getAttribute('data-save-state') === 'saved'", arg=sid, timeout=15000)
    hidden = w.row(sid).locator(".hr-setting-error").is_hidden()
    w.shot("failure-then-saved", "file writable again; same row clicked: saved, error hidden=%s; disk %r"
           % (hidden, dig(read_json(CONFIG), "tools.terminal_enabled")))
    w.verdict("recovers-after-failure", hidden, "error message hidden after the good save")
    # leave the stored value ON (the default is off) so the phone check below
    # can tell a stored value from a default
    if w.switch_state(sid) != "true":
        w.row(sid).locator('[role="switch"]').click()
        w.page.wait_for_function(
            "(id) => { var r = document.querySelector('#settings-modal [data-setting-id=\"' + id + '\"]');"
            " return r.querySelector('[role=switch]').getAttribute('aria-checked') === 'true'"
            " && r.getAttribute('data-save-state') === 'saved'; }", arg=sid, timeout=15000)
    close_settings(w)
    # 9 Usage & cost
    w.open_settings("usage-cost")
    w.page.wait_for_selector("#settings-modal [data-cost-panel]", timeout=15000)
    w.page.wait_for_function("(function(){var b=document.querySelector('#settings-modal .hr-cost-body');"
                             "return b && !b.querySelector('.hr-cost-loading');})()", timeout=15000)
    text = w.page.locator("#settings-modal [data-cost-panel]").inner_text()
    w.shot("usage-cost", "Usage & cost panel text: %r" % text.replace("\n", " | "))
    w.verdict("usage-cost-renders", "since HyperRelay last started" in text and "Loading" not in text,
              "panel painted into its own container")
    close_settings(w)
    # 10 Routines: keys no engine reads say Coming soon and offer no live control
    w.open_settings("loop")
    parked = w.page.evaluate("""() => Array.prototype.map.call(
      document.querySelectorAll('#settings-modal [data-settings-section="loop"] [data-setting-id]'),
      function (r) {
        var live = Array.prototype.filter.call(r.querySelectorAll('button, select, input'),
          function (n) { return !n.disabled && !r.querySelector('[data-panel-mounted]'); }).length;
        return { id: r.getAttribute('data-setting-id'), soon: /Coming soon/.test(r.textContent), live: live };
      })""")
    w.shot("routines-coming-soon", "Routines rows: %s" % ", ".join(
        "%s=%s" % (p["id"].split(".", 1)[1], "soon" if p["soon"] else ("live" if p["live"] else "panel"))
        for p in parked))
    soon = [p for p in parked if p["soon"]]
    w.verdict("routines-parked", len(soon) == 11 and all(p["live"] == 0 for p in soon)
              and any(p["id"] == "loop.heartbeat-interval" and not p["soon"] for p in parked),
              "%d rows say Coming soon with no live control; interval stays live" % len(soon))
    close_settings(w)
    # 11 Memories: add, then the list refreshes in place
    w.open_settings("chat-history")
    w.page.wait_for_selector("#settings-modal #p17-new-text", timeout=20000)
    box = w.page.locator("#settings-modal #p17-new-text")
    box.scroll_into_view_if_needed()
    box.click()
    box.type("Tabs, not spaces, in this project")
    w.shot("memories-typed", "a memory typed into the Memories panel")
    w.page.locator("#settings-modal button[onclick*=\"p17AddMemory\"]").first.click()
    w.page.wait_for_function("(function(){var p=document.querySelector('#settings-modal "
                             "[data-panel-id=\"chat-history.memories\"]');"
                             "return p && p.textContent.indexOf('Tabs, not spaces') !== -1;})()", timeout=15000)
    w.page.locator('#settings-modal [data-panel-id="chat-history.memories"]').first.scroll_into_view_if_needed()
    # the saved memory sits in an editable box, so read the DOM text, not the painted text
    listed = w.page.locator('#settings-modal [data-panel-id="chat-history.memories"]').first.text_content()
    w.shot("memories-listed", "after Add the list shows the new memory in the same panel")
    w.verdict("memories-refresh", "Tabs, not spaces" in listed, "new memory listed in place")
    close_settings(w)


def phone(browser, server, w):
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                              device_scale_factor=1)
    page = ctx.new_page()
    page.goto(server.url)
    page.wait_for_function("window.PhoneShell !== undefined && document.body.getAttribute('data-shell') === 'phone'",
                           timeout=60000)
    page.evaluate("(function(){var w=document.getElementById('welcome-screen');"
                  "if(w){w.classList.remove('active');w.style.display='none';}})()")
    # Disclosed opener (same as walk_qrstep_phone_path.py): open the sheet at Behaviour.
    page.evaluate("window.PhoneShell.openSheet('settings'); window.SettingsPhoneSheet.showLevelB('behaviour')")
    sid = "behaviour.terminal-tool"
    page.wait_for_function(
        "(id) => { var r = document.querySelector('#hr-sheet-body [data-setting-id=\"' + id + '\"] [role=\"switch\"]');"
        " return r && r.getAttribute('aria-checked') === 'true'; }", arg=sid, timeout=15000)
    row = page.locator('#hr-sheet-body [data-setting-id="%s"]' % sid).first
    row.scroll_into_view_if_needed()
    shown = row.locator('[role="switch"]').get_attribute("aria-checked")
    disk = dig(read_json(CONFIG), "tools.terminal_enabled")
    w.page = page
    page.on("response", lambda r: w.errors.append("  http %d %s %s (phone)" % (
        r.status, r.request.method, r.url.split("?")[0].replace(server.url, "/")))
        if r.status >= 400 else None)
    w.shot("phone-first-paint", "phone sheet: %s shows %s; on disk %r" % (sid, shown, disk))
    w.verdict("phone-stored-value", shown == str(disk).lower(), "shown=%s disk=%r" % (shown, disk))
    ctx.close()


if __name__ == "__main__":
    main()
