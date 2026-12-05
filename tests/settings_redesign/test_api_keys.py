"""settingslift S4 -- API keys, in a real browser against the real server.

Plan: docs/PLANS/ide-phone/2026-09-22-settingslift-build-the-eight-slices.md
(S4 lines: "Test" -> "Check key" with the reason in plain words; adding a key
needs a name and a duplicate names the saved one; the phone shows ONE "API
keys" heading and a plain line; the security ruling -- no route hands a saved
key to the browser, and the legacy key read is replaced by a server-side
share). Spec: docs/superpowers/audits/2026-09-22/settingslift/spec.md C6, C7.

The server is the real one with its data in a temp folder holding the
invented keys of tests/settings_redesign/lib_keys_harness.py, and a fake
provider on this PC answering "Check key" the way the real ones answer.
Nothing here can reach a real provider or read a real key.

Every click, tap and keystroke is real input (CDP Input events). Page
scripts only READ state, focus a field, or record what the server sent.
"""
import glob
import json
import os
import re
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(HERE)
REPO = os.path.dirname(TESTS)
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, TESTS)
sys.path.insert(0, HERE)

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_keys_harness as kh               # noqa: E402
from test_row_states import (               # noqa: E402
    click, tap, key, open_desktop, open_phone, ax_description,
)

pytestmark = pytest.mark.skipif(
    find_chrome() is None, reason="no Chromium-family browser on this machine"
)

PLAIN_LINE = "One key works for every model from that provider. Removing a key asks first."
DUPLICATE = "This key is already saved as %s -- pick it from the list."
# typed by the tests; never in the roster at start
SECOND_NEW_KEY = "sk-ant-api03-FIXTUREsecondNEWkey0099887766554433221100ffee"
REPLACED_KEY = "sk-ant-api03-FIXTUREreplacedKEYaa11bb22cc33dd44ee55ff6677"
PHONE_REPLACED_KEY = "sk-ant-api03-FIXTUREphoneREPLACEDkey8877665544332211aabb"
FIRST_KEY = "sk-ant-api03-FIXTUREfirstKEYemptyPC00112233445566778899aa"
PHONE_FIRST_KEY = "sk-ant-api03-FIXTUREphoneFIRSTkeyEmptyPC99887766554433"
ALL_KEYS = kh.FIXTURE_KEYS + (kh.NEW_KEY, SECOND_NEW_KEY, REPLACED_KEY, PHONE_REPLACED_KEY,
                              FIRST_KEY, PHONE_FIRST_KEY)

# ------------------------------------------------------------ the leak test

# A saved key by its SHAPE, whatever it is: the prefixes providers document,
# followed by more characters than any preview shows.
KEY_SHAPE = re.compile(
    r"sk-ant-[a-z0-9_-]{16,}|sk-proj-[a-z0-9_-]{16,}|sk-[a-z0-9]{32,}|"
    r"AIza[0-9a-z_-]{30,}|xai-[a-z0-9]{20,}", re.IGNORECASE)


SEEDED = []   # every key a test made over HTTP (seed_raw / seed_key)


def leaks(text, keys=None):
    """Every way ``text`` carries a saved key: the whole key, its middle (the
    part no preview shows), or anything shaped like a key. Case-insensitive,
    because a library may upper-case what it echoes."""
    keys = ALL_KEYS + tuple(SEEDED) if keys is None else keys
    low = (text or "").lower()
    found = []
    for k in keys:
        if k.lower() in low:
            found.append("whole key " + k[:12] + "...")
        elif len(k[14:-6]) >= 6 and k[14:-6].lower() in low:   # a short key has no hidden middle
            found.append("middle of " + k[:12] + "...")
    found.extend("shape " + m[:12] + "..." for m in KEY_SHAPE.findall(text or ""))
    return found


def test_the_leak_detector_sees_a_planted_key():
    """Positive control: the detector finds a key however it is dressed, and
    passes what a page may show (a preview and a fingerprint id)."""
    planted = json.dumps({"agent": {"api_key": kh.GOOD_KEY.upper()}})
    assert leaks(planted), "the detector missed an upper-cased key"
    assert leaks("x" + kh.BAD_KEY[14:-6] + "x"), "the detector missed a key's middle"
    assert leaks("Bearer sk-ant-api03-SOMEOTHERkeyNOTinTHEfixtures0000"), "missed a key by shape"
    assert not leaks(json.dumps({"preview": "sk-ant-...e6e7", "key_preview": "sk-a***e6e7",
                                 "id": "k_0123456789abcdef0123", "name": "Work"}))
    # a short key (no hidden middle) is found whole, and never matches everything
    assert leaks("x sk-short-a1b2c3 x", keys=("sk-short-a1b2c3",))
    assert not leaks("nothing here", keys=("sk-short-a1b2c3",))


def test_check_reasons_come_from_the_providers_answer():
    """The words for each answer the providers document (key_check.py)."""
    sys.path.insert(0, REPO)
    from server.engine_rebuild.capabilities import key_check as kc
    anth = kc.classify_answer(400, json.dumps({"type": "error", "error": {
        "type": "invalid_request_error",
        "message": "Your credit balance is too low to access the Anthropic API."}}), "Anthropic")
    assert anth["kind"] == "credits" and anth["reason"].startswith("This account has no credits"), anth
    quota = kc.classify_answer(429, json.dumps({"error": {"type": "insufficient_quota",
                                                          "message": "You exceeded your current quota"}}), "OpenAI")
    assert quota["kind"] == "credits", quota
    bad = kc.classify_answer(401, json.dumps({"error": {"type": "authentication_error",
                                                        "message": "invalid x-api-key"}}), "Anthropic")
    assert bad["kind"] == "invalid" and bad["reason"].startswith("This key is not valid"), bad
    assert kc.classify_answer(0, "", "xAI")["reason"].startswith("Could not reach the provider")
    busy = kc.classify_answer(429, "{}", "xAI")
    assert busy["kind"] == "busy", busy
    # a provider that echoes the key: its words are shown, the key is not
    echo = kc.classify_answer(500, json.dumps({"error": {"message": "bad key " + kh.GOOD_KEY.upper()}}),
                              "Anthropic", kh.GOOD_KEY)
    assert echo["kind"] == "other" and "bad key" in echo["reason"] and not leaks(json.dumps(echo)), echo
    for answer in (anth, quota, bad, busy, echo):
        assert answer["reason"].endswith("The model list was not refreshed."), answer
    assert "refreshed (2 models)" in kc.success("Anthropic", 2)["reason"]


def test_a_key_hyperrelay_cannot_check_says_unsupported():
    """keypool-b2b fix round (CQ 3): no checker for the key's kind is a passing failure,
    kind "unsupported", so the page's setup guide opens nowhere for it. No network: the
    record names no provider HyperRelay has a checker for."""
    import asyncio
    from server.routes import agent_keys
    result = asyncio.run(agent_keys.check_record({"provider": "mystery", "model": "m-1", "api_key": "k"},
                                                 "Mystery"))
    assert (result["ok"], result["kind"]) == (False, "unsupported"), result
    assert result["reason"].startswith("HyperRelay cannot check this kind of key yet.")


class _MemoryRoster:
    """The roster the key store reads and writes, in memory (no server)."""

    def __init__(self, agents):
        self._disk = {"agents": agents}
        self._roster = json.loads(json.dumps(self._disk))

    def _load_roster(self):
        self._roster = json.loads(json.dumps(self._disk))

    def _save_roster(self):
        self._disk = json.loads(json.dumps(self._roster))

    def list_agents(self, redact_keys=True, include_disabled=False):
        return [dict(a) for a in self._disk["agents"]]


def test_a_key_no_model_uses_yet_lists_its_models(monkeypatch):
    """B12: Add a model asks the provider with every saved credential. A key
    added to the list a minute ago, used by no model yet, is one of them; a
    key a model already holds is not listed twice."""
    sys.path.insert(0, REPO)
    from server import api_key_store as store
    from server.routes import engine_rebuild_agent_capabilities as route
    from server.routes.shared_state import state
    am = _MemoryRoster([{"id": "m1", "name": "M1", "provider": "anthropic", "model": "x",
                         "api_key": kh.GOOD_KEY}])
    assert store.add_key(am, "anthropic", "Fresh", SECOND_NEW_KEY)[0] == 200
    assert store.add_key(am, "anthropic", "Held", kh.GOOD_KEY)[0] == 409   # already held by M1
    unused = store.unused_key_records(am)
    assert [(r["provider"], r["api_key"]) for r in unused] == [("anthropic", SECOND_NEW_KEY)], unused
    monkeypatch.setattr(state, "get_agent_manager", lambda relay_dir: am)
    keys = [r.get("api_key") for r in route._saved_records()]
    assert keys.count(kh.GOOD_KEY) == 1 and keys.count(SECOND_NEW_KEY) == 1, len(keys)


# the Settings code whose fetches the sweep follows
SWEEP_FILES = ["js/components/settings/*.js", "js/components/settings-tabs/**/*.js",
               "js/components/settings-modal.js"]
API_LITERAL = re.compile(r"['\"`](/api/[A-Za-z0-9_/.\-]+)(\?([A-Za-z_]+)=)?")


def settings_get_paths(agent_ids):
    files = set()
    for pattern in SWEEP_FILES:
        files.update(glob.glob(os.path.join(REPO, pattern), recursive=True))
    paths = set()
    for path in sorted(files):
        with open(path, "r", encoding="utf-8") as handle:
            for m in API_LITERAL.finditer(handle.read()):
                base = m.group(1)
                paths.add(base)
                if m.group(3):   # a read by id: ask for every model's
                    paths.update("%s?%s=%s" % (base, m.group(3), a) for a in agent_ids)
    # the key routes themselves, whatever the page code calls today
    paths.update(["/api/agents", "/api/agents?include_disabled=true", "/api/agents/keys",
                  "/api/roster/status", "/api/config", "/api/relay/config"])
    paths.update("/api/agents/key?id=%s" % a for a in agent_ids)
    return sorted(files), sorted(paths)


# ------------------------------------------------------------------ fixtures

RECORDER = r"""(function(){
  if (window.__keysRec) return;
  var rec = window.__keysRec = {bodies: [], errors: []};
  window.addEventListener('error', function (e) { rec.errors.push(String(e.message || e)); });
  window.addEventListener('unhandledrejection', function (e) {
    var r = e.reason; rec.errors.push('unhandled: ' + String(r && (r.stack || r.message) || r)); });
  var realFetch = window.fetch;
  window.fetch = function (input, init) {
    var u = typeof input === 'string' ? input : (input && input.url) || '';
    return realFetch.apply(this, arguments).then(function (resp) {
      try {
        var type = resp.headers.get('Content-Type') || '';
        if (type.indexOf('event-stream') === -1) {
          resp.clone().text().then(function (t) { rec.bodies.push({url: u, body: t}); }, function () {});
        }
      } catch (err) {}
      return resp;
    });
  };
  var open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (m, u) {
    var x = this;
    x.addEventListener('load', function () {
      try { rec.bodies.push({url: String(u), body: String(x.responseText || '')}); } catch (err) {}
    });
    return open.apply(this, arguments);
  };
})();"""

PAGE_ERRORS = []


@pytest.fixture(scope="module")
def stack():
    s = kh.Stack().start()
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
def _collect_page_errors(request):
    yield
    if "browser" not in request.fixturenames:
        return
    b = request.getfixturevalue("browser")
    try:
        errs = json.loads(b.eval("JSON.stringify((window.__keysRec || {}).errors || [])"))
    except Exception:
        errs = []
    PAGE_ERRORS.extend("%s: %s" % (request.node.name, e) for e in errs)
    # every browser test, desktop and phone: no saved key in the page's HTML or
    # in any field's value when the test ends
    try:
        page = page_html_and_values(b)
    except Exception:
        page = ""
    assert not leaks(page), (request.node.name, leaks(page))


# ------------------------------------------------------------------ helpers

def visible_js(selector):
    return ("(function(){var a=document.querySelectorAll(%s);"
            "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length)return a[i];}return null;})()"
            % json.dumps(selector))


def ROW(name):
    """The visible key row whose name is ``name``."""
    return ("(function(){var a=document.querySelectorAll('[data-key-row]');"
            "for(var i=0;i<a.length;i++){var t=a[i].querySelector('[data-key-name]');"
            "if(a[i].getClientRects().length&&t&&t.textContent.trim()===%s)return a[i];}return null;})()"
            % json.dumps(name))


def IN_ROW(name, selector):
    return "(function(){var r=%s; return r ? r.querySelector(%s) : null;})()" % (ROW(name), json.dumps(selector))


def text_of(browser, node_js):
    return browser.eval("(function(){var n=%s; return n ? n.textContent.replace(/\\s+/g,' ').trim() : null;})()"
                        % node_js)


def row_names(browser):
    return json.loads(browser.eval(
        "JSON.stringify([].map.call(document.querySelectorAll('[data-key-row]'), function(r){"
        "var t=r.querySelector('[data-key-name]'); return t ? t.textContent.trim() : null;}))"))


DLG = "document.querySelector('#modal-root [data-set-dialog]')"


def FIELD(name):
    return "(function(){var d=%s; return d ? d.querySelector('[data-dialog-field=%s]') : null;})()" % (
        DLG, json.dumps(name))


CONFIRM = "(function(){var d=%s; return d ? d.querySelector('[data-dialog-confirm]') : null;})()" % DLG
CANCEL = "(function(){var d=%s; return d ? d.querySelector('[data-dialog-cancel]') : null;})()" % DLG


def wait_dialog(browser, timeout=10):
    browser.wait_for("%s !== null" % DLG, timeout=timeout)
    browser.wait_for("(function(){var d=%s; return !!d && (!d.getAnimations ||"
                     " d.getAnimations().every(function(a){return a.playState !== 'running';}));})()" % DLG,
                     timeout=timeout)


def wait_no_dialog(browser, timeout=15):
    browser.wait_for("%s === null" % DLG, timeout=timeout)


def type_text(browser, text):
    browser.send("Input.insertText", {"text": text})


def esc(browser):
    key(browser, "Escape", "Escape", 27)


def enter(browser):
    key(browser, "Enter", "Enter", 13, text="\r")


def choose(browser, select_js, value):
    """Pick an option the way a keyboard does: focus the list, then arrow to
    the option (a closed select changes on ArrowDown/Up and fires change)."""
    browser.eval("(function(){var s=%s; s.focus(); return 1;})()" % select_js)
    # one arrow per option at most (a module-scoped run saves many keys)
    for _ in range(40 + int(browser.eval("%s.options.length" % select_js))):
        state = json.loads(browser.eval(
            "(function(){var s=%s; var v=[].map.call(s.options,function(o){return o.value;});"
            "return JSON.stringify({now:s.value, want:v.indexOf(%s), at:s.selectedIndex, all:v});})()"
            % (select_js, json.dumps(value))))
        if state["now"] == value:
            return
        assert state["want"] >= 0, "no option %r in %s" % (value, state["all"])
        if state["want"] > state["at"]:
            key(browser, "ArrowDown", "ArrowDown", 40)
        else:
            key(browser, "ArrowUp", "ArrowUp", 38)
        time.sleep(0.05)
    raise AssertionError("could not choose %r" % value)


def wait_rows(browser, at_least=1):
    browser.wait_for("document.querySelectorAll('[data-key-row]').length >= %d" % at_least, timeout=25)


def registry(stack):
    return stack.roster().get("api_keys", [])


def agents_holding(stack, raw):
    return sorted(a["id"] for a in stack.roster().get("agents", []) if a.get("api_key") == raw)


def keys_by_name(stack):
    status, body = stack.http("GET", "/api/agents/keys")
    assert status == 200, body
    return {k["name"]: k for k in json.loads(body)["keys"]}


# ------------------------------------- self-seeding (minor 11: no test leans on
# a name another test made; each makes its own key and, when it needs one, the
# model that holds it, over plain HTTP, before the browser is involved)

_SEEDS = [0]


def unique(base):
    _SEEDS[0] += 1
    return "%s %d" % (base, _SEEDS[0])


def seed_raw(prefix="sk-ant-api03-", marker=""):
    """An invented key, never in the roster before; ``marker`` (BADKEY,
    NOCREDIT) picks the fake provider's answer."""
    import uuid
    raw = prefix + "FIXTURE" + marker + "seed" + uuid.uuid4().hex
    SEEDED.append(raw)
    return raw


def seed_key(stack, name=None, provider="anthropic", raw=None, marker=""):
    raw = raw or seed_raw(marker=marker)
    SEEDED.append(raw)
    name = name or unique("Seeded")
    status, body = stack.http("POST", "/api/agents/keys/add", {"provider": provider, "name": name, "api_key": raw})
    assert status == 200, (status, body[:200])
    return {"id": json.loads(body)["key"]["id"], "name": name, "raw": raw}


def seed_model(stack, key, name=None):
    """A model on the fake provider that uses ``key`` (so Check key reaches
    the fake provider, and Remove names the model it stops)."""
    name = name or unique("Seeded model")
    aid = "seeded-%d" % _SEEDS[0]
    status, body = stack.http("POST", "/api/agents/manage", {"action": "add", "agent": {
        "id": aid, "name": name, "provider": "anthropic", "model": "claude-sonnet-5",
        "api_key_id": key["id"], "base_url": stack.provider.base + "/anthropic", "enabled": True,
        "identity_profile_id": "shared-default", "parameters": {}}})
    assert status == 200, (status, body[:200])
    assert aid in agents_holding(stack, key["raw"])
    return {"id": aid, "name": name}


def clear_keys(stack):
    status, body = stack.http("GET", "/api/agents/keys")
    for k in json.loads(body)["keys"]:
        assert stack.http("POST", "/api/agents/keys/remove", {"id": k["id"]})[0] == 200


def page_html_and_values(browser):
    return browser.eval("document.documentElement.outerHTML + ' ' + [].map.call("
                        "document.querySelectorAll('input,textarea,select'), function(i){return i.value;}).join(' ')")


def open_keys(browser, stack):
    open_desktop(browser, stack, "model-providers")
    wait_rows(browser, 5)


# -------------------------------------------- server: the share and the GET

def test_the_legacy_key_read_is_gone(stack):
    """Security ruling: GET /api/agents/key handed a saved key to the page
    in full. The route is removed; no id gets a key back."""
    for agent_id in ("claude-opus", "gpt-main", "missing"):
        status, body = stack.http("GET", "/api/agents/key?id=%s" % agent_id)
        assert status == 404, (agent_id, status, body[:200])
        assert not leaks(body), (agent_id, leaks(body))


def test_share_copies_a_key_by_id_on_the_server(stack):
    keys = keys_by_name(stack)
    work = keys["Work"]
    status, body = stack.http("POST", "/api/agents/share-key",
                              {"to_agent_id": "claude-spare", "key_id": work["id"]})
    assert status == 200, body
    assert not leaks(body), leaks(body)
    assert "claude-spare" in agents_holding(stack, kh.GOOD_KEY)
    # the other form of the same request: by the model that holds it
    status, body = stack.http("POST", "/api/agents/share-key",
                              {"to_agent_id": "claude-spare", "from_agent_id": "claude-old"})
    assert status == 200, body
    assert "claude-spare" in agents_holding(stack, kh.BAD_KEY)


def test_share_refuses_a_key_from_another_provider_and_unknown_ids(stack):
    keys = keys_by_name(stack)
    status, body = stack.http("POST", "/api/agents/share-key",
                              {"to_agent_id": "claude-spare", "key_id": keys["OpenAI team"]["id"]})
    assert status == 400 and "OpenAI" in body, (status, body)
    assert "claude-spare" not in agents_holding(stack, kh.OPENAI_KEY)
    for bad in ({"to_agent_id": "nobody", "key_id": keys["Work"]["id"]},
                {"to_agent_id": "claude-spare", "key_id": "k_nothing"},
                {"to_agent_id": "claude-spare"}):
        status, body = stack.http("POST", "/api/agents/share-key", bad)
        assert status in (400, 404), (bad, status, body)
        assert not leaks(body)


def test_no_settings_route_returns_a_saved_key(stack):
    """Every GET the Settings code makes (derived from the code, printed),
    every model id on the by-id reads, and the key routes: no body carries a
    saved key, by value or by shape, in any case."""
    ids = [a["id"] for a in stack.roster()["agents"]]
    files, paths = settings_get_paths(ids)
    assert len(files) > 20 and len(paths) > 20, (len(files), len(paths))
    found, answered = {}, 0
    for path in paths:
        try:
            status, body = stack.http("GET", path, timeout=8)
        except Exception:
            continue
        answered += 1
        hit = leaks(body)
        if hit:
            found[path] = (status, hit)
    print("swept %d GET paths from %d Settings files, %d answered" % (len(paths), len(files), answered))
    assert answered > 20, answered
    assert found == {}, found


def test_the_keys_list_names_each_key_and_never_its_value(stack):
    status, body = stack.http("GET", "/api/agents/keys")
    assert status == 200 and not leaks(body), leaks(body)
    keys = json.loads(body)["keys"]
    by_name = {k["name"]: k for k in keys}
    assert {"Work", "Old laptop", "Personal", "OpenAI team", "Travel"} <= set(by_name), sorted(by_name)
    work = by_name["Work"]
    assert work["provider"] == "anthropic"
    assert re.match(r"^k_[0-9a-f]{20}$", work["id"]), work["id"]
    assert work["preview"].endswith(kh.GOOD_KEY[-4:]) and "..." in work["preview"], work["preview"]
    assert sorted(work["agent_ids"])[:2] == ["claude-opus", "claude-sonnet"], work["agent_ids"]
    assert work.get("created_at"), work


# ------------------------------------ review fixes (addendum 4): the key routes

KEY_ROUTES = ["/api/agents/keys/add", "/api/agents/keys/rename", "/api/agents/keys/replace",
              "/api/agents/keys/remove", "/api/agents/keys/check", "/api/agents/share-key"]


def test_the_key_list_carries_no_first_four_last_four_preview(stack):
    """Minor 6: key_preview (first 4 + last 4) showed 8 of a short key's
    characters. Nothing reads it from this list any more (the handback names
    the grep); only ``preview`` -- prefix and last four -- is sent."""
    short = seed_key(stack, raw="sk-short-a1b2c3")   # 15 characters
    status, body = stack.http("GET", "/api/agents/keys")
    assert status == 200, body
    keys = json.loads(body)["keys"]
    assert keys and all("key_preview" not in k for k in keys), [sorted(k) for k in keys][:1]
    mine = [k for k in keys if k["id"] == short["id"]][0]
    # a short key: at most two of its characters on screen; a real one keeps
    # its provider label and last four
    assert len(mine["preview"].replace("...", "")) <= 2, mine["preview"]
    work = [k for k in keys if k["name"] == "Work"][0]
    assert work["preview"] == "sk-ant-..." + kh.GOOD_KEY[-4:], work["preview"]
    sys.path.insert(0, REPO)
    from server import api_key_store as store
    for n in range(1, 60):   # every length hides at least 16 characters
        raw = ("sk-ant-" + "k" * 60)[:n]
        shown = store.preview(raw).replace("...", "")
        assert n - len(shown) >= min(n, 16), (n, store.preview(raw))


def test_key_routes_cap_the_request_body_at_64_kb(stack):
    """Minor 4: a body over 64 KB is refused before it is read; the server
    keeps answering and nothing was saved."""
    big = {"provider": "anthropic", "name": "Huge", "api_key": "sk-ant-" + "x" * (70 * 1024)}
    for path in KEY_ROUTES:
        status, body = stack.http("POST", path, big)
        assert status == 413, (path, status, body[:200])
        assert "too large" in body.lower(), body[:200]
    assert "Huge" not in keys_by_name(stack)
    assert stack.http("GET", "/api/agents/keys")[0] == 200, "the server stopped answering"
    # just under the cap is read normally (a plain field error, not 413)
    status, body = stack.http("POST", "/api/agents/keys/add",
                              {"provider": "anthropic", "name": "", "api_key": "sk-ant-" + "y" * 1000})
    assert status == 400 and json.loads(body)["field"] == "name", (status, body[:200])


def test_a_key_longer_than_8192_characters_is_refused(stack):
    """Minor 4: no provider issues a key that long; add and replace say so on
    the key field and save nothing."""
    long_key = "sk-ant-api03-" + "z" * 8190
    status, body = stack.http("POST", "/api/agents/keys/add",
                              {"provider": "anthropic", "name": "Too long", "api_key": long_key})
    assert status == 400, (status, body[:200])
    answer = json.loads(body)
    assert answer["field"] == "api_key" and "8192" in answer["error"], answer
    assert "Too long" not in keys_by_name(stack)
    target = seed_key(stack)
    status, body = stack.http("POST", "/api/agents/keys/replace", {"id": target["id"], "api_key": long_key})
    assert status == 400 and json.loads(body)["field"] == "api_key", (status, body[:200])
    assert target["id"] in {k["id"] for k in keys_by_name(stack).values()}, "the long key replaced it"
    # exactly 8192 is a length a key may have
    ok_key = "sk-ant-api03-" + "q" * (8192 - 13)
    status, body = stack.http("POST", "/api/agents/keys/add",
                              {"provider": "anthropic", "name": unique("Longest"), "api_key": ok_key})
    assert status == 200, (status, body[:200])


def test_only_providers_the_server_knows_are_accepted(stack):
    """Minor 4: the provider id must be one the server's own provider
    registry lists (roster_listing.listable_providers, plus the Azure
    surface it assigns); anything else is a plain 400 on the provider field."""
    sys.path.insert(0, REPO)
    from server import api_key_store as store
    from server.engine_rebuild.capabilities.roster_listing import listable_providers
    assert set(listable_providers()) <= store.known_providers()
    for bad in ("nosuch", "ANTHROPIC ", "../anthropic", "<b>x</b>"):
        status, body = stack.http("POST", "/api/agents/keys/add",
                                  {"provider": bad, "name": unique("Bad provider"),
                                   "api_key": seed_raw()})
        answer = json.loads(body)
        assert status == 400 and answer["field"] == "provider", (bad, status, answer)
        assert "<b>" not in answer["error"], answer
    for good in ("openai", "xai", "deepseek", "google", "vertex"):
        status, body = stack.http("POST", "/api/agents/keys/add",
                                  {"provider": good, "name": unique(good), "api_key": seed_raw("sk-x" + good)})
        assert status == 200, (good, status, body[:200])


def test_a_check_answer_says_when_it_was_checked(stack):
    """Minor 10 needs a time on every answer: the page keeps whichever check
    is newer, its own or the server's."""
    k = seed_key(stack)
    status, body = stack.http("POST", "/api/agents/keys/check", {"id": k["id"]})
    assert status == 200, body
    answer = json.loads(body)
    assert re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?\+00:00$", answer.get("at") or ""), answer
    listed = [x for x in json.loads(stack.http("GET", "/api/agents/keys")[1])["keys"] if x["id"] == k["id"]][0]
    assert listed["last_check"]["at"] == answer["at"], (listed["last_check"], answer)


# -------------------------------------------------- desktop: the keys page

def test_keys_come_first_with_one_heading_and_the_plain_line(browser, stack):
    open_keys(browser, stack)
    order = browser.eval("(function(){var k=%s, r=%s; return !!k && !!r &&"
                         " k.getBoundingClientRect().top < r.getBoundingClientRect().top;})()"
                         % (visible_js("[data-keys-surface]"), visible_js("[data-roster]")))
    assert order, "the keys are not above the models"
    words = json.loads(browser.eval(OWN_TEXTS))
    assert sum(1 for w in words if w.lower() == "api keys") == 1, [w for w in words if "key" in w.lower()]
    assert sum(1 for w in words if w == PLAIN_LINE) == 1, [w for w in words if "key" in w.lower()]
    body = browser.eval("document.querySelector('#settings-modal').innerText")
    assert "cascade" not in body.lower(), "the jargon line is still there"
    assert text_of(browser, visible_js("[data-add-key]")) == "Add a key"
    listed = len(json.loads(stack.http("GET", "/api/agents/keys")[1])["keys"])
    assert text_of(browser, visible_js("[data-keys-count]")) == "%d keys" % listed
    # nothing to save: key changes happen as they are made
    lone = browser.eval("(function(){var s=%s; var g=s && s.closest('.hr-settings-group, section, [data-group-id]');"
                        "return g ? [].filter.call(g.querySelectorAll('button'), function(b){"
                        "return b.getClientRects().length && b.textContent.trim()==='Save';}).length : -1;})()"
                        % visible_js("[data-keys-surface]"))
    assert lone == 0, "a Save button sits in the keys group (%s)" % lone


# visible elements whose OWN text (not their children's) is non-empty
OWN_TEXTS = """JSON.stringify([].filter.call(document.querySelectorAll('#settings-modal *, #hr-phone-sheet *'),
  function(n){ return n.getClientRects().length; }).map(function(n){
    return [].filter.call(n.childNodes, function(c){ return c.nodeType === 3; })
      .map(function(c){ return c.textContent; }).join('').replace(/\\s+/g,' ').trim();
  }).filter(Boolean))"""


def test_each_row_says_who_uses_the_key_and_offers_check_key(browser, stack):
    open_keys(browser, stack)
    meta = text_of(browser, IN_ROW("Work", "[data-key-meta]"))
    assert meta.startswith("Anthropic") and kh.GOOD_KEY[-4:] in meta, meta
    used = text_of(browser, IN_ROW("Work", "[data-key-used-by]"))
    assert "Claude Opus" in used and "Claude Sonnet" in used, used
    check = IN_ROW("Work", "[data-key-check]")
    assert text_of(browser, check) == "Check key"
    _name, desc = ax_description(browser, check)
    assert "model list" in desc.lower(), desc
    assert browser.eval("(function(){var s=%s; return [].some.call(s.querySelectorAll('button'),"
                        " function(b){return b.textContent.trim()==='Test';});})()"
                        % visible_js("[data-keys-surface]")) is False, "a Test button is left"
    assert not leaks(page_html_and_values(browser))


def run_check(browser, name, press=click):
    btn = IN_ROW(name, "[data-key-check]")
    press(browser, btn)
    result = IN_ROW(name, "[data-key-result]")
    browser.wait_for("(function(){var n=%s; return !!n && n.getAttribute('data-ok') !== null"
                     " && n.textContent.trim().length > 0;})()" % result, timeout=30)
    return (browser.eval("%s.getAttribute('data-ok')" % result), text_of(browser, result))


def test_check_key_says_why_in_the_providers_words(browser, stack):
    open_keys(browser, stack)
    ok, words = run_check(browser, "Work")
    assert ok == "1" and "model list" in words.lower() and "2 models" in words, words
    ok, words = run_check(browser, "Old laptop")
    assert ok == "0" and words.startswith("This key is not valid"), words
    ok, words = run_check(browser, "Personal")
    assert ok == "0" and words.startswith("This account has no credits"), words
    ok, words = run_check(browser, "OpenAI team")
    assert ok == "0" and words.startswith("This account has no credits"), words
    ok, words = run_check(browser, "Travel")
    assert ok == "0" and words.startswith("Could not reach the provider"), words
    assert "model list was not refreshed" in words.lower(), words
    # the result is kept: after a reload the rows still say it
    open_keys(browser, stack)
    assert text_of(browser, IN_ROW("Work", "[data-key-status]")) == "Working"
    assert text_of(browser, IN_ROW("Old laptop", "[data-key-status]")) == "Not working"
    assert text_of(browser, IN_ROW("Old laptop", "[data-key-help]")).startswith("This key is not valid")
    assert not leaks(page_html_and_values(browser))


def open_add_key(browser, press=click):
    press(browser, visible_js("[data-add-key]"))
    wait_dialog(browser)
    assert browser.eval("%s.getAttribute('data-set-dialog')" % DLG) == "form"


def test_adding_a_key_needs_a_name_and_keeps_it(browser, stack):
    open_keys(browser, stack)
    before = len(stack.roster()["agents"])
    listed = len(json.loads(stack.http("GET", "/api/agents/keys")[1])["keys"])
    open_add_key(browser)
    # the key field first, hidden while typed, with a way to show it
    assert browser.eval("document.activeElement === %s" % FIELD("api_key"))
    assert browser.eval("%s.type" % FIELD("api_key")) == "password"
    type_text(browser, kh.NEW_KEY)
    browser.wait_for("%s.value === 'anthropic'" % FIELD("provider"), timeout=5)
    hint = text_of(browser, "(function(){var d=%s; return d.querySelector('[data-dialog-hint=provider]');})()" % DLG)
    assert hint and "Anthropic" in hint, hint
    reveal = "(function(){var d=%s; return d.querySelector('[data-dialog-reveal]');})()" % DLG
    click(browser, reveal)
    assert browser.eval("%s.type" % FIELD("api_key")) == "text"
    assert browser.eval("%s.getAttribute('aria-pressed')" % reveal) == "true"
    click(browser, reveal)
    assert browser.eval("%s.type" % FIELD("api_key")) == "password"
    # no name: the name field says so, nothing is saved
    click(browser, CONFIRM)
    browser.wait_for("%s.getAttribute('aria-invalid') === 'true'" % FIELD("name"), timeout=5)
    err = browser.eval("(function(){var f=%s; var ids=f.getAttribute('aria-describedby').split(' ');"
                       "return ids.map(function(i){var n=document.getElementById(i);"
                       " return n && !n.hidden ? n.textContent : '';}).join(' ');})()" % FIELD("name"))
    assert "name" in err.lower(), err
    assert not [k for k in registry(stack) if k.get("api_key") == kh.NEW_KEY]
    click(browser, FIELD("name"))
    type_text(browser, "Laptop")
    enter(browser)
    wait_no_dialog(browser)
    saved = [k for k in registry(stack) if k.get("api_key") == kh.NEW_KEY]
    assert len(saved) == 1 and saved[0]["name"] == "Laptop" and saved[0]["provider"] == "anthropic", saved
    assert saved[0].get("created_at"), saved
    assert len(stack.roster()["agents"]) == before, "a key was saved as a pretend model"
    browser.wait_for("%s !== null" % ROW("Laptop"), timeout=10)
    assert text_of(browser, visible_js("[data-keys-count]")) == "%d keys" % (listed + 1)
    assert not leaks(page_html_and_values(browser))


def test_the_same_key_again_names_the_saved_one_and_selects_it(browser, stack):
    open_keys(browser, stack)
    names_before = sorted(k["name"] for k in json.loads(stack.http("GET", "/api/agents/keys")[1])["keys"])
    open_add_key(browser)
    type_text(browser, kh.GOOD_KEY)
    click(browser, FIELD("name"))
    type_text(browser, "Work again")
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    note = visible_js("[data-keys-note]")
    browser.wait_for("(function(){var n=%s; return !!n && n.textContent.trim().length > 0;})()" % note, timeout=10)
    assert text_of(browser, note) == DUPLICATE % "Work"
    assert browser.eval("%s.getAttribute('data-key-selected')" % ROW("Work")) == "1"
    assert browser.eval("%s.contains(document.activeElement)" % ROW("Work"))
    names_after = sorted(k["name"] for k in json.loads(stack.http("GET", "/api/agents/keys")[1])["keys"])
    assert names_after == names_before, "a duplicate was saved"
    # the pointer stays while the person reads (a click on text), and goes on
    # their next action (any button in the list)
    click(browser, IN_ROW("Work", "[data-key-name]"))
    assert text_of(browser, note) == DUPLICATE % "Work", "reading the row cleared the pointer"
    open_menu(browser, "Work")
    assert browser.eval("document.querySelector('#settings-modal [data-keys-note]').hidden") is True,         "the pointer outlived the next action"
    assert browser.eval("%s.getAttribute('data-key-selected')" % ROW("Work")) is None
    esc(browser)
    assert not leaks(page_html_and_values(browser))


def test_a_model_picks_from_the_saved_keys_of_its_provider(browser, stack):
    # the model list's catalog half holds what a Check key found (this test
    # does not lean on the Check key test having run first)
    work = keys_by_name(stack)["Work"]["id"]
    assert json.loads(stack.http("POST", "/api/agents/keys/check", {"id": work})[1])["ok"] is True
    open_keys(browser, stack)
    late = seed_key(stack, name=unique("Saved after Settings opened"))
    click(browser, visible_js("[data-add-model]"))
    browser.wait_for("document.querySelector('[data-add-dialog][open]') !== null", timeout=10)
    choose(browser, "document.querySelector('[data-add-provider]')", "anthropic")
    sel = "document.querySelector('[data-add-key-select]')"
    # the provider's keys are read fresh (the picker says aria-busy until they
    # arrive; the page gives up after keysTiming.loadMs, 15 s): read the labels
    # only then -- before, it offers the keys known when Settings opened
    browser.wait_for("!%s.hasAttribute('aria-busy') && %s.options.length > 2" % (sel, sel), timeout=20)
    labels = json.loads(browser.eval("JSON.stringify([].map.call(%s.options, function(o){return o.textContent;}))"
                                     % sel))
    for name in ("Work", "Old laptop", "Personal", late["name"]):
        assert name in labels, labels     # the last was saved after Settings opened
    assert "OpenAI team" not in labels, labels
    assert labels[-1] == "Add a new key", labels
    work_id = keys_by_name(stack)["Work"]["id"]
    choose(browser, sel, work_id)
    models = "document.querySelector('[data-add-model-select]')"
    # the live half asks every saved credential; here each goes to the dead proxy,
    # which Windows answers slowly, so the list takes a while on this harness only
    browser.wait_for("[].some.call(%s.options, function(o){return o.value === 'claude-fixture-one';})"
                     % models, timeout=60)
    choose(browser, models, "claude-fixture-one")
    click(browser, "document.querySelector('[data-add-dialog] [data-add-save]')")
    browser.wait_for("document.querySelector('[data-add-dialog][open]') === null", timeout=15)
    added = [a for a in stack.roster()["agents"] if a.get("model") == "claude-fixture-one"]
    assert len(added) == 1 and added[0]["api_key"] == kh.GOOD_KEY, [a.get("id") for a in added]


def test_add_a_new_key_inside_add_a_model_needs_a_name_and_names_a_duplicate(browser, stack):
    open_keys(browser, stack)
    click(browser, visible_js("[data-add-model]"))
    browser.wait_for("document.querySelector('[data-add-dialog][open]') !== null", timeout=10)
    choose(browser, "document.querySelector('[data-add-provider]')", "anthropic")
    sel = "document.querySelector('[data-add-key-select]')"
    browser.wait_for("%s.options.length > 2" % sel, timeout=10)
    choose(browser, sel, "__new__")
    value = "document.querySelector('[data-add-key-value]')"
    name = "document.querySelector('[data-add-key-name]')"
    save = "document.querySelector('[data-add-key-save]')"
    note = "document.querySelector('[data-add-key-note]')"
    # a key already saved: named, selected, not saved twice
    click(browser, value)
    type_text(browser, kh.GOOD_KEY)
    click(browser, name)
    type_text(browser, "Dup")
    click(browser, save)
    browser.wait_for("(function(){var n=%s; return !!n && n.textContent.trim().length > 0;})()" % note, timeout=10)
    assert text_of(browser, note) == DUPLICATE % "Work"
    assert browser.eval("%s.value" % sel) == keys_by_name(stack)["Work"]["id"]
    assert "Dup" not in keys_by_name(stack)
    # a new key with no name: refused in words
    choose(browser, sel, "__new__")
    click(browser, value)
    type_text(browser, SECOND_NEW_KEY)
    click(browser, save)
    browser.wait_for("(function(){var n=%s; return /name/i.test(n.textContent);})()" % note, timeout=10)
    assert not [k for k in registry(stack) if k.get("api_key") == SECOND_NEW_KEY]
    click(browser, name)
    type_text(browser, "Second")
    click(browser, save)
    browser.wait_for("(function(){var s=%s; var o=s.options[s.selectedIndex];"
                     " return !!o && o.textContent === 'Second';})()" % sel, timeout=10)
    saved = [k for k in registry(stack) if k.get("api_key") == SECOND_NEW_KEY]
    assert len(saved) == 1 and saved[0]["name"] == "Second", saved
    assert browser.eval("%s.value" % value) == "", "the typed key stayed in the page"
    click(browser, "document.querySelector('[data-add-dialog] [data-add-cancel]')")
    assert not leaks(page_html_and_values(browser))


def open_menu(browser, name, press=click):
    press(browser, IN_ROW(name, "[data-key-menu]"))
    browser.wait_for("(function(){var m=%s; return !!m && !m.hidden;})()" % IN_ROW(name, "[data-key-menu-list]"),
                     timeout=5)


WATCH_BLANK = """(function(){
  window.__keysBlank = 0;
  var o = new MutationObserver(function(){
    if (!document.querySelector('#settings-modal [data-keys-surface] [data-key-row]')) window.__keysBlank++;
  });
  o.observe(document.getElementById('settings-modal'), {childList: true, subtree: true});
  window.__keysBlankStop = function(){ o.disconnect(); return window.__keysBlank; };
  return 1;
})()"""


def test_rename_asks_in_the_dialog_and_keeps_the_new_name(browser, stack):
    mine = seed_key(stack, name=unique("Rename me"))
    open_keys(browser, stack)
    browser.eval(WATCH_BLANK)
    open_menu(browser, mine["name"])
    click(browser, IN_ROW(mine["name"], "[data-key-rename]"))
    wait_dialog(browser)
    assert browser.eval("%s.value" % FIELD("name")) == mine["name"]
    new_name = unique("Home")
    browser.eval("(function(){var f=%s; f.select(); return 1;})()" % FIELD("name"))
    type_text(browser, new_name)
    enter(browser)
    wait_no_dialog(browser)
    browser.wait_for("%s !== null" % ROW(new_name), timeout=10)
    assert new_name in keys_by_name(stack) and mine["name"] not in keys_by_name(stack)
    # the list updates in place: it never went blank while it reloaded
    assert browser.eval("window.__keysBlankStop()") == 0, "the key list went blank during the reload"


def test_desktop_rename_to_a_taken_name_is_refused(browser, stack):
    """Minor 13: the desktop twin of the phone's taken-name rename."""
    mine = seed_key(stack, name=unique("Taken test"))
    open_keys(browser, stack)
    open_menu(browser, mine["name"])
    click(browser, IN_ROW(mine["name"], "[data-key-rename]"))
    wait_dialog(browser)
    select_field(browser, "name")
    type_text(browser, "Work")
    enter(browser)
    browser.wait_for("(function(){var d=%s; return !!d && /already called Work/.test(d.innerText);})()" % DLG,
                     timeout=10)
    assert browser.eval("%s.getAttribute('aria-invalid')" % FIELD("name")) == "true"
    assert mine["name"] in keys_by_name(stack), "a taken name renamed the key"
    assert text_of(browser, CONFIRM) == "Rename" and browser.eval("%s.disabled" % CONFIRM) is False
    esc(browser)
    wait_no_dialog(browser)
    assert mine["name"] in keys_by_name(stack)


def test_remove_goes_through_the_dialog_and_esc_keeps_the_key(browser, stack):
    mine = seed_key(stack, name=unique("Travel"))
    model = seed_model(stack, mine)
    open_keys(browser, stack)
    open_menu(browser, mine["name"])
    click(browser, IN_ROW(mine["name"], "[data-key-remove]"))
    wait_dialog(browser)
    d = json.loads(browser.eval("(function(){var d=%s; var t=document.getElementById(d.getAttribute("
                                "'aria-labelledby')); var c=d.querySelector('[data-dialog-consequence]');"
                                "return JSON.stringify({theme:d.getAttribute('data-set-dialog'),"
                                " title:t?t.textContent.trim():'', lost:c?c.textContent.trim():''});})()" % DLG))
    assert d["theme"] == "danger" and mine["name"] in d["title"], d
    assert model["name"] in d["lost"], d
    esc(browser)
    wait_no_dialog(browser)
    assert agents_holding(stack, mine["raw"]) == [model["id"]], "Esc removed the key"
    open_menu(browser, mine["name"])
    click(browser, IN_ROW(mine["name"], "[data-key-remove]"))
    wait_dialog(browser)
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("%s === null" % ROW(mine["name"]), timeout=10)
    assert agents_holding(stack, mine["raw"]) == []
    assert not [k for k in registry(stack) if k.get("api_key") == mine["raw"]]
    assert mine["name"] not in keys_by_name(stack)


# ------------------------------------------------------------------ phone

def test_phone_shows_one_heading_and_the_plain_line(browser, stack):
    open_phone(browser, stack, "model-providers")
    wait_rows(browser, 3)
    words = json.loads(browser.eval(OWN_TEXTS))
    assert sum(1 for w in words if w.lower() == "api keys") == 1, [w for w in words if "key" in w.lower()]
    assert sum(1 for w in words if w == PLAIN_LINE) == 1, [w for w in words if "key" in w.lower()]
    add = visible_js("[data-add-key]")
    h = browser.eval("%s.getBoundingClientRect().height" % add)
    assert h >= 44, "Add a key is %s px tall" % h
    check = IN_ROW("Work", "[data-key-check]")
    assert browser.eval("%s.getBoundingClientRect().height" % check) >= 44


def test_phone_add_a_key_by_touch(browser, stack):
    open_phone(browser, stack, "model-providers")
    wait_rows(browser, 3)
    open_add_key(browser, press=tap)
    type_text(browser, kh.OPENAI_KEY[:-4] + "zz99")
    browser.wait_for("%s.value === 'openai'" % FIELD("provider"), timeout=5)
    tap(browser, FIELD("name"))
    type_text(browser, "Phone key")
    tap(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("%s !== null" % ROW("Phone key"), timeout=10)
    btn = IN_ROW("Phone key", "[data-key-check]")
    tap(browser, btn)
    result = IN_ROW("Phone key", "[data-key-result]")
    browser.wait_for("(function(){var n=%s; return !!n && n.textContent.trim().length > 0"
                     " && n.getAttribute('data-ok') !== null;})()" % result, timeout=30)
    words = text_of(browser, result)
    # nothing leaves this PC: a key no model uses is checked at the provider's
    # own address, which the test's dead proxy stands in front of
    assert words.startswith("Could not reach the provider"), words


# ------------------------------- every key action, on the phone as on the desk
# (LA 2026-09-27: desktop and phone change together -- each action below is
# performed at 390x844 as well as 1280x800; the desktop halves are above.)

def dialog_words(browser):
    return browser.eval("(function(){var d=%s; return d ? d.innerText.replace(/\\s+/g,' ') : '';})()" % DLG)


def select_field(browser, name):
    browser.eval("(function(){var f=%s; f.focus(); f.select(); return 1;})()" % FIELD(name))


def open_phone_keys(browser, server, at_least=3):
    open_phone(browser, server, "model-providers")
    wait_rows(browser, at_least)


def test_phone_check_key_says_why_by_touch(browser, stack):
    open_phone_keys(browser, stack)
    ok, words = run_check(browser, "Work", press=tap)
    assert ok == "1" and "model list" in words.lower(), words
    ok, words = run_check(browser, "Old laptop", press=tap)
    assert ok == "0" and words.startswith("This key is not valid"), words
    ok, words = run_check(browser, "Personal", press=tap)
    assert ok == "0" and words.startswith("This account has no credits"), words
    # the reason fits the phone: nothing wider than the screen
    wide = browser.eval("(function(){var r=%s; return r ? Math.round(r.getBoundingClientRect().right) : -1;})()"
                        % IN_ROW("Personal", "[data-key-result]"))
    assert 0 < wide <= 390, "the reason runs off the phone (%s px)" % wide
    assert not leaks(page_html_and_values(browser))


def test_replace_keeps_the_name_and_moves_the_models(browser, stack):
    mine = seed_key(stack, name=unique("Old laptop"), marker="BADKEY")
    holders = sorted([seed_model(stack, mine)["id"], seed_model(stack, mine)["id"]])
    assert agents_holding(stack, mine["raw"]) == holders
    open_keys(browser, stack)
    open_menu(browser, mine["name"])
    click(browser, IN_ROW(mine["name"], "[data-key-replace]"))
    wait_dialog(browser)
    assert browser.eval("%s.type" % FIELD("api_key")) == "password"
    link = "(function(){var d=%s; return d ? d.querySelector('[data-dialog-link]') : null;})()" % DLG
    assert text_of(browser, link) == "Where to get a key from Anthropic", text_of(browser, link)
    # nothing pasted: the field says so, nothing changes
    click(browser, CONFIRM)
    browser.wait_for("%s.getAttribute('aria-invalid') === 'true'" % FIELD("api_key"), timeout=5)
    # a key already saved under another name: named on the key field, not saved twice
    click(browser, FIELD("api_key"))
    type_text(browser, kh.GOOD_KEY)
    click(browser, CONFIRM)
    browser.wait_for("(function(){var d=%s; return !!d && d.innerText.indexOf(%s) !== -1;})()"
                     % (DLG, json.dumps(DUPLICATE % "Work")), timeout=10)
    assert browser.eval("%s.getAttribute('aria-invalid')" % FIELD("api_key")) == "true"
    assert agents_holding(stack, mine["raw"]) == holders, "the duplicate replaced the key"
    # the new key: the name stays and every model moves with it
    select_field(browser, "api_key")
    type_text(browser, REPLACED_KEY)
    click(browser, CONFIRM)
    wait_no_dialog(browser)
    assert agents_holding(stack, REPLACED_KEY) == holders
    assert agents_holding(stack, mine["raw"]) == []
    assert mine["name"] in keys_by_name(stack)
    browser.wait_for("%s !== null" % ROW(mine["name"]), timeout=10)
    ok, words = run_check(browser, mine["name"])
    assert ok == "1", words


def test_phone_rename_by_touch_and_a_taken_name_is_refused(browser, stack):
    mine = seed_key(stack, name=unique("Home"))
    open_phone_keys(browser, stack)
    open_menu(browser, mine["name"], press=tap)
    tap(browser, IN_ROW(mine["name"], "[data-key-rename]"))
    wait_dialog(browser)
    select_field(browser, "name")
    type_text(browser, "Work")
    tap(browser, CONFIRM)
    browser.wait_for("(function(){var d=%s; return !!d && /already called Work/.test(d.innerText);})()" % DLG,
                     timeout=10)
    assert mine["name"] in keys_by_name(stack), "a taken name renamed the key"
    # the button is ready again and says so -- not "Renaming..." after the answer came
    assert text_of(browser, CONFIRM) == "Rename", text_of(browser, CONFIRM)
    assert browser.eval("%s.disabled" % CONFIRM) is False
    new_name = unique("Home phone")
    select_field(browser, "name")
    type_text(browser, new_name)
    tap(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("%s !== null" % ROW(new_name), timeout=10)
    names = keys_by_name(stack)
    assert new_name in names and mine["name"] not in names, sorted(names)


def test_phone_replace_by_touch(browser, stack):
    mine = seed_key(stack, name=unique("Phone replace"), marker="NOCREDIT")
    holders = [seed_model(stack, mine)["id"]]
    open_phone_keys(browser, stack)
    open_menu(browser, mine["name"], press=tap)
    tap(browser, IN_ROW(mine["name"], "[data-key-replace]"))
    wait_dialog(browser)
    # the dialog fits the phone
    box = json.loads(browser.eval("(function(){var r=%s.getBoundingClientRect();"
                                  " return JSON.stringify({l:r.left, r:r.right});})()" % DLG))
    assert box["l"] >= 0 and box["r"] <= 390, box
    tap(browser, FIELD("api_key"))
    type_text(browser, PHONE_REPLACED_KEY)
    tap(browser, CONFIRM)
    wait_no_dialog(browser)
    assert agents_holding(stack, PHONE_REPLACED_KEY) == holders
    browser.wait_for("%s !== null" % ROW(mine["name"]), timeout=10)
    ok, words = run_check(browser, mine["name"], press=tap)
    assert ok == "1", words


def test_phone_remove_by_touch_asks_first_and_cancel_keeps_it(browser, stack):
    mine = seed_key(stack, name=unique("Phone remove"))
    open_phone_keys(browser, stack)
    open_menu(browser, mine["name"], press=tap)
    tap(browser, IN_ROW(mine["name"], "[data-key-remove]"))
    wait_dialog(browser)
    assert browser.eval("%s.getAttribute('data-set-dialog')" % DLG) == "danger"
    assert "No model uses this key" in dialog_words(browser), dialog_words(browser)
    tap(browser, CANCEL)
    wait_no_dialog(browser)
    assert mine["name"] in keys_by_name(stack), "Cancel removed the key"
    open_menu(browser, mine["name"], press=tap)
    tap(browser, IN_ROW(mine["name"], "[data-key-remove]"))
    wait_dialog(browser)
    tap(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("%s === null" % ROW(mine["name"]), timeout=10)
    assert mine["name"] not in keys_by_name(stack)
    assert not [k for k in registry(stack) if k.get("api_key") == mine["raw"]]


BLOCK_KEYS = ["*/api/agents/keys", "*/api/agents/keys?*"]


def _cannot_load_then_try_again(browser, stack, phone):
    browser.send("Network.enable")
    browser.send("Network.setBlockedURLs", {"urls": BLOCK_KEYS})
    try:
        if phone:
            open_phone(browser, stack, "model-providers")
        else:
            open_desktop(browser, stack, "model-providers")
        err = visible_js("[data-keys-error]")
        browser.wait_for("%s !== null" % err, timeout=25)
        words = text_of(browser, err)
        assert words.startswith("Could not load your keys.") and "try again" in words.lower(), words
        assert browser.eval("document.querySelectorAll('[data-key-row]').length") == 0
    finally:
        browser.send("Network.setBlockedURLs", {"urls": []})
    (tap if phone else click)(browser, visible_js("[data-keys-retry]"))
    wait_rows(browser, 3)
    assert browser.eval("%s === null" % visible_js("[data-keys-error]"))


def test_keys_that_cannot_load_say_so_and_try_again_works(browser, stack):
    _cannot_load_then_try_again(browser, stack, phone=False)


def test_phone_keys_that_cannot_load_say_so_and_try_again_works(browser, stack):
    _cannot_load_then_try_again(browser, stack, phone=True)


@pytest.fixture(scope="module")
def empty_stack():
    s = kh.Stack(agents_fn=lambda provider_base, dead: []).start()
    try:
        yield s
    finally:
        s.stop()


def _empty_state_shows(browser):
    box = visible_js("[data-keys-surface] [data-empty-state]")
    browser.wait_for("%s !== null" % box, timeout=25)
    words = text_of(browser, box)
    assert words.startswith("No API keys yet.") and "Add a key" in words, words
    assert text_of(browser, visible_js("[data-keys-count]")) == "0 keys"
    assert browser.eval("%s !== null" % visible_js("[data-add-key]"))


def test_empty_pc_shows_the_empty_state_and_adds_the_first_key(browser, empty_stack):
    clear_keys(empty_stack)
    open_desktop(browser, empty_stack, "model-providers")
    _empty_state_shows(browser)
    open_add_key(browser)
    type_text(browser, FIRST_KEY)
    click(browser, FIELD("name"))
    type_text(browser, "First")
    enter(browser)
    wait_no_dialog(browser)
    browser.wait_for("%s !== null" % ROW("First"), timeout=10)
    assert browser.eval("%s === null" % visible_js("[data-keys-surface] [data-empty-state]"))
    assert text_of(browser, visible_js("[data-keys-count]")) == "1 key"
    assert not leaks(page_html_and_values(browser))


def test_phone_removing_the_last_key_shows_the_empty_state_then_add_by_touch(browser, empty_stack):
    clear_keys(empty_stack)
    only = seed_key(empty_stack, name=unique("Only key"))
    open_phone_keys(browser, empty_stack, at_least=1)
    open_menu(browser, only["name"], press=tap)
    tap(browser, IN_ROW(only["name"], "[data-key-remove]"))
    wait_dialog(browser)
    tap(browser, CONFIRM)
    wait_no_dialog(browser)
    _empty_state_shows(browser)
    # the last key left: focus is on "Add a key" (blocking 2)
    browser.wait_for("document.activeElement === %s" % visible_js("[data-add-key]"), timeout=5)
    open_add_key(browser, press=tap)
    type_text(browser, PHONE_FIRST_KEY)
    tap(browser, FIELD("name"))
    type_text(browser, "Phone first")
    tap(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("%s !== null" % ROW("Phone first"), timeout=10)
    assert browser.eval("%s === null" % visible_js("[data-keys-surface] [data-empty-state]"))
    assert not leaks(page_html_and_values(browser))


# ------------------- review fixes (addendum 4), each at 1280x800 AND 390x844

SIZES = ["desktop", "phone"]
GONE = "That key was changed in another window. The list is up to date now."
NOTE = visible_js("[data-keys-note]")


def open_at(browser, server, size, at_least=3):
    """Open the keys page at one size; the press that size uses."""
    if size == "phone":
        open_phone(browser, server, "model-providers")
    else:
        open_desktop(browser, server, "model-providers")
    wait_rows(browser, at_least)
    return tap if size == "phone" else click


def page_ids(browser):
    return sorted(json.loads(browser.eval(
        "JSON.stringify([].filter.call(document.querySelectorAll('[data-key-row]'), function(r){"
        "return r.getClientRects().length;}).map(function(r){return r.getAttribute('data-key-row');}))")))


def server_ids(stack):
    return sorted(k["id"] for k in json.loads(stack.http("GET", "/api/agents/keys")[1])["keys"])


def row_id(browser, name):
    return browser.eval("(function(){var r=%s; return r ? r.getAttribute('data-key-row') : null;})()" % ROW(name))


def wait_gone_said(browser, stack):
    """Blocking 1 (b): the dialog is closed (never Retry-forever), the list
    is the server's list again, and the status line says why."""
    wait_no_dialog(browser)
    browser.wait_for("(function(){var n=%s; return !!n && !n.hidden && n.textContent.trim() === %s;})()"
                     % (NOTE, json.dumps(GONE)), timeout=15)
    browser.wait_for("JSON.stringify(%s) === JSON.stringify(%s)" % (
        "[].filter.call(document.querySelectorAll('[data-key-row]'), function(r){return r.getClientRects().length;})"
        ".map(function(r){return r.getAttribute('data-key-row');}).sort()", json.dumps(server_ids(stack))),
        timeout=15)


@pytest.mark.parametrize("size", SIZES)
def test_key_actions_on_a_key_another_window_changed(browser, stack, size):
    """Blocking 1 (b): another window (here, a plain HTTP client) removes one
    key and replaces another while this page shows it -- for the three menu
    actions, while that action's dialog is already open (coming back to the
    window re-loads the list, so the stale moment is the open dialog) -- and
    this page then tries Rename, Replace, Remove and Check key on them."""
    ks = [seed_key(stack, name=unique("Elsewhere")) for _ in range(4)]
    press = open_at(browser, stack, size)
    for k in ks:
        browser.wait_for("%s !== null" % ROW(k["name"]), timeout=10)
    # 1. removed elsewhere -> Rename here
    open_menu(browser, ks[0]["name"], press=press)
    press(browser, IN_ROW(ks[0]["name"], "[data-key-rename]"))
    wait_dialog(browser)
    assert stack.http("POST", "/api/agents/keys/remove", {"id": ks[0]["id"]})[0] == 200
    select_field(browser, "name")
    type_text(browser, unique("Renamed"))
    press(browser, CONFIRM)
    wait_gone_said(browser, stack)
    assert browser.eval("%s === null" % ROW(ks[0]["name"]))
    # 2. replaced elsewhere -> Replace here (the row still has the old key's id)
    assert row_id(browser, ks[1]["name"]) == ks[1]["id"]
    open_menu(browser, ks[1]["name"], press=press)
    press(browser, IN_ROW(ks[1]["name"], "[data-key-replace]"))
    wait_dialog(browser)
    fresh = seed_raw()
    assert stack.http("POST", "/api/agents/keys/replace", {"id": ks[1]["id"], "api_key": fresh})[0] == 200
    press(browser, FIELD("api_key"))
    type_text(browser, seed_raw())
    press(browser, CONFIRM)
    wait_gone_said(browser, stack)
    assert row_id(browser, ks[1]["name"]) != ks[1]["id"], "the row still names the old key"
    assert keys_by_name(stack)[ks[1]["name"]]["id"] == row_id(browser, ks[1]["name"])
    assert agents_holding(stack, fresh) == [] and ks[1]["name"] in keys_by_name(stack)
    # 3. removed elsewhere -> Remove here
    open_menu(browser, ks[2]["name"], press=press)
    press(browser, IN_ROW(ks[2]["name"], "[data-key-remove]"))
    wait_dialog(browser)
    assert stack.http("POST", "/api/agents/keys/remove", {"id": ks[2]["id"]})[0] == 200
    press(browser, CONFIRM)
    wait_gone_said(browser, stack)
    assert browser.eval("%s === null" % ROW(ks[2]["name"]))
    # 4. replaced elsewhere -> Check key here (the window already has focus, so
    # nothing re-loads the list before the press)
    assert stack.http("POST", "/api/agents/keys/replace", {"id": ks[3]["id"], "api_key": seed_raw()})[0] == 200
    press(browser, IN_ROW(ks[3]["name"], "[data-key-check]"))
    wait_gone_said(browser, stack)
    assert row_id(browser, ks[3]["name"]) != ks[3]["id"]
    assert text_of(browser, IN_ROW(ks[3]["name"], "[data-key-check]")) == "Check key", "left busy"


class OtherTab:
    """A second tab of the SAME browser (same profile, so the same
    BroadcastChannel), driven over its own DevTools socket. new_window: a
    second WINDOW instead, which stays visible beside this one (a hidden tab
    is scheduled late by the browser on a busy machine: tens of seconds,
    measured -- see test_a_key_added_inside_add_a_model...)."""

    def __init__(self, browser, new_window=False):
        import urllib.request
        import websocket
        with open(os.path.join(browser.profile, "DevToolsActivePort"), "r", encoding="utf-8") as handle:
            port = int(handle.readline().strip())
        self.browser = browser
        self.own = browser.send("Target.getTargetInfo")["targetInfo"]["targetId"]
        made = {"url": "about:blank"}
        if new_window:
            made["newWindow"] = True
        self.target = browser.send("Target.createTarget", made)["targetId"]
        with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port, timeout=5) as resp:
            url = [t["webSocketDebuggerUrl"] for t in json.loads(resp.read().decode("utf-8"))
                   if t.get("id") == self.target][0]
        tab = Chrome.__new__(Chrome)
        tab.ws = websocket.create_connection(url, timeout=30, suppress_origin=True)
        tab.timeout = 30.0
        tab._id = 0
        tab.send("Page.enable")
        tab.send("Runtime.enable")
        self.tab = tab

    def close(self):
        try:
            self.tab.ws.close()
        finally:
            self.browser.send("Target.closeTarget", {"targetId": self.target})
            self.browser.send("Target.activateTarget", {"targetId": self.own})


def away_and_back(browser):
    """The person switches to another tab and back: this page is hidden,
    then shown again (visibilitychange; a headless browser has no window
    focus to lose, so the focus half is not exercised here)."""
    own = browser.send("Target.getTargetInfo")["targetInfo"]["targetId"]
    other = browser.send("Target.createTarget", {"url": "about:blank"})["targetId"]
    browser.wait_for("document.visibilityState === 'hidden'", timeout=5)
    browser.send("Target.activateTarget", {"targetId": own})
    browser.send("Target.closeTarget", {"targetId": other})
    browser.wait_for("document.visibilityState === 'visible'", timeout=5)


@pytest.mark.parametrize("size", SIZES)
def test_another_tab_or_the_phone_adds_a_key_and_this_page_shows_it(browser, stack, size):
    """Blocking 1 (a): a key saved by the phone (a plain HTTP client) shows
    when this page is shown again; a key added in another tab of this browser
    shows at once, through the BroadcastChannel, while this tab is hidden."""
    open_at(browser, stack, size)
    phone_key = seed_key(stack, name=unique("From the phone"))
    time.sleep(1.0)
    assert browser.eval("%s === null" % ROW(phone_key["name"])), "the list re-loaded with no event"
    away_and_back(browser)
    browser.wait_for("%s !== null" % ROW(phone_key["name"]), timeout=10)
    other = OtherTab(browser)
    try:
        open_desktop(other.tab, stack, "model-providers")
        wait_rows(other.tab, 3)
        assert browser.eval("document.visibilityState") == "hidden"
        open_add_key(other.tab)
        raw = seed_raw()
        type_text(other.tab, raw)
        click(other.tab, FIELD("name"))
        tab_name = unique("From the other tab")
        type_text(other.tab, tab_name)
        enter(other.tab)
        wait_no_dialog(other.tab)
        # this tab is still hidden: the channel, not a visibility change, brought it
        browser.wait_for("%s !== null" % ROW(tab_name), timeout=15)
        assert browser.eval("document.visibilityState") == "hidden"
        assert not leaks(page_html_and_values(other.tab))
    finally:
        other.close()
    assert page_ids(browser) == server_ids(stack)


@pytest.mark.parametrize("size", SIZES)
def test_coming_back_to_the_page_disturbs_nothing_when_nothing_changed(browser, stack, size):
    """Found on this attempt: the re-load on focus / visibility repainted the
    list every time, closing a menu the person had open. A background re-load
    now leaves the screen alone when the list is unchanged, and keeps the list
    (no error box) when the list cannot be read just then."""
    mine = seed_key(stack, name=unique("Stay open"))
    press = open_at(browser, stack, size)
    open_menu(browser, mine["name"], press=press)
    browser.eval("(function(){window.__keysRow = %s; return 1;})()" % ROW(mine["name"]))
    away_and_back(browser)
    time.sleep(1.0)
    assert browser.eval("window.__keysRow === %s" % ROW(mine["name"])), "the list was repainted for nothing"
    assert browser.eval("%s.hidden" % IN_ROW(mine["name"], "[data-key-menu-list]")) is False, "the menu closed"
    esc(browser)
    browser.send("Network.enable")
    browser.send("Network.setBlockedURLs", {"urls": BLOCK_KEYS})
    try:
        away_and_back(browser)
        time.sleep(1.5)
        assert browser.eval("%s === null" % visible_js("[data-keys-error]")), "a background miss showed the error"
        assert browser.eval("%s !== null" % ROW(mine["name"]))
    finally:
        browser.send("Network.setBlockedURLs", {"urls": []})


@pytest.mark.parametrize("size", SIZES)
def test_focus_returns_to_the_keys_menu_button_after_a_dialog(browser, stack, size):
    """Blocking 2: Cancel or Esc on Rename, Replace or Remove puts focus back
    on that key's "..."; a finished Remove moves it to the next row."""
    first = seed_key(stack, name=unique("Focus"))
    after = seed_key(stack, name=unique("Focus next"))
    press = open_at(browser, stack, size)
    menu = IN_ROW(first["name"], "[data-key-menu]")
    for item in ("data-key-rename", "data-key-replace", "data-key-remove"):
        for leave in ("esc", "cancel"):
            open_menu(browser, first["name"], press=press)
            press(browser, IN_ROW(first["name"], "[%s]" % item))
            wait_dialog(browser)
            if leave == "esc":
                esc(browser)
            else:
                press(browser, CANCEL)
            wait_no_dialog(browser)
            browser.wait_for("document.activeElement === %s" % menu, timeout=5)
            assert first["name"] in keys_by_name(stack), (item, leave)
    open_menu(browser, first["name"], press=press)
    press(browser, IN_ROW(first["name"], "[data-key-remove]"))
    wait_dialog(browser)
    press(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("%s === null" % ROW(first["name"]), timeout=10)
    browser.wait_for("document.activeElement === %s" % ROW(after["name"]), timeout=5)


@pytest.mark.parametrize("size", SIZES)
def test_removing_the_last_row_focuses_the_one_before(browser, empty_stack, size):
    """Blocking 2: no next row -> the previous row; no row -> "Add a key"."""
    clear_keys(empty_stack)
    one = seed_key(empty_stack, name=unique("Upper"))
    two = seed_key(empty_stack, name=unique("Lower"))
    press = open_at(browser, empty_stack, size, at_least=2)
    for gone, then in ((two, ROW(one["name"])), (one, visible_js("[data-add-key]"))):
        open_menu(browser, gone["name"], press=press)
        press(browser, IN_ROW(gone["name"], "[data-key-remove]"))
        wait_dialog(browser)
        press(browser, CONFIRM)
        wait_no_dialog(browser)
        browser.wait_for("%s === null" % ROW(gone["name"]), timeout=10)
        browser.wait_for("document.activeElement === %s" % then, timeout=5)


def arrow(browser, name, vk):
    key(browser, name, name, vk)


@pytest.mark.parametrize("size", SIZES)
def test_the_keys_menu_works_from_the_keyboard(browser, stack, size):
    """Minor 9: Up / Down move (and wrap), Home / End jump, Esc returns focus
    to "...", Tab closes the menu and moves on."""
    mine = seed_key(stack, name=unique("Keyboard"))
    press = open_at(browser, stack, size)
    menu_btn = IN_ROW(mine["name"], "[data-key-menu]")
    items = IN_ROW(mine["name"], "[data-key-menu-list]")

    def focused():
        return browser.eval("(function(){var a=document.activeElement; return a && a.getAttribute('role') === "
                            "'menuitem' ? a.textContent.trim() : (a === %s ? '...' : (a ? a.tagName : ''));})()"
                            % menu_btn)
    open_menu(browser, mine["name"], press=press)
    assert focused() == "Rename"
    for name, vk, want in (("ArrowDown", 40, "Replace key"), ("ArrowDown", 40, "Remove"),
                           ("ArrowDown", 40, "Rename"), ("ArrowUp", 38, "Remove"),
                           ("Home", 36, "Rename"), ("End", 35, "Remove"), ("ArrowUp", 38, "Replace key")):
        arrow(browser, name, vk)
        assert focused() == want, (name, focused(), want)
    esc(browser)
    assert browser.eval("%s.hidden" % items) is True
    assert focused() == "...", focused()
    assert browser.eval("document.querySelector('#settings-modal:not(.hidden), #hr-phone-sheet') !== null")
    open_menu(browser, mine["name"], press=press)
    key(browser, "Tab", "Tab", 9)
    assert browser.eval("%s.hidden" % items) is True
    now = browser.eval("(function(){var a=document.activeElement; return a ? (a.getAttribute('data-key-row') ||"
                       " a.getAttribute('aria-label') || a.textContent || a.tagName).trim() : '';})()")
    assert now not in ("", "BODY", "Rename", "Replace key", "Remove"), now
    assert browser.eval("document.activeElement !== document.body")


def dialog_error(browser):
    return browser.eval("(function(){var d=%s; var e=d && d.querySelector('[data-dialog-error]');"
                        " return e && !e.hidden ? e.textContent.trim() : '';})()" % DLG)


@pytest.mark.parametrize("size", SIZES)
def test_replace_puts_only_a_key_problem_on_the_key_field(browser, stack, size):
    """Minor 3: a refusal of what was pasted (409, 400) is on the key field;
    any other failure is the dialog's own error with Retry, and Retry works."""
    mine = seed_key(stack, name=unique("Replace errors"))
    press = open_at(browser, stack, size)
    open_menu(browser, mine["name"], press=press)
    press(browser, IN_ROW(mine["name"], "[data-key-replace]"))
    wait_dialog(browser)
    press(browser, FIELD("api_key"))
    type_text(browser, kh.GOOD_KEY)           # already saved: 409
    press(browser, CONFIRM)
    browser.wait_for("%s.getAttribute('aria-invalid') === 'true'" % FIELD("api_key"), timeout=10)
    assert dialog_error(browser) == "", dialog_error(browser)
    fresh = seed_raw()
    browser.send("Network.enable")
    browser.send("Network.setBlockedURLs", {"urls": ["*/api/agents/keys/replace"]})
    try:
        select_field(browser, "api_key")
        type_text(browser, fresh)
        press(browser, CONFIRM)
        browser.wait_for("(function(){var d=%s; var e=d && d.querySelector('[data-dialog-error]');"
                         " return !!e && !e.hidden;})()" % DLG, timeout=10)
        assert "did not answer" in dialog_error(browser), dialog_error(browser)
        assert browser.eval("%s.getAttribute('aria-invalid')" % FIELD("api_key")) is None
        assert text_of(browser, CONFIRM) == "Retry"
    finally:
        browser.send("Network.setBlockedURLs", {"urls": []})
    press(browser, CONFIRM)
    wait_no_dialog(browser)
    assert agents_holding(stack, fresh) == [] and keys_by_name(stack)[mine["name"]]["id"] != mine["id"]


@pytest.mark.parametrize("size", SIZES)
def test_replace_refuses_a_key_from_another_provider(browser, stack, size):
    """Minor 5: a pasted key whose prefix is another provider's is refused on
    the field and never sent; an unrecognised prefix is allowed."""
    mine = seed_key(stack, name=unique("Wrong provider"))
    press = open_at(browser, stack, size)
    open_menu(browser, mine["name"], press=press)
    press(browser, IN_ROW(mine["name"], "[data-key-replace]"))
    wait_dialog(browser)
    press(browser, FIELD("api_key"))
    type_text(browser, seed_raw(prefix="sk-proj-"))
    press(browser, CONFIRM)
    browser.wait_for("%s.getAttribute('aria-invalid') === 'true'" % FIELD("api_key"), timeout=10)
    words = dialog_words(browser)
    assert "This looks like an OpenAI key; this entry is for Anthropic." in words, words
    assert keys_by_name(stack)[mine["name"]]["id"] == mine["id"], "the other provider's key was saved"
    unknown = seed_raw(prefix="sk-")      # a plain "sk-": no one provider's prefix
    select_field(browser, "api_key")
    type_text(browser, unknown)
    press(browser, CONFIRM)
    wait_no_dialog(browser)
    assert keys_by_name(stack)[mine["name"]]["id"] != mine["id"]


@pytest.mark.parametrize("size", SIZES)
def test_an_azure_key_is_named_by_the_server(browser, stack, size):
    """Minor 7: the row, the Check key line and the Remove message say the
    server's provider name ("Azure OpenAI"), never the id azure_openai."""
    import uuid
    raw = uuid.uuid4().hex   # Azure's own key shape: 32 hex characters
    SEEDED.append(raw)
    name = unique("Azure model")
    status, body = stack.http("POST", "/api/agents/manage", {"action": "add", "agent": {
        "id": "azure-%d" % _SEEDS[0], "name": name, "provider": "openai", "model": "gpt-5.5",
        "api_key": raw, "base_url": "https://fixture-resource.openai.azure.com/openai/v1",
        "enabled": True, "identity_profile_id": "shared-default", "parameters": {}}})
    assert status == 200, body[:200]
    key_name = [k["name"] for k in json.loads(stack.http("GET", "/api/agents/keys")[1])["keys"]
                if name in k["agent_names"]][0]
    press = open_at(browser, stack, size)
    meta = text_of(browser, IN_ROW(key_name, "[data-key-meta]"))
    assert meta.startswith("Azure OpenAI") and "azure_openai" not in meta, meta
    title = browser.eval("%s.getAttribute('title')" % IN_ROW(key_name, "[data-key-check]"))
    assert title == "Checks the key with Azure OpenAI and refreshes the model list.", title
    open_menu(browser, key_name, press=press)
    press(browser, IN_ROW(key_name, "[data-key-remove]"))
    wait_dialog(browser)
    words = dialog_words(browser)
    assert "until you add a new Azure OpenAI key" in words and "azure_openai" not in words, words
    press(browser, CANCEL)
    wait_no_dialog(browser)


@pytest.mark.parametrize("size", SIZES)
def test_a_newer_check_elsewhere_wins_over_the_one_remembered_here(browser, stack, size):
    """Minor 10: this page checked a key (Working); later another window
    checked it again and the server kept a newer answer (could not reach).
    When the list re-loads in place, the newer answer shows."""
    mine = seed_key(stack, name=unique("Checked twice"))
    model = seed_model(stack, mine)
    sibling = seed_key(stack, name=unique("Sibling"))
    press = open_at(browser, stack, size)
    ok, words = run_check(browser, mine["name"], press=press)
    assert ok == "1", words
    assert stack.http("POST", "/api/agents/manage", {"action": "update", "agent_id": model["id"],
                                                      "agent": {"base_url": stack.dead}})[0] == 200
    answer = json.loads(stack.http("POST", "/api/agents/keys/check", {"id": mine["id"]})[1])
    assert answer["ok"] is False and answer["kind"] == "network", answer
    # a re-load in place: renaming another key here
    open_menu(browser, sibling["name"], press=press)
    press(browser, IN_ROW(sibling["name"], "[data-key-rename]"))
    wait_dialog(browser)
    select_field(browser, "name")
    renamed = unique("Sibling renamed")
    type_text(browser, renamed)
    press(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("%s !== null" % ROW(renamed), timeout=10)
    assert text_of(browser, IN_ROW(mine["name"], "[data-key-status]")) == "Could not check"
    shown = text_of(browser, IN_ROW(mine["name"], "[data-key-result]")) + " " + text_of(
        browser, IN_ROW(mine["name"], "[data-key-help]"))
    assert "accepted" not in shown and "Could not reach" in shown, shown
    # and after the person comes back to the tab (the other re-load path)
    away_and_back(browser)
    time.sleep(0.8)
    assert text_of(browser, IN_ROW(mine["name"], "[data-key-status]")) == "Could not check"


def link_lines(browser):
    """How many lines the open dialog's "Where to get a key" link text wraps to."""
    return browser.eval("(function(){var a=document.querySelector('#modal-root [data-dialog-link]');"
                        "if(!a) return 0; var r=document.createRange(); r.selectNodeContents(a);"
                        "var tops={}; [].forEach.call(r.getClientRects(), function(x){"
                        "if(x.width>0) tops[Math.round(x.top)]=1;}); return Object.keys(tops).length;})()")


def test_phone_every_tappable_key_control_is_44_px(browser, stack):
    """Minor 8: every control a thumb can reach on the keys page -- the list
    with a menu open, the error state's Try again, and the Add a key dialog
    with its "Where to get a key" link -- is at least 44 x 44 px, and that
    link reads on one line at phone width."""
    seed_key(stack, name=unique("Tap size"))
    open_phone_keys(browser, stack)
    measure = ("JSON.stringify([].filter.call(document.querySelectorAll(%s), function(n){"
               "return n.getClientRects().length;}).map(function(n){var r=n.getBoundingClientRect();"
               "return {what:(n.getAttribute('aria-label')||n.textContent||n.tagName).trim().slice(0,40),"
               " w:Math.round(r.width), h:Math.round(r.height)};}))")
    tappable = "button, a[href], input, select, textarea, [role=menuitem], [tabindex='0']"
    scope_list = ", ".join("[data-keys-surface] " + t.strip() for t in tappable.split(","))
    first = browser.eval("document.querySelector('[data-key-row] [data-key-name]').textContent.trim()")
    open_menu(browser, first, press=tap)
    small, seen = [], 0
    for c in json.loads(browser.eval(measure % json.dumps(scope_list))):
        seen += 1
        if c["w"] < 44 or c["h"] < 44:
            small.append(c)
    esc(browser)
    open_add_key(browser, press=tap)
    scope_dialog = ", ".join("#modal-root [data-set-dialog] " + t.strip() for t in tappable.split(","))
    dialog = json.loads(browser.eval(measure % json.dumps(scope_dialog)))
    assert any(c["what"].startswith("Where to get") for c in dialog), [c["what"] for c in dialog]
    assert link_lines(browser) == 1, text_of(browser, "document.querySelector('#modal-root [data-dialog-link]')")
    for c in dialog:
        seen += 1
        if c["h"] < 44 or c["w"] < 44:
            small.append(c)
    esc(browser)
    wait_no_dialog(browser)
    # attempt 5 minor 7: each menu dialog too -- Replace with its Show and its link
    for item, must in (("[data-key-rename]", None), ("[data-key-replace]", "Where to get"),
                       ("[data-key-remove]", None)):
        open_menu(browser, first, press=tap)
        tap(browser, IN_ROW(first, item))
        wait_dialog(browser)
        dialog = json.loads(browser.eval(measure % json.dumps(scope_dialog)))
        whats = [c["what"] for c in dialog]
        assert len(dialog) >= 2, (item, whats)
        if must:
            assert any(w.startswith(must) for w in whats) and any(w.startswith("Show") for w in whats), (item, whats)
            assert link_lines(browser) == 1, (item, whats)
        for c in dialog:
            seen += 1
            if c["h"] < 44 or c["w"] < 44:
                small.append(dict(c, dialog=item))
        esc(browser)
        wait_no_dialog(browser)
    browser.send("Network.enable")
    browser.send("Network.setBlockedURLs", {"urls": BLOCK_KEYS})
    try:
        open_phone(browser, stack, "model-providers")
        browser.wait_for("%s !== null" % visible_js("[data-keys-error]"), timeout=25)
        for c in json.loads(browser.eval(measure % json.dumps(scope_list))):
            seen += 1
            if c["w"] < 44 or c["h"] < 44:
                small.append(c)
    finally:
        browser.send("Network.setBlockedURLs", {"urls": []})
    print("measured %d tappable controls" % seen)
    assert seen >= 20, seen
    assert small == [], small


def test_the_page_never_received_a_saved_key(browser, stack):
    """Every response body the Settings page read in this file's browser
    session (the recorder is installed before any page script runs)."""
    open_keys(browser, stack)
    click(browser, IN_ROW("Work", "[data-key-check]"))
    time.sleep(1.5)
    sections = json.loads(browser.eval("JSON.stringify(window.SettingsCatalog.SECTION_IDS)"))
    assert len(sections) > 8, sections
    for section in sections + ["model-providers"]:   # every section the page has
        browser.eval("window.settingsModal.open({section: %s}); 1" % json.dumps(section))
        time.sleep(0.8)
    time.sleep(1.5)
    bodies = json.loads(browser.eval("JSON.stringify(window.__keysRec.bodies)"))
    # the recorder saw the keys list (positive control: it records what the page read)
    listed = [b for b in bodies if "/api/agents/keys" in b["url"]]
    assert listed and "Old laptop" in listed[-1]["body"], [b["url"] for b in bodies][:40]
    found = {b["url"]: leaks(b["body"]) for b in bodies if leaks(b["body"])}
    assert found == {}, found
    print("read %d response bodies from %d urls" % (len(bodies), len({b['url'] for b in bodies})))


def test_no_page_errors(browser, stack):
    assert PAGE_ERRORS == [], PAGE_ERRORS


@pytest.mark.parametrize("size", SIZES)
def test_the_add_dialog_promises_only_what_the_row_shows(browser, stack, size):
    """Found on this attempt's captures: Add a key said "only its last four
    characters are shown again", but a short key now shows two or none
    (preview hides at least 16). The words must hold for every key."""
    import uuid
    short = "sk-ant-" + uuid.uuid4().hex[:9]      # 16 characters
    SEEDED.append(short)
    name = unique("Short")
    press = open_at(browser, stack, size)
    open_add_key(browser, press=press)
    words = browser.eval("%s.innerText" % DLG)
    assert "at most its last four characters" in words, words
    type_text(browser, short)
    browser.wait_for("%s.value === 'anthropic'" % FIELD("provider"), timeout=5)
    press(browser, FIELD("name"))
    type_text(browser, name)
    press(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("%s !== null" % ROW(name), timeout=10)
    meta = text_of(browser, IN_ROW(name, "[data-key-meta]"))
    shown = [part for part in meta.split(" \u00b7 ") if "..." in part]
    assert shown and len(shown[0].replace("...", "")) <= 4, meta
    assert short[-4:] not in meta and short[:10] not in meta, meta


@pytest.mark.parametrize("size", SIZES)
def test_a_server_error_on_replace_is_the_dialogs_error_with_retry(browser, stack, size):
    """Minor 3, the case the 409 / no-answer test leaves out: the server
    answers 500 with no field. The real server cannot be made to fail on
    purpose, so the page's own fetch answers 500 for the replace route once;
    everything above the transport is the shipping code."""
    mine = seed_key(stack, name=unique("Server error"))
    press = open_at(browser, stack, size)
    browser.eval("""(function(){var real=window.fetch; window.__fail500=1;
        window.fetch=function(url, opts){
            if (window.__fail500 && String(url).indexOf('/api/agents/keys/replace') !== -1) {
                window.__fail500 = 0;
                return Promise.resolve(new Response(JSON.stringify({error:'HyperRelay hit a problem saving that.'}),
                    {status: 500, headers: {'Content-Type': 'application/json'}}));
            }
            return real.apply(this, arguments);
        }; return 1;})()""")
    open_menu(browser, mine["name"], press=press)
    press(browser, IN_ROW(mine["name"], "[data-key-replace]"))
    wait_dialog(browser)
    fresh = seed_raw()
    press(browser, FIELD("api_key"))
    type_text(browser, fresh)
    press(browser, CONFIRM)
    browser.wait_for("(function(){var d=%s; var e=d && d.querySelector('[data-dialog-error]');"
                     " return !!e && !e.hidden;})()" % DLG, timeout=10)
    assert "hit a problem" in dialog_error(browser), dialog_error(browser)
    assert browser.eval("%s.getAttribute('aria-invalid')" % FIELD("api_key")) is None
    assert text_of(browser, CONFIRM) == "Retry"
    press(browser, CONFIRM)
    wait_no_dialog(browser)
    assert keys_by_name(stack)[mine["name"]]["id"] != mine["id"]



# ------------------------------------------------ settingslift S4 attempt 5

# Everything that re-loads the key list other than another tab's message: once
# this is installed, a window that shows a new key with nothing recorded here
# was brought it by the channel.
WAKE_PROBE = """(function(){
  var w = window.__wake = [];
  window.addEventListener('focus', function () { w.push('focus'); });
  window.addEventListener('pageshow', function () { w.push('pageshow'); });
  document.addEventListener('visibilitychange', function () { w.push('visibility ' + document.visibilityState); });
  window.addEventListener('hr:keys-changed', function () { w.push('this window changed a key'); });
  window.addEventListener('hr:models-changed', function () { w.push('this window changed a model'); });
  return 1; })()"""


@pytest.mark.parametrize("size", SIZES)
def test_a_key_added_inside_add_a_model_reaches_this_list_and_other_tabs(browser, stack, size):
    """Blocking B: a key saved in Add a model's "Add a new key" -- and the
    model then cancelled -- shows in this tab's key list and, through the
    channel, in another window of this browser, which hears no focus, no
    visibility change and no key change of its own meanwhile (WAKE_PROBE), so
    only the channel can have brought it.

    The other window is visible on purpose (attempt 7): as a HIDDEN tab it was
    red in 8 of 12 runs on a loaded PC -- the browser ran the hidden tab's
    message, its key-list request and its timers tens of seconds late, even
    with Chrome's background throttling switched off. A hidden tab's re-load
    needing no timer is the node test "a hidden tab whose timers the browser
    holds back still re-loads..."; the channel INTO a hidden tab is also
    test_another_tab_or_the_phone_adds_a_key_and_this_page_shows_it."""
    other = OtherTab(browser, new_window=True)
    try:
        open_desktop(other.tab, stack, "model-providers")
        wait_rows(other.tab, 3)
        browser.send("Target.activateTarget", {"targetId": other.own})
        browser.wait_for("document.visibilityState === 'visible'", timeout=5)
        press = open_at(browser, stack, size)
        other.tab.eval(WAKE_PROBE)
        press(browser, visible_js("[data-add-model]"))
        browser.wait_for("document.querySelector('[data-add-dialog][open]') !== null", timeout=10)
        choose(browser, "document.querySelector('[data-add-provider]')", "anthropic")
        sel = "document.querySelector('[data-add-key-select]')"
        browser.wait_for("%s.options.length > 1" % sel, timeout=10)
        choose(browser, sel, "__new__")
        press(browser, "document.querySelector('[data-add-key-value]')")
        type_text(browser, seed_raw())
        press(browser, "document.querySelector('[data-add-key-name]')")
        name = unique("From Add a model")
        type_text(browser, name)
        press(browser, "document.querySelector('[data-add-key-save]')")
        browser.wait_for("(function(){var s=%s; var o=s.options[s.selectedIndex];"
                         " return !!o && o.textContent === %s;})()" % (sel, json.dumps(name)), timeout=10)
        press(browser, "document.querySelector('[data-add-dialog] [data-add-cancel]')")
        browser.wait_for("document.querySelector('[data-add-dialog][open]') === null", timeout=10)
        assert name in keys_by_name(stack)
        # this tab: the list shows it without any focus or visibility change
        browser.wait_for("%s !== null" % ROW(name), timeout=10)
        # the other window: the channel, and nothing else, brought it
        other.tab.wait_for("%s !== null" % ROW(name), timeout=15)
        assert other.tab.eval("JSON.stringify(window.__wake)") == "[]", other.tab.eval("JSON.stringify(window.__wake)")
        assert not leaks(page_html_and_values(browser)) and not leaks(page_html_and_values(other.tab))
    finally:
        other.close()


@pytest.mark.parametrize("size", SIZES)
def test_a_menu_open_when_the_list_repaints_lets_go_of_the_keyboard(browser, stack, size):
    """Minor 1: a menu is open when another window changes the list and it
    re-loads. The menu goes with its rows, focus lands on the new "..." of
    the same key, and the old menu's key handling is gone: Home in a text
    field moves the caret, and one Esc closes the dialog."""
    mine = seed_key(stack, name=unique("Menu open"))
    press = open_at(browser, stack, size)
    open_menu(browser, mine["name"], press=press)
    browser.eval("(function(){window.__oldMenu = %s; return 1;})()" % IN_ROW(mine["name"], "[data-key-menu-list]"))
    elsewhere = seed_key(stack, name=unique("Added elsewhere"))
    browser.eval("window.dispatchEvent(new Event('focus'))")   # the window regains focus
    browser.wait_for("%s !== null" % ROW(elsewhere["name"]), timeout=10)
    assert browser.eval("window.__oldMenu.isConnected") is False
    assert browser.eval("document.activeElement === %s" % IN_ROW(mine["name"], "[data-key-menu]")), \
        browser.eval("document.activeElement && document.activeElement.outerHTML.slice(0, 120)")
    open_add_key(browser, press=press)
    press(browser, FIELD("name"))
    type_text(browser, "bc")
    key(browser, "Home", "Home", 36)
    type_text(browser, "a")
    assert browser.eval("%s.value" % FIELD("name")) == "abc", "Home was swallowed by a menu that is gone"
    esc(browser)
    wait_no_dialog(browser, timeout=5)


@pytest.mark.parametrize("size", SIZES)
def test_a_key_gone_while_a_dialog_is_open_leaves_focus_in_the_dialog(browser, stack, size):
    """Minor 3: Check key runs on a slow provider; meanwhile another window
    removes the key and the person opens Add a key. The 404 re-loads the list
    and says so, but focus stays in the open dialog."""
    slow = seed_key(stack, name=unique("Slow check"), marker="SLOW")
    seed_model(stack, slow)
    press = open_at(browser, stack, size)
    press(browser, IN_ROW(slow["name"], "[data-key-check]"))
    browser.wait_for("%s.disabled" % IN_ROW(slow["name"], "[data-key-check]"), timeout=5)
    assert stack.http("POST", "/api/agents/keys/remove", {"id": slow["id"]})[0] == 200
    open_add_key(browser, press=press)
    press(browser, FIELD("name"))
    type_text(browser, "Na")
    browser.wait_for("(function(){var n=%s; return !!n && n.textContent.trim() === %s;})()"
                     % (NOTE, json.dumps(GONE)), timeout=15)
    browser.wait_for("%s === null" % ROW(slow["name"]), timeout=10)
    # not merely inside the dialog (its focus trap pulls a stolen focus back
    # to its first field): still in the field the person was typing in
    assert browser.eval("document.activeElement === %s" % FIELD("name")), \
        browser.eval("document.activeElement && document.activeElement.outerHTML.slice(0, 120)")
    type_text(browser, "me")
    assert browser.eval("%s.value" % FIELD("name")) == "Name"
    esc(browser)
    wait_no_dialog(browser)


@pytest.mark.parametrize("size", SIZES)
def test_focus_after_remove_is_found_by_the_keys_id(browser, stack, size):
    """Minor 4: the page shows ... Z, A, B ...; another window removes Z;
    the person removes A here. Focus goes to B (the key after A), not to
    whatever now sits at A's old place."""
    z = seed_key(stack, name=unique("Zed"))
    a = seed_key(stack, name=unique("Ay"))
    b = seed_key(stack, name=unique("Bee"))
    seed_key(stack, name=unique("Cee"))
    press = open_at(browser, stack, size)
    # the first real input gives the window focus, which re-loads the list;
    # spend it on the count line, then let the page's own re-loads settle
    press(browser, visible_js("[data-keys-count]"))
    time.sleep(1.5)
    assert stack.http("POST", "/api/agents/keys/remove", {"id": z["id"]})[0] == 200
    assert browser.eval("%s !== null" % ROW(z["name"])), "the page already re-loaded; nothing is tested"
    open_menu(browser, a["name"], press=press)
    press(browser, IN_ROW(a["name"], "[data-key-remove]"))
    wait_dialog(browser)
    press(browser, CONFIRM)
    wait_no_dialog(browser)
    browser.wait_for("%s === null && %s === null" % (ROW(a["name"]), ROW(z["name"])), timeout=10)
    browser.wait_for("document.activeElement === %s" % ROW(b["name"]), timeout=5)


@pytest.mark.parametrize("size", SIZES)
def test_the_window_focus_event_reloads_the_list(browser, stack, size):
    """Minor 5: the focus listener itself (a headless window cannot lose real
    focus, so the event is dispatched)."""
    open_at(browser, stack, size)
    late = seed_key(stack, name=unique("Seen on focus"))
    time.sleep(0.6)
    assert browser.eval("%s === null" % ROW(late["name"])), "the list re-loaded with no event"
    browser.eval("window.dispatchEvent(new Event('focus'))")
    browser.wait_for("%s !== null" % ROW(late["name"]), timeout=10)
    assert page_ids(browser) == server_ids(stack)


@pytest.mark.parametrize("size", SIZES)
def test_a_browser_with_no_broadcast_channel_still_works(browser, stack, size):
    """Minor 5: the no-channel branch. BroadcastChannel is deleted before any
    page script runs; adding a key works with no page error, and a key added
    elsewhere shows when the page is shown again."""
    ident = browser.send("Page.addScriptToEvaluateOnNewDocument",
                         {"source": "delete window.BroadcastChannel;"})["identifier"]
    try:
        press = open_at(browser, stack, size)
        assert browser.eval("typeof window.BroadcastChannel") == "undefined"
        open_add_key(browser, press=press)
        type_text(browser, seed_raw())
        press(browser, FIELD("name"))
        name = unique("No channel")
        type_text(browser, name)
        press(browser, CONFIRM)
        wait_no_dialog(browser)
        browser.wait_for("%s !== null" % ROW(name), timeout=10)
        later = seed_key(stack, name=unique("No channel, elsewhere"))
        away_and_back(browser)
        browser.wait_for("%s !== null" % ROW(later["name"]), timeout=10)
    finally:
        browser.send("Page.removeScriptToEvaluateOnNewDocument", {"identifier": ident})


def test_phone_key_dialog_sizes_stay_in_the_key_dialogs(browser, stack):
    """Minor 8: the phone's 44 px Show button and help link are the key
    dialogs' own. Another Settings dialog with the same parts (made through
    the page's own SettingsDialog.form) keeps its own sizes."""
    open_phone_keys(browser, stack)
    browser.eval("(function(){window.__other = window.SettingsDialog.form({title: 'Another setting',"
                 " confirmLabel: 'Save', fields: [{name: 'token', label: 'Token', type: 'password', reveal: true,"
                 " link: {href: 'https://example.invalid/', text: 'Where is it'}}]}); return 1;})()")
    wait_dialog(browser)
    sizes = json.loads(browser.eval(
        "(function(){var d=%s; var r=d.querySelector('.hr-set-dialog-reveal'), l=d.querySelector('.hr-set-dialog-link');"
        " return JSON.stringify({kind: d.getAttribute('data-set-dialog-kind'),"
        " revealMin: getComputedStyle(r).minHeight, linkDisplay: getComputedStyle(l).display,"
        " linkMin: getComputedStyle(l).minHeight});})()" % DLG))
    assert sizes["kind"] is None, sizes
    assert sizes["revealMin"] != "44px" and sizes["linkMin"] != "44px", sizes
    assert sizes["linkDisplay"] == "inline-block", sizes
    esc(browser)
    wait_no_dialog(browser)
    first = browser.eval("document.querySelector('[data-key-row] [data-key-name]').textContent.trim()")
    open_menu(browser, first, press=tap)
    tap(browser, IN_ROW(first, "[data-key-replace]"))
    wait_dialog(browser)
    keys_sizes = json.loads(browser.eval(
        "(function(){var d=%s; var r=d.querySelector('.hr-set-dialog-reveal');"
        " return JSON.stringify({kind: d.getAttribute('data-set-dialog-kind'),"
        " revealMin: getComputedStyle(r).minHeight});})()" % DLG))
    assert keys_sizes == {"kind": "keys", "revealMin": "44px"}, keys_sizes
    esc(browser)
    wait_no_dialog(browser)


# -- attempt 6 (addendum 6) ---------------------------------------------------

@pytest.mark.parametrize("how", ["remove", "replace"])
@pytest.mark.parametrize("size", SIZES)
def test_focus_moves_to_the_next_key_when_another_window_takes_the_focused_one(browser, stack, size, how):
    """Attempt 6 blocking 1: the person's focus is on a key's Check key;
    another window (a plain HTTP client) removes that key, or replaces it (a
    new id); this window regains focus and re-loads. Focus goes to the next
    surviving key of the list as it was shown -- never to the page body."""
    held = seed_key(stack, name=unique("Held"))
    after = seed_key(stack, name=unique("After it"))
    press = open_at(browser, stack, size)
    browser.wait_for("%s !== null" % ROW(after["name"]), timeout=10)
    # the first real input gives the window focus, which re-loads the list;
    # spend it on the count line, then let the page's own re-loads settle
    press(browser, visible_js("[data-keys-count]"))
    time.sleep(1.5)
    check = IN_ROW(held["name"], "[data-key-check]")
    browser.eval("%s.focus()" % check)
    assert browser.eval("document.activeElement === %s" % check)
    if how == "remove":
        assert stack.http("POST", "/api/agents/keys/remove", {"id": held["id"]})[0] == 200
    else:
        fresh = seed_raw()
        SEEDED.append(fresh)
        status, body = stack.http("POST", "/api/agents/keys/replace", {"id": held["id"], "api_key": fresh})
        assert status == 200, body[:200]
        assert json.loads(body)["key"]["id"] != held["id"], "a replace kept the id; nothing is tested"
    browser.eval("window.dispatchEvent(new Event('focus'))")
    browser.wait_for("document.querySelector(%s) === null" % json.dumps('[data-key-row="%s"]' % held["id"]),
                     timeout=10)
    browser.wait_for("document.activeElement === %s" % ROW(after["name"]), timeout=5)
    assert page_ids(browser) == server_ids(stack)


WAIT_WORDS = ("This Azure key cannot be checked until a model gives its Azure address. "
              "Add an Azure model that uses this key, then check it.")


def error_red(browser, name):
    """The page's error red, resolved inside the key's row (where the
    colour tokens apply); fails if it does not resolve to a colour."""
    red = browser.eval("(function(){var r=%s; var p=document.createElement('span');"
                       " p.style.color='var(--rose-300)'; r.appendChild(p); var c=getComputedStyle(p).color;"
                       " p.remove(); return c;})()" % ROW(name))
    plain = browser.eval("(function(){var r=%s; var p=document.createElement('span'); p.style.color='inherit';"
                         " r.appendChild(p); var c=getComputedStyle(p).color; p.remove(); return c;})()" % ROW(name))
    assert red and red != plain, (red, plain)
    return red


@pytest.mark.parametrize("size", SIZES)
def test_an_azure_key_waiting_for_its_address_is_a_neutral_state(browser, stack, size):
    """Attempt 6 fix 4: Check key on an Azure key no model gives an address
    says the next step, in the page's neutral colour and a neutral pill --
    not the error red -- and says the same after a reload."""
    import uuid
    raw = uuid.uuid4().hex   # Azure's own key shape: 32 hex characters
    azure = seed_key(stack, name=unique("Azure waiting"), provider="azure_openai", raw=raw)
    press = open_at(browser, stack, size)
    browser.wait_for("%s !== null" % ROW(azure["name"]), timeout=15)
    ok, words = run_check(browser, azure["name"], press=press)
    assert (ok, words) == ("wait", WAIT_WORDS), (ok, words)
    red = error_red(browser, azure["name"])
    result = IN_ROW(azure["name"], "[data-key-result]")
    assert browser.eval("getComputedStyle(%s).color" % result) != red, "the waiting line is the error red"
    status = IN_ROW(azure["name"], "[data-key-status]")
    assert browser.eval("%s.getAttribute('data-state')" % status) == "waiting"
    assert text_of(browser, status) == "Needs a model"
    # after a reload the row keeps the server's answer, still neutral
    open_at(browser, stack, size)
    browser.wait_for("%s !== null" % ROW(azure["name"]), timeout=15)
    help_line = IN_ROW(azure["name"], "[data-key-help]")
    assert text_of(browser, help_line) == WAIT_WORDS
    assert browser.eval("getComputedStyle(%s).color" % help_line) != red, "the kept line is the error red"
    assert browser.eval("%s.getAttribute('data-state')" % IN_ROW(azure["name"], "[data-key-status]")) == "waiting"


# ------------------------------------------ keyspolish (folded in, attempt 8)

# What Add a key promises about a saved key (api-keys-dialogs.js); the row may
# never show more of a key than this says.
PROMISE = ("Paste a key from your provider's website. It stays on this PC. Afterwards at most "
           "its last four characters are shown, after the provider's label if the key starts with one.")


def _keeps_the_promise(raw, shown, prefixes):
    """``shown`` is at most a recognised provider label, then "...", then at
    most the key's last four characters."""
    head, dots, tail = shown.partition("...")
    assert dots == "...", (raw[:3], shown)
    assert len(tail) <= 4 and raw.endswith(tail), shown
    matching = [p for p in prefixes if raw.startswith(p)]
    if head:
        assert head in matching, ("an unrecognised start of the key is shown", shown)
    if not matching:
        assert head == "", ("a key with no recognised label shows its first characters", shown)


def test_a_saved_key_shows_no_more_than_the_add_dialog_promises(stack):
    """keyspolish 1: preview() showed the FIRST four characters of a key with
    no recognised label (an Azure key: eight characters on screen) while Add
    a key promises at most the last four. Every key shape keeps the promise:
    labelled, unlabelled, very short, under eight characters -- in preview()
    and in every key the list sends."""
    import uuid
    sys.path.insert(0, REPO)
    from server import api_key_store as store
    prefixes = [row["prefix"] for row in store.KEY_PREFIXES]
    shapes = {
        "labelled (Anthropic)": "sk-ant-api03-" + uuid.uuid4().hex + uuid.uuid4().hex,
        "labelled (OpenAI project)": "sk-proj-" + uuid.uuid4().hex + uuid.uuid4().hex,
        "labelled (xAI)": "xai-" + uuid.uuid4().hex + uuid.uuid4().hex,
        "labelled (Google)": "AIza" + uuid.uuid4().hex[:31] + "_-Zq",
        "unlabelled (Azure, 32 hex)": uuid.uuid4().hex,
        "unlabelled (plain sk-, DeepSeek)": "sk-" + uuid.uuid4().hex,
        "unlabelled with dashes": "abcd-efgh-" + uuid.uuid4().hex,
        "very short (labelled)": "sk-ant-" + uuid.uuid4().hex[:11],
        "very short (unlabelled)": uuid.uuid4().hex[:19],
        "under eight characters": uuid.uuid4().hex[:7],
        "one character": "q",
    }
    for label, raw in shapes.items():
        shown = store.preview(raw)
        _keeps_the_promise(raw, shown, prefixes)
        assert len(raw) - len(shown.replace("...", "")) >= min(len(raw), store.PREVIEW_HIDDEN_MIN), (label, shown)
    azure = uuid.uuid4().hex
    assert store.preview(azure) == "..." + azure[-4:]
    # every key the list sends, whatever its shape
    seed_key(stack, name=unique("Azure promise"), provider="azure_openai", raw=uuid.uuid4().hex)
    seed_key(stack, name=unique("Plain sk promise"), provider="deepseek", raw="sk-" + uuid.uuid4().hex)
    status, body = stack.http("GET", "/api/agents/keys")
    assert status == 200, body[:200]
    data = json.loads(body)
    sent = [p["prefix"] for p in data["key_prefixes"]]
    assert sent == prefixes
    by_name = {k["name"]: k for k in data["keys"]}
    for k in data["keys"]:
        head = k["preview"].partition("...")[0]
        assert head == "" or head in prefixes, k["preview"]
        assert len(k["preview"].partition("...")[2]) <= 4, k["preview"]
    assert [k["preview"] for n, k in by_name.items() if n.startswith("Azure promise")][0].startswith("...")


def test_both_tutorials_name_every_key_state_and_what_needs_a_model_asks():
    """keyspolish 2: the in-app help and TUTORIAL.md list the key states; the
    "Needs a model" state was in neither. The states are read from the row's
    own statusOf(), so a state added later fails here until both name it."""
    src = open(os.path.join(REPO, "js", "components", "settings", "api-keys-row.js"), encoding="utf-8").read()
    body = src[src.index("function statusOf"):src.index("function el(")]
    states = re.findall(r"text: '([^']+)'", body)
    assert "Needs a model" in states and len(states) >= 5, states
    for rel in (os.path.join("skills", "hyperrelay-tutorial", "SKILL-rebuild.md"), "TUTORIAL.md"):
        text = " ".join(open(os.path.join(REPO, rel), encoding="utf-8").read().split())
        for state in states:
            assert "**%s**" % state in text, (rel, state)
        assert "add an azure model that uses" in text.lower(), (rel, "what to do next is not said")


@pytest.mark.parametrize("size", SIZES)
def test_every_key_row_shows_its_whole_details_line(browser, stack, size):
    """keyspolish 3: an Azure key waiting on a model (its long "Needs a
    model" help line under it) had its details line cut off. Every row's
    details and used-by lines show whole at both sizes: nothing clipped,
    nothing past the row. The Azure row shows only the last four of the key
    and the dialog says exactly what it promises."""
    import uuid
    raw = uuid.uuid4().hex   # Azure's own key shape: 32 hex characters
    azure = seed_key(stack, name=unique("Azure details line"), provider="azure_openai", raw=raw)
    press = open_at(browser, stack, size)
    browser.wait_for("%s !== null" % ROW(azure["name"]), timeout=15)
    ok, words = run_check(browser, azure["name"], press=press)
    assert (ok, words) == ("wait", WAIT_WORDS), (ok, words)
    cut = json.loads(browser.eval("""JSON.stringify((function(){
      var out = [];
      [].forEach.call(document.querySelectorAll('[data-key-row]'), function (r) {
        if (!r.getClientRects().length) return;
        var name = r.querySelector('[data-key-name]').textContent.trim();
        var main = r.querySelector('.hr-keys-main').getBoundingClientRect();
        ['[data-key-meta]', '.hr-keys-used'].forEach(function (sel) {
          var line = r.querySelector(sel);
          if (!line || !line.getClientRects().length) return;
          if (line.scrollWidth > line.clientWidth + 1) out.push(name + ' ' + sel + ' clipped');
          [].forEach.call(line.children.length ? line.children : [line], function (part) {
            var b = part.getBoundingClientRect();
            if (b.width && b.right > main.right + 1) out.push(name + ' ' + sel + ' past the row: ' + part.textContent);
          });
        });
      });
      return out; })())"""))
    assert cut == [], cut
    meta = text_of(browser, IN_ROW(azure["name"], "[data-key-meta]"))
    assert "..." + raw[-4:] in meta and raw[:4] not in meta, meta
    open_add_key(browser, press=press)
    assert PROMISE in " ".join(browser.eval("%s.innerText" % DLG).split())
    esc(browser)
    wait_no_dialog(browser, timeout=5)
    assert PAGE_ERRORS == [], PAGE_ERRORS
