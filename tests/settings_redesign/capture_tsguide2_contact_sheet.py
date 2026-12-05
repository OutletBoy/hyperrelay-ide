"""The tsguide-2 contact sheet: the Settings > Integrations > Tailscale guide
before and after a (fake) phone arrives, with the code shown, as seen on the
phone itself, and the page a refused phone gets -- at 1280 (desktop) and
390x844 (phone), against the real server on an ephemeral port (never 8080).

Run: py tests/settings_redesign/capture_tsguide2_contact_sheet.py

Everything the guide reads is MOCKED in the page with a fictional Tailscale
name; no real name, address or key of this PC reaches a screenshot or a file.
The code shown is drawn from the fictional address WITHOUT any key. The
server is the local launcher's (loopback, --port 0); nothing exposed starts.
"""
import base64
import html
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, os.path.join(REPO, "tests"))

from cdp.driver import Chrome  # noqa: E402
import lib_phone_shell_harness as harness  # noqa: E402
from server.phonemode import qr_svg  # noqa: E402
from server.phonerefusal import REFUSAL_PAGE  # noqa: E402

OUT = os.path.join(REPO, "docs", "superpowers", "handbacks", "tsguide2-evidence")
LAYOUTS = [("desktop-1280", (1280, 800), False), ("phone-390x844", (390, 844), True)]
EXAMPLE_NAME = "your-pc.example-tailnet.ts.net"
EXAMPLE_CODE_URL = "http://%s:8765/" % EXAMPLE_NAME   # no key, on purpose

MOCK = """(function(mode, codeUrl){
  var real = window.__tsg2RealFetch || window.fetch.bind(window);
  window.__tsg2RealFetch = real;
  var ago = function (min) { return Date.now() - min * 60000; };
  var seen = mode === 'after' ? {reached_at: ago(6), signed_in_at: ago(5)}
    : {reached_at: null, signed_in_at: null};
  var body = {on: true, locked_by_launcher: false, locked_note: '', text: {},
      wifi_url: '', anywhere_url: 'http://%(name)s:8765/?k=NOTSHOWN',
      loop_url: '', loop_problem: '',
      tailscale: {installed: true, ready: true, name: '%(name)s', address: '100.64.0.9',
                  source: 'cli', name_source: 'cli'},
      phone_seen: seen};
  window.fetch = function(url, opts){
    if (String(url) === '/api/phonemode') {
      if (mode === 'phone') {
        return Promise.resolve(new Response(JSON.stringify({ok: false,
          error: 'Phone mode is only switched on the PC that is running the IDE.',
          at_this_pc: false}), {status: 403, headers: {'Content-Type': 'application/json'}}));
      }
      return Promise.resolve(new Response(JSON.stringify(body),
        {status: 200, headers: {'Content-Type': 'application/json'}}));
    }
    return real(url, opts);
  };
  if (!window.__tsg2ImgPatched) {
    window.__tsg2ImgPatched = true;
    var set = Element.prototype.setAttribute;
    Element.prototype.setAttribute = function (name, value) {
      if (this.tagName === 'IMG' && name === 'src' && String(value).indexOf('/api/phonemode/qr') === 0) {
        value = codeUrl;
      }
      return set.call(this, name, value);
    };
  }
})(%(mode)s, %(code)s)"""

SETTLED = ("(function(){var p=document.querySelectorAll('[data-tailscale-pill]');"
           "if(!p.length) return false;"
           "for(var i=0;i<p.length;i++){if(p[i].getAttribute('data-pill')==='checking') return false;}"
           "return true;})()")


def open_desktop(browser):
    browser.eval("window.settingsModal.open({section: 'integrations'})")
    browser.wait_for(
        "document.querySelector('#settings-modal:not(.hidden) [data-section-id=\"integrations\"]"
        "[aria-selected=\"true\"]') !== null", timeout=20)
    return "#settings-modal [data-settings-section=\"integrations\"]"


def open_phone(browser):
    browser.eval("window.PhoneShell.openSheet('settings'); window.SettingsPhoneSheet.showLevelB('integrations')")
    browser.wait_for("document.body.getAttribute('data-sheet') === 'settings'", timeout=15)
    return "#hr-sheet-body"


def close(browser, mobile):
    if mobile:
        browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
    else:
        browser.eval("window.settingsModal.close()")


def shoot(browser, name):
    time.sleep(0.8)
    browser.screenshot(os.path.join(OUT, name))
    return name


def show_state(browser, mobile, mode, code_url, show_code=False):
    browser.eval(MOCK % {"name": EXAMPLE_NAME, "mode": json.dumps(mode), "code": json.dumps(code_url)})
    scope = open_phone(browser) if mobile else open_desktop(browser)
    browser.eval("(function(){var b=document.querySelector(%s + ' [data-tailscale-recheck]');"
                 "if(b) b.click();})()" % json.dumps(scope))
    browser.wait_for(SETTLED, timeout=15)
    if show_code:
        browser.eval("document.querySelector(%s + ' [data-tailscale-show-code]').click()" % json.dumps(scope))
        browser.wait_for("(function(){var i=document.querySelector(%s + ' [data-tailscale-code] img');"
                         "return !!(i && i.complete && i.naturalWidth > 0);})()" % json.dumps(scope),
                         timeout=15)
        target = "[data-tailscale-code]"
    else:
        target = "[data-tailscale-step=\"address\"]"
    browser.eval("document.querySelector(%s + ' ' + %s).scrollIntoView({block: 'center'})"
                 % (json.dumps(scope), json.dumps(target)))
    pills = browser.eval("Array.prototype.map.call(document.querySelectorAll(%s + ' [data-tailscale-pill]'),"
                         "function(p){return p.getAttribute('data-pill');}).join(',')" % json.dumps(scope))
    return scope, pills


def capture(browser, server, code_url):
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
        # No project is open (see main), so the welcome screen sits on top of
        # everything. Settings does not need a project: take it out of the way.
        browser.eval("(function(){var w=document.getElementById('welcome-screen');"
                     "if(w){w.classList.remove('active');w.style.display='none';}})()")
        states = [("before", "before", False), ("after", "after", False), ("code", "after", True)]
        if mobile:
            states.append(("on-the-phone", "phone", False))
        for label, mode, show_code in states:
            _, pills = show_state(browser, mobile, mode, code_url, show_code)
            cap = "%s, %s (pills: %s)" % (layout, label, pills)
            tiles.append((cap, shoot(browser, "tailscale-guide--%s--%s.png" % (layout, label))))
            close(browser, mobile)
    # D6: the page a refused phone gets, drawn from the bytes the server sends.
    browser.set_viewport(390, 844, mobile=True, scale_factor=1)
    browser.navigate("data:text/html;base64," + base64.b64encode(REFUSAL_PAGE).decode("ascii"))
    browser.wait_for("document.readyState === 'complete' && !!document.querySelector('h1')", timeout=15)
    tiles.append(("phone-390x844, refused phone page (REFUSAL_PAGE bytes)",
                  shoot(browser, "refused-phone-page--phone-390x844.png")))
    return tiles


def write_sheet(tiles):
    rows = "\n".join(
        '  <figure><img src="%s" alt="%s"><figcaption>%s -- %s</figcaption></figure>'
        % (html.escape(f), html.escape(c), html.escape(c), html.escape(f)) for c, f in tiles)
    page = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>tsguide-2 contact sheet</title>
<style>body{background:#18181b;color:#e4e4e7;font:13px system-ui;margin:24px}
figure{display:inline-block;vertical-align:top;margin:0 16px 24px 0}
img{max-width:640px;max-height:720px;border:1px solid #3f3f46;display:block}
figcaption{margin-top:6px;color:#a1a1aa;max-width:640px}</style></head><body>
<h1>tsguide-2: the Tailscale guide before and after a phone arrives</h1>
<p>Captured %s by tests/settings_redesign/capture_tsguide2_contact_sheet.py against the
real server on an ephemeral loopback port. The status is mocked with a fictional
Tailscale name; the code is drawn from that name with no key.</p>
%s
</body></html>
""" % (time.strftime("%Y-%m-%d %H:%M"), rows)
    with open(os.path.join(OUT, "contact-sheet.html"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(page)


def main():
    os.makedirs(OUT, exist_ok=True)
    svg = qr_svg(EXAMPLE_CODE_URL)
    if not svg:
        raise SystemExit("the code library is missing, so the code tile cannot be drawn")
    code_url = "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")
    # No project is pointed at: the Settings guide needs none, and pointing one
    # would write relay/last_opened.json, which this capture must not touch.
    server = harness.Server(None)
    try:
        server.start()
        with Chrome() as browser:
            tiles = capture(browser, server, code_url)
    finally:
        server.stop()
    write_sheet(tiles)
    for cap, name in tiles:
        print("%-78s %s %d" % (cap, name, os.path.getsize(os.path.join(OUT, name))))
    print("tiles=%d" % len(tiles))


if __name__ == "__main__":
    main()
