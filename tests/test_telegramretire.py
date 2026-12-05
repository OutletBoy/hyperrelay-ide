"""telegramretire: Telegram is gone from the product; Tailscale replaced it.

Plan: docs/PLANS/done/ide-phone/2026-09-22-telegramretire-remove-telegram-tailscale-replaced-it.md

WHAT IS REAL HERE. One real ``server.py`` is started on an ephemeral port, in
a throwaway working directory whose ``relay/config.json`` is an OLD config:
Telegram switched on, with a bot token. Everything below is measured against
that one running IDE over a real socket:

  * the page it serves, crawled the way a browser loads it (index.html, every
    script and stylesheet it names, every ES import and CSS @import those
    name), carries the word "telegram" nowhere -- and the Tailscale guide IS
    among the files it loads (the positive control);
  * nothing answers under /api/telegram/ (404) while /api/config does (the
    positive control that the probe reaches a live route table);
  * the bridge is never started -- its ``start`` is trapped in the child, and
    the trap prints a marker the log is searched for;
  * the stored Telegram settings on disk are left exactly as they were.

The crawler's own sensitivity is proven separately on an in-memory site with
a planted string, so a crawler that reaches nothing cannot pass.

The human's own IDE is on 8080; ``--port 0`` never goes near it.
"""

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlparse

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

TRAP_MARKER = "TELEGRAMRETIRE-TRAP: the Telegram bridge was started"

#: An old config, as a person who used Telegram would have it on disk.
OLD_TELEGRAM_SECTION = {
    "enabled": True,
    "bot_token": "123456789:telegramretire-fake-token",
    "authorized_chat_ids": [42],
    "chunk_interval_ms": 1500,
    "chunk_max_chars": 4000,
    "show_thoughts": True,
}

#: The trap: the real bridge module is imported, and its manager's ``start``
#: is replaced by one that prints the marker and refuses. No network is ever
#: touched, whatever the code under test does.
_LAUNCHER = r'''
import sys, webbrowser, runpy
webbrowser.open = lambda *a, **k: True
webbrowser.open_new = lambda *a, **k: True
webbrowser.open_new_tab = lambda *a, **k: True
try:
    import server.engine.telegram_bridge as _tb
    def _trapped_start(self, *a, **k):
        print(%(marker)r, flush=True)
        return {"ok": False, "error": "telegramretire trap"}
    _tb.TelegramBridgeManager.start = _trapped_start
    print("TELEGRAMRETIRE-TRAP: armed", flush=True)
except Exception as exc:
    print("TELEGRAMRETIRE-TRAP: could not arm: %%r" %% (exc,), flush=True)
sys.argv = ["server.py", "--port", "0"]
runpy.run_path(%(server)r, run_name="__main__")
'''


# ---------------------------------------------------------------- the crawler

_JS_IMPORT = re.compile(
    r"""(?:\bimport\s*(?:[\w*{}\s,$]+\s*from\s*)?|\bexport\s*[\w*{}\s,$]+\s*from\s*|\bimport\s*\(\s*)"""
    r"""['"]([^'"\n]+\.(?:js|mjs|css))['"]"""
)
_CSS_IMPORT = re.compile(r"""@import\s+(?:url\(\s*)?['"]?([^'")\s;]+\.css)""")
_HTML_ASSET = re.compile(
    r"""<(?:script|link)\b[^>]*?\b(?:src|href)\s*=\s*['"]([^'"]+)['"]""", re.I
)


def _local(ref):
    """A same-site asset path, or None for a CDN / data / anchor reference."""
    parsed = urlparse(ref)
    if parsed.scheme or parsed.netloc or ref.startswith(("#", "data:")):
        return None
    path = parsed.path
    return path if path.endswith((".js", ".mjs", ".css", ".html")) else None


def crawl(fetch, start="index.html"):
    """Every same-site file a browser loads from ``start``: {path: text}.

    ``fetch(path)`` returns the served text or None. Paths are site-relative,
    without a leading slash, resolved the way the browser resolves them.
    """
    seen = {}
    queue = [start]
    while queue:
        path = queue.pop()
        if path in seen:
            continue
        text = fetch(path)
        if text is None:
            continue
        seen[path] = text
        base = "http://site/" + path
        if path.endswith(".html"):
            refs = _HTML_ASSET.findall(text) + _JS_IMPORT.findall(text)
        elif path.endswith(".css"):
            refs = _CSS_IMPORT.findall(text)
        else:
            refs = _JS_IMPORT.findall(text)
        for ref in refs:
            local = _local(ref)
            if local is None:
                continue
            target = urlparse(urljoin(base, local)).path.lstrip("/")
            if target not in seen:
                queue.append(target)
    return seen


def telegram_hits(site):
    """``path:line: text`` for every case-insensitive "telegram" in ``site``."""
    hits = []
    for path, text in sorted(site.items()):
        for number, line in enumerate(text.splitlines(), 1):
            if "telegram" in line.lower():
                hits.append("%s:%d: %s" % (path, number, line.strip()[:160]))
    return hits


def test_the_crawler_finds_a_planted_string_two_imports_deep():
    """NEGATIVE CONTROL for the crawler: a site that DOES carry the word, one
    ES import and one CSS @import away from the page, is caught -- so an empty
    hit list later means the page is clean, not that the crawler went blind."""
    site = {
        "index.html": '<link rel="stylesheet" href="styles/a.css">'
                      '<script type="module" src="js/app.js"></script>'
                      '<script src="https://cdn.example.com/x.js"></script>',
        "styles/a.css": "@import url('b.css');",
        "styles/b.css": "/* Telegram bridge styles */",
        "js/app.js": "import './components/one.js';\nimport { x } from '../js/two.js';",
        "js/components/one.js": "export const a = 1;",
        "js/two.js": "const later = () => import('./deep/three.js');",
        "js/deep/three.js": "// the Telegram tab",
    }
    got = crawl(site.get)
    assert set(got) == set(site), "crawler missed files: %s" % sorted(set(site) - set(got))
    hits = telegram_hits(got)
    assert [h.split(":")[0] for h in hits] == ["js/deep/three.js", "styles/b.css"], hits


def test_the_crawler_reports_a_clean_site_clean():
    """POSITIVE CONTROL for the crawler: no word, no hit."""
    site = {"index.html": '<script type="module" src="app.js"></script>',
            "app.js": "// Tailscale"}
    assert telegram_hits(crawl(site.get)) == []


# ------------------------------------------------------------- the live IDE


class _LiveIDE:
    def __init__(self, cwd):
        self.cwd = cwd
        self.log = cwd / "server.out"
        self.proc = None
        self.host = None
        self.port = None

    def __enter__(self):
        relay = self.cwd / "relay"
        relay.mkdir(parents=True, exist_ok=True)
        (relay / "config.json").write_text(
            json.dumps({"telegram": OLD_TELEGRAM_SECTION}, indent=2), encoding="utf-8"
        )
        launcher = _LAUNCHER % {"marker": TRAP_MARKER, "server": str(REPO_ROOT / "server.py")}
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT)
        env["PYTHONIOENCODING"] = "utf-8"
        self.handle = open(self.log, "w", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen(
            [sys.executable, "-c", launcher],
            cwd=str(self.cwd), env=env,
            stdout=self.handle, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        )
        pattern = re.compile(r"Hyper-Relay Server running on ([^\s:]+):(\d+)")
        deadline = time.time() + 180
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise AssertionError("server.py exited before it bound:\n%s" % self.text()[-4000:])
            found = pattern.search(self.text())
            if found:
                self.host, self.port = found.group(1), int(found.group(2))
                break
            time.sleep(0.5)
        else:
            raise AssertionError("server.py never bound within 180s:\n%s" % self.text()[-4000:])
        assert self.port != 8080, "this suite must never bind the human's own port"
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                socket.create_connection((self.host, self.port), timeout=3).close()
                break
            except OSError:
                time.sleep(0.3)
        # The bridge used to be started after the bind line; give a start that
        # would have happened time to happen before anything is judged.
        time.sleep(3)
        return self

    def text(self):
        return self.log.read_text(encoding="utf-8", errors="replace")

    def get(self, path):
        """(status, body text) for a same-origin GET."""
        host = "127.0.0.1" if self.host in ("0.0.0.0", "") else self.host
        request = urllib.request.Request(
            "http://%s:%d/%s" % (host, self.port, path.lstrip("/")),
            headers={"Sec-Fetch-Site": "same-origin"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                return reply.status, reply.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8", errors="replace")

    def post(self, path, payload=None):
        """(status, body text) for a same-origin JSON POST."""
        host = "127.0.0.1" if self.host in ("0.0.0.0", "") else self.host
        request = urllib.request.Request(
            "http://%s:%d/%s" % (host, self.port, path.lstrip("/")),
            data=json.dumps(payload or {}).encode("utf-8"), method="POST",
            headers={"Sec-Fetch-Site": "same-origin", "Content-Type": "application/json",
                     "Origin": "http://%s:%d" % (host, self.port)},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as reply:
                return reply.status, reply.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8", errors="replace")

    def fetch(self, path):
        status, body = self.get(path)
        return body if status == 200 else None

    def __exit__(self, *exc):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=20)
        self.handle.close()


@pytest.fixture(scope="module")
def ide(tmp_path_factory):
    with _LiveIDE(tmp_path_factory.mktemp("telegramretire")) as live:
        yield live


def test_the_trap_was_armed_in_the_server_process(ide):
    """The bridge-start probe below is only a negative if the trap was live."""
    assert "TELEGRAMRETIRE-TRAP: armed" in ide.text(), ide.text()[-3000:]


def test_an_old_config_with_telegram_on_starts_cleanly_and_never_starts_the_bridge(ide):
    log = ide.text()
    assert ide.proc.poll() is None, "the server died after binding:\n" + log[-4000:]
    assert TRAP_MARKER not in log, "the Telegram bridge was started:\n" + log[-4000:]
    assert "[Telegram]" not in log, "start-up still talks about Telegram:\n" + log[-4000:]


def test_the_stored_telegram_settings_are_left_as_they_were(ide):
    config = json.loads((ide.cwd / "relay" / "config.json").read_text(encoding="utf-8-sig"))
    assert config.get("telegram") == OLD_TELEGRAM_SECTION, (
        "the stored Telegram settings were changed or dropped: %r" % config.get("telegram"))


def test_nothing_answers_a_get_under_the_telegram_path(ide):
    status, body = ide.get("/api/telegram/status")
    assert status == 404, "GET /api/telegram/status answered %d: %s" % (status, body[:300])


def test_nothing_answers_a_post_under_the_telegram_path(ide):
    status, body = ide.post("/api/telegram/start")
    assert status == 404, "POST /api/telegram/start answered %d: %s" % (status, body[:300])
    assert TRAP_MARKER not in ide.text(), "a POST started the Telegram bridge"


def test_positive_control_a_live_route_answers_through_the_same_probe(ide):
    status, body = ide.get("/api/config")
    assert status == 200, "the probe cannot reach a live route: %d %s" % (status, body[:300])


def test_the_served_page_carries_no_telegram_and_does_carry_the_tailscale_guide(ide):
    site = crawl(ide.fetch)
    assert len(site) >= 100, "the crawl reached only %d files; it is not the page" % len(site)
    guide = "js/components/settings/settings-tailscale.js"
    assert guide in site, "the Tailscale guide is not among the files the page loads"
    assert "Tailscale" in site[guide]
    hits = telegram_hits(site)
    assert hits == [], "%d served line(s) still say Telegram:\n%s" % (len(hits), "\n".join(hits))


def test_the_retired_telegram_modules_are_gone_from_the_tree():
    for rel in ("js/components/settings-tabs/telegram-settings-manager.js",
                "js/components/settings-tabs/telegram-bridge-sync.js",
                "server/routes/telegram.py"):
        assert not (REPO_ROOT / rel).exists(), rel + " still ships"
    # POSITIVE CONTROL: the probe resolves real paths.
    assert (REPO_ROOT / "js/components/settings/settings-tailscale.js").exists()
    # D3: the frozen Stable engine's bridge stays on disk, untouched.
    assert (REPO_ROOT / "server/engine/telegram_bridge.py").exists()
