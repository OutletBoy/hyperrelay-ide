"""qrstep D5: walk the Settings > Integrations > Tailscale guide as a NEW
PERSON, from the first step to "Your phone is open on the IDE now", with a
screenshot after every step in order, at desktop (1280x800) and phone
(390x844) width. One Playwright run against the real server on an ephemeral
loopback port (never 8080).

Run: py tests/settings_redesign/walk_qrstep_phone_path.py <label>
  <label> names the evidence folder: "before" on the old guide, "after" on
  the new one. Output: docs/superpowers/handbacks/qrstep-evidence/<label>/,
  one PNG per step per width plus walk.txt -- the words the person reads at
  each step, in order, and where the code to scan is on the page.

Everything the guide reads is MOCKED in the page with a fictional Tailscale
name; no real name, address or key of this PC reaches a screenshot or a file.
The code is drawn from the fictional address WITHOUT any key.
"""
import base64
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "tests"))

from playwright.sync_api import sync_playwright  # noqa: E402
import lib_phone_shell_harness as harness  # noqa: E402
from server.phonemode import qr_svg  # noqa: E402

EXAMPLE_NAME = "your-pc.example-tailnet.ts.net"
EXAMPLE_CODE_URL = "http://%s:8765/" % EXAMPLE_NAME   # no key, on purpose
LAYOUTS = [("desktop-1280", {"width": 1280, "height": 800}, False),
           ("phone-390x844", {"width": 390, "height": 844}, True)]

# The path, in the order a new person meets it. Each entry is what the PC
# reads at that moment; the walk re-reads the guide ("Check again") at each.
WALK = [
    ("01-start", "A new person opens the guide: nothing installed yet.",
     {"installed": False, "ready": False, "on": False, "seen": "none"}),
    ("02-installed", "Step 1 done: Tailscale installed on the PC.",
     {"installed": True, "ready": False, "on": False, "seen": "none"}),
    ("03-same-account", "Step 2 done: signed in to Tailscale.",
     {"installed": True, "ready": True, "on": False, "seen": "none"}),
    ("04-phone-mode-on", "Step 3 done: phone mode on. What does the guide ask the person to do next?",
     {"installed": True, "ready": True, "on": True, "seen": "none"}),
    ("05-phone-open", "The phone scanned the code (or typed the address and key): it is open on the IDE now.",
     {"installed": True, "ready": True, "on": True, "seen": "open"}),
]

MOCK = """(function(st, codeUrl, name){
  var real = window.__qrsRealFetch || window.fetch.bind(window);
  window.__qrsRealFetch = real;
  var ago = function (min) { return Date.now() - min * 60000; };
  var seen = {};
  if (st.seen === 'open') seen = {reached_at: ago(1), signed_in_at: ago(1), last_seen_at: ago(0.05)};
  var link = {open_now: st.seen === 'open', address_made_at: ago(3), address_changed: false,
      signed_in_until: st.seen === 'open' ? seen.last_seen_at + 30 * 24 * 3600 * 1000 : null};
  var body = {on: st.on, locked_by_launcher: false, locked_note: '', text: {},
      wifi_url: '', anywhere_url: st.on && st.ready ? 'http://' + name + ':8765/?k=NOTSHOWN' : '',
      loop_url: '', loop_problem: '',
      tailscale: {installed: st.installed, ready: st.ready, name: st.ready ? name : '',
                  address: st.ready ? '100.64.0.9' : '', source: 'cli', name_source: 'cli'},
      phone_seen: seen, phone_link: link};
  window.fetch = function(url, opts){
    if (String(url) === '/api/phonemode') {
      if (st.phone) {
        return Promise.resolve(new Response(JSON.stringify({ok: false,
          error: 'Phone mode is only switched on the PC that is running the IDE.',
          at_this_pc: false}), {status: 403, headers: {'Content-Type': 'application/json'}}));
      }
      return Promise.resolve(new Response(JSON.stringify(body),
        {status: 200, headers: {'Content-Type': 'application/json'}}));
    }
    return real(url, opts);
  };
  if (!window.__qrsImgPatched) {
    window.__qrsImgPatched = true;
    var set = Element.prototype.setAttribute;
    Element.prototype.setAttribute = function (n, value) {
      if (this.tagName === 'IMG' && n === 'src' && String(value).indexOf('/api/phonemode/qr') === 0) {
        value = codeUrl;
      }
      return set.call(this, n, value);
    };
  }
})(%(st)s, %(code)s, %(name)s)"""

SETTLED = ("() => {var p=document.querySelectorAll('[data-tailscale-pill]');"
           "if(!p.length) return false;"
           "for(var i=0;i<p.length;i++){if(p[i].getAttribute('data-pill')==='checking') return false;}"
           "return true;}")

# The steps as the person reads them, top to bottom: number, title, pill, the
# visible words, and whether the code picture is on screen in that step.
READ = """(scope) => Array.prototype.map.call(
  document.querySelectorAll(scope + ' [data-tailscale-step]'), function (li) {
    var num = li.querySelector('.hr-tailscale-step-num');
    var title = li.querySelector('.hr-tailscale-step-title');
    var pill = li.querySelector('[data-tailscale-pill]');
    var img = li.querySelector('img');
    var buttons = Array.prototype.map.call(li.querySelectorAll('button'),
      function (b) { return b.textContent.trim(); });
    return {id: li.getAttribute('data-tailscale-step'), num: num ? num.textContent : '',
      title: title ? title.textContent : '', pill: pill ? pill.textContent : '',
      code: !!(img && img.offsetParent !== null), buttons: buttons,
      text: li.innerText.replace(/\\s+/g, ' ').trim()};
  })"""


def open_guide(page, mobile):
    if mobile:
        page.evaluate("window.PhoneShell.openSheet('settings'); window.SettingsPhoneSheet.showLevelB('integrations')")
        page.wait_for_function("document.body.getAttribute('data-sheet') === 'settings'", timeout=15000)
        return "#hr-sheet-body"
    page.evaluate("window.settingsModal.open({section: 'integrations'})")
    page.wait_for_function(
        "document.querySelector('#settings-modal:not(.hidden) [data-section-id=\"integrations\"]"
        "[aria-selected=\"true\"]') !== null", timeout=20000)
    return "#settings-modal [data-settings-section=\"integrations\"]"


def show(page, mobile, st, code_url):
    page.evaluate(MOCK % {"st": json.dumps(st), "code": json.dumps(code_url),
                          "name": json.dumps(EXAMPLE_NAME)})
    scope = open_guide(page, mobile)
    page.evaluate("(s) => { var b = document.querySelector(s + ' [data-tailscale-recheck]'); if (b) b.click(); }",
                  scope)
    page.wait_for_function(SETTLED, timeout=15000)
    page.wait_for_timeout(500)
    return scope


def focus_step(page, scope):
    """Scroll to the first step not yet done, as the person's eye would go."""
    page.evaluate("""(s) => {
      var steps = document.querySelectorAll(s + ' [data-tailscale-step]');
      var target = steps[steps.length - 1];
      for (var i = 0; i < steps.length; i++) {
        var p = steps[i].querySelector('[data-tailscale-pill]');
        if (p && p.getAttribute('data-pill') !== 'done') { target = steps[i]; break; }
      }
      target.scrollIntoView({block: 'start'});
    }""", scope)
    page.wait_for_timeout(400)


def walk_layout(pw_browser, server, out, layout, viewport, mobile, code_url, log):
    ctx = pw_browser.new_context(viewport=viewport, is_mobile=mobile, has_touch=mobile,
                                 device_scale_factor=1)
    page = ctx.new_page()
    page.goto(server.url)
    if mobile:
        page.wait_for_function("window.PhoneShell !== undefined && document.body.getAttribute('data-shell') === 'phone'",
                               timeout=45000)
    else:
        page.wait_for_function("window.SettingsShell !== undefined && window.settingsModal !== undefined",
                               timeout=45000)
    page.evaluate("(function(){var w=document.getElementById('welcome-screen');"
                  "if(w){w.classList.remove('active');w.style.display='none';}})()")
    log.append("")
    log.append("=== %s ===" % layout)
    walk = list(WALK)
    if mobile:
        walk.append(("06-on-the-phone-itself", "The guide opened ON the phone (the PC refuses the checks there).",
                     {"installed": True, "ready": True, "on": True, "seen": "open", "phone": True}))
    for name, what, st in walk:
        scope = show(page, mobile, st, code_url)
        focus_step(page, scope)
        shot = "%s--%s.png" % (name, layout)
        page.screenshot(path=os.path.join(out, shot))
        log.append("")
        log.append("[%s] %s  (screenshot %s)" % (name, what, shot))
        for s in page.evaluate(READ, scope):
            log.append("  %s. %s [%s]%s" % (s["num"], s["title"], s["pill"],
                                             "  <-- THE CODE TO SCAN IS HERE" if s["code"] else ""))
            log.append("      reads: %s" % s["text"])
            if s["buttons"]:
                log.append("      buttons: %s" % " | ".join(s["buttons"]))
        if mobile:
            page.evaluate("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
        else:
            page.evaluate("window.settingsModal.close()")
    ctx.close()


def main():
    label = sys.argv[1] if len(sys.argv) > 1 else "after"
    out = os.path.join(REPO, "docs", "superpowers", "handbacks", "qrstep-evidence", label)
    os.makedirs(out, exist_ok=True)
    svg = qr_svg(EXAMPLE_CODE_URL)
    if not svg:
        raise SystemExit("the code library is missing, so the code cannot be drawn")
    code_url = "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")
    log = ["qrstep D5 walk (%s): a new person, first step to 'Your phone is open on the IDE now'." % label,
           "Fictional Tailscale name %s; the code carries no key." % EXAMPLE_NAME]
    # No project is pointed at: the guide needs none, and pointing one would
    # write relay/last_opened.json, which this walk must not touch.
    server = harness.Server(None)
    try:
        server.start()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                for layout, viewport, mobile in LAYOUTS:
                    walk_layout(browser, server, out, layout, viewport, mobile, code_url, log)
            finally:
                browser.close()
    finally:
        server.stop()
    with open(os.path.join(out, "walk.txt"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(log) + "\n")
    shots = sorted(f for f in os.listdir(out) if f.endswith(".png"))
    print("\n".join(log))
    print("screenshots=%d in %s" % (len(shots), out))


if __name__ == "__main__":
    main()
