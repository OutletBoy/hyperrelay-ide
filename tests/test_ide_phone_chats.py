"""pf4 phonelayout-chats -- switch chats in one tap at 390x844.

Plan: docs/PLANS/done/ide-phone/2026-09-18-pf4-phonelayout-chats-switch-in-one-tap.md

The switcher is a strip above the composer, wired to the existing chat-list
(window.availableChats / switchChat / createNewChat). A Files-sheet entry
would be two taps from the chat screen and is not this slice.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402

PHONE = (390, 844)
DESKTOP = (1280, 800)
TAP_MIN = 44
EXISTING_MARKER = "PF4-EXISTING-CHAT-MARKER-a7c2"

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")


def _chats_dir_from_log(server):
    text = open(server.log_path, encoding="utf-8", errors="replace").read()
    for needle in ("Created isolated chat store: ", "Using existing chat store: "):
        if needle in text:
            return text.split(needle, 1)[1].split("\n", 1)[0].strip()
    raise AssertionError("server log did not name a chats dir")


def _seed_existing_chat(server):
    chats_dir = _chats_dir_from_log(server)
    os.makedirs(chats_dir, exist_ok=True)
    payload = [{
        "id": "pf4-existing-1",
        "role": "user",
        "sender": "User",
        "message": EXISTING_MARKER,
        "timestamp": "2026-09-18T00:00:00",
    }]
    with open(os.path.join(chats_dir, "default.json"), "w", encoding="utf-8") as handle:
        json.dump(payload, handle)


@pytest.fixture(scope="module")
def server():
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    instance = harness.Server(project)
    try:
        instance.start()
        _seed_existing_chat(instance)
        yield instance
    finally:
        instance.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)


@pytest.fixture(scope="module")
def browser():
    with Chrome() as chrome:
        yield chrome


def _load(browser, server, size, mobile=True):
    expect_phone = size[0] <= 600 or (mobile and size[0] <= 900)
    last_error = None
    for _attempt in range(2):
        try:
            browser.set_viewport(size[0], size[1], mobile=mobile)
            browser.navigate(server.url)
            browser.wait_for("window.PhoneShell !== undefined", timeout=45)
            browser.wait_for(
                "Array.isArray(window.availableChats) && window.availableChats.length > 0",
                timeout=45,
            )
            if expect_phone:
                browser.wait_for(
                    "document.querySelectorAll('#hr-chat-strip [data-chat-file]').length > 0",
                    timeout=45,
                )
            return browser
        except Exception as err:
            last_error = err
    raise last_error


def _rect(browser, selector):
    raw = browser.eval(
        "(function(){var n=document.querySelector(%s);"
        "return n ? JSON.stringify(n.getBoundingClientRect()) : null;})()" % json.dumps(selector)
    )
    return json.loads(raw) if raw else None


def _displayed(browser, selector):
    return browser.eval(
        "(function(){var n=document.querySelector(%s);"
        "if(!n) return false;"
        "var s=getComputedStyle(n);"
        "return s.display!=='none' && s.visibility!=='hidden' && s.opacity!=='0';})()"
        % json.dumps(selector)
    )


@pytest.fixture
def phone(browser, server):
    already = False
    try:
        already = bool(browser.eval(
            "document.body.getAttribute('data-shell')==='phone'"
            " && !!document.getElementById('hr-chat-strip')"
        ))
    except Exception:
        already = False
    if not already:
        _load(browser, server, PHONE)
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
    browser.eval("window.PhoneShell.show('chat')")
    return browser


def test_the_chat_strip_sits_above_the_composer_at_390x844(phone, browser):
    assert _displayed(browser, "#hr-chat-strip")
    strip = _rect(browser, "#hr-chat-strip")
    composer = _rect(browser, ".composer")
    bar = _rect(browser, "#hr-phone-bar")
    assert strip is not None, "#hr-chat-strip is missing"
    assert composer is not None
    assert strip["bottom"] <= composer["top"] + 1
    assert composer["bottom"] <= bar["top"] + 1
    assert strip["height"] >= TAP_MIN - 1, "strip is %s px tall" % strip["height"]


def test_the_chat_strip_is_reachable_without_opening_a_sheet(phone, browser):
    """One tap: the chips are on the chat screen. A Files-sheet detour is two."""
    assert browser.eval("document.body.getAttribute('data-tab')") == "chat"
    assert not browser.eval("document.body.hasAttribute('data-sheet')")
    assert _displayed(browser, "#hr-chat-strip")
    assert not _displayed(browser, "#hr-phone-sheet")


def test_the_chat_strip_lists_chats_from_the_existing_chat_list(phone, browser):
    chats = browser.eval("window.availableChats.slice()")
    assert chats, "chat-list did not publish availableChats"
    labels = browser.eval(
        """(function(){
          var nodes = document.querySelectorAll('#hr-chat-strip [data-chat-file]');
          return Array.prototype.map.call(nodes, function(n){
            return n.getAttribute('data-chat-file');
          });
        })()"""
    )
    assert labels == chats, "strip %r vs chat-list %r" % (labels, chats)


def test_the_chat_strip_is_not_shown_at_desktop_1280(browser, server):
    _load(browser, server, DESKTOP, mobile=False)
    assert browser.eval("document.body.getAttribute('data-shell')") != "phone"
    assert not _displayed(browser, "#hr-chat-strip")


def test_the_new_chat_button_lives_in_the_strip(phone, browser):
    """Same reach as the switcher: on the strip, on the chat screen, one tap."""
    assert not browser.eval("document.body.hasAttribute('data-sheet')")
    assert _displayed(browser, "#hr-chat-strip-new")
    assert not _displayed(browser, "#new-chat-btn")
    new_btn = _rect(browser, "#hr-chat-strip-new")
    strip = _rect(browser, "#hr-chat-strip")
    assert new_btn is not None, "#hr-chat-strip-new is missing"
    assert new_btn["height"] >= TAP_MIN - 1, "new-chat is %s px tall" % new_btn["height"]
    assert new_btn["top"] >= strip["top"] - 1
    assert new_btn["bottom"] <= strip["bottom"] + 1


def test_the_new_chat_button_creates_a_chat_without_a_prompt(phone, browser):
    before = browser.eval("window.availableChats.slice()")
    browser.eval("window.prompt = function(){ throw new Error('native prompt'); }")
    browser.eval("document.getElementById('hr-chat-strip-new').click()")
    browser.wait_for(
        "window.availableChats && window.availableChats.length > %d" % len(before),
        timeout=20,
    )
    after = browser.eval("window.availableChats.slice()")
    assert len(after) == len(before) + 1


def test_createNewChat_non_string_name_still_prompts(phone, browser):
    """Negative: drop the typeof===string operand and 0.trim() throws / 0 becomes a name."""
    browser.eval(
        "window.__prompted=false;"
        "window.prompt=function(){window.__prompted=true; return null;}"
    )
    browser.eval("window.createNewChat(0)")
    assert browser.eval("window.__prompted") is True


def test_createNewChat_whitespace_name_still_prompts(phone, browser):
    """Negative: drop the trim operand and '   ' becomes a chat name instead of prompting."""
    browser.eval(
        "window.__prompted=false;"
        "window.prompt=function(){window.__prompted=true; return null;}"
    )
    browser.eval("window.createNewChat('   ')")
    assert browser.eval("window.__prompted") is True


def test_the_current_chat_is_marked_in_the_strip(phone, browser):
    current = browser.eval("window.currentChat")
    assert current
    marked = browser.eval(
        """(function(){
          var n = document.querySelector('#hr-chat-strip [data-chat-file][aria-current="true"]');
          return n ? n.getAttribute('data-chat-file') : null;
        })()"""
    )
    assert marked == current, "marked %r vs currentChat %r" % (marked, current)
    others = browser.eval(
        """(function(cur){
          var nodes = document.querySelectorAll('#hr-chat-strip [data-chat-file]');
          return Array.prototype.filter.call(nodes, function(n){
            return n.getAttribute('data-chat-file') !== cur
              && n.getAttribute('aria-current') === 'true';
          }).length;
        })(%s)""" % json.dumps(current)
    )
    assert others == 0, "a non-current chip is also marked current"


def _pane_has(browser, text):
    return browser.eval(
        "document.getElementById('chat-history').textContent.indexOf(%s) !== -1"
        % json.dumps(text)
    )


def _click_chip(browser, filename):
    browser.eval(
        """(function(file){
          var nodes = document.querySelectorAll('#hr-chat-strip [data-chat-file]');
          for (var i = 0; i < nodes.length; i++) {
            if (nodes[i].getAttribute('data-chat-file') === file) {
              nodes[i].click();
              return;
            }
          }
          throw new Error('no chip for '+file);
        })(%s)""" % json.dumps(filename)
    )


def _show_existing_chat(browser):
    """Put default.json on screen with the seeded marker in the pane.

    The module-scoped Chrome keeps localStorage across tests. A prior
    createNewChat stores hr.lastChat as the empty new file, and a reload
    restores it. ChatManager.switchChat no-ops when the file is already
    current, so tapping the current chip would not load the marker.
    Drop the restore key, then switch (or force-poll if already there).
    """
    browser.eval("try { localStorage.removeItem('hr.lastChat'); } catch (e) {}")
    current = browser.eval("window.currentChat")
    if current != "default.json":
        _click_chip(browser, "default.json")
    else:
        browser.eval("window.pollHistory && window.pollHistory(true)")
    browser.wait_for(
        "window.currentChat === 'default.json' && "
        "document.getElementById('chat-history').textContent.indexOf(%s) !== -1"
        % json.dumps(EXISTING_MARKER),
        timeout=20,
    )


def test_create_switch_switch_back_shows_the_right_pane(phone, browser, server):
    """Done-test: create, switch to an existing chat, switch back. Pane content
    after EACH step, not just that a click fired. At 390x844, one tap, no sheet."""
    browser.eval("try { localStorage.removeItem('hr.lastChat'); } catch (e) {}")
    _load(browser, server, PHONE)
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
    browser.eval("window.PhoneShell.show('chat')")
    browser.eval("window.prompt = function(){ throw new Error('native prompt'); }")
    _show_existing_chat(browser)
    assert _pane_has(browser, EXISTING_MARKER), "seeded existing chat never appeared in the pane"
    assert not browser.eval("document.body.hasAttribute('data-sheet')")

    before = browser.eval("window.availableChats.slice()")
    assert "default.json" in before
    browser.eval("document.getElementById('hr-chat-strip-new').click()")
    browser.wait_for(
        "window.availableChats && window.availableChats.length > %d" % len(before),
        timeout=20,
    )
    after = browser.eval("window.availableChats.slice()")
    created = [name for name in after if name not in before]
    assert len(created) == 1, "create added %r" % created
    created = created[0]

    browser.wait_for(
        "document.getElementById('chat-history').textContent.indexOf(%s) === -1"
        % json.dumps(EXISTING_MARKER),
        timeout=20,
    )
    assert browser.eval("window.currentChat") == created
    assert not browser.eval("document.body.hasAttribute('data-sheet')")

    _click_chip(browser, "default.json")
    browser.wait_for(
        "document.getElementById('chat-history').textContent.indexOf(%s) !== -1"
        % json.dumps(EXISTING_MARKER),
        timeout=20,
    )
    assert browser.eval("window.currentChat") == "default.json"
    assert _pane_has(browser, EXISTING_MARKER)
    assert not browser.eval("document.body.hasAttribute('data-sheet')")

    _click_chip(browser, created)
    browser.wait_for(
        "document.getElementById('chat-history').textContent.indexOf(%s) === -1"
        % json.dumps(EXISTING_MARKER),
        timeout=20,
    )
    assert browser.eval("window.currentChat") == created
    assert not _pane_has(browser, EXISTING_MARKER)
    assert not browser.eval("document.body.hasAttribute('data-sheet')")
