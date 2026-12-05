"""phoneparity (server half) -- the phone is the desktop.

Plan: docs/PLANS/ide-phone/2026-09-23-phoneparity-the-phone-is-the-desktop.md
(the LA, 2026-09-23: "phone mode should have no restrictions, it should act
just like the desktop mode"). Handback, with the D0 table and the census:
docs/superpowers/handbacks/2026-09-23-phoneparity-handback.md.

D1  every address the IDE prints for itself works for every write; a foreign
    page is still refused; each refusal writes ONE log line that names the
    path, the kind of origin and why -- never the name, the address or the key.
D2  the phone-only walls are gone: the phone reads the status, gets the code,
    flips the switch and makes a new key; an outside-the-project path works
    from the phone as it does on the PC.
D3  what stays: the phone key (the gate), the one key route (settingslift S4
    ends it for both), pathguard.
D4  both polarities for each; a census that fails on a new phone-only branch.

FIXTURE HOSTS ONLY in the unit half: ``this-pc.example-net.ts.net``,
``100.101.102.103``, ``192.0.2.20`` (a documentation address) and
``evil.example``. The one live test that needs this PC's REAL Tailscale name
reads it at run time and never prints it -- assertion messages below name the
row by KIND.

Run: py -m pytest tests/test_phoneparity.py -v
"""
import http.client
import http.server
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
for entry in (str(REPO), str(HERE)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from server import origin_guard as og  # noqa: E402

NAME = "this-pc.example-net.ts.net"
TS_ADDR = "100.101.102.103"
LAN = "192.0.2.20"
PHONE_PEER = "203.0.113.7"          # never this PC: a documentation address
IDE_PORT = 50111
DASH_PORT = 50112

GOOD = {"installed": True, "ready": True, "name": NAME, "address": TS_ADDR,
        "source": "cli", "name_source": "cli"}
#: ``status --json`` did not answer inside its 4 s budget: the address is known,
#: the name is not. An INCONCLUSIVE read, not a finding about the name.
NAME_TIMED_OUT = {"installed": True, "ready": True, "name": None, "address": TS_ADDR,
                  "source": "cli", "name_source": "unreachable"}
#: ``tailscale ip -4`` did not answer either: the sweep found the address.
CLI_SILENT = {"installed": True, "ready": True, "name": None, "address": TS_ADDR,
              "source": "interface-sweep", "name_source": None}
#: The command line answered, and this PC is signed out. A FINDING.
SIGNED_OUT = {"installed": True, "ready": False, "name": None, "address": None,
              "source": "cli", "name_source": None}


@pytest.fixture(autouse=True)
def key_home(tmp_path, monkeypatch):
    """No test here reads or writes the phone key on this machine."""
    from server import phonekey
    monkeypatch.setenv(phonekey.ENV_DIR, str(tmp_path / "state"))


@pytest.fixture()
def tailscale(monkeypatch):
    """This PC's Tailscale identity, as a list of answers: the LAST one is what
    the next read returns. Starts signed in with the fixture name."""
    answers = [dict(GOOD)]
    reads = []

    def detect():
        reads.append(time.monotonic())
        return dict(answers[-1])

    monkeypatch.setattr(og, "_detect_tailscale", detect)
    og.reset_name_cache()
    yield answers, reads
    og.reset_name_cache()


class _Conn:
    def __init__(self, local, port):
        self._name = (local, port)

    def getsockname(self):
        return self._name


class _Req:
    """The three things the guard reads: the kernel's local end, the headers,
    and the request target. Built like a handler so the REAL guard runs."""

    def __init__(self, origin=None, local="127.0.0.1", port=IDE_PORT, site=None,
                 path="/api/files/write", command="POST"):
        self.connection = _Conn(local, port)
        self.headers = {}
        if origin is not None:
            self.headers["Origin"] = origin
        if site is not None:
            self.headers["Sec-Fetch-Site"] = site
        self.path = path
        self.command = command
        self.client_address = (PHONE_PEER, 50000)


def _from(origin, local, port=IDE_PORT, **kw):
    return og.request_is_from_another_page(_Req(origin, local, port, **kw))


def _age_the_cache(seconds):
    """Pretend the last read happened ``seconds`` ago."""
    og._derived_names["at"] = time.monotonic() - seconds


# ============================================================ D1: admitted

#: (kind, Origin the page carries, the local address the kernel reports).
#: Every one is an address the IDE PRINTS for itself: browse_url, the wifi
#: code, the anywhere code (name first, address when there is no name).
PRINTED = [
    ("loopback 127.0.0.1", "http://127.0.0.1:%d" % IDE_PORT, "127.0.0.1"),
    ("loopback localhost", "http://localhost:%d" % IDE_PORT, "127.0.0.1"),
    ("loopback ::1", "http://[::1]:%d" % IDE_PORT, "::1"),
    ("wifi address", "http://%s:%d" % (LAN, IDE_PORT), LAN),
    ("tailscale address", "http://%s:%d" % (TS_ADDR, IDE_PORT), TS_ADDR),
    ("tailscale name", "http://%s:%d" % (NAME, IDE_PORT), TS_ADDR),
    ("tailscale name, upper case", "http://%s:%d" % (NAME.upper(), IDE_PORT), TS_ADDR),
]


@pytest.mark.parametrize("kind,origin,local", PRINTED, ids=[row[0] for row in PRINTED])
@pytest.mark.parametrize("site", [None, "same-origin"])
def test_d1_a_save_from_every_printed_address_is_carried_out(tailscale, kind, origin, local, site):
    assert not _from(origin, local, site=site), "%s was refused" % kind


def test_d1_the_name_bookmark_survives_a_tailscale_read_that_timed_out(tailscale):
    """D0's reproduction: one good read, then ``status --json`` misses its
    budget. The name was vouched for a moment ago and the connection is still
    arriving on the address that vouched for it."""
    answers, _ = tailscale
    origin = "http://%s:%d" % (NAME, IDE_PORT)
    assert not _from(origin, TS_ADDR), "the control: a good read admits the name"
    _age_the_cache(og.NAME_CACHE_SECONDS + 1)
    answers.append(dict(NAME_TIMED_OUT))
    assert not _from(origin, TS_ADDR), "one slow Tailscale read refused the phone's save"


def test_d1_the_name_bookmark_survives_a_read_where_the_cli_was_silent(tailscale):
    answers, _ = tailscale
    origin = "http://%s:%d" % (NAME, IDE_PORT)
    assert not _from(origin, TS_ADDR)
    _age_the_cache(og.NAME_CACHE_SECONDS + 1)
    answers.append(dict(CLI_SILENT))
    assert not _from(origin, TS_ADDR), "a silent command line refused the phone's save"


def test_d1_a_first_read_that_failed_is_asked_again_within_seconds(tailscale):
    """Cold start: the very first read timed out, so there is no good name to
    keep. It must not be a minute before the name works."""
    answers, reads = tailscale
    answers[0] = dict(NAME_TIMED_OUT)
    origin = "http://%s:%d" % (NAME, IDE_PORT)
    assert _from(origin, TS_ADDR), "the control: nothing vouched for the name yet"
    answers.append(dict(GOOD))
    _age_the_cache(og.FAILED_READ_RETRY_SECONDS + 0.5)
    assert not _from(origin, TS_ADDR), "a failed first read kept the name out past its retry"
    assert og.FAILED_READ_RETRY_SECONDS <= 10 < og.NAME_CACHE_SECONDS


def test_d1_a_signed_out_answer_is_believed(tailscale):
    """The other polarity: the command line ANSWERED and said signed out. That
    is a finding, and the name stops counting."""
    answers, _ = tailscale
    origin = "http://%s:%d" % (NAME, IDE_PORT)
    assert not _from(origin, TS_ADDR)
    _age_the_cache(og.NAME_CACHE_SECONDS + 1)
    answers.append(dict(SIGNED_OUT))
    assert _from(origin, TS_ADDR), "a signed-out PC still admitted its old name"


def test_d1_the_name_written_with_its_trailing_dot_is_the_same_name(tailscale):
    """``name.`` is the fully-qualified spelling of the same DNS name; a phone
    that typed it reached the same PC over the same Tailscale address."""
    assert not _from("http://%s.:%d" % (NAME, IDE_PORT), TS_ADDR)


def test_d1_a_healthy_identity_is_not_asked_again_on_every_request(tailscale):
    """The cache is still a cache: a foreign page must not make the IDE spawn a
    process per request."""
    _, reads = tailscale
    for _ in range(20):
        _from("http://%s:%d" % (NAME, IDE_PORT), TS_ADDR)
        _from("http://evil.example:%d" % IDE_PORT, TS_ADDR)
    assert len(reads) == 1, reads


# ============================================================ D1: refused

#: (kind, Origin, local address, why it stays refused). The handback carries
#: the reasoning for each; the short form is in the id.
REFUSED = [
    ("foreign page on loopback (DNS rebinding)", "http://evil.example:%d" % IDE_PORT, "127.0.0.1"),
    ("this PC's name arriving on loopback (rebinding the name)", "http://%s:%d" % (NAME, IDE_PORT), "127.0.0.1"),
    ("this PC's name arriving on the wifi", "http://%s:%d" % (NAME, IDE_PORT), LAN),
    ("foreign page arriving over Tailscale", "http://evil.example:%d" % IDE_PORT, TS_ADDR),
    ("the short MagicDNS label", "http://%s:%d" % (NAME.split(".")[0], IDE_PORT), TS_ADDR),
    ("https, this PC's name", "https://%s" % NAME, TS_ADDR),
    ("https, loopback", "https://127.0.0.1:%d" % IDE_PORT, "127.0.0.1"),
    ("the loop dashboard's page", "http://%s:%d" % (NAME, DASH_PORT), TS_ADDR),
    ("another port on loopback", "http://127.0.0.1:%d" % DASH_PORT, "127.0.0.1"),
    ("a different wifi address", "http://192.0.2.99:%d" % IDE_PORT, LAN),
    ("Origin: null", "null", "127.0.0.1"),
    ("an origin that does not parse", "http://[::1:%d" % IDE_PORT, "127.0.0.1"),
]


@pytest.mark.parametrize("kind,origin,local", REFUSED, ids=[row[0] for row in REFUSED])
def test_d1_a_page_that_is_not_this_ide_is_still_refused(tailscale, kind, origin, local):
    assert _from(origin, local), "%s was admitted" % kind


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_d1_a_request_the_browser_says_came_from_another_site_is_refused(tailscale, site):
    assert _from(None, "127.0.0.1", site=site)


def test_d1_a_request_with_no_origin_is_not_a_browser_and_passes(tailscale):
    assert not _from(None, "127.0.0.1")


# ============================================================ D1: the log line

SECRET_KEY = "k3y-that-must-never-be-logged"


@pytest.mark.parametrize("origin,local,kind,why", [
    ("http://%s:%d" % (NAME, IDE_PORT), LAN, "name", "not over tailscale"),
    ("http://evil.example:%d" % IDE_PORT, "127.0.0.1", "name", "not this pc"),
    ("https://%s" % NAME, TS_ADDR, "name", "https"),
    ("http://%s:%d" % (NAME, DASH_PORT), TS_ADDR, "name", "another port"),
    ("http://192.0.2.99:%d" % IDE_PORT, LAN, "lan", "another address"),
    ("http://100.64.0.9:%d" % IDE_PORT, LAN, "tailnet", "another address"),
    ("null", "127.0.0.1", "null", "sandboxed"),
])
def test_d1_each_refusal_writes_one_line_naming_path_kind_and_why(tailscale, capsys, origin, local, kind, why):
    req = _Req(origin, local, path="/api/files/write?k=%s" % SECRET_KEY)
    assert og.guard(_Silent(req)) is True
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(lines) == 1, lines
    line = lines[0].lower()
    assert "/api/files/write" in line
    assert "kind=%s" % kind in line, line
    assert why in line, line
    for secret in (NAME, NAME.split(".")[0], TS_ADDR, LAN, "192.0.2.99", "100.64.0.9",
                   "evil.example", SECRET_KEY, "?k="):
        assert secret.lower() not in line, "the log line carried %r" % secret


def test_d1_a_sec_fetch_site_refusal_says_so(tailscale, capsys):
    assert og.guard(_Silent(_Req(None, "127.0.0.1", site="cross-site"))) is True
    out = capsys.readouterr().out.lower()
    assert "sec-fetch-site" in out and "cross-site" in out and "kind=none" in out, out


def test_d1_an_admitted_request_writes_nothing(tailscale, capsys):
    assert og.guard(_Silent(_Req("http://%s:%d" % (NAME, IDE_PORT), TS_ADDR))) is False
    assert capsys.readouterr().out == ""


class _Silent(_Req):
    """A request whose 403 goes nowhere: the refusal is what is measured."""

    def __init__(self, req):
        self.__dict__.update(req.__dict__)
        self.sent = []

    def send_response(self, code):
        self.sent.append(code)

    def send_header(self, *_):
        pass

    def end_headers(self):
        pass

    class wfile:                                      # noqa: N801 - handler shape
        @staticmethod
        def write(_):
            pass


# ============================================================ D2: phone-mode routes from the phone

def _handler_as(peer):
    """The real route dispatch, behind a handler whose caller is ``peer``: the
    same socket-layer rewrite tests/test_droppath.py stands a phone up with."""
    from test_phonemode import _base_handler
    base = _base_handler()

    class _AsPeer(base):
        def setup(self):
            super().setup()
            self.client_address = (peer, 50123)

    return _AsPeer


class _Serve:
    def __init__(self, handler_cls):
        self.handler_cls = handler_cls

    def __enter__(self):
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self.handler_cls)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.srv.shutdown()
        self.srv.server_close()


def _ask(port, method, path, headers=None, host="127.0.0.1", body=None):
    conn = http.client.HTTPConnection(host, port, timeout=10)
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    try:
        conn.request(method, path, body=data, headers=dict(headers or {}))
        res = conn.getresponse()
        return res.status, res.read().decode("utf-8", "replace"), dict(res.getheaders())
    finally:
        conn.close()


@pytest.fixture()
def wired_mode():
    from server.phonemode import PhoneMode
    from server.routes.shared_state import state
    from test_phonemode import _base_handler
    mode = PhoneMode(_base_handler(), port=0,
                     detect=lambda: dict(GOOD))
    previous = getattr(state, "phone_mode", None)
    state.phone_mode = mode
    try:
        yield mode
    finally:
        mode.turn_off()
        state.phone_mode = previous


def test_d2_the_phone_reads_the_real_status(wired_mode):
    wired_mode.turn_on()
    with _Serve(_handler_as(PHONE_PEER)) as ide:
        status, body, _ = _ask(ide.port, "GET", "/api/phonemode")
    assert status == 200, body[:300]
    payload = json.loads(body)
    assert payload["on"] is True
    assert payload["wifi_url"].startswith("http://")
    assert payload["anywhere_url"].startswith("http://%s:" % NAME)
    assert payload["tailscale"]["ready"] is True and payload["tailscale"]["name"] == NAME


def test_d2_the_phone_gets_the_code(wired_mode):
    wired_mode.turn_on()
    with _Serve(_handler_as(PHONE_PEER)) as ide:
        status, body, headers = _ask(ide.port, "GET", "/api/phonemode/qr?which=wifi")
    assert status == 200, body[:300]
    assert "image/svg+xml" in headers.get("Content-Type", "")


@pytest.mark.parametrize("verb", ["/on", "/reset", "/off"])
def test_d2_the_phone_flips_the_switch_and_makes_a_new_key(wired_mode, verb):
    if verb != "/on":
        wired_mode.turn_on()
    old_key = wired_mode.key
    with _Serve(_handler_as(PHONE_PEER)) as ide:
        status, body, _ = _ask(ide.port, "POST", "/api/phonemode" + verb,
                               headers={"Content-Type": "application/json"})
    assert status == 200, body[:300]
    payload = json.loads(body)
    assert payload["ok"] is True, payload
    assert payload["on"] is (verb != "/off")
    if verb == "/reset":
        assert wired_mode.key and wired_mode.key != old_key


@pytest.mark.parametrize("verb", ["/on", "/reset", "/off"])
def test_d2_a_foreign_page_on_the_phone_still_cannot_press_the_switch(wired_mode, verb):
    """The other polarity: the wall that kept the PHONE out is gone; the one
    that keeps a PAGE out is not."""
    wired_mode.turn_on()
    before = (wired_mode.is_on, wired_mode.key)
    with _Serve(_handler_as(PHONE_PEER)) as ide:
        status, body, _ = _ask(ide.port, "POST", "/api/phonemode" + verb,
                               headers={"Origin": "http://evil.example:%d" % ide.port})
    assert status == 403, body[:300]
    assert (wired_mode.is_on, wired_mode.key) == before


def test_d2_a_new_key_made_on_the_phone_keeps_that_phone_signed_in(wired_mode):
    """Make a new key revokes the old bookmark and every OTHER device. The phone
    that pressed it is handed the new sign-in in the same answer, so pressing it
    does not lock the person out of the screen they pressed it on."""
    wired_mode.turn_on()
    port = wired_mode.port
    status, _, headers = _ask(port, "GET", "/api/health?k=%s" % wired_mode.key)
    old_cookie = headers.get("Set-Cookie", "").split(";", 1)[0]
    assert old_cookie, "the control: the key hands out a sign-in"
    status, body, headers = _ask(port, "POST", "/api/phonemode/reset",
                                 headers={"Cookie": old_cookie})
    assert status == 200, body[:300]
    new_cookie = headers.get("Set-Cookie", "").split(";", 1)[0]
    assert new_cookie and new_cookie != old_cookie
    assert _ask(port, "GET", "/api/phonemode", headers={"Cookie": new_cookie})[0] == 200
    assert _ask(port, "GET", "/api/phonemode", headers={"Cookie": old_cookie})[0] in (401, 403)


def _step5_pill(payload):
    """The guide's OWN verdict on step 5 for ``payload``: the real
    ``deriveSteps`` in js/components/settings/settings-tailscale.js, run by
    node on the exact JSON the server answered. No DOM: it is a pure read."""
    import shutil
    node = shutil.which("node")
    assert node, "node is needed to run the guide's own deriveSteps"
    guide = (REPO / "js" / "components" / "settings" / "settings-tailscale.js").as_uri()
    script = ("const m = await import(%s); let s = '';"
              " for await (const c of process.stdin) s += c;"
              " process.stdout.write(m.deriveSteps(JSON.parse(s)).pills.address);") % json.dumps(guide)
    run = subprocess.run([node, "--input-type=module", "-e", script], input=json.dumps(payload),
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-600:]
    return run.stdout.strip()


@pytest.mark.parametrize("peer, pill", [(PHONE_PEER, "open"), ("127.0.0.1", "waiting")],
                         ids=["phone-reads-open-now", "control-this-pc-reads-waiting"])
def test_d2_step5_on_the_phone_reads_open_now_when_the_phone_asked(tmp_path, peer, pill):
    """SUPERVISOR's gate read of attempt 1: the walk's step 5 read "Waiting for
    your phone" ON the phone. Cause: the capture browser runs on this PC, so
    every request it made arrived from this PC's own address, and an arrival
    from this PC is never noted as a phone (server/phonearrival.py `note`).
    This stands a request up from a phone's address through the REAL gated
    listener: sign in with the key, then read the status with the cookie, and
    hand that answer to the guide's own deriveSteps. From the phone step 5 is
    green -- "Open now", step 5's done state (it has no plain "Done") -- and
    the control, the same two requests from this PC, stays "Waiting"."""
    from server.phonearrival import PhoneArrivals
    from server.phonekey import PhoneKeyStore
    from server.phonemode import PhoneMode
    from server.routes.shared_state import state
    mode = PhoneMode(_handler_as(peer), port=0, detect=lambda: dict(GOOD),
                     key_store=PhoneKeyStore(tmp_path / "keys"), arrivals=PhoneArrivals())
    previous = getattr(state, "phone_mode", None)
    state.phone_mode = mode
    try:
        assert mode.turn_on()["ok"] is True
        status, _, headers = _ask(mode.port, "GET", "/api/health?k=%s" % mode.key)
        cookie = headers.get("Set-Cookie", "").split(";", 1)[0]
        assert status == 200 and cookie, "the key signs the caller in"
        status, body, _ = _ask(mode.port, "GET", "/api/phonemode", headers={"Cookie": cookie})
        assert status == 200, body[:300]
        payload = json.loads(body)
    finally:
        mode.turn_off()
        state.phone_mode = previous
    seen = payload["phone_seen"]["last_seen_at"]
    if peer == PHONE_PEER:
        assert seen is not None and payload["phone_link"]["open_now"] is True, payload["phone_link"]
    else:
        assert seen is None and payload["phone_link"]["open_now"] is False, payload["phone_link"]
    assert _step5_pill(payload) == pill
    # Which one asked, from the connection (phoneview's rule, SUPERVISOR
    # 2026-09-24: the guide draws the code only at the PC).
    assert payload["at_this_pc"] is (peer != PHONE_PEER), payload.get("at_this_pc")


class _Who:
    """A handler as _say_who_asked reads it: the peer and the local end."""

    def __init__(self, peer, local):
        self.client_address = (peer, 50000)
        self.connection = _Conn(local, IDE_PORT)


class _NoGate:
    gate = None


@pytest.mark.parametrize("peer, local, at_pc", [
    (PHONE_PEER, "100.64.0.9", False),        # the phone, on the Tailscale address
    ("192.0.2.40", "192.0.2.8", False),       # the phone, on the wifi address
    ("127.0.0.1", "127.0.0.1", True),         # this PC, loopback
    ("192.0.2.8", "192.0.2.8", True),         # this PC, on its own wifi address
    ("not-an-address", "127.0.0.1", True),    # an odd shape reads as the PC
], ids=["phone-tailnet", "phone-wifi", "pc-loopback", "pc-own-address", "odd-peer"])
def test_d2_every_phonemode_answer_says_who_asked(peer, local, at_pc):
    from server.routes import phonemode as route
    payload = route._say_who_asked(_Who(peer, local), _NoGate(), {"on": True})
    assert payload == {"on": True, "at_this_pc": at_pc}


def test_d2_the_switch_answers_say_who_asked_too():
    """The guide repaints from the POST answer after Make a new key; without
    the field it would read as the PC and draw the code on the phone."""
    text = (REPO / "server" / "routes" / "phonemode.py").read_text(encoding="utf-8")
    sends = [line.strip()[len("_send_json(handler, "):-1] for line in text.splitlines()
             if line.strip().startswith("_send_json(handler, ")]
    state_sends = [s for s in sends if "state(" in s or s.startswith("payload")
                   or "_say_who_asked" in s]
    assert len(state_sends) == 2, sends
    assert all(s.startswith("_say_who_asked(") for s in state_sends), state_sends


# ============================================================ D2: outside paths from the phone

def _project(tmp_path):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / "src" / "hello.py").write_text("print('hi')\n")
    return str(root)


def _outside(tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    path = other / "plan.md"
    path.write_text("outside the project\n")
    return str(path)


@pytest.fixture()
def phone_routes(tmp_path, monkeypatch):
    from server import droppath
    from server.routes import chat_attachments as ca
    root = _project(tmp_path)
    monkeypatch.setattr(ca, "get_active_project_root", lambda: root)
    monkeypatch.setattr(droppath, "get_active_project_root", lambda: root, raising=False)
    return root


def _serve_module(module, peer):
    class H(http.server.BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.client_address = (peer, 50123)

        def do_POST(self):
            if not module.handle_post(self, self.path):
                self.send_error(404)

        def log_message(self, *args):
            pass

    return _Serve(H)


@pytest.mark.parametrize("peer", [PHONE_PEER, "127.0.0.1"], ids=["phone", "pc"])
def test_d2_an_outside_path_links_the_same_from_the_phone_and_the_pc(tmp_path, phone_routes, peer):
    from server.routes import chat_attachments as ca
    path = _outside(tmp_path)
    with _serve_module(ca, peer) as srv:
        status, body, _ = _ask(srv.port, "POST", "/api/chat-attachments/check-path",
                               headers={"Content-Type": "application/json"}, body={"path": path})
    assert status == 200, body[:300]
    payload = json.loads(body)
    assert payload["exists"] is True and payload["inside"] is False, payload


def test_d2_a_missing_path_still_stays_text_from_the_phone(tmp_path, phone_routes):
    """The check still answers honestly: a path that is not there is not a file."""
    from server.routes import chat_attachments as ca
    with _serve_module(ca, PHONE_PEER) as srv:
        status, body, _ = _ask(srv.port, "POST", "/api/chat-attachments/check-path",
                               headers={"Content-Type": "application/json"},
                               body={"path": str(tmp_path / "no" / "such.md")})
    assert status == 200 and json.loads(body)["exists"] is False, body[:300]


def test_d2_a_phone_message_naming_an_outside_file_is_not_refused_at_send(tmp_path, phone_routes,
                                                                       monkeypatch):
    from server.routes import chat as chat_route
    from server.routes.shared_state import state
    # The send route writes the chat and a context folder where it is pointed
    # (and into the working directory when it is pointed nowhere): both go to
    # this test's own folder, never the repo.
    # Attempt 1 ran this send before these lines existed and left `x.json` and
    # `workspaces/<hash>/context-engine/` at the repo root: the chat goes to
    # state.chats_dir and the context index to state.relay_dir, both "" in a
    # bare test process, so both resolved against the working directory.
    chats = tmp_path / "chats"
    chats.mkdir()
    monkeypatch.setattr(state, "chats_dir", str(chats), raising=False)
    monkeypatch.setattr(state, "relay_dir", str(tmp_path / "relay"), raising=False)
    monkeypatch.chdir(tmp_path)
    path = _outside(tmp_path)
    with _serve_module(chat_route, PHONE_PEER) as srv:
        status, body, _ = _ask(srv.port, "POST", "/api/send",
                               headers={"Content-Type": "application/json"},
                               body={"message": "read @%s please" % path, "chat": "x.json",
                                     "target": "none"})
    assert "outside_path_refused" not in body, body[:300]
    assert status != 403, body[:300]


# ============================================================ D3: what stays

def test_d3_the_phone_key_still_guards_the_door(wired_mode):
    """Parity is inside the door. A caller with no key is refused exactly as
    before -- the phone key is not a phone limit, it is the lock."""
    wired_mode.turn_on()
    status, _, _ = _ask(wired_mode.port, "GET", "/api/phonemode")
    assert status in (401, 403)


def test_d3_no_route_hands_a_saved_key_to_anyone_since_settingslift_s4():
    """The ONE named difference is gone: settingslift S4 removed the saved-key
    read for the PC and the phone alike (a key is copied between models on
    the server, POST /api/agents/share-key), so no route tells them apart
    to guard a key. tests/test_keywall.py holds the both-callers checks."""
    text = (REPO / "server" / "routes" / "agents.py").read_text(encoding="utf-8")
    assert "is_loopback_caller" not in text
    assert "/api/agents/key'" not in text


# ============================================================ D4: the census

#: Every server-side way to tell the phone from the PC. A new use of any of
#: these in server/ fails the census unless it is in ALLOWED with its reason.
SERVER_MARKERS = re.compile(
    r"is_loopback_caller\(|is_this_pc\(|request_is_from_this_pc|refuse_outside_from_phone"
    r"|from_this_pc|at_this_pc|\bthis_pc\b|NOT_FROM_HERE|OUTSIDE_FROM_PHONE"
    r"|\.state\(\s*loopback\s*=\s*(?!True\b)|\bloopback\s*=\s*False")

#: (file, marker text) -> (how many code lines may carry it, why it stays).
#: D3, and phonefolder's wall against drawing on an unattended PC's screen
#: (docs/PLANS/ide-phone/2026-12-04-phonefolder-opening-a-project-from-the-phone-picks-on-the-phone.md).
#: The count is exact, so a second call site in an allowed file fails the
#: census as surely as a new file does.
ALLOWED = {
    ("server/routes/phonemode.py", "is_loopback_caller("):
        (1, "the definition: no route calls it directly since settingslift S4 removed "
            "GET /api/agents/key; tested in test_keywall.py; phonefolder's "
            "project_folders.from_this_pc builds on it"),
    ("server/routes/phonemode.py", "at_this_pc"):
        (1, "_say_who_asked: a FACT in every phonemode answer, gating nothing; the "
            "guide reads it to draw the code only at the PC (phoneview, SUPERVISOR "
            "ruling 2026-09-24)"),
    # phonefolder: where a picker or window is DRAWN, and which paths another device
    # may name -- never what the phone can open (the sheet opens the same folders).
    ("server/routes/project_folders.py", "from_this_pc"):
        (6, "the definition and its five callers: the switch answers use-sheet instead "
            "of opening the Windows dialog on an unattended PC; open, the folder list, "
            "the recent list and New folder apply the network and full-path rules to a "
            "path another device names"),
    ("server/routes/project_folders.py", "is_loopback_caller("):
        (1, "from_this_pc builds on phonemode's loopback wall"),
    ("server/routes/files_explorer.py", "from_this_pc"):
        (2, "the import and post_files_reveal's refusal: Show in folder opens a window "
            "on the PC, so only the PC may ask (test_no_unguarded_screen_route)"),
    ("server/routes/persona.py", "from_this_pc"):
        (2, "the import and _reveal's refusal: the same rule for persona places"),
    ("server/routes/claude_code_mgmt.py", "from_this_pc"):
        (2, "the import and the sign-in route's refusal: `claude login` opens a browser "
            "on the PC, so only the PC may start it (phonefolder fix round 4)"),
}


def _code_lines(path):
    """Source lines that are code: comments and docstrings are not branches."""
    import ast
    import io
    import tokenize
    text = path.read_text(encoding="utf-8")
    doc_lines = set()
    try:
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Expr) and isinstance(getattr(node, "value", None), ast.Constant) \
                    and isinstance(node.value.value, str):
                doc_lines.update(range(node.lineno, node.end_lineno + 1))
    except SyntaxError:
        pass
    out = []
    for number, line in enumerate(text.splitlines(), 1):
        if number in doc_lines:
            continue
        code = line.split("#", 1)[0] if "#" in line else line
        if code.strip():
            out.append((number, code))
    return out


def test_d4_census_no_server_branch_treats_the_phone_differently_except_d3(capsys):
    files = sorted((REPO / "server").rglob("*.py"))
    hits, per_key = [], {}
    for path in files:
        rel = path.relative_to(REPO).as_posix()
        for number, code in _code_lines(path):
            for match in SERVER_MARKERS.finditer(code):
                key = (rel, match.group(0))
                line = "%s:%d %s" % (rel, number, code.strip())
                (per_key.setdefault(key, []) if key in ALLOWED else hits).append(line)
    for key, (count, _why) in ALLOWED.items():
        found = per_key.get(key, [])
        if len(found) != count:
            hits.extend(["(allowed %d, found %d) %s" % (count, len(found), line) for line in found]
                        or ["(allowed %d, found 0) %s %s" % (count, key[0], key[1])])
    allowed = sum(len(lines) for lines in per_key.values())
    print("census: %d server .py files scanned; %d marker hits allowed (D3); %d not allowed"
          % (len(files), allowed, len(hits)))
    assert len(files) > 100, "the census scanned almost nothing -- the glob is wrong"
    assert hits == [], "a phone-only server branch outside D3:\n" + "\n".join(hits)


#: The pages that read the server's phone answers. Each marker is counted;
#: the counts are the whole allow-list and each one says why.
JS_ALLOWED = {
    # onPhone / at_this_pc: phoneview's rule (SUPERVISOR ruling 2026-09-24,
    # merged from master) -- on the phone the code to scan gives way to
    # the typed path is not offered, and step 5's help does not say scan; every check and
    # control the PC shows is still shown. onPhoneSteps is phoneview's view for
    # the older refusal shape. this_pc is counted inside at_this_pc plus the
    # one "this_pc !== true" that keeps a refusal naming this PC a failed read.
    # Changes what is SHOWN, never what the phone can DO.
    "js/components/settings/settings-tailscale.js": {
        "onPhone": 9, "thisPc": 0, "at_this_pc": 4, "this_pc": 5,
    },
    "js/components/phone-mode-panel.js": {"atThePc": 0},
    # atThePc( : its definition, arming the watchdog (the page shown when the
    # IDE goes away under the phone), the ask before Off, which cuts THIS
    # phone off, and the chip -- a warning for the person at the PC that would
    # cover the phone's chat box and say nothing new there. None of them takes
    # a capability away: Off is in Settings step 3 and the panel.
    "js/components/phone-mode-toggle.js": {"atThePc(": 4},
    "js/services/api.js": {"outside_path_refused": 0},
    "js/components/composer-path-link.js": {"from the phone": 0},
}


def test_d4_census_the_pages_that_read_the_phone_answers(capsys):
    counted = 0
    wrong = []
    for rel, markers in JS_ALLOWED.items():
        text = (REPO / rel).read_text(encoding="utf-8")
        for marker, allowed in markers.items():
            found = text.count(marker)
            counted += 1
            if found != allowed:
                wrong.append("%s: %r found %d, allowed %d" % (rel, marker, found, allowed))
    print("census: %d page files, %d markers counted" % (len(JS_ALLOWED), counted))
    assert wrong == [], "\n".join(wrong)


def test_d4_census_every_status_route_hands_the_whole_state():
    text = (REPO / "server" / "routes" / "phonemode.py").read_text(encoding="utf-8")
    calls = re.findall(r"\.state\(([^)]*)\)", text)
    assert calls and all(call.strip() == "loopback=True" for call in calls), calls


# ============================================================ D1 + D4 live: the LA's save

LAUNCH = (
    "import sys, webbrowser, runpy;"
    "webbrowser.open = lambda *a, **k: True;"
    "sys.argv = ['server.py', '--host', '0.0.0.0', '--port', '0'];"
    "runpy.run_path(r'%s', run_name='__main__')"
)


@pytest.fixture(scope="module")
def exposed_ide(tmp_path_factory):
    """The REAL server.py bound the way Start_IDE_For_Phone_EXPOSED.bat binds
    it (every interface, gate armed), on a port the machine picks, in a
    throwaway directory with a throwaway key and a throwaway project."""
    from server.phonekey import PhoneKeyStore
    tmp = tmp_path_factory.mktemp("phoneparity-live")
    state_dir = tmp / "state"
    project = tmp / "project"
    (tmp / "relay").mkdir()
    project.mkdir()
    (project / "notes.txt").write_text("before\n")
    (tmp / "relay" / "last_opened.json").write_text(json.dumps({"last_project": str(project)}))
    env = dict(os.environ, PYTHONPATH=str(REPO), PYTHONIOENCODING="utf-8",
               HYPERRELAY_STATE_DIR=str(state_dir))
    log = tmp / "server.out"
    handle = open(log, "w", encoding="utf-8", errors="replace")
    proc = subprocess.Popen([sys.executable, "-c", LAUNCH % (REPO / "server.py")],
                            cwd=str(tmp), env=env, stdout=handle, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL)
    port = None
    deadline = time.time() + 180
    while time.time() < deadline and port is None:
        found = re.search(r"Hyper-Relay Server running on [^\s:]+:(\d+)",
                          log.read_text(encoding="utf-8", errors="replace"))
        if found:
            port = int(found.group(1))
        elif proc.poll() is not None:
            break
        else:
            time.sleep(0.5)
    assert port and port != 8080, log.read_text(encoding="utf-8", errors="replace")[-3000:]
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=2).close()
            break
        except OSError:
            time.sleep(0.3)
    try:
        yield {"port": port, "key": PhoneKeyStore(directory=state_dir).read(),
               "project": project, "log": log}
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except Exception:
            proc.kill()
        handle.close()


def _live_rows():
    """Every address the IDE prints for itself, on THIS PC, as (kind, ip, host).
    The Tailscale rows exist only when this PC is signed in; their values are
    read now and never printed."""
    from server.phoneaccess import lan_ip
    from server.phonemode_tailscale import detect_tailscale
    rows = [("loopback 127.0.0.1", "127.0.0.1", "127.0.0.1"),
            ("loopback localhost", "127.0.0.1", "localhost")]
    wifi = lan_ip()
    if wifi:
        rows.append(("wifi address", wifi, wifi))
    ts = detect_tailscale()
    if ts.get("ready") and ts.get("address"):
        rows.append(("tailscale address", ts["address"], ts["address"]))
        if ts.get("name"):
            rows.append(("tailscale name", ts["address"], ts["name"]))
    return rows


def test_d4_live_the_las_save_works_from_every_printed_address(exposed_ide, capsys):
    port, key = exposed_ide["port"], exposed_ide["key"]
    rows = _live_rows()
    saved = []
    for kind, ip, host in rows:
        body = {"filename": "notes.txt", "content": "saved from %s\n" % kind, "message_id": ""}
        status, text, _ = _ask(port, "POST", "/api/files/write", host=ip, body=body, headers={
            "Host": "%s:%d" % (host, port), "Origin": "http://%s:%d" % (host, port),
            "Content-Type": "application/json", "X-HyperRelay-Token": key})
        assert status == 200, "the save from the %s was answered %s" % (kind, status)
        on_disk = (exposed_ide["project"] / "notes.txt").read_text()
        assert on_disk == body["content"], "the %s answered 200 and the file did not change" % kind
        saved.append(kind)
    print("live: saved from %d printed addresses: %s" % (len(saved), ", ".join(saved)))
    assert len(saved) >= 2


def test_d4_live_a_foreign_page_is_refused_and_the_log_says_why(exposed_ide):
    port, key = exposed_ide["port"], exposed_ide["key"]
    before = (exposed_ide["project"] / "notes.txt").read_text()
    status, _, _ = _ask(port, "POST", "/api/files/write?k=%s" % key, body={
        "filename": "notes.txt", "content": "a foreign page wrote this\n"}, headers={
        "Host": "evil.example:%d" % port, "Origin": "http://evil.example:%d" % port,
        "Content-Type": "application/json"})
    assert status == 403
    assert (exposed_ide["project"] / "notes.txt").read_text() == before
    deadline = time.time() + 5
    line = ""
    while time.time() < deadline and not line:
        text = exposed_ide["log"].read_text(encoding="utf-8", errors="replace")
        # httpgate (2026-09-27): a rebound Host is now refused by the front
        # door before the origin guard sees it; either layer's line counts,
        # and both keep the same shape (path, kind, why; never host or key).
        found = [row for row in text.splitlines()
                 if "[origin-guard]" in row or "[httpgate]" in row]
        line = found[-1] if found else ""
        time.sleep(0.2)
    assert line, "the refusal wrote no line"
    assert "/api/files/write" in line and "kind=name" in line
    assert key not in line and "evil.example" not in line and "?k=" not in line
