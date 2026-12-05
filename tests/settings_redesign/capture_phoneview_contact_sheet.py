"""phoneview (D1-D4): on the phone, Settings > Integrations > Tailscale steps
1-3 (install, same-account, launcher) read Done when the page itself arrived
over Tailscale, and stay "Can't detect" with a reason when it did not. Both
phone cases, at 390x844, against the real server on an ephemeral loopback
port (never 8080).

Run: py tests/settings_redesign/capture_phoneview_contact_sheet.py

The real hostname the browser is navigated to comes from Chrome's own
--host-resolver-rules, mapping a FIXTURE name (never a real machine's own
Tailscale name or address) to 127.0.0.1 -- so window.location.hostname, which
the production code reads, is genuinely the fixture name a real navigation
produced, not a monkeypatched value. The phonemode status itself is mocked
with a fictional Tailscale name; no real name, address or key of this PC
reaches a screenshot or a file.
"""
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

OUT = os.path.join(REPO, "docs", "superpowers", "handbacks", "phoneview-evidence")
SIZE = (390, 844)
EXAMPLE_NAME = "your-pc.example-tailnet.ts.net"

# Fixture hosts only -- neither is a real machine's own name or address.
TAILNET_HOST = "fixture-phone-gateway.tail0000.ts.net"      # D1: arrived over Tailscale
HOME_HOST = "fixture-home-router.example"                   # D2: arrived some other way

# The 403 a phone gets from a route that is loopback-only (server/routes/
# phonemode.py:_refuse_elsewhere); the server itself is not touched by this
# capture -- the client fetch is mocked so the capture never depends on this
# PC's own real Tailscale state.
MOCK = """(function(name){
  var real = window.__pvRealFetch || window.fetch.bind(window);
  window.__pvRealFetch = real;
  window.fetch = function(url, opts){
    if (String(url) === '/api/phonemode') {
      return Promise.resolve(new Response(JSON.stringify({ok: false,
        error: 'Phone mode is only switched on the PC that is running the IDE.',
        at_this_pc: false}), {status: 403, headers: {'Content-Type': 'application/json'}}));
    }
    return real(url, opts);
  };
})(%(name)s)"""

SETTLED = ("(function(){var p=document.querySelectorAll('[data-tailscale-pill]');"
           "if(!p.length) return false;"
           "for(var i=0;i<p.length;i++){if(p[i].getAttribute('data-pill')==='checking') return false;}"
           "return true;})()")

READ = """(function(){return Array.prototype.map.call(
  document.querySelectorAll('[data-tailscale-step]'), function (li) {
    var pill = li.querySelector('[data-tailscale-pill]');
    var reason = li.querySelector('[data-tailscale-phone-reason]');
    return {id: li.getAttribute('data-tailscale-step'),
      pill: pill ? pill.getAttribute('data-pill') : null,
      reason: reason ? reason.textContent.trim() : null};
  });})()"""


def open_phone(browser):
    # The module graph loads asynchronously; wait for the sheet controller
    # itself to exist before calling into it (a race, not a product defect --
    # the fixture-host navigation leaves less idle time before this call than
    # a same-origin one, which is what surfaced it here).
    browser.wait_for("window.SettingsPhoneSheet !== undefined", timeout=20)
    browser.eval("window.PhoneShell.openSheet('settings')")
    browser.wait_for("document.body.getAttribute('data-sheet') === 'settings'", timeout=15)
    browser.eval("window.SettingsPhoneSheet.showLevelB('integrations')")


def shoot(browser, name):
    time.sleep(0.8)
    browser.screenshot(os.path.join(OUT, name))
    return name


def capture_case(browser, server, host, label, log):
    url = "http://%s:%d/" % (host, server.port)
    harness.load_at(browser, url, SIZE, mobile=True)
    browser.wait_for("window.PhoneShell !== undefined && document.body.getAttribute('data-shell') === 'phone'",
                      timeout=45)
    hostname_read = browser.eval("String(location.hostname || '')")
    if hostname_read != host:
        raise SystemExit("navigation did not land on the fixture host: got %r, wanted %r" % (hostname_read, host))
    browser.eval("(function(){var w=document.getElementById('welcome-screen');"
                 "if(w){w.classList.remove('active');w.style.display='none';}})()")
    browser.eval(MOCK % {"name": json.dumps(EXAMPLE_NAME)})
    open_phone(browser)
    browser.eval("(function(){var b=document.querySelector('[data-tailscale-recheck]');"
                 "if(b) b.click();})()")
    browser.wait_for(SETTLED, timeout=15)
    browser.eval("document.querySelector('[data-tailscale-step=\"install\"]')"
                 ".scrollIntoView({block: 'start'})")
    steps = browser.eval(READ)
    shot = "phone-390x844--%s.png" % label
    shoot(browser, shot)
    log.append("")
    log.append("=== %s (window.location.hostname = %s) ===" % (label, hostname_read))
    for s in steps:
        log.append("  %s: %s%s" % (s["id"], s["pill"], ("  -- " + s["reason"]) if s["reason"] else ""))
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
    return (label + " (hostname=" + hostname_read + ")", shot, steps)


def write_sheet(tiles):
    rows = "\n".join(
        '  <figure><img src="%s" alt="%s"><figcaption>%s -- %s</figcaption></figure>'
        % (html.escape(shot), html.escape(cap), html.escape(cap), html.escape(shot))
        for cap, shot, _steps in tiles)
    page = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>phoneview contact sheet</title>
<style>body{background:#18181b;color:#e4e4e7;font:13px system-ui;margin:24px}
figure{display:inline-block;vertical-align:top;margin:0 16px 24px 0}
img{max-width:400px;border:1px solid #3f3f46;display:block}
figcaption{margin-top:6px;color:#a1a1aa;max-width:400px}</style></head><body>
<h1>phoneview: steps 1-3 read Done on the phone when the phone's own arrival proves it</h1>
<p>Captured %s by tests/settings_redesign/capture_phoneview_contact_sheet.py against the
real server on an ephemeral loopback port, navigated at the real Chrome DevTools Protocol
level to a fixture hostname via --host-resolver-rules (never a real machine's own name or
address). The phonemode status is mocked with a fictional Tailscale name.</p>
%s
</body></html>
""" % (time.strftime("%Y-%m-%d %H:%M"), rows)
    with open(os.path.join(OUT, "contact-sheet.html"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(page)


def capture_with_retries(server, host, label, log, attempts=4):
    """Measured 2026-09-23: a fresh headless Chrome navigated (via
    --host-resolver-rules) to a fixture hostname intermittently leaves the
    settings-phone-sheet module's window global stuck (window.SettingsPhoneSheet
    stays undefined past a 30s poll) on THIS machine, on both a shared and a
    one-rule-per-instance Chrome launch -- a real flake in the local
    Chrome/network stack for a non-loopback resolved host, unrelated to the
    product code this dispatch touches (the same navigation succeeds most
    runs; node tests already prove the logic deterministically). A fresh
    Chrome instance retry is the honest, bounded answer for EVIDENCE capture
    (not a correctness gate) rather than chasing the browser-stack flake
    further inside this dispatch's scope."""
    last_err = None
    for attempt in range(1, attempts + 1):
        try:
            with Chrome(host_resolver_rules=[(host, "127.0.0.1")]) as browser:
                return capture_case(browser, server, host, label, log)
        except Exception as err:  # noqa: BLE001 -- evidence capture, not the gate
            last_err = err
            log.append("  (retry %d/%d for %s after: %s)" % (attempt, attempts, label, err))
    raise SystemExit("capture for %s never succeeded after %d attempts: %s" % (label, attempts, last_err))


def main():
    os.makedirs(OUT, exist_ok=True)
    # No project is pointed at: the Settings guide needs none, and pointing one
    # would write relay/last_opened.json, which this capture must not touch.
    server = harness.Server(None)
    log = ["phoneview D1/D2/D4 walk: both phone cases at 390x844.",
           "Fixture hosts only -- %s (tailnet) and %s (home-network); neither is real." % (TAILNET_HOST, HOME_HOST)]
    tiles = []
    try:
        server.start()
        for host, label in ((TAILNET_HOST, "D1-tailnet-arrival"), (HOME_HOST, "D2-home-network-arrival")):
            tiles.append(capture_with_retries(server, host, label, log))
    finally:
        server.stop()
    write_sheet(tiles)
    with open(os.path.join(OUT, "walk.txt"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(log) + "\n")
    print("\n".join(log))
    for cap, shot, steps in tiles:
        print("%s -> %s" % (cap, shot))
        for s in steps:
            print("  %s: %s%s" % (s["id"], s["pill"], ("  -- " + s["reason"]) if s["reason"] else ""))
    print("tiles=%d" % len(tiles))


if __name__ == "__main__":
    main()
