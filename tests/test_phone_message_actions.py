"""PF-7 phonelayout-actions -- message actions visible on the phone.

Plan: docs/PLANS/done/ide-phone/2026-09-18-pf7-phonelayout-actions-message-actions-visible-on-phone.md

Done-tests (verbatim): at 390x844, tap the affordance on an assistant
message, the sheet lists the actions; tap Copy and the clipboard mock
receives the message text; tap Revert and the same revert path runs as
desktop (same confirmation, same effect).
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
ROW_TAP_MIN = 36
ASSISTANT_TEXT = "pf7 assistant body for copy"

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")


@pytest.fixture(scope="module")
def server():
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    instance = harness.Server(project)
    try:
        instance.start()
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
    browser.set_viewport(size[0], size[1], mobile=mobile)
    browser.navigate(server.url)
    browser.wait_for("window.PhoneShell !== undefined", timeout=45)
    browser.wait_for("document.getElementById('chat-history') !== null", timeout=45)
    if expect_phone:
        browser.wait_for("document.body.getAttribute('data-shell') === 'phone'", timeout=15)
    return browser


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


def _wait_selector(browser, selector, timeout=10.0):
    """True when the node exists. False when it never appears -- an assertion, not a CDP timeout."""
    import time
    deadline = time.time() + timeout
    js = "!!document.querySelector(%s)" % json.dumps(selector)
    while time.time() < deadline:
        try:
            if browser.eval(js):
                return True
        except Exception:
            pass
        time.sleep(0.05)
    return False


@pytest.fixture
def phone(browser, server):
    _load(browser, server, PHONE)
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
    browser.eval("window.PhoneShell.show('chat')")
    return browser


def _plant_assistant(browser, with_revert_card=True):
    """One user turn then one assistant turn, so Copy + Revert this change both exist.

    The assistant is a direct user-response (not a handoff), last AI, with a
    live file-diff card so kebabItemsFor includes 'revert'.
    """
    return browser.eval(
        """(function(text, withCard){
          var hist = document.getElementById('chat-history');
          if (!hist) return 'no-history';
          hist.innerHTML = '';
          var user = document.createElement('article');
          user.className = 'chat-turn chat-message user-msg';
          user.setAttribute('data-role', 'user');
          user.setAttribute('data-msg-id', 'pf7-user-1');
          var ub = document.createElement('div');
          ub.className = 'chat-body';
          ub.textContent = 'please edit the file';
          user.appendChild(ub);
          hist.appendChild(user);

          var turn = document.createElement('article');
          turn.className = 'chat-turn chat-message ai-msg';
          turn.setAttribute('data-role', 'assistant');
          turn.setAttribute('data-msg-id', 'pf7-assistant-1');
          var body = document.createElement('div');
          body.className = 'chat-body';
          body.textContent = text;
          turn.appendChild(body);
          if (withCard) {
            var card = document.createElement('div');
            card.className = 'file-diff-card fdc-root';
            turn.appendChild(card);
          }
          hist.appendChild(turn);
          if (window.MessageActions && window.HoverTray && window.HoverTray.buildTrayForTurn) {
            window.HoverTray.buildTrayForTurn(user);
            window.HoverTray.buildTrayForTurn(turn);
          }
          if (window.MessageActions && window.MessageActions.mountTurn) {
            window.MessageActions.mountTurn(user);
            window.MessageActions.mountTurn(turn);
          }
          return 'planted';
        })(%s, %s)""" % (json.dumps(ASSISTANT_TEXT), "true" if with_revert_card else "false")
    )


def test_every_message_has_a_visible_actions_row_at_390x844(phone, browser):
    """Addendum done-test: every row visible without hover, 36px+ targets, no wrap."""
    assert _plant_assistant(browser) == "planted"
    asst = '.chat-turn[data-role="assistant"]'
    user = '.chat-turn[data-role="user"]'
    asst_row = asst + " .hr-msg-actions"
    user_row = user + " .hr-msg-actions"
    assert _wait_selector(browser, asst_row, timeout=2.0), (
        "assistant message has no visible action row at phone width"
    )
    assert _wait_selector(browser, user_row, timeout=2.0), (
        "user message has no visible action row at phone width"
    )
    assert _displayed(browser, asst_row), "the phone action row is not visible without hover"
    assert _displayed(browser, user_row), "user message action row is not visible without hover"
    assert not _displayed(browser, asst + " .hr-msg-more"), (
        "the replaced 44px ... button is still visible on the phone"
    )
    btns = browser.eval(
        """(function(){
          var row = document.querySelector(%s);
          if (!row) return [];
          return Array.prototype.map.call(row.querySelectorAll('.hr-msg-action'), function (n) {
            var r = n.getBoundingClientRect();
            return { action: n.getAttribute('data-action'), w: r.width, h: r.height, t: r.top, b: r.bottom, l: r.left, rgt: r.right };
          });
        })()""" % json.dumps(asst_row)
    )
    assert btns, "phone row has no buttons"
    lefts = [b["l"] for b in btns]
    assert lefts == sorted(lefts), "phone row reordered: %s" % btns
    # Play is 44px (readaloud polarity g); the other targets stay 36px.
    # Center alignment shifts tops by 4px -- that is not a wrap.
    top_span = max(b["t"] for b in btns) - min(b["t"] for b in btns)
    assert top_span < 12, "phone row wrapped onto another line: %s" % btns
    turn = _rect(browser, asst)
    row = _rect(browser, asst_row)
    assert turn and row
    assert row["width"] <= turn["width"] + 1, "row width %s exceeds message width %s" % (
        row["width"], turn["width"]
    )
    for b in btns:
        assert b["w"] >= ROW_TAP_MIN - 1, "%s tap width is %s px" % (b["action"], b["w"])
        assert b["h"] >= ROW_TAP_MIN - 1, "%s tap height is %s px" % (b["action"], b["h"])
        assert b["rgt"] <= turn["right"] + 1, "%s overflowed the message" % b["action"]
    copy = [b for b in btns if b["action"] == "copy"][0]
    nxt = [b for b in btns if b["action"] != "copy"][0]
    gap = nxt["l"] - copy["rgt"]
    assert 11 <= gap <= 13, "phone row gap is %s px" % gap
    label = browser.eval(
        "document.querySelector(%s).getAttribute('aria-label')" % json.dumps(asst + ' .hr-msg-actions [data-action="copy"]')
    )
    assert label, "the copy affordance has no accessible name"


def test_desktop_at_1280_does_not_show_the_phone_actions_button(browser, server):
    """Negative of the phone-width operand: desktop keeps hover-row, not the always-visible phone row."""
    _load(browser, server, DESKTOP, mobile=False)
    assert browser.eval("document.body.getAttribute('data-shell')") != "phone"
    assert _plant_assistant(browser) == "planted"
    assert _wait_selector(browser, '.chat-turn[data-role="assistant"] .hr-msg-actions', timeout=2.0)
    assert not _displayed(browser, ".hr-msg-more")
    assert not _displayed(browser, '.chat-turn[data-role="assistant"] .hr-msg-actions'), (
        "desktop showed the phone always-visible row without hover"
    )


def _open_assistant_sheet(browser):
    assert _plant_assistant(browser) == "planted"
    selector = '.chat-turn[data-role="assistant"] .hr-msg-actions [data-action="more"]'
    assert _wait_selector(browser, selector, timeout=2.0)
    browser.eval(
        """(function(){
          window.__copied = [];
          if (navigator.clipboard) {
            navigator.clipboard.writeText = function (t) {
              window.__copied.push(t);
              return Promise.resolve();
            };
          } else {
            navigator.clipboard = {
              writeText: function (t) {
                window.__copied.push(t);
                return Promise.resolve();
              }
            };
          }
          window.__revertTurns = [];
          window.openRevertModalForTurn = function (turn) {
            window.__revertTurns.push(turn && turn.getAttribute('data-msg-id'));
            var note = document.createElement('div');
            note.setAttribute('data-testid', 'revert-confirm-spy');
            note.textContent = 'Revert confirmation (desktop path)';
            document.body.appendChild(note);
          };
        })()"""
    )
    browser.eval("document.querySelector(%s).click()" % json.dumps(selector))
    assert _wait_selector(browser, "#hr-msg-action-sheet", timeout=2.0), (
        "tapping More did not open the message action sheet"
    )
    browser.eval(
        """(function(){
          window.__copied = [];
          if (navigator.clipboard) {
            navigator.clipboard.writeText = function (t) {
              window.__copied.push(t);
              return Promise.resolve();
            };
          } else {
            navigator.clipboard = {
              writeText: function (t) {
                window.__copied.push(t);
                return Promise.resolve();
              }
            };
          }
          window.__revertTurns = [];
          window.openRevertModalForTurn = function (turn) {
            window.__revertTurns.push(turn && turn.getAttribute('data-msg-id'));
            var note = document.createElement('div');
            note.setAttribute('data-testid', 'revert-confirm-spy');
            note.textContent = 'Revert confirmation (desktop path)';
            document.body.appendChild(note);
          };
        })()"""
    )
    browser.eval("document.querySelector(%s).click()" % json.dumps(selector))
    assert _wait_selector(browser, "#hr-msg-action-sheet", timeout=2.0), (
        "tapping ... did not open the message action sheet"
    )


def test_tapping_the_affordance_opens_a_sheet_of_actions(phone, browser):
    """Decision 2 + done-test: tap More on an assistant message, the sheet lists the actions."""
    _open_assistant_sheet(browser)
    assert _displayed(browser, "#hr-msg-action-sheet")
    labels = browser.eval(
        """(function(){
          return Array.prototype.map.call(
            document.querySelectorAll('#hr-msg-action-sheet [data-action]'),
            function (n) { return n.textContent.trim(); }
          );
        })()"""
    )
    assert "Copy" in labels, "sheet labels: %s" % labels
    assert "Revert this change" in labels, "sheet labels: %s" % labels
    copy_rect = _rect(browser, '#hr-msg-action-sheet [data-action="copy"]')
    assert copy_rect and copy_rect["height"] >= TAP_MIN - 1


def test_tapping_copy_writes_the_message_text_to_the_clipboard(phone, browser):
    """Done-test: tap Copy and the clipboard mock receives the message text."""
    _open_assistant_sheet(browser)
    browser.eval("document.querySelector('#hr-msg-action-sheet [data-action=\"copy\"]').click()")
    copied = browser.eval("window.__copied")
    assert copied == [ASSISTANT_TEXT], "clipboard got %r" % (copied,)


def test_tapping_revert_runs_the_desktop_revert_path(phone, browser):
    """Done-test: tap Revert and the same revert path runs as desktop."""
    _open_assistant_sheet(browser)
    browser.eval(
        "document.querySelector('#hr-msg-action-sheet [data-action=\"revert\"]').click()"
    )
    called = browser.eval("window.__revertTurns")
    assert called == ["pf7-assistant-1"], "revert path got %r" % (called,)
    assert browser.eval("document.querySelector('[data-testid=\"revert-confirm-spy\"]')") is not None


def test_fork_on_the_row_calls_the_existing_preview_fork(phone, browser):
    """Decision 7: Fork uses kebab -> revertService.previewFork, not a new fork path."""
    assert _plant_assistant(browser) == "planted"
    selector = '.chat-turn[data-role="user"] .hr-msg-actions [data-action="fork"]'
    assert _wait_selector(browser, selector, timeout=2.0), "user row has no Fork button"
    browser.eval(
        """(function(){
          window.__forkIdx = [];
          window.revertService = window.revertService || {};
          window.revertService.previewFork = function (idx) {
            window.__forkIdx.push(idx);
          };
        })()"""
    )
    browser.eval("document.querySelector(%s).click()" % json.dumps(selector))
    called = browser.eval("window.__forkIdx")
    assert called == [0], "existing previewFork path got %r" % (called,)


def test_revert_is_absent_when_the_turn_has_no_revertable_work(phone, browser):
    """Negative of the hasRevertableWork operand on the Revert sheet item."""
    assert _plant_assistant(browser, with_revert_card=False) == "planted"
    selector = '.chat-turn[data-role="assistant"] .hr-msg-actions [data-action="more"]'
    assert _wait_selector(browser, selector, timeout=2.0)
    browser.eval("document.querySelector(%s).click()" % json.dumps(selector))
    assert _wait_selector(browser, "#hr-msg-action-sheet", timeout=2.0)
    assert browser.eval(
        "document.querySelector('#hr-msg-action-sheet [data-action=\"revert\"]')"
    ) is None
    assert browser.eval(
        "document.querySelector('#hr-msg-action-sheet [data-action=\"copy\"]')"
    ) is not None


def _force_hover(browser, selector, on=True):
    import time
    browser.send("DOM.enable")
    browser.send("CSS.enable")
    doc = browser.send("DOM.getDocument", {"depth": 0})
    node = browser.send(
        "DOM.querySelector",
        {"nodeId": doc["root"]["nodeId"], "selector": selector},
    )
    assert node.get("nodeId"), "no node for %s" % selector
    browser.send(
        "CSS.forcePseudoState",
        {"nodeId": node["nodeId"], "forcedPseudoClasses": ["hover"] if on else []},
    )
    if on:
        rect = _rect(browser, selector)
        if rect:
            browser.send(
                "Input.dispatchMouseEvent",
                {
                    "type": "mouseMoved",
                    "x": rect["x"] + min(24, max(rect["width"] / 2, 4)),
                    "y": rect["y"] + min(24, max(rect["height"] / 2, 4)),
                },
            )
    time.sleep(0.12)


def test_desktop_row_shows_only_for_the_hovered_message(browser, server):
    """Addendum done-test: 1280 hover pass -- row for the hovered message only."""
    _load(browser, server, DESKTOP, mobile=False)
    assert browser.eval("document.body.getAttribute('data-shell')") != "phone"
    assert _plant_assistant(browser) == "planted"
    user_row = '.chat-turn[data-role="user"] .hr-msg-actions'
    asst_row = '.chat-turn[data-role="assistant"] .hr-msg-actions'
    assert _wait_selector(browser, asst_row, timeout=2.0), (
        "assistant message has no shared action row at 1280"
    )
    assert _wait_selector(browser, user_row, timeout=2.0), (
        "user message has no shared action row at 1280"
    )
    assert not _displayed(browser, asst_row), "assistant row is visible without hover"
    assert not _displayed(browser, user_row), "user row is visible without hover"
    _force_hover(browser, '.chat-turn[data-role="assistant"]', True)
    assert _displayed(browser, asst_row), "hovered assistant row stayed hidden"
    assert not _displayed(browser, user_row), "unhovered user row appeared"


def test_desktop_row_buttons_are_28px_icon_only_with_8px_gap(browser, server):
    """Decision 5: 28px icon-only, tooltip, 8px gap, no box."""
    _load(browser, server, DESKTOP, mobile=False)
    assert _plant_assistant(browser) == "planted"
    asst = '.chat-turn[data-role="assistant"]'
    row_sel = asst + " .hr-msg-actions"
    assert _wait_selector(browser, row_sel, timeout=2.0)
    _force_hover(browser, asst, True)
    copy_sel = asst + ' .hr-msg-actions [data-action="copy"]'
    more_sel = asst + ' .hr-msg-actions [data-action="more"]'
    copy = _rect(browser, copy_sel)
    more = _rect(browser, more_sel)
    assert copy is not None and more is not None
    assert 27 <= copy["width"] <= 29, "copy width is %s" % copy["width"]
    assert 27 <= copy["height"] <= 29, "copy height is %s" % copy["height"]
    assert 27 <= more["width"] <= 29, "more width is %s" % more["width"]
    # Gap is between Copy and the next action in the row (Play once registered,
    # otherwise Revert). Measuring Copy-to-Revert would swallow the new button.
    gap = more["x"] - (copy["x"] + copy["width"])
    nxt = browser.eval(
        """(function(){
          var row = document.querySelector(%s);
          if (!row) return null;
          var btns = row.querySelectorAll('.hr-msg-action');
          if (btns.length < 2) return null;
          var a = btns[0].getBoundingClientRect();
          var b = btns[1].getBoundingClientRect();
          return { gap: b.x - (a.x + a.width), next: btns[1].getAttribute('data-action') };
        })()""" % json.dumps(asst + " .hr-msg-actions")
    )
    if nxt:
        gap = nxt["gap"]
    assert 7 <= gap <= 9, "row gap is %s px" % gap
    label = browser.eval(
        "document.querySelector(%s).getAttribute('title')" % json.dumps(copy_sel)
    )
    assert label == "Copy", "desktop copy has no tooltip, got %r" % (label,)
    text = browser.eval(
        "document.querySelector(%s).textContent.trim()" % json.dumps(copy_sel)
    )
    assert text == "", "desktop copy is not icon-only, text=%r" % (text,)
    box = browser.eval(
        """(function(){
          var n = document.querySelector(%s);
          var s = getComputedStyle(n);
          return { bg: s.backgroundColor, border: s.borderTopWidth };
        })()""" % json.dumps(row_sel)
    )
    assert box["border"] in ("0px", "0"), "row has a box border: %s" % box
    # transparent or fully-clear background -- no pill
    assert "0" in str(box["bg"]) or box["bg"] in ("transparent", "rgba(0, 0, 0, 0)"), (
        "row has a box background: %s" % box["bg"]
    )


def test_the_action_row_is_stable_and_clickable_while_the_chat_is_idle(server):
    """Regression (LA report 2026-09-18: 'the buttons are there but aren't working').

    mountTurn rebuilt the row on every scan, and the rebuild re-triggered the
    scan, so the row node was replaced every frame and a real click never
    landed. Both polarities: the node identity survives 300 ms of idle, and a
    REAL mouse press/release on Copy reaches the handler (data-state set).
    Fresh Chrome: the module-scoped session's Input.dispatchMouseEvent recv
    timed out after earlier tests in this file; isolation still does a real
    press.
    """
    import time
    with Chrome() as browser:
        _load(browser, server, DESKTOP, mobile=False)
        assert _plant_assistant(browser) == "planted"
        asst_row = '.chat-turn[data-role="assistant"] .hr-msg-actions'
        assert _wait_selector(browser, asst_row, timeout=2.0)
        browser.eval("window.__hrRowBefore = document.querySelector(%s)" % json.dumps(asst_row))
        browser.eval(
            "window.__hrMuts = 0; window.__hrMo = new MutationObserver(function(m){ window.__hrMuts += m.length; });"
            "window.__hrMo.observe(document.getElementById('chat-history'), {childList: true, subtree: true});"
        )
        time.sleep(0.3)
        muts = browser.eval("window.__hrMo.disconnect(); window.__hrMuts")
        same = browser.eval("document.querySelector(%s) === window.__hrRowBefore" % json.dumps(asst_row))
        assert same, "the action row node was replaced while the chat was idle"
        assert muts == 0, "chat-history mutated %s times in 300 ms with nothing happening" % muts

        _force_hover(browser, '.chat-turn[data-role="assistant"]', True)
        copy_btn = asst_row + ' .hr-msg-action[data-action="copy"]'
        rect = _rect(browser, copy_btn)
        assert rect and rect["width"] > 0, "no Copy button to click"
        x, y = rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2
        for kind in ("mousePressed", "mouseReleased"):
            browser.send("Input.dispatchMouseEvent",
                         {"type": kind, "x": x, "y": y, "button": "left", "clickCount": 1})
        deadline = time.time() + 2.0
        state = None
        while time.time() < deadline:
            state = browser.eval("(document.querySelector(%s) || {getAttribute: function(){return null;}}).getAttribute('data-state')" % json.dumps(copy_btn))
            if state:
                break
            time.sleep(0.05)
        assert state in ("success", "error"), "a real click on Copy never reached the handler (data-state=%r)" % state


def _plant_finished_stream(browser, leftover_streaming=True):
    """Production-shaped turns: .chat-rail, leftover data-streaming after finalize.

    Live desktop after a stream keeps data-streaming='true' on the rail even
    though the wave is gone. History replay does not. The 1280 pass has to
    catch that leftover, or it is still measuring the registry.
    """
    return browser.eval(
        """(function(text, leftover){
          var hist = document.getElementById('chat-history');
          if (!hist) return 'no-history';
          hist.innerHTML = '';
          function makeTurn(role, id, bodyText, withCard) {
            var turn = document.createElement('article');
            turn.className = 'chat-turn chat-message ' + (role === 'user' ? 'user-msg' : 'ai-msg');
            turn.setAttribute('data-role', role);
            turn.setAttribute('data-msg-id', id);
            var rail = document.createElement('div');
            rail.className = 'chat-rail';
            if (leftover) rail.setAttribute('data-streaming', 'true');
            var dot = document.createElement('span');
            dot.className = 'dot';
            rail.appendChild(dot);
            turn.appendChild(rail);
            var body = document.createElement('div');
            body.className = 'chat-body';
            body.textContent = bodyText;
            turn.appendChild(body);
            if (withCard) {
              var card = document.createElement('div');
              card.className = 'file-diff-card fdc-root';
              turn.appendChild(card);
            }
            hist.appendChild(turn);
            return turn;
          }
          makeTurn('user', 'parity-user-1', 'please edit the file', false);
          makeTurn('assistant', 'parity-assistant-1', text, true);
          if (window.MessageActions && window.MessageActions.mountTurn) {
            hist.querySelectorAll('.chat-turn').forEach(function (t) {
              window.MessageActions.mountTurn(t);
            });
          }
          return 'planted';
        })(%s, %s)""" % (json.dumps(ASSISTANT_TEXT), "true" if leftover_streaming else "false")
    )


def _registry_row_for_finished(browser, selector):
    """What rowActionsFor would return if the leftover streaming flag were gone."""
    return browser.eval(
        """(function(sel){
          var turn = document.querySelector(sel);
          if (!turn || !window.MessageActions) return [];
          var marked = Array.prototype.slice.call(turn.querySelectorAll('[data-streaming="true"]'));
          marked.forEach(function (n) { n.removeAttribute('data-streaming'); });
          var ids = window.MessageActions.rowActionsFor(turn);
          marked.forEach(function (n) { n.setAttribute('data-streaming', 'true'); });
          return ids;
        })(%s)""" % json.dumps(selector)
    )


def _rendered_row(browser, selector):
    return browser.eval(
        """(function(sel){
          var turn = document.querySelector(sel);
          if (!turn) return [];
          var row = turn.querySelector('.hr-msg-actions');
          if (!row) return [];
          return Array.prototype.map.call(row.querySelectorAll('.hr-msg-action[data-action]'), function (n) {
            return n.getAttribute('data-action');
          });
        })(%s)""" % json.dumps(selector)
    )


def test_adr072_rendered_row_matches_registry_at_1280_hover(browser, server):
    """ADR-072 replacement: 1280 hover-revealed RENDERED buttons, not the registry list."""
    _load(browser, server, DESKTOP, mobile=False)
    assert browser.eval("document.body.getAttribute('data-shell')") != "phone"
    assert _plant_finished_stream(browser, leftover_streaming=True) == "planted"
    asst = '.chat-turn[data-role="assistant"]'
    user = '.chat-turn[data-role="user"]'
    assert _wait_selector(browser, asst + " .chat-rail", timeout=2.0)
    want_asst = _registry_row_for_finished(browser, asst)
    want_user = _registry_row_for_finished(browser, user)
    assert want_asst, "assistant kind produced an empty registry set"
    assert "copy" in want_asst and "more" in want_asst
    _force_hover(browser, asst, True)
    got_asst = _rendered_row(browser, asst)
    assert got_asst == want_asst, (
        "1280 rendered assistant row %s drifted from registry %s" % (got_asst, want_asst)
    )
    assert _displayed(browser, asst + " .hr-msg-actions"), (
        "1280 registry row stayed hidden after hover"
    )
    _force_hover(browser, asst, False)
    _force_hover(browser, user, True)
    got_user = _rendered_row(browser, user)
    assert got_user == want_user, (
        "1280 rendered user row %s drifted from registry %s" % (got_user, want_user)
    )
    assert browser.eval("document.getElementById('delete-chat-btn')") is not None, (
        "Delete chat left the chat head"
    )
    assert "delete_chat" not in got_asst and "delete_chat" not in got_user


def test_adr072_rendered_row_matches_registry_at_390_always_visible(browser, server):
    """ADR-072 replacement: 390 always-visible RENDERED buttons, not the registry list."""
    _load(browser, server, PHONE)
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
    browser.eval("window.PhoneShell.show('chat')")
    assert _plant_finished_stream(browser, leftover_streaming=False) == "planted"
    asst = '.chat-turn[data-role="assistant"]'
    assert _wait_selector(browser, asst + " .hr-msg-actions", timeout=2.0)
    want = _registry_row_for_finished(browser, asst)
    got = _rendered_row(browser, asst)
    assert got == want, "390 rendered row %s drifted from registry %s" % (got, want)
    assert _displayed(browser, asst + " .hr-msg-actions"), (
        "390 registry row is not visible without hover"
    )
    assert browser.eval("document.getElementById('delete-chat-btn')") is not None


def test_desktop_1280_parity_fails_when_render_path_skips_the_registry(browser, server):
    """Negative: with the shared row gone (pre-fix desktop), the 1280 pass fails."""
    _load(browser, server, DESKTOP, mobile=False)
    assert _plant_finished_stream(browser, leftover_streaming=True) == "planted"
    asst = '.chat-turn[data-role="assistant"]'
    want = _registry_row_for_finished(browser, asst)
    got = browser.eval(
        """(function(sel){
          document.querySelectorAll('.hr-msg-actions').forEach(function (n) { n.remove(); });
          var turn = document.querySelector(sel);
          if (!turn) return [];
          var row = turn.querySelector('.hr-msg-actions');
          if (!row) return [];
          return Array.prototype.map.call(row.querySelectorAll('.hr-msg-action[data-action]'), function (n) {
            return n.getAttribute('data-action');
          });
        })(%s)""" % json.dumps(asst)
    )
    assert want, "oracle empty -- cannot prove the negative"
    assert got != want, (
        "a missing desktop row still matched the registry; the new 1280 parity "
        "test would not catch the desktop miss (got %s want %s)" % (got, want)
    )
    assert got == [], "pre-fix desktop render was not an empty row, got %s" % got


def test_transient_controls_inserted_by_read_aloud_survive_a_scan(browser, server):
    """Regression (LA report 2026-09-18: Pause did not appear and Play never changed).

    read-aloud inserts Pause and Stop into the row while it speaks. The row
    rebuild must treat extra controls as acceptable (registry actions present
    in order), so a scan keeps them. Negative arm: a MISSING registry action
    still rebuilds.
    """
    _load(browser, server, DESKTOP, mobile=False)
    assert _plant_assistant(browser) == "planted"
    asst_row = '.chat-turn[data-role="assistant"] .hr-msg-actions'
    assert _wait_selector(browser, asst_row, timeout=2.0)
    kept = browser.eval("""(function(sel){
        var row = document.querySelector(sel);
        var play = row.querySelector('[data-action="play"]') || row.querySelector('[data-action="copy"]');
        var extra = document.createElement('button');
        extra.className = 'hr-msg-action'; extra.setAttribute('data-action', 'pause');
        play.parentNode.insertBefore(extra, play.nextSibling);
        window.__hrRow = row;
        window.MessageActions.scan(); window.MessageActions.scan();
        var after = document.querySelector(sel);
        return { same: after === window.__hrRow, pause: !!after.querySelector('[data-action="pause"]') };
    })(%s)""" % json.dumps(asst_row))
    assert kept["same"] and kept["pause"], "a scan dropped the transient Pause control: %r" % kept
    rebuilt = browser.eval("""(function(sel){
        var row = document.querySelector(sel);
        var copy = row.querySelector('[data-action="copy"]'); copy.remove();
        window.__hrRow2 = row;
        window.MessageActions.scan();
        var after = document.querySelector(sel);
        return { same: after === window.__hrRow2, copy: !!after.querySelector('[data-action="copy"]') };
    })(%s)""" % json.dumps(asst_row))
    assert (not rebuilt["same"]) and rebuilt["copy"], "a row missing a registry action was not rebuilt: %r" % rebuilt

