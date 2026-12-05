"""keypool-b2a -- key pools on the API keys page, and a model that picks a pool,
in a real browser against the real server.

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-b2a-pools-on-the-keys-page.md
(items 1-8, the edge list, folds 2-5, minors 7-13).

The server is the real one (tests/settings_redesign/lib_keys_harness.py: a
temp data folder, no key of this PC, nothing leaves this PC). The provider
check is faked INSIDE the started server by the harness prelude (fold 3):
``detection._probe_one`` answers by made-up markers in the key, and the live
model list answers one fixture model. No server code changes for a test, no
test touches the network, every key here is invented.

Every click, tap and keystroke is real input (CDP Input events). Page scripts
only READ state, focus a field, or record what was sent and received. The leak
check (no saved key in the page) and the page-error check run after every
browser case.
"""
import json
import os
import re
import sys
import time
import uuid

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(HERE)
REPO = os.path.dirname(TESTS)
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, TESTS)
sys.path.insert(0, HERE)

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_keys_harness as kh               # noqa: E402
from test_row_states import click, tap, key, open_desktop, open_phone  # noqa: E402
from test_api_keys import (                 # noqa: E402  (one leak check, one recorder)
    RECORDER, leaks, page_html_and_values, DLG, FIELD, CONFIRM, CANCEL,
    wait_dialog, wait_no_dialog, type_text, enter, esc, choose,
)

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")

# ------------------------------------------------------------ the server's words
NO_TERMS = "Read the notice about using several keys and tick that you accept it, then make the pool."
POOL_GONE = "That key pool is no longer saved. Refresh the page to see the pools you have."
NO_NAME = "Give the pool a name, like Work Google."
VERTEX_NO_PROJECT = ("A Google Vertex AI key needs its Google Cloud project. Type the project id beside "
                     "the key, then add it.")
LEAVE = "To move this model off the pool %s, paste a key or choose a saved key."
RESTING_MODELS = ("Every key in %s is resting after a limit, so its model list cannot be read just now. "
                  "Try again in a few minutes.")
NOT_REACHED = "HyperRelay did not answer. Check that it is still running."

# ------------------------------------------------------------ the invented keys
SOLO_KEY = "sk-ant-api03-FIXTUREsoloKEYforTHEpool00112233445566778899aa"
VERTEX_SOLO_KEY = "AQ.FIXTUREvertexSOLOkey00112233445566778899aabbccddeeff"
MINE = [SOLO_KEY, VERTEX_SOLO_KEY]

PRELUDE = r'''
from server.engine_rebuild.capabilities import detection as _det
async def _fake_probe_one(row, api_key):
    k = api_key or ""
    if "SILENT" in k: return 0
    if "REJECT" in k: return 401
    if "LIMIT" in k: return 429
    if k.startswith("AQ."): return 200 if row.provider == "vertex" else 403
    if k.startswith("sk-ant-"): return 200 if row.provider == "anthropic" else 401
    if k.startswith("sk-"): return 200 if row.provider == "openai" else 401
    return 401
_det._probe_one = _fake_probe_one
from server.engine_rebuild.capabilities import roster_listing as _rl
async def _fake_live(provider, records, on_discovered=None, **kw):
    return {"provider": provider, "live": True,
            "models": [{"model_id": "pool-fixture-model", "display_name": "Pool Fixture Model",
                        "sources": ["Pool fixture"]}],
            "sources": [{"label": "Pool fixture", "ok": True, "count": 1, "error": ""}]}
_rl.list_live_models = _fake_live
'''


def pk(marker="", prefix="sk-ant-api03-"):
    """An invented pool key, never used before; ``marker`` picks the fake check's answer."""
    raw = prefix + "FIXTUREpool" + marker + uuid.uuid4().hex + "aa"
    MINE.append(raw)
    return raw


def vk(marker=""):
    return pk(marker, prefix="AQ.")


def agents(provider_base, dead):
    anth = provider_base + "/anthropic"

    def agent(aid, name, provider, model, raw, key_name, extra=None):
        rec = {"id": aid, "name": name, "provider": provider, "model": model, "api_key": raw,
               "api_key_name": key_name, "api_key_created_at": "2026-10-01", "base_url": anth,
               "enabled": True, "identity_profile_id": "shared-default", "parameters": {}}
        rec.update(extra or {})
        return rec
    return [
        agent("claude-solo", "Claude Solo", "anthropic", "claude-sonnet-5", SOLO_KEY, "Solo"),
        agent("vertex-solo", "Vertex Solo", "vertex", "gemini-2.5-flash", VERTEX_SOLO_KEY, "Cloud solo",
              {"vertex_project": "fixture-project-1", "base_url": ""}),
    ]


# ------------------------------------------------------------ fixtures

REQUESTS = r"""(function(){
  if (window.__poolReq) return;
  var sent = window.__poolReq = [];
  window.__poolBusy = 0;
  window.__hold = {};   // url -> ms: a test holds that request back (a slow answer)
  window.__stub = {};   // url -> {status, body}: a test answers that GET itself (fix round 2)
  var inner = window.fetch;
  window.fetch = function (input, init) {
    var u = typeof input === 'string' ? input : (input && input.url) || '';
    var method = (init && init.method) || 'GET';
    // a test turns on window.__failPools: the pool list read fails as a dead server's would
    if (window.__failPools && u === '/api/key-pools' && method === 'GET') {
      return Promise.reject(new TypeError('Failed to fetch'));
    }
    sent.push({url: u, method: method, body: init && typeof init.body === 'string' ? init.body : ''});
    var stub = method === 'GET' && window.__stub[u];
    if (stub) {
      return Promise.resolve(new Response(JSON.stringify(stub.body),
        {status: stub.status, headers: {'Content-Type': 'application/json'}}));
    }
    window.__poolBusy += 1;
    var done = function () { window.__poolBusy -= 1; };
    var self = this, args = arguments, wait = window.__hold[u] || 0;
    var asked = wait ? new Promise(function (r) { setTimeout(r, wait); }).then(function () {
      return inner.apply(self, args);
    }) : inner.apply(this, arguments);
    asked.then(done, done);
    return asked;
  };
})();"""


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
        chrome.send("Page.addScriptToEvaluateOnNewDocument", {"source": REQUESTS})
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
    keys = tuple(MINE)
    assert not leaks(page, keys), (request.node.name, leaks(page, keys))
    assert not leaks(bodies, keys), (request.node.name, "a key reached the page in an answer")
    assert not errs, (request.node.name, errs)


# ------------------------------------------------------------ helpers

def http_json(stack, method, path, body=None):
    status, text = stack.http(method, path, body)
    try:
        return status, json.loads(text)
    except ValueError:
        return status, {"raw": text}


def make_pool(stack, name, raws, project=""):
    """A pool made over HTTP (another device, or a setup step): its id and member ids."""
    body = {"name": name, "api_key": raws[0], "terms_accepted": True}
    if project:
        body["vertex_project"] = project
    status, ans = http_json(stack, "POST", "/api/key-pools/create", body)
    assert status == 200, (status, ans)
    pid = ans["pool"]["id"]
    for raw in raws[1:]:
        extra = {"vertex_project": project} if project else {}
        status, ans = http_json(stack, "POST", "/api/key-pools/add-key", dict(pool_id=pid, api_key=raw, **extra))
        assert status == 200, (status, ans)
    return pid, [m["id"] for m in ans["pool"]["members"]]


def pools(stack):
    status, ans = http_json(stack, "GET", "/api/key-pools")
    assert status == 200, ans
    return {p["id"]: p for p in ans["pools"]}


def unique(base):
    return "%s %s" % (base, uuid.uuid4().hex[:5])


def roster_agent(stack, aid):
    return next((a for a in stack.roster()["agents"] if a["id"] == aid), None)


def J(selector, scope="document"):
    return "%s.querySelector(%s)" % (scope, json.dumps(selector))


def POOL(pid, inner=None):
    base = "document.querySelector('[data-pool-row=\"%s\"]')" % pid
    if not inner:
        return base
    return "(function(){var r=%s; return r ? r.querySelector(%s) : null;})()" % (base, json.dumps(inner))


def MEMBER(pid, mid, inner=None):
    sel = '[data-pool-row="%s"] [data-pool-key="%s"]' % (pid, mid)
    if inner:
        sel += " " + inner
    return "document.querySelector(%s)" % json.dumps(sel)


def text(browser, node_js):
    return browser.eval("(function(){var n=%s; return n ? n.textContent.replace(/\\s+/g,' ').trim() : null;})()"
                        % node_js)


def exists(browser, node_js):
    return browser.eval("!!(%s)" % node_js) is True


def wait_text(browser, node_js, want, timeout=20):
    browser.wait_for("(function(){var n=%s; return !!n && n.textContent.replace(/\\s+/g,' ').indexOf(%s) !== -1;})()"
                     % (node_js, json.dumps(want)), timeout=timeout)


def member_order(browser, pid):
    return json.loads(browser.eval(
        "JSON.stringify([].map.call(document.querySelectorAll('[data-pool-row=\"%s\"] [data-pool-key]'),"
        " function(n){return n.getAttribute('data-pool-key');}))" % pid))


def open_keys(browser, stack):
    open_desktop(browser, stack, "model-providers")
    wait_keys(browser)


def wait_keys(browser):
    browser.wait_for("!!document.querySelector('[data-keys-surface] [data-make-pool]') && "
                     "document.querySelector('[data-keys-count]').textContent.indexOf('Loading') === -1",
                     timeout=30)


def reload_keys(browser):
    """The window regains focus (a headless browser has no window to focus: the
    page's own focus listener is what a real refocus fires -- disclosed)."""
    browser.eval("window.dispatchEvent(new Event('focus'))")


def quiet(browser, hold=0.4, timeout=15):
    """Wait until the page has asked nothing for `hold` seconds: the re-read a
    first press starts (the window takes focus) has landed, so a change made
    "elsewhere" after this is one the page has not seen yet."""
    deadline = time.time() + timeout
    still_since = None
    while time.time() < deadline:
        if browser.eval("window.__poolBusy || 0") == 0:
            still_since = still_since or time.time()
            if time.time() - still_since >= hold:
                return
        else:
            still_since = None
        time.sleep(0.05)
    raise AssertionError("the page kept asking the server for %ss" % timeout)


def open_pool(browser, pid, press=None):
    """Open the pool's row (press: click on the PC, tap on the phone page)."""
    browser.wait_for("%s !== null" % POOL(pid), timeout=20)
    if browser.eval("%s.getAttribute('aria-expanded')" % POOL(pid, "[data-pool-open]")) != "true":
        (press or click)(browser, POOL(pid, "[data-pool-open]"))
    browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % POOL(pid, "[data-pool-open]"), timeout=10)
    quiet(browser)


def open_more(browser, pid, mid, press=None):
    """Open a pool key's "..." menu (Rename, Remove) -- fix round 1's design check."""
    btn = MEMBER(pid, mid, "[data-pool-key-more]")
    browser.wait_for("%s !== null" % btn, timeout=10)
    (press or click)(browser, btn)
    browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % btn, timeout=5)


def key_action(browser, pid, mid, attr, press=None):
    """Rename or Remove one pool key: through its "..." menu, as a person does.
    The page settles first: a re-read landing while the menu is open redraws
    the row, and the redrawn menu is closed."""
    quiet(browser)
    open_more(browser, pid, mid, press)
    (press or click)(browser, MEMBER(pid, mid, "[%s]" % attr))


def in_use_notice(browser, pool_name, model_name, words, press=None):
    """Delete pool on a pool a model uses: a one-button notice, titled
    "<pool> is in use", that names the model (`words` from the sentence), and
    OK closes it."""
    press = press or click
    press(browser, POOL(pid_of(browser, pool_name), "[data-pool-delete]"))
    wait_dialog(browser)
    assert text(browser, "%s.querySelector('.modal-title, h2')" % DLG) == pool_name + " is in use"
    body = text(browser, DLG)
    assert model_name in body and words in body, body
    assert browser.eval("%s.querySelector('[data-dialog-cancel]') === null" % DLG) is True
    assert text(browser, CONFIRM) == "OK"
    assert text(browser, "%s.querySelector('[data-dialog-actions]')" % DLG) == "OK"   # the one button
    assert "cannot be undone" not in body   # nothing is about to happen
    press(browser, CONFIRM)
    wait_no_dialog(browser)


def in_use_words(pool_name, model_name):
    """The server's 409 sentence (server/key_pool_store.py delete_pool), one model."""
    return "%s is used by %s. Move it to another key or pool first, then delete it." % (pool_name, model_name)


def pid_of(browser, pool_name):
    return browser.eval("(function(){var a=document.querySelectorAll('[data-pool-row]');"
                        " for(var i=0;i<a.length;i++){var n=a[i].querySelector('[data-pool-name]');"
                        "  if(n && n.textContent === %s) return a[i].getAttribute('data-pool-row');} return null;})()"
                        % json.dumps(pool_name))


def visible_actions(browser, pid, mid):
    """The data-pool-key-* names of a key's buttons a person can see, in order."""
    return browser.eval(
        "(function(){var li=%s; var out=[]; if(!li) return out;"
        " li.querySelectorAll('button').forEach(function(b){var r=b.getBoundingClientRect();"
        "  if(!r.width||!r.height) return;"
        "  for(var i=0;i<b.attributes.length;i++){var n=b.attributes[i].name;"
        "   if(n.indexOf('data-pool-key-')===0){out.push(n.slice(14)); break;}}});"
        " return out;})()" % MEMBER(pid, mid))


def field_error(browser, name):
    return text(browser, "(function(){var d=%s; var r=d && d.querySelector('[data-dialog-field-row=%s]');"
                         " var e=r && r.querySelector('.hr-set-dialog-field-error'); return e && !e.hidden ? e : null;})()"
                % (DLG, json.dumps(name)))


def dialog_error(browser):
    return text(browser, "(function(){var d=%s; var e=d && d.querySelector('[data-dialog-error]');"
                         " return e && !e.hidden ? e : null;})()" % DLG)


def active_field(browser):
    return browser.eval("(document.activeElement && document.activeElement.getAttribute('data-dialog-field')) || ''")


def type_into(browser, field, value):
    click(browser, FIELD(field))
    browser.eval("(function(){var f=%s; f.select && f.select(); return 1;})()" % FIELD(field))
    if value:
        type_text(browser, value)
    else:
        key(browser, "Backspace", "Backspace", 8)


def tick_terms(browser):
    click(browser, FIELD("terms_accepted"))
    browser.wait_for("%s.checked === true" % FIELD("terms_accepted"), timeout=5)


def start_make(browser):
    click(browser, J("[data-keys-surface] [data-make-pool]"))
    wait_dialog(browser)


def compact(value):
    """JSON as the page's JSON.stringify writes it (no spaces), to compare in the page."""
    return json.dumps(value, separators=(",", ":"))


def page_pool_by_name(browser, name, timeout=15):
    """The id of the pool row named `name`, waiting for the list to draw it ('' if it never does)."""
    js = ("(function(){var a=document.querySelectorAll('[data-pool-row]');"
          "for(var i=0;i<a.length;i++){var n=a[i].querySelector('[data-pool-name]');"
          "if(n&&n.textContent===%s)return a[i].getAttribute('data-pool-row');}return '';})()" % json.dumps(name))
    deadline = time.time() + timeout
    while True:
        found = browser.eval(js)
        if found or time.time() >= deadline:
            return found
        time.sleep(0.1)


def hhmm(browser, epoch):
    """HH:MM in the browser's clock, with " tomorrow" when that is the next
    day (fix round 2, CQ 2) -- so a test run near midnight reads true too."""
    return browser.eval("(function(t){var d=new Date(t*1000);function p(n){return (n<10?'0':'')+n;}"
                        "var s=p(d.getHours())+':'+p(d.getMinutes()); var n=new Date(); n.setDate(n.getDate()+1);"
                        "return s + (d.toDateString()===n.toDateString() ? ' tomorrow' : '');})(%r)" % epoch)


def rest_keys(stack, pid, mids, seconds=3600, kind="rate"):
    """Every key of a pool resting after a limit, as the chat stream records it
    (relay/key_pool_state.json; the server re-reads the file when it changes)."""
    now = time.time()
    path = os.path.join(stack.data, "relay", "key_pool_state.json")
    data = {"version": 1, "pools": {}}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    data["pools"][pid] = {"current": mids[0], "current_failed": True, "keys": {
        m: {"kind": kind, "streak": 1, "not_before": now + seconds + i * 60, "set_at": now,
            "wait_s": seconds + i * 60} for i, m in enumerate(mids)}}
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    return now + seconds


def sent(browser):
    return json.loads(browser.eval("JSON.stringify(window.__poolReq || [])") or "[]")


def answers(browser):
    return json.loads(browser.eval("JSON.stringify((window.__keysRec || {}).bodies || [])") or "[]")


def no_sideways_scroll(browser):
    return browser.eval("(function(){var a=document.querySelectorAll('[data-keys-surface], [data-keys-surface] *');"
                        "for(var i=0;i<a.length;i++){var n=a[i]; if(!n.getClientRects().length) continue;"
                        "if(n.scrollWidth > n.clientWidth + 1 && getComputedStyle(n).overflowX !== 'visible'"
                        " && getComputedStyle(n).overflowX !== 'hidden') return n.className || n.tagName;}"
                        "var r=document.querySelector('[data-keys-surface]').getBoundingClientRect();"
                        "return r.right <= window.innerWidth + 1 ? '' : 'surface wider than the screen';})()")


# =============================================================== fold 2: the words

def _kind_words(path, pattern):
    with open(os.path.join(REPO, path), encoding="utf-8") as handle:
        src = handle.read()
    block = re.search(pattern, src, re.S)
    assert block, "no KIND_WORDS block in %s" % path
    return dict(re.findall(r"(\w+):\s*'([^']*)'", block.group(1)))


def test_the_chat_card_reads_the_pages_word_map():
    """keypool-b2b item 5 (retires fold 2's parity test): the chat card imports
    its words from api-key-pool-words.js and keeps no map of its own, so the
    two can never say different words (the card's drawing is proved in
    tests/test_keypool_chat_ui.js)."""
    with open(os.path.join(REPO, "js/components/key-pool-card.js"), encoding="utf-8") as handle:
        card = handle.read()
    imports = re.search(r"^import \{ kindWords \} from '\./settings/api-key-pool-words\.js';$", card, re.M)
    assert imports, "the card does not import the page's word map"
    assert "KIND_WORDS" not in card, "the card keeps a word map of its own"
    for words in _kind_words("js/components/settings/api-key-pool-words.js",
                             r"var KIND_WORDS = \{(.*?)\};").values():
        assert "'%s'" % words not in card, "the card spells out a kind's words: %s" % words
    page = _kind_words("js/components/settings/api-key-pool-words.js", r"var KIND_WORDS = \{(.*?)\};")
    assert {"no_answer", "unknown"} <= set(page)


# =============================================================== items 1-4 on the page

def test_no_pools_reads_as_today_plus_make_a_key_pool(stack, browser):
    open_keys(browser, stack)
    assert text(browser, J("[data-keys-count]")) == "2 keys"
    assert not exists(browser, J("[data-pool-row]"))
    assert text(browser, J("[data-keys-surface] [data-make-pool]")) == "Make a key pool"
    # no pool in the key list: the pool list is never asked for (the page asks what it asked before)
    assert not [r for r in sent(browser) if r["url"] == "/api/key-pools"], sent(browser)
    # Make reads the notice fresh, at the press, in the server's words
    start_make(browser)
    status, ans = http_json(stack, "GET", "/api/key-pools")
    assert ans["terms"] and ans["terms"] in text(browser, "(function(){var d=%s; return d.querySelector("
                                                          "'[data-dialog-field-row=terms_accepted]');})()" % DLG)
    click(browser, CANCEL)
    wait_no_dialog(browser)


def test_pools_that_cannot_be_read_leave_the_keys_and_say_so(stack, browser):
    name = unique("Unread")
    pid, _ = make_pool(stack, name, [pk()])
    open_keys(browser, stack)
    browser.wait_for("%s !== null" % POOL(pid), timeout=20)
    keys_before = browser.eval("document.querySelectorAll('[data-key-row]').length")
    browser.eval("window.__failPools = true")
    try:
        reload_keys(browser)
        browser.wait_for("!!document.querySelector('[data-pools-error]')", timeout=15)
        assert "Could not load your key pools." in text(browser, J("[data-pools-error]"))
        assert browser.eval("document.querySelectorAll('[data-key-row]').length") == keys_before   # the keys stay
        assert not exists(browser, POOL(pid))
        # Make cannot read the notice: said on the list, no dialog opens
        click(browser, J("[data-keys-surface] [data-make-pool]"))
        wait_text(browser, J("[data-keys-note]"), NOT_REACHED)
        assert not exists(browser, DLG)
        assert browser.eval("document.activeElement === %s" % J("[data-keys-surface] [data-make-pool]")) is True
        quiet(browser)   # the re-read the press's window focus starts lands while reads still fail
        assert exists(browser, J("[data-pools-error]"))
    finally:
        browser.eval("window.__failPools = false")
    click(browser, J("[data-pools-error] [data-keys-retry]"))
    browser.wait_for("%s !== null" % POOL(pid), timeout=15)
    assert not exists(browser, J("[data-pools-error]"))


def test_a_pool_is_one_row_never_a_single_key_with_check_or_replace(stack, browser):
    name = unique("Work Anthropic")
    pid, mids = make_pool(stack, name, [pk(), pk()])
    open_keys(browser, stack)
    browser.wait_for("%s !== null" % POOL(pid), timeout=20)
    assert text(browser, POOL(pid, "[data-pool-name]")) == name
    assert "Anthropic" in text(browser, POOL(pid, "[data-pool-meta]"))
    assert "2 keys" in text(browser, POOL(pid, "[data-pool-meta]"))
    # minor 7: a pool from /api/agents/keys never draws as a key row with Check / Replace
    assert not exists(browser, "document.querySelector('[data-key-row=\"%s\"]')" % pid)
    assert not exists(browser, POOL(pid, "[data-key-check], [data-key-menu]"))
    assert text(browser, J("[data-keys-count]")).startswith("2 keys")


def test_make_use_and_delete_a_pool_the_whole_way(stack, browser):
    """The done-test walk: make (terms ticked), add a second key, reorder,
    check one, remove one, a model picks the pool and its card names it,
    delete refused while used (names the model, nothing deleted), the model
    moves to a single key, the pool is deleted."""
    open_keys(browser, stack)
    name = unique("Walk pool")
    first, second, third = pk(), pk(), pk()
    start_make(browser)
    assert "several keys" in text(browser, "(function(){var d=%s; return d.querySelector("
                                           "'[data-dialog-field-row=terms_accepted]');})()" % DLG)
    assert browser.eval("%s.checked" % FIELD("terms_accepted")) is False   # never ticked for the person
    type_into(browser, "name", name)
    type_into(browser, "api_key", first)
    tick_terms(browser)
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    pid = page_pool_by_name(browser, name)
    assert pid, "the made pool is not on the page"
    assert pools(stack)[pid]["count"] == 1
    assert pools(stack)[pid]["terms_accepted_at"]
    # opened, the key in it
    browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % POOL(pid, "[data-pool-open]"), timeout=10)
    # add a second and a third key
    for raw in (second, third):
        click(browser, POOL(pid, "[data-pool-add-key]"))
        wait_dialog(browser)
        type_into(browser, "api_key", raw)
        click(browser, CONFIRM)
        wait_no_dialog(browser)
    browser.wait_for("document.querySelectorAll('[data-pool-row=\"%s\"] [data-pool-key]').length === 3" % pid,
                     timeout=15)
    order = member_order(browser, pid)
    assert order == [m["id"] for m in pools(stack)[pid]["members"]]
    # reorder: the first key down one
    click(browser, MEMBER(pid, order[0], "[data-pool-key-down]"))
    want = [order[1], order[0], order[2]]
    browser.wait_for("JSON.stringify([].map.call(document.querySelectorAll('[data-pool-row=\"%s\"] [data-pool-key]'),"
                     "function(n){return n.getAttribute('data-pool-key');})) === %s" % (pid, json.dumps(compact(want))),
                     timeout=15)
    assert [m["id"] for m in pools(stack)[pid]["members"]] == want
    # check one: the server's sentence on the row
    click(browser, MEMBER(pid, want[0], "[data-pool-key-check]"))
    wait_text(browser, MEMBER(pid, want[0], "[data-pool-key-result]"), "This key works with Anthropic.")
    # rename one key
    key_action(browser, pid, want[0], "data-pool-key-rename")
    wait_dialog(browser)
    type_into(browser, "name", "Laptop key")
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    wait_text(browser, MEMBER(pid, want[0], "[data-pool-key-name]"), "Laptop key")
    # remove one key
    key_action(browser, pid, want[2], "data-pool-key-remove")
    wait_dialog(browser)
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("document.querySelectorAll('[data-pool-row=\"%s\"] [data-pool-key]').length === 2" % pid,
                     timeout=15)
    assert pools(stack)[pid]["count"] == 2
    # a model picks the pool (Add a model)
    model_name = unique("Pool model")
    add_model_on_pool(browser, "anthropic", pid, model_name)
    aid = next(a["id"] for a in stack.roster()["agents"] if a.get("name") == model_name)
    assert roster_agent(stack, aid).get("api_key_pool") == pid
    assert roster_agent(stack, aid).get("api_key") == ""     # the pool's key never sits on the model
    card = "document.querySelector('[data-roster-card=\"%s\"]')" % aid
    browser.wait_for("%s !== null" % card, timeout=20)
    wait_text(browser, "%s.querySelector('[data-card-pool]')" % card, name)
    assert browser.eval("%s.querySelector('[data-card-chip]').getAttribute('data-state')" % card) == "ready"
    assert "***" not in text(browser, card)   # never the masked key of its current member
    # delete while used: one notice names the model -- no red "Delete pool" to
    # be refused, one button -- and nothing is deleted. Fix round 2 (CQ 1, pin
    # moved on purpose): the SERVER says it is in use -- the list is read
    # again, the DELETE goes, and its 409 sentence is the notice's only words
    reload_keys(browser)
    browser.wait_for("%s !== null" % POOL(pid), timeout=20)
    open_pool(browser, pid)
    sent_before = len(sent(browser))
    in_use_notice(browser, name, model_name, in_use_words(name, model_name))
    asked = [(r["method"], r["url"]) for r in sent(browser)[sent_before:]]
    assert ("GET", "/api/key-pools") in asked and ("DELETE", "/api/key-pools/%s" % pid) in asked, asked
    assert asked.index(("GET", "/api/key-pools")) < asked.index(("DELETE", "/api/key-pools/%s" % pid)), asked
    assert pid in pools(stack)
    browser.wait_for("document.activeElement === (%s)" % POOL(pid, "[data-pool-delete]"), timeout=5)
    # the model moves to a single key (Edit, choose Solo)
    click(browser, "%s.querySelector('[data-card-open]')" % card)
    dlg = "document.querySelector('[data-card-edit-view=\"%s\"]')" % aid
    browser.wait_for("%s.open && %s.querySelector('[data-edit-key-select] option[data-key-kind=pool]') !== null"
                     % (dlg, dlg), timeout=15)
    assert browser.eval("%s.querySelector('[data-edit-key-select]').value" % dlg) == pid
    solo = keys_by_name(stack)["Solo"]["id"]
    choose(browser, "%s.querySelector('[data-edit-key-select]')" % dlg, solo)
    click(browser, "%s.querySelector('[data-edit-save]')" % dlg)
    browser.wait_for("!%s.open" % dlg, timeout=15)
    assert not roster_agent(stack, aid).get("api_key_pool")
    assert roster_agent(stack, aid).get("api_key") == SOLO_KEY
    # now the pool is deleted
    reload_keys(browser)
    browser.wait_for("%s !== null" % POOL(pid), timeout=20)
    open_pool(browser, pid)
    click(browser, POOL(pid, "[data-pool-delete]"))
    wait_dialog(browser)
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("%s === null" % POOL(pid), timeout=15)
    assert pid not in pools(stack)


def keys_by_name(stack):
    status, ans = http_json(stack, "GET", "/api/agents/keys")
    return {k["name"]: k for k in ans["keys"]}


def add_model_on_pool(browser, provider, pid, model_name, expect_project_box=False):
    click(browser, J("[data-add-model]"))
    browser.wait_for("document.querySelector('[data-add-dialog]') && document.querySelector('[data-add-dialog]').open",
                     timeout=10)
    choose(browser, J("[data-add-dialog] [data-add-provider]"), provider)
    browser.wait_for("!!document.querySelector('[data-add-key-select] option[value=\"%s\"]')" % pid, timeout=15)
    opt = J('[data-add-key-select] option[value="%s"]' % pid)
    assert browser.eval("%s.getAttribute('data-key-kind')" % opt) == "pool"
    assert "key pool" in text(browser, opt)
    choose(browser, J("[data-add-key-select]"), pid)
    browser.wait_for("!!document.querySelector('[data-add-model-select] option[value=\"pool-fixture-model\"]')",
                     timeout=20)
    project_shown = browser.eval("(function(){var f=document.querySelector('[data-add-dialog] "
                                 "[data-vertex-project-field]'); return !!f && !!f.getClientRects().length;})()")
    assert project_shown is expect_project_box
    choose(browser, J("[data-add-model-select]"), "pool-fixture-model")
    click(browser, J("[data-add-name]"))
    type_text(browser, model_name)
    click(browser, J("[data-add-save]"))
    browser.wait_for("!document.querySelector('[data-add-dialog]')", timeout=20)


# =============================================================== the edge list: refusals in place

def test_make_refusals_show_in_place_in_the_servers_words(stack, browser):
    open_keys(browser, stack)
    held = pk()
    held_name = unique("Holder")
    make_pool(stack, held_name, [held])
    start_make(browser)
    name = unique("Refusals")
    # no terms ticked: refused, the box focused
    type_into(browser, "name", name)
    type_into(browser, "api_key", pk())
    click(browser, CONFIRM)
    browser.wait_for("%s !== null" % "(function(){var d=%s; var r=d&&d.querySelector('[data-dialog-field-row=terms_accepted]');"
                     " var e=r&&r.querySelector('.hr-set-dialog-field-error'); return e && !e.hidden ? e : null;})()" % DLG,
                     timeout=15)
    assert field_error(browser, "terms_accepted") == NO_TERMS
    assert active_field(browser) == "terms_accepted"
    tick_terms(browser)
    # no name: the server's words on the name, the name focused, the key kept
    type_into(browser, "name", "")
    click(browser, CONFIRM)
    browser.wait_for("(function(){var d=%s; var r=d&&d.querySelector('[data-dialog-field-row=name]');"
                     " var e=r&&r.querySelector('.hr-set-dialog-field-error'); return !!e && !e.hidden;})()" % DLG,
                     timeout=15)
    assert field_error(browser, "name") == NO_NAME
    assert active_field(browser) == "name"
    assert browser.eval("%s.value.length > 20" % FIELD("api_key")) is True   # what was typed is kept
    # a key already in another pool: refused, naming the pool
    type_into(browser, "name", name)
    type_into(browser, "api_key", held)
    click(browser, CONFIRM)
    browser.wait_for("(function(){var d=%s; var r=d&&d.querySelector('[data-dialog-field-row=api_key]');"
                     " var e=r&&r.querySelector('.hr-set-dialog-field-error'); return !!e && !e.hidden;})()" % DLG,
                     timeout=15)
    assert field_error(browser, "api_key") == "This key is already in %s." % held_name
    # a key the provider refuses
    type_into(browser, "api_key", pk("REJECT"))
    click(browser, CONFIRM)
    browser.wait_for("(function(){var d=%s; var r=d&&d.querySelector('[data-dialog-field-row=api_key]');"
                     " var e=r&&r.querySelector('.hr-set-dialog-field-error'); return !!e && !e.hidden"
                     " && e.textContent.indexOf('did not accept') !== -1;})()" % DLG, timeout=15)
    assert field_error(browser, "api_key") == ("Anthropic did not accept this key, so the pool was not made. "
                                               "Check it was copied whole, or make a new key.")
    assert browser.eval("%s.value" % FIELD("name")) == name
    click(browser, CANCEL)
    wait_no_dialog(browser)
    assert not any(p["name"] == name for p in pools(stack).values())


def test_add_key_refusals_name_the_pool_and_both_providers(stack, browser):
    name = unique("Add refusals")
    member = pk()
    pid, _ = make_pool(stack, name, [member])
    other_name = unique("Other pool")
    other = pk()
    make_pool(stack, other_name, [other])
    open_keys(browser, stack)
    open_pool(browser, pid)

    def add(raw):
        click(browser, POOL(pid, "[data-pool-add-key]"))
        wait_dialog(browser)
        type_into(browser, "api_key", raw)
        click(browser, CONFIRM)
        browser.wait_for("(function(){var d=%s; var r=d&&d.querySelector('[data-dialog-field-row=api_key]');"
                         " var e=r&&r.querySelector('.hr-set-dialog-field-error'); return !!e && !e.hidden;})()"
                         % DLG, timeout=15)
        said = field_error(browser, "api_key")
        assert active_field(browser) == "api_key"
        click(browser, CANCEL)
        wait_no_dialog(browser)
        return said
    assert add(member) == "This key is already in %s." % name            # pasted twice into one pool
    assert add(other) == "This key is already in %s." % other_name       # already in another pool
    # the server's sentence names every provider the key's shape fits (an sk- key: OpenAI or DeepSeek)
    assert add(pk(prefix="sk-proj-")) == ("This looks like an OpenAI or DeepSeek key; %s is a pool of Anthropic keys."
                                          % name)
    assert pools(stack)[pid]["count"] == 1


def test_a_vertex_key_needs_its_project_on_make_and_on_add(stack, browser):
    open_keys(browser, stack)
    start_make(browser)
    # an Anthropic-shaped key: no project box; a key Google could own: the box shows
    type_into(browser, "api_key", pk())
    assert browser.eval("(function(){var r=%s.querySelector('[data-dialog-field-row=vertex_project]');"
                        " return !!r && !r.getClientRects().length;})()" % DLG) is True
    name = unique("Cloud pool")
    type_into(browser, "name", name)
    type_into(browser, "api_key", vk())
    tick_terms(browser)
    click(browser, CONFIRM)
    browser.wait_for("(function(){var d=%s; var r=d&&d.querySelector('[data-dialog-field-row=vertex_project]');"
                     " var e=r&&r.querySelector('.hr-set-dialog-field-error'); return !!e && !e.hidden;})()" % DLG,
                     timeout=15)
    assert field_error(browser, "vertex_project") == VERTEX_NO_PROJECT
    assert active_field(browser) == "vertex_project"
    type_text(browser, "fixture-cloud-1")
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    pid = page_pool_by_name(browser, name)
    saved = pools(stack)[pid]
    assert saved["provider"] == "vertex"
    assert saved["members"][0]["vertex_project"] == "fixture-cloud-1"
    # add: the pool is Vertex, so the project box is there from the start
    open_pool(browser, pid)
    click(browser, POOL(pid, "[data-pool-add-key]"))
    wait_dialog(browser)
    assert exists(browser, FIELD("vertex_project"))
    type_into(browser, "api_key", vk())
    click(browser, CONFIRM)
    browser.wait_for("(function(){var d=%s; var r=d&&d.querySelector('[data-dialog-field-row=vertex_project]');"
                     " var e=r&&r.querySelector('.hr-set-dialog-field-error'); return !!e && !e.hidden;})()" % DLG,
                     timeout=15)
    assert field_error(browser, "vertex_project") == VERTEX_NO_PROJECT
    type_into(browser, "vertex_project", "fixture-cloud-2")
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    assert [m["vertex_project"] for m in pools(stack)[pid]["members"]] == ["fixture-cloud-1", "fixture-cloud-2"]


def test_the_same_key_saved_alone_makes_the_pool_with_the_one_balance_note(stack, browser):
    open_keys(browser, stack)
    start_make(browser)
    name = unique("Shared balance")
    type_into(browser, "name", name)
    type_into(browser, "api_key", SOLO_KEY)
    tick_terms(browser)
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    pid = page_pool_by_name(browser, name)
    wait_text(browser, POOL(pid, "[data-pool-note]"), "This key is also saved on its own as Solo. Both draw on one "
                                                      "balance, so a limit on one is a limit on the other.")
    # a key at its limit is still added, with the server's note beside the pool
    click(browser, POOL(pid, "[data-pool-add-key]"))
    wait_dialog(browser)
    type_into(browser, "api_key", pk("LIMIT"))
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    wait_text(browser, POOL(pid, "[data-pool-note]"),
              "Anthropic says this key is at its limit right now. It is used once the limit lifts.")
    assert pools(stack)[pid]["count"] == 2


def test_every_key_resting_says_when_the_first_is_back_and_the_model_list_says_so(stack, browser):
    name = unique("Resting")
    pid, mids = make_pool(stack, name, [pk(), pk()])
    back = rest_keys(stack, pid, mids)
    open_keys(browser, stack)
    open_pool(browser, pid)
    first = hhmm(browser, back)
    chip = text(browser, MEMBER(pid, mids[0], "[data-pool-key-state]"))
    assert chip == "Rate-limited, waiting until %s" % first, chip
    assert browser.eval("%s.getAttribute('data-kind')" % MEMBER(pid, mids[0], "[data-pool-key-state]")) == "rate"
    assert text(browser, POOL(pid, "[data-pool-first-back]")) == "Every key is resting. The first is back at %s." % first
    assert exists(browser, MEMBER(pid, mids[0], "[data-pool-key-current]"))
    # Add a model on the pool: the list says why, not an empty list
    click(browser, J("[data-add-model]"))
    browser.wait_for("document.querySelector('[data-add-dialog]') && document.querySelector('[data-add-dialog]').open",
                     timeout=10)
    choose(browser, J("[data-add-dialog] [data-add-provider]"), "anthropic")
    browser.wait_for("!!document.querySelector('[data-add-key-select] option[value=\"%s\"]')" % pid, timeout=15)
    choose(browser, J("[data-add-key-select]"), pid)
    wait_text(browser, J("[data-add-dialog] [data-model-list-note]"), RESTING_MODELS % name)
    click(browser, J("[data-add-dialog] [data-add-cancel]"))
    browser.wait_for("!document.querySelector('[data-add-dialog]')", timeout=10)
    os.remove(os.path.join(stack.data, "relay", "key_pool_state.json"))


def test_removing_the_last_key_leaves_an_empty_pool_with_add_a_key(stack, browser):
    name = unique("Last key")
    pid, mids = make_pool(stack, name, [pk()])
    open_keys(browser, stack)
    open_pool(browser, pid)
    key_action(browser, pid, mids[0], "data-pool-key-remove")
    wait_dialog(browser)
    assert "no keys left" in text(browser, "%s.querySelector('[data-dialog-consequence]')" % DLG)
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    wait_text(browser, POOL(pid, "[data-pool-empty]"), "No keys yet")
    assert "0 keys" in text(browser, POOL(pid, "[data-pool-meta]"))
    click(browser, POOL(pid, "[data-pool-empty] [data-pool-add-key]"))
    wait_dialog(browser)
    type_into(browser, "api_key", pk())
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("%s === null" % POOL(pid, "[data-pool-empty]"), timeout=15)
    assert pools(stack)[pid]["count"] == 1


# =============================================================== two devices, races, freshness

def test_a_pool_deleted_on_another_device_then_renamed_here(stack, browser):
    name = unique("Gone pool")
    pid, _ = make_pool(stack, name, [pk()])
    open_keys(browser, stack)
    open_pool(browser, pid)
    assert http_json(stack, "DELETE", "/api/key-pools/%s" % pid)[0] == 200
    click(browser, POOL(pid, "[data-pool-rename]"))
    wait_dialog(browser)
    type_into(browser, "name", "Renamed here")
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    wait_text(browser, J("[data-keys-note]"), POOL_GONE)
    browser.wait_for("%s === null" % POOL(pid), timeout=15)


def test_a_key_removed_elsewhere_then_checked_here(stack, browser):
    name = unique("Key gone")
    pid, mids = make_pool(stack, name, [pk(), pk()])
    open_keys(browser, stack)
    open_pool(browser, pid)
    assert http_json(stack, "DELETE", "/api/key-pools/%s/keys/%s" % (pid, mids[1]))[0] == 200
    click(browser, MEMBER(pid, mids[1], "[data-pool-key-check]"))
    wait_text(browser, J("[data-keys-note]"), "That key is no longer in %s. Refresh the page to see its keys." % name)
    browser.wait_for("%s === null" % MEMBER(pid, mids[1]), timeout=15)
    assert member_order(browser, pid) == [mids[0]]


def test_a_reorder_racing_a_write_the_newer_version_wins(stack, browser):
    name = unique("Race")
    pid, mids = make_pool(stack, name, [pk(), pk()])
    open_keys(browser, stack)
    open_pool(browser, pid)
    shown = int(browser.eval("%s.getAttribute('data-pool-version')" % POOL(pid)))
    # another device renames the pool; this page has not seen it
    status, ans = http_json(stack, "POST", "/api/key-pools/rename", {"pool_id": pid, "name": name + " b"})
    assert status == 200 and ans["version"] > shown
    click(browser, MEMBER(pid, mids[0], "[data-pool-key-down]"))
    browser.wait_for("%s === %s" % (json.dumps(compact([mids[1], mids[0]])),
                     "JSON.stringify([].map.call(document.querySelectorAll('[data-pool-row=\"%s\"] [data-pool-key]'),"
                     "function(n){return n.getAttribute('data-pool-key');}))" % pid), timeout=15)
    server = pools(stack)[pid]
    wait_text(browser, POOL(pid, "[data-pool-name]"), name + " b")
    assert int(browser.eval("%s.getAttribute('data-pool-version')" % POOL(pid))) == server["version"]
    assert [m["id"] for m in server["members"]] == [mids[1], mids[0]]


def test_a_stale_check_answer_never_overwrites_a_newer_version(stack, browser):
    name = unique("Stale check")
    pid, mids = make_pool(stack, name, [pk(), pk()])
    open_keys(browser, stack)
    open_pool(browser, pid)
    click(browser, MEMBER(pid, mids[0], "[data-pool-key-check]"))
    wait_text(browser, MEMBER(pid, mids[0], "[data-pool-key-result]"), "This key works with Anthropic.")
    click(browser, POOL(pid, "[data-pool-rename]"))
    wait_dialog(browser)
    type_into(browser, "name", name + " new")
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    wait_text(browser, POOL(pid, "[data-pool-name]"), name + " new")
    newer = int(browser.eval("%s.getAttribute('data-pool-version')" % POOL(pid)))
    # Check now again within the minute: the server answers its cached, OLDER version
    browser.eval("window.__keysRec.bodies.length = 0")
    click(browser, MEMBER(pid, mids[0], "[data-pool-key-check]"))
    browser.wait_for("window.__keysRec.bodies.some(function(b){return b.url.indexOf('/api/key-pools/check') !== -1;})",
                     timeout=15)
    ans = json.loads(next(b["body"] for b in answers(browser) if "/api/key-pools/check" in b["url"]))
    assert ans["cached"] is True and ans["version"] < newer
    time.sleep(0.3)   # the answer's own paint (a microtask after the body was read) -- nothing to wait on
    assert int(browser.eval("%s.getAttribute('data-pool-version')" % POOL(pid))) == newer
    assert text(browser, POOL(pid, "[data-pool-name]")) == name + " new"


def test_another_device_adds_a_key_the_page_shows_it_when_seen_again(stack, browser):
    name = unique("Two devices")
    pid, mids = make_pool(stack, name, [pk()])
    open_keys(browser, stack)
    open_pool(browser, pid)
    status, ans = http_json(stack, "POST", "/api/key-pools/add-key", {"pool_id": pid, "api_key": pk()})
    assert status == 200
    reload_keys(browser)
    browser.wait_for("document.querySelectorAll('[data-pool-row=\"%s\"] [data-pool-key]').length === 2" % pid,
                     timeout=15)
    assert member_order(browser, pid) == [m["id"] for m in pools(stack)[pid]["members"]]
    # still open after the re-read: the person's place is kept
    assert browser.eval("%s.getAttribute('aria-expanded')" % POOL(pid, "[data-pool-open]")) == "true"


def test_a_network_failure_on_make_keeps_what_was_typed(stack, browser):
    open_keys(browser, stack)
    start_make(browser)
    name = unique("Offline")
    type_into(browser, "name", name)
    type_into(browser, "api_key", pk())
    tick_terms(browser)
    browser.send("Network.enable")
    browser.send("Network.emulateNetworkConditions", {"offline": True, "latency": 0,
                                                      "downloadThroughput": -1, "uploadThroughput": -1})
    try:
        click(browser, CONFIRM)
        browser.wait_for("(function(){var d=%s; var e=d&&d.querySelector('[data-dialog-error]');"
                         " return !!e && !e.hidden;})()" % DLG, timeout=15)
        assert dialog_error(browser) == NOT_REACHED
        assert browser.eval("%s.value" % FIELD("name")) == name
        assert browser.eval("%s.value.length > 20" % FIELD("api_key")) is True
        assert browser.eval("%s.checked" % FIELD("terms_accepted")) is True
    finally:
        browser.send("Network.emulateNetworkConditions", {"offline": False, "latency": 0,
                                                          "downloadThroughput": -1, "uploadThroughput": -1})
    click(browser, CONFIRM)   # Retry, online again: made
    wait_no_dialog(browser)
    assert page_pool_by_name(browser, name)


def test_a_name_with_html_is_text_and_a_long_name_wraps_on_the_phone(stack, browser):
    html_name = "<b>bold</b> & <img src=x onerror=alert(1)> pool " + uuid.uuid4().hex[:4]
    long_name = "A very long pool name that goes on and on " + "and on " * 5 + uuid.uuid4().hex[:4]
    pid, mids = make_pool(stack, html_name, [pk()])
    pid2, mids2 = make_pool(stack, long_name[:60], [pk()])   # modelname-b: the longest a name is
    status, _ = http_json(stack, "POST", "/api/key-pools/rename",
                          {"pool_id": pid2, "member_id": mids2[0], "name": ("key " + "named at length " * 4)[:60]})
    assert status == 200
    open_phone(browser, stack, "model-providers")
    wait_keys(browser)
    browser.wait_for("%s !== null" % POOL(pid), timeout=20)
    assert text(browser, POOL(pid, "[data-pool-name]")) == html_name
    assert not exists(browser, POOL(pid, "[data-pool-name] b, [data-pool-name] img"))
    open_pool(browser, pid2, press=tap)
    assert no_sideways_scroll(browser) == ""


def test_keyboard_only_make_add_reorder_remove_delete(stack, browser):
    open_keys(browser, stack)
    name = unique("Keys only")

    def tab_to(selector_js, limit=400, back=False):
        """Tab (Shift+Tab with back) until the control has focus."""
        for _ in range(limit):
            if browser.eval("document.activeElement === (%s)" % selector_js):
                return
            ev = {"key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9, "modifiers": 8 if back else 0}
            browser.send("Input.dispatchKeyEvent", dict(ev, type="keyDown"))
            browser.send("Input.dispatchKeyEvent", dict(ev, type="keyUp"))
        raise AssertionError("Tab never reached %s" % selector_js)
    browser.eval("document.activeElement && document.activeElement.blur && document.activeElement.blur()")
    tab_to(J("[data-keys-surface] [data-make-pool]"))
    enter(browser)
    wait_dialog(browser)
    type_text(browser, name)                       # the first field has focus
    tab_to(FIELD("api_key"))
    type_text(browser, pk())
    tab_to(FIELD("terms_accepted"))
    key(browser, " ", "Space", 32, text=" ")
    browser.wait_for("%s.checked === true" % FIELD("terms_accepted"), timeout=5)
    enter(browser)
    wait_no_dialog(browser)
    pid = page_pool_by_name(browser, name)
    tab_to(POOL(pid, "[data-pool-add-key]"))
    enter(browser)
    wait_dialog(browser)
    type_text(browser, pk())
    enter(browser)
    wait_no_dialog(browser)
    browser.wait_for("document.querySelectorAll('[data-pool-row=\"%s\"] [data-pool-key]').length === 2" % pid,
                     timeout=15)
    order = member_order(browser, pid)
    tab_to(MEMBER(pid, order[1], "[data-pool-key-up]"), back=True)   # the keys sit above "Add a key"
    enter(browser)
    browser.wait_for("JSON.stringify([].map.call(document.querySelectorAll('[data-pool-row=\"%s\"] [data-pool-key]'),"
                     "function(n){return n.getAttribute('data-pool-key');})) === %s"
                     % (pid, json.dumps(compact([order[1], order[0]]))), timeout=15)
    # focus stays with the key that moved
    assert browser.eval("!!document.activeElement.closest('[data-pool-key=\"%s\"]')" % order[1]) is True
    # Remove sits in the key's "..." menu: Enter opens it on Rename, Down moves to Remove
    tab_to(MEMBER(pid, order[0], "[data-pool-key-more]"))
    enter(browser)
    browser.wait_for("document.activeElement === (%s)" % MEMBER(pid, order[0], "[data-pool-key-rename]"), timeout=5)
    key(browser, "ArrowDown", "ArrowDown", 40)
    browser.wait_for("document.activeElement === (%s)" % MEMBER(pid, order[0], "[data-pool-key-remove]"), timeout=5)
    enter(browser)
    wait_dialog(browser)
    tab_to(CONFIRM)
    enter(browser)
    wait_no_dialog(browser)
    browser.wait_for("document.querySelectorAll('[data-pool-row=\"%s\"] [data-pool-key]').length === 1" % pid,
                     timeout=15)
    browser.eval("document.activeElement && document.activeElement.blur && document.activeElement.blur()")
    tab_to(POOL(pid, "[data-pool-delete]"))
    enter(browser)
    wait_dialog(browser)
    tab_to(CONFIRM)
    enter(browser)
    wait_no_dialog(browser)
    browser.wait_for("%s === null" % POOL(pid), timeout=15)
    assert pid not in pools(stack)


def test_drag_reorders_the_keys(stack, browser):
    name = unique("Drag")
    pid, mids = make_pool(stack, name, [pk(), pk(), pk()])
    open_keys(browser, stack)
    open_pool(browser, pid)

    def centre(node_js, scroll=True):
        if scroll:
            browser.eval("%s.scrollIntoView({block: 'center'})" % node_js)
        return json.loads(browser.eval("(function(){var r=(%s).getBoundingClientRect();"
                                       "return JSON.stringify({x:r.left+r.width/2, y:r.top+r.height/2, h:r.height});})()"
                                       % node_js))
    # the list centred once, then both read where they are (a second scroll would move the first)
    browser.eval("%s.scrollIntoView({block: 'center'})" % MEMBER(pid, mids[1]))
    grip = centre(MEMBER(pid, mids[0], "[data-pool-key-grip]"), scroll=False)
    last = centre(MEMBER(pid, mids[2]), scroll=False)
    send = browser.send
    send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": grip["x"], "y": grip["y"]})
    send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": grip["x"], "y": grip["y"], "button": "left",
                                      "clickCount": 1})
    steps = 8
    for i in range(1, steps + 1):
        y = grip["y"] + (last["y"] + last["h"] / 2 - grip["y"]) * i / steps
        send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": grip["x"], "y": y, "button": "left",
                                          "buttons": 1})
    send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": grip["x"],
                                      "y": last["y"] + last["h"] / 2, "button": "left", "clickCount": 1})
    want = [mids[1], mids[2], mids[0]]
    browser.wait_for("JSON.stringify([].map.call(document.querySelectorAll('[data-pool-row=\"%s\"] [data-pool-key]'),"
                     "function(n){return n.getAttribute('data-pool-key');})) === %s"
                     % (pid, json.dumps(compact(want))), timeout=15)
    deadline = time.time() + 10
    while time.time() < deadline and [m["id"] for m in pools(stack)[pid]["members"]] != want:
        time.sleep(0.2)
    assert [m["id"] for m in pools(stack)[pid]["members"]] == want


# =============================================================== fix round 1: the design check

def test_a_key_without_a_name_shows_its_preview_once(stack, browser):
    """A key saved with no name is called by its preview: the row says it once,
    not as a name and again underneath. A named key keeps both lines, and a
    Vertex key keeps its project."""
    name = unique("Preview once")
    pid, mids = make_pool(stack, name, [pk(), pk()])
    status, _ = http_json(stack, "POST", "/api/key-pools/rename",
                          {"pool_id": pid, "member_id": mids[0], "name": "Laptop key"})
    assert status == 200
    vpid, vmids = make_pool(stack, unique("Vertex preview"), [vk()], project="fixture-cloud-7")
    open_keys(browser, stack)
    open_pool(browser, pid)
    members = {m["id"]: m for m in pools(stack)[pid]["members"]}
    plain = members[mids[1]]["preview"]
    assert text(browser, MEMBER(pid, mids[1], "[data-pool-key-name]")) == plain
    assert text(browser, MEMBER(pid, mids[1])).count(plain) == 1
    assert not exists(browser, MEMBER(pid, mids[1], "[data-pool-key-preview]"))
    # the named key: its name, then its preview
    assert text(browser, MEMBER(pid, mids[0], "[data-pool-key-name]")) == "Laptop key"
    assert text(browser, MEMBER(pid, mids[0], "[data-pool-key-preview]")) == members[mids[0]]["preview"]
    # an unnamed Vertex key: the preview once, the project under it
    open_pool(browser, vpid)
    vprev = pools(stack)[vpid]["members"][0]["preview"]
    assert text(browser, MEMBER(vpid, vmids[0])).count(vprev) == 1
    assert text(browser, MEMBER(vpid, vmids[0], "[data-pool-key-preview]")) == "fixture-cloud-7"


def test_a_pool_keys_rename_and_remove_sit_in_its_more_menu(stack, browser):
    """Each pool key shows Move up, Move down, Check now and "..." -- the same
    "..." the single keys above it carry -- and Rename / Remove live in it. The
    menu-button pattern: opening focuses Rename, Down / Up move and wrap, Esc
    closes it (not Settings) and focus goes back to "...", a click outside
    closes it, and a dialog cancelled from it returns focus to "..."."""
    name = unique("More menu")
    pid, mids = make_pool(stack, name, [pk(), pk()])
    open_keys(browser, stack)
    open_pool(browser, pid)
    for mid in mids:
        assert visible_actions(browser, pid, mid) == ["up", "down", "check", "more"]
    more = MEMBER(pid, mids[0], "[data-pool-key-more]")
    key_name = text(browser, MEMBER(pid, mids[0], "[data-pool-key-name]"))
    assert browser.eval("%s.getAttribute('aria-haspopup')" % more) == "menu"
    assert browser.eval("%s.getAttribute('aria-expanded')" % more) == "false"
    assert browser.eval("%s.getAttribute('aria-label')" % more) == "More actions for " + key_name
    open_more(browser, pid, mids[0])
    assert visible_actions(browser, pid, mids[0]) == ["up", "down", "check", "more", "rename", "remove"]
    rename = MEMBER(pid, mids[0], "[data-pool-key-rename]")
    remove = MEMBER(pid, mids[0], "[data-pool-key-remove]")
    browser.wait_for("document.activeElement === (%s)" % rename, timeout=5)
    key(browser, "ArrowDown", "ArrowDown", 40)
    browser.wait_for("document.activeElement === (%s)" % remove, timeout=5)
    key(browser, "ArrowDown", "ArrowDown", 40)   # wraps
    browser.wait_for("document.activeElement === (%s)" % rename, timeout=5)
    key(browser, "ArrowUp", "ArrowUp", 38)       # wraps back
    browser.wait_for("document.activeElement === (%s)" % remove, timeout=5)
    esc(browser)
    browser.wait_for("%s.getAttribute('aria-expanded') === 'false'" % more, timeout=5)
    browser.wait_for("document.activeElement === (%s)" % more, timeout=5)
    assert exists(browser, POOL(pid)), "Esc on the menu closed Settings"
    assert visible_actions(browser, pid, mids[0]) == ["up", "down", "check", "more"]
    # a click outside closes it
    open_more(browser, pid, mids[0])
    click(browser, MEMBER(pid, mids[1], "[data-pool-key-name]"))
    browser.wait_for("%s.getAttribute('aria-expanded') === 'false'" % more, timeout=5)
    assert browser.eval("%s.getAttribute('aria-expanded')" % POOL(pid, "[data-pool-open]")) == "true"
    # opening one key's menu closes another's
    # (the lower key's first: an open menu drops over the key under it)
    open_more(browser, pid, mids[1])
    open_more(browser, pid, mids[0])
    browser.wait_for("%s.getAttribute('aria-expanded') === 'false'" % MEMBER(pid, mids[1], "[data-pool-key-more]"),
                     timeout=5)
    esc(browser)
    # Rename from the menu, cancelled: nothing changes, focus is back on "..."
    key_action(browser, pid, mids[0], "data-pool-key-rename")
    wait_dialog(browser)
    click(browser, CANCEL)
    wait_no_dialog(browser)
    browser.wait_for("document.activeElement === (%s)" % more, timeout=5)
    # Rename from the menu, saved: the row redraws and focus is on "..." again
    key_action(browser, pid, mids[0], "data-pool-key-rename")
    wait_dialog(browser)
    type_into(browser, "name", "Desk key")
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    wait_text(browser, MEMBER(pid, mids[0], "[data-pool-key-name]"), "Desk key")
    browser.wait_for("document.activeElement === (%s)" % MEMBER(pid, mids[0], "[data-pool-key-more]"), timeout=5)


def test_a_model_put_on_the_pool_elsewhere_then_delete_here_says_the_servers_words(stack, browser):
    """The page thinks no model uses the pool, but another device has just
    put one on it: Delete is asked, the server refuses (409), and the same
    one-button notice carries the server's sentence. Nothing is deleted, the
    list re-reads, and the next Delete names the model at once."""
    name = unique("Taken elsewhere")
    pid, _ = make_pool(stack, name, [pk()])
    open_keys(browser, stack)
    open_pool(browser, pid)
    model_name = unique("Elsewhere model")
    aid = "elsewhere-" + uuid.uuid4().hex[:8]
    status, ans = http_json(stack, "POST", "/api/agents/manage", {"action": "add", "agent": {
        "id": aid, "name": model_name, "provider": "anthropic",
        "model": "claude-sonnet-5", "api_key_pool": pid, "enabled": True, "parameters": {}}})
    assert status == 200, ans
    click(browser, POOL(pid, "[data-pool-delete]"))
    wait_dialog(browser)
    assert "No model uses this pool" in text(browser, DLG)
    click(browser, CONFIRM)
    browser.wait_for("(function(){var d=%s; var t=d&&d.querySelector('.modal-title');"
                     " return !!t && t.textContent === %s;})()" % (DLG, json.dumps(name + " is in use")), timeout=15)
    body = text(browser, DLG)
    assert ("%s is used by %s. Move it to another key or pool first, then delete it." % (name, model_name)) in body, body
    assert browser.eval("%s.querySelector('[data-dialog-cancel]') === null" % DLG) is True
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    assert pid in pools(stack)
    # the list re-read: the row knows the model now, so Delete names it at once
    quiet(browser)
    in_use_notice(browser, name, model_name, in_use_words(name, model_name))
    assert pid in pools(stack)
    # the model this test made goes again: the module's roster stays as the later tests expect
    # (a longer roster folds its later cards behind "Show all")
    status, ans = http_json(stack, "POST", "/api/agents/manage", {"action": "delete", "agent_id": aid})
    assert status == 200, ans


def test_the_phone_puts_a_keys_buttons_on_one_line(stack, browser):
    """At 390 a pool key's Move up, Move down, Check now and "..." sit on one
    line, each 44 px; the arrows keep their spoken names; the "..." items are
    44 px rows inside the screen; Remove from it works by tapping."""
    name = unique("Phone line")
    pid, mids = make_pool(stack, name, [pk(), pk(), pk()])
    open_phone(browser, stack, "model-providers")
    wait_keys(browser)
    open_pool(browser, pid, press=tap)
    for mid in mids:
        tops = browser.eval(
            "(function(){var li=%s; var out=[];"
            " li.querySelectorAll('[data-pool-key-up],[data-pool-key-down],[data-pool-key-check],"
            "[data-pool-key-more]').forEach(function(b){var r=b.getBoundingClientRect();"
            "  out.push([Math.round(r.top), Math.round(r.height), Math.round(r.width)]);});"
            " return out;})()" % MEMBER(pid, mid))
        assert len(tops) == 4, tops
        assert max(t[0] for t in tops) - min(t[0] for t in tops) <= 2, ("not one line", tops)
        assert all(t[1] >= 44 and t[2] >= 44 for t in tops), tops
    first = text(browser, MEMBER(pid, mids[0], "[data-pool-key-name]"))
    assert browser.eval("%s.getAttribute('aria-label')" % MEMBER(pid, mids[0], "[data-pool-key-down]")) == \
        "Move %s down" % first
    open_more(browser, pid, mids[1], press=tap)
    items = browser.eval(
        "(function(){var out=[]; %s.parentNode.querySelectorAll('[role=menuitem]').forEach(function(b){"
        " var r=b.getBoundingClientRect(); out.push([r.height, r.left >= -1 && r.right <= innerWidth + 1]);});"
        " return out;})()" % MEMBER(pid, mids[1], "[data-pool-key-more]"))
    assert len(items) == 2 and all(h >= 44 and inside for h, inside in items), items
    assert no_sideways_scroll(browser) == ""
    tap(browser, MEMBER(pid, mids[1], "[data-pool-key-remove]"))
    wait_dialog(browser)
    tap(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("document.querySelectorAll('[data-pool-row=\"%s\"] [data-pool-key]').length === 2" % pid,
                     timeout=15)
    assert pools(stack)[pid]["count"] == 2


def test_the_phone_shows_pools_with_44px_controls_and_dialogs_that_fit(stack, browser):
    name = unique("Phone pool")
    pid, mids = make_pool(stack, name, [pk(), pk()])
    open_phone(browser, stack, "model-providers")
    wait_keys(browser)
    browser.wait_for("%s !== null" % POOL(pid), timeout=20)
    tap(browser, POOL(pid, "[data-pool-open]"))
    browser.wait_for("%s.getAttribute('aria-expanded') === 'true'" % POOL(pid, "[data-pool-open]"), timeout=10)
    small = browser.eval("(function(){var out=[];var a=document.querySelectorAll('[data-keys-surface] [data-make-pool],"
                         " [data-pool-row] button');"
                         "for(var i=0;i<a.length;i++){var r=a[i].getBoundingClientRect(); if(!r.width) continue;"
                         " if(r.height < 44 || r.width < 44) out.push(a[i].outerHTML.slice(0,80)+' '+r.width+'x'+r.height);}"
                         "return out.join(' | ');})()")
    assert small == "", small
    assert no_sideways_scroll(browser) == ""
    tap(browser, POOL(pid, "[data-pool-add-key]"))
    wait_dialog(browser)
    fit = browser.eval("(function(){var d=%s.getBoundingClientRect(); return d.left >= -1 && d.right <= innerWidth + 1"
                       " && d.top >= -1 && d.bottom <= innerHeight + 1;})()" % DLG)
    assert fit is True
    tap(browser, CANCEL)
    wait_no_dialog(browser)
    tap(browser, J("[data-keys-surface] [data-make-pool]"))
    wait_dialog(browser)
    row = browser.eval("(function(){var r=%s.querySelector('[data-dialog-field-row=terms_accepted] label');"
                       " return r.getBoundingClientRect().height;})()" % DLG)
    assert row >= 44, row
    # the 44 px label is the box's own label (a tap on it ticks the box, by HTML's
    # label rule); tap()'s one-click guard stops the second click a label sends
    # on to its box, so the tap here goes to the box itself
    assert browser.eval("(function(){var r=%s.querySelector('[data-dialog-field-row=terms_accepted]');"
                        " return r.querySelector('label').htmlFor === r.querySelector('input').id;})()" % DLG) is True
    tap(browser, FIELD("terms_accepted"))
    browser.wait_for("%s.checked === true" % FIELD("terms_accepted"), timeout=5)
    tap(browser, CANCEL)
    wait_no_dialog(browser)


# =============================================================== item 5: a model picks a pool

def test_a_vertex_model_on_a_vertex_pool_has_no_project_step(stack, browser):
    name = unique("Vertex pool")
    pid, _ = make_pool(stack, name, [vk()], project="fixture-cloud-9")
    open_keys(browser, stack)
    model_name = unique("Vertex on pool")
    add_model_on_pool(browser, "vertex", pid, model_name, expect_project_box=False)
    rec = next(a for a in stack.roster()["agents"] if a.get("name") == model_name)
    assert rec.get("api_key_pool") == pid
    assert not rec.get("vertex_project")
    card = "document.querySelector('[data-roster-card=\"%s\"]')" % rec["id"]
    browser.wait_for("%s !== null" % card, timeout=20)
    wait_text(browser, "%s.querySelector('[data-card-pool]')" % card, name)


def test_a_vertex_single_key_model_edited_onto_a_pool_sends_no_project(stack, browser):
    name = unique("Vertex move")
    pid, _ = make_pool(stack, name, [vk()], project="fixture-cloud-8")
    open_keys(browser, stack)
    dlg = "document.querySelector('[data-card-edit-view=\"vertex-solo\"]')"
    browser.wait_for("!!document.querySelector('[data-roster-card=\"vertex-solo\"] [data-card-open]')", timeout=20)
    click(browser, "document.querySelector('[data-roster-card=\"vertex-solo\"] [data-card-open]')")
    browser.wait_for("%s.open && !!%s.querySelector('[data-edit-key-select] option[value=\"%s\"]')" % (dlg, dlg, pid),
                     timeout=15)
    assert browser.eval("!!%s.querySelector('[data-vertex-project-field]').getClientRects().length" % dlg) is True
    browser.eval("window.__poolReq.length = 0")
    choose(browser, "%s.querySelector('[data-edit-key-select]')" % dlg, pid)
    assert browser.eval("%s.querySelector('[data-vertex-project-field]').getClientRects().length" % dlg) == 0
    click(browser, "%s.querySelector('[data-edit-save]')" % dlg)
    browser.wait_for("!%s.open" % dlg, timeout=15)
    shares = [json.loads(r["body"]) for r in sent(browser) if "/api/agents/share-key" in r["url"]]
    assert shares == [{"to_agent_id": "vertex-solo", "key_id": pid}], shares
    assert not any("/api/agents/probe-key" in r["url"] for r in sent(browser))
    assert roster_agent(stack, "vertex-solo").get("api_key_pool") == pid
    # back to its own key, so later cases start from the single key (the key
    # list drops a saved key no model uses, so the key itself is sent again)
    status, ans = http_json(stack, "POST", "/api/agents/manage", {
        "action": "update", "agent_id": "vertex-solo",
        "agent": {"api_key": VERTEX_SOLO_KEY, "api_key_pool": "", "vertex_project": "fixture-project-1"}})
    assert status == 200, ans
    assert not roster_agent(stack, "vertex-solo").get("api_key_pool")


def test_a_copied_pool_model_keeps_its_pool(stack, browser):
    name = unique("Copy pool")
    pid, _ = make_pool(stack, name, [pk()])
    aid = "pool-copy-src-" + uuid.uuid4().hex[:4]
    status, ans = http_json(stack, "POST", "/api/agents/manage", {"action": "add", "agent": {
        "id": aid, "name": unique("Copy source"), "provider": "anthropic", "model": "claude-sonnet-5",
        "api_key_pool": pid, "enabled": True, "parameters": {}}})
    assert status == 200, ans
    open_keys(browser, stack)
    card = "document.querySelector('[data-roster-card=\"%s\"]')" % aid
    browser.wait_for("%s !== null" % card, timeout=20)
    before = {a["id"] for a in stack.roster()["agents"]}
    click(browser, "%s.querySelector('[data-card-menu]')" % card)
    browser.wait_for("!!%s.querySelector('[data-card-duplicate]')" % card, timeout=5)
    click(browser, "%s.querySelector('[data-card-duplicate]')" % card)
    deadline = time.time() + 15
    while time.time() < deadline and len({a["id"] for a in stack.roster()["agents"]} - before) == 0:
        time.sleep(0.2)
    new = [a for a in stack.roster()["agents"] if a["id"] not in before]
    assert len(new) == 1 and new[0].get("api_key_pool") == pid and new[0].get("api_key") == ""


def test_a_pool_model_whose_pool_is_gone_offers_choosing_a_key(stack, browser):
    name = unique("Vanishing")
    pid, _ = make_pool(stack, name, [pk()])
    aid = "pool-gone-" + uuid.uuid4().hex[:4]
    assert http_json(stack, "POST", "/api/agents/manage", {"action": "add", "agent": {
        "id": aid, "name": unique("Orphan"), "provider": "anthropic", "model": "claude-sonnet-5",
        "api_key_pool": pid, "enabled": True, "parameters": {}}})[0] == 200
    # another device's copy of HyperRelay removed the pool record itself
    path = os.path.join(stack.data, "relay", "roster.json")
    with open(path, encoding="utf-8") as handle:
        roster = json.load(handle)
    roster["api_key_pools"] = [p for p in roster.get("api_key_pools", []) if p.get("id") != pid]
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(roster, handle)
    open_keys(browser, stack)
    card = "document.querySelector('[data-roster-card=\"%s\"]')" % aid
    browser.wait_for("%s !== null" % card, timeout=20)
    assert browser.eval("%s.querySelector('[data-card-chip]').getAttribute('data-state')" % card) == "pool-gone"
    assert "Key pool gone" in text(browser, "%s.querySelector('[data-card-chip]')" % card)
    click(browser, "%s.querySelector('[data-card-choose-key]')" % card)
    dlg = "document.querySelector('[data-card-edit-view=\"%s\"]')" % aid
    browser.wait_for("%s.open" % dlg, timeout=10)
    assert "no longer saved" in text(browser, "%s.querySelector('[data-edit-pool-gone]')" % dlg)
    solo = keys_by_name(stack)["Solo"]["id"]
    browser.wait_for("!!%s.querySelector('[data-edit-key-select] option[value=\"%s\"]')" % (dlg, solo), timeout=15)
    choose(browser, "%s.querySelector('[data-edit-key-select]')" % dlg, solo)
    click(browser, "%s.querySelector('[data-edit-save]')" % dlg)
    browser.wait_for("!%s.open" % dlg, timeout=15)
    assert roster_agent(stack, aid).get("api_key") == SOLO_KEY and not roster_agent(stack, aid).get("api_key_pool")


def test_leaving_a_pool_with_no_key_shows_the_servers_refusal(stack, browser):
    name = unique("Stay")
    pid, _ = make_pool(stack, name, [pk()])
    aid = "pool-stay-" + uuid.uuid4().hex[:4]
    assert http_json(stack, "POST", "/api/agents/manage", {"action": "add", "agent": {
        "id": aid, "name": unique("Stayer"), "provider": "anthropic", "model": "claude-sonnet-5",
        "api_key_pool": pid, "enabled": True, "parameters": {}}})[0] == 200
    open_keys(browser, stack)
    browser.wait_for("!!document.querySelector('[data-roster-card=\"%s\"] [data-card-pool]')" % aid, timeout=20)
    click(browser, "document.querySelector('[data-roster-card=\"%s\"] [data-card-open]')" % aid)
    dlg = "document.querySelector('[data-card-edit-view=\"%s\"]')" % aid
    browser.wait_for("%s.open && %s.querySelector('[data-edit-key-select]').value === %s" % (dlg, dlg, json.dumps(pid)),
                     timeout=15)
    assert name in text(browser, "%s.querySelector('[data-card-status=key]')" % dlg)
    choose(browser, "%s.querySelector('[data-edit-key-select]')" % dlg, "")
    click(browser, "%s.querySelector('[data-edit-save]')" % dlg)
    wait_text(browser, "%s.querySelector('[data-edit-error]')" % dlg, LEAVE % name)
    assert browser.eval("%s.open" % dlg) is True
    assert roster_agent(stack, aid).get("api_key_pool") == pid
    click(browser, "%s.querySelector('[data-edit-cancel]')" % dlg)


def test_no_pool_id_reaches_a_single_key_route(stack, browser):
    """Fold 5: a pool id never reaches /api/agents/probe-key or a route that
    looks a key up by id (live-models with api_key_id) -- across the cases
    above that picked pools, and once more here on a Vertex add."""
    ids = set(pools(stack))
    open_keys(browser, stack)
    vpid, _ = make_pool(stack, unique("Vertex probe"), [vk()], project="fixture-cloud-7")
    browser.eval("window.__poolReq.length = 0")
    reload_keys(browser)
    browser.wait_for("%s !== null" % POOL(vpid), timeout=20)
    add_model_on_pool(browser, "vertex", vpid, unique("Probe-free"))
    ids.add(vpid)
    for r in sent(browser):
        if "/api/agents/probe-key" in r["url"] or "/agent-capabilities/live-models" in r["url"]:
            assert not any(i in (r["body"] or "") for i in ids), r


# =============================================================== fix round 2: the reviews' findings

def add_model_elsewhere(stack, pid, prefix):
    """A model put on the pool by another device (the roster route); its id and name."""
    aid = prefix + "-" + uuid.uuid4().hex[:8]
    name = unique(prefix.capitalize())
    status, ans = http_json(stack, "POST", "/api/agents/manage", {"action": "add", "agent": {
        "id": aid, "name": name, "provider": "anthropic", "model": "claude-sonnet-5",
        "api_key_pool": pid, "enabled": True, "parameters": {}}})
    assert status == 200, ans
    return aid, name


def reveal_card(browser, card):
    """A card folded behind the roster's "Show all N models" (a long roster,
    late in the module): press Show all, as a person would."""
    if browser.eval("%s.getClientRects().length === 0" % card) is True:
        click(browser, J("[data-roster-show-all]"))
        browser.wait_for("%s.getClientRects().length > 0" % card, timeout=10)


def drop_model(stack, aid):
    """The model a test made goes again: a longer roster folds later cards behind "Show all"."""
    status, ans = http_json(stack, "POST", "/api/agents/manage", {"action": "delete", "agent_id": aid})
    assert status == 200, ans


def offline(browser, on):
    browser.send("Network.enable")
    browser.send("Network.emulateNetworkConditions", {"offline": on, "latency": 0,
                                                      "downloadThroughput": -1, "uploadThroughput": -1})


def wait_dialog_error(browser, want, timeout=15):
    browser.wait_for("(function(){var d=%s; var e=d&&d.querySelector('[data-dialog-error]');"
                     " return !!e && !e.hidden && e.textContent.indexOf(%s) !== -1;})()" % (DLG, json.dumps(want)),
                     timeout=timeout)


def same_pool(before, after):
    """The parts of a pool a write changes: name, version, keys and their order and names."""
    def view(p):
        return (p["name"], p["version"], [(m["id"], m.get("name")) for m in p["members"]])
    return view(before) == view(after)


def drag_key(browser, pid, from_mid, to_mid):
    """Drag one key by its grip onto the place of another (real mouse input)."""
    def centre(node_js):
        return json.loads(browser.eval("(function(){var r=(%s).getBoundingClientRect();"
                                       "return JSON.stringify({x:r.left+r.width/2, y:r.top+r.height/2});})()"
                                       % node_js))
    browser.eval("%s.scrollIntoView({block: 'center'})" % MEMBER(pid, from_mid))
    grip = centre(MEMBER(pid, from_mid, "[data-pool-key-grip]"))
    goal = centre(MEMBER(pid, to_mid))
    send = browser.send
    send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": grip["x"], "y": grip["y"]})
    send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": grip["x"], "y": grip["y"], "button": "left",
                                      "clickCount": 1})
    for i in range(1, 7):
        send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": grip["x"], "button": "left", "buttons": 1,
                                          "y": grip["y"] + (goal["y"] - 4 - grip["y"]) * i / 6})
    send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": grip["x"], "y": goal["y"] - 4,
                                      "button": "left", "clickCount": 1})


def test_a_model_moved_off_the_pool_elsewhere_then_delete_here_reaches_the_confirm(stack, browser):
    """CQ 1: the page's list says a model uses the pool, but another device
    has moved it off. Delete asks the server (the list is read again), so the
    confirm opens and the pool is deleted -- never refused from an old list."""
    name = unique("Freed elsewhere")
    pid, _ = make_pool(stack, name, [pk()])
    aid, model_name = add_model_elsewhere(stack, pid, "freed")
    try:
        open_keys(browser, stack)
        open_pool(browser, pid)
        shown = json.loads(next(b["body"] for b in reversed(answers(browser)) if b["url"] == "/api/key-pools"))
        assert [u["name"] for u in next(p for p in shown["pools"] if p["id"] == pid)["used_by"]] == [model_name]
        status, ans = http_json(stack, "POST", "/api/agents/manage", {"action": "update", "agent_id": aid,
                                                                      "agent": {"api_key_pool": "", "api_key": pk()}})
        assert status == 200, ans
        assert not pools(stack)[pid]["used_by"]
        click(browser, POOL(pid, "[data-pool-delete]"))
        wait_dialog(browser)
        assert text(browser, "%s.querySelector('.modal-title, h2')" % DLG) == "Delete the pool %s?" % name
        assert "No model uses this pool" in text(browser, DLG)
        click(browser, CONFIRM)
        wait_no_dialog(browser)
        browser.wait_for("%s === null" % POOL(pid), timeout=15)
        assert pid not in pools(stack)
    finally:
        drop_model(stack, aid)


def test_the_in_use_notice_re_reads_the_list_after_ok(stack, browser):
    """CQ 1: after the server's refusal and OK, the list is read again."""
    name = unique("Held")
    pid, _ = make_pool(stack, name, [pk()])
    aid, model_name = add_model_elsewhere(stack, pid, "held")
    try:
        open_keys(browser, stack)
        open_pool(browser, pid)
        mark = len(sent(browser))
        in_use_notice(browser, name, model_name, in_use_words(name, model_name))
        deleted_at = next(i for i, r in enumerate(sent(browser)) if i >= mark and r["method"] == "DELETE")
        browser.wait_for("window.__poolReq.slice(%d).some(function(r){return r.url === '/api/key-pools';})"
                         % (deleted_at + 1), timeout=10)
        assert pid in pools(stack)
    finally:
        drop_model(stack, aid)


def test_a_network_failure_on_every_pool_write_keeps_the_pool(stack, browser):
    """Spec 1: every pool write with HyperRelay unreachable says it did not
    answer, keeps the dialog open (or puts the order on screen back), and the
    server still holds the pool as it was."""
    name = unique("Unplugged")
    pid, mids = make_pool(stack, name, [pk(), pk()])
    used = unique("Unplugged used")
    upid, _ = make_pool(stack, used, [pk()])
    aid, _ = add_model_elsewhere(stack, upid, "unplugged")
    before, used_before = pools(stack)[pid], pools(stack)[upid]
    try:
        open_keys(browser, stack)
        open_pool(browser, pid)
        open_pool(browser, upid)
        offline(browser, True)
        # Add a key: the dialog stays with the key typed
        click(browser, POOL(pid, "[data-pool-add-key]"))
        wait_dialog(browser)
        type_into(browser, "api_key", pk())
        click(browser, CONFIRM)
        wait_dialog_error(browser, NOT_REACHED)
        assert browser.eval("%s.value.length > 20" % FIELD("api_key")) is True
        click(browser, CANCEL)
        wait_no_dialog(browser)
        # Rename the pool, and one key: the dialog stays with the name typed
        for opener in (lambda: click(browser, POOL(pid, "[data-pool-rename]")),
                       lambda: key_action(browser, pid, mids[0], "data-pool-key-rename")):
            opener()
            wait_dialog(browser)
            type_into(browser, "name", "Offline name")
            click(browser, CONFIRM)
            wait_dialog_error(browser, NOT_REACHED)
            assert browser.eval("%s.value" % FIELD("name")) == "Offline name"
            click(browser, CANCEL)
            wait_no_dialog(browser)
        # Remove a key, and Delete the pool: the confirm stays and says so
        for opener in (lambda: key_action(browser, pid, mids[1], "data-pool-key-remove"),
                       lambda: click(browser, POOL(pid, "[data-pool-delete]"))):
            opener()
            wait_dialog(browser)
            click(browser, CONFIRM)
            wait_dialog_error(browser, NOT_REACHED)
            click(browser, CANCEL)
            wait_no_dialog(browser)
        # Move down: the list says so and the order on screen is the saved one
        click(browser, MEMBER(pid, mids[0], "[data-pool-key-down]"))
        wait_text(browser, J("[data-keys-note]"), NOT_REACHED)
        assert member_order(browser, pid) == mids
        # Check now: the key's line says so
        click(browser, MEMBER(pid, mids[0], "[data-pool-key-check]"))
        wait_text(browser, MEMBER(pid, mids[0], "[data-pool-key-result]"), NOT_REACHED)
        # Delete on a pool in use: the server cannot be asked, so the list says so and nothing opens
        click(browser, J("[data-keys-count]"))   # clears the last line first
        click(browser, POOL(upid, "[data-pool-delete]"))
        wait_text(browser, J("[data-keys-note]"), NOT_REACHED)
        assert not exists(browser, DLG)
        assert browser.eval("document.activeElement === (%s)" % POOL(upid, "[data-pool-delete]")) is True
    finally:
        offline(browser, False)
        drop_model(stack, aid)
    assert same_pool(before, pools(stack)[pid])
    assert same_pool(used_before, pools(stack)[upid])


def test_a_wait_past_midnight_says_tomorrow(stack, browser):
    """CQ 2: a wait can last up to a day; one that ends tomorrow says so."""
    name = unique("Overnight")
    pid, mids = make_pool(stack, name, [pk()])
    now = time.time()
    lt = time.localtime(now)
    midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + 1, 0, 0, 0, 0, 0, -1))
    back = rest_keys(stack, pid, mids, seconds=midnight - now + 1800)
    try:
        open_keys(browser, stack)
        open_pool(browser, pid)
        first = hhmm(browser, back)
        assert first.endswith(" tomorrow"), first
        assert text(browser, MEMBER(pid, mids[0], "[data-pool-key-state]")) == "Rate-limited, waiting until %s" % first
        assert text(browser, POOL(pid, "[data-pool-first-back]")) == \
            "Every key is resting. The first is back at %s." % first
        # the word map itself: today, tomorrow, a later day, not a time
        browser.eval("window.__hh = null; import('/js/components/settings/api-key-pool-words.js').then(function(m){"
                     " var now = new Date(2026, 9, 28, 15, 0, 0).getTime() / 1000;"
                     " window.__hh = [m.hhmm(now + 3600, now), m.hhmm(now + 23 * 3600, now),"
                     "  m.hhmm(now + 50 * 3600, now), m.hhmm('x', now)]; })")
        browser.wait_for("window.__hh !== null", timeout=10)
        said = json.loads(browser.eval("JSON.stringify(window.__hh)"))
        assert said[0] == "16:00" and said[1] == "14:00 tomorrow", said
        assert said[2].startswith("17:00 on ") and said[3] == "", said
    finally:
        os.remove(os.path.join(stack.data, "relay", "key_pool_state.json"))


def test_a_wait_that_has_passed_redraws_by_itself(stack, browser):
    """CQ 3: when a key's wait ends, its chip says Ready without a re-read."""
    name = unique("Short rest")
    pid, mids = make_pool(stack, name, [pk()])
    rest_keys(stack, pid, mids, seconds=10)
    try:
        open_keys(browser, stack)
        open_pool(browser, pid)
        chip = MEMBER(pid, mids[0], "[data-pool-key-state]")
        assert text(browser, chip).startswith("Rate-limited, waiting until"), text(browser, chip)
        assert exists(browser, POOL(pid, "[data-pool-first-back]"))
        mark = len(sent(browser))
        wait_text(browser, chip, "Ready", timeout=25)
        assert not exists(browser, POOL(pid, "[data-pool-first-back]"))
        assert not [r for r in sent(browser)[mark:] if r["url"] == "/api/key-pools"], sent(browser)[mark:]
    finally:
        os.remove(os.path.join(stack.data, "relay", "key_pool_state.json"))


def test_two_fast_move_downs_move_two_steps_and_drag_waits(stack, browser):
    """CQ 4: a second Move down pressed while the first is on its way moves
    the key a second step (worked out from the newest order), and a drag
    while a reorder is on its way does nothing."""
    name = unique("Fast moves")
    pid, mids = make_pool(stack, name, [pk(), pk(), pk()])
    open_keys(browser, stack)
    open_pool(browser, pid)
    mark = len(sent(browser))
    browser.eval("window.__hold['/api/key-pools/reorder'] = 1500")
    try:
        click(browser, MEMBER(pid, mids[0], "[data-pool-key-down]"))
        click(browser, MEMBER(pid, mids[0], "[data-pool-key-down]"))
        assert browser.eval("%s.getAttribute('aria-busy')" % POOL(pid, "[data-pool-keys]")) == "true"
        drag_key(browser, pid, mids[2], mids[0])   # ignored: a reorder is on its way
        assert member_order(browser, pid) == mids
        want = [mids[1], mids[2], mids[0]]
        browser.wait_for("JSON.stringify([].map.call(document.querySelectorAll('[data-pool-row=\"%s\"] [data-pool-key]'),"
                         "function(n){return n.getAttribute('data-pool-key');})) === %s"
                         % (pid, json.dumps(compact(want))), timeout=20)
        quiet(browser)
    finally:
        browser.eval("window.__hold = {}")
    assert [m["id"] for m in pools(stack)[pid]["members"]] == want
    sent_orders = [json.loads(r["body"])["member_ids"] for r in sent(browser)[mark:]
                   if r["url"] == "/api/key-pools/reorder"]
    assert sent_orders == [[mids[1], mids[0], mids[2]], want], sent_orders
    assert browser.eval("%s.getAttribute('aria-busy')" % POOL(pid, "[data-pool-keys]")) in (None, "false")


def test_make_says_a_server_error_in_its_words_and_reads_once(stack, browser):
    """CQ 6: "did not answer" only when nothing answered; a server error
    shows the server's words; a second press while the notice is read starts
    no second read."""
    with open(os.path.join(REPO, "server", "routes", "agent_key_pools.py"), encoding="utf-8") as handle:
        assert "Could not read the key pools." in handle.read()   # the server's own sentence
    open_keys(browser, stack)
    make = J("[data-keys-surface] [data-make-pool]")
    click(browser, J("[data-keys-count]"))   # the window takes focus now, not at the press
    quiet(browser)
    try:
        browser.eval("window.__stub['/api/key-pools'] = {status: 500, body: {ok: false,"
                     " error: 'Could not read the key pools.'}}")
        click(browser, make)
        wait_text(browser, J("[data-keys-note]"), "Could not read the key pools.")
        assert NOT_REACHED not in text(browser, J("[data-keys-note]"))
        assert not exists(browser, DLG)
        browser.eval("window.__stub['/api/key-pools'] = {status: 502, body: {}}")
        quiet(browser)   # the re-read the first press's window focus started has landed (it redraws the list)
        click(browser, make)
        wait_text(browser, J("[data-keys-note]"), "HyperRelay could not read your key pools just now. Try again.")
    finally:
        browser.eval("window.__stub = {}")
    reload_keys(browser)
    quiet(browser)
    browser.eval("window.__hold['/api/key-pools'] = 1200")
    try:
        mark = len(sent(browser))
        click(browser, make)
        assert browser.eval("%s.getAttribute('aria-disabled')" % make) == "true"
        click(browser, make)
        wait_dialog(browser)
    finally:
        browser.eval("window.__hold = {}")
    reads = [r for r in sent(browser)[mark:] if r["url"] == "/api/key-pools" and r["method"] == "GET"]
    assert len(reads) == 1, reads
    click(browser, CANCEL)
    wait_no_dialog(browser)
    assert browser.eval("%s.getAttribute('aria-disabled')" % make) in (None, "false")


def test_an_answered_empty_key_list_still_says_the_pool_is_gone(stack, browser):
    """CQ 7: the edit view says "no longer saved" when the key list ANSWERED
    (even with no key in it), and not when the list could not be read."""
    pid, _ = make_pool(stack, unique("Edit gone"), [pk()])
    aid, _ = add_model_elsewhere(stack, pid, "editgone")
    try:
        # another device's copy of HyperRelay removed the pool record itself
        path = os.path.join(stack.data, "relay", "roster.json")
        with open(path, encoding="utf-8") as handle:
            roster = json.load(handle)
        roster["api_key_pools"] = [p for p in roster.get("api_key_pools", []) if p.get("id") != pid]
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(roster, handle)
        open_keys(browser, stack)
        card = "document.querySelector('[data-roster-card=\"%s\"]')" % aid
        browser.wait_for("%s !== null && %s.querySelector('[data-card-choose-key]') !== null" % (card, card),
                         timeout=20)
        reveal_card(browser, card)
        dlg = "document.querySelector('[data-card-edit-view=\"%s\"]')" % aid
        line = "%s.querySelector('[data-edit-pool-gone]')" % dlg
        loaded = "%s.querySelector('[data-edit-key-select] option').textContent === 'No key'" % dlg
        # answered with no key first (the line shows), then not answered (it goes again)
        for answer, shown in (({"status": 200, "body": {"keys": [], "key_prefixes": []}}, True),
                              ({"status": 500, "body": {}}, False)):
            browser.eval("window.__stub['/api/agents/keys'] = %s" % json.dumps(answer))
            mark = len(sent(browser))
            click(browser, "%s.querySelector('[data-card-open]')" % card)
            browser.wait_for("%s && %s.open && %s" % (dlg, dlg, loaded), timeout=15)
            browser.wait_for("window.__poolReq.slice(%d).some(function(r){return r.url === '/api/agents/keys';})"
                             % mark, timeout=10)
            time.sleep(0.3)   # the stubbed answer's own paint -- nothing on the page to wait on
            assert browser.eval("!%s.hidden" % line) is shown, answer
            click(browser, "%s.querySelector('[data-edit-cancel]')" % dlg)
            browser.wait_for("!%s || !%s.open" % (dlg, dlg), timeout=10)
    finally:
        browser.eval("window.__stub = {}")
        drop_model(stack, aid)


def test_a_pool_gone_while_add_a_model_is_open_says_the_servers_words(stack, browser):
    """CQ 8: the pool's model list answers 404: its sentence, not "could not reach"."""
    pid, _ = make_pool(stack, unique("Gone mid-add"), [pk()])
    open_keys(browser, stack)
    click(browser, J("[data-add-model]"))
    browser.wait_for("document.querySelector('[data-add-dialog]') && document.querySelector('[data-add-dialog]').open",
                     timeout=10)
    choose(browser, J("[data-add-dialog] [data-add-provider]"), "anthropic")
    browser.wait_for("!!document.querySelector('[data-add-key-select] option[value=\"%s\"]')" % pid, timeout=15)
    assert http_json(stack, "DELETE", "/api/key-pools/%s" % pid)[0] == 200   # another device
    choose(browser, J("[data-add-key-select]"), pid)
    wait_text(browser, J("[data-add-dialog] [data-model-list-note]"), POOL_GONE)
    assert "Could not reach" not in text(browser, J("[data-add-dialog] [data-model-list-note]"))
    click(browser, J("[data-add-dialog] [data-add-cancel]"))
    browser.wait_for("!document.querySelector('[data-add-dialog]')", timeout=10)


def test_the_phone_coming_back_to_the_page_re_reads_the_pools(stack, browser):
    """Spec 2: the page shown again (a phone switching back to it) re-reads;
    the page going hidden does not."""
    name = unique("Seen again")
    pid, mids = make_pool(stack, name, [pk()])
    open_keys(browser, stack)
    open_pool(browser, pid)
    assert http_json(stack, "POST", "/api/key-pools/add-key", {"pool_id": pid, "api_key": pk()})[0] == 200
    flip = ("Object.defineProperty(document, 'visibilityState', {configurable: true, get: function(){return %s;}});"
            " document.dispatchEvent(new Event('visibilitychange'))")
    try:
        mark = len(sent(browser))
        browser.eval(flip % "'hidden'")
        time.sleep(0.6)
        assert not [r for r in sent(browser)[mark:] if r["url"] == "/api/agents/keys"]
        browser.eval(flip % "'visible'")
        browser.wait_for("document.querySelectorAll('[data-pool-row=\"%s\"] [data-pool-key]').length === 2" % pid,
                         timeout=15)
    finally:
        browser.eval("delete document.visibilityState")


# =============================================================== the limits (last: they fill the roster)

def test_fifty_keys_in_a_pool_the_servers_sentence(stack, browser):
    name = unique("Full pool")
    pid, _ = make_pool(stack, name, [pk() for _ in range(50)])
    open_keys(browser, stack)
    open_pool(browser, pid)
    click(browser, POOL(pid, "[data-pool-add-key]"))
    wait_dialog(browser)
    type_into(browser, "api_key", pk())
    click(browser, CONFIRM)
    browser.wait_for("(function(){var d=%s; var e1=d&&d.querySelector('[data-dialog-error]');"
                     " var r=d&&d.querySelector('[data-dialog-field-row=api_key] .hr-set-dialog-field-error');"
                     " return (!!e1 && !e1.hidden) || (!!r && !r.hidden);})()" % DLG, timeout=15)
    said = dialog_error(browser) or field_error(browser, "api_key")
    assert said == ("%s already holds 50 keys, the most a pool can hold. Make a second pool for more." % name), said
    click(browser, CANCEL)
    wait_no_dialog(browser)
    assert no_sideways_scroll(browser) == ""


def test_fifty_pools_the_servers_sentence(stack, browser):
    have = len(pools(stack))
    for i in range(50 - have):
        make_pool(stack, unique("Filler %d" % i), [pk()])
    open_keys(browser, stack)
    start_make(browser)
    type_into(browser, "name", unique("One too many"))
    type_into(browser, "api_key", pk())
    tick_terms(browser)
    click(browser, CONFIRM)
    browser.wait_for("(function(){var d=%s; var e1=d&&d.querySelector('[data-dialog-error]');"
                     " var r=d&&d.querySelector('[data-dialog-field-row=name] .hr-set-dialog-field-error');"
                     " return (!!e1 && !e1.hidden) || (!!r && !r.hidden);})()" % DLG, timeout=15)
    said = dialog_error(browser) or field_error(browser, "name")
    assert said == "You have 50 key pools, the most HyperRelay keeps. Delete one you no longer use first.", said
    click(browser, CANCEL)
    wait_no_dialog(browser)
