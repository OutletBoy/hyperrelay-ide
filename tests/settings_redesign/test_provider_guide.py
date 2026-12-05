"""keypool-b2b -- the step-by-step provider guide on Settings > Model &
providers > API keys, in a real browser against the real server, at 1280 and
390, plus the enforcer that every provider HyperRelay detects has a guide.

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-30-keypool-b2b-the-provider-guide.md
Guide: docs/Master-Project-Guide/rebuild/frontend/provider-guide.md

The server is the real one (lib_keys_harness: a temp data folder, deleted at
the end; the fake provider on this PC answers each invented key by a marker
in it; the provider check inside the server is faked by PRELUDE). No test
touches the network and every key is invented.

Every click, tap and keystroke is real input (CDP Input events); page
scripts only read state. The leak check (no saved key in the page) and the
page-error check run after every browser case. Shots of the guide closed,
open at step 1, the free-trial tab and open-at-the-step after a refused key
go to docs/superpowers/handbacks/2026-10-30-keypool-b2b-evidence/.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(HERE)
REPO = os.path.dirname(TESTS)
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, TESTS)
sys.path.insert(0, HERE)
sys.path.insert(0, REPO)

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_keys_harness as kh               # noqa: E402
from test_row_states import click, tap, key, open_desktop, open_phone  # noqa: E402
from test_api_keys import (                 # noqa: E402  (one leak check, one recorder)
    RECORDER, leaks, page_html_and_values, DLG, FIELD, CONFIRM, wait_dialog, wait_no_dialog, type_text,
)

EVIDENCE = os.path.join(REPO, "docs", "superpowers", "handbacks", "2026-10-30-keypool-b2b-evidence")
DATA_JS = os.path.join(REPO, "js", "components", "settings", "provider-guide-data.js")
SHARED_JS = os.path.join(REPO, "js", "components", "settings", "api-keys-shared.js")
NODE_FILE = os.path.join(HERE, "test_provider_guide.js")
NODE_TESTS = 50
STORE_KEY = "hr-provider-guides-open"

# ------------------------------------------------------------ the invented keys
GOOD = "sk-ant-api03-FIXTUREguideGOODkey00112233445566778899aabbccdd"
BAD = "sk-ant-api03-FIXTUREguideBADKEYx0x1x2x3x4x5x6x7x8x9aabbccdd"
NOCREDIT = "sk-ant-api03-FIXTUREguideNOCREDITq9w8e7r6t5y4u3i2o1pzzxx"
ELSEWHERE = "sk-proj-FIXTUREguideSAVEDelsewhere00112233445566778899aa"
CLOUD = "AQ.FIXTUREguideCLOUDkey00112233445566778899aabbccddeeff00"
# fix round: a pool's first key, a key its provider never answers for, one it turns down
POOLFIRST = "sk-ant-api03-FIXTUREguidePOOLfirst00112233445566778899aabb"
SILENT = "sk-ant-api03-FIXTUREguideSILENTkey0011223344556677889900aa"
REFUSED = "sk-ant-api03-FIXTUREguideREFUSEDkey001122334455667788990a"
FIXED = "sk-ant-api03-FIXTUREguideGOODfixed00112233445566778899aabbcc"
MINE = (GOOD, BAD, NOCREDIT, ELSEWHERE, CLOUD, POOLFIRST, SILENT, REFUSED, FIXED)

PRELUDE = r'''
from server.engine_rebuild.capabilities import detection as _det
async def _fake_probe_one(row, api_key):
    k = api_key or ""
    if "SILENT" in k: return 0
    if "REFUSED" in k: return 401
    if k.startswith("AQ."): return 200 if row.provider == "vertex" else 403
    if k.startswith("sk-ant-"): return 200 if row.provider == "anthropic" else 401
    return 401
_det._probe_one = _fake_probe_one
'''

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")


def agents(provider_base, dead):
    anth = provider_base + "/anthropic"

    def agent(aid, name, raw, key_name):
        return {"id": aid, "name": name, "provider": "anthropic", "model": "claude-sonnet-5", "api_key": raw,
                "api_key_name": key_name, "api_key_created_at": "2026-10-01", "base_url": anth,
                "enabled": True, "identity_profile_id": "shared-default", "parameters": {}}
    return [agent("guide-good", "Guide Good", GOOD, "Works"),
            agent("guide-bad", "Guide Bad", BAD, "Turned down"),
            agent("guide-credit", "Guide Credit", NOCREDIT, "No credit")]


# ============================================================ the enforcer (no browser)

def _node_ids():
    """GUIDES and KEY_PROVIDERS as the page's own modules export them (node)."""
    node = shutil.which("node")
    assert node, "node is not on PATH"
    from pathlib import Path
    script = ("const d = await import(%s); const s = await import(%s);"
              " console.log(JSON.stringify({guides: Object.keys(d.GUIDES), page: s.KEY_PROVIDERS.map((p) => p.id)}));"
              % (json.dumps(Path(DATA_JS).as_uri()), json.dumps(Path(SHARED_JS).as_uri())))
    done = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60, cwd=REPO)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


# A provider HyperRelay detects that, on purpose, shows the plain three-step
# frame instead of its own guide: id -> the written reason. Empty today.
PLAIN_ON_PURPOSE = {}


def test_every_provider_hyperrelay_detects_has_a_guide_and_a_row_on_the_page():
    """ADR-072 enforcer: the provider set is DETECTION_TABLE. A row added there
    with no guide fails here until it gets one (provider-guide-data.js GUIDES)
    or is listed in PLAIN_ON_PURPOSE with its reason -- and it must be on the
    page (api-keys-shared.js KEY_PROVIDERS) for its guide to show at all."""
    from server.engine_rebuild.capabilities.detection import DETECTION_TABLE, store_provider
    detected = {store_provider(row.provider) for row in DETECTION_TABLE}
    ids = _node_ids()
    guides, page = set(ids["guides"]), set(ids["page"])
    assert detected, "no rows read from DETECTION_TABLE"
    assert detected - guides - set(PLAIN_ON_PURPOSE) == set(), "a detected provider has no guide"
    assert guides - detected == set(), "a guide for a provider HyperRelay does not detect"
    assert detected - page == set(), "a detected provider is not on the API keys page"
    for pid, reason in PLAIN_ON_PURPOSE.items():
        assert reason.strip(), pid


def test_the_pages_refusal_kinds_are_the_servers():
    """ADR-072 enforcer: the kinds the page reads (provider-guide-data.js KEY_REFUSALS +
    PASSING_REFUSALS) are exactly the server's REFUSAL_KINDS, and the passing ones agree."""
    from pathlib import Path
    from server.routes.agent_key_pools import REFUSAL_KINDS, PASSING_KINDS
    script = ("const d = await import(%s); console.log(JSON.stringify({key: d.KEY_REFUSALS,"
              " passing: d.PASSING_REFUSALS}));" % json.dumps(Path(DATA_JS).as_uri()))
    done = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=60, cwd=REPO)
    assert done.returncode == 0, done.stderr[-2000:]
    page = json.loads(done.stdout.strip().splitlines()[-1])
    assert sorted(page["key"] + page["passing"]) == sorted(REFUSAL_KINDS)
    assert sorted(page["passing"]) == sorted(PASSING_KINDS)


def test_the_guide_node_checks_pass():
    node = shutil.which("node")
    assert node, "node is not on PATH"
    done = subprocess.run([node, "--test", NODE_FILE], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=180, cwd=REPO)
    out = done.stdout + done.stderr
    assert done.returncode == 0, out[-3000:]
    assert re.search(r"^# pass %d$" % NODE_TESTS, out, re.M), out[-2000:]
    assert re.search(r"^# fail 0$", out, re.M), out[-2000:]
    assert re.search(r"^# skipped 0$", out, re.M), out[-2000:]


# ============================================================ fixtures

@pytest.fixture(scope="module")
def stack():
    s = kh.Stack(agents_fn=agents, prelude=PRELUDE).start()
    try:
        yield s
    finally:
        s.stop()


@pytest.fixture(scope="module")
def browser():
    with Chrome() as chrome:
        chrome.send("Page.enable")
        chrome.send("Page.addScriptToEvaluateOnNewDocument", {"source": RECORDER})
        yield chrome


@pytest.fixture(autouse=True)
def _page_checks(request):
    yield
    if "browser" not in request.fixturenames:
        return
    b = request.getfixturevalue("browser")
    errs = json.loads(b.eval("JSON.stringify((window.__keysRec || {}).errors || [])") or "[]")
    page = page_html_and_values(b)
    bodies = b.eval("JSON.stringify((window.__keysRec || {}).bodies || [])") or ""
    assert not leaks(page, MINE), (request.node.name, leaks(page, MINE))
    assert not leaks(bodies, MINE), (request.node.name, "a key reached the page in an answer")
    assert not errs, (request.node.name, errs)
    # the next case starts with every guide closed (this browser's memory)
    b.eval("(function(){try{localStorage.removeItem(%s);}catch(e){} return 1;})()" % json.dumps(STORE_KEY))


# ============================================================ helpers

def G(pid, inner=None):
    base = "document.querySelector('[data-guide-provider=\"%s\"]')" % pid
    if not inner:
        return base
    return "(function(){var r=%s; return r ? r.querySelector(%s) : null;})()" % (base, json.dumps(inner))


def KEYROW(name, inner=None):
    return ("(function(){var a=document.querySelectorAll('[data-key-row]');"
            "for(var i=0;i<a.length;i++){var n=a[i].querySelector('[data-key-name]');"
            "if(n&&n.textContent===%s)return %s;}return null;})()"
            % (json.dumps(name), "a[i].querySelector(%s)" % json.dumps(inner) if inner else "a[i]"))


def wait_guides(browser):
    browser.wait_for("!!document.querySelector('[data-keys-surface] [data-provider-guides] [data-guide-toggle]')",
                     timeout=30)


def open_keys(browser, stack, phone=False):
    (open_phone if phone else open_desktop)(browser, stack, "model-providers")
    wait_guides(browser)


def expanded(browser, pid):
    return browser.eval("%s.getAttribute('aria-expanded')" % G(pid, "[data-guide-toggle]"))


def pills(browser, pid, tab="setup"):
    return json.loads(browser.eval(
        "JSON.stringify([].map.call(%s.querySelectorAll('[data-guide-step]'), function(li){"
        "var p=li.querySelector('[data-guide-pill]'); return p ? p.getAttribute('data-pill') : '';}))"
        % G(pid, '[data-guide-tabpanel="%s:%s"]' % (pid, tab))))


def target_step(browser):
    return browser.eval("(function(){var t=document.querySelectorAll('[data-guide-target]');"
                        " return t.length === 1 ? t[0].getAttribute('data-guide-step') + '@' +"
                        " t[0].closest('[data-guide-provider]').getAttribute('data-guide-provider') :"
                        " String(t.length);})()")


def shot(browser, name, node_js):
    """Scroll the node to the top and take the picture once it stays there: a repaint
    after a check puts focus back on the row's Check key (fix round), which scrolls
    the page to that row, so one scroll can be undone before the picture."""
    inview = ("(function(){var n=%s; if(!n) return true; var r=n.getBoundingClientRect();"
              " return r.top >= 0 && r.top < window.innerHeight / 2;})()" % node_js)
    for _ in range(10):
        browser.eval("(function(){var n=%s; if(n) n.scrollIntoView({block: 'start'}); return 1;})()" % node_js)
        time.sleep(0.4)
        if browser.eval(inview):
            break
    assert browser.eval(inview) is True, "the node never stayed in view for " + name
    return browser.screenshot(os.path.join(EVIDENCE, name))


def no_sideways_scroll(browser):
    return browser.eval("(function(){var a=document.querySelectorAll('[data-provider-guides], [data-provider-guides] *');"
                        "for(var i=0;i<a.length;i++){var n=a[i]; if(!n.getClientRects().length) continue;"
                        "var r=n.getBoundingClientRect(); if(r.right > window.innerWidth + 1) return n.className.baseVal"
                        " !== undefined ? n.className.baseVal : (n.className || n.tagName);}"
                        "return '';})()")


def overlapping_words(browser):
    """Two words of one shown drawing drawn over each other: '' when none."""
    return browser.eval(
        "(function(){var out='';"
        "document.querySelectorAll('svg[data-guide-picture]').forEach(function(svg){"
        " if(out || !svg.getClientRects().length) return;"
        " var t=[].map.call(svg.querySelectorAll('text'), function(n){return [n.textContent, n.getBBox()];});"
        " for(var i=0;i<t.length;i++) for(var j=i+1;j<t.length;j++){var a=t[i][1], b=t[j][1];"
        "  if(a.x < b.x+b.width && b.x < a.x+a.width && a.y < b.y+b.height && b.y < a.y+a.height)"
        "   out = svg.getAttribute('data-guide-picture')+': '+t[i][0]+' / '+t[j][0];}"
        "}); return out;})()")


def tab_to(browser, selector_js, limit=300):
    for _ in range(limit):
        if browser.eval("document.activeElement === (%s)" % selector_js):
            return
        key(browser, "Tab", "Tab", 9)
    raise AssertionError("Tab never reached %s" % selector_js)


def check_key(browser, name, press):
    press(browser, KEYROW(name, "[data-key-check]"))
    browser.wait_for("(function(){var r=%s; return !!r && !r.querySelector('[data-key-check]').disabled"
                     " && r.querySelector('[data-key-check]').getAttribute('aria-busy') !== 'true';})()"
                     % KEYROW(name), timeout=20)


# ============================================================ the PC (1280)

def test_desktop_the_guide_starts_closed_and_opens_in_place_at_step_1(stack, browser):
    open_keys(browser, stack)
    order = json.loads(browser.eval("JSON.stringify([].map.call(document.querySelectorAll('[data-guide-provider]'),"
                                    " function(n){return n.getAttribute('data-guide-provider');}))"))
    assert order == ["anthropic", "openai", "google", "xai", "deepseek", "vertex"]
    assert all(expanded(browser, p) == "false" for p in order)
    assert browser.eval("document.querySelectorAll('[data-guide-panel]:not([hidden])').length") == 0
    shot(browser, "1280-guide-closed.png", "document.querySelector('[data-provider-guides]')")
    click(browser, G("google", "[data-guide-toggle]"))
    browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % G("google", "[data-guide-toggle]"), timeout=5)
    assert pills(browser, "google") == ["not-yet", "not-yet", "not-yet", "optional"]
    assert browser.eval("%s.textContent" % G("google", '[data-guide-step="make-key"] .hr-guide-step-num')) == "1"
    assert browser.eval("!!%s" % G("google", '[data-guide-step="make-key"] svg[role="img"]')) is True
    href = browser.eval("%s.getAttribute('href')" % G("google", '[data-guide-step="make-key"] a'))
    assert href == "https://aistudio.google.com/app/apikey"
    assert overlapping_words(browser) == ""
    shot(browser, "1280-guide-open-step-1.png", G("google"))
    # the Anthropic keys here: a key saved, so its first two steps are done
    click(browser, G("anthropic", "[data-guide-toggle]"))
    browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % G("anthropic", "[data-guide-toggle]"), timeout=5)
    assert pills(browser, "anthropic")[:2] == ["done", "done"]
    # remembered in this browser: open again after a reload; closed stays closed
    click(browser, G("anthropic", "[data-guide-close]"))
    assert browser.eval("document.activeElement === %s" % G("anthropic", "[data-guide-toggle]")) is True
    open_keys(browser, stack)
    assert expanded(browser, "google") == "true"
    assert expanded(browser, "anthropic") == "false"
    assert no_sideways_scroll(browser) == ""


def test_desktop_keyboard_only_vertex_guide_and_the_free_trial_tab(stack, browser):
    open_keys(browser, stack)
    tab_to(browser, G("vertex", "[data-guide-toggle]"))
    key(browser, "Enter", "Enter", 13, text="\r")
    browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % G("vertex", "[data-guide-toggle]"), timeout=5)
    assert pills(browser, "vertex") == ["unknown", "not-yet", "not-yet", "not-yet"]
    trial = G("vertex", '[data-guide-tabpanel="vertex:trial"]')
    assert browser.eval("%s.hidden" % trial) is True, "the trial tab never shows until it is chosen"
    tab_to(browser, G("vertex", '[data-guide-tab="vertex:setup"]'))
    key(browser, "ArrowRight", "ArrowRight", 39)
    assert browser.eval("document.activeElement === %s" % G("vertex", '[data-guide-tab="vertex:trial"]')) is True
    assert browser.eval("%s.hidden" % trial) is False
    words = browser.eval("%s.textContent" % trial)
    for part in ("$300", "90 days", "Google's offer", "may change"):
        assert part in words, part
    assert browser.eval("%s.querySelector('a[href=\"https://docs.cloud.google.com/free/docs/free-cloud-features\"]')"
                        " !== null" % trial) is True
    assert overlapping_words(browser) == ""
    shot(browser, "1280-guide-free-trial-tab.png", G("vertex"))
    key(browser, "ArrowRight", "ArrowRight", 39)   # wraps back to the setup tab
    assert browser.eval("%s.hidden" % trial) is True


def test_desktop_a_check_that_fails_opens_the_guide_at_the_step_that_fixes_it(stack, browser):
    open_keys(browser, stack)
    assert expanded(browser, "anthropic") == "false"
    check_key(browser, "Turned down", click)
    browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % G("anthropic", "[data-guide-toggle]"), timeout=10)
    assert target_step(browser) == "make-key@anthropic"
    assert browser.eval("%s.getAttribute('data-pill')" % G("anthropic", "[data-guide-target] [data-guide-pill]"))         == "fix", "the step to fix is never shown as Done"
    live = browser.eval("(document.getElementById('set-live') || document.getElementById('set-live-page')"
                        " || {}).textContent || ''")
    assert "The Anthropic guide is open at step 1" in live, live
    shot(browser, "1280-guide-open-at-step-after-refused-key.png", G("anthropic"))
    # an account out of credit: the Check step (3), not the first
    check_key(browser, "No credit", click)
    browser.wait_for("(function(){var t=document.querySelector('[data-guide-target]');"
                     " return !!t && t.getAttribute('data-guide-step') === 'check';})()", timeout=10)
    assert target_step(browser) == "check@anthropic"
    # not kept: an opening the person did not choose is gone after a reload
    open_keys(browser, stack)
    assert expanded(browser, "anthropic") == "false"
    # negative: a key that works opens nothing
    check_key(browser, "Works", click)
    time.sleep(0.5)
    assert expanded(browser, "anthropic") == "false"
    assert target_step(browser) == "0"


def test_desktop_a_refused_project_in_a_dialog_opens_the_vertex_guide_behind_it(stack, browser):
    open_keys(browser, stack)
    click(browser, "document.querySelector('[data-keys-surface] [data-make-pool]')")
    wait_dialog(browser)
    for field, value in (("name", "Cloud guide pool"), ("api_key", CLOUD)):
        click(browser, FIELD(field))
        type_text(browser, value)
    click(browser, FIELD("terms_accepted"))
    click(browser, CONFIRM)
    browser.wait_for("(function(){var d=%s; var r=d&&d.querySelector('[data-dialog-field-row=vertex_project]');"
                     " var e=r&&r.querySelector('.hr-set-dialog-field-error'); return !!e && !e.hidden;})()" % DLG,
                     timeout=20)
    assert expanded(browser, "vertex") == "true"
    assert target_step(browser) == "paste@vertex"
    key(browser, "Escape", "Escape", 27)
    wait_no_dialog(browser)
    assert expanded(browser, "vertex") == "true", "there when the dialog closes"


def test_desktop_a_key_saved_elsewhere_turns_its_pill_done_while_the_guide_is_open(stack, browser):
    open_keys(browser, stack)
    click(browser, G("openai", "[data-guide-toggle]"))
    browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % G("openai", "[data-guide-toggle]"), timeout=5)
    assert pills(browser, "openai")[0] == "not-yet"
    status, _ = stack.http("POST", "/api/agents/keys/add",
                           {"provider": "openai", "name": "From the phone", "api_key": ELSEWHERE})
    assert status == 200
    # no click, no focus: the open guide re-reads the list on its own
    browser.wait_for("(function(){var p=%s; return !!p && p.getAttribute('data-pill') === 'done';})()"
                     % G("openai", '[data-guide-step="make-key"] [data-guide-pill]'), timeout=30)
    assert expanded(browser, "openai") == "true", "the re-read keeps the guide open"


# ============================================================ the phone (390)

def test_phone_closed_open_trial_and_open_at_step_with_taps_and_no_sideways_scroll(stack, browser):
    open_keys(browser, stack, phone=True)
    assert no_sideways_scroll(browser) == ""
    size = json.loads(browser.eval("JSON.stringify((function(){var r=%s.getBoundingClientRect();"
                                   " return [r.width, r.height];})())" % G("google", "[data-guide-toggle]")))
    assert size[1] >= 44, size
    shot(browser, "390-guide-closed.png", "document.querySelector('[data-provider-guides]')")
    tap(browser, G("google", "[data-guide-toggle]"))
    browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % G("google", "[data-guide-toggle]"), timeout=10)
    assert no_sideways_scroll(browser) == ""
    shot(browser, "390-guide-open-step-1.png", G("google"))
    tap(browser, G("vertex", "[data-guide-toggle]"))
    browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % G("vertex", "[data-guide-toggle]"), timeout=10)
    tap(browser, G("vertex", '[data-guide-tab="vertex:trial"]'))
    browser.wait_for("%s.hidden === false" % G("vertex", '[data-guide-tabpanel="vertex:trial"]'), timeout=5)
    assert no_sideways_scroll(browser) == ""
    assert overlapping_words(browser) == ""
    shot(browser, "390-guide-free-trial-tab.png", G("vertex"))
    check_key(browser, "Turned down", tap)
    browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % G("anthropic", "[data-guide-toggle]"), timeout=10)
    assert target_step(browser) == "make-key@anthropic"
    assert no_sideways_scroll(browser) == ""
    shot(browser, "390-guide-open-at-step-after-refused-key.png", G("anthropic", "[data-guide-target]"))



# ============================================================ fix round (SUPERVISOR 2026-10-30 03:06)

def field_error_shown(field):
    return ("(function(){var d=%s; var r=d&&d.querySelector('[data-dialog-field-row=%s]');"
            " var e=r&&r.querySelector('.hr-set-dialog-field-error'); return !!e && !e.hidden;})()" % (DLG, field))


def POOLROW(pid, inner):
    return ("(function(){var r=document.querySelector('[data-pool-row=\"%s\"]');"
            " return r ? r.querySelector(%s) : null;})()" % (pid, json.dumps(inner)))


def add_to_pool(browser, pid, raw):
    """Add a key to a pool the way a person does: open the pool, Add a key, paste, Add key."""
    if browser.eval("%s.getAttribute('aria-expanded')" % POOLROW(pid, "[data-pool-open]")) != "true":
        click(browser, POOLROW(pid, "[data-pool-open]"))
        browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % POOLROW(pid, "[data-pool-open]"), timeout=10)
    click(browser, POOLROW(pid, "[data-pool-add-key]"))
    wait_dialog(browser)
    click(browser, FIELD("api_key"))
    type_text(browser, raw)
    click(browser, CONFIRM)
    browser.wait_for(field_error_shown("api_key"), timeout=20)
    return browser.eval("(function(){var d=%s; var r=d.querySelector('[data-dialog-field-row=api_key]');"
                        " return r.querySelector('.hr-set-dialog-field-error').textContent;})()" % DLG)


def test_desktop_a_pool_key_nobody_could_check_opens_no_guide_but_a_refused_one_does(stack, browser):
    """CQ 3: "could not check just now" is not the key's fault, so no guide opens at
    "make a key"; a key the provider turned down still opens it (both ways)."""
    status, made = stack.http("POST", "/api/key-pools/create", {"name": "Guide pool", "api_key": POOLFIRST,
                                                                "terms_accepted": True, "provider": "anthropic"})
    assert status == 200, made
    pid = json.loads(made)["pool"]["id"]
    open_keys(browser, stack)
    browser.wait_for("document.querySelector('[data-pool-row=\"%s\"]') !== null" % pid, timeout=20)
    said = add_to_pool(browser, pid, SILENT)
    assert "did not answer" in said, said
    assert expanded(browser, "anthropic") == "false", "no answer: no guide opens"
    assert target_step(browser) == "0"
    key(browser, "Escape", "Escape", 27)
    wait_no_dialog(browser)
    assert expanded(browser, "anthropic") == "false"
    said = add_to_pool(browser, pid, REFUSED)
    assert "did not accept this key" in said, said
    assert expanded(browser, "anthropic") == "true", "a refused key opens the guide behind the dialog"
    assert target_step(browser) == "make-key@anthropic"
    key(browser, "Escape", "Escape", 27)
    wait_no_dialog(browser)


KEY_LIST_READS = ("((window.__keysRec || {}).bodies || []).filter(function(b){"
                  "return /\\/api\\/agents\\/keys(\\?|$)/.test(b.url);}).length")


def key_list_reads(browser):
    return browser.eval(KEY_LIST_READS)


def test_desktop_settings_closed_an_open_guide_reads_nothing_until_settings_opens(stack, browser):
    """CQ 2: a guide left open re-reads the list only while it is on screen."""
    open_keys(browser, stack)
    click(browser, G("google", "[data-guide-toggle]"))
    browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % G("google", "[data-guide-toggle]"), timeout=5)
    click(browser, "document.querySelector('#settings-modal .hr-settings-close')")
    browser.wait_for("document.getElementById('settings-modal').classList.contains('hidden')", timeout=5)
    time.sleep(2)      # a read already on its way when Settings closed lands first
    before = key_list_reads(browser)
    time.sleep(12.5)   # past one re-read period (WATCH_MS, 10 s)
    assert key_list_reads(browser) == before, "Settings closed: the list was read again"
    browser.eval("window.settingsModal.open({section: 'model-providers'})")
    wait_guides(browser)
    assert expanded(browser, "google") == "true", "remembered open"
    # one read for the paint, then the timer's own: it started again
    browser.wait_for("(%s) >= %d" % (KEY_LIST_READS, before + 2), timeout=25)


def test_desktop_fix_this_clears_once_the_key_works_and_check_key_never_scrolls(stack, browser):
    """CQ 1 and CQ 4. Runs last: it fixes the "Turned down" key for good."""
    open_keys(browser, stack)
    browser.send("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 420, "deviceScaleFactor": 1,
                                                       "mobile": False})
    try:
        row = KEYROW("Turned down")
        browser.eval("(function(){%s.scrollIntoView({block: 'center'}); return 1;})()" % row)
        time.sleep(0.3)
        top = browser.eval("Math.round(%s.getBoundingClientRect().top)" % row)
        check_key(browser, "Turned down", click)
        browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % G("anthropic", "[data-guide-toggle]"),
                         timeout=10)
        assert target_step(browser) == "make-key@anthropic"
        assert browser.eval("%s.getBoundingClientRect().top >= window.innerHeight"
                            % G("anthropic", "[data-guide-target]")) is True, "the step is below the fold here"
        assert browser.eval("Math.round(%s.getBoundingClientRect().top)" % row) == top, "it scrolled away from the row"
        focus = browser.eval("(function(){var a=document.activeElement; return a ? a.tagName + ' ' +"
                             " (a.getAttribute('data-key-check') !== null ? 'check' : a.className) + ' ' +"
                             " (a.closest('[data-key-row]') === %s) : 'none';})()" % row)
        assert focus.endswith(" true"), "focus stays on the row the person used: " + focus
    finally:
        browser.send("Emulation.clearDeviceMetricsOverride", {})
    # fixed in another tab: the key replaced with one that works, and checked there
    status, listed = stack.http("GET", "/api/agents/keys")
    assert status == 200
    kid = [k["id"] for k in json.loads(listed)["keys"] if k.get("name") == "Turned down"][0]
    status, replaced = stack.http("POST", "/api/agents/keys/replace", {"id": kid, "api_key": FIXED})
    assert status == 200, replaced
    status, checked = stack.http("POST", "/api/agents/keys/check", {"id": json.loads(replaced)["key"]["id"]})
    assert status == 200 and json.loads(checked)["ok"] is True, checked
    # no click: the open guide re-reads, sees a key that works now, and the mark goes
    browser.wait_for("document.querySelectorAll('[data-guide-target]').length === 0", timeout=30)
    assert browser.eval("document.querySelectorAll('[data-guide-target-note]').length") == 0
    assert pills(browser, "anthropic")[0] == "done"
    assert expanded(browser, "anthropic") == "true", "the guide stays open"
