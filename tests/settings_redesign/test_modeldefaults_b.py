"""modeldefaults part b -- Chat model choices live with the chat on the server;
chat model menu shows Default, changed mark, Back to default, Save as default,
and quiet default-changed line (desktop + 390 px phone).

Plan: docs/PLANS/ide-product/2026-11-22-modeldefaults-settings-hold-each-seats-defaults-the-chat-overrides.md
Revision 2026-11-22 19:42 (part b, B1-B5).
Covers all 29 Inputs-table test_mdb_... cases against the real server, a temp
user-data home with local keyless models (no real keys), and headless Chromium
on 1280x800 desktop and 390x844 phone viewports.

Run: py -m pytest tests/settings_redesign/test_modeldefaults_b.py -q
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "tests"))
sys.path.insert(0, REPO)

sync_api = pytest.importorskip("playwright.sync_api")
import lib_phone_shell_harness as harness  # noqa: E402

DESKTOP = {"width": 1280, "height": 800}
PHONE = {"width": 390, "height": 844}
EVIDENCE_DIR = Path("C:/tmp/modeldefaults-b-work")

_LAUNCH = """
import os, sys, webbrowser, runpy
sys.path.insert(0, %r)
webbrowser.open = lambda *a, **k: True
webbrowser.open_new = lambda *a, **k: True
webbrowser.open_new_tab = lambda *a, **k: True
sys.argv = ["server.py", "--port", "0"]
runpy.run_path(%r, run_name="__main__")
""" % (REPO, os.path.join(REPO, "server.py"))


class _HomeServer(harness.Server):
    def __init__(self, project_root, home):
        super().__init__(project_root)
        self.home = home

    def start(self, timeout=180.0):
        handle, self.log_path = tempfile.mkstemp(prefix="hr-md-b-srv-", suffix=".log")
        os.close(handle)
        self.log = open(self.log_path, "w", encoding="utf-8", errors="replace")
        self.proc, self._job = harness.owned_process.popen(
            [sys.executable, "-c", _LAUNCH],
            cwd=self.home,
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )
        harness.owned_process.track(self)
        self.port = self._await_port(timeout)
        return self


def _seed_agents(home, agents, active_id=None):
    with open(os.path.join(home, "relay", "roster.json"), "w", encoding="utf-8") as f:
        json.dump({"agents": agents, "active_agent_id": active_id}, f)


def _ollama(idx, model="llama3.3", name=None, effort="high"):
    params = {"temperature": 0.5}
    if effort:
        params["reasoning_effort"] = effort
    return {
        "id": "m%d" % idx,
        "name": name or ("Local %d" % idx),
        "provider": "ollama",
        "model": model,
        "api_key": "",
        "enabled": True,
        "parameters": params,
    }


def _claude_code(idx=9, alias="sonnet", name="Claude Code Seat"):
    return {
        "id": "cc%d" % idx,
        "name": name,
        "provider": "claude_code",
        "model": alias,
        "api_key": "",
        "enabled": True,
        "parameters": {"claude_code_model": alias},
    }


class _Rig:
    def __init__(self):
        self.home = tempfile.mkdtemp(prefix="hr-md-b-home-")
        os.makedirs(os.path.join(self.home, "relay"))
        self.project = harness.make_project()
        with open(os.path.join(self.home, "relay", "last_opened.json"), "w", encoding="utf-8") as f:
            json.dump({"last_project": self.project}, f)
        _seed_agents(self.home, [_ollama(0), _ollama(1), _claude_code(9)], active_id="m0")
        self.server = _HomeServer(self.project, self.home).start()
        # Ensure default.json exists in the isolated project's chats dir
        try:
            self.api("/api/chats", {"name": "default.json"})
        except Exception:
            pass

    @property
    def url(self):
        return self.server.url

    @property
    def chats_dir(self):
        loc = self.api("/api/chats/location")
        return loc["path"]

    def api(self, path, body=None, expect_status=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            self.url.rstrip("/") + path,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                if expect_status is not None:
                    assert resp.status == expect_status
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if expect_status is not None and exc.code == expect_status:
                return json.loads(exc.read().decode("utf-8"))
            raise

    def agents(self):
        return self.api("/api/agents?include_disabled=true")["agents"]

    def reset_agents(self, agents, active_id="m0"):
        _seed_agents(self.home, agents, active_id=active_id)
        self.api("/api/agents?include_disabled=true")

    def make_chat(self, name):
        try:
            self.api("/api/chats/delete", {"name": name})
        except Exception:
            pass
        return self.api("/api/chats", {"name": name})

    def close(self):
        self.server.stop()
        harness.cleanup_project(self.project)
        harness.remove_tree(self.home)


@pytest.fixture(scope="module")
def rig():
    r = _Rig()
    try:
        yield r
    finally:
        r.close()


@pytest.fixture(scope="module")
def chromium():
    with sync_api.sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:
            pytest.skip("Playwright Chromium not installed: %s" % exc)
        yield browser
        browser.close()


_DEFAULT_MODELS = {
    "ollama": [
        {"model_id": "llama3.3", "display_name": "Llama 3.3"},
        {"model_id": "qwen2.5-coder", "display_name": "Qwen 2.5 Coder"},
        {"model_id": "mistral", "display_name": "Mistral"},
    ],
    "claude_code": [
        {"model_id": "default", "display_name": "Default"},
        {"model_id": "sonnet", "display_name": "Claude Sonnet"},
        {"model_id": "opus", "display_name": "Claude Opus"},
        {"model_id": "haiku", "display_name": "Claude Haiku"},
    ],
}


def _mock_models(page, models_by_provider):
    def _handle_known(route):
        url = route.request.url
        prov = url.split("provider=", 1)[1].split("&", 1)[0] if "provider=" in url else ""
        lst = models_by_provider.get(prov, [])
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"provider": prov, "models": lst}),
        )

    def _handle_refresh(route):
        try:
            body = json.loads(route.request.post_data or "{}")
        except Exception:
            body = {}
        aid = body.get("agent_id", "")
        prov = "claude_code" if aid.startswith("cc") else "ollama"
        lst = models_by_provider.get(prov, [])
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"models": lst, "absent_model_ids": []}),
        )

    page.route("**/api/engine-rebuild/agent-capabilities/known-models*", _handle_known)
    page.route("**/api/agents/refresh-capabilities*", _handle_refresh)


def _open_page(
    chromium,
    rig,
    viewport=DESKTOP,
    models_by_provider=None,
    init_script=None,
    wait_stream=True,
    on_route=None,
):
    phone = viewport["width"] <= 600
    ctx = chromium.new_context(
        viewport=viewport,
        has_touch=phone,
        is_mobile=phone,
        service_workers="block",
    )
    page = ctx.new_page()
    page.set_default_timeout(15000)
    page.errors = []
    page.on("pageerror", lambda e: page.errors.append(str(e)))
    sse_ready = [False]
    page.on(
        "response",
        lambda r: sse_ready.__setitem__(0, True)
        if "/api/agent/v1/subscribe" in r.url and r.status == 200
        else None,
    )
    if init_script:
        page.add_init_script(init_script)
    _mock_models(page, models_by_provider if models_by_provider is not None else _DEFAULT_MODELS)
    if on_route:
        on_route(page)
    page.goto(rig.url, timeout=120000)
    page.wait_for_function(
        "() => window._cachedAgents !== undefined"
        " && typeof window.setChatActiveModel === 'function'"
        " && document.getElementById('chat-model-selector') !== null",
        timeout=90000,
    )
    assert page.evaluate("window.ChatModelChoice !== undefined"), "ChatModelChoice client store not loaded"
    if wait_stream:
        page.wait_for_function(
            "() => !!(window._externalStreamHandler && window._externalStreamHandler.isConnected())",
            timeout=15000,
        )
        deadline = time.time() + 5.0
        while not sse_ready[0] and time.time() < deadline:
            page.wait_for_timeout(50)
    if phone:
        page.wait_for_function("() => document.body.getAttribute('data-shell') === 'phone'", timeout=30000)
    return page


def _close(page):
    ctx = page.context
    page.close()
    ctx.close()


def _populate_chat_menu(page, agent_id="m0"):
    page.evaluate(
        """(aid) => {
            window.activeAgentId = aid;
            var t = document.getElementById('target-selector');
            if (t) t.value = aid;
            if (window._reflectChatModelForActiveAgent) window._reflectChatModelForActiveAgent();
            var s = document.getElementById('chat-model-selector');
            if (s) s.dispatchEvent(new Event('focus'));
        }""",
        agent_id,
    )
    page.wait_for_function(
        "() => document.querySelectorAll('#chat-model-selector option').length >= 2",
        timeout=15000,
    )


# ===================================================================
# Row 1: A chat's saved choice (B1, B2)
# ===================================================================

def test_mdb_no_choice_is_default(rig):
    """Missing model-choice.json returns empty choices (Default)."""
    rig.make_chat("mdb_no_choice.json")
    data = rig.api("/api/chat-model-choice?chat=mdb_no_choice.json")
    assert data["exists"] is True
    assert data["choices"] == {}


def test_mdb_torn_choice_is_default(rig):
    """Corrupt model-choice.json falls back to Default and rewrites cleanly on next write."""
    from server import chat_model_choice as cmc

    rig.make_chat("mdb_torn.json")
    # Write a real choice first so we know its exact storage file path
    rig.api("/api/chat-model-choice", {
        "chat": "mdb_torn.json", "agent_id": "m0", "model": "qwen2.5-coder"
    })
    p = cmc.choice_file_path(rig.chats_dir, "mdb_torn.json")
    assert p.exists()
    p.write_text("{not valid json!!!", encoding="utf-8")

    # Torn file -> Default
    data = rig.api("/api/chat-model-choice?chat=mdb_torn.json")
    assert data["choices"] == {}

    # Next write rewrites cleanly
    rig.api("/api/chat-model-choice", {
        "chat": "mdb_torn.json", "agent_id": "m0", "model": "mistral"
    })
    data2 = rig.api("/api/chat-model-choice?chat=mdb_torn.json")
    assert data2["choices"]["m0"]["model"] == "mistral"


def test_mdb_many_choices_one_read(chromium, rig):
    """200 seats in one chat load in a single GET /api/chat-model-choice."""
    rig.make_chat("mdb_many.json")
    bulk = {"m%d" % i: "qwen2.5-coder" for i in range(200)}
    rig.api("/api/chat-model-choice", {
        "chat": "mdb_many.json", "choices": bulk, "if_missing": False
    })
    page = _open_page(chromium, rig, wait_stream=False)
    try:
        reads = []
        page.on(
            "request",
            lambda r: reads.append(r.url)
            if "/api/chat-model-choice" in r.url and r.method == "GET" and "mdb_many.json" in r.url
            else None,
        )
        count = page.evaluate(
            """async () => {
                var data = await window.ChatModelChoice.loadChat('mdb_many.json');
                return Object.keys(data || {}).length;
            }"""
        )
        assert count == 200
        assert len(reads) == 1
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_choice_model_gone_words(chromium, rig):
    """A saved model no longer offered by the seat's key falls back to Default with exact notice."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0")], active_id="m0")
    rig.make_chat("mdb_gone_model.json")
    rig.api("/api/chat-model-choice", {
        "chat": "mdb_gone_model.json", "agent_id": "m0", "model": "retired-ghost-9"
    })
    page = _open_page(chromium, rig, wait_stream=False)
    try:
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb_gone_model.json';
                await window.ChatModelChoice.loadChat('mdb_gone_model.json');
            }"""
        )
        _populate_chat_menu(page, "m0")
        page.wait_for_function(
            "() => { var n = document.querySelector('[data-chat-model-notice]');"
            " return !!n && !n.hidden && n.textContent.indexOf('retired-ghost-9 is not offered by Local 0 any more; using its default') !== -1; }",
            timeout=10000,
        )
        assert page.evaluate("document.getElementById('chat-model-selector').value") == "__default__"
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_remade_chat_starts_default(rig):
    """Deleting a chat and creating a new chat with the same name starts on Default."""
    rig.make_chat("mdb_remade.json")
    rig.api("/api/chat-model-choice", {
        "chat": "mdb_remade.json", "agent_id": "m0", "model": "qwen2.5-coder"
    })
    before = rig.api("/api/chat-model-choice?chat=mdb_remade.json")
    assert before["choices"]["m0"]["model"] == "qwen2.5-coder"

    rig.api("/api/chats/delete", {"name": "mdb_remade.json"})
    rig.api("/api/chats", {"name": "mdb_remade.json"})

    after = rig.api("/api/chat-model-choice?chat=mdb_remade.json")
    assert after["exists"] is True
    assert after["choices"] == {}


def test_mdb_two_windows_one_choice(chromium, rig):
    """Mutant target: two windows on one chat share server store (not localStorage); last write wins on focus/open."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0")], active_id="m0")
    rig.make_chat("mdb_two_win.json")
    win_a = _open_page(chromium, rig, wait_stream=False)
    win_b = _open_page(chromium, rig, wait_stream=False)
    try:
        for w in (win_a, win_b):
            w.evaluate(
                """async () => {
                    window.currentChat = 'mdb_two_win.json';
                    window.activeAgentId = 'm0';
                    await window.ChatModelChoice.loadChat('mdb_two_win.json');
                }"""
            )
        # Window A picks qwen2.5-coder
        _populate_chat_menu(win_a, "m0")
        win_a.locator("#chat-model-selector").select_option("qwen2.5-coder")
        win_a.wait_for_timeout(300)

        # Window B focuses the chat (no shared localStorage between separate browser contexts!)
        win_b.evaluate("window.dispatchEvent(new Event('focus'));")
        win_b.wait_for_function(
            "() => window.getChatActiveModel('mdb_two_win.json', 'm0') === 'qwen2.5-coder'",
            timeout=10000,
        )
        # Send path reads the server-backed store, not localStorage
        override_sent = win_b.evaluate(
            """async () => {
                const mod = await import('/js/services/rebuild_stream_keypool.js');
                return mod.chatModelOverride({ chat: 'mdb_two_win.json', agent_id: 'm0' });
            }"""
        )
        assert override_sent == "qwen2.5-coder"
        assert win_b.evaluate("localStorage.getItem('hyperrelay_chat_active_models')") is None
        assert win_a.errors == [] and win_b.errors == []
    finally:
        _close(win_a)
        _close(win_b)


def test_mdb_write_fails_words(chromium, rig):
    """Failed write keeps choice in this window, says so once, and retries on the next change."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0")], active_id="m0")
    rig.make_chat("mdb_write_fail.json")
    fail_post = [True]
    post_count = [0]

    def _route(page):
        def _handler(route):
            if route.request.method == "POST" and "/api/chat-model-choice" in route.request.url:
                post_count[0] += 1
                if fail_post[0]:
                    route.fulfill(status=503, content_type="application/json", body='{"error":"disk full"}')
                    return
            route.continue_()

        page.route("**/api/chat-model-choice*", _handler)

    page = _open_page(chromium, rig, wait_stream=False, on_route=_route)
    try:
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb_write_fail.json';
                await window.ChatModelChoice.loadChat('mdb_write_fail.json');
            }"""
        )
        _populate_chat_menu(page, "m0")
        page.locator("#chat-model-selector").select_option("qwen2.5-coder")
        page.wait_for_function(
            "() => { var n = document.querySelector('[data-chat-model-notice]');"
            " return !!n && !n.hidden && n.textContent.indexOf(\"Could not save this chat's model choice; it holds in this window only.\") !== -1; }",
            timeout=10000,
        )
        # Kept in this window
        assert page.evaluate("window.getChatActiveModel('mdb_write_fail.json', 'm0')") == "qwen2.5-coder"

        # Second failing change does NOT spam a duplicate warning count
        warn_count_1 = page.evaluate("window.ChatModelChoice.writeFailNoticeCount()")
        assert warn_count_1 == 1
        page.locator("#chat-model-selector").select_option("mistral")
        page.wait_for_timeout(300)
        assert page.evaluate("window.ChatModelChoice.writeFailNoticeCount()") == 1

        # Recovery: next change retries and succeeds on server
        fail_post[0] = False
        page.locator("#chat-model-selector").select_option("qwen2.5-coder")
        page.wait_for_timeout(400)
        saved = rig.api("/api/chat-model-choice?chat=mdb_write_fail.json")
        assert saved["choices"]["m0"]["model"] == "qwen2.5-coder"
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_changed_mark_words(chromium, rig):
    """Menu shows 'Default -- <model>, <effort>', 'changed' mark, 'Back to default', and D2/D6 rules."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb_mark.json")
    rig.make_chat("mdb_other.json")
    page = _open_page(chromium, rig, wait_stream=False)
    try:
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb_mark.json';
                await window.ChatModelChoice.loadChat('mdb_mark.json');
            }"""
        )
        _populate_chat_menu(page, "m0")
        first_opt = page.evaluate("document.querySelector('#chat-model-selector option').textContent")
        assert first_opt == "Default -- llama3.3, high", first_opt
        assert page.locator("[data-chat-model-changed]").is_hidden()
        assert page.locator("[data-chat-model-reset]").is_hidden()

        # Pick override -> changed mark + Back to default appear
        page.locator("#chat-model-selector").select_option("qwen2.5-coder")
        page.wait_for_function("() => !document.querySelector('[data-chat-model-changed]').hidden", timeout=10000)
        assert page.locator("[data-chat-model-changed]").text_content().strip().lower() == "changed"
        assert page.locator("[data-chat-model-reset]").text_content().strip() == "Back to default"
        assert page.locator("[data-chat-model-reset]").is_visible()
        # The confirm row (preview, Save, Cancel) stays hidden until Save as default is clicked (SUPERVISOR look).
        assert page.locator("[data-chat-model-save-confirm]").is_hidden()

        # Reopening this chat after switching away keeps its saved choice + mark (D6)
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb_other.json';
                await window.ChatModelChoice.loadChat('mdb_other.json');
                window.currentChat = 'mdb_mark.json';
                await window.ChatModelChoice.loadChat('mdb_mark.json');
            }"""
        )
        page.wait_for_function(
            "() => document.getElementById('chat-model-selector').value === 'qwen2.5-coder'"
            " && !document.querySelector('[data-chat-model-changed]').hidden",
            timeout=10000,
        )

        # One click Back to default clears override
        page.locator("[data-chat-model-reset]").click()
        page.wait_for_function(
            "() => document.getElementById('chat-model-selector').value === '__default__'"
            " && document.querySelector('[data-chat-model-changed]').hidden",
            timeout=10000,
        )

        # Pick override again, then re-pick seat in #target-selector -> starts on Default (D2)
        page.locator("#chat-model-selector").select_option("mistral")
        page.wait_for_function("() => !document.querySelector('[data-chat-model-changed]').hidden", timeout=10000)
        page.evaluate(
            """() => {
                var t = document.getElementById('target-selector');
                t.value = 'm0';
                t.dispatchEvent(new Event('change', { bubbles: true }));
            }"""
        )
        page.wait_for_function(
            "() => document.getElementById('chat-model-selector').value === '__default__'"
            " && document.querySelector('[data-chat-model-changed]').hidden",
            timeout=10000,
        )
        assert page.errors == []
    finally:
        _close(page)


# ===================================================================
# Row 2: The old localStorage map migration (B2)
# ===================================================================

def test_mdb_no_old_map(chromium, rig):
    """No hyperrelay_chat_active_models key in localStorage -> zero migration POSTs."""
    posts = []
    page = _open_page(
        chromium,
        rig,
        wait_stream=False,
        on_route=lambda p: p.on(
            "request",
            lambda r: posts.append(r.post_data)
            if "/api/chat-model-choice" in r.url and r.method == "POST"
            else None,
        ),
    )
    try:
        page.wait_for_timeout(400)
        assert posts == []
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_bad_old_map_dropped(chromium, rig):
    """Non-object / corrupt localStorage map is dropped with zero POSTs."""
    posts = []
    page = _open_page(
        chromium,
        rig,
        wait_stream=False,
        init_script="localStorage.setItem('hyperrelay_chat_active_models', '[\"not-an-object\"]');",
        on_route=lambda p: p.on(
            "request",
            lambda r: posts.append(r.post_data)
            if "/api/chat-model-choice" in r.url and r.method == "POST"
            else None,
        ),
    )
    try:
        page.wait_for_function(
            "() => localStorage.getItem('hyperrelay_chat_active_models') === null",
            timeout=10000,
        )
        assert posts == []
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_old_map_moved_once(chromium, rig):
    """Multiple chats in old localStorage map move with one POST per chat, then the key is removed."""
    rig.make_chat("mdb_mig_1.json")
    rig.make_chat("mdb_mig_2.json")
    old_map = {
        "mdb_mig_1.json": {"m0": "qwen2.5-coder"},
        "mdb_mig_2.json": {"m0": "mistral"},
    }
    posts = []
    page = _open_page(
        chromium,
        rig,
        wait_stream=False,
        init_script=f"localStorage.setItem('hyperrelay_chat_active_models', {json.dumps(json.dumps(old_map))});",
        on_route=lambda p: p.on(
            "request",
            lambda r: posts.append(json.loads(r.post_data or "{}"))
            if "/api/chat-model-choice" in r.url and r.method == "POST"
            else None,
        ),
    )
    try:
        page.wait_for_function(
            "() => localStorage.getItem('hyperrelay_chat_active_models') === null",
            timeout=10000,
        )
        assert len(posts) == 2
        assert rig.api("/api/chat-model-choice?chat=mdb_mig_1.json")["choices"]["m0"]["model"] == "qwen2.5-coder"
        assert rig.api("/api/chat-model-choice?chat=mdb_mig_2.json")["choices"]["m0"]["model"] == "mistral"
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_old_map_gone_chat_skipped(chromium, rig):
    """A chat in the old map that no longer exists is skipped and creates no storage."""
    from server import chat_model_choice as cmc

    old_map = {"mdb_never_existed.json": {"m0": "mistral"}}
    page = _open_page(
        chromium,
        rig,
        wait_stream=False,
        init_script=f"localStorage.setItem('hyperrelay_chat_active_models', {json.dumps(json.dumps(old_map))});",
    )
    try:
        page.wait_for_function(
            "() => localStorage.getItem('hyperrelay_chat_active_models') === null",
            timeout=10000,
        )
        assert not cmc.choice_file_path(rig.chats_dir, "mdb_never_existed.json").exists()
        res = rig.api("/api/chat-model-choice?chat=mdb_never_existed.json")
        assert res["exists"] is False
        assert res["choices"] == {}
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_old_map_not_resent(chromium, rig):
    """A second page load after migration sends zero POSTs."""
    rig.make_chat("mdb_once.json")
    old_map = {"mdb_once.json": {"m0": "qwen2.5-coder"}}
    ctx = chromium.new_context(viewport=DESKTOP, service_workers="block")
    page = ctx.new_page()
    try:
        _mock_models(page, _DEFAULT_MODELS)
        page.goto(rig.url, timeout=120000)
        page.wait_for_function("() => window._cachedAgents !== undefined", timeout=60000)
        assert page.evaluate("window.ChatModelChoice !== undefined"), "ChatModelChoice client store not loaded"
        # Seed old map, trigger migration once
        page.evaluate(
            f"localStorage.setItem('hyperrelay_chat_active_models', {json.dumps(json.dumps(old_map))});"
        )
        page.reload(timeout=120000)
        page.wait_for_function(
            "() => window.ChatModelChoice !== undefined && localStorage.getItem('hyperrelay_chat_active_models') === null",
            timeout=60000,
        )
        # Now reload a second time and verify 0 POSTs
        posts = []
        page.on(
            "request",
            lambda r: posts.append(r.post_data)
            if "/api/chat-model-choice" in r.url and r.method == "POST"
            else None,
        )
        page.reload(timeout=120000)
        page.wait_for_function("() => window.ChatModelChoice !== undefined", timeout=60000)
        page.wait_for_timeout(400)
        assert posts == []
    finally:
        page.close()
        ctx.close()


def test_mdb_server_choice_wins(chromium, rig):
    """If the server already holds a choice for a chat, migration does not overwrite it."""
    rig.make_chat("mdb_srv_wins.json")
    rig.api("/api/chat-model-choice", {
        "chat": "mdb_srv_wins.json", "agent_id": "m0", "model": "mistral"
    })
    old_map = {"mdb_srv_wins.json": {"m0": "qwen2.5-coder"}}
    page = _open_page(
        chromium,
        rig,
        wait_stream=False,
        init_script=f"localStorage.setItem('hyperrelay_chat_active_models', {json.dumps(json.dumps(old_map))});",
    )
    try:
        page.wait_for_function(
            "() => localStorage.getItem('hyperrelay_chat_active_models') === null",
            timeout=10000,
        )
        srv = rig.api("/api/chat-model-choice?chat=mdb_srv_wins.json")
        assert srv["choices"]["m0"]["model"] == "mistral"
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_old_map_move_fails_kept(chromium, rig):
    """If the migration POST fails, the localStorage key is kept for the next load."""
    rig.make_chat("mdb_mig_fail.json")
    old_map = {"mdb_mig_fail.json": {"m0": "qwen2.5-coder"}}

    def _fail_post(page):
        def _h(route):
            if route.request.method == "POST" and "/api/chat-model-choice" in route.request.url:
                route.fulfill(status=503, content_type="application/json", body='{"error":"offline"}')
                return
            route.continue_()

        page.route("**/api/chat-model-choice*", _h)

    page = _open_page(
        chromium,
        rig,
        wait_stream=False,
        init_script=f"localStorage.setItem('hyperrelay_chat_active_models', {json.dumps(json.dumps(old_map))});",
        on_route=_fail_post,
    )
    try:
        page.wait_for_timeout(600)
        kept = page.evaluate("localStorage.getItem('hyperrelay_chat_active_models')")
        assert kept is not None
        assert "mdb_mig_fail.json" in kept
        assert page.errors == []
    finally:
        _close(page)


# ===================================================================
# Row 3: Chat rename (B1)
# ===================================================================

def test_mdb_rename_keeps_choice(rig):
    """Renaming a chat via POST /api/chats/rename carries model-choice.json automatically."""
    rig.make_chat("mdb_ren_old.json")
    try:
        rig.api("/api/chats/delete", {"name": "mdb_ren_new.json"})
    except Exception:
        pass
    rig.api("/api/chat-model-choice", {
        "chat": "mdb_ren_old.json", "agent_id": "m0", "model": "qwen2.5-coder"
    })
    res = rig.api("/api/chats/rename", {"old_name": "mdb_ren_old.json", "new_name": "mdb_ren_new.json"})
    assert res["status"] == "renamed"
    after = rig.api("/api/chat-model-choice?chat=mdb_ren_new.json")
    assert after["exists"] is True
    assert after["choices"]["m0"]["model"] == "qwen2.5-coder"


def test_mdb_rename_move_fails_default(rig):
    """If the .pinpals folder fails to move on rename, the renamed chat opens on Default with no error."""
    from server import chat_model_choice as cmc

    rig.make_chat("mdb_renfail_old.json")
    try:
        rig.api("/api/chats/delete", {"name": "mdb_renfail_new.json"})
    except Exception:
        pass
    rig.api("/api/chat-model-choice", {
        "chat": "mdb_renfail_old.json", "agent_id": "m0", "model": "qwen2.5-coder"
    })
    # Simulate a failed folder move by renaming only the chat file without moving .pinpals
    old_p = os.path.join(rig.chats_dir, "mdb_renfail_old.json")
    new_p = os.path.join(rig.chats_dir, "mdb_renfail_new.json")
    os.rename(old_p, new_p)
    assert not cmc.choice_file_path(rig.chats_dir, "mdb_renfail_new.json").exists()
    after = rig.api("/api/chat-model-choice?chat=mdb_renfail_new.json")
    assert after["exists"] is True
    assert after["choices"] == {}


# ===================================================================
# Row 4: Save as default (B4)
# ===================================================================

def test_mdb_save_same_is_off(chromium, rig):
    """When the chat is on Default (same model as seat default), Save as default is disabled."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0")], active_id="m0")
    rig.make_chat("mdb_save_off.json")
    page = _open_page(chromium, rig, wait_stream=False)
    try:
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb_save_off.json';
                await window.ChatModelChoice.loadChat('mdb_save_off.json');
            }"""
        )
        _populate_chat_menu(page, "m0")
        assert page.locator("[data-chat-model-save-default]").is_disabled()
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_save_words(chromium, rig):
    """Save as default shows 'Model: <old> -> <new>', saves seat default, clears override, shows 'Saved as <seat>'s default'."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0")], active_id="m0")
    rig.make_chat("mdb_save_ok.json")
    page = _open_page(chromium, rig, wait_stream=True)
    try:
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb_save_ok.json';
                await window.ChatModelChoice.loadChat('mdb_save_ok.json');
            }"""
        )
        _populate_chat_menu(page, "m0")
        page.locator("#chat-model-selector").select_option("qwen2.5-coder")
        page.wait_for_function("() => !document.querySelector('[data-chat-model-save-default]').disabled", timeout=10000)

        page.locator("[data-chat-model-save-default]").click()
        diff = page.locator("[data-chat-model-save-diff]")
        page.wait_for_function("() => !document.querySelector('[data-chat-model-save-confirm]').hidden", timeout=10000)
        assert "Model: llama3.3 -> qwen2.5-coder" in diff.text_content()

        page.locator("[data-chat-model-save-confirm-btn]").click()
        page.wait_for_function(
            "() => { var n = document.querySelector('[data-chat-model-notice]');"
            " return !!n && !n.hidden && n.textContent.indexOf(\"Saved as Local 0's default\") !== -1; }",
            timeout=15000,
        )
        # Seat default updated on server; chat back on Default
        m0 = next(a for a in rig.agents() if a["id"] == "m0")
        assert m0["model"] == "qwen2.5-coder"
        assert page.evaluate("window.getChatActiveModel('mdb_save_ok.json', 'm0')") is None
        assert page.locator("[data-chat-model-changed]").is_hidden()
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_save_claude_code(chromium, rig):
    """Save as default on a Claude Code seat writes parameters.claude_code_model and syncs model."""
    rig.reset_agents([_claude_code(9, alias="sonnet", name="Claude Code Seat")], active_id="cc9")
    rig.make_chat("mdb_save_cc.json")
    page = _open_page(chromium, rig, wait_stream=True)
    try:
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb_save_cc.json';
                await window.ChatModelChoice.loadChat('mdb_save_cc.json');
            }"""
        )
        _populate_chat_menu(page, "cc9")
        page.locator("#chat-model-selector").select_option("opus")
        page.wait_for_function("() => !document.querySelector('[data-chat-model-save-default]').disabled", timeout=10000)
        page.locator("[data-chat-model-save-default]").click()
        page.locator("[data-chat-model-save-confirm-btn]").click()
        page.wait_for_function(
            "() => { var n = document.querySelector('[data-chat-model-notice]');"
            " return !!n && !n.hidden && n.textContent.indexOf(\"Saved as Claude Code Seat's default\") !== -1; }",
            timeout=15000,
        )
        cc9 = next(a for a in rig.agents() if a["id"] == "cc9")
        assert cc9["parameters"]["claude_code_model"] == "opus"
        assert cc9["model"] == "opus"
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_save_seat_gone_words(chromium, rig):
    """If the seat was deleted before Save as default completes, refuse in words and keep the override."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0"), _ollama(1, name="Keep 1")], active_id="m0")
    rig.make_chat("mdb_save_gone.json")
    page = _open_page(chromium, rig, wait_stream=False)
    try:
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb_save_gone.json';
                await window.ChatModelChoice.loadChat('mdb_save_gone.json');
            }"""
        )
        _populate_chat_menu(page, "m0")
        page.locator("#chat-model-selector").select_option("qwen2.5-coder")
        page.wait_for_function("() => !document.querySelector('[data-chat-model-save-default]').disabled", timeout=10000)
        page.locator("[data-chat-model-save-default]").click()

        # Delete m0 on server while confirm bar is open
        rig.api("/api/agents/manage", {"action": "delete", "agent_id": "m0"})
        page.locator("[data-chat-model-save-confirm-btn]").click()
        page.wait_for_function(
            "() => { var n = document.querySelector('[data-chat-model-notice]');"
            " return !!n && !n.hidden && n.textContent.toLowerCase().indexOf('deleted') !== -1; }",
            timeout=10000,
        )
        assert page.evaluate("window.getChatActiveModel('mdb_save_gone.json', 'm0')") == "qwen2.5-coder"
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_save_stale_reloads(chromium, rig):
    """If another window changed the seat's default first, Save as default refuses, says so, and reloads."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0")], active_id="m0")
    rig.make_chat("mdb_save_stale.json")
    page = _open_page(chromium, rig, wait_stream=False)
    try:
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb_save_stale.json';
                await window.ChatModelChoice.loadChat('mdb_save_stale.json');
            }"""
        )
        _populate_chat_menu(page, "m0")
        page.locator("#chat-model-selector").select_option("qwen2.5-coder")
        page.wait_for_function("() => !document.querySelector('[data-chat-model-save-default]').disabled", timeout=10000)
        page.locator("[data-chat-model-save-default]").click()

        # Another window changes m0's default to mistral first
        rig.api("/api/agents/manage", {
            "action": "update", "agent_id": "m0", "agent": {"model": "mistral"}
        })
        page.locator("[data-chat-model-save-confirm-btn]").click()
        page.wait_for_function(
            "() => { var n = document.querySelector('[data-chat-model-notice]');"
            " return !!n && !n.hidden && n.textContent.toLowerCase().indexOf('another window') !== -1; }",
            timeout=10000,
        )
        # Newer edit stands on server; this chat's override stays
        m0 = next(a for a in rig.agents() if a["id"] == "m0")
        assert m0["model"] == "mistral"
        assert page.evaluate("window.getChatActiveModel('mdb_save_stale.json', 'm0')") == "qwen2.5-coder"
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_save_fails_words(chromium, rig):
    """If Save as default POST fails, show the server's error words and keep the override."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0")], active_id="m0")
    rig.make_chat("mdb_save_fail.json")
    page = _open_page(chromium, rig, wait_stream=False)
    try:
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb_save_fail.json';
                await window.ChatModelChoice.loadChat('mdb_save_fail.json');
            }"""
        )
        _populate_chat_menu(page, "m0")
        page.locator("#chat-model-selector").select_option("qwen2.5-coder")
        page.wait_for_function("() => !document.querySelector('[data-chat-model-save-default]').disabled", timeout=10000)
        page.route(
            "**/api/agents/manage",
            lambda r: r.fulfill(
                status=400,
                content_type="application/json",
                body=json.dumps({"error": "Seat locked by policy"}),
            ),
        )
        page.locator("[data-chat-model-save-default]").click()
        page.locator("[data-chat-model-save-confirm-btn]").click()
        page.wait_for_function(
            "() => { var n = document.querySelector('[data-chat-model-notice]');"
            " return !!n && !n.hidden && n.textContent.indexOf('Seat locked by policy') !== -1; }",
            timeout=10000,
        )
        assert page.evaluate("window.getChatActiveModel('mdb_save_fail.json', 'm0')") == "qwen2.5-coder"
        assert page.errors == []
    finally:
        _close(page)


# ===================================================================
# Row 5: Quiet default-changed line (B5)
# ===================================================================

def test_mdb_quiet_line_words(chromium, rig):
    """Default changed elsewhere on picked seat while chat is on Default -> quiet line, no pop-up; overridden chat shows nothing."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0")], active_id="m0")
    rig.make_chat("mdb_quiet.json")
    page = _open_page(chromium, rig, wait_stream=True)
    try:
        dialogs = []
        page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb_quiet.json';
                window.activeAgentId = 'm0';
                await window.ChatModelChoice.loadChat('mdb_quiet.json');
            }"""
        )
        _populate_chat_menu(page, "m0")

        # Update default on server while chat is on Default
        rig.api("/api/agents/manage", {
            "action": "update", "agent_id": "m0", "agent": {"model": "qwen2.5-coder"}
        })
        page.wait_for_function(
            "() => { var ls = document.querySelectorAll('[data-default-changed-line]');"
            " return ls.length === 1 && ls[0].textContent.indexOf(\"Local 0's default is now qwen2.5-coder.\") !== -1; }",
            timeout=15000,
        )
        assert dialogs == []

        # Now set an override on this chat, then change default again -> NO new quiet line, override kept
        _populate_chat_menu(page, "m0")
        page.locator("#chat-model-selector").select_option("llama3.3")
        page.wait_for_timeout(300)
        rig.api("/api/agents/manage", {
            "action": "update", "agent_id": "m0", "agent": {"model": "mistral"}
        })
        page.wait_for_function(
            "() => { var a = (window._cachedAgents || []).find(function(x){return x.id === 'm0';});"
            " return !!a && a.model === 'mistral'; }",
            timeout=15000,
        )
        page.wait_for_timeout(300)
        assert page.locator("[data-default-changed-line]").count() == 1
        assert page.evaluate("window.getChatActiveModel('mdb_quiet.json', 'm0')") == "llama3.3"
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_other_seat_no_line(chromium, rig):
    """Changing the default of a seat NOT picked in this chat shows no quiet line."""
    rig.reset_agents([
        _ollama(0, model="llama3.3", name="Picked 0"),
        _ollama(1, model="llama3.3", name="Other 1"),
    ], active_id="m0")
    rig.make_chat("mdb_other_seat.json")
    page = _open_page(chromium, rig, wait_stream=True)
    try:
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb_other_seat.json';
                window.activeAgentId = 'm0';
                await window.ChatModelChoice.loadChat('mdb_other_seat.json');
            }"""
        )
        _populate_chat_menu(page, "m0")
        rig.api("/api/agents/manage", {
            "action": "update", "agent_id": "m1", "agent": {"model": "mistral"}
        })
        page.wait_for_function(
            "() => { var a = (window._cachedAgents || []).find(function(x){return x.id === 'm1';});"
            " return !!a && a.model === 'mistral'; }",
            timeout=15000,
        )
        page.wait_for_timeout(300)
        assert page.locator("[data-default-changed-line]").count() == 0
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_line_once(chromium, rig):
    """A replayed roster_changed / roster-updated event shows the quiet line only once."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0")], active_id="m0")
    rig.make_chat("mdb_once_line.json")
    page = _open_page(chromium, rig, wait_stream=True)
    try:
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb_once_line.json';
                window.activeAgentId = 'm0';
                await window.ChatModelChoice.loadChat('mdb_once_line.json');
            }"""
        )
        _populate_chat_menu(page, "m0")
        rig.api("/api/agents/manage", {
            "action": "update", "agent_id": "m0", "agent": {"model": "qwen2.5-coder"}
        })
        page.wait_for_function(
            "() => document.querySelectorAll('[data-default-changed-line]').length === 1",
            timeout=15000,
        )
        # Replay the same roster-updated event twice
        page.evaluate(
            """() => {
                document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated', {
                    detail: { agents: window._cachedAgents, events: [{ seat: 'm0', change: 'edited' }] }
                }));
                document.dispatchEvent(new CustomEvent('hyperrelay:roster-updated', {
                    detail: { agents: window._cachedAgents, events: [{ seat: 'm0', change: 'edited' }] }
                }));
            }"""
        )
        page.wait_for_timeout(300)
        assert page.locator("[data-default-changed-line]").count() == 1
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_line_not_mid_reply(chromium, rig):
    """While a reply is streaming, the quiet line waits until streaming finishes (never mid-reply)."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0")], active_id="m0")
    rig.make_chat("mdb_mid_reply.json")
    page = _open_page(chromium, rig, wait_stream=True)
    try:
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb_mid_reply.json';
                window.activeAgentId = 'm0';
                await window.ChatModelChoice.loadChat('mdb_mid_reply.json');
                // Simulate an active streaming reply indicator
                var ind = document.createElement('div');
                ind.id = 'test-active-stream';
                ind.className = 'streaming-indicator';
                document.body.appendChild(ind);
            }"""
        )
        _populate_chat_menu(page, "m0")
        rig.api("/api/agents/manage", {
            "action": "update", "agent_id": "m0", "agent": {"model": "mistral"}
        })
        page.wait_for_function(
            "() => { var a = (window._cachedAgents || []).find(function(x){return x.id === 'm0';});"
            " return !!a && a.model === 'mistral'; }",
            timeout=15000,
        )
        page.wait_for_timeout(300)
        # Mid-reply: quiet line NOT shown yet
        assert page.locator("[data-default-changed-line]").count() == 0

        # Reply finishes: quiet line now appears for the next message
        page.evaluate(
            """() => {
                var ind = document.getElementById('test-active-stream');
                if (ind) ind.classList.add('hidden');
                document.dispatchEvent(new CustomEvent('hyperrelay:stream-done'));
            }"""
        )
        page.wait_for_function(
            "() => { var ls = document.querySelectorAll('[data-default-changed-line]');"
            " return ls.length === 1 && ls[0].textContent.indexOf(\"Local 0's default is now mistral.\") !== -1; }",
            timeout=10000,
        )
        assert page.errors == []
    finally:
        _close(page)


# ===================================================================
# Row 6: Phone model sheet at 390 px (B3)
# ===================================================================

def test_mdb_phone_words(chromium, rig):
    """At 390 px, phone model sheet shows Default --, changed mark, Back to default, Save as default on screen and tappable."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb_phone.json")
    page = _open_page(chromium, rig, viewport=PHONE, wait_stream=False)
    try:
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb_phone.json';
                window.activeAgentId = 'm0';
                await window.ChatModelChoice.loadChat('mdb_phone.json');
                window.PhoneShell.openSheet('model');
            }"""
        )
        page.wait_for_function(
            "() => document.querySelector('[data-phone-model-select] option[value=\"qwen2.5-coder\"]') !== null",
            timeout=15000,
        )
        default_opt = page.evaluate("document.querySelector('[data-phone-model-select] option').textContent")
        assert default_opt.startswith("Default -- llama3.3"), default_opt

        # Pick override on phone -> changed mark, Back to default, Save as default visible & tappable
        page.locator("[data-phone-model-select]").select_option("qwen2.5-coder")
        page.wait_for_function(
            "() => !document.querySelector('[data-phone-model-changed]').hidden"
            " && !document.querySelector('[data-phone-model-reset]').hidden"
            " && !document.querySelector('[data-phone-model-save-default]').disabled",
            timeout=10000,
        )
        # Verify all controls fit within 390 px viewport with nothing cut off
        rects = page.evaluate(
            """() => {
                var ids = ['[data-phone-model-select]', '[data-phone-model-changed]',
                           '[data-phone-model-reset]', '[data-phone-model-save-default]'];
                return ids.map(function (sel) {
                    var n = document.querySelector(sel);
                    var r = n.getBoundingClientRect();
                    return { sel: sel, left: r.left, right: r.right, width: r.width, height: r.height, text: n.textContent.trim() };
                });
            }"""
        )
        for r in rects:
            assert r["left"] >= 0 and r["right"] <= 391, r
            assert r["width"] > 0 and r["height"] > 0, r
        assert any(r["sel"] == "[data-phone-model-reset]" and r["height"] >= 40 for r in rects), rects
        assert any(r["sel"] == "[data-phone-model-save-default]" and r["height"] >= 40 for r in rects), rects

        # Capture 390 px evidence screenshot
        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(EVIDENCE_DIR / "phone-390-model-sheet.png"))

        # Tap Back to default on phone
        page.locator("[data-phone-model-reset]").click()
        page.wait_for_function(
            "() => document.querySelector('[data-phone-model-select]').value === '__default__'"
            " && document.querySelector('[data-phone-model-changed]').hidden",
            timeout=10000,
        )
        assert page.errors == []
    finally:
        _close(page)


def test_mdb_phone_to_desktop(chromium, rig):
    """A choice made on the 390 px phone sheet shows on desktop when desktop opens or focuses that chat."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb_p2d.json")
    phone = _open_page(chromium, rig, viewport=PHONE, wait_stream=False)
    desk = _open_page(chromium, rig, viewport=DESKTOP, wait_stream=False)
    try:
        phone.evaluate(
            """async () => {
                window.currentChat = 'mdb_p2d.json';
                window.activeAgentId = 'm0';
                await window.ChatModelChoice.loadChat('mdb_p2d.json');
                window.PhoneShell.openSheet('model');
            }"""
        )
        desk.evaluate(
            """async () => {
                window.currentChat = 'mdb_p2d.json';
                window.activeAgentId = 'm0';
                await window.ChatModelChoice.loadChat('mdb_p2d.json');
            }"""
        )
        phone.wait_for_function(
            "() => document.querySelector('[data-phone-model-select] option[value=\"mistral\"]') !== null",
            timeout=15000,
        )
        phone.locator("[data-phone-model-select]").select_option("mistral")
        phone.wait_for_timeout(300)

        # Desktop focuses the chat -> picks up mistral with changed mark
        desk.evaluate("window.dispatchEvent(new Event('focus'));")
        desk.wait_for_function(
            "() => window.getChatActiveModel('mdb_p2d.json', 'm0') === 'mistral'"
            " && document.getElementById('chat-model-selector').value === 'mistral'"
            " && !document.querySelector('[data-chat-model-changed]').hidden",
            timeout=15000,
        )
        assert phone.errors == [] and desk.errors == []
    finally:
        _close(phone)
        _close(desk)
