"""httpgate -- no web page gets past the IDE's front door.

Plan: docs/PLANS/rebuild-engine/2026-09-27-httpgate-no-web-page-gets-past-the-ides-front-door.md

Three defects, each proved here over a REAL socket against the REAL
``RelayHandler`` from ``server.py``, served in-process on a free port (never
8080). Only the route table is replaced -- by a recorder, so a test can prove a
smuggled request was never DISPATCHED rather than merely never answered.

1. A refused request smuggled a second one: the refusal kept the connection
   open, so its unread body was parsed as the next request.
2. No ``Host`` check: a page on a rebound name could read ``relay/`` files.
3. Path containment on ``/project/``, ``/relay/attachments/`` and the static
   branch.
"""
import importlib.util
import json
import os
import re
import socket
import sys
import threading
import types
from pathlib import Path
from urllib.parse import urlparse

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from server import httpgate, origin_guard  # noqa: E402
from server.core.locks import FileLockManager  # noqa: E402

FOREIGN_ORIGIN = "http://evil.example.com"
SECRET = "sk-live-THIS-IS-A-SAVED-KEY"

_SERVER_MODULE = None


def _server_module():
    """``server.py`` loaded by path (the name ``server`` is the package)."""
    global _SERVER_MODULE
    if _SERVER_MODULE is None:
        spec = importlib.util.spec_from_file_location(
            "httpgate_server_main", REPO_ROOT / "server.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _SERVER_MODULE = module
    return _SERVER_MODULE


class _Routes:
    """Stands in for ``server.routes``: records every dispatch it is handed.

    ``/api/probe`` reads its body the way every real route does and answers
    200; ``/api/probe/early-refusal`` answers 400 WITHOUT reading the body --
    the shape of every route that validates before it reads.
    """

    def __init__(self):
        self.seen = []
        self.lock = threading.Lock()

    def _note(self, handler):
        with self.lock:
            self.seen.append((handler.command, handler.path))

    def _answer(self, handler, status, payload):
        body = json.dumps(payload).encode("utf-8")
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    def dispatch_get(self, handler):
        # Routes on the PARSED path, as server/routes/__init__.py does.
        if not urlparse(handler.path).path.startswith("/api/"):
            return False
        self._note(handler)
        self._answer(handler, 200, {"ok": True})
        return True

    def dispatch_post(self, handler):
        self._note(handler)
        if handler.path.startswith("/api/probe/early-refusal"):
            self._answer(handler, 400, {"ok": False})
            return True
        length = int(handler.headers.get("Content-Length") or 0)
        handler.rfile.read(length)
        self._answer(handler, 200, {"ok": True})
        return True

    def dispatch_delete(self, handler):
        self._note(handler)
        self._answer(handler, 200, {"ok": True})
        return True

    def paths(self):
        with self.lock:
            return [path for _, path in self.seen]


class _Gate:
    """An armed or disarmed phone gate that admits every request.

    The key check is ``tests/test_phoneaccess_bind.py``'s business; here only
    ``armed`` matters, because it decides which Hosts the door answers to.
    """

    def __init__(self, armed):
        self.armed = armed

    def authorize(self, path, headers):
        return True, False


@pytest.fixture()
def ide(tmp_path, monkeypatch):
    module = _server_module()
    app = tmp_path / "app"
    project = tmp_path / "project"
    for rel, text in {
        "index.html": "<html>the ide</html>",
        "js/app.js": "console.log('app')",
        "css/app.css": "body{}",
        "relay/roster.json": '{"key": "%s"}' % SECRET,
        "relay/config.json": '{"key": "%s"}' % SECRET,
        "relay/attachments/shot.png": "PNGDATA",
    }.items():
        target = app / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    (project / "assets").mkdir(parents=True)
    (project / "assets" / "logo.png").write_text("LOGO", encoding="utf-8")
    (project / "readme.png").write_text("README", encoding="utf-8")
    (tmp_path / "project-old").mkdir()
    (tmp_path / "project-old" / "secret.png").write_text(SECRET, encoding="utf-8")
    (tmp_path / "outside.png").write_text(SECRET, encoding="utf-8")

    routes = _Routes()
    fake = types.ModuleType("server.routes")
    fake.dispatch_get = routes.dispatch_get
    fake.dispatch_post = routes.dispatch_post
    fake.dispatch_delete = routes.dispatch_delete
    monkeypatch.setitem(sys.modules, "server.routes", fake)
    monkeypatch.setattr(module, "ASSET_ROOT", str(app))
    monkeypatch.setattr(module, "get_active_project_root", lambda: str(project))
    monkeypatch.setattr(module, "FileLockManager", FileLockManager, raising=False)
    monkeypatch.setattr(module, "RELAY_DIR", str(app / "relay"), raising=False)
    monkeypatch.setattr(module, "ATTACHMENTS_DIR", str(app / "relay" / "attachments"),
                        raising=False)
    monkeypatch.setattr(httpgate, "_lan_ip", lambda: "192.168.1.50")
    origin_guard.reset_name_cache()
    monkeypatch.setattr(origin_guard, "_detect_tailscale", lambda: {})

    gate = _Gate(armed=False)
    handler_cls = type("HttpgateRelayHandler", (module.RelayHandler,), {
        "phoneaccess_gate": gate,
        "log_message": lambda self, *a: None,
    })

    class _Srv(module.ThreadingHTTPServer):
        allow_reuse_address = False

    srv = _Srv(("127.0.0.1", 0), handler_cls)
    port = srv.server_address[1]
    assert port != 8080, "this suite must never bind the human's own port"
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    served = types.SimpleNamespace(port=port, routes=routes, gate=gate,
                                   tmp=tmp_path, project=project, app=app)
    try:
        yield served
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


# ------------------------------------------------------------ wire helpers

def _exchange(port, payload, timeout=3.0):
    """Send ``payload`` on ONE socket; return ``(bytes, closed_by_server)``.

    ``closed_by_server`` is True when the server ended the connection, False
    when it was still holding it open when the read timed out.
    """
    sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    out = []
    closed = False
    try:
        sock.sendall(payload)
        while True:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                break
            except ConnectionResetError:
                closed = True
                break
            if not chunk:
                closed = True
                break
            out.append(chunk)
    finally:
        sock.close()
    return b"".join(out).decode("utf-8", "replace"), closed


def _request(verb, path, host, headers=None, body=b"", length=True):
    lines = ["%s %s HTTP/1.1" % (verb, path)]
    if host is not None:
        lines.append("Host: %s" % host)
    for name, value in (headers or {}).items():
        lines.append("%s: %s" % (name, value))
    if length:
        lines.append("Content-Length: %d" % len(body))
    return ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8") + body


def _statuses(raw):
    """Every status code served, including one glued to the previous body."""
    return [int(code) for code in re.findall(r"HTTP/1\.[01] (\d{3}) ", raw)]


def _get(ide, path):
    """A plain GET from this PC's own browser: own Host, no Origin. Asks for
    ``Connection: close`` so a served file does not wait out the read timeout."""
    raw, _ = _exchange(ide.port, _request("GET", path, "127.0.0.1:%d" % ide.port,
                                          {"Connection": "close"}, length=False))
    return raw


def _status(raw):
    statuses = _statuses(raw)
    assert statuses, "nothing was served: %r" % raw[:200]
    return statuses[0]


def _smuggled(ide):
    """A complete second request, harmless, to a route that records it."""
    return _request("POST", "/api/probe/SMUGGLED", "127.0.0.1:%d" % ide.port)


# ------------------------------------------------ 1. the smuggling fix

def test_a_refused_cross_origin_post_cannot_smuggle_a_second_request(ide):
    """>>> THE CRITICAL ONE. <<< A foreign page's POST is refused before its
    body is read; the body is a complete request with no Origin. It must
    never be dispatched, and the server must end the connection."""
    payload = _request("POST", "/api/probe", "127.0.0.1:%d" % ide.port,
                       {"Origin": FOREIGN_ORIGIN, "Content-Type": "text/plain"},
                       body=_smuggled(ide))
    raw, closed = _exchange(ide.port, payload)
    assert _statuses(raw) == [403], raw[:600]
    assert "/api/probe/SMUGGLED" not in ide.routes.paths()
    assert ide.routes.paths() == [], "the refused request itself reached a route"
    assert closed, "the server held the connection open after a refusal"
    assert "connection: close" in raw.lower()


def test_a_refused_post_WITHOUT_a_body_closes_too_and_a_pipelined_request_never_runs(ide):
    payload = (_request("POST", "/api/probe", "127.0.0.1:%d" % ide.port,
                        {"Origin": FOREIGN_ORIGIN})
               + _smuggled(ide))
    raw, closed = _exchange(ide.port, payload)
    assert _statuses(raw) == [403], raw[:600]
    assert ide.routes.paths() == []
    assert closed


def test_an_allowed_keep_alive_connection_still_serves_two_requests(ide):
    """The polarity that outranks the fix: a request whose body WAS read keeps
    the connection, and the next request on it is answered."""
    first = _request("POST", "/api/probe", "127.0.0.1:%d" % ide.port,
                     {"Origin": "http://127.0.0.1:%d" % ide.port}, body=b'{"a": 1}')
    second = _request("GET", "/api/probe/second", "127.0.0.1:%d" % ide.port,
                      length=False)
    raw, closed = _exchange(ide.port, first + second, timeout=1.5)
    assert _statuses(raw) == [200, 200], raw[:800]
    assert ide.routes.paths() == ["/api/probe", "/api/probe/second"]
    assert not closed, "an allowed request closed a keep-alive connection"


def test_a_route_that_refuses_before_reading_its_body_cannot_be_smuggled_through(ide):
    """The census, enforced by construction: over a hundred route refusals
    answer before they read. None of them may leave the body on the wire."""
    payload = _request("POST", "/api/probe/early-refusal", "127.0.0.1:%d" % ide.port,
                       body=_smuggled(ide))
    raw, closed = _exchange(ide.port, payload)
    assert _statuses(raw) == [400], raw[:600]
    assert "/api/probe/SMUGGLED" not in ide.routes.paths()
    assert closed


def test_an_unknown_post_path_404_cannot_be_smuggled_through(ide, monkeypatch):
    """``do_POST``'s own fall-through 404 answers without reading the body."""
    module = _server_module()
    fake = sys.modules["server.routes"]
    monkeypatch.setattr(fake, "dispatch_post", lambda handler: False)
    payload = _request("POST", "/not-a-route", "127.0.0.1:%d" % ide.port,
                       body=_request("DELETE", "/api/probe/SMUGGLED",
                                     "127.0.0.1:%d" % ide.port))
    raw, closed = _exchange(ide.port, payload)
    assert _statuses(raw) == [404], raw[:600]
    assert ide.routes.paths() == []
    assert closed
    assert module.RelayHandler is not None


def test_a_GET_carrying_a_body_cannot_smuggle_one(ide):
    payload = _request("GET", "/index.html", "127.0.0.1:%d" % ide.port,
                       body=_smuggled(ide))
    raw, closed = _exchange(ide.port, payload)
    assert _statuses(raw) == [200], raw[:600]
    assert ide.routes.paths() == []
    assert closed


def test_a_transfer_encoding_body_the_server_never_decodes_cannot_smuggle_one(ide):
    """No route here decodes ``Transfer-Encoding``; a route that reads by
    ``Content-Length`` reads nothing, and whatever follows the headers would be
    parsed as the next request. The connection closes instead.

    The body is the second request itself, not a well-formed chunk: a
    well-formed chunk starts with a hex size line, which the parser rejects
    and closes on anyway -- a test built that way passed WITHOUT the fix
    (measured in the negative control, 2026-09-27)."""
    payload = _request("POST", "/api/probe", "127.0.0.1:%d" % ide.port,
                       {"Transfer-Encoding": "chunked"}, body=_smuggled(ide),
                       length=False)
    raw, closed = _exchange(ide.port, payload)
    assert "/api/probe/SMUGGLED" not in ide.routes.paths()
    assert closed, raw[:600]


def test_two_content_lengths_close_the_connection(ide):
    inner = _smuggled(ide)
    head = ("POST /api/probe HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
            "Content-Length: 0\r\nContent-Length: %d\r\n\r\n" % (ide.port, len(inner)))
    raw, closed = _exchange(ide.port, head.encode() + inner)
    assert "/api/probe/SMUGGLED" not in ide.routes.paths()
    assert closed, raw[:600]


class _FakeHandler:
    """Just enough of a handler for ``refuse_another_page`` to write to."""

    def __init__(self):
        self.headers_sent = []
        self.close_connection = False
        self.command = "POST"
        self.status = None

        class _W:
            def __init__(self):
                self.data = b""

            def write(self, data):
                self.data += data

        self.wfile = _W()

    def send_response(self, code, message=None):
        self.status = code

    def send_header(self, name, value):
        self.headers_sent.append((name.lower(), str(value).lower()))

    def end_headers(self):
        pass


def test_the_origin_guard_refusal_itself_closes_the_connection():
    """The explicit layer, on its own: the one refusal a foreign page can
    trigger says ``Connection: close`` and marks the handler closed, whatever
    the handler class around it does."""
    handler = _FakeHandler()
    assert origin_guard.refuse_another_page(handler) is True
    assert handler.status == 403
    assert ("connection", "close") in handler.headers_sent
    assert handler.close_connection is True


# ------------------------------------------------ 2. the Host allowlist

def _host_get(ide, host, path="/api/probe/host"):
    """A GET with exactly this Host line (``None``: no Host line at all)."""
    raw, closed = _exchange(ide.port, _request("GET", path, host, length=False))
    return raw, closed


@pytest.mark.parametrize("host", ["127.0.0.1:{port}", "localhost:{port}", "[::1]:{port}",
                                  "127.0.0.1", "LOCALHOST:{port}"])
def test_every_spelling_of_this_pc_passes(ide, host):
    raw, _ = _host_get(ide, host.format(port=ide.port))
    assert _status(raw) == 200, raw[:400]
    assert ide.routes.paths() == ["/api/probe/host"]


@pytest.mark.parametrize("host", ["evil.example.com:{port}", "evil.example.com",
                                  "0.0.0.0:{port}", "", "127.0.0.1:{port}x",
                                  "127.0.0.1@evil.example.com", "[::1", "::1",
                                  "localhost.evil.example.com:{port}"])
def test_a_host_that_is_not_this_pc_is_refused_before_any_route(ide, host):
    """The rebinding shape and its malformed cousins. ``0.0.0.0`` is refused on
    purpose: some browsers deliver it to this PC ("0.0.0.0 day")."""
    raw, closed = _host_get(ide, host.format(port=ide.port))
    assert _status(raw) == 403, raw[:400]
    assert "only answers at its own address" in raw
    assert ide.routes.paths() == []
    assert closed


def test_a_missing_host_is_refused(ide):
    raw, closed = _host_get(ide, None)
    assert _status(raw) == 403, raw[:400]
    assert ide.routes.paths() == []
    assert closed


def test_two_host_headers_are_refused(ide):
    head = ("GET /api/probe/host HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
            "Host: evil.example.com:%d\r\n\r\n" % (ide.port, ide.port))
    raw, _ = _exchange(ide.port, head.encode())
    assert _status(raw) == 403, raw[:400]
    assert ide.routes.paths() == []


@pytest.mark.parametrize("verb", ["POST", "DELETE", "OPTIONS", "HEAD"])
def test_every_verb_meets_the_host_check(ide, verb):
    """No Origin at all -- the shape the origin guard admits -- and still
    refused, because the Host is not this PC's."""
    raw, closed = _exchange(ide.port, _request(verb, "/api/probe/verb",
                                               "evil.example.com:%d" % ide.port))
    assert _status(raw) == 403, raw[:400]
    assert ide.routes.paths() == []
    assert closed


def test_the_rebound_page_cannot_read_the_saved_keys(ide):
    """>>> THE HIGH ONE, end to end. <<< Same-origin to the browser, so no
    CORS rule helps; the Host is the only tell."""
    for path in ("/relay/roster.json", "/relay/config.json", "/index.html"):
        raw, _ = _host_get(ide, "evil.example.com:%d" % ide.port, path)
        assert _status(raw) == 403, (path, raw[:400])
        assert SECRET not in raw


def test_the_wifi_address_passes_only_while_the_phone_door_is_armed(ide):
    """The fixture pins this PC's wifi address to 192.168.1.50; the test
    connection arrives on 127.0.0.1, so only the armed rule can admit it."""
    host = "192.168.1.50:%d" % ide.port
    raw, _ = _host_get(ide, host)
    assert _status(raw) == 403, "disarmed door admitted the wifi address"
    ide.gate.armed = True
    raw, _ = _host_get(ide, host)
    assert _status(raw) == 200, raw[:400]


def test_an_absolute_form_target_must_name_this_pc_too(ide):
    own = "127.0.0.1:%d" % ide.port
    raw, _ = _exchange(ide.port, _request(
        "GET", "http://evil.example.com/api/probe/abs", own, length=False))
    assert _status(raw) == 403, raw[:400]
    raw, _ = _exchange(ide.port, _request(
        "GET", "http://%s/api/probe/abs" % own, own, length=False))
    assert _status(raw) == 200, raw[:400]


def test_host_of_reads_every_shape():
    assert httpgate.host_of("127.0.0.1:8080") == "127.0.0.1"
    assert httpgate.host_of("[::1]:8080") == "::1"
    assert httpgate.host_of("[fe80::1%12]") == "fe80::1%12"
    assert httpgate.host_of("Example.COM") == "example.com"
    for bad in ("", "  ", "a:b", "::1", "[::1", "[::1]x", "a@b", "a/b", "a b", None):
        assert httpgate.host_of(bad) is None, bad


def test_the_tailscale_name_passes_only_armed_and_only_on_its_own_interface(monkeypatch):
    """The phone's from-anywhere link is NAME-first. The name comes from
    origin_guard.names_answered_on, which returns it only for the Tailscale
    address that vouched for it -- so a rebind arriving on loopback never
    gets it."""
    tailnet = "100.101.102.103"
    name = "pc.tail1234.ts.net"
    monkeypatch.setattr(origin_guard, "names_answered_on",
                        lambda local: frozenset([name]) if local == tailnet else frozenset())
    monkeypatch.setattr(httpgate, "_lan_ip", lambda: "192.168.1.50")
    for armed, local, expected in ((True, tailnet, True), (False, tailnet, False),
                                   (True, "127.0.0.1", False)):
        addresses, names = httpgate.door_extras(local, armed)
        assert httpgate.host_is_allowed(name, local, addresses, names) is expected, (armed, local)
    assert httpgate.host_is_allowed(tailnet, tailnet) is True       # the arrival address
    assert httpgate.host_is_allowed("evil.example.com", tailnet,
                                    *httpgate.door_extras(tailnet, True)) is False


def test_the_host_refusal_leaves_one_log_line_with_no_host_and_no_key(ide, capsys):
    raw, _ = _host_get(ide, "evil.example.com:%d" % ide.port,
                       "/api/files/write?k=SECRETKEY123")
    assert _status(raw) == 403
    lines = [row for row in capsys.readouterr().out.splitlines() if "[httpgate]" in row]
    assert len(lines) == 1, lines
    assert "GET /api/files/write" in lines[0] and "kind=name" in lines[0]
    assert "evil.example" not in lines[0] and "SECRETKEY123" not in lines[0]
    assert "evil.example" not in raw, "the refusal reflected the host"


# ------------------------------------------------ 3. path containment

_REFUSED = (400, 403, 404)


def _body(raw):
    return raw.split("\r\n\r\n", 1)[1] if "\r\n\r\n" in raw else ""


@pytest.mark.parametrize("path,expected", [
    ("/", "the ide"), ("/index.html", "the ide"), ("/?x=1", "the ide"),
    ("/js/app.js", "console.log"), ("/css/app.css", "body{}"),
    ("/js/app.js?v=3", "console.log"),
    ("/readme.png", "README"),                       # the project-root fallback
])
def test_the_app_and_its_assets_are_still_served(ide, path, expected):
    raw = _get(ide, path)
    assert _status(raw) == 200, (path, raw[:300])
    assert expected in _body(raw)


@pytest.mark.parametrize("path", [
    "/relay/roster.json", "/relay/config.json", "/RELAY/roster.json",
    "/Relay/config.json", "/%72elay/roster.json", "/relay%2froster.json",
    "/relay%5Croster.json", "/./relay/roster.json", "/js/../relay/roster.json",
    "/js/%2e%2e/relay/roster.json", "/relay\roster.json",
    "/relay./roster.json", "/relay%20/roster.json", "/relay.%20./config.json",
    "/RELAY./roster.json",
])
def test_the_saved_keys_are_never_a_static_file(ide, path):
    """Asked for by this PC's own Host, so only the path rule can refuse it."""
    raw = _get(ide, path)
    # 400: CPython's own request-line parser refuses a raw backslash first.
    assert _status(raw) in _REFUSED, (path, raw[:300])
    assert SECRET not in raw, path


@pytest.mark.parametrize("path", [
    "/C:/Windows/win.ini", "/c:%5cwindows%5cwin.ini", "/../outside.png",
    "/%2e%2e/outside.png", "/index.html::$DATA", "/js/..%2f..%2foutside.png",
    "/%00index.html",
])
def test_a_static_path_cannot_leave_the_app_folder(ide, path):
    raw = _get(ide, path)
    # 400: CPython's own request-line parser refuses a raw backslash first.
    assert _status(raw) in _REFUSED, (path, raw[:300])
    assert SECRET not in raw
    assert "[fonts]" not in raw.lower()


def test_the_404_page_does_not_run_the_requested_path_as_script(ide):
    raw = _get(ide, "/%3Cscript%3Ealert(1)%3C/script%3E.js")
    assert _status(raw) == 404, raw[:300]
    assert "<script>" not in raw
    assert "&lt;script&gt;" in raw


@pytest.mark.parametrize("path,expected", [
    ("/project/readme.png", "README"),
    ("/project/readme.png?t=123", "README"),
    ("/project/assets/logo.png", "LOGO"),
    ("/project/assets%2Flogo.png", "LOGO"),       # the IDE's own encodeURIComponent shape
    ("/project/assets%5Clogo.png", "LOGO"),       # a Windows-style relative path
    ("/project/.%2Fassets%2Flogo.png", "LOGO"),
    ("/project/assets%2F..%2Freadme.png", "README"),  # a .. that stays inside
])
def test_a_real_project_file_is_still_served(ide, path, expected):
    raw = _get(ide, path)
    assert _status(raw) == 200, (path, raw[:300])
    assert _body(raw) == expected


def test_an_absolute_project_path_is_refused_even_inside_the_project(ide):
    """Addendum 1: an absolute path is refused on its shape, before the disk is
    touched. The IDE's own pages send project-relative paths only."""
    from urllib.parse import quote
    raw = _get(ide, "/project/" + quote(str(ide.project / "readme.png"), safe=""))
    assert _status(raw) == 403, raw[:300]


@pytest.mark.parametrize("path", [
    "/project/..%2fproject-old%2fsecret.png",   # the sibling the string prefix admitted
    "/project/../project-old/secret.png",
    "/project/..%2foutside.png", "/project/%2e%2e/outside.png",
    "/project/%2e%2e%2foutside.png",
])
def test_a_project_path_cannot_leave_the_project(ide, path):
    raw = _get(ide, path)
    assert _status(raw) == 403, (path, raw[:300])
    assert SECRET not in raw


def test_an_absolute_project_path_outside_the_project_is_refused(ide):
    from urllib.parse import quote
    raw = _get(ide, "/project/" + quote(str(ide.tmp / "outside.png"), safe=""))
    assert _status(raw) == 403, raw[:300]
    assert SECRET not in raw


# Addendum 1: a path that names another machine, a drive or a device is
# refused on its SHAPE. Joined onto the project root it replaced the root, and
# resolving it (os.path.realpath) opens it -- on Windows a \\host\share path
# makes the PC reach out to that host and offer the person's login.
_NOT_THIS_DISK = (
    "/project/%5C%5Chost%5Cshare%5Cx.png",       # \\host\share\x.png
    "/project/%2F%2Fhost%2Fshare%2Fx.png",       # //host/share/x.png
    "/project///host/share/x.png",               # raw slashes
    "/project/%5C/host/share/x.png",             # mixed \ and /
    "/project/%2F%5Chost%5Cshare%5Cx.png",       # mixed / and \
    "/project/%5C%5C%3F%5CUNC%5Chost%5Cshare%5Cx.png",  # \\?\UNC\host\share
    "/project/%5C%5C.%5Cpipe%5Cx",               # \\.\pipe\x
    "/project/C:%5CWindows%5Cwin.ini",           # C:\Windows\win.ini
    "/project/C:/Windows/win.ini",
    "/project/C%3A%5CWindows%5Cwin.ini",
    "/project/c:win.ini",                        # drive-relative
    "/project/%2FWindows%2Fwin.ini",             # rooted, no drive
    "/project/%5CWindows%5Cwin.ini",
    "/project/readme.png::$DATA",                # an NTFS stream
    "/project/readme.png%3A%3A%24DATA",
    "/project/..%2F..%2Foutside.png",            # relative, lexically outside
    # safetyshoulds 1: a Windows device name opens a device, not a file -- in
    # any folder, any letter case, with any extension, after trailing dots and
    # spaces are dropped.
    "/project/nul.png", "/project/a/COM1", "/project/NUL", "/project/nul.",
    "/project/nul%20", "/project/nul.%20", "/project/NUL.tar.gz", "/project/nul%20.txt",
    "/project/Con", "/project/cOn.txt", "/project/aux.c", "/project/PRN.log",
    "/project/COM0", "/project/lpt9.bin", "/project/Lpt1", "/project/COM%C2%B9",
    "/project/CONIN%24", "/project/conin%24.txt", "/project/CONOUT$",
    "/project/assets%2FcOm1%2Flogo.png",         # a device as a folder, encoded slashes
    "/project/assets/nul/logo.png",
)

# The other polarity of the device rule: names that only LOOK like a device.
_NOT_A_DEVICE = (
    "COM10.png", "com10", "LPT10", "nullable.png", "console.log", "connection.png",
    "CONIN", "conin%24x", "LPT", "COM", "nul_x.png", "com1x.png", "x.nul", "a.con.png",
    "con%20sole.png", "auxiliary.png",
)


@pytest.mark.parametrize("path", _NOT_THIS_DISK)
def test_a_project_path_naming_another_machine_or_drive_is_refused(ide, path):
    raw = _get(ide, path)
    assert _status(raw) == 403, (path, raw[:300])
    assert SECRET not in raw


class _DiskTouched(AssertionError):
    pass


def _forbid_the_disk(monkeypatch, seen):
    """Every file-system call ``project_path`` could reach records its path;
    ``seen`` is then the proof."""
    import os

    def trap(name, real):
        def call(path, *a, **k):
            seen.append((name, str(path)))
            return real(path, *a, **k)
        return call

    for name in ("realpath", "exists", "isfile", "isdir", "islink", "lexists"):
        monkeypatch.setattr(os.path, name, trap(name, getattr(os.path, name)))
    for name in ("stat", "lstat", "open", "scandir", "listdir"):
        monkeypatch.setattr(os, name, trap(name, getattr(os, name)))


@pytest.mark.parametrize("path", _NOT_THIS_DISK)
def test_a_refused_project_path_never_touches_the_disk(tmp_path, monkeypatch, path):
    project = tmp_path / "project"
    project.mkdir()
    seen = []
    _forbid_the_disk(monkeypatch, seen)
    assert httpgate.project_path(path, str(project)) is None, path
    assert seen == [], (path, seen)


def test_an_allowed_project_path_does_resolve_links_so_the_trap_can_see(tmp_path, monkeypatch):
    """The other polarity: the trap above is live. A path inside the project IS
    resolved (a link inside the project may point out), and the trap sees it."""
    project = tmp_path / "project"
    (project / "assets").mkdir(parents=True)
    (project / "assets" / "logo.png").write_text("LOGO", encoding="utf-8")
    seen = []
    _forbid_the_disk(monkeypatch, seen)
    found = httpgate.project_path("/project/assets%2Flogo.png", str(project))
    assert found and found.endswith("logo.png")
    assert any(name == "realpath" for name, _ in seen), seen


@pytest.mark.parametrize("path", (
    "//host/share/x.png", "/%5C%5Chost%5Cshare%5Cx.png", "/%2F%2Fhost%2Fshare%2Fx.png",
    "/C:/Windows/win.ini", "/c:win.ini", "/%5C%5C.%5Cpipe%5Cx", "/../outside.png",
))
def test_the_static_and_attachment_branches_touch_the_disk_only_inside_their_folder(
        tmp_path, monkeypatch, path):
    """The census of addendum 1: the other two file branches an unauthenticated
    GET reaches. Whatever they touch lies inside their own folder."""
    import os
    app = tmp_path / "app"
    attachments = app / "relay" / "attachments"
    attachments.mkdir(parents=True)
    seen = []
    _forbid_the_disk(monkeypatch, seen)
    httpgate.static_file(path, (str(app),))
    httpgate.attachment_file("/relay/attachments" + path, str(attachments))
    root = os.path.normcase(str(app))
    for name, touched in seen:
        folded = os.path.normcase(os.path.abspath(touched))
        assert folded == root or folded.startswith(root + os.sep), (path, name, touched)


def test_project_path_both_polarities():
    import os
    root = os.path.abspath("proj-root-for-a-shape-test")
    for good in ("/project/a.png", "/project/a%2Fb.png", "/project/a%5Cb.png",
                 "/project/a%20b.png", "/project/a/./b.png"):
        got = httpgate.project_path(good, root)
        assert got and os.path.normcase(got).startswith(os.path.normcase(root)), good
    for bad in ("/project/", "/project/%00a.png", "/project/a%00.png") + _NOT_THIS_DISK:
        assert httpgate.project_path(bad, root) is None, bad
    assert httpgate.project_path("/project/a.png", "") is None


# ------------------------------------------ safetyshoulds 1: device names

@pytest.fixture(autouse=True)
def _windows_device_rules(monkeypatch):
    """The device rule is Windows' (elsewhere ``aux.c`` is an ordinary file).
    Pinned on, so this suite proves it on any machine."""
    monkeypatch.setattr(httpgate, "DEVICE_NAMES_REFUSED", True)


@pytest.mark.parametrize("name", _NOT_A_DEVICE)
def test_a_name_that_only_looks_like_a_device_is_still_served(tmp_path, name):
    from urllib.parse import unquote
    project = tmp_path / "project"
    project.mkdir()
    (project / unquote(name)).write_text("REAL", encoding="utf-8")
    found = httpgate.project_path("/project/" + name, str(project))
    assert found and found.endswith(unquote(name)), name
    assert not httpgate.names_a_device(unquote(name))


def test_every_device_name_python_knows_is_refused():
    """The enforcer for the closed device set (ADR-072): every DOS device name
    the running Python's own ``ntpath`` lists is refused here too."""
    import ntpath
    known = getattr(ntpath, "_reserved_names", None)
    if not known:
        pytest.skip("this Python keeps no device list")
    for name in known:
        assert httpgate.names_a_device(name), name
        assert httpgate.names_a_device("folder/%s.txt" % name.lower()), name


def test_the_device_rule_is_off_where_windows_rules_do_not_apply(tmp_path, monkeypatch):
    """Off Windows, ``aux.c`` is an ordinary source file and stays servable."""
    monkeypatch.setattr(httpgate, "DEVICE_NAMES_REFUSED", False)
    monkeypatch.setattr(httpgate, "_inside", lambda root, candidate: True)
    monkeypatch.setattr(httpgate, "_private_or_ide_relay", lambda root, candidate: False)
    assert httpgate.project_path("/project/aux.c", str(tmp_path))
    assert httpgate.clean_relative("/aux.c") == "aux.c"


@pytest.mark.parametrize("path", ("/nul", "/NUL.html", "/js/CON.js", "/CONIN%24",
                                  "/js/com1/app.js", "/nul%20.png"))
def test_a_static_or_attachment_device_name_is_refused_before_the_disk(
        tmp_path, monkeypatch, path):
    app = tmp_path / "app"
    attachments = app / "relay" / "attachments"
    attachments.mkdir(parents=True)
    seen = []
    _forbid_the_disk(monkeypatch, seen)
    assert httpgate.static_file(path, (str(app),))[0] == 403, path
    assert httpgate.attachment_file("/relay/attachments" + path, str(attachments)) is None
    assert seen == [], (path, seen)


# ------------------------------------ safetyshoulds 2: relay/ in /project/

_RELAY_AS_PROJECT = (
    "/project/relay/roster.json", "/project/relay%2Froster.json", "/project/RELAY/config.json",
    "/project/Relay%5Croster.json", "/project/relay.%2Froster.json",
    "/project/relay%20/roster.json", "/project/relay.%20./config.json",
    "/project/js%2F..%2Frelay%2Froster.json", "/project/./relay/roster.json",
    "/project/relay/attachments/shot.png",
)


@pytest.mark.parametrize("path", _RELAY_AS_PROJECT)
def test_the_ide_folder_opened_as_the_project_keeps_relay_private(ide, monkeypatch, path):
    """The person opens the HyperRelay folder itself as the project: /project/
    must still never serve relay/ (roster.json holds the saved keys)."""
    module = _server_module()
    monkeypatch.setattr(module, "get_active_project_root", lambda: str(ide.app))
    raw = _get(ide, path)
    assert _status(raw) == 403, (path, raw[:300])
    assert SECRET not in raw and "PNGDATA" not in raw
    # the other polarity: the same project still serves its own files
    raw = _get(ide, "/project/js%2Fapp.js")
    assert _status(raw) == 200 and "console.log" in raw


@pytest.mark.parametrize("path", _RELAY_AS_PROJECT)
def test_a_relay_path_in_the_ide_folder_is_refused_before_the_disk(tmp_path, monkeypatch, path):
    """``relay/`` at the top of the project is refused on its TEXT, before any
    link is resolved -- the same rule the static branch keeps."""
    app = tmp_path / "app"
    (app / "relay").mkdir(parents=True)
    seen = []
    _forbid_the_disk(monkeypatch, seen)
    assert httpgate.project_path(path, str(app)) is None, path
    assert seen == [], (path, seen)


def _junction(link, target):
    """A directory link, as a person or a tool could leave one. None when this
    machine refuses to make one."""
    import os
    try:
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
        return link
    except (ImportError, OSError):
        try:
            os.symlink(str(target), str(link), target_is_directory=True)
            return link
        except OSError:
            return None


def test_a_link_inside_the_ide_folder_into_relay_is_refused(tmp_path):
    """Opened as the project, the IDE folder holds a link ``js/r`` -> ``relay``.
    The text names no relay/, the target is inside the project -- only the link
    check sees it."""
    app = tmp_path / "app"
    (app / "relay").mkdir(parents=True)
    (app / "relay" / "roster.json").write_text(SECRET, encoding="utf-8")
    (app / "js").mkdir()
    if _junction(app / "js" / "r", app / "relay") is None:
        pytest.skip("this machine makes no directory links")
    assert httpgate.project_path("/project/js/r/roster.json", str(app)) is None
    assert httpgate.project_path("/project/js%2Fr%2Froster.json", str(app)) is None
    assert httpgate.project_path("/project/js/app.js", str(app))       # other polarity


def test_a_project_above_the_ide_folder_cannot_reach_its_relay(tmp_path, monkeypatch):
    """A project opened ABOVE the IDE's folder (the desktop, a drive) reaches the
    live relay/ as ``<ide folder>/relay``. Refused on both file branches: the
    IDE's own relay folder is private wherever the project starts."""
    from server import workspace
    app = tmp_path / "HyperRelay"
    (app / "relay").mkdir(parents=True)
    (app / "relay" / "roster.json").write_text(SECRET, encoding="utf-8")
    (app / "notes.png").write_text("NOTES", encoding="utf-8")
    monkeypatch.setattr(workspace, "RELAY_DIR", str(app / "relay"))
    for path in ("/project/HyperRelay/relay/roster.json",
                 "/project/HyperRelay%2FRELAY%2Froster.json"):
        assert httpgate.project_path(path, str(tmp_path)) is None, path
    assert httpgate.static_file("/HyperRelay/relay/roster.json", (str(tmp_path),))[0] != 200
    # the other polarity: the rest of that project is still served
    assert httpgate.project_path("/project/HyperRelay/notes.png", str(tmp_path))
    assert httpgate.static_file("/HyperRelay/notes.png", (str(tmp_path),))[0] == 200


def test_a_project_of_its_own_with_no_live_relay_is_unaffected(tmp_path, monkeypatch):
    """No relay folder recorded (a test, or before start-up finishes): the
    top-level relay/ rule still holds; nothing else is refused."""
    from server import workspace
    monkeypatch.setattr(workspace, "RELAY_DIR", None)
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "b.png").write_text("B", encoding="utf-8")
    assert httpgate.project_path("/project/a/b.png", str(tmp_path))
    assert httpgate.project_path("/project/relay/x.png", str(tmp_path)) is None


def test_a_real_attachment_is_still_served(ide):
    raw = _get(ide, "/relay/attachments/shot.png")
    assert _status(raw) == 200, raw[:300]
    assert _body(raw) == "PNGDATA"
    assert "image/png" in raw


@pytest.mark.parametrize("path", [
    "/relay/attachments/../roster.json", "/relay/attachments/..%2froster.json",
    "/relay/attachments/%2e%2e/roster.json", "/relay/attachments/..\roster.json",
    "/relay/attachments/C:/Windows/win.ini", "/relay/attachments/",
])
def test_an_attachment_path_cannot_leave_the_attachments_folder(ide, path):
    raw = _get(ide, path)
    # 400: CPython's own request-line parser refuses a raw backslash first.
    assert _status(raw) in _REFUSED, (path, raw[:300])
    assert SECRET not in raw


def test_clean_relative_both_polarities():
    assert httpgate.clean_relative("/") == "index.html"
    assert httpgate.clean_relative("/js/a%20b.js") == "js/a b.js"
    assert httpgate.clean_relative("/./js//app.js") == "js/app.js"
    for bad in ("/a%2Fb", "/a%5cb", "/../x", "/a/%2e%2e/x", "/C:/x", "/a::$DATA", "/a%00b"):
        assert httpgate.clean_relative(bad) is None, bad
    assert httpgate.is_private("relay/x") and httpgate.is_private("RELAY")
    assert not httpgate.is_private("relayish/x") and not httpgate.is_private("js/relay/x")
    # Windows drops trailing dots and spaces from a name: relay. IS relay.
    assert httpgate.is_private("relay./x") and httpgate.is_private("relay /x")
    assert httpgate.is_private("Relay. ./x")


def test_the_phone_door_serves_the_app_on_this_pcs_real_wifi_address(ide, monkeypatch):
    """The phone's own path, over a real socket: the app, its script and an
    API call, arriving on this PC's REAL wifi address with that address as the
    Host -- the shape the phone link produces. Armed door, as the phone uses."""
    from server.phoneaccess import lan_ip

    address = lan_ip()
    if not address:
        pytest.skip("this PC has no wifi address to arrive on")
    module = _server_module()
    gate = _Gate(armed=True)
    monkeypatch.setattr(httpgate, "_lan_ip", lambda: address)
    handler_cls = type("HttpgatePhoneDoor", (module.RelayHandler,), {
        "phoneaccess_gate": gate, "log_message": lambda self, *a: None})
    srv = module.ThreadingHTTPServer((address, 0), handler_cls)
    port = srv.server_address[1]
    assert port != 8080
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        host = "%s:%d" % (address, port)
        phone = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)",
                 "Connection": "close"}
        for path, expected in (("/", "the ide"), ("/js/app.js", "console.log")):
            sock = socket.create_connection((address, port), timeout=5)
            try:
                sock.sendall(_request("GET", path, host, phone, length=False))
                raw = b""
                while True:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    raw += chunk
            finally:
                sock.close()
            text = raw.decode("utf-8", "replace")
            assert _status(text) == 200, (path, text[:300])
            assert expected in text
        sock = socket.create_connection((address, port), timeout=5)
        try:
            sock.sendall(_request("GET", "/relay/roster.json", host, phone, length=False))
            text = sock.recv(65536).decode("utf-8", "replace")
        finally:
            sock.close()
        assert _status(text) == 403 and SECRET not in text
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)
