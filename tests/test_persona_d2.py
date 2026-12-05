"""persona-d2 -- Settings > Model & providers: **Your models** first, then ONE
folded group **API keys and providers** (the key list, the key pools and "Set
up a provider"), then Web search.

Plan: docs/PLANS/ide-chat-experience/2026-12-02-persona-redesign-the-who-it-is-panel.md
      (design point 7; Part d, "persona-d2"; the Inputs table's fold row)
Guide: docs/Master-Project-Guide/rebuild/frontend/settings-api-keys.md

The server is the real one (tests/settings_redesign/lib_keys_harness.py, built
on tests/lib_phone_shell_harness.py: a temp data folder deleted at the end, the
fake provider on this PC, every key invented). Chrome is real (tools/cdp) and
every click, tap and key press is real input (CDP Input events); page scripts
read state. What a script SETS is said where it happens: a torn answer from the
key list (a fetch wrapper -- the fault put at the network edge), a storage that
refuses (Storage's two methods throw for the fold's own entry, before the page
loads), the other window (a same-origin frame writing the shared storage and
posting on the key channel, as a second window does) and a held key check
(test_row_states.net, the hold every Settings browser test uses).

Screenshots of the section closed and open at 1280 and 390 go to
docs/superpowers/handbacks/persona-d2-shots/.
"""
import json
import os
import shutil
import sys
import tempfile
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
REDESIGN = os.path.join(HERE, "settings_redesign")
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, HERE)
sys.path.insert(0, REDESIGN)
sys.path.insert(0, REPO)

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_keys_harness as kh               # noqa: E402
from test_row_states import click, tap, key, net, open_desktop, open_phone  # noqa: E402
from server.api_key_store import fingerprint  # noqa: E402

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")

SHOTS = os.path.join(REPO, "docs", "superpowers", "handbacks", "persona-d2-shots")
STORE_KEY = "hr-keys-fold-open"

# ------------------------------------------------------------ the invented keys
WORK = "sk-ant-api03-FIXTUREpd2WORKkey00112233445566778899aabbccdd"
OLD = "sk-ant-api03-FIXTUREpd2BADKEYx0x1x2x3x4x5x6x7x8x9aabbccdd"   # the fake provider turns BADKEY down
STUDIO = "AIzaFIXTUREpd2studioKEY00112233445566778899aabbcc"
TEAM = "sk-proj-FIXTUREpd2teamKEY00112233445566778899aabbccdd"

BASE_LINE = "4 keys -- Anthropic, Google AI Studio, OpenAI -- all working"

# Every page error and refused promise, from the first script on.
RECORDER = r"""
(function(){
  window.__pd2Errors = [];
  window.addEventListener('error', function(e){ window.__pd2Errors.push(String(e.message || e)); });
  window.addEventListener('unhandledrejection', function(e){
    window.__pd2Errors.push('rejection: ' + String((e.reason && e.reason.message) || e.reason)); });
})();
"""


# ============================================================ the roster on disk

def passed():
    return {"ok": True, "kind": "ok", "reason": "", "seq": 1, "at": "2026-12-01T00:00:00.000+00:00"}


def saved(name, provider, raw, checked=True):
    return {"id": fingerprint(raw), "name": name, "provider": provider, "api_key": raw,
            "created_at": "2026-12-01", "last_check": passed() if checked else None}


def model(aid, name, provider, raw, base, enabled=True):
    return {"id": aid, "name": name, "provider": provider, "model": "model-" + aid, "api_key": raw or "",
            "api_key_name": "", "base_url": base, "enabled": enabled,
            "identity_profile_id": "shared-default", "parameters": {}}


def put_roster(stack, keys, agents):
    """Write the roster the next read sees, then make the server read it."""
    path = os.path.join(stack.data, "relay", "roster.json")
    tmp = path + ".pd2tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump({"agents": agents, "api_keys": keys,
                   "active_agent_id": agents[0]["id"] if agents else None, "active_role_id": None}, handle)
    os.replace(tmp, path)
    status, _ = stack.http("GET", "/api/agents/keys")
    assert status == 200


def base_keys():
    return [saved("Work", "anthropic", WORK), saved("Old laptop", "anthropic", OLD),
            saved("Studio", "google", STUDIO), saved("Team", "openai", TEAM)]


def base_agents(stack):
    anth = stack.provider.base + "/anthropic"
    oai = stack.provider.base + "/openai"
    return [model("claude-work", "Claude Work", "anthropic", WORK, anth),
            model("claude-old", "Claude Old", "anthropic", OLD, anth),
            model("gemini-studio", "Gemini Studio", "google", STUDIO, ""),
            model("gpt-team", "GPT Team", "openai", TEAM, oai),
            # turned off and keyless: never "has no key" on the closed line
            model("claude-shelf", "Claude Shelf", "anthropic", "", anth, enabled=False)]


def base_state(stack, extra_agents=()):
    put_roster(stack, base_keys(), base_agents(stack) + list(extra_agents))


# ============================================================ fixtures

def no_agents(_provider_base, _dead):
    return []


@pytest.fixture(scope="module")
def stack():
    s = kh.Stack(agents_fn=no_agents).start()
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
    errs = json.loads(b.eval("JSON.stringify(window.__pd2Errors || [])") or "[]")
    page = b.eval("document.documentElement.outerHTML") or ""
    for raw in (WORK, OLD, STUDIO, TEAM):
        assert raw not in page, (request.node.name, "a saved key reached the page")
    assert not errs, (request.node.name, errs)
    # the next case starts with no choice kept in this browser
    b.eval("(function(){try{localStorage.removeItem(%s);}catch(e){} return 1;})()" % json.dumps(STORE_KEY))


# ============================================================ helpers

def vis(selector):
    """The first node matching `selector` that a person can see: it has a box
    AND no closed <details> hides it (checkVisibility -- a closed fold keeps
    its content laid out, so a box alone says nothing)."""
    return ("(function(){var a=document.querySelectorAll(%s);"
            "for(var i=0;i<a.length;i++){var n=a[i]; if(!n.getClientRects().length) continue;"
            " if(typeof n.checkVisibility==='function' && !n.checkVisibility()) continue; return n;}return null;})()"
            % json.dumps(selector))


FOLD = vis("[data-keys-fold]")
SUMMARY = vis("[data-keys-fold-toggle]")
LINE = vis("[data-keys-fold-line]")


def open_at(browser, stack, phone=False, boot=None):
    """Settings > Model & providers, freshly loaded. `boot`: a script run
    before the page's own (the disclosed fault), for this load only."""
    ident = None
    if boot:
        ident = browser.send("Page.addScriptToEvaluateOnNewDocument", {"source": boot})["identifier"]
    try:
        (open_phone if phone else open_desktop)(browser, stack, "model-providers")
    finally:
        if ident:
            browser.send("Page.removeScriptToEvaluateOnNewDocument", {"identifier": ident})
    browser.wait_for("!!%s" % FOLD, timeout=30)


def ready_line(browser):
    """The closed line once the keys AND the models have answered."""
    browser.wait_for("(function(){var f=%s; return !!f && f.getAttribute('data-keys-fold-ready') === '1';})()"
                     % FOLD, timeout=30)
    return browser.eval("%s.textContent" % LINE)


def line_tone(browser):
    return browser.eval("%s.getAttribute('data-tone')" % LINE)


def is_open(browser):
    return browser.eval("%s.open === true" % FOLD)


def stored(browser):
    return browser.eval("(function(){try{return localStorage.getItem(%s);}catch(e){return 'refused';}})()"
                        % json.dumps(STORE_KEY))


def drawn(browser, selector):
    return browser.eval("!!%s" % vis(selector))


def wait_open(browser, want):
    browser.wait_for("%s.open === %s" % (FOLD, "true" if want else "false"), timeout=10)


def summary_box(browser):
    return json.loads(browser.eval("JSON.stringify((function(){var r=%s.getBoundingClientRect();"
                                   "return {h: r.height, right: r.right, w: window.innerWidth};})())" % SUMMARY))


def shot(browser, name):
    """The viewport with the fold at the top; JPEG when a PNG would pass 1 MB."""
    import base64
    browser.eval("(function(){var g=%s; var n=g ? g.closest('[data-settings-group]') : null;"
                 " if(n) n.scrollIntoView({block: 'start'}); return 1;})()" % FOLD)
    time.sleep(0.4)   # the scroll settles (smooth scrolling is off in Settings; one frame is enough)
    # The kept shots are written only when PD2_SHOTS=1; an ordinary run checks
    # the size in a temp folder, so the check line never changes the tree.
    folder = SHOTS if os.environ.get("PD2_SHOTS") == "1" else tempfile.mkdtemp(prefix="pd2-shot-")
    os.makedirs(folder, exist_ok=True)
    data = base64.b64decode(browser.send("Page.captureScreenshot", {"format": "png"})["data"])
    path = os.path.join(folder, name + ".png")
    if len(data) >= 1024 * 1024:
        data = base64.b64decode(browser.send("Page.captureScreenshot", {"format": "jpeg", "quality": 80})["data"])
        path = os.path.join(folder, name + ".jpg")
    with open(path, "wb") as handle:
        handle.write(data)
    try:
        assert os.path.getsize(path) < 1024 * 1024, path
    finally:
        if folder != SHOTS:
            shutil.rmtree(folder, ignore_errors=True)
    return path


def group_order(browser):
    return json.loads(browser.eval(
        "JSON.stringify([].map.call(document.querySelectorAll('[data-settings-group]'), function(g){"
        " return g.getClientRects().length ? g.getAttribute('data-settings-group') + '|' +"
        " (g.querySelector('.hr-settings-group-title') || {}).textContent : null;}).filter(Boolean))"))


def keyrow(name, inner=None):
    return ("(function(){var a=document.querySelectorAll('[data-key-row]');"
            "for(var i=0;i<a.length;i++){var n=a[i].querySelector('[data-key-name]');"
            "if(n&&n.textContent===%s&&a[i].getClientRects().length)return %s;}return null;})()"
            % (json.dumps(name), "a[i].querySelector(%s)" % json.dumps(inner) if inner else "a[i]"))


# ============================================================ the closed line (desktop, 1280)

def test_pd2_closed_line(stack, browser):
    """Your models first; the fold closed by default with a line that says what
    is inside; open on a click, every control of the key list still there."""
    base_state(stack)
    open_at(browser, stack)
    assert group_order(browser)[:3] == ["roster|Your models", "api-keys|API keys and providers",
                                        "web-search|Web search"]
    assert ready_line(browser) == BASE_LINE
    assert line_tone(browser) == "ok"
    assert is_open(browser) is False
    assert drawn(browser, "[data-add-key]") is False
    assert drawn(browser, "[data-provider-guides]") is False
    assert summary_box(browser)["h"] >= 44
    assert stored(browser) is None
    shot(browser, "1280-closed")
    click(browser, SUMMARY)
    wait_open(browser, True)
    for control in ("[data-add-key]", "[data-make-pool]", "[data-provider-guides] [data-guide-toggle]",
                    "[data-key-check]", "[data-key-menu]"):
        assert drawn(browser, control), control
    assert browser.eval("[].filter.call(document.querySelectorAll('[data-key-row]'),"
                        " function(r){return r.getClientRects().length;}).length") == 4
    assert stored(browser) == "1"
    shot(browser, "1280-open")


def test_pd2_remembered(stack, browser):
    """Open or closed is kept for this person across a reload, both ways."""
    base_state(stack)
    open_at(browser, stack)
    ready_line(browser)
    assert is_open(browser) is False
    click(browser, SUMMARY)
    wait_open(browser, True)
    open_at(browser, stack)          # a reload
    ready_line(browser)
    assert is_open(browser) is True
    click(browser, SUMMARY)
    wait_open(browser, False)
    assert stored(browser) == "0"
    open_at(browser, stack)
    ready_line(browser)
    assert is_open(browser) is False


def test_pd2_two_windows(stack, browser):
    """Another window's choice never moves this window's fold, even when this
    window repaints its list; a reload then reads the newest choice."""
    base_state(stack)
    open_at(browser, stack)
    ready_line(browser)
    click(browser, SUMMARY)
    wait_open(browser, True)
    assert stored(browser) == "1"
    # the other window: closes its fold (its choice kept) and renames a key,
    # which it tells this browser's other tabs about on the key channel
    status, _ = stack.http("POST", "/api/agents/keys/rename", {"id": fingerprint(TEAM), "name": "Team two"})
    assert status == 200
    browser.eval("(function(){var f=document.createElement('iframe'); f.style.display='none';"
                 " document.body.appendChild(f); var w=f.contentWindow;"
                 " w.localStorage.setItem(%s, '0');"
                 " new w.BroadcastChannel('hr-api-keys').postMessage({changed: 'keys'}); return 1;})()"
                 % json.dumps(STORE_KEY))
    browser.wait_for("!!%s" % keyrow("Team two"), timeout=20)   # this window repainted its list
    assert is_open(browser) is True
    assert stored(browser) == "0"                                 # and wrote nothing over the other's choice
    open_at(browser, stack)
    ready_line(browser)
    assert is_open(browser) is False


def test_pd2_open_first_run(stack, browser):
    """No key and no pool at all, no choice kept: it opens by itself (and that
    opening is not kept). A person who closed it keeps it closed."""
    put_roster(stack, [], [])
    open_at(browser, stack)
    assert ready_line(browser) == "No keys yet -- add one to start chatting"
    wait_open(browser, True)
    assert drawn(browser, "[data-add-key]") is True
    assert stored(browser) is None
    click(browser, SUMMARY)
    wait_open(browser, False)
    open_at(browser, stack)
    ready_line(browser)
    assert is_open(browser) is False


def test_pd2_warn_torn(stack, browser):
    """A key list answer that is torn: the closed line warns, the fold does
    not take it for a first run, and inside it says so with Try again."""
    base_state(stack)
    torn = ("(function(){var real=window.fetch.bind(window); window.fetch=function(input, init){"
            " var u=typeof input==='string'?input:(input&&input.url)||'';"
            " var get=!init||String(init.method||'GET').toUpperCase()==='GET';"
            " if(get && /\\/api\\/agents\\/keys(\\?|$)/.test(u)){"
            "  return Promise.resolve(new Response('{\"keys\": [{\"id\": \"k_', {status: 200,"
            "   headers: {'Content-Type': 'application/json'}}));}"
            " return real(input, init);};})();")
    open_at(browser, stack, boot=torn)
    assert ready_line(browser) == "Could not read your keys -- open to try again"
    assert line_tone(browser) == "warn"
    assert is_open(browser) is False
    click(browser, SUMMARY)
    wait_open(browser, True)
    assert drawn(browser, "[data-keys-error]") is True
    assert drawn(browser, "[data-keys-retry]") is True


def test_pd2_many_keys(stack, browser):
    """40 keys from 5 providers: counted, three providers named, never a key name."""
    keys = []
    spread = (("anthropic", "sk-ant-api03-FIXTUREpd2many", 20), ("openai", "sk-proj-FIXTUREpd2many", 10),
              ("google", "AIzaFIXTUREpd2many", 5), ("xai", "xai-FIXTUREpd2many", 3),
              ("deepseek", "sk-FIXTUREpd2manyds", 2))
    for provider, stem, count in spread:
        for i in range(count):
            keys.append(saved("%s key %02d" % (provider, i), provider, "%s%02d00112233445566778899aabbcc" % (stem, i)))
    put_roster(stack, keys, [])
    open_at(browser, stack)
    text = ready_line(browser)
    assert text == "40 keys -- Anthropic, OpenAI, Google AI Studio and 2 more -- all working"
    assert " key 0" not in text
    assert summary_box(browser)["right"] <= summary_box(browser)["w"] + 1


def test_pd2_warn_failed_key(stack, browser):
    """A key's check fails: the closed line warns and names how many."""
    base_state(stack)
    open_at(browser, stack)
    assert ready_line(browser) == BASE_LINE
    click(browser, SUMMARY)
    wait_open(browser, True)
    click(browser, keyrow("Old laptop", "[data-key-check]"))
    browser.wait_for("(function(){var r=%s; return !!r && !!r.querySelector('[data-state=\"bad\"]');})()"
                     % keyrow("Old laptop"), timeout=30)
    click(browser, SUMMARY)
    wait_open(browser, False)
    browser.wait_for("%s.textContent === %s" % (LINE, json.dumps(
        "4 keys -- Anthropic, Google AI Studio, OpenAI -- 1 key not working")), timeout=20)
    assert line_tone(browser) == "warn"


def test_pd2_warn_model_no_key(stack, browser):
    """A turned-on model with no key: the closed line names it and warns."""
    base_state(stack, [model("claude-draft", "Claude Draft", "anthropic", "", stack.provider.base + "/anthropic")])
    open_at(browser, stack)
    assert ready_line(browser) == "4 keys -- Anthropic, Google AI Studio, OpenAI -- Claude Draft has no key"
    assert line_tone(browser) == "warn"
    assert is_open(browser) is False


def test_pd2_search_opens(stack, browser):
    """Settings search for "API key" opens the fold; clearing the search puts
    it back; neither is kept as the person's choice."""
    base_state(stack)
    open_at(browser, stack)
    ready_line(browser)
    assert is_open(browser) is False
    click(browser, "document.getElementById('settings-search')")
    browser.send("Input.insertText", {"text": "API key"})
    wait_open(browser, True)
    assert drawn(browser, "[data-add-key]") is True
    key(browser, "Escape", "Escape", 27)
    wait_open(browser, False)
    assert stored(browser) is None


def test_pd2_search_opens_phone(stack, browser):
    """The phone's search: "API key" shows the group with the fold open."""
    base_state(stack)
    open_at(browser, stack, phone=True)
    ready_line(browser)
    assert is_open(browser) is False
    tap(browser, "document.getElementById('hr-settings-phone-search')")
    browser.send("Input.insertText", {"text": "API key"})
    key(browser, "Enter", "Enter", 13)
    browser.wait_for("(function(){var f=%s; return !!f && f.open === true;})()" % FOLD, timeout=15)
    assert drawn(browser, "[data-add-key]") is True
    assert stored(browser) is None


def test_pd2_keyboard(stack, browser):
    """Tab reaches the closed line; Enter opens, Space closes; a screen reader
    is told expanded or collapsed."""
    base_state(stack)
    open_at(browser, stack)
    ready_line(browser)
    for _ in range(300):
        if browser.eval("document.activeElement === (%s)" % SUMMARY):
            break
        key(browser, "Tab", "Tab", 9)
    assert browser.eval("document.activeElement === (%s)" % SUMMARY), "Tab never reached the fold"
    assert ax_expanded(browser) is False
    key(browser, "Enter", "Enter", 13, text="\r")
    wait_open(browser, True)
    assert ax_expanded(browser) is True
    key(browser, " ", "Space", 32, text=" ")
    wait_open(browser, False)
    assert stored(browser) == "0"


def ax_expanded(browser):
    """The expanded state Chrome hands a screen reader for the closed line."""
    browser.send("Accessibility.enable")
    browser.eval("(function(){var n=%s; n.setAttribute('data-ax-probe','1'); return 1;})()" % SUMMARY)
    doc = browser.send("DOM.getDocument", {"depth": 0})
    found = browser.send("DOM.querySelector", {"nodeId": doc["root"]["nodeId"], "selector": "[data-ax-probe='1']"})
    tree = browser.send("Accessibility.getPartialAXTree", {"nodeId": found["nodeId"], "fetchRelatives": False})
    browser.eval("(function(){var n=%s; n.removeAttribute('data-ax-probe'); return 1;})()" % SUMMARY)
    for node in tree.get("nodes", []):
        for prop in node.get("properties", []):
            if prop.get("name") == "expanded":
                return prop["value"]["value"]
    return None


def test_pd2_phone_closed_line(stack, browser):
    """At 390 wide the closed line is one 44 px target that fits; a tap opens it."""
    base_state(stack)
    open_at(browser, stack, phone=True)
    assert ready_line(browser) == BASE_LINE
    assert is_open(browser) is False
    box = summary_box(browser)
    assert box["h"] >= 44
    assert box["right"] <= box["w"] + 1
    assert group_order(browser)[:2] == ["roster|Your models", "api-keys|API keys and providers"]
    shot(browser, "390-closed")
    tap(browser, SUMMARY)
    wait_open(browser, True)
    assert drawn(browser, "[data-add-key]") is True
    assert stored(browser) == "1"
    shot(browser, "390-open")


def test_pd2_guide_opens_fold(stack, browser):
    """A key check that fails after the person closed the fold opens it again
    at the guide step that fixes it -- an opening that is not kept."""
    base_state(stack)
    open_at(browser, stack)
    ready_line(browser)
    click(browser, SUMMARY)
    wait_open(browser, True)
    net(browser, "/api/agents/keys/check", "hold")
    click(browser, keyrow("Old laptop", "[data-key-check]"))
    browser.wait_for("typeof window.__rsRelease === 'function'", timeout=10)
    click(browser, SUMMARY)
    wait_open(browser, False)
    browser.eval("window.__rsRelease()")
    browser.wait_for("!!%s" % vis("[data-guide-target]"), timeout=30)
    assert is_open(browser) is True
    assert stored(browser) == "0"
    net(browser)


def test_pd2_storage_refused(stack, browser):
    """A browser that refuses the fold's storage still draws the fold, opens
    it on a click, and throws nothing."""
    base_state(stack)
    refuse = ("(function(){var g=Storage.prototype.getItem, s=Storage.prototype.setItem;"
              " Storage.prototype.getItem=function(k){ if(k===%s) throw new Error('refused'); return g.apply(this, arguments);};"
              " Storage.prototype.setItem=function(k){ if(k===%s) throw new Error('refused'); return s.apply(this, arguments);};"
              "})();" % (json.dumps(STORE_KEY), json.dumps(STORE_KEY)))
    open_at(browser, stack, boot=refuse)
    assert ready_line(browser) == BASE_LINE
    assert is_open(browser) is False
    click(browser, SUMMARY)
    wait_open(browser, True)
    assert drawn(browser, "[data-add-key]") is True
