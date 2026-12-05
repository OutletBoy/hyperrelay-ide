"""modeldefaults part b2 -- Reasoning effort level per chat (desktop + 390 px phone).

Plan: docs/PLANS/ide-product/2026-11-22-modeldefaults-settings-hold-each-seats-defaults-the-chat-overrides.md
Revision 2026-11-22 20:46 (part b2, E1-E4).
Covers all 27 Inputs-table test_mdb2_... cases against the real server, a temp
user-data home with local keyless models (no real keys), and headless Chromium
on 1280x800 desktop and 390x844 phone viewports.

Run: py -m pytest tests/settings_redesign/test_modeldefaults_b2.py -q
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
EVIDENCE_DIR = Path("C:/tmp/modeldefaults-b2-work")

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
        handle, self.log_path = tempfile.mkstemp(prefix="hr-md-b2-srv-", suffix=".log")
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


def _claude_code(idx=9, alias="sonnet", name="Claude Code Seat", effort="high"):
    params = {"claude_code_model": alias}
    if effort:
        params["reasoning_effort"] = effort
    return {
        "id": "cc%d" % idx,
        "name": name,
        "provider": "claude_code",
        "model": alias,
        "api_key": "",
        "enabled": True,
        "parameters": params,
    }


class _Rig:
    def __init__(self):
        self.home = tempfile.mkdtemp(prefix="hr-md-b2-home-")
        os.makedirs(os.path.join(self.home, "relay"))
        self.project = harness.make_project()
        with open(os.path.join(self.home, "relay", "last_opened.json"), "w", encoding="utf-8") as f:
            json.dump({"last_project": self.project}, f)
        _seed_agents(self.home, [_ollama(0), _ollama(1), _claude_code(9)], active_id="m0")
        self.server = _HomeServer(self.project, self.home).start()
        try:
            self.api("/api/chats", {"name": "default.json"})
        except Exception:
            pass

    @property
    def url(self):
        return self.server.url

    @property
    def chats_dir(self):
        return self.api("/api/chats/location")["path"]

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
        {"model_id": "sonnet", "display_name": "Claude Sonnet"},
        {"model_id": "opus", "display_name": "Claude Opus"},
    ],
}

_DEFAULT_CAPS = {
    "m0": {
        "supports_reasoning_effort": True,
        "effort_levels": ["low", "medium", "high"],
        "effort_default": "medium",
        "is_max_effort_capable": False,
        "temperature_max": 2.0,
    },
    "m1": {
        "supports_reasoning_effort": True,
        "effort_levels": ["low", "medium", "high", "max"],
        "effort_default": "high",
        "is_max_effort_capable": True,
        "temperature_max": 2.0,
    },
    "cc9": {
        "supports_reasoning_effort": True,
        "effort_levels": ["low", "medium", "high"],
        "effort_default": "high",
        "is_max_effort_capable": False,
        "temperature_max": 1.0,
    },
    "model:llama3.3": {
        "supports_reasoning_effort": True,
        "effort_levels": ["low", "medium", "high"],
        "effort_default": "medium",
    },
    "model:qwen2.5-coder": {
        "supports_reasoning_effort": True,
        "effort_levels": ["low", "medium"],
        "effort_default": "medium",
    },
    "model:mistral": {
        "supports_reasoning_effort": False,
        "effort_levels": [],
        "effort_default": "",
    },
}


def _mock_routes(page, models_by_provider=None, caps=None, cap_status=200, cap_delay_ms=0):
    models_map = models_by_provider if models_by_provider is not None else _DEFAULT_MODELS
    caps_map = caps if caps is not None else _DEFAULT_CAPS

    def _handle_known(route):
        url = route.request.url
        prov = url.split("provider=", 1)[1].split("&", 1)[0] if "provider=" in url else ""
        lst = models_map.get(prov, [])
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
        lst = models_map.get(prov, [])
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"models": lst, "absent_model_ids": []}),
        )

    def _handle_caps(route):
        url = route.request.url
        if "known-models" in url or "live-models" in url or "roster-defaults" in url:
            route.continue_()
            return
        if cap_delay_ms > 0:
            time.sleep(cap_delay_ms / 1000.0)
        if cap_status != 200:
            route.fulfill(status=cap_status, content_type="application/json", body='{"error":"cap failed"}')
            return
        if "/preview" in url:
            model = ""
            if "model=" in url:
                model = url.split("model=", 1)[1].split("&", 1)[0]
            payload = caps_map.get("model:" + model) or caps_map.get(model) or {
                "supports_reasoning_effort": False, "effort_levels": []
            }
            route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))
            return
        tail = url.split("/api/engine-rebuild/agent-capabilities/", 1)[1].split("?", 1)[0]
        payload = caps_map.get(tail) or {"supports_reasoning_effort": False, "effort_levels": []}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))

    page.route("**/api/engine-rebuild/agent-capabilities/known-models*", _handle_known)
    page.route("**/api/agents/refresh-capabilities*", _handle_refresh)
    page.route("**/api/engine-rebuild/agent-capabilities/**", _handle_caps)


def _open_page(
    chromium,
    rig,
    viewport=DESKTOP,
    models_by_provider=None,
    caps=None,
    cap_status=200,
    cap_delay_ms=0,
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
    _mock_routes(page, models_by_provider=models_by_provider, caps=caps,
                 cap_status=cap_status, cap_delay_ms=cap_delay_ms)
    if on_route:
        on_route(page)
    page.goto(rig.url, timeout=120000)
    page.wait_for_function(
        "() => window._cachedAgents !== undefined && typeof window.setChatActiveModel === 'function'"
        " && document.getElementById('chat-model-selector') !== null",
        timeout=90000,
    )
    assert page.evaluate(
        "typeof window.getChatActiveEffort === 'function' && window.ChatEffortMenu !== undefined"
    ), "part b2 effort store/menu not loaded"
    if phone:
        page.wait_for_function("() => document.body.getAttribute('data-shell') === 'phone'", timeout=30000)
    return page


def _close(page):
    ctx = page.context
    page.close()
    ctx.close()


def _activate_chat_and_seat(page, chat_name, agent_id="m0", wait_effort_menu=True):
    page.evaluate(
        """async ([chat, aid]) => {
            window.currentChat = chat;
            window.activeAgentId = aid;
            var t = document.getElementById('target-selector');
            if (t) t.value = aid;
            await window.ChatModelChoice.loadChat(chat);
            if (window._reflectChatModelForActiveAgent) window._reflectChatModelForActiveAgent();
            if (window.ChatEffortMenu && window.ChatEffortMenu.refresh) {
                await window.ChatEffortMenu.refresh(aid);
            }
        }""",
        [chat_name, agent_id],
    )
    if wait_effort_menu:
        page.wait_for_function(
            "() => { var e = document.querySelector('[data-chat-effort-select]');"
            " return !!e && !e.hidden && e.options.length >= 3; }",
            timeout=15000,
        )


def _populate_model_dropdown(page):
    page.evaluate(
        """() => {
            var s = document.getElementById('chat-model-selector');
            if (s) s.dispatchEvent(new Event('focus'));
        }"""
    )
    page.wait_for_function(
        "() => document.querySelectorAll('#chat-model-selector option').length >= 3",
        timeout=15000,
    )


# ===================================================================
# Row 1: A chat's saved effort (E1)
# ===================================================================

def test_mdb2_old_entry_effort_default(rig):
    """An old model-choice.json entry with only model reads effort as absent/Default."""
    from server import chat_model_choice as cmc

    rig.make_chat("mdb2_old.json")
    rig.api("/api/chat-model-choice", {
        "chat": "mdb2_old.json", "agent_id": "m0", "model": "qwen2.5-coder"
    })
    p = cmc.choice_file_path(rig.chats_dir, "mdb2_old.json")
    raw = json.loads(p.read_text(encoding="utf-8"))
    # Strip any effort key to simulate pre-b2 disk record
    raw["choices"]["m0"].pop("effort", None)
    p.write_text(json.dumps(raw), encoding="utf-8")

    data = rig.api("/api/chat-model-choice?chat=mdb2_old.json")
    assert data["choices"]["m0"]["model"] == "qwen2.5-coder"
    assert not data["choices"]["m0"].get("effort")
    # Setting effort preserves existing model
    res = rig.api("/api/chat-model-choice", {
        "chat": "mdb2_old.json", "agent_id": "m0", "effort": "low"
    })
    assert res["choices"]["m0"]["model"] == "qwen2.5-coder"
    assert res["choices"]["m0"]["effort"] == "low"


def test_mdb2_bad_effort_dropped(rig):
    """A non-string effort on disk or POST is dropped to Default cleanly."""
    from server import chat_model_choice as cmc

    rig.make_chat("mdb2_bad_eff.json")
    # Non-string effort via POST -> dropped, never crashes or stores non-string
    res = rig.api("/api/chat-model-choice", {
        "chat": "mdb2_bad_eff.json", "agent_id": "m0", "model": "llama3.3", "effort": 999
    })
    assert res["choices"]["m0"]["model"] == "llama3.3"
    assert not res["choices"]["m0"].get("effort")

    # Non-string effort written directly on disk -> dropped on read
    p = cmc.choice_file_path(rig.chats_dir, "mdb2_bad_eff.json")
    raw = json.loads(p.read_text(encoding="utf-8"))
    raw["choices"]["m0"]["effort"] = ["high"]
    p.write_text(json.dumps(raw), encoding="utf-8")

    data = rig.api("/api/chat-model-choice?chat=mdb2_bad_eff.json")
    assert data["choices"]["m0"]["model"] == "llama3.3"
    assert not data["choices"]["m0"].get("effort")


def test_mdb2_unoffered_effort_words(chromium, rig):
    """A saved effort not offered by the model falls back to Default and says so once."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_unoffered.json")
    rig.api("/api/chat-model-choice", {
        "chat": "mdb2_unoffered.json", "agent_id": "m0", "effort": "max"
    })
    page = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(page, "mdb2_unoffered.json", "m0")
        page.wait_for_function(
            "() => { var n = document.querySelector('[data-chat-model-notice]');"
            " return !!n && !n.hidden && n.textContent.indexOf('llama3.3 does not offer max; using its default.') !== -1; }",
            timeout=10000,
        )
        assert page.evaluate("window.getChatActiveEffort('mdb2_unoffered.json', 'm0')") is None
        assert page.evaluate("document.querySelector('[data-chat-effort-select]').value") == "__default__"
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_write_idempotent(rig):
    """Replaying the same effort write keeps the exact same entry."""
    rig.make_chat("mdb2_idem.json")
    r1 = rig.api("/api/chat-model-choice", {
        "chat": "mdb2_idem.json", "agent_id": "m0", "effort": "low"
    })
    r2 = rig.api("/api/chat-model-choice", {
        "chat": "mdb2_idem.json", "agent_id": "m0", "effort": "low"
    })
    assert r1["choices"]["m0"]["effort"] == "low"
    assert r2["choices"]["m0"]["effort"] == "low"
    assert list(r2["choices"].keys()) == ["m0"]


def test_mdb2_two_windows_effort(chromium, rig):
    """Two windows on one chat share server-stored effort; last write wins on open or focus."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_two_win.json")
    win_a = _open_page(chromium, rig)
    win_b = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(win_a, "mdb2_two_win.json", "m0")
        _activate_chat_and_seat(win_b, "mdb2_two_win.json", "m0")

        win_a.locator("[data-chat-effort-select]").select_option("low")
        win_a.wait_for_timeout(300)

        win_b.evaluate("window.dispatchEvent(new Event('focus'));")
        win_b.wait_for_function(
            "() => window.getChatActiveEffort('mdb2_two_win.json', 'm0') === 'low'"
            " && document.querySelector('[data-chat-effort-select]').value === 'low'",
            timeout=10000,
        )
        assert win_a.errors == [] and win_b.errors == []
    finally:
        _close(win_a)
        _close(win_b)


def test_mdb2_write_fails_words(chromium, rig):
    """Failed effort write keeps choice in this window, says so once, and retries on next change."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_wfail.json")
    fail_post = [True]

    def _route(page):
        def _h(route):
            if route.request.method == "POST" and "/api/chat-model-choice" in route.request.url:
                if fail_post[0]:
                    route.fulfill(status=503, content_type="application/json", body='{"error":"busy"}')
                    return
            route.continue_()

        page.route("**/api/chat-model-choice*", _h)

    page = _open_page(chromium, rig, on_route=_route)
    try:
        _activate_chat_and_seat(page, "mdb2_wfail.json", "m0")
        page.locator("[data-chat-effort-select]").select_option("low")
        page.wait_for_function(
            "() => { var n = document.querySelector('[data-chat-model-notice]');"
            " return !!n && !n.hidden && n.textContent.indexOf(\"Could not save this chat's model choice; it holds in this window only.\") !== -1; }",
            timeout=10000,
        )
        assert page.evaluate("window.getChatActiveEffort('mdb2_wfail.json', 'm0')") == "low"
        assert page.evaluate("window.ChatModelChoice.writeFailNoticeCount()") == 1

        # Second failure does not duplicate warning
        page.locator("[data-chat-effort-select]").select_option("medium")
        page.wait_for_timeout(300)
        assert page.evaluate("window.ChatModelChoice.writeFailNoticeCount()") == 1

        # Next change retries and persists
        fail_post[0] = False
        page.locator("[data-chat-effort-select]").select_option("low")
        page.wait_for_timeout(400)
        saved = rig.api("/api/chat-model-choice?chat=mdb2_wfail.json")
        assert saved["choices"]["m0"]["effort"] == "low"
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_changed_mark_effort(chromium, rig):
    """An effort-only override reveals the 'changed' mark and 'Back to default', which clears it."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_mark_eff.json")
    page = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(page, "mdb2_mark_eff.json", "m0")
        assert page.locator("[data-chat-model-changed]").is_hidden()

        page.locator("[data-chat-effort-select]").select_option("low")
        page.wait_for_function(
            "() => !document.querySelector('[data-chat-model-changed]').hidden"
            " && !document.querySelector('[data-chat-model-reset]').hidden",
            timeout=10000,
        )
        page.locator("[data-chat-model-reset]").click()
        page.wait_for_function(
            "() => document.querySelector('[data-chat-model-changed]').hidden"
            " && document.querySelector('[data-chat-effort-select]').value === '__default__'"
            " && window.getChatActiveEffort('mdb2_mark_eff.json', 'm0') === undefined",
            timeout=10000,
        )
        assert page.errors == []
    finally:
        _close(page)


# ===================================================================
# Row 2: Offered levels (E2)
# ===================================================================

def test_mdb2_no_capability_no_menu(chromium, rig):
    """When capability reports supports_reasoning_effort=False, no effort menu is shown."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="")], active_id="m0")
    rig.make_chat("mdb2_nocap.json")
    caps = {"m0": {"supports_reasoning_effort": False, "effort_levels": []}}
    page = _open_page(chromium, rig, caps=caps)
    try:
        _activate_chat_and_seat(page, "mdb2_nocap.json", "m0", wait_effort_menu=False)
        assert page.locator("[data-chat-effort-select]").is_hidden()
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_bad_levels_no_menu(chromium, rig):
    """Malformed effort_levels (non-array or invalid items) hides the effort menu."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_badlvl.json")
    caps = {"m0": {"supports_reasoning_effort": True, "effort_levels": "not-a-list"}}
    page = _open_page(chromium, rig, caps=caps)
    try:
        _activate_chat_and_seat(page, "mdb2_badlvl.json", "m0", wait_effort_menu=False)
        assert page.locator("[data-chat-effort-select]").is_hidden()
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_one_level_no_menu(chromium, rig):
    """Mutant target: a model with only ONE offered level shows NO effort menu, while Default names it."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_onelvl.json")
    caps = {"m0": {"supports_reasoning_effort": True, "effort_levels": ["high"], "effort_default": "high"}}
    page = _open_page(chromium, rig, caps=caps)
    try:
        _activate_chat_and_seat(page, "mdb2_onelvl.json", "m0", wait_effort_menu=False)
        assert page.locator("[data-chat-effort-select]").is_hidden()
        first_opt = page.evaluate("document.querySelector('#chat-model-selector option').textContent")
        assert "Default -- llama3.3, high" == first_opt, first_opt
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_model_switch_drops_effort(chromium, rig):
    """Switching to a model that does not offer the chosen effort drops it with the exact line."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="medium")], active_id="m0")
    rig.make_chat("mdb2_switch_drop.json")
    page = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(page, "mdb2_switch_drop.json", "m0")
        _populate_model_dropdown(page)
        # llama3.3 offers [low, medium, high] -> pick high
        page.locator("[data-chat-effort-select]").select_option("high")
        page.wait_for_function("() => window.getChatActiveEffort('mdb2_switch_drop.json', 'm0') === 'high'", timeout=10000)

        # Switch to qwen2.5-coder which offers only [low, medium] (no high!)
        page.locator("#chat-model-selector").select_option("qwen2.5-coder")
        page.wait_for_function(
            "() => { var n = document.querySelector('[data-chat-model-notice]');"
            " return !!n && !n.hidden && n.textContent.indexOf('qwen2.5-coder does not offer high; using its default.') !== -1; }",
            timeout=15000,
        )
        assert page.evaluate("window.getChatActiveEffort('mdb2_switch_drop.json', 'm0')") is None
        opts = page.evaluate(
            "Array.from(document.querySelectorAll('[data-chat-effort-select] option')).map(o => o.value)"
        )
        assert opts == ["__default__", "low", "medium"], opts
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_slow_capability_default(chromium, rig):
    """While capability fetch is slow, menu stays hidden and send omits effort_level; once loaded, menu shows."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_slow.json")
    rig.api("/api/chat-model-choice", {
        "chat": "mdb2_slow.json", "agent_id": "m0", "effort": "low"
    })
    page = _open_page(chromium, rig, cap_delay_ms=1200)
    try:
        # Start loading chat & slow refresh without awaiting completion
        during = page.evaluate(
            """async () => {
                window.currentChat = 'mdb2_slow.json';
                window.activeAgentId = 'm0';
                await window.ChatModelChoice.loadChat('mdb2_slow.json');
                var p = window.ChatEffortMenu.refresh('m0');
                const mod = await import('/js/services/rebuild_stream_keypool.js');
                var payloadDuring = {};
                mod.applyChatTurnChoices(payloadDuring, { chat: 'mdb2_slow.json', agent_id: 'm0' });
                var hiddenDuring = document.querySelector('[data-chat-effort-select]').hidden;
                await p;
                var payloadAfter = {};
                mod.applyChatTurnChoices(payloadAfter, { chat: 'mdb2_slow.json', agent_id: 'm0' });
                return {
                    duringEffort: payloadDuring.effort_level,
                    hiddenDuring: hiddenDuring,
                    afterEffort: payloadAfter.effort_level,
                    hiddenAfter: document.querySelector('[data-chat-effort-select]').hidden
                };
            }"""
        )
        assert during["duringEffort"] is None
        assert during["hiddenDuring"] is True
        assert during["afterEffort"] == "low"
        assert during["hiddenAfter"] is False
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_capability_fails_default(chromium, rig):
    """When capability fetch fails, no effort menu is shown and send omits effort_level."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_capfail.json")
    rig.api("/api/chat-model-choice", {
        "chat": "mdb2_capfail.json", "agent_id": "m0", "effort": "low"
    })
    page = _open_page(chromium, rig, cap_status=500)
    try:
        _activate_chat_and_seat(page, "mdb2_capfail.json", "m0", wait_effort_menu=False)
        assert page.locator("[data-chat-effort-select]").is_hidden()
        sent = page.evaluate(
            """async () => {
                const mod = await import('/js/services/rebuild_stream_keypool.js');
                var payload = {};
                mod.applyChatTurnChoices(payload, { chat: 'mdb2_capfail.json', agent_id: 'm0' });
                return payload;
            }"""
        )
        assert "effort_level" not in sent
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_default_level_words(chromium, rig):
    """Effort menu lists 'Default -- <level>' first followed only by the model's offered levels."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_deflvl.json")
    page = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(page, "mdb2_deflvl.json", "m0")
        opts = page.evaluate(
            "Array.from(document.querySelectorAll('[data-chat-effort-select] option')).map(o => [o.value, o.textContent])"
        )
        assert opts[0] == ["__default__", "Default -- high"], opts
        assert [v for v, _ in opts[1:]] == ["low", "medium", "high"], opts
        assert page.errors == []
    finally:
        _close(page)


# ===================================================================
# Row 3: The send (E3)
# ===================================================================

def test_mdb2_no_override_no_field(chromium, rig):
    """When no override is set, the send payload omits effort_level and model."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_noov.json")
    page = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(page, "mdb2_noov.json", "m0")
        payload = page.evaluate(
            """async () => {
                const mod = await import('/js/services/rebuild_stream_keypool.js');
                var p = {};
                mod.applyChatTurnChoices(p, { chat: 'mdb2_noov.json', agent_id: 'm0' });
                return p;
            }"""
        )
        assert "effort_level" not in payload
        assert "model" not in payload
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_continue_sends_neither(chromium, rig):
    """On a Continue (continue_of set), neither model nor effort_level is sent."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_cont.json")
    page = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(page, "mdb2_cont.json", "m0")
        _populate_model_dropdown(page)
        page.locator("#chat-model-selector").select_option("qwen2.5-coder")
        page.wait_for_timeout(300)
        page.locator("[data-chat-effort-select]").select_option("low")
        page.wait_for_timeout(300)
        payload = page.evaluate(
            """async () => {
                const mod = await import('/js/services/rebuild_stream_keypool.js');
                var p = {};
                mod.applyChatTurnChoices(p, { chat: 'mdb2_cont.json', agent_id: 'm0', continue_of: 'msg_1' });
                return p;
            }"""
        )
        assert "model" not in payload
        assert "effort_level" not in payload
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_handoff_uses_own_seat(chromium, rig):
    """An @handoff turn carries the handed-off seat's own model and effort, never the previous seat's."""
    rig.reset_agents([
        _ollama(0, model="llama3.3", name="Local 0", effort="high"),
        _ollama(1, model="llama3.3", name="Local 1", effort="high"),
    ], active_id="m0")
    rig.make_chat("mdb2_handoff.json")
    page = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(page, "mdb2_handoff.json", "m0")
        page.locator("[data-chat-effort-select]").select_option("low")
        page.wait_for_timeout(200)
        _activate_chat_and_seat(page, "mdb2_handoff.json", "m1")
        page.locator("[data-chat-effort-select]").select_option("max")
        page.wait_for_timeout(200)

        res = page.evaluate(
            """async () => {
                const mod = await import('/js/services/rebuild_stream_keypool.js');
                var p0 = {}, p1 = {};
                mod.applyChatTurnChoices(p0, { chat: 'mdb2_handoff.json', agent_id: 'm0' });
                mod.applyChatTurnChoices(p1, { chat: 'mdb2_handoff.json', agent_id: 'm1' });
                return { p0: p0, p1: p1 };
            }"""
        )
        assert res["p0"].get("effort_level") == "low"
        assert res["p1"].get("effort_level") == "max"
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_label_unchanged(chromium, rig):
    """An effort-only override leaves liveTurnIdentity's model label unchanged."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_label.json")
    page = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(page, "mdb2_label.json", "m0")
        before = page.evaluate(
            """async () => {
                const mod = await import('/js/ui/chat-render.js');
                return mod.liveTurnIdentity('m0');
            }"""
        )
        page.locator("[data-chat-effort-select]").select_option("low")
        page.wait_for_timeout(200)
        after = page.evaluate(
            """async () => {
                const mod = await import('/js/ui/chat-render.js');
                return mod.liveTurnIdentity('m0');
            }"""
        )
        assert before["model"]["id"] == "llama3.3"
        assert after["model"]["id"] == "llama3.3"
        assert after["agentName"] == before["agentName"]
        assert page.errors == []
    finally:
        _close(page)


# ===================================================================
# Row 4: Claude Code seat (E3)
# ===================================================================

def test_mdb2_claude_code_no_effort_menu(chromium, rig):
    """A Claude Code seat shows no effort menu and never sends effort_level."""
    rig.reset_agents([_claude_code(9, alias="sonnet", name="Claude Code Seat", effort="high")], active_id="cc9")
    rig.make_chat("mdb2_cc_no.json")
    page = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(page, "mdb2_cc_no.json", "cc9", wait_effort_menu=False)
        assert page.locator("[data-chat-effort-select]").is_hidden()
        payload = page.evaluate(
            """async () => {
                window._chatActiveEfforts = { 'mdb2_cc_no.json': { cc9: 'low' } };
                const mod = await import('/js/services/rebuild_stream_keypool.js');
                var p = {};
                mod.applyChatTurnChoices(p, { chat: 'mdb2_cc_no.json', agent_id: 'cc9' });
                return p;
            }"""
        )
        assert "effort_level" not in payload
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_claude_code_text(chromium, rig):
    """A Claude Code seat's Default line still names its effort as text."""
    rig.reset_agents([_claude_code(9, alias="sonnet", name="Claude Code Seat", effort="high")], active_id="cc9")
    rig.make_chat("mdb2_cc_txt.json")
    page = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(page, "mdb2_cc_txt.json", "cc9", wait_effort_menu=False)
        first_opt = page.evaluate("document.querySelector('#chat-model-selector option').textContent")
        assert first_opt == "Default -- sonnet, high", first_opt
        assert page.errors == []
    finally:
        _close(page)


# ===================================================================
# Row 5: Save as default carrying effort (E4)
# ===================================================================

def test_mdb2_save_preview_words(chromium, rig):
    """Save as default preview shows 'Effort: <old> -> <new>' (and 'Model: <old> -> <new>' when both change)."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_prev.json")
    page = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(page, "mdb2_prev.json", "m0")
        page.locator("[data-chat-effort-select]").select_option("low")
        page.wait_for_function("() => !document.querySelector('[data-chat-model-save-default]').disabled", timeout=10000)
        page.locator("[data-chat-model-save-default]").click()
        diff_eff = page.locator("[data-chat-model-save-diff]").text_content()
        assert "Effort: high -> low" in diff_eff, diff_eff
        assert "Model:" not in diff_eff, diff_eff

        # Now change model too -> preview shows both Model and Effort
        page.locator("[data-chat-model-save-cancel-btn]").click()
        _populate_model_dropdown(page)
        page.locator("#chat-model-selector").select_option("qwen2.5-coder")
        page.wait_for_timeout(300)
        page.locator("[data-chat-model-save-default]").click()
        diff_both = page.locator("[data-chat-model-save-diff]").text_content()
        assert "Model: llama3.3 -> qwen2.5-coder" in diff_both, diff_both
        assert "Effort: high -> low" in diff_both, diff_both
        assert page.errors == []
    finally:
        _close(page)


def _effort_seat(idx=0, model="claude-sonnet-4-6", name="Local 0", effort="high"):
    """Seat whose provider persists parameters.reasoning_effort in agent_manager (zero network)."""
    return {
        "id": "m%d" % idx,
        "name": name,
        "provider": "anthropic",
        "model": model,
        "api_key": "fixture-no-network",
        "enabled": True,
        "parameters": {"temperature": 0.5, "reasoning_effort": effort},
    }


def test_mdb2_save_effort_only(chromium, rig):
    """An effort-only Save as default writes parameters.reasoning_effort, keeps model, returns chat to Default."""
    rig.reset_agents([_effort_seat(0, model="claude-sonnet-4-6", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_save_eff.json")
    page = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(page, "mdb2_save_eff.json", "m0")
        page.locator("[data-chat-effort-select]").select_option("low")
        page.wait_for_function("() => !document.querySelector('[data-chat-model-save-default]').disabled", timeout=10000)
        page.locator("[data-chat-model-save-default]").click()
        page.locator("[data-chat-model-save-confirm-btn]").click()
        page.wait_for_function(
            "() => { var n = document.querySelector('[data-chat-model-notice]');"
            " return !!n && !n.hidden && n.textContent.indexOf(\"Saved as Local 0's default\") !== -1; }",
            timeout=15000,
        )
        m0 = next(a for a in rig.agents() if a["id"] == "m0")
        assert m0["model"] == "claude-sonnet-4-6"
        assert m0["parameters"]["reasoning_effort"] == "low"
        assert page.evaluate("window.getChatActiveEffort('mdb2_save_eff.json', 'm0')") is None
        assert page.locator("[data-chat-model-changed]").is_hidden()
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_save_unoffered_refused(chromium, rig):
    """Saving an effort level not offered by the seat's model is refused in words and saves nothing."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_save_unoff.json")
    page = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(page, "mdb2_save_unoff.json", "m0")
        res = page.evaluate(
            """async () => {
                return await window.ChatModelMenu.saveAsDefault(
                    'm0', { model: 'llama3.3', effort: 'high' }, { model: '', effort: 'max' }
                );
            }"""
        )
        assert res["ok"] is False
        assert "does not offer" in res["error"].lower()
        m0 = next(a for a in rig.agents() if a["id"] == "m0")
        assert m0["parameters"]["reasoning_effort"] == "high"
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_save_stale_reloads(chromium, rig):
    """If another window changed the seat's default effort first, Save as default refuses, says so, and reloads."""
    rig.reset_agents([_effort_seat(0, model="claude-sonnet-4-6", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_save_stale.json")
    page = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(page, "mdb2_save_stale.json", "m0")
        page.locator("[data-chat-effort-select]").select_option("low")
        page.wait_for_function("() => !document.querySelector('[data-chat-model-save-default]').disabled", timeout=10000)
        page.locator("[data-chat-model-save-default]").click()

        # Another window updates m0's reasoning_effort to medium first
        rig.api("/api/agents/manage", {
            "action": "update",
            "agent_id": "m0",
            "agent": {"parameters": {"temperature": 0.5, "reasoning_effort": "medium"}},
        })
        page.locator("[data-chat-model-save-confirm-btn]").click()
        page.wait_for_function(
            "() => { var n = document.querySelector('[data-chat-model-notice]');"
            " return !!n && !n.hidden && n.textContent.toLowerCase().indexOf('another window') !== -1; }",
            timeout=10000,
        )
        m0 = next(a for a in rig.agents() if a["id"] == "m0")
        assert m0["parameters"]["reasoning_effort"] == "medium"
        assert page.evaluate("window.getChatActiveEffort('mdb2_save_stale.json', 'm0')") == "low"
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_save_fails_words(chromium, rig):
    """If Save as default POST fails on effort save, server words show and override stays."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_save_fail.json")
    page = _open_page(chromium, rig)
    try:
        _activate_chat_and_seat(page, "mdb2_save_fail.json", "m0")
        page.locator("[data-chat-effort-select]").select_option("low")
        page.wait_for_function("() => !document.querySelector('[data-chat-model-save-default]').disabled", timeout=10000)
        page.route(
            "**/api/agents/manage",
            lambda r: r.fulfill(
                status=400,
                content_type="application/json",
                body=json.dumps({"error": "Effort policy locked"}),
            ),
        )
        page.locator("[data-chat-model-save-default]").click()
        page.locator("[data-chat-model-save-confirm-btn]").click()
        page.wait_for_function(
            "() => { var n = document.querySelector('[data-chat-model-notice]');"
            " return !!n && !n.hidden && n.textContent.indexOf('Effort policy locked') !== -1; }",
            timeout=10000,
        )
        assert page.evaluate("window.getChatActiveEffort('mdb2_save_fail.json', 'm0')") == "low"
        assert page.errors == []
    finally:
        _close(page)


# ===================================================================
# Row 6: Phone effort row at 390 px (E2)
# ===================================================================

def test_mdb2_phone_words(chromium, rig):
    """At 390 px, phone sheet shows effort row with Default -- and levels on screen, tappable, nothing cut off."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_phone.json")
    page = _open_page(chromium, rig, viewport=PHONE)
    try:
        page.evaluate(
            """async () => {
                window.currentChat = 'mdb2_phone.json';
                window.activeAgentId = 'm0';
                await window.ChatModelChoice.loadChat('mdb2_phone.json');
                window.PhoneShell.openSheet('model');
            }"""
        )
        page.wait_for_function(
            "() => { var s = document.querySelector('[data-phone-effort-select]');"
            " return !!s && !s.closest('[data-phone-effort-row]').hidden && s.options.length === 4; }",
            timeout=15000,
        )
        first_opt = page.evaluate("document.querySelector('[data-phone-effort-select] option').textContent")
        assert first_opt == "Default -- high", first_opt

        # Pick low effort on phone -> changed mark + Back to default + Save as default appear
        page.locator("[data-phone-effort-select]").select_option("low")
        page.wait_for_function(
            "() => !document.querySelector('[data-phone-model-changed]').hidden"
            " && !document.querySelector('[data-phone-model-reset]').hidden"
            " && !document.querySelector('[data-phone-model-save-default]').disabled",
            timeout=10000,
        )
        rects = page.evaluate(
            """() => {
                var ids = ['[data-phone-effort-select]', '[data-phone-model-changed]',
                           '[data-phone-model-reset]', '[data-phone-model-save-default]'];
                return ids.map(function (sel) {
                    var n = document.querySelector(sel);
                    var r = n.getBoundingClientRect();
                    return { sel: sel, left: r.left, right: r.right, width: r.width, height: r.height };
                });
            }"""
        )
        for r in rects:
            assert r["left"] >= 0 and r["right"] <= 391, r
            assert r["width"] > 0 and r["height"] > 0, r
        assert any(r["sel"] == "[data-phone-effort-select]" and r["height"] >= 40 for r in rects), rects

        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(EVIDENCE_DIR / "phone-390-effort-row.png"))

        # Back to default clears effort too
        page.locator("[data-phone-model-reset]").click()
        page.wait_for_function(
            "() => document.querySelector('[data-phone-effort-select]').value === '__default__'"
            " && document.querySelector('[data-phone-model-changed]').hidden",
            timeout=10000,
        )
        assert page.errors == []
    finally:
        _close(page)


def test_mdb2_phone_to_desktop(chromium, rig):
    """An effort level chosen on the 390 px phone shows on desktop on open or focus."""
    rig.reset_agents([_ollama(0, model="llama3.3", name="Local 0", effort="high")], active_id="m0")
    rig.make_chat("mdb2_p2d.json")
    phone = _open_page(chromium, rig, viewport=PHONE)
    desk = _open_page(chromium, rig, viewport=DESKTOP)
    try:
        phone.evaluate(
            """async () => {
                window.currentChat = 'mdb2_p2d.json';
                window.activeAgentId = 'm0';
                await window.ChatModelChoice.loadChat('mdb2_p2d.json');
                window.PhoneShell.openSheet('model');
            }"""
        )
        _activate_chat_and_seat(desk, "mdb2_p2d.json", "m0")
        phone.wait_for_function(
            "() => { var s = document.querySelector('[data-phone-effort-select]');"
            " return !!s && !s.closest('[data-phone-effort-row]').hidden && s.options.length >= 3; }",
            timeout=15000,
        )
        phone.locator("[data-phone-effort-select]").select_option("low")
        phone.wait_for_timeout(300)

        desk.evaluate("window.dispatchEvent(new Event('focus'));")
        desk.wait_for_function(
            "() => window.getChatActiveEffort('mdb2_p2d.json', 'm0') === 'low'"
            " && document.querySelector('[data-chat-effort-select]').value === 'low'"
            " && !document.querySelector('[data-chat-model-changed]').hidden",
            timeout=15000,
        )
        assert phone.errors == [] and desk.errors == []
    finally:
        _close(phone)
        _close(desk)
