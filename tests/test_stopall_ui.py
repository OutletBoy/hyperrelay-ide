"""stopall-b -- Stop works at once, from any page, and ends everything the page started.

tests/test_stopall_ui.js drives js/features/streaming/stop-controller.js and the real page modules
that call into it (the Rebuild stream client, chat-pane.js, chat-steer.js, relay-orchestrator.js,
auto-pilot.js) under node. It is run from here so the slice's one check line covers the page.

A missing node is a FAILURE, not a skip (the rule of tests/test_keypool_chat_ui.py): a skip would
quietly remove the only place the page side of Stop is ever executed.

The routes the page posts to are read from the controller and checked against the server's own
route tables, so a renamed route fails here instead of a Stop silently reaching nothing.

The AI routes the page's one door covers (AI_ROUTES, stopall-e) are checked the same way: a route
the server no longer serves would leave the census guarding a name nothing calls.

Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-b-stop-works-from-any-page.md
Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopall-e-one-door-for-the-pages-ai-calls.md
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
UI_TEST = REPO_ROOT / "tests" / "test_stopall_ui.js"
CONTROLLER_JS = REPO_ROOT / "js" / "features" / "streaming" / "stop-controller.js"

# The page tests written for stopall-b and stopall-e (part A: the controller; part B: the real page modules).
MIN_PAGE_TESTS = 87


def _node():
    node = shutil.which("node")
    assert node, (
        "node is not on PATH, so the page side of Stop is never executed by anything. "
        "Install Node and re-run; this is not a skip."
    )
    return node


def test_the_page_side_of_stop_passes_under_node():
    assert UI_TEST.exists(), "the page test is missing: %s" % UI_TEST
    completed = subprocess.run(
        [_node(), "--test", str(UI_TEST)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300, cwd=str(REPO_ROOT), env=dict(os.environ),
    )
    out = completed.stdout + completed.stderr
    failing = re.findall(r"^not ok \d+ - (.*)$", out, flags=re.M)
    assert completed.returncode == 0, "node --test failed: %s\n%s" % (failing, out[-4000:])
    passed = re.search(r"^# pass (\d+)$", out, flags=re.M)
    assert passed and int(passed.group(1)) >= MIN_PAGE_TESTS, "fewer page tests ran than were written:\n" + out[-2000:]
    assert re.search(r"^# fail 0$", out, flags=re.M), out[-2000:]
    assert re.search(r"^# skipped 0$", out, flags=re.M), "a page test was skipped:\n" + out[-2000:]


def _route_constant(name):
    m = re.search(r"export const %s = '([^']+)';" % name, CONTROLLER_JS.read_text(encoding="utf-8"))
    assert m, "%s is not declared in %s" % (name, CONTROLLER_JS)
    return m.group(1)


def test_every_route_stop_posts_to_exists_on_the_server():
    routes = {
        "REBUILD_STOP": REPO_ROOT / "server" / "routes" / "engine_rebuild.py",
        "STABLE_STOP": REPO_ROOT / "server" / "routes" / "agents_chat.py",
        "HEARTBEAT_STOP": REPO_ROOT / "server" / "routes" / "heartbeat.py",
    }
    for name, route_file in routes.items():
        url = _route_constant(name)
        text = route_file.read_text(encoding="utf-8")
        assert "'%s'" % url in text or '"%s"' % url in text, (
            "the page posts Stop to %s, but %s does not serve it" % (url, route_file.name))


def _ai_routes():
    text = CONTROLLER_JS.read_text(encoding="utf-8")
    m = re.search(r"export const AI_ROUTES = Object\.freeze\(\[(.*?)\]\);", text, flags=re.S)
    assert m, "AI_ROUTES is not declared in %s" % CONTROLLER_JS
    routes = []
    for quoted, name in re.findall(r"'([^']+)'|([A-Z_]+)", m.group(1)):
        routes.append(quoted or _route_constant(name))
    return routes


def _door_covers_the_chat(routes):
    # What the list must hold, never a count a removal breaks: the one engine's chat route.
    return _route_constant("REBUILD_CHAT") in routes


def test_the_door_covers_the_one_engines_chat_route():
    routes = _ai_routes()
    assert _door_covers_the_chat(routes), routes
    # the other way: the same list without the chat route is refused
    without = [r for r in routes if r != _route_constant("REBUILD_CHAT")]
    assert not _door_covers_the_chat(without), without


def test_every_ai_route_the_door_covers_exists_on_the_server():
    routes = _ai_routes()
    assert _door_covers_the_chat(routes), routes
    served = [REPO_ROOT / "server.py"] + sorted((REPO_ROOT / "server" / "routes").glob("*.py"))
    text = "\n".join(f.read_text(encoding="utf-8") for f in served)
    for url in routes:
        assert "'%s'" % url in text or '"%s"' % url in text, (
            "the page's door covers %s, but no server route file serves it" % url)
