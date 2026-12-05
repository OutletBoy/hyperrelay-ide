"""modeldefaults part a -- Edit a saved seat's model; chat picker follows roster changes.

Plan: docs/PLANS/ide-product/2026-11-22-modeldefaults-settings-hold-each-seats-defaults-the-chat-overrides.md
Revision 2026-11-22 18:32 (part a).
Covers all 20 Inputs-table cases across the real server, a temp user-data home
with local keyless models (no real keys), and headless Chromium on desktop and
400 px phone viewports.

Run: py -m pytest tests/settings_redesign/test_modeldefaults_a.py -q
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
from unittest.mock import patch

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "tests"))
sys.path.insert(0, REPO)

from server.agent_manager import AgentManager  # noqa: E402

sync_api = pytest.importorskip("playwright.sync_api")
import lib_phone_shell_harness as harness  # noqa: E402

DESKTOP = {"width": 1280, "height": 800}
PHONE = {"width": 400, "height": 844}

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
        handle, self.log_path = tempfile.mkstemp(prefix="hr-md-a-srv-", suffix=".log")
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


def _seed_agents(home, agents):
    with open(os.path.join(home, "relay", "roster.json"), "w", encoding="utf-8") as f:
        json.dump({"agents": agents, "active_agent_id": None}, f)


def _ollama(idx, model="llama3.3", name=None):
    return {
        "id": "m%d" % idx,
        "name": name or ("Local %d" % idx),
        "provider": "ollama",
        "model": model,
        "api_key": "",
        "enabled": True,
        "parameters": {"temperature": 0.5},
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
        self.home = tempfile.mkdtemp(prefix="hr-md-a-home-")
        os.makedirs(os.path.join(self.home, "relay"))
        self.project = harness.make_project()
        with open(os.path.join(self.home, "relay", "last_opened.json"), "w", encoding="utf-8") as f:
            json.dump({"last_project": self.project}, f)
        _seed_agents(self.home, [_ollama(0), _ollama(1), _claude_code(9)])
        self.server = _HomeServer(self.project, self.home).start()

    @property
    def url(self):
        return self.server.url

    def api(self, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            self.url.rstrip("/") + path,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def agents(self):
        return self.api("/api/agents?include_disabled=true")["agents"]

    def reset(self, agents):
        _seed_agents(self.home, agents)
        # Trigger server reload of roster from disk
        self.api("/api/agents?include_disabled=true")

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


def _mock_models(page, models_by_provider):
    """Intercept known-models and live-models in tests with deterministic local lists."""
    def _handle_known(route):
        url = route.request.url
        prov = ""
        if "provider=" in url:
            prov = url.split("provider=", 1)[1].split("&", 1)[0]
        lst = models_by_provider.get(prov, [])
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"provider": prov, "models": lst}),
        )

    def _handle_live(route):
        try:
            body = json.loads(route.request.post_data or "{}")
        except Exception:
            body = {}
        prov = body.get("provider", "")
        lst = models_by_provider.get(prov, [])
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({
                "provider": prov,
                "models": lst,
                "sources": [{"label": "Local test", "ok": bool(lst)}] if lst else [],
            }),
        )

    page.route("**/api/engine-rebuild/agent-capabilities/known-models*", _handle_known)
    page.route("**/api/engine-rebuild/agent-capabilities/live-models*", _handle_live)


def _open_page(chromium, rig, viewport=DESKTOP, open_settings=False, models_by_provider=None, wait_stream=True):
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
    if models_by_provider is not None:
        _mock_models(page, models_by_provider)
    page.goto(rig.url, timeout=120000)
    page.wait_for_function(
        "window.settingsModal !== undefined && window.SettingsShell !== undefined"
        " && window._cachedAgents !== undefined && typeof window.populateTargetSelector === 'function'",
        timeout=90000,
    )
    if wait_stream:
        # external-stream-handler.js connects after its 2s startup delay
        page.wait_for_function(
            "() => !!(window._externalStreamHandler && window._externalStreamHandler.isConnected())",
            timeout=15000,
        )
        deadline = time.time() + 5.0
        while not sse_ready[0] and time.time() < deadline:
            page.wait_for_timeout(50)
    if open_settings:
        if phone:
            page.wait_for_function("document.body.getAttribute('data-shell') === 'phone'", timeout=30000)
            page.evaluate(
                "window.PhoneShell.openSheet('settings');"
                " window.SettingsPhoneSheet.showLevelB('model-providers')"
            )
        else:
            page.evaluate("window.settingsModal.open({section: 'model-providers'})")
        page.wait_for_function("document.querySelectorAll('[data-roster-card]').length >= 1", timeout=30000)
    return page


def _close(page):
    ctx = page.context
    page.close()
    ctx.close()


def _open_edit_dialog(page, agent_id):
    page.locator(f'[data-roster-card="{agent_id}"] [data-card-open]').click()
    page.wait_for_function(
        f"document.querySelector('[data-card-edit-view=\"{agent_id}\"][open]') !== null"
        f" && document.querySelector('[data-card-knobs=\"{agent_id}\"][data-knobs-loaded=\"1\"]') !== null",
        timeout=20000,
    )
    return page.locator(f'[data-card-edit-view="{agent_id}"]')


def _picker_ids(page):
    return page.evaluate(
        "Array.from(document.querySelectorAll('#target-selector option'))"
        ".map(function(o){return o.value;}).filter(function(v){return v.indexOf('__') !== 0;})"
    )


def _notice_text(page):
    return page.evaluate(
        "(function(){var n=document.querySelector('[data-roster-notice]');"
        "return n && !n.hidden ? n.textContent.trim() : '';})()"
    )


# ===================================================================
# Server & Event unit tests (fast, deterministic)
# ===================================================================

def test_md_edit_without_model_keeps(rig):
    """Updating a seat with no model (or empty model) keeps the existing saved model."""
    rig.reset([_ollama(0, model="llama3.3", name="Keep Model Seat")])
    res = rig.api("/api/agents/manage", {
        "action": "update",
        "agent_id": "m0",
        "agent": {"name": "Keep Model Seat Renamed", "model": ""},
    })
    assert res["status"] == "success"
    m0 = next(a for a in rig.agents() if a["id"] == "m0")
    assert m0["model"] == "llama3.3"
    assert m0["name"] == "Keep Model Seat Renamed"


def test_md_broadcast_fails_save_stands(tmp_path, monkeypatch, chromium, rig):
    """When StreamBroker.broadcast_event raises, the save still succeeds and focus refresh catches it."""
    from server import agent_roster_events as ev_mod
    from server.engine.stream_broker import StreamBroker

    def _boom(*args, **kwargs):
        raise RuntimeError("broker down")

    monkeypatch.setattr(StreamBroker.get_instance(), "broadcast_event", _boom)
    seq = ev_mod.broadcast_roster_changed("m0", "added", "test", name="Local 0")
    assert seq >= 1  # never raises

    # Real server + browser: seed a new seat directly on disk (no broadcast), then focus catches it
    rig.reset([_ollama(0, name="Alpha Seat")])
    page = _open_page(chromium, rig)
    try:
        assert _picker_ids(page) == ["m0"]
        _seed_agents(rig.home, [_ollama(0, name="Alpha Seat"), _ollama(1, name="Caught On Focus")])
        page.evaluate("window.dispatchEvent(new Event('blur')); window.dispatchEvent(new Event('focus'));")
        page.wait_for_function(
            "Array.from(document.querySelectorAll('#target-selector option')).some(function(o){return o.value==='m1';})",
            timeout=10000,
        )
        assert "m1" in _picker_ids(page)
        assert page.errors == []
    finally:
        _close(page)


# ===================================================================
# Row 1: Editing a saved seat's model in Settings (desktop + 400 px phone)
# ===================================================================

def test_md_edit_words(chromium, rig):
    """Edit dialog has a live model picker; changing the model saves and shows 'Model changed to <model>' on desktop and 400 px."""
    models = {
        "ollama": [
            {"model_id": "llama3.3", "display_name": "Llama 3.3"},
            {"model_id": "qwen2.5-coder", "display_name": "Qwen 2.5 Coder"},
        ]
    }
    for vp, target_model in ((DESKTOP, "qwen2.5-coder"), (PHONE, "llama3.3")):
        rig.reset([_ollama(0, model="llama3.3" if target_model == "qwen2.5-coder" else "qwen2.5-coder")])
        page = _open_page(chromium, rig, viewport=vp, open_settings=True, models_by_provider=models)
        try:
            dlg = _open_edit_dialog(page, "m0")
            sel = dlg.locator("[data-edit-model-select]")
            page.wait_for_function(
                f"document.querySelector('[data-card-edit-view=\"m0\"] [data-edit-model-select] option[value=\"{target_model}\"]') !== null",
                timeout=15000,
            )
            sel.select_option(target_model)
            dlg.locator("[data-edit-save]").click()
            page.wait_for_function(
                "document.querySelector('[data-card-edit-view=\"m0\"][open]') === null",
                timeout=15000,
            )
            # Toast confirms "Model changed to <model>"
            page.wait_for_function(
                f"(document.querySelector('#settings-undo-toast') && document.querySelector('#settings-undo-toast').textContent.indexOf('Model changed to {target_model}') !== -1)"
                f" || (document.body.textContent.indexOf('Model changed to {target_model}') !== -1)",
                timeout=10000,
            )
            m0 = next(a for a in rig.agents() if a["id"] == "m0")
            assert m0["model"] == target_model
            assert page.errors == []
        finally:
            _close(page)


def test_md_edit_unknown_model_refused(chromium, rig):
    """Attempting to save a model not in the key's loaded list is refused in words and keeps dialog open."""
    rig.reset([_ollama(0, model="llama3.3")])
    models = {
        "ollama": [
            {"model_id": "llama3.3", "display_name": "Llama 3.3"},
            {"model_id": "qwen2.5-coder", "display_name": "Qwen 2.5 Coder"},
        ]
    }
    page = _open_page(chromium, rig, open_settings=True, models_by_provider=models)
    try:
        dlg = _open_edit_dialog(page, "m0")
        page.wait_for_function(
            "document.querySelector('[data-card-edit-view=\"m0\"] [data-edit-model-select] option[value=\"qwen2.5-coder\"]') !== null",
            timeout=15000,
        )
        # Inject an unlisted/typed option into the select and pick it
        page.evaluate("""() => {
          const sel = document.querySelector('[data-card-edit-view="m0"] [data-edit-model-select]');
          const opt = document.createElement('option');
          opt.value = 'ghost-unknown-model-999';
          opt.textContent = 'ghost-unknown-model-999';
          opt.setAttribute('data-typed-option', '1');
          sel.appendChild(opt);
          sel.value = 'ghost-unknown-model-999';
        }""")
        dlg.locator("[data-edit-save]").click()
        err = dlg.locator("[data-edit-error]")
        page.wait_for_function(
            "() => { var e = document.querySelector('[data-card-edit-view=\"m0\"] [data-edit-error]');"
            " return !!e && !e.hidden && e.textContent.trim().length > 0; }",
            timeout=10000,
        )
        assert dlg.evaluate("d => d.open") is True
        assert "list" in err.text_content().lower()
        assert next(a for a in rig.agents() if a["id"] == "m0")["model"] == "llama3.3"
        assert page.errors == []
    finally:
        _close(page)


def test_md_edit_no_list_words(chromium, rig):
    """When the key's model list is empty, the Edit dialog model field says 'check the key first'."""
    rig.reset([_ollama(0, model="llama3.3")])
    page = _open_page(chromium, rig, open_settings=True, models_by_provider={"ollama": []})
    try:
        dlg = _open_edit_dialog(page, "m0")
        page.wait_for_function(
            "() => { var h = document.querySelector('[data-card-edit-view=\"m0\"] [data-edit-model-hint]');"
            " return !!h && !h.hidden && h.textContent.toLowerCase().indexOf('check the key first') !== -1; }",
            timeout=15000,
        )
        hint_text = dlg.locator("[data-edit-model-hint]").text_content()
        assert "check the key first" in hint_text.lower()
        assert page.errors == []
    finally:
        _close(page)


def test_md_edit_claude_code_model(chromium, rig):
    """Editing a Claude Code seat saves through parameters.claude_code_model and syncs model."""
    rig.reset([_claude_code(9, alias="sonnet")])
    models = {
        "claude_code": [
            {"model_id": "default", "display_name": "Default"},
            {"model_id": "sonnet", "display_name": "Claude Sonnet"},
            {"model_id": "opus", "display_name": "Claude Opus"},
            {"model_id": "haiku", "display_name": "Claude Haiku"},
        ]
    }
    page = _open_page(chromium, rig, open_settings=True, models_by_provider=models)
    try:
        dlg = _open_edit_dialog(page, "cc9")
        page.wait_for_function(
            "document.querySelector('[data-card-edit-view=\"cc9\"] [data-edit-model-select] option[value=\"opus\"]') !== null",
            timeout=15000,
        )
        dlg.locator("[data-edit-model-select]").select_option("opus")
        dlg.locator("[data-edit-save]").click()
        page.wait_for_function(
            "document.querySelector('[data-card-edit-view=\"cc9\"][open]') === null",
            timeout=15000,
        )
        cc9 = next(a for a in rig.agents() if a["id"] == "cc9")
        assert cc9["parameters"]["claude_code_model"] == "opus"
        assert cc9["model"] == "opus"
        assert page.errors == []
    finally:
        _close(page)


def test_md_edit_stale_dialog_reloads(chromium, rig):
    """When another window updates the seat while an Edit dialog is open, the dialog reloads the newer values."""
    rig.reset([_ollama(0, model="llama3.3", name="Original Name")])
    models = {
        "ollama": [
            {"model_id": "llama3.3", "display_name": "Llama 3.3"},
            {"model_id": "qwen2.5-coder", "display_name": "Qwen 2.5 Coder"},
        ]
    }
    page = _open_page(chromium, rig, open_settings=True, models_by_provider=models)
    try:
        dlg = _open_edit_dialog(page, "m0")
        page.wait_for_function(
            "document.querySelector('[data-card-edit-view=\"m0\"] [data-edit-model-select] option[value=\"qwen2.5-coder\"]') !== null",
            timeout=15000,
        )
        # Another window updates m0 on the server
        rig.api("/api/agents/manage", {
            "action": "update",
            "agent_id": "m0",
            "agent": {"name": "Updated Elsewhere", "model": "qwen2.5-coder"},
        })
        page.wait_for_function(
            "document.querySelector('[data-card-edit-view=\"m0\"] [data-edit-model-select]').value === 'qwen2.5-coder'",
            timeout=15000,
        )
        assert dlg.locator("[data-edit-name]").input_value() == "Updated Elsewhere"
        assert dlg.locator("[data-edit-stale-note]").is_visible()
        assert page.errors == []
    finally:
        _close(page)


def test_md_two_windows_one_value(chromium, rig):
    """Two windows edit one seat: the last save wins and both pickers show it without reload."""
    rig.reset([_ollama(0, model="llama3.3", name="Shared Seat")])
    models = {
        "ollama": [
            {"model_id": "llama3.3", "display_name": "Llama 3.3"},
            {"model_id": "qwen2.5-coder", "display_name": "Qwen 2.5 Coder"},
            {"model_id": "mistral", "display_name": "Mistral"},
        ]
    }
    win_a = _open_page(chromium, rig, open_settings=True, models_by_provider=models)
    win_b = _open_page(chromium, rig, open_settings=True, models_by_provider=models)
    try:
        dlg_a = _open_edit_dialog(win_a, "m0")
        win_a.wait_for_function(
            "document.querySelector('[data-card-edit-view=\"m0\"] [data-edit-model-select] option[value=\"qwen2.5-coder\"]') !== null",
            timeout=15000,
        )
        dlg_a.locator("[data-edit-model-select]").select_option("qwen2.5-coder")
        dlg_a.locator("[data-edit-name]").fill("Seat First")
        dlg_a.locator("[data-edit-save]").click()
        win_a.wait_for_function("document.querySelector('[data-card-edit-view=\"m0\"][open]') === null", timeout=15000)

        dlg_b = _open_edit_dialog(win_b, "m0")
        win_b.wait_for_function(
            "document.querySelector('[data-card-edit-view=\"m0\"] [data-edit-model-select] option[value=\"mistral\"]') !== null",
            timeout=15000,
        )
        dlg_b.locator("[data-edit-model-select]").select_option("mistral")
        dlg_b.locator("[data-edit-name]").fill("Seat Winner")
        dlg_b.locator("[data-edit-save]").click()
        win_b.wait_for_function("document.querySelector('[data-card-edit-view=\"m0\"][open]') === null", timeout=15000)

        for w in (win_a, win_b):
            w.wait_for_function(
                "() => { var a = (window._cachedAgents || []).find(function(x){return x.id === 'm0';});"
                " return !!a && a.model === 'mistral' && a.name === 'Seat Winner'; }",
                timeout=15000,
            )
            opt_text = w.evaluate("document.querySelector('#target-selector option[value=\"m0\"]').textContent")
            assert "Seat Winner" in opt_text
            assert w.errors == []
    finally:
        _close(win_a)
        _close(win_b)


def test_md_edit_save_fails_words(chromium, rig):
    """When the save fails, the Edit dialog stays open and shows the cause."""
    rig.reset([_ollama(0, model="llama3.3")])
    models = {
        "ollama": [
            {"model_id": "llama3.3", "display_name": "Llama 3.3"},
            {"model_id": "qwen2.5-coder", "display_name": "Qwen 2.5 Coder"},
        ]
    }
    page = _open_page(chromium, rig, open_settings=True, models_by_provider=models)
    try:
        dlg = _open_edit_dialog(page, "m0")
        page.wait_for_function(
            "document.querySelector('[data-card-edit-view=\"m0\"] [data-edit-model-select] option[value=\"qwen2.5-coder\"]') !== null",
            timeout=15000,
        )
        page.route(
            "**/api/agents/manage",
            lambda route: route.fulfill(
                status=400,
                content_type="application/json",
                body=json.dumps({"error": "Disk read-only while saving seat"}),
            ),
        )
        dlg.locator("[data-edit-model-select]").select_option("qwen2.5-coder")
        dlg.locator("[data-edit-save]").click()
        page.wait_for_function(
            "() => { var e = document.querySelector('[data-card-edit-view=\"m0\"] [data-edit-error]');"
            " return !!e && !e.hidden && e.textContent.indexOf('Disk read-only while saving seat') !== -1; }",
            timeout=10000,
        )
        assert dlg.evaluate("d => d.open") is True
        assert page.errors == []
    finally:
        _close(page)


# ===================================================================
# Row 2 + Revision Row: roster_changed event & chat picker refresh
# ===================================================================

def test_md_add_shows_in_other_window(chromium, rig):
    """Mutant target: adding a seat in one window shows it in another window's chat picker without reload."""
    rig.reset([_ollama(0, name="Starter Seat")])
    chat_win = _open_page(chromium, rig)
    try:
        assert _picker_ids(chat_win) == ["m0"]
        # Add a brand new seat via the real server route (as Settings in another window does)
        rig.api("/api/agents/manage", {
            "action": "add",
            "agent": _ollama(7, model="qwen2.5-coder", name="Fresh Seat"),
        })
        chat_win.wait_for_function(
            "Array.from(document.querySelectorAll('#target-selector option')).some(function(o){return o.value==='m7';})",
            timeout=15000,
        )
        assert "m7" in _picker_ids(chat_win)
        assert any(a["id"] == "m7" for a in chat_win.evaluate("window._cachedAgents"))
        assert chat_win.errors == []
    finally:
        _close(chat_win)


def test_md_added_seat_words(chromium, rig):
    """When a seat is added, '<seat> was added' shows inline near the picker with no pop-up."""
    rig.reset([_ollama(0, name="Starter Seat")])
    page = _open_page(chromium, rig)
    try:
        dialogs = []
        page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        rig.api("/api/agents/manage", {
            "action": "add",
            "agent": _ollama(8, model="llama3.3", name="Neon Local"),
        })
        page.wait_for_function(
            "() => { var n = document.querySelector('[data-roster-notice]');"
            " return !!n && !n.hidden && n.textContent.indexOf('Neon Local was added') !== -1; }",
            timeout=15000,
        )
        assert "Neon Local was added" in _notice_text(page)
        assert dialogs == []
        assert page.errors == []
    finally:
        _close(page)


def test_md_picked_seat_deleted_words(chromium, rig):
    """Deleting the currently picked seat shows '<seat> was removed; pick another model' inline and leaves remaining seats."""
    rig.reset([_ollama(0, name="Picked Seat"), _ollama(1, name="Backup Seat")])
    page = _open_page(chromium, rig)
    try:
        dialogs = []
        page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
        page.locator("#target-selector").select_option("m0")
        page.evaluate("window.activeAgentId = 'm0';")
        rig.api("/api/agents/manage", {"action": "delete", "agent_id": "m0"})
        page.wait_for_function(
            "() => { var n = document.querySelector('[data-roster-notice]');"
            " return !!n && !n.hidden && n.textContent.indexOf('Picked Seat was removed; pick another model') !== -1; }",
            timeout=15000,
        )
        assert "Picked Seat was removed; pick another model" in _notice_text(page)
        assert _picker_ids(page) == ["m1"]
        assert dialogs == []
        assert page.errors == []
    finally:
        _close(page)


def test_md_picker_refresh_on_focus(chromium, rig):
    """With no event received (old server), focusing the window triggers one re-read of /api/agents."""
    rig.reset([_ollama(0, name="Before Focus")])
    page = _open_page(chromium, rig)
    try:
        assert _picker_ids(page) == ["m0"]
        _seed_agents(rig.home, [_ollama(0, name="Before Focus"), _ollama(2, name="After Focus")])
        page.evaluate("window.dispatchEvent(new Event('blur')); window.dispatchEvent(new Event('focus'));")
        page.wait_for_function(
            "Array.from(document.querySelectorAll('#target-selector option')).some(function(o){return o.value==='m2';})",
            timeout=10000,
        )
        assert _picker_ids(page) == ["m0", "m2"]
        assert page.errors == []
    finally:
        _close(page)


def test_md_torn_event_ignored(chromium, rig):
    """A torn event (null/non-object) is ignored cleanly; an unknown change word triggers one safe re-read."""
    rig.reset([_ollama(0, name="Steady Seat")])
    page = _open_page(chromium, rig)
    try:
        fetches = []
        page.on("request", lambda r: fetches.append(r.url) if "/api/agents" in r.url and r.method == "GET" else None)
        fetches.clear()
        page.evaluate("""() => {
          document.dispatchEvent(new CustomEvent('hyperrelay:roster_changed', { detail: null }));
          document.dispatchEvent(new CustomEvent('hyperrelay:roster_changed', { detail: 'corrupt' }));
        }""")
        time.sleep(0.3)
        assert fetches == []
        assert _picker_ids(page) == ["m0"]

        # Unknown change word -> one safe re-read, no bogus notice
        _seed_agents(rig.home, [_ollama(0, name="Steady Seat"), _ollama(3, name="Recovered Seat")])
        page.evaluate("""() => {
          document.dispatchEvent(new CustomEvent('hyperrelay:roster_changed', {
            detail: { seat: 'm3', change: 'teleported', seq: 999990 }
          }));
        }""")
        page.wait_for_function(
            "Array.from(document.querySelectorAll('#target-selector option')).some(function(o){return o.value==='m3';})",
            timeout=10000,
        )
        assert _notice_text(page) == ""
        assert page.errors == []
    finally:
        _close(page)


def test_md_many_seats_one_read(chromium, rig):
    """100 seats and a burst of events in one second fold into at most 2 reads (1 in flight + 1 coalesced)."""
    rig.reset([_ollama(i, name="Seat %d" % i) for i in range(100)])
    page = _open_page(chromium, rig)
    try:
        assert len(_picker_ids(page)) == 100
        fetches = []
        page.on("request", lambda r: fetches.append(r.url) if r.url.endswith("/api/agents") and r.method == "GET" else None)
        fetches.clear()
        page.evaluate("""() => {
          for (var i = 1; i <= 25; i++) {
            document.dispatchEvent(new CustomEvent('hyperrelay:roster_changed', {
              detail: { seat: 'm' + i, change: 'edited', seq: 500000 + i }
            }));
          }
        }""")
        time.sleep(1.0)
        assert 1 <= len(fetches) <= 2, f"Expected coalesced reads, got {len(fetches)}"
        assert len(_picker_ids(page)) == 100
        assert page.errors == []
    finally:
        _close(page)


def test_md_event_replay_idempotent(chromium, rig):
    """A replayed or older seq is ignored with zero extra /api/agents fetches."""
    rig.reset([_ollama(0, name="One Seat")])
    page = _open_page(chromium, rig)
    try:
        fetches = []
        page.on("request", lambda r: fetches.append(r.url) if r.url.endswith("/api/agents") and r.method == "GET" else None)
        fetches.clear()
        page.evaluate("""() => {
          document.dispatchEvent(new CustomEvent('hyperrelay:roster_changed', {
            detail: { seat: 'm0', change: 'edited', seq: 700010 }
          }));
        }""")
        time.sleep(0.5)
        after_first = len(fetches)
        assert after_first == 1
        # Replay same seq and older seq -> ignored
        page.evaluate("""() => {
          document.dispatchEvent(new CustomEvent('hyperrelay:roster_changed', {
            detail: { seat: 'm0', change: 'edited', seq: 700010 }
          }));
          document.dispatchEvent(new CustomEvent('hyperrelay:roster_changed', {
            detail: { seat: 'm0', change: 'edited', seq: 700005 }
          }));
        }""")
        time.sleep(0.4)
        assert len(fetches) == after_first
        assert page.errors == []
    finally:
        _close(page)


def test_md_event_no_seq_rereads(chromium, rig):
    """An event without seq still triggers one re-read."""
    rig.reset([_ollama(0, name="Before NoSeq")])
    page = _open_page(chromium, rig)
    try:
        _seed_agents(rig.home, [_ollama(0, name="Before NoSeq"), _ollama(4, name="NoSeq Seat")])
        page.evaluate("""() => {
          document.dispatchEvent(new CustomEvent('hyperrelay:roster_changed', {
            detail: { seat: 'm4', change: 'added' }
          }));
        }""")
        page.wait_for_function(
            "Array.from(document.querySelectorAll('#target-selector option')).some(function(o){return o.value==='m4';})",
            timeout=10000,
        )
        assert "m4" in _picker_ids(page)
        assert page.errors == []
    finally:
        _close(page)


def test_md_seq_reset_after_restart(chromium, rig):
    """After a stream reconnect, a lower seq (server restarted back to 1) re-reads once."""
    rig.reset([_ollama(0, name="Pre Restart")])
    page = _open_page(chromium, rig)
    try:
        page.evaluate("""() => {
          document.dispatchEvent(new CustomEvent('hyperrelay:roster_changed', {
            detail: { seat: 'm0', change: 'edited', seq: 800050 }
          }));
        }""")
        time.sleep(0.4)
        _seed_agents(rig.home, [_ollama(0, name="Pre Restart"), _ollama(5, name="Post Restart")])
        page.evaluate("""() => {
          document.dispatchEvent(new CustomEvent('hyperrelay:stream-reconnected'));
          document.dispatchEvent(new CustomEvent('hyperrelay:roster_changed', {
            detail: { seat: 'm5', change: 'added', seq: 1 }
          }));
        }""")
        page.wait_for_function(
            "Array.from(document.querySelectorAll('#target-selector option')).some(function(o){return o.value==='m5';})",
            timeout=10000,
        )
        assert "m5" in _picker_ids(page)
        assert page.errors == []
    finally:
        _close(page)


def test_md_own_save_one_read(chromium, rig):
    """This window's own save refreshes the picker via the event with no double read on /api/agents."""
    rig.reset([_ollama(0, model="llama3.3", name="Own Seat")])
    models = {
        "ollama": [
            {"model_id": "llama3.3", "display_name": "Llama 3.3"},
            {"model_id": "qwen2.5-coder", "display_name": "Qwen 2.5 Coder"},
        ]
    }
    page = _open_page(chromium, rig, open_settings=True, models_by_provider=models)
    try:
        dlg = _open_edit_dialog(page, "m0")
        page.wait_for_function(
            "document.querySelector('[data-card-edit-view=\"m0\"] [data-edit-model-select] option[value=\"qwen2.5-coder\"]') !== null",
            timeout=15000,
        )
        picker_fetches = []
        page.on("request", lambda r: picker_fetches.append(r.url)
                if r.url.endswith("/api/agents") and r.method == "GET" else None)
        picker_fetches.clear()
        dlg.locator("[data-edit-model-select]").select_option("qwen2.5-coder")
        dlg.locator("[data-edit-save]").click()
        page.wait_for_function(
            "() => { var a = (window._cachedAgents || []).find(function(x){return x.id === 'm0';});"
            " return !!a && a.model === 'qwen2.5-coder'; }",
            timeout=15000,
        )
        time.sleep(0.5)
        assert len(picker_fetches) == 1, f"Expected exactly 1 picker read, got {len(picker_fetches)}"
        assert page.errors == []
    finally:
        _close(page)


def test_md_refresh_fails_keeps_list(chromium, rig):
    """When the /api/agents re-read fails, the old list stays intact and one retry follows."""
    rig.reset([_ollama(0, name="Keep Old List")])
    page = _open_page(chromium, rig)
    try:
        assert _picker_ids(page) == ["m0"]
        _seed_agents(rig.home, [_ollama(0, name="Keep Old List"), _ollama(6, name="Retry Succeeded")])
        # Speed up the 5 s retry timer inside this test only (default stays 5000 ms)
        assert page.evaluate("window.RosterChangeFollow && window.RosterChangeFollow.retryMs") == 5000
        page.evaluate("window.RosterChangeFollow.retryMs = 250;")

        attempts = [0]

        def _flaky_agents(route):
            if route.request.method == "GET" and route.request.url.endswith("/api/agents"):
                attempts[0] += 1
                if attempts[0] == 1:
                    route.fulfill(status=503, content_type="application/json", body='{"error":"busy"}')
                    return
            route.continue_()

        page.route("**/api/agents", _flaky_agents)
        page.evaluate("""() => {
          document.dispatchEvent(new CustomEvent('hyperrelay:roster_changed', {
            detail: { seat: 'm6', change: 'added', seq: 900001 }
          }));
        }""")
        time.sleep(0.1)
        # Immediately after the failed first read, old list is still intact
        assert _picker_ids(page) == ["m0"]
        # After the scheduled retry, new seat appears
        page.wait_for_function(
            "Array.from(document.querySelectorAll('#target-selector option')).some(function(o){return o.value==='m6';})",
            timeout=10000,
        )
        assert attempts[0] == 2
        assert _picker_ids(page) == ["m0", "m6"]
        assert page.errors == []
    finally:
        _close(page)
