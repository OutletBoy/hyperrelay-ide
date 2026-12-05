"""keypool-c2a/c2b -- the page draws the key pool and continues a paused reply, run from pytest.

tests/test_keypool_chat_ui.js drives a fake event stream through the real
client switch, the real stream handlers, the real streaming renderer, the
keys-paused card, the history renderer (renderer.js), the history poller and
the Continue path (continue-reply.js). It is run from here so the slice's one
check line covers the page as well as the server; the server's own refusal
words are handed to it (KEYPOOL_SERVER_WORDS), so the page is tested against
the sentences the server really sends.

A missing node is a FAILURE, not a skip (the same rule as
tests/test_phonemode.py): a skip would quietly remove the only place the page
side of a key pool is ever executed.

Plans: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c2-the-page-draws-the-pool.md
       docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c2b-continue-on-the-card.md
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from server.engine_rebuild import key_pool_errors
from server.engine_rebuild.key_pool_state import _KEY_KINDS
from server.routes import engine_rebuild_turn, send_turn_gate
from server.routes.chat_history_writer import CONTINUE_REFUSAL_STATUS, CONTINUE_REFUSALS

REPO_ROOT = Path(__file__).resolve().parent.parent
UI_TESTS = [REPO_ROOT / "tests" / "test_keypool_chat_ui.js"]
# keypool-c2b edits the history poller: its own node checks run here too.
POLLER_CHECKS = [REPO_ROOT / "tests" / "test_history_poller_handoff_gc_liveness.js",
                 REPO_ROOT / "tests" / "test_poll_history_handoff_gc_liveness.js"]
CARD_JS = REPO_ROOT / "js" / "components" / "key-pool-card.js"
CONTINUE_JS = REPO_ROOT / "js" / "features" / "streaming" / "continue-reply.js"


def _node():
    node = shutil.which("node")
    assert node, (
        "node is not on PATH, so the page side of a key pool is never "
        "executed by anything. Install Node and re-run; this is not a skip."
    )
    return node


def _server_words():
    return json.dumps({
        "refusals": CONTINUE_REFUSALS,
        "status": CONTINUE_REFUSAL_STATUS,
        "continue_busy": engine_rebuild_turn.CONTINUE_BUSY,
        "busy_message": send_turn_gate.BUSY_MESSAGE,
    })


def test_the_page_side_of_a_key_pool_passes_under_node():
    for harness in UI_TESTS:
        assert harness.exists(), "the page test is missing: %s" % harness
    completed = subprocess.run(
        [_node(), "--test", *[str(h) for h in UI_TESTS]],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300, cwd=str(REPO_ROOT), env=dict(os.environ, KEYPOOL_SERVER_WORDS=_server_words()),
    )
    out = completed.stdout + completed.stderr
    failing = re.findall(r"^not ok \d+ - (.*)$", out, flags=re.M)
    assert completed.returncode == 0, "node --test failed: %s\n%s" % (failing, out[-4000:])
    passed = re.search(r"^# pass (\d+)$", out, flags=re.M)
    # c2a wrote 41; c2b brings it to 92 (16 of them the server's refusals, one each)
    assert passed and int(passed.group(1)) >= 92, "fewer page tests ran than were written:\n" + out[-2000:]
    assert re.search(r"^# fail 0$", out, flags=re.M), out[-2000:]
    assert re.search(r"^# skipped 0$", out, flags=re.M), "a page test was skipped:\n" + out[-2000:]


def test_the_history_poller_node_checks_still_pass():
    for script in POLLER_CHECKS:
        assert script.exists(), script
        completed = subprocess.run(
            [_node(), str(script)], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=120, cwd=str(REPO_ROOT))
        assert completed.returncode == 0, "%s failed:\n%s" % (script.name, (completed.stdout + completed.stderr)[-3000:])


def _card_kinds():
    # keypool-b2b item 5: the words live in api-key-pool-words.js; the card keeps
    # the list of kinds it words (any other kind reads "resting")
    block = re.search(r"var CARD_KINDS = \[(.*?)\];", CARD_JS.read_text(encoding="utf-8"), flags=re.S)
    assert block, "CARD_KINDS left js/components/key-pool-card.js"
    return set(re.findall(r"'([a-z_]+)'", block.group(1)))


def test_item_8_the_card_words_every_kind_a_key_rests_for_and_no_other():
    card = _card_kinds()
    assert card, "no kinds read from the card"
    assert set(_KEY_KINDS) - card == set(), "a kind the server rests a key for has no words on the card"
    assert card - set(_KEY_KINDS) == set(), "the card words a kind the server never sends"
    # A fault that is not the key's (key_pool_errors.NOT_KEY_SPECIFIC) never rests
    # a key, so it never reaches a card row: it is in neither set.
    assert key_pool_errors.NOT_KEY_SPECIFIC not in _KEY_KINDS
    assert key_pool_errors.NOT_KEY_SPECIFIC not in card


def test_the_retry_reasons_are_reasons_the_server_or_the_page_sends():
    src = CONTINUE_JS.read_text(encoding="utf-8")
    listed = re.search(r"export const RETRY_REASONS = Object\.freeze\(\[(.*?)\]\);", src)
    assert listed, "RETRY_REASONS left continue-reply.js"
    names = re.findall(r"'([a-z_]+)'", listed.group(1))
    turn_src = (REPO_ROOT / "server" / "routes" / "engine_rebuild_turn.py").read_text(encoding="utf-8")
    continue_src = (REPO_ROOT / "server" / "routes" / "stream_request_continue.py").read_text(encoding="utf-8")
    sent = set(CONTINUE_REFUSALS)
    if '"reason": "answering"' in turn_src:
        sent.add("answering")
    if 'reason="key_removed"' in continue_src:
        sent.add("key_removed")
    assert names and set(names) <= sent, "a retry reason nobody sends: %s" % (set(names) - sent)
    # busy is the only retryable one in the server's table; every other is final
    assert set(names) & set(CONTINUE_REFUSALS) == {"busy"}
