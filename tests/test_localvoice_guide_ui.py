"""localvoice -- the PC voice setup guide, walked in a real browser.

Plan: docs/PLANS/ide-phone/2026-09-22-localvoice-a-free-pc-voice-for-desktop-and-phone.md
(D1 amended, D3, D4, D5, D7, D10).

The ACTUAL HyperRelay server (tests/lib_phone_shell_harness.py's launcher
pattern: webbrowser neutered, an ephemeral port, never 8080) serves the real
index.html to Chromium through Playwright. Every click is a real mouse click
(desktop) or tap (phone) at the button's centre.

DISCLOSED SUBSTITUTIONS, made in the server process by this file's launcher,
and only these:
- The PC voice's folder is a fresh temp folder, not %LOCALAPPDATA%.
- The downloads come from 127.0.0.1: a python-runtime zip padded to the REAL
  runtime's size, and model files padded to the REAL model sizes, so every
  size the guide states is the real one. Their SHA-256 pins are this file's.
  The download, the fingerprint check and the unpacking are the real code.
- The two setup commands (make the venv, pip install) run a stand-in: a real
  venv from the Python running this test, with the fake kokoro_onnx of
  tests/localvoice_fakes.py (a tone, not speech). The real worker script
  runs in it over the real pipe, so the test sentence is a real WAV played
  by the browser's real audio element.
- The server's own data folder (relay/, config) is a temp folder whose
  last-opened project is a temp project (harness.make_project), so the page
  opens past the welcome screen and nothing in this tree's relay/ changes.
- Phone mode reads "on" while a flag file exists, and a request carrying the
  header X-HR-Test-Device: phone counts as the phone (this PC cannot be
  another device to itself). Nothing else about the routes changes.

Screenshots are saved only when HR_LOCALVOICE_EVIDENCE names a folder; the
build's own set is kept at docs/superpowers/handbacks/localvoice-build-evidence/
(a plain run once wrote over it, which left tracked files changed).

Run: py -m pytest tests/test_localvoice_guide_ui.py -v
"""
import hashlib
import http.server
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import zipfile

import pytest

playwright_api = pytest.importorskip("playwright.sync_api")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib_phone_shell_harness as harness  # noqa: E402
import localvoice_fakes as fakes  # noqa: E402

REPO = harness.REPO_ROOT
sys.path.insert(0, REPO)
from server.localvoice import sources  # noqa: E402

EVIDENCE = os.environ.get("HR_LOCALVOICE_EVIDENCE")  # a folder; screenshots only when set
DESKTOP = {"width": 1280, "height": 800}
PHONE = {"width": 390, "height": 844}
GUIDE_ROW = "speech.pc-voice"

_LAUNCHER = r'''
import json, os, sys, subprocess, webbrowser, runpy
sys.path.insert(0, os.getcwd())
sys.path.insert(0, os.path.join(os.getcwd(), "tests"))
webbrowser.open = lambda *a, **k: True
webbrowser.open_new = lambda *a, **k: True
webbrowser.open_new_tab = lambda *a, **k: True
cfg = json.loads(os.environ["HR_LOCALVOICE_UI"])
import localvoice_fakes as fakes
from server import localvoice
from server.localvoice import sources
from server.routes import localvoice as route
sources.RUNTIME = dict(cfg["runtime"])
sources.MODEL_FILES = tuple(cfg["models"])

def run(cmd, cancelled, timeout):
    """The stand-in for the two setup commands (see the test's docstring)."""
    if "venv" in cmd:
        venv = cmd[-1]
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", "--system-site-packages", venv],
                       check=True, capture_output=True, timeout=180)
        return 0, ""
    if "pip" in cmd:
        pkg = os.path.join(os.path.dirname(os.path.dirname(cmd[0])), "Lib", "site-packages", "kokoro_onnx")
        os.makedirs(pkg, exist_ok=True)
        with open(os.path.join(pkg, "__init__.py"), "w", encoding="utf-8") as handle:
            handle.write(fakes.FAKE_KOKORO)
        return 0, "Successfully installed kokoro-onnx"
    return 1, "unexpected command"

localvoice.set_service(localvoice.Service(root=cfg["root"], run=run))

class _Mode:
    @property
    def is_on(self):
        return os.path.exists(cfg["phone_flag"])

route._phone_mode = lambda: _Mode()
route._device = lambda handler: "phone" if (handler.headers.get("X-HR-Test-Device") == "phone") else "pc"
repo = os.getcwd()
os.chdir(cfg["userdata"])
sys.argv = ["server.py", "--port", "0"]
runpy.run_path(os.path.join(repo, "server.py"), run_name="__main__")
'''


# ------------------------------------------------------------------ files


def _padded_zip(entries, target):
    """A stored zip holding `entries` plus a pad file, exactly `target` bytes."""
    def build(pad):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as archive:
            for name, body in entries.items():
                archive.writestr(name, body)
            archive.writestr("pad.bin", b"\0" * pad)
        return buf.getvalue()
    base = len(build(0))
    body = build(target - base)
    assert len(body) == target, (len(body), target)
    return body


def _write(path, body):
    with open(path, "wb") as handle:
        handle.write(body)
    return {"size": len(body), "sha256": hashlib.sha256(body).hexdigest()}


def _write_padded_model(path, target):
    digest = hashlib.sha256()
    head = fakes.MODEL_BYTES
    zero = b"\0" * (1 << 20)
    with open(path, "wb") as handle:
        handle.write(head)
        digest.update(head)
        left = target - len(head)
        while left > 0:
            chunk = zero[:min(left, len(zero))]
            handle.write(chunk)
            digest.update(chunk)
            left -= len(chunk)
    return {"size": target, "sha256": digest.hexdigest()}


class _Files(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, folder):
        super().__init__(("127.0.0.1", 0), _FilesHandler)
        self.folder = folder
        self.gates = {}            # name -> threading.Event a download waits on halfway
        self.halfway = {}          # name -> threading.Event set when half is sent
        self.requests = []
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def base_url(self):
        return "http://127.0.0.1:%d/" % self.server_address[1]

    def hold(self, name):
        self.gates[name] = threading.Event()
        self.halfway[name] = threading.Event()

    def release(self, name):
        self.gates[name].set()


class _FilesHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        name = self.path.lstrip("/")
        self.server.requests.append(name)
        path = os.path.join(self.server.folder, name)
        if not os.path.isfile(path):
            self.send_response(404)
            self.end_headers()
            return
        size = os.path.getsize(path)
        self.send_response(200)
        self.send_header("Content-Length", str(size))
        self.end_headers()
        sent = 0
        gate = self.server.gates.get(name)
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(1 << 20)
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except OSError:
                    return
                sent += len(chunk)
                if gate is not None and sent >= size // 2 and not gate.is_set():
                    self.server.halfway[name].set()
                    gate.wait(60)


# ------------------------------------------------------------------ fixtures


@pytest.fixture(scope="module")
def world():
    tmp = tempfile.mkdtemp(prefix="hr-localvoice-ui-")
    files = os.path.join(tmp, "files")
    os.makedirs(files)
    runtime = _write(os.path.join(files, "python.zip"),
                     _padded_zip({"python.exe": b"MZ stand-in"}, sources.RUNTIME["size"]))
    real_models = {item["name"]: item["size"] for item in sources.MODEL_FILES}
    model_pin = _write_padded_model(os.path.join(files, "kokoro-v1.0.onnx"), real_models["kokoro-v1.0.onnx"])
    voices = _padded_zip({v + ".npy": b"\x93NUMPY fake" for v in ("af_heart", "am_adam", "bf_emma", "jf_alpha")},
                         real_models["voices-v1.0.bin"])
    voices_pin = _write(os.path.join(files, "voices-v1.0.bin"), voices)
    server_files = _Files(files)
    base = server_files.base_url
    root = os.path.join(tmp, "voices", "kokoro")
    userdata = os.path.join(tmp, "userdata")
    os.makedirs(os.path.join(userdata, "relay"))
    project = harness.make_project()
    with open(os.path.join(userdata, "relay", "last_opened.json"), "w", encoding="utf-8") as handle:
        json.dump({"last_project": project}, handle)
    cfg = {
        "root": root,
        "userdata": userdata,
        "phone_flag": os.path.join(tmp, "phone-mode-on.flag"),
        "runtime": dict(sources.RUNTIME, url=base + "python.zip", **runtime),
        "models": [dict(name="kokoro-v1.0.onnx", url=base + "kokoro-v1.0.onnx", **model_pin),
                   dict(name="voices-v1.0.bin", url=base + "voices-v1.0.bin", **voices_pin)],
    }
    env = dict(os.environ, HR_LOCALVOICE_UI=json.dumps(cfg))
    srv = harness.Server(project)
    srv._launch("hr-localvoice-ui-", _LAUNCHER, env=env)
    if EVIDENCE:
        os.makedirs(EVIDENCE, exist_ok=True)
    try:
        yield {"server": srv, "files": server_files, "root": root, "cfg": cfg, "tmp": tmp}
    finally:
        srv.stop()
        harness.cleanup_project(project)
        server_files.shutdown()
        server_files.server_close()
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture(scope="module")
def pw():
    with playwright_api.sync_playwright() as p:
        browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
        try:
            yield browser
        finally:
            browser.close()


class Page:
    def __init__(self, browser, phone=False, device=None):
        opts = {"viewport": PHONE if phone else DESKTOP}
        if phone:
            opts.update({"is_mobile": True, "has_touch": True, "device_scale_factor": 2})
        if device:
            opts["extra_http_headers"] = {"X-HR-Test-Device": device}
        self.ctx = browser.new_context(**opts)
        self.page = self.ctx.new_page()
        self.phone = phone
        self.errors = []
        self.speaks = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("request", lambda r: self.speaks.append(r.post_data)
                     if r.url.endswith("/api/localvoice/speak") else None)

    def close(self):
        self.ctx.close()


# ------------------------------------------------------------------ helpers


def visible(sel):
    return ("(function(){var a=document.querySelectorAll(%s);"
            "for(var i=0;i<a.length;i++){if(a[i].getClientRects().length)return a[i];}return null;})()"
            % json.dumps(sel))


def in_guide(sel):
    return ("(function(){var g=%s; return g ? g.querySelector(%s) : null;})()"
            % (visible('[data-setting-id="%s"]' % GUIDE_ROW), json.dumps(sel)))


def press(p, js):
    page = p.page
    box = page.evaluate("(function(){var n=%s; if(!n) return null; n.scrollIntoView({block:'center'});"
                        "var r=n.getBoundingClientRect(); return {x:r.left+r.width/2, y:r.top+r.height/2,"
                        " w:r.width, h:r.height, off:!!n.disabled};})()" % js)
    assert box and box["w"] > 0 and box["h"] > 0, "nothing on screen to press: %s" % js
    assert not box["off"], "the button is disabled: %s" % js
    if p.phone:
        page.touchscreen.tap(box["x"], box["y"])
    else:
        page.mouse.click(box["x"], box["y"])


def text(p, js):
    return p.page.evaluate("(function(){var n=%s; return n ? n.innerText : null;})()" % js)


def pills(p):
    return p.page.evaluate("""(function(){var g=%s; var out={}; if(!g) return out;
        g.querySelectorAll('[data-pcvoice-step]').forEach(function(s){
          var b=s.querySelector('[data-pcvoice-pill]'); out[s.getAttribute('data-pcvoice-step')]=b&&b.getAttribute('data-pill');});
        return out;})()""" % visible('[data-setting-id="%s"]' % GUIDE_ROW))


def wait_pill(p, step, want, timeout=60000):
    p.page.wait_for_function(
        """(function(){var g=%s; if(!g) return false; var s=g.querySelector('[data-pcvoice-step="%s"] [data-pcvoice-pill]');
        return !!s && s.getAttribute('data-pill') === %s;})()""" % (
            visible('[data-setting-id="%s"]' % GUIDE_ROW), step, json.dumps(want)), timeout=timeout)


def shot(p, name):
    """The guide row, scrolled into view; saved as evidence when asked."""
    handle = p.page.evaluate_handle(visible('[data-setting-id="%s"]' % GUIDE_ROW))
    element = handle.as_element()
    assert element is not None
    element.scroll_into_view_if_needed()
    if EVIDENCE:
        element.screenshot(path=os.path.join(EVIDENCE, name + ".png"))


def status(p):
    return p.page.evaluate("fetch('/api/localvoice',{cache:'no-store'}).then(function(r){return r.json();})")


def mb(n):
    return "about %d MB" % max(1, round(n / 1e6))


def open_desktop(p, server):
    page = p.page
    page.goto(server.url, wait_until="domcontentloaded")  # the next line waits for the app itself
    page.wait_for_function("window.settingsModal !== undefined && window.SettingsShell !== undefined", timeout=45000)
    page.evaluate("window.settingsModal.open({section: 'speech'})")
    page.wait_for_function("document.querySelector('#settings-modal:not(.hidden) [data-section-id=\"speech\"]"
                           "[aria-selected=\"true\"]') !== null", timeout=20000)
    wait_guide(p)


def open_phone(p, server):
    page = p.page
    page.goto(server.url, wait_until="domcontentloaded")  # the next line waits for the app itself
    page.wait_for_function("window.PhoneShell !== undefined && document.body.getAttribute('data-shell') === 'phone'",
                           timeout=45000)
    press(p, "document.getElementById('hr-bar-settings')")
    page.wait_for_function("document.body.getAttribute('data-sheet') === 'settings'", timeout=10000)
    press(p, "document.querySelector('#hr-sheet-body button[data-settings-section=\"speech\"]')")
    wait_guide(p)


def wait_guide(p):
    p.page.wait_for_function(
        """(function(){var g=%s; if(!g) return false; var s=g.querySelector('[data-pcvoice-pill]');
        return !!s && s.getAttribute('data-pill') !== 'checking';})()"""
        % visible('[data-setting-id="%s"]' % GUIDE_ROW), timeout=30000)


def walk_setup(p, w, tag):
    """Steps 1-3 from nothing, in order, with a screenshot at each."""
    files = w["files"]
    st = status(p)
    assert pills(p) == {"engine": "not-yet", "model": "not-yet", "test-pc": "not-yet"}, pills(p)
    assert "this device's own voice reads" in text(p, in_guide("[data-pcvoice-intro]"))
    install = text(p, in_guide('[data-pcvoice-action="install"]'))
    assert mb(st["sizes"]["engine_download"]) in install, install
    assert "GPL-3.0" in text(p, in_guide('[data-pcvoice-step="engine"] [data-pcvoice-licence]'))
    assert "Apache-2.0" in text(p, in_guide('[data-pcvoice-step="model"] [data-pcvoice-licence]'))
    assert mb(st["sizes"]["model_download"]) in text(p, in_guide('[data-pcvoice-action="download"]'))
    shot(p, tag + "-01-start")

    # Install asks first; Cancel downloads nothing.
    before = list(files.requests)
    press(p, in_guide('[data-pcvoice-action="install"]'))
    p.page.wait_for_function("%s !== null" % in_guide('[data-pcvoice-confirm="install"]'))
    assert mb(st["sizes"]["engine_download"]) in text(p, in_guide('[data-pcvoice-confirm="install"]'))
    shot(p, tag + "-02-install-asks")
    press(p, in_guide('[data-pcvoice-action="cancel-confirm"]'))
    p.page.wait_for_function("%s === null" % in_guide("[data-pcvoice-confirm]"))
    time.sleep(0.5)
    assert files.requests == before, "Cancel still downloaded something"
    assert not os.path.exists(w["root"]), "Cancel still made the folder"

    # Install: progress while it runs, then Done.
    files.hold("python.zip")
    press(p, in_guide('[data-pcvoice-action="install"]'))
    press(p, in_guide('[data-pcvoice-action="confirm"]'))
    assert files.halfway["python.zip"].wait(60)
    wait_pill(p, "engine", "working")
    p.page.wait_for_function("%s !== null" % in_guide("[data-pcvoice-progress]"), timeout=10000)
    shot(p, tag + "-03-installing")
    files.release("python.zip")
    wait_pill(p, "engine", "done", timeout=180000)
    shot(p, tag + "-04-engine-done")

    # Download the voice: asks, shows progress, then Done.
    files.hold("kokoro-v1.0.onnx")
    press(p, in_guide('[data-pcvoice-action="download"]'))
    p.page.wait_for_function("%s !== null" % in_guide('[data-pcvoice-confirm="download"]'))
    assert "Apache-2.0" in text(p, in_guide('[data-pcvoice-confirm="download"]'))
    shot(p, tag + "-05-download-asks")
    press(p, in_guide('[data-pcvoice-action="confirm"]'))
    assert files.halfway["kokoro-v1.0.onnx"].wait(60)
    wait_pill(p, "model", "working")
    p.page.wait_for_function(
        "(function(){var b=%s; return !!b && Number(b.getAttribute('aria-valuenow')) > 0;})()"
        % in_guide("[data-pcvoice-progress]"), timeout=10000)
    shot(p, tag + "-06-downloading")
    files.release("kokoro-v1.0.onnx")
    wait_pill(p, "model", "done", timeout=180000)
    assert pills(p)["test-pc"] == "not-yet", "downloaded is not played"

    # The test sentence: plays through the real audio element, then Done.
    shot(p, tag + "-07-ready-to-test")
    before_speaks = len(p.speaks)
    press(p, in_guide('[data-pcvoice-action="play-pc"]'))
    wait_pill(p, "test-pc", "done", timeout=180000)
    assert len(p.speaks) > before_speaks, "the test sentence never asked the PC for audio"
    assert "ready on this device" in text(p, in_guide("[data-pcvoice-intro]"))
    shot(p, tag + "-08-ready")
    assert status(p)["ready_here"] is True


def assert_voice_list(p):
    groups = p.page.evaluate("""(function(){var r=%s; var s=r && r.querySelector('select'); if(!s) return null;
        return [].map.call(s.querySelectorAll('optgroup'), function(g){
          return [g.getAttribute('label'), [].map.call(g.querySelectorAll('option'), function(o){return o.value;})];});})()"""
                             % visible('[data-setting-id="speech.voice"]'))
    assert groups, "no voice list"
    labels = [g[0] for g in groups]
    assert labels[0] == "PC voices", labels
    assert all(v.startswith("pc:") for v in groups[0][1]) and "pc:af_heart" in groups[0][1], groups[0]
    checked = p.page.evaluate("""(function(){var r=%s; var b=r && r.querySelector('[role="radio"][aria-checked="true"]');
        return b ? b.getAttribute('data-value') : null;})()""" % visible('[data-setting-id="speech.engine"]'))
    assert checked == "pc", "the PC voice is the default once the guide is green: %s" % checked


def remove_all(p, w, tag):
    press(p, in_guide('[data-pcvoice-action="remove"]'))
    p.page.wait_for_function("%s !== null" % in_guide('[data-pcvoice-confirm="remove"]'))
    assert "deletes the voice engine and the voice" in text(p, in_guide('[data-pcvoice-confirm="remove"]'))
    shot(p, tag + "-09-remove-asks")
    press(p, in_guide('[data-pcvoice-action="confirm"]'))
    wait_pill(p, "engine", "not-yet", timeout=60000)
    assert pills(p) == {"engine": "not-yet", "model": "not-yet", "test-pc": "not-yet"}, pills(p)
    shot(p, tag + "-10-removed")


# ------------------------------------------------------------------ the walk


def test_the_guide_walked_in_order_on_the_desktop_then_at_phone_width_then_on_the_phone(world, pw):
    srv = world["server"]
    # 1. Desktop, 1280x800: set up from nothing, hear it, see it in the voice list, remove it.
    desk = Page(pw)
    try:
        open_desktop(desk, srv)
        walk_setup(desk, world, "desktop")
        assert_voice_list(desk)
        before = len(desk.speaks)
        press(desk, visible('[data-setting-id="speech.preview"] .hr-setting-control button'))
        desk.page.wait_for_function("true", timeout=1000)
        deadline = time.time() + 30
        while len(desk.speaks) == before and time.time() < deadline:
            time.sleep(0.2)
        assert len(desk.speaks) > before, "Hear a sample did not use the PC voice"
        remove_all(desk, world, "desktop")
        assert desk.errors == [], desk.errors
    finally:
        desk.close()

    # 2. Phone width, 390x844, the phone layout on this PC: the same walk.
    narrow = Page(pw, phone=True)
    try:
        open_phone(narrow, srv)
        walk_setup(narrow, world, "phonewidth")
        overflow = narrow.page.evaluate(
            "(function(){var g=%s; return g ? g.scrollWidth - g.clientWidth : -1;})()"
            % visible('[data-setting-id="%s"] [data-pcvoice-guide]' % GUIDE_ROW))
        assert overflow <= 0, "the guide scrolls sideways at 390px: %s" % overflow
        assert narrow.errors == [], narrow.errors
    finally:
        narrow.close()

    # 3. The phone itself, with phone mode on: the phone plays its own test sentence.
    open(world["cfg"]["phone_flag"], "w").close()
    desk = Page(pw)
    try:
        open_desktop(desk, srv)
        wait_pill(desk, "test-phone", "not-yet")
        assert "on your phone" in text(desk, in_guide('[data-pcvoice-step="test-phone"]'))
        assert desk.page.evaluate("%s === null" % in_guide('[data-pcvoice-action="play-phone"]'))
        shot(desk, "desktop-11-phone-step-on-pc")
    finally:
        desk.close()
    phone = Page(pw, phone=True, device="phone")
    try:
        open_phone(phone, srv)
        wait_pill(phone, "test-phone", "not-yet")
        assert phone.page.evaluate("%s === null" % in_guide('[data-pcvoice-action="install"]')), \
            "setup buttons belong to the PC"
        shot(phone, "phone-01-before-test")
        press(phone, in_guide('[data-pcvoice-action="play-phone"]'))
        wait_pill(phone, "test-phone", "done", timeout=120000)
        assert status(phone)["ready_here"] is True
        shot(phone, "phone-02-ready")
        assert phone.errors == [], phone.errors
    finally:
        phone.close()
    os.remove(world["cfg"]["phone_flag"])


def test_negative_a_download_that_does_not_match_its_fingerprint_is_refused_and_said(world, pw):
    """The same guide over a tampered voice file: Not yet, and a plain reason."""
    files_dir = world["files"].folder
    path = os.path.join(files_dir, "voices-v1.0.bin")
    with open(path, "r+b") as handle:
        handle.seek(-1, os.SEEK_END)
        handle.write(b"\x01")
    desk = Page(pw)
    try:
        open_desktop(desk, world["server"])
        if pills(desk)["model"] == "done":
            remove_all(desk, world, "desktop-negative")
        press(desk, in_guide('[data-pcvoice-action="download"]'))
        press(desk, in_guide('[data-pcvoice-action="confirm"]'))
        desk.page.wait_for_function("%s !== null" % in_guide('[data-pcvoice-step="model"] [data-pcvoice-problem]'),
                                    timeout=180000)
        assert pills(desk)["model"] == "not-yet"
        shot(desk, "desktop-12-download-refused")
        assert desk.errors == [], desk.errors
    finally:
        desk.close()
