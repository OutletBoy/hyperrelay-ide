"""PF-7 forkrevert-fix -- Fork of a reply includes that reply.

Plan: docs/PLANS/done/ide-phone/2026-09-18-pf7-forkrevert-fix-fork-must-include-the-anchor-reply.md

Done-tests: after Fork of a non-user reply, the new chat's rendered turns
AND on-disk file include the anchor (u1,a1,u2,a2,a3 when forking a3);
source chat untouched; title carries over; composer is empty and focused.
Same mechanism at 390x844 and 1280, for last, mid-chat, handoff, and a
reply with a file-diff card.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness    # noqa: E402
from server.core.chat_io import load_chat_messages  # noqa: E402

PHONE = (390, 844)
DESKTOP = (1280, 800)

pytestmark = pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")


def _chats_dir_from_log(server):
    text = open(server.log_path, encoding="utf-8", errors="replace").read()
    for needle in ("Created isolated chat store: ", "Using existing chat store: "):
        if needle in text:
            return text.split(needle, 1)[1].split("\n", 1)[0].strip()
    raise AssertionError("server log did not name a chats dir")


def _turn(msg_id, role, text, sender=None, extra_parts=None, **extra):
    is_user = role == "user"
    content = [{"type": "text", "text": text}]
    if extra_parts:
        content.extend(extra_parts)
    row = {
        "id": msg_id,
        "role": role,
        "sender": sender or ("User" if is_user else "Claude"),
        "message": text,
        "content": content,
        "timestamp": "2026-09-18T00:00:00",
        "model": extra.pop("model", "sonnet") if not is_user else extra.pop("model", None),
    }
    row = {k: v for k, v in row.items() if v is not None}
    row.update(extra)
    return row


LAST_MESSAGES = [
    _turn("u1", "user", "u1"),
    _turn("a1", "assistant", "a1", model="sonnet"),
    _turn("u2", "user", "u2"),
    _turn("a2", "assistant", "a2", model="sonnet"),
    _turn("a3", "assistant", "a3", model="sonnet"),
]

HANDOFF_MESSAGES = [
    _turn("u1", "user", "u1"),
    _turn("a1", "assistant", "a1", sender="Claude"),
    _turn("a2", "assistant", "handoff reply", sender="helper-agent"),
]

FILE_MESSAGES = [
    _turn("u1", "user", "please patch hello.py"),
    _turn(
        "a-file",
        "assistant",
        "patched the file",
        extra_parts=[{
            "type": "tool_result",
            "tool_use_id": "tu_patch_1",
            "summary": "patched hello.py",
            "summary_struct": {
                "tool_name": "patch_file",
                "op": "patch",
                "primary_path": "hello.py",
            },
        }],
    ),
]


SCENARIOS = {
    "last": {"messages": LAST_MESSAGES, "anchor": "a3", "expect": ["u1", "a1", "u2", "a2", "a3"]},
    "mid": {"messages": LAST_MESSAGES, "anchor": "a1", "expect": ["u1", "a1"]},
    "handoff": {"messages": HANDOFF_MESSAGES, "anchor": "a2", "expect": ["u1", "a1", "a2"]},
    "file": {"messages": FILE_MESSAGES, "anchor": "a-file", "expect": ["u1", "a-file"]},
}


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
    browser.wait_for("window.revertService && typeof window.revertService.executeFork === 'function'", timeout=45)
    if expect_phone:
        browser.wait_for("document.body.getAttribute('data-shell') === 'phone'", timeout=15)
    return browser


def _seed_chat(server, filename, messages):
    chats_dir = _chats_dir_from_log(server)
    os.makedirs(chats_dir, exist_ok=True)
    path = os.path.join(chats_dir, filename)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(messages, handle)
    return path, chats_dir


def _rendered_ids(browser):
    return browser.eval(
        """(function(){
          var nodes = document.querySelectorAll('#chat-history .chat-message[data-msg-id]');
          return Array.prototype.map.call(nodes, function(n){
            return n.getAttribute('data-msg-id');
          });
        })()"""
    )


def _fork_reply(browser, server, parent_file, messages, anchor_id, size, mobile):
    parent_path, chats_dir = _seed_chat(server, parent_file, messages)
    before = open(parent_path, "rb").read()
    _load(browser, server, size, mobile=mobile)
    if size[0] <= 600 or (mobile and size[0] <= 900):
        browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")
        browser.eval("window.PhoneShell.show && window.PhoneShell.show('chat')")
    browser.eval("try { localStorage.removeItem('hr.lastChat'); } catch (e) {}")
    browser.eval(
        """(function(file){
          return Promise.resolve(window.loadChatList && window.loadChatList()).then(function(){
            return window.switchChat(file);
          });
        })(%s)""" % json.dumps(parent_file)
    )
    browser.wait_for(
        "window.currentChat === %s && !!document.querySelector('#chat-history [data-msg-id=%s]')"
        % (json.dumps(parent_file), json.dumps(anchor_id)),
        timeout=20,
    )
    browser.eval(
        """(function(anchorId){
          window.__pf7ForkErr = null;
          window.__pf7ForkDone = false;
          var nodes = document.querySelectorAll('#chat-history .chat-message');
          var idx = -1;
          for (var i = 0; i < nodes.length; i++) {
            if (nodes[i].getAttribute('data-msg-id') === anchorId) { idx = i; break; }
          }
          window.__pf7ForkIdx = idx;
          if (idx < 0) {
            window.__pf7ForkErr = 'no-anchor';
            window.__pf7ForkDone = true;
            return;
          }
          window.revertService.executeFork(idx).then(function(){
            window.__pf7ForkDone = true;
          }).catch(function(err){
            window.__pf7ForkErr = String(err && err.message || err);
            window.__pf7ForkDone = true;
          });
        })(%s)""" % json.dumps(anchor_id)
    )
    browser.wait_for("window.__pf7ForkDone === true", timeout=25)
    err = browser.eval("window.__pf7ForkErr")
    assert not err, "executeFork failed: %s" % err
    browser.wait_for(
        "typeof window.currentChat === 'string' && window.currentChat.indexOf('FORK') !== -1",
        timeout=20,
    )
    return {
        "before": before,
        "parent_path": parent_path,
        "chats_dir": chats_dir,
        "fork_file": browser.eval("window.currentChat"),
    }


def _assert_fork(browser, ctx, expect_ids, parent_title):
    browser.wait_for(
        "document.querySelector('#chat-history [data-msg-id=%s]')"
        % json.dumps(expect_ids[-1]),
        timeout=20,
    )
    rendered = _rendered_ids(browser)
    assert rendered == expect_ids, "rendered turns %r, want %r" % (rendered, expect_ids)

    fork_path = os.path.join(ctx["chats_dir"], ctx["fork_file"])
    assert os.path.isfile(fork_path), "fork file missing: %s" % fork_path
    on_disk = [
        m.get("id")
        for m in load_chat_messages(fork_path)[1]
        if m.get("role") != "fork_provenance"
    ]
    assert on_disk == expect_ids, "on-disk turns %r, want %r" % (on_disk, expect_ids)

    assert open(ctx["parent_path"], "rb").read() == ctx["before"], "source chat was mutated"

    assert ctx["fork_file"].startswith(parent_title), (
        "title did not carry over: %s vs %s" % (ctx["fork_file"], parent_title)
    )

    composer = browser.eval(
        """(function(){
          var input = document.getElementById('prompt-input');
          if (!input) return { missing: true };
          return {
            value: input.value,
            focused: document.activeElement === input
          };
        })()"""
    )
    assert composer and not composer.get("missing"), "composer #prompt-input is missing"
    assert composer.get("value") == "", "composer should be empty for a reply fork, got %r" % (
        composer.get("value"),
    )
    assert composer.get("focused") is True, "focus did not land in the new chat composer"


@pytest.mark.parametrize("size,mobile", [(PHONE, True), (DESKTOP, False)], ids=["390", "1280"])
@pytest.mark.parametrize("scenario", ["last", "mid", "handoff", "file"])
def test_fork_of_reply_includes_anchor(browser, server, size, mobile, scenario):
    spec = SCENARIOS[scenario]
    parent_file = "pf7-%s-%s.json" % (scenario, size[0])
    ctx = _fork_reply(
        browser,
        server,
        parent_file,
        spec["messages"],
        spec["anchor"],
        size,
        mobile,
    )
    _assert_fork(browser, ctx, spec["expect"], parent_file[:-5] + " FORK")
    if scenario == "file":
        # Inclusive copy of the file-diff reply; the card may remount from
        # tool_result parts. The message itself is the load-bearing proof.
        assert "a-file" in _rendered_ids(browser)
