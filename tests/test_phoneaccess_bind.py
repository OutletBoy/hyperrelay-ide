"""phoneaccess (IDE half) -- the bind host, the two launchers, and the token gate.

Contract under test (plan
docs/PLANS/done/loop-cost-and-ops/2026-09-12-phoneaccess-the-user-chooses-local-or-the-whole-house.md
section 6, "Done-test"):

* the IDE's default with no argument is loopback -- asserted against the value
  ``server.py`` ACTUALLY binds, read out of its own AST, never out of a .bat string;
* the local default answers on 127.0.0.1 and is REFUSED on this machine's LAN address;
* the exposed launcher answers on BOTH;
* the exposed IDE refuses everything without the token, the first page load included;
* THE TOKEN IS NEVER IN THE SERVED BYTES -- fetched and searched, headers
  included; section 9 scopes that to the responses the gate reaches and
  measures the one pre-gate path CPython answers by itself;
* the local launcher behaves identically with and without a token.

Every network assertion here is MEASURED against a real socket on a real port.
Nothing in this module asserts on a string in a batch file as a proxy for behaviour.
"""

import ast
import hmac
import http.server
import os
import re
import socket
import socketserver
import sys
import threading
import time
import pathlib
import urllib.parse
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

SERVER_PY = REPO_ROOT / "server.py"
LOCAL_LAUNCHER = REPO_ROOT / "restart_server.bat"
EXPOSED_LAUNCHER = REPO_ROOT / "Start_IDE_For_Phone_EXPOSED.bat"
GUIDES = REPO_ROOT / "docs" / "Master-Project-Guide" / "services"
AWAY_FROM_HOME_PAGE = GUIDES / "away-from-home.md"
STARTUP_SCRIPTS_GUIDE = GUIDES / "windows-startup-scripts.md"
ROOT_README = REPO_ROOT / "README.md"


# ---------------------------------------------------------------- helpers


def lan_ip():
    """This machine's LAN address, with no traffic and no privileges."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("203.0.113.1", 9))   # TEST-NET-3; a UDP connect sends nothing
        return sock.getsockname()[0]
    finally:
        sock.close()


def _server_py_ast():
    return ast.parse(SERVER_PY.read_text(encoding="utf-8", errors="replace"))


def _bind_call():
    """The one ``ThreadingHTTPServer(...)`` CALL in server.py -- the real bind site."""
    calls = [
        n for n in ast.walk(_server_py_ast())
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id == "ThreadingHTTPServer"
    ]
    assert len(calls) == 1, (
        "expected exactly one ThreadingHTTPServer() bind site, found %d" % len(calls)
    )
    return calls[0]


def _bind_host_expr():
    call = _bind_call()
    assert call.args, "ThreadingHTTPServer() called with no arguments"
    addr = call.args[0]
    assert isinstance(addr, ast.Tuple) and addr.elts, "first argument is not a (host, port) tuple"
    return addr.elts[0]


def production_default_bind_host():
    """The host server.py binds when it is started with NO argument.

    Read out of server.py's own AST so this measures the production bind site.
    (Reading the AST, rather than importing, also keeps this suite out of the
    several seconds server.py spends starting its engines. Importing it is no
    longer DANGEROUS -- the `serverport` slice put the bind behind a __main__
    guard -- but it is still not free, and the bind site is what is wanted.)
    """
    expr = _bind_host_expr()
    if isinstance(expr, ast.Constant):
        return expr.value
    if isinstance(expr, ast.Name):
        assert expr.id == "BIND_HOST", "unexpected bind-host name %r in server.py" % expr.id
        from server.phoneaccess import resolve_bind_host
        return resolve_bind_host([])
    raise AssertionError("unrecognised bind-host expression in server.py: %s" % ast.dump(expr))


class _Serving:
    """A real threading HTTP server on a real ephemeral port."""

    def __init__(self, bind_host, handler_cls):
        self.bind_host = bind_host
        self.handler_cls = handler_cls

    def __enter__(self):
        class _Srv(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self.srv = _Srv((self.bind_host, 0), self.handler_cls)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=5)
        return False


def raw_get(host, port, path="/", headers=None, timeout=6):
    """Return the COMPLETE served bytes -- status line, headers and body."""
    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        req = "GET %s HTTP/1.1\r\nHost: %s:%d\r\nConnection: close\r\n" % (path, host, port)
        for key, value in (headers or {}).items():
            req += "%s: %s\r\n" % (key, value)
        req += "\r\n"
        sock.sendall(req.encode("ascii"))
        out = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            out.append(chunk)
        return b"".join(out).decode("utf-8", "replace")
    finally:
        sock.close()


def raw_request(verb, host, port, path="/", timeout=6, headers=None):
    """A request with a verb other than GET, carrying any headers named.

    ``headers`` exists because the interesting question about a POST is
    often what the CALLER said about itself -- an ``Origin``, which is the
    one thing a browser puts on a cross-site POST and a script does not.
    Without it this helper can only ever send the shape a non-browser
    sends, and a guard that reads ``Origin`` is unmeasurable through it.
    """
    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        request = ("%s %s HTTP/1.1\r\nHost: %s\r\n"
                   "Content-Length: 0\r\nConnection: close\r\n"
                   % (verb, path, host))
        for name, value in (headers or {}).items():
            request += "%s: %s\r\n" % (name, value)
        request += "\r\n"
        sock.sendall(request.encode("ascii"))
        out = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            out.append(chunk)
        return b"".join(out).decode("utf-8", "replace")
    finally:
        sock.close()


def raw_request_line(host, port, line, timeout=6):
    """Send ONE literal request line -- malformed ones included -- and return
    every byte served back.

    ``raw_get`` builds a well-formed line by construction, so it cannot reach
    the paths CPython's own parser answers before any code in this repo runs.
    This can, which is the only way to measure what those responses carry.
    """
    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        sock.sendall((line + "\r\n\r\n").encode("latin-1"))
        out = []
        while True:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:          # a shape that answers nothing at all
                break
            if not chunk:
                break
            out.append(chunk)
        return b"".join(out).decode("utf-8", "replace")
    finally:
        sock.close()


def status_of(raw):
    assert raw, "no bytes were served at all"
    return int(raw.split("\r\n", 1)[0].split(" ")[1])


def served_headers(raw):
    """Every header the server actually WROTE, as ``(lower-name, value)`` pairs.

    The header block only. This server's 404 echoes the request path into the
    BODY, so a substring found anywhere in the served bytes is not evidence
    about a header -- it has to come off the head.
    """
    head = raw.split("\r\n\r\n", 1)[0]
    pairs = []
    for line in head.split("\r\n")[1:]:
        name, separator, value = line.partition(":")
        if separator:
            pairs.append((name.strip().lower(), value.strip()))
    return pairs


def header_values(raw, name):
    """Every value served for ``name``; ``[]`` when the server never wrote it.

    A list, not a bool: two copies of a header is its own defect, and an
    equality assertion against a one-element list catches it.
    """
    return [value for key, value in served_headers(raw) if key == name.lower()]


def refused(host, port, timeout=6):
    """True when nothing is listening for us at host:port."""
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError:
        return True
    sock.close()
    return False


class _QuietHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"ide")

    def log_message(self, *args):
        pass


INDEX_BODY = b"<html>the IDE</html>"


def _gated_handler(gate, body=INDEX_BODY):
    """A handler shaped like production, not like a convenient stub.

    Composition first: the mixin FIRST and a SimpleHTTPRequestHandler-family base
    second, with an ``end_headers`` of its own that delegates through ``super()``
    -- the MRO server.py actually runs.

    Then the two things about ``RelayHandler.do_GET`` that matter here, both
    measured at source before this fixture was written:

    * ``server.py:988`` routes on a LITERAL path comparison (``self.path == '/'``),
      so a query string on ``/`` misses the index and falls through;
    * ``server.py:1009`` writes the unmatched path back into the 404 BODY
      (``File not found: {request_path}``).

    A stub that answered 200 to everything hid both, and hid the leak that falls
    out of the second one. This fixture reproduces both.
    """
    from server.phoneaccess import PhoneAccessMixin

    assets = {"/": body, "/index.html": body, "/js/app.js": b"// the IDE's script"}

    class _Handler(PhoneAccessMixin, http.server.SimpleHTTPRequestHandler):
        phoneaccess_gate = gate
        seen_paths = []
        seen_request_lines = []

        def end_headers(self):                       # mirrors RelayHandler.end_headers
            self.send_header("Cache-Control", "no-store")
            return super().end_headers()

        def do_GET(self):
            type(self).seen_paths.append(self.path)
            type(self).seen_request_lines.append(self.requestline)
            if self.path in assets:                  # the literal compare
                payload = assets[self.path]
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            request_path = self.path.lstrip("/")
            payload = ("<h1>404 Not Found</h1><p>File not found: %s</p>"
                       % request_path).encode("utf-8")
            self.send_response(404)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    return _Handler


@pytest.fixture(autouse=True)
def _the_key_store_is_never_the_real_one(tmp_path, monkeypatch):
    """>>> NO TEST IN THIS FILE TOUCHES THE KEY ON THIS MACHINE. <<<

    Since ``phonemode-bookmark`` the key is a real file on a real per-user path
    (``server/phonekey.py``), and the person running this suite has that key in
    their phone's bookmark. A test that read it would be reading their
    credential; a test that reset it would lock their phone out with no warning
    and no message anywhere saying why.

    Autouse, every test, whether or not it thinks it needs one -- including the
    ones that start the REAL ``server.py`` as a child process, which inherits
    this environment. The override is honoured because
    ``phonekey.default_dir()`` re-reads it on every call rather than caching.
    """
    from server import phonekey

    home = tmp_path / "state"
    monkeypatch.setenv(phonekey.ENV_DIR, str(home))
    return home


@pytest.fixture()
def exposed_gate():
    from server.phoneaccess import PhoneAccessGate
    return PhoneAccessGate("0.0.0.0")


@pytest.fixture()
def local_gate():
    from server.phoneaccess import PhoneAccessGate
    return PhoneAccessGate("127.0.0.1")


# ------------------------------------------------- 1. the bind host itself


def test_the_ide_default_with_no_argument_is_loopback():
    """The hole this slice closes: a bare `python server.py` must not face the LAN."""
    assert production_default_bind_host() == "127.0.0.1"


def test_the_bind_site_takes_its_host_from_the_resolver_not_a_literal():
    """Named enforcer: server.py's real bind site reads BIND_HOST, so the resolver
    the rest of this module tests is the one production actually runs."""
    expr = _bind_host_expr()
    assert isinstance(expr, ast.Name) and expr.id == "BIND_HOST", (
        "server.py binds a hard-coded host; the knob is not wired into the bind site"
    )


def test_local_default_answers_on_loopback_and_is_refused_on_the_lan_address():
    """THE NEGATIVE CONTROL. Against an unmodified server.py the bind host is the
    empty string, the LAN address ANSWERS, and this test is RED."""
    host = production_default_bind_host()
    ip = lan_ip()
    with _Serving(host, _QuietHandler) as srv:
        assert status_of(raw_get("127.0.0.1", srv.port)) == 200, "loopback must answer"
        assert refused(ip, srv.port), (
            "the LAN address %s answered on the IDE's default bind (%r) -- "
            "the default is not loopback" % (ip, host)
        )


def test_the_exposed_host_answers_on_both_loopback_and_the_lan_address():
    from server.phoneaccess import resolve_bind_host

    host = resolve_bind_host(["--host", "0.0.0.0"])
    ip = lan_ip()
    with _Serving(host, _QuietHandler) as srv:
        assert status_of(raw_get("127.0.0.1", srv.port)) == 200
        assert status_of(raw_get(ip, srv.port)) == 200


def test_resolve_bind_host_reads_the_one_knob_in_both_spellings():
    from server.phoneaccess import DEFAULT_BIND_HOST, resolve_bind_host

    assert DEFAULT_BIND_HOST == "127.0.0.1"
    assert resolve_bind_host([]) == "127.0.0.1"
    assert resolve_bind_host(None) == "127.0.0.1"
    assert resolve_bind_host(["--host", "0.0.0.0"]) == "0.0.0.0"
    assert resolve_bind_host(["--host=0.0.0.0"]) == "0.0.0.0"
    assert resolve_bind_host(["--other", "x", "--host", "10.0.0.37"]) == "10.0.0.37"


def test_an_ambient_environment_variable_cannot_open_the_ide_to_the_lan():
    """The knob is the command line and nothing else: a stale variable left in a
    shell profile must not silently expose a local launch."""
    from server.phoneaccess import resolve_bind_host

    names = ("HOST", "BIND_HOST", "HYPERRELAY_HOST", "HYPERRELAY_BIND_HOST")
    for name in names:
        os.environ[name] = "0.0.0.0"
    try:
        assert resolve_bind_host([]) == "127.0.0.1"
    finally:
        for name in names:
            os.environ.pop(name, None)


def test_loopback_classification_covers_both_polarities():
    from server.phoneaccess import is_exposed_host, is_loopback_host

    for host in ("127.0.0.1", "127.0.0.5", "localhost", "LOCALHOST", "::1"):
        assert is_loopback_host(host), "%r should classify as loopback" % host
        assert not is_exposed_host(host)
    for host in ("", "0.0.0.0", "::", "10.0.0.37", "192.168.1.10"):
        assert is_exposed_host(host), "%r should classify as exposed" % host
        assert not is_loopback_host(host)


def test_an_unrecognised_host_arms_the_gate_rather_than_disarming_it():
    """ADR-072: WILDCARD_HOSTS is an enumerated literal standing for a class,
    so name what enforces the class. It is NOT the set -- it is the fail-closed
    default, and this is the test that holds it. A spelling nobody thought of
    must still come out exposed."""
    from server.phoneaccess import PhoneAccessGate, is_exposed_host, is_loopback_host

    for host in ("0.0.0.0.0", "ANY", "0::0", "not-a-host", "  ", "0x7f000001"):
        assert not is_loopback_host(host), "%r was taken for loopback" % host
        assert is_exposed_host(host)
        assert PhoneAccessGate(host).armed is True, "%r disarmed the gate" % host


# ---------------------------------------------------- 2. arming the gate


def test_the_gate_arms_on_an_exposed_bind_and_stays_disarmed_on_loopback(exposed_gate, local_gate):
    assert exposed_gate.armed is True
    assert exposed_gate.token
    assert local_gate.armed is False
    assert local_gate.token is None


def test_the_gate_arms_for_a_bare_empty_host():
    """An empty host is every interface -- the exact shape server.py shipped."""
    from server.phoneaccess import PhoneAccessGate

    assert PhoneAccessGate("").armed is True


def test_the_token_is_stable_for_the_life_of_the_process(exposed_gate, tmp_path):
    """A regenerated token silently invalidates the phone the LA already set up.

    >>> WIDENED 2026-09-16 (slice ``phonemode-bookmark``), NOT REPLACED. <<<

    The original assertion -- the first three lines below -- was never wrong. It
    was NARROW: it pinned the key stable FOR THE LIFE OF THE PROCESS, and that
    narrowness is the whole reason nobody noticed that the key died at every
    restart and took the phone's bookmark with it. Deleting it and writing a
    fresh test would lose the record that process-lifetime stability was a
    deliberate contract; it is kept, and the same sentence is now measured
    across a restart as well.

    "A restart" here is a SECOND PYTHON PROCESS, not this one reading the file
    twice. A file read twice proves the file did not change; it says nothing
    about whether a new process would go and look at it. The end-to-end form --
    the real ``server.py`` started twice, with the key read off the banner the
    LA actually reads -- is
    ``test_the_key_the_phone_bookmarked_survives_a_real_restart`` below.
    """
    from server.phoneaccess import PhoneAccessGate
    from server.phonekey import PhoneKeyStore

    # 1. the original contract, unchanged: stable for the life of the process.
    first = exposed_gate.token
    for _ in range(5):
        assert exposed_gate.token == first

    # 2. the same sentence, across a restart. A gate armed from this PC's store
    #    hands out the stored key...
    home = tmp_path / "widened"
    store = PhoneKeyStore(home)
    stored = store.token()
    assert PhoneAccessGate("0.0.0.0", key_store=store).token == stored
    assert PhoneAccessGate("0.0.0.0", key_store=PhoneKeyStore(home)).token == stored

    # ...and so does a SEPARATE PROCESS that has never seen this one.
    other = _key_read_by_another_process(home)
    assert other == stored, (
        "a second python process read %r where this one stored %r, so the key "
        "does not survive a restart and every bookmarked phone is locked out "
        "by it" % (other, stored)
    )

    # 3. THE OTHER POLARITY. Without it, a store that returned a constant --
    #    or a test that was reading its own variable back -- would pass step 2
    #    while measuring nothing at all.
    elsewhere = _key_read_by_another_process(tmp_path / "a-different-pc")
    assert elsewhere and elsewhere != stored, (
        "a store pointed at an EMPTY directory handed back the same key, so "
        "this measurement is not sensitive to the file it claims to read"
    )


def _key_read_by_another_process(home):
    """``phonekey``'s answer in a CHILD process pointed at ``home``.

    A real restart of the only thing that matters here: a fresh interpreter,
    fresh imports, no state carried over from this one. Prints nothing but the
    key, so a traceback or a stray print cannot be mistaken for one.
    """
    import subprocess

    completed = subprocess.run(
        [sys.executable, "-c",
         "import sys; from server.phonekey import PhoneKeyStore; "
         "sys.stdout.write(PhoneKeyStore(sys.argv[1]).token())",
         str(home)],
        cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=120,
    )
    assert completed.returncode == 0, (
        "the child process could not read the key (rc=%s):\n%s\n%s"
        % (completed.returncode, completed.stdout, completed.stderr)
    )
    return completed.stdout.strip()


def test_two_gates_do_not_share_a_token():
    """Two gates built the way every OTHER test here builds them -- with no
    store -- still get their own key. The stored key is opt-in, by handing a
    store over, and nothing acquires one by accident."""
    from server.phoneaccess import PhoneAccessGate

    assert PhoneAccessGate("0.0.0.0").token != PhoneAccessGate("0.0.0.0").token


def test_a_loopback_start_never_asks_for_the_key_and_never_creates_the_file():
    """There is no door on loopback, so there is no key -- and a secret that is
    written to disk for nobody is a secret to leak for free.

    Asserted on the STORE being asked, not only on the file being absent: a
    gate that asked and then threw the answer away would leave no file on a
    machine where the write failed, and would pass a file-absence check while
    minting and storing a credential nothing uses.
    """
    from server.phoneaccess import PhoneAccessGate
    from server.phonekey import PhoneKeyStore

    class _Recording(PhoneKeyStore):
        asked = 0

        def token(self):
            type(self).asked += 1
            return super().token()

    store = _Recording()
    gate = PhoneAccessGate("127.0.0.1", key_store=store)
    assert gate.armed is False
    assert gate.token is None
    assert _Recording.asked == 0, "a loopback start asked for a key it has no door for"
    assert not store.path.exists(), "a loopback start wrote a key file"

    # The polarity that makes the count above mean something.
    PhoneAccessGate("0.0.0.0", key_store=store)
    assert _Recording.asked == 1


def test_the_session_cookie_value_is_not_the_token(exposed_gate):
    """The cookie is what the browser carries afterwards; it must never be the token."""
    assert exposed_gate.session
    assert exposed_gate.session != exposed_gate.token
    assert exposed_gate.token not in exposed_gate.set_cookie_value()


#: A credential of the same shape as the real one and deliberately NOT equal to
#: it. The WRONG key is the case a short-circuiting ``==`` answers early, so it
#: is the case the constant-time compare has to be proved on.
A_WRONG_TOKEN = "WRONG-TOKEN-OF-THE-SAME-SHAPE-AAAAAAAAAAAA"


class _RecordingHmac:
    """Stands in for the ``hmac`` module that ``phoneaccess`` imported.

    ``compare_digest`` is the only attribute that module uses. Every call is
    recorded and then DELEGATED to the real one, so the gate behaves exactly as
    it ships while the test watches. An ``answer`` can also be forced, which is
    how the gate's decision is proved to ride on this function's return value
    rather than merely to happen alongside it.
    """

    def __init__(self, answer=None):
        self.calls = []
        self.answer = answer

    def compare_digest(self, presented, expected):
        self.calls.append((presented, expected))
        if self.answer is None:
            return hmac.compare_digest(presented, expected)
        return self.answer


#: Said once, because all four assertions below can fail the same two ways.
_WHY_IT_COULD_BE_RED = (
    "either the secret is no longer compared with hmac.compare_digest, or "
    "phoneaccess stopped reaching it through its own module attribute (an "
    "'from hmac import compare_digest' refactor), in which case patch THAT "
    "name here. Read the module before weakening this test."
)


def test_the_token_comparison_is_constant_time(exposed_gate, monkeypatch):
    """Named enforcer for the constant-time requirement -- BEHAVIOURAL, by force.

    The version of this test that shipped first read ``authorize``'s SOURCE for
    the name ``compare_digest``. A mutant that kept the name, kept the word and
    replaced the body of ``_matches`` with ``==`` on the secret passed all 47
    tests (CQ review 2026-09-15, mutant M2). A test that cannot go red when the
    property it names is removed is not an enforcer, so this one asserts nothing
    about the source and everything about what runs:

    1. ``compare_digest`` is the callable the secret actually reaches, and it is
       handed the presented value and the expected one;
    2. on BOTH polarities -- the key that works and a key that does not;
    3. the gate's ANSWER is that function's return value, forced both ways and
       measured on the HTTP status. Without (3) a mutant could call
       ``compare_digest`` for show and still decide the request with ``==``.

    Every request below is a real one over a real socket, through the same mixin
    production runs.
    """
    from server import phoneaccess

    token = exposed_gate.token
    expected = token.encode("utf-8")

    # 1 + 2a. The key that works: the compare happens, and it is the real one.
    recorder = _RecordingHmac()
    monkeypatch.setattr(phoneaccess, "hmac", recorder)
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        accepted = raw_get("127.0.0.1", srv.port, "/?k=%s" % token)
    assert status_of(accepted) == 200, "the correct key stopped working"
    assert recorder.calls == [(expected, expected)], (
        "the accepted key did not reach hmac.compare_digest: %r -- %s"
        % (recorder.calls, _WHY_IT_COULD_BE_RED)
    )

    # 2b. The key that does not work -- the timing-sensitive half. Exactly one
    #     call, carrying the presented value AND the secret it is judged against.
    recorder = _RecordingHmac()
    monkeypatch.setattr(phoneaccess, "hmac", recorder)
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        refusal = raw_get("127.0.0.1", srv.port, "/?k=%s" % A_WRONG_TOKEN)
    assert status_of(refusal) == 403, "a wrong key was admitted"
    assert recorder.calls == [(A_WRONG_TOKEN.encode("utf-8"), expected)], (
        "the WRONG key was judged by something other than hmac.compare_digest: "
        "%r -- %s" % (recorder.calls, _WHY_IT_COULD_BE_RED)
    )

    # 3a. Force the compare to say YES about a wrong key: the gate must open.
    #     If the decision were taken by an ``==`` beside the call, this stays 403.
    monkeypatch.setattr(phoneaccess, "hmac", _RecordingHmac(answer=True))
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        forced_open = raw_get("127.0.0.1", srv.port, "/?k=%s" % A_WRONG_TOKEN)
    assert status_of(forced_open) == 200, (
        "the gate refused a key that compare_digest approved, so its decision "
        "does not ride on the constant-time compare -- %s" % _WHY_IT_COULD_BE_RED
    )

    # 3b. And the other polarity: say NO about the right key, the gate must shut.
    monkeypatch.setattr(phoneaccess, "hmac", _RecordingHmac(answer=False))
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        forced_shut = raw_get("127.0.0.1", srv.port, "/?k=%s" % token)
    assert status_of(forced_shut) == 403, (
        "the gate admitted a key that compare_digest rejected -- %s"
        % _WHY_IT_COULD_BE_RED
    )


# ---------------------------------------------- 3. the gate, over real HTTP


def test_the_exposed_ide_refuses_the_first_page_load_without_a_token(exposed_gate):
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        for host in ("127.0.0.1", lan_ip()):
            raw = raw_get(host, srv.port, "/")
            assert status_of(raw) == 403, "the first page load was served to %s ungated" % host
            assert "the IDE" not in raw


def test_the_exposed_ide_refuses_every_verb_and_every_path_without_a_token(exposed_gate):
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        for path in ("/", "/index.html", "/api/config", "/js/app.js", "/?k=",
                     # /api/phonemode added 2026-09-16: the supervising seat and a
                     # headless browser both hit 403 here from LOOPBACK and it was
                     # briefly read as a defect. It is not -- arming is per-BIND, so
                     # an exposed bind gates every client. This pins the endpoint the
                     # confusion was actually measured on, which the list had missed.
                     "/api/phonemode"):
            assert status_of(raw_get("127.0.0.1", srv.port, path)) == 403, path
        for verb in ("POST", "DELETE", "OPTIONS", "PUT", "HEAD"):
            raw = raw_request(verb, "127.0.0.1", srv.port, "/api/chat")
            assert status_of(raw) == 403, verb


def test_the_exposed_ide_accepts_the_token_in_the_url_the_user_types(exposed_gate):
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        raw = raw_get(lan_ip(), srv.port, "/?k=%s" % exposed_gate.token)
        assert status_of(raw) == 200
        assert "the IDE" in raw


def test_the_exposed_ide_accepts_the_token_in_a_header(exposed_gate):
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        raw = raw_get("127.0.0.1", srv.port, "/",
                      headers={"X-HyperRelay-Token": exposed_gate.token})
        assert status_of(raw) == 200


def test_a_near_miss_token_is_refused(exposed_gate):
    token = exposed_gate.token
    candidates = [token[:-1], token + "x", token[1:], "", "null", "undefined"]
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        for bad in candidates:
            assert bad != token
            assert status_of(raw_get("127.0.0.1", srv.port, "/?k=%s" % bad)) == 403, bad


def test_the_browser_carries_a_session_cookie_so_the_page_actually_works(exposed_gate):
    """Without this the phone loads index.html and every asset it then asks for 403s."""
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        first = raw_get(lan_ip(), srv.port, "/?k=%s" % exposed_gate.token)
        assert status_of(first) == 200
        assert "Set-Cookie:" in first
        cookie = exposed_gate.set_cookie_value().split(";")[0]
        follow = raw_get(lan_ip(), srv.port, "/js/app.js", headers={"Cookie": cookie})
        assert status_of(follow) == 200, "the asset request after the page load was refused"


def test_a_denied_request_is_never_handed_a_session_cookie(exposed_gate):
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        raw = raw_get("127.0.0.1", srv.port, "/")
        assert status_of(raw) == 403
        assert "Set-Cookie" not in raw


# --------------------------------- 4. THE ONE THAT MUST NEVER BE WEAKENED


def test_the_token_is_not_in_the_served_bytes(exposed_gate):
    """A secret that ships inside the thing it protects protects nothing. Every
    byte the server emits is searched -- status line, headers, body."""
    token = exposed_gate.token
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        refusal = raw_get(lan_ip(), srv.port, "/")
        assert token not in refusal, "the refusal page leaks the token"

        accepted = raw_get(lan_ip(), srv.port, "/?k=%s" % token)
        assert status_of(accepted) == 200
        assert token not in accepted, "the page served to an authorised caller leaks the token"

        cookie = exposed_gate.set_cookie_value().split(";")[0]
        follow = raw_get(lan_ip(), srv.port, "/index.html", headers={"Cookie": cookie})
        assert token not in follow, "a cookie-authorised response leaks the token"


def test_a_wrong_token_is_not_echoed_back(exposed_gate):
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        raw = raw_get("127.0.0.1", srv.port, "/?k=SOMEBODY-ELSES-GUESS")
        assert status_of(raw) == 403
        assert "SOMEBODY-ELSES-GUESS" not in raw


def test_a_404_that_echoes_the_path_cannot_leak_the_key(exposed_gate):
    """THE LIVE RUN'S CATCH. server.py:1009 writes the unmatched path into the
    404 body, so an authorised request for a missing file handed the key
    straight back in the served bytes. The credential stops at the gate."""
    token = exposed_gate.token
    handler = _gated_handler(exposed_gate)
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        raw = raw_get(lan_ip(), srv.port, "/no-such-file.js?k=%s" % token)
        assert status_of(raw) == 404, "the request should be admitted, then miss"
        assert "File not found" in raw, "the fixture must still echo, or it proves nothing"
        assert token not in raw, "the 404 echoed the key back to the caller"
    assert handler is not None


def test_the_key_is_stripped_before_any_route_sees_it(exposed_gate):
    handler = _gated_handler(exposed_gate)
    handler.seen_paths = []
    with _Serving("0.0.0.0", handler) as srv:
        raw_get(lan_ip(), srv.port, "/?k=%s" % exposed_gate.token)
    assert handler.seen_paths == ["/"], (
        "the route saw %r; it must see the path the user asked for and no "
        "credential" % (handler.seen_paths,)
    )


def test_a_route_that_compares_the_path_literally_still_matches(exposed_gate):
    """server.py:988 is `if self.path == '/'`. With the key still on the path
    that comparison misses and the phone gets a 404 instead of the IDE."""
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        raw = raw_get(lan_ip(), srv.port, "/?k=%s" % exposed_gate.token)
        assert status_of(raw) == 200, "the URL the LA types on their phone did not load the IDE"
        assert "the IDE" in raw


def test_the_key_never_reaches_the_request_line_the_server_logs(exposed_gate):
    handler = _gated_handler(exposed_gate)
    handler.seen_request_lines = []
    with _Serving("0.0.0.0", handler) as srv:
        raw_get(lan_ip(), srv.port, "/?k=%s" % exposed_gate.token)
    assert handler.seen_request_lines, "no request was recorded"
    joined = " ".join(handler.seen_request_lines)
    assert exposed_gate.token not in joined, (
        "the access log would print the key: %r" % joined
    )


def test_other_query_parameters_survive_the_strip_byte_for_byte(exposed_gate):
    handler = _gated_handler(exposed_gate)
    handler.seen_paths = []
    with _Serving("0.0.0.0", handler) as srv:
        raw_get(lan_ip(), srv.port,
                "/api/config?a=1&k=%s&b=2%%20c&kk=keep" % exposed_gate.token)
    assert handler.seen_paths == ["/api/config?a=1&b=2%20c&kk=keep"], handler.seen_paths


def test_a_stale_key_on_a_local_start_is_stripped_too(local_gate):
    """"Behaves identically with and without a token" has to be true of the
    ROUTING as well, or a phone bookmark reused locally 404s."""
    handler = _gated_handler(local_gate)
    handler.seen_paths = []
    with _Serving("127.0.0.1", handler) as srv:
        raw = raw_get("127.0.0.1", srv.port, "/?k=whatever-the-phone-had")
        assert status_of(raw) == 200
        assert "the IDE" in raw
    assert handler.seen_paths == ["/"]


# ------------------------------------------- 5. the local launcher's half


def test_the_local_launcher_behaves_identically_with_and_without_a_token(local_gate):
    """Loopback is the gate there; a second one would rot untested."""
    with _Serving("127.0.0.1", _gated_handler(local_gate)) as srv:
        without = raw_get("127.0.0.1", srv.port, "/")
        with_junk = raw_get("127.0.0.1", srv.port, "/?k=whatever-the-phone-had")
        assert status_of(without) == 200
        assert status_of(with_junk) == 200
        assert "Set-Cookie" not in without
        assert "Set-Cookie" not in with_junk


def test_the_local_launcher_is_still_refused_on_the_lan_with_a_token(local_gate):
    with _Serving("127.0.0.1", _gated_handler(local_gate)) as srv:
        assert refused(lan_ip(), srv.port)


# ------------------------------------- 6. the auto-open URL and the banner


def test_the_auto_open_url_follows_the_bound_host():
    from server.phoneaccess import browser_host

    assert browser_host("127.0.0.1") == "127.0.0.1"
    assert browser_host("") == "127.0.0.1"
    assert browser_host("0.0.0.0") == "127.0.0.1"
    assert browser_host("::") == "127.0.0.1"
    assert browser_host("10.0.0.37") == "10.0.0.37"
    assert browser_host("::1") == "[::1]"


def test_the_auto_open_url_carries_the_token_when_the_gate_is_armed(exposed_gate, local_gate):
    """Otherwise the exposed launcher opens a browser straight onto its own 403."""
    url = exposed_gate.browse_url(8080)
    assert url.startswith("http://127.0.0.1:8080/")
    assert exposed_gate.token in url
    assert local_gate.browse_url(8080) == "http://127.0.0.1:8080/"


def test_server_py_opens_the_browser_at_the_bound_host_not_a_literal():
    """Named enforcer: no hard-coded localhost survives at the auto-open site."""
    calls = [
        n for n in ast.walk(_server_py_ast())
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "open"
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id == "webbrowser"
    ]
    assert len(calls) == 1, "expected one webbrowser.open() call, found %d" % len(calls)
    dumped = ast.dump(calls[0].args[0])
    assert "localhost" not in dumped, "the auto-open URL still hard-codes localhost"
    assert "BROWSE_URL" in dumped or "browse_url" in dumped, (
        "the auto-open URL does not follow the bound host"
    )


# ------------------ 5b. copytrap: the LAST address on screen ----------------
#
# THE DEFECT, measured in the LA's own hands on 2026-09-15. They typed
# ``127.0.0.1:8080/?k=...`` into their phone and got ERR_CONNECTION_REFUSED. The
# door was never at fault: the server was on 0.0.0.0, ``lan_ip()`` resolved, and
# the banner's phone URL was correct. They copied the address they could SEE --
# and server.py's auto-open line, which fires 1.5s AFTER the banner has
# finished, carried the LOOPBACK url. The last address-shaped thing in the
# window was the one address that cannot work from a phone.
#
# Without a tripwire this comes back the next time somebody adds a print at the
# bottom of startup, so the rule is asserted as a PROPERTY of the whole screen
# rather than as the wording of any one line: the last address the exposed
# launcher prints is the phone one.

#: The shape of an address as a person scanning a console sees it.
_URL_ON_SCREEN = re.compile(r"https?://\S+")

#: What the auto-open line said before this slice -- the literal that WAS in
#: server.py. Kept here, in the test, as the negative control's raw material:
#: the mutant proof below rebuilds the old screen out of it and requires the
#: tripwire's own predicate to call that screen broken.
_SHIPPED_BROWSER_LINE = "[Browser] Opening %s"


def _addresses_on_screen(lines):
    """Every address-shaped token in ``lines``, in the order a reader meets them."""
    found = []
    for line in lines:
        found.extend(_URL_ON_SCREEN.findall(line))
    return found


def _is_loopback_url(url):
    """True when ``url`` names this machine to itself -- decided by PRODUCTION's
    own classifier, not by a second opinion written here."""
    from server.phoneaccess import is_loopback_host

    return is_loopback_host(urllib.parse.urlsplit(url).hostname or "")


def _startup_screen(gate, port=8080):
    """The lines the launcher window ends up holding, in the order they land.

    server.py prints the banner synchronously in ``main()`` and only then
    calls ``open_browser`` (fastboot: its lines printed in line, the browser
    started on a thread, no delay), so the auto-open lines arrive AFTER the
    banner. That ordering is not taken on trust here --
    ``test_the_auto_open_lines_really_do_land_after_the_banner`` reads it out of
    server.py's own AST.
    """
    return list(gate.banner_lines(port)) + list(gate.browser_open_lines(port))


def test_the_auto_open_lines_really_do_land_after_the_banner():
    """The ordering the tripwire below composes, read at source.

    If the auto-open were printed BEFORE the banner, the tripwire would be
    composing a screen nobody sees. Until fastboot (2026-09-22) the order came
    from a 1.5 s Timer; it now comes from SOURCE ORDER in ``main()``: the
    banner loop runs to the end, and only after it is ``open_browser`` called,
    on the same thread. No Timer is left to race it.
    """
    tree = _server_py_ast()
    main = [n for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name == "main"][0]
    banner_calls = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "banner_lines"
    ]
    assert len(banner_calls) == 1, (
        "expected one banner_lines() call in server.py, found %d" % len(banner_calls)
    )
    banner_loops = [
        n for n in ast.walk(main)
        if isinstance(n, ast.For) and banner_calls[0] in list(ast.walk(n.iter))
    ]
    assert len(banner_loops) == 1, "main() no longer prints the banner in one loop"
    openers = [
        n for n in ast.walk(main)
        if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "open_browser"
    ]
    assert len(openers) == 1, (
        "expected main() to call open_browser() exactly once, found %d"
        % len(openers)
    )
    assert openers[0].lineno > banner_loops[0].end_lineno, (
        "open_browser is started before the banner has been printed, so the "
        "screen this tripwire composes is not the one the LA sees"
    )
    timers = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and (getattr(n.func, "id", None) == "Timer"
             or getattr(n.func, "attr", None) == "Timer")
    ]
    assert not timers, "a Timer is back at startup and can race the banner"


def test_the_last_address_the_exposed_launcher_prints_is_the_phone_one(
    exposed_gate, monkeypatch
):
    """THE TRIPWIRE (ADR-126 polarity 1). A person copies the most recent
    address they can see, so the most recent address has to be the one that
    works."""
    _fixed_lan_ip(monkeypatch)
    screen = _startup_screen(exposed_gate)
    addresses = _addresses_on_screen(screen)
    assert addresses, "the exposed launcher printed no address at all"
    last = addresses[-1]
    assert not _is_loopback_url(last), (
        "the LAST address the exposed launcher prints is a loopback one, which "
        "is exactly the address that cannot work from a phone:\n  %s\nthe whole "
        "screen was:\n%s" % (last, "\n".join(screen))
    )
    assert last == exposed_gate.phone_url(8080), (
        "the last address on screen is not the phone URL the banner and the "
        "repeating reminder print:\n  last: %s\n  phone: %s"
        % (last, exposed_gate.phone_url(8080))
    )


def test_the_tripwire_fails_on_the_screen_that_actually_shipped(
    exposed_gate, monkeypatch
):
    """THE MUTANT PROOF (ADR-126 polarity 2), and it is the half that matters.

    A tripwire that cannot reproduce the defect it was written for is a green
    badge. This rebuilds the screen as it was on 2026-09-15 -- banner, then the
    bare auto-open line -- and requires the predicate above to call it broken.
    """
    _fixed_lan_ip(monkeypatch)
    shipped = list(exposed_gate.banner_lines(8080)) + [
        _SHIPPED_BROWSER_LINE % exposed_gate.browse_url(8080)
    ]
    addresses = _addresses_on_screen(shipped)
    assert addresses, "the negative control printed no address, so it proves nothing"
    assert _is_loopback_url(addresses[-1]), (
        "the negative control no longer reproduces the defect it exists to "
        "reproduce -- the tripwire above is now passing for free. Last address "
        "in the rebuilt shipped screen: %s" % addresses[-1]
    )


def test_the_auto_open_line_says_whose_browser_that_address_is_for(
    exposed_gate, monkeypatch
):
    """Ordering alone is not enough: the loopback address is still ON the screen,
    and a reader who scrolls up must not find it sitting there unexplained."""
    _fixed_lan_ip(monkeypatch)
    from server.phoneaccess import BROWSER_OPEN_PREFIX, BROWSER_URL_IS_THIS_PC

    lines = exposed_gate.browser_open_lines(8080)
    opening = [i for i, line in enumerate(lines) if line.startswith(BROWSER_OPEN_PREFIX)]
    assert len(opening) == 1, "expected one auto-open line, found %d" % len(opening)
    assert exposed_gate.browse_url(8080) in lines[opening[0]]
    # The correction is the NEXT thing under it, not somewhere further down.
    correction = " ".join(lines[opening[0] + 1:opening[0] + 3]).split()
    assert correction[:4] == BROWSER_URL_IS_THIS_PC.split()[:4], (
        "the line under the auto-open address is not the correction: %r" % correction[:6]
    )
    joined = " ".join(BROWSER_URL_IS_THIS_PC.split())
    assert "this PC" in joined and "phone" in joined
    assert not forbidden_words_in(BROWSER_URL_IS_THIS_PC), (
        "the correction uses a word this reader has never heard: %s"
        % forbidden_words_in(BROWSER_URL_IS_THIS_PC)
    )
    assert BROWSER_URL_IS_THIS_PC.isascii() and BROWSER_OPEN_PREFIX.isascii()


def test_the_local_launchers_auto_open_line_never_grows_a_phone_url(local_gate):
    """The not-exposed path prints no phone address and must not start. An
    address there would be a promise the loopback bind refuses to keep."""
    lines = local_gate.browser_open_lines(8080)
    assert lines == ["[Browser] Opening " + local_gate.browse_url(8080)], (
        "the local launcher's auto-open grew extra lines: %r" % (lines,)
    )
    text = "\n".join(lines)
    assert "?k=" not in text
    addresses = _addresses_on_screen(lines)
    assert len(addresses) == 1 and _is_loopback_url(addresses[0]), (
        "the local launcher printed a non-loopback address: %r" % (addresses,)
    )


def test_the_phone_url_is_one_string_across_banner_reminder_and_auto_open(
    exposed_gate, monkeypatch
):
    """Three places print it. A second literal anywhere is a drift waiting to
    happen, and the one that drifts is the one the LA types."""
    _fixed_lan_ip(monkeypatch)
    expected = exposed_gate.phone_url(8080)
    for where, lines in (
        ("banner", exposed_gate.banner_lines(8080)),
        ("reminder", exposed_gate.reminder_lines(8080)),
        ("auto-open", exposed_gate.browser_open_lines(8080)),
    ):
        assert expected in _addresses_on_screen(lines), (
            "%s does not print the phone URL %s" % (where, expected)
        )


def test_every_auto_open_line_except_the_address_fits_the_banners_own_frame(
    exposed_gate, monkeypatch
):
    """The auto-open line itself was always wider than the 68-column frame --
    it is a diagnostic, not banner text. Everything this slice ADDED is banner
    text and has to fit, including the no-wifi placeholder, which is the widest
    address this code can emit."""
    from server.phoneaccess import BROWSER_OPEN_PREFIX

    for address in ("192.168.1.100", None):
        _fixed_lan_ip(monkeypatch, address)
        offenders = [
            (len(line), line)
            for line in exposed_gate.browser_open_lines(8080)
            if not line.startswith(BROWSER_OPEN_PREFIX) and len(line) > BANNER_RULE_WIDTH
        ]
        assert not offenders, (
            "auto-open line(s) wider than the %d-column frame with lan_ip()=%r:\n%s"
            % (BANNER_RULE_WIDTH, address,
               "\n".join("  [%d chars] %s" % (w, l) for w, l in offenders))
        )


def test_server_py_prints_the_gates_own_lines_when_it_opens_the_browser():
    """Named enforcer: the speech lives in phoneaccess, so server.py cannot grow
    a second opinion about which address a phone should be given."""
    functions = [
        n for n in ast.walk(_server_py_ast())
        if isinstance(n, ast.FunctionDef) and n.name == "open_browser"
    ]
    assert len(functions) == 1, "expected one open_browser(), found %d" % len(functions)
    dumped = ast.dump(functions[0])
    assert "browser_open_lines" in dumped, (
        "open_browser no longer prints the gate's own lines, so the auto-open "
        "address is unlabelled again"
    )
    assert "Browser] Opening" not in dumped, (
        "server.py holds its own copy of the auto-open line again -- it must "
        "come from phoneaccess, beside the URL it describes"
    )


def test_the_banner_names_the_consequence_in_plain_words(exposed_gate):
    """Re-pinned for display wrapping, and STRICTER for it.

    The banner now breaks its ruled sentences across lines to fit its own
    68-column frame, so this reads the banner the way the LA does -- as words,
    not as lines. Where it used to assert a lower-cased FRAGMENT of the
    consequence, it now asserts the WHOLE of both ruled strings, imported, so a
    single edited word fails it.
    """
    from server.phoneaccess import CONSEQUENCE, REACH

    text = "\n".join(exposed_gate.banner_lines(8080))
    flat = " ".join(text.split())
    assert CONSEQUENCE in flat, "the banner no longer says the ruled consequence"
    assert REACH in flat, "the banner no longer says the ruled reach"
    lowered = flat.lower()
    assert "your wifi" in lowered
    assert "tailscale" in lowered
    assert "your own phone from anywhere" in lowered
    assert "never the open internet" in lowered
    assert "mobile data" not in lowered, (
        "the banner still promises something about mobile data, which is false "
        "the moment Tailscale is running on this PC"
    )
    assert exposed_gate.token in text, "the LA cannot reach the IDE without being shown the key"
    assert text.isascii(), "the banner must render in a cp1252 console"


#: The FALSE CLAIM this file forbids: that the exposure does NOT reach mobile
#: data. It is a denial, and it is the denial that is banned -- never the bare
#: phrase "mobile data", which the panel now uses to say something TRUE.
#:
#: Read as: a negation, then up to 40 characters inside the same clause, then
#: "mobile data" -- or the same two the other way round. Clause-bounded on
#: purpose (``[^.;:!?]``), so a denial in one sentence and the phrase in the
#: next is not read as one claim.
MOBILE_DATA_DENIAL = re.compile(
    r"\b(?:not|never|no|nor|without|isn't|doesn't|won't|cannot|can't)\b"
    r"[^.;:!?]{0,40}?\bmobile\s+data\b"
    r"|"
    r"\bmobile\s+data\b[^.;:!?]{0,40}?"
    r"\b(?:is|are|will|would|does|do|can|could)?\s*(?:not|never)\b",
    re.IGNORECASE,
)


def test_no_shipping_string_still_says_mobile_data():
    """>>> THIS TEST FORBIDS THE FALSE CLAIM THAT THE EXPOSURE DOES NOT REACH
    MOBILE DATA. IT MUST NEVER BE WIDENED BACK TO THE PHRASE "mobile data",
    BECAUSE THE PANEL'S VERSION OF THAT PHRASE IS THE TRUE CLAIM. <<<

    The banner used to promise "Same wifi only -- not the internet, and not
    mobile data." Tailscale makes that promise false, and a warning that has
    quietly become untrue is worse than no warning, because the reader has
    learned to trust it. So the DENIAL is what was banned.

    It was implemented as a ban on the two words, which worked only for as long
    as nothing true was said with them. The panel then said "Works on mobile
    data, on any device signed in to the same Tailscale account as this PC" --
    true, the whole point of the "from anywhere" half, and a failure under a
    phrase ban the moment anyone added server/phonemode.py to the list below.

    >>> THAT SENTENCE IS GONE AS OF 2026-09-16 and this docstring says so
    rather than describing a string that is no longer shipped. The one-code
    panel replaced it with the ruled "Works at home and away. Bookmark it
    once.", which does not use the words at all. The DISTINCTION still stands
    and the ban must still not be widened back to the phrase: the next true
    sentence about mobile data would be banned by a phrase rule and is not
    banned by this one. <<<

    Banning the claim instead of the phrase is what makes widening this sweep
    safe BY CONSTRUCTION rather than by somebody remembering the distinction:
    the last assertion here runs the needle over every ruled string the phone
    mode slice renders and requires it to stay quiet.

    Absence, named (ADR-072): this inspects the gate module and BOTH launchers
    -- the three files that print the reach sentence to the LA. The scope is
    deliberately those three and is not widened here.
    """
    # Both polarities of the needle itself, before it is trusted about
    # anything (controls need both). A needle that has quietly stopped
    # matching is a sweep that reports clean because it is blind.
    for denial in (
        "Same wifi only -- not the internet, and not mobile data.",
        "This does not reach mobile data.",
        "Never mobile data.",
        "Your wifi only, no mobile data.",
        "Mobile data is not included.",
    ):
        assert MOBILE_DATA_DENIAL.search(denial), (
            "the needle no longer catches the claim it exists for: %r" % denial
        )
    for true_claim in (
        "Works on mobile data, on any device signed in to the same Tailscale "
        "account as this PC. Only your own devices can reach it.",
        "Works on mobile data.",
    ):
        assert not MOBILE_DATA_DENIAL.search(true_claim), (
            "the needle fires on a TRUE claim, so it is a phrase ban again: %r"
            % true_claim
        )

    inspected = (
        REPO_ROOT / "server" / "phoneaccess.py",
        EXPOSED_LAUNCHER,
        LOCAL_LAUNCHER,
    )
    offenders = []
    for path in inspected:
        assert path.exists(), "cannot inspect %s -- it is not on disk" % path
        text = path.read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), 1):
            hit = MOBILE_DATA_DENIAL.search(line)
            if hit:
                offenders.append("%s:%d: %s" % (path.name, number, line.strip()))
        # A claim wrapped across a line break is the same claim. The per-line
        # pass above is for the line number; this one is for the sentence.
        flat = " ".join(text.split())
        hit = MOBILE_DATA_DENIAL.search(flat)
        if hit and not any(o.startswith(path.name + ":") for o in offenders):
            offenders.append("%s (across a line break): %s" % (path.name, hit.group(0)))
    assert not offenders, (
        "%d shipping string(s) across %d inspected file(s) still deny that this "
        "reaches mobile data:\n%s" % (len(offenders), len(inspected), "\n".join(offenders))
    )

    # >>> AND THE BY-CONSTRUCTION HALF. <<< Adding server/phonemode.py to
    # ``inspected`` above must be safe for the next person to do without
    # reading this docstring first, so the needle is run over every ruled
    # string that slice renders and must stay quiet about all of them.
    from server import phonemode

    ruled = dict(phonemode.UI_TEXT)
    for name in ("LOCKED_NOTE", "ADDRESS_TAKEN", "COULD_NOT_START",
                 "NOT_FROM_THIS_PAGE", "NOTHING_TO_SHOW"):
        ruled[name] = getattr(phonemode, name)
    # >>> THE SENSITIVITY CONTROL, RUN OVER THE REAL DICT AND THE REAL NEEDLE. <<<
    #
    # This used to require that some LIVE ruled string said "mobile data", on
    # the ground that a sweep nothing exercises passes for free. That string was
    # the panel's "Works on mobile data, on any device signed in to the same
    # Tailscale account as this PC", and the one-code layout (2026-09-16)
    # replaced it with the ruled "Works at home and away. Bookmark it once." --
    # so the live example went by a RULING, not by neglect, and the check would
    # have started passing for exactly the reason it was written to catch.
    #
    # What replaced it is stronger than what it replaced: a denial is injected
    # into the SAME dict this sweep reads, and the sweep has to find it and
    # nothing else. That measures the pipeline instead of hoping some shipped
    # sentence happens to exercise it.
    canary_key = "A_DENIAL_THAT_IS_NOT_SHIPPED"
    canary = dict(ruled)
    canary[canary_key] = "Same wifi only -- not the internet, and not mobile data."
    caught = sorted(k for k, v in canary.items() if MOBILE_DATA_DENIAL.search(v))
    assert caught == [canary_key], (
        "the needle over the REAL ruled dict found %r; it must find the "
        "injected denial and only the injected denial, or this sweep is either "
        "blind or firing on a true sentence" % (caught,)
    )

    denies_it = [k for k, v in ruled.items() if MOBILE_DATA_DENIAL.search(v)]
    assert not denies_it, (
        "%d of the %d ruled phone-mode strings DENY mobile data, so widening "
        "this sweep to server/phonemode.py would not be safe: %r"
        % (len(denies_it), len(ruled), denies_it)
    )


def test_the_away_from_home_page_exists_and_is_linked():
    """The runbook the LA follows from a phone, and the two places they would
    look for it. A page nothing links to is a page nobody finds.
    """
    assert AWAY_FROM_HOME_PAGE.exists(), (
        "the away-from-home runbook is missing: %s" % AWAY_FROM_HOME_PAGE
    )
    page = AWAY_FROM_HOME_PAGE.read_text(encoding="utf-8", errors="replace")
    assert page.isascii(), "the runbook must read in a cp1252 console and editor"
    assert "Tailscale" in page, "the runbook never names the thing it is about"
    assert "Checked: 20" in page, (
        "the free-plan limits are quoted with no checked-on date, so nobody can "
        "tell when they last matched tailscale.com"
    )
    assert "phoneaccess (dashboard half)" in page, (
        "the runbook must name the slice that opens the loop dashboard, rather "
        "than implying the dashboard is reachable this way today"
    )
    for label, path in (("the startup-scripts guide", STARTUP_SCRIPTS_GUIDE),
                        ("the root README", ROOT_README)):
        assert path.exists(), "%s is missing: %s" % (label, path)
        text = path.read_text(encoding="utf-8", errors="replace")
        assert "away-from-home.md" in text, (
            "%s does not link the away-from-home runbook" % label
        )


#: The words that must not reach a person, and why they are one list.
#:
#: Two rules, and they were ruled at different times for different reasons:
#:
#: * **do not claim to be what this is not** -- secure, password, login,
#:   authentication, encrypted, protected. It is a house secret carried in a
#:   URL; it lands in browser history; it is not a login (phoneaccess, 2026-09-12).
#: * **do not use a word the reader has never heard** -- token, bind, host,
#:   port, tailnet, MagicDNS. The person this is built for has never met any of
#:   them, and a step that needs a sentence of explanation from an engineer has
#:   failed however correct the code under it is (phonemode, 2026-09-15).
#:
#: One list because one sweep: a second, parallel copy is how half the surfaces
#: quietly stop being checked. Word boundaries with an allowance for endings, so
#: "important" and "localhost" are not false hits while "ports" and "hosted"
#: still are. "port" INSIDE a url is the one carve-out the rule names, and the
#: sweep below strips urls before looking.
FORBIDDEN_IN_PLAIN_SPEECH = re.compile(
    r"\b("
    r"secure[d]?|security|password[s]?|log[- ]?in[s]?|logged[- ]in"
    r"|authenticat\w*|encrypt\w*|protected"
    r"|token[s]?|bind[s]?|binding[s]?|host[s]?|hosted|hosting"
    r"|port[s]?|tailnet[s]?|magicdns"
    r")\b",
    re.IGNORECASE,
)

#: A url is allowed to contain anything; the rule carves it out by name
#: ("port (except inside a URL itself)"). Stripped before the sweep looks.
_URL_IN_PROSE = re.compile(r"https?://\S+")


def forbidden_words_in(text):
    """Every forbidden word in ``text``, urls carved out. [] when it is clean."""
    return FORBIDDEN_IN_PLAIN_SPEECH.findall(_URL_IN_PROSE.sub(" ", text or ""))


def test_the_banner_never_calls_this_authentication(exposed_gate):
    """It is a house secret carried in a URL. It lands in browser history. It is
    not a login, and no string EITHER slice ships may say otherwise.

    Extended 2026-09-15 for phonemode (the dispatch: extend this test to every
    string that slice renders, do not write a second parallel one). The banner
    keeps its own assertions unchanged, and the sweep below now covers every
    ruled string the switch, the chip, the panel and the off page render --
    named, so what was inspected is re-runnable and countable.
    """
    lowered = "\n".join(exposed_gate.banner_lines(8080)).lower()
    for word in ("secure", "password", "authentication", "authenticated", "encrypted", "protected"):
        assert word not in lowered, "the banner claims %r, which this is not" % word

    from server import phonemode

    inspected = {}
    for key, value in phonemode.UI_TEXT.items():
        inspected["UI_TEXT[%r]" % key] = value
    for name in ("LOCKED_NOTE", "ADDRESS_TAKEN", "COULD_NOT_START",
                 "NOT_FROM_THIS_PAGE", "NOTHING_TO_SHOW"):
        inspected[name] = getattr(phonemode, name)

    assert len(inspected) >= 30, (
        "the sweep found only %d ruled strings in server/phonemode.py, which is "
        "fewer than the panel alone renders -- it is no longer reading them all"
        % len(inspected)
    )

    offenders = []
    for where, value in sorted(inspected.items()):
        for hit in forbidden_words_in(value):
            offenders.append("%s says %r in: %s" % (where, hit, value))
    assert not offenders, (
        "%d of %d ruled strings use a word this reader has never heard:\n%s"
        % (len(offenders), len(inspected), "\n".join(offenders))
    )

    for where, value in sorted(inspected.items()):
        assert value.isascii(), "%s is not ASCII: %r" % (where, value)


def test_the_local_start_says_it_is_local_and_shows_no_key(local_gate):
    text = "\n".join(local_gate.banner_lines(8080))
    assert text.isascii()
    assert "this machine only" in text.lower()
    assert "?k=" not in text


def test_the_exposed_reminder_keeps_repeating_in_the_window_that_stays_open(exposed_gate):
    """The failure that started all of this was an exposed launcher left running
    for weeks, its warning long gone out of the scrollback."""
    seen = []
    stop = exposed_gate.start_reminder(interval_sec=0.05, printer=seen.append)
    try:
        deadline = time.time() + 5
        while len(seen) < 2 and time.time() < deadline:
            time.sleep(0.02)
    finally:
        stop()
    assert len(seen) >= 2, "the exposed banner never repeated"
    assert "wifi" in " ".join(seen).lower()
    assert exposed_gate.token in " ".join(seen)


def test_a_local_start_never_arms_a_reminder(local_gate):
    seen = []
    stop = local_gate.start_reminder(interval_sec=0.05, printer=seen.append)
    try:
        time.sleep(0.3)
    finally:
        stop()
    assert seen == []


# ------------------------------- 6b. the box the warning has to fit inside


#: The banner rules itself with ``"=" * 68``. Every line it prints has to fit
#: inside that frame, or the frame is decoration rather than a measurement.
BANNER_RULE_WIDTH = 68

#: Ruled by the LA (ADR-111) and pinned here as a LITERAL, independent of the
#: module: a test that imports the string it is checking cannot catch a rewrite.
PHONE_LABEL_RULED = (
    "On your phone, open (on wifi as printed; from anywhere, swap the address "
    "for this PC's Tailscale name):"
)


def _shipped_lines(gate, port=8080):
    """Everything the launcher window prints, banner and repeating reminder."""
    return (
        list(gate.banner_lines(port))
        + list(gate.reminder_lines(port))
        + list(gate.reminder_lines())
    )


def _too_wide(lines):
    return [(i, len(line), line) for i, line in enumerate(lines)
            if len(line) > BANNER_RULE_WIDTH]


def _fixed_lan_ip(monkeypatch, address="192.168.1.100"):
    """Pin the printed address so a width assertion measures the CODE rather
    than whatever interface this machine happens to be on today."""
    import server.phoneaccess as phoneaccess

    monkeypatch.setattr(phoneaccess, "lan_ip", lambda: address)


def test_every_printed_line_fits_inside_the_banners_own_rule(
    exposed_gate, local_gate, monkeypatch
):
    """Polarity 1 of ADR-072 for the wrapper.

    The banner draws its own frame at ``"=" * 68`` and the LA reads it in an
    80-column cp1252 console. A line wider than the frame breaks across it, and
    the sentence that breaks is the warning. Measured over BOTH gates, the
    reminder with a port and without, and a pinned address so the number is a
    property of the code rather than of this machine's interface.
    """
    _fixed_lan_ip(monkeypatch)
    offenders = _too_wide(_shipped_lines(exposed_gate)) + _too_wide(
        _shipped_lines(local_gate)
    )
    # And the other branch: no wifi address at all, where ``phone_url`` prints a
    # placeholder that is LONGER than the real URL. It is the widest thing this
    # code can emit, so leaving it out would be measuring the easy case.
    _fixed_lan_ip(monkeypatch, None)
    offenders += _too_wide(_shipped_lines(exposed_gate))
    assert not offenders, (
        "%d line(s) do not fit the banner's own %d-column rule:\n%s"
        % (
            len(offenders),
            BANNER_RULE_WIDTH,
            "\n".join("  [%d chars] %s" % (w, line) for _, w, line in offenders),
        )
    )


def test_the_widest_printed_line_is_measured_not_assumed(exposed_gate, monkeypatch):
    """The ceiling above has to be one the text actually approaches.

    The ``=`` rules are literally ``"=" * BANNER_WIDTH``, so measuring THEM
    proves nothing -- they cannot disagree with the frame. This measures the
    widest line of TEXT, which is what drifts: it has to reach within a word of
    the frame, or the 68 in the test above is a ceiling nothing ever touches and
    the whole assertion is passing for free.
    """
    _fixed_lan_ip(monkeypatch)
    lines = [line for line in _shipped_lines(exposed_gate) if set(line.strip()) != {"="}]
    widest = max(len(line) for line in lines)
    assert BANNER_RULE_WIDTH - 10 <= widest <= BANNER_RULE_WIDTH, (
        "the widest line of TEXT is %d against a %d-column frame -- either it "
        "overflows, or nothing comes near the ceiling the width test asserts"
        % (widest, BANNER_RULE_WIDTH)
    )
    rules = [line for line in _shipped_lines(exposed_gate) if set(line.strip()) == {"="}]
    assert rules and all(len(line) == BANNER_RULE_WIDTH for line in rules), (
        "the drawn frame is not %d columns wide" % BANNER_RULE_WIDTH
    )


def test_the_wrapper_actually_breaks_a_long_line(exposed_gate):
    """Polarity 2 of ADR-072, and it is the one that matters.

    A wrapper that is never handed anything long passes the width assertion
    trivially -- and so does a wrapper somebody disabled. Feed the SAME
    function a string that cannot fit and require more than one line back.
    """
    from server.phoneaccess import BANNER_WIDTH, wrap_to_width

    long_text = " ".join(["word"] * 60)
    assert len(long_text) > BANNER_WIDTH
    wrapped = wrap_to_width(long_text)
    assert len(wrapped) > 1, (
        "the wrapper returned %d line(s) for a %d-character string -- it is not "
        "wrapping at all" % (len(wrapped), len(long_text))
    )
    assert all(len(line) <= BANNER_WIDTH for line in wrapped)

    indented = wrap_to_width(long_text, indent="      ")
    assert len(indented) > 1
    assert all(len(line) <= BANNER_WIDTH for line in indented), (
        "the indent is not subtracted from the width, so an indented wrap "
        "overflows the frame"
    )
    assert all(line.startswith("      ") for line in indented)


def test_wrapping_never_eats_duplicates_or_reorders_a_single_word():
    """The assertion that makes a wrapper safe to put in front of a RULED string.

    Where the words break is display. WHICH words there are is the ruling. Join
    the wrapped lines back with single spaces and it must be the original, byte
    for byte -- so no wrap can ever drop, double or re-order a word.
    """
    from server.phoneaccess import CONSEQUENCE, REACH, wrap_to_width

    for name, text in (
        ("REACH", REACH),
        ("CONSEQUENCE", CONSEQUENCE),
        ("the phone label", PHONE_LABEL_RULED),
    ):
        for indent in ("", "  ", "      "):
            rejoined = " ".join(
                line[len(indent):] for line in wrap_to_width(text, indent=indent)
            )
            assert rejoined == text, (
                "wrapping %s at indent %r changed the words:\n  before: %r\n"
                "  after:  %r" % (name, indent, text, rejoined)
            )


def test_the_ruled_reach_sentence_survives_the_banner_whole(exposed_gate, monkeypatch):
    """REACH is ruled. The banner may break it across lines; it may not edit it."""
    from server.phoneaccess import CONSEQUENCE, REACH

    _fixed_lan_ip(monkeypatch)
    flat = " ".join("\n".join(exposed_gate.banner_lines(8080)).split())
    assert REACH in flat, "the banner no longer carries the ruled reach sentence"
    assert CONSEQUENCE in flat, "the banner no longer carries the ruled consequence"

    # The reminder repeats its tag on every prose line so a continuation is
    # never orphaned in interleaved output; drop the tag to read the sentence.
    tag = "[EXPOSED] "
    reminder = " ".join(
        line[len(tag):]
        for line in exposed_gate.reminder_lines(8080)
        if line.startswith(tag) and not line.startswith(tag + "Phone")
    )
    assert REACH in reminder, "the repeating reminder lost the ruled reach sentence"
    assert CONSEQUENCE in reminder, "the repeating reminder lost the ruled consequence"
    assert all(
        line.startswith(tag) or line.strip().startswith("http://")
        for line in exposed_gate.reminder_lines(8080)
    ), "a reminder line carries no [EXPOSED] tag and is not the URL"


def test_the_label_above_the_url_no_longer_promises_the_same_wifi(
    exposed_gate, monkeypatch
):
    """Same defect class as the reach sentence: a true sentence Tailscale made
    false. The printed URL is still the wifi address -- deliberately -- so the
    label has to say what to do with it from anywhere else."""
    _fixed_lan_ip(monkeypatch)
    lines = exposed_gate.banner_lines(8080)
    flat = " ".join("\n".join(lines).split())

    assert PHONE_LABEL_RULED in flat, (
        "the banner does not carry the ruled label above the URL:\n%s"
        % "\n".join(lines)
    )
    assert "on the same wifi, open" not in flat, (
        "the banner still tells the LA the phone has to be on the same wifi"
    )
    assert "Tailscale name" in flat
    assert "\n".join(lines).isascii(), "the banner must render in a cp1252 console"


def test_the_printed_url_is_still_built_from_the_wifi_address(
    exposed_gate, monkeypatch
):
    """Named enforcer for the half of item 3 that does NOT change: the label was
    re-worded precisely because the URL keeps coming from ``lan_ip()``."""
    _fixed_lan_ip(monkeypatch, "192.168.1.100")
    text = "\n".join(exposed_gate.banner_lines(8080))
    assert "http://192.168.1.100:8080/?k=%s" % exposed_gate.token in text


@pytest.mark.parametrize("address", ["192.168.1.100", None])
def test_no_url_line_is_ever_broken_across_two_lines(exposed_gate, monkeypatch, address):
    """Wrapping prose is a kindness; wrapping a URL makes it untypeable. The URL
    the LA has to key into a phone stays on exactly one line -- including the
    placeholder printed when this machine has no wifi address, which is the
    longer of the two and the one that would break first.
    """
    _fixed_lan_ip(monkeypatch, address)
    for lines in (exposed_gate.banner_lines(8080), exposed_gate.reminder_lines(8080)):
        carrying = [line for line in lines if "http://" in line]
        assert len(carrying) == 1, (
            "expected the URL on exactly one line, found %d:\n%s"
            % (len(carrying), "\n".join(lines))
        )
        assert exposed_gate.token in carrying[0], (
            "the URL was split, so the key is not on the same line as the address"
        )


def _away_page_section(heading):
    """The prose of one numbered section of the away-from-home runbook."""
    page = AWAY_FROM_HOME_PAGE.read_text(encoding="utf-8", errors="replace")
    assert heading in page, "the runbook has no section %r" % heading
    after = page.split(heading, 1)[1]
    return after.split("\n---", 1)[0].strip()


def test_the_network_down_fallback_is_one_sentence(exposed_gate):
    """Spec finding F1. The plan said "one sentence, no more" for the network-
    down fallback and the page shipped two; this pins the form so it cannot
    drift back. Since telegramretire (2026-09-22) the sentence says there is
    no fallback, because Telegram is retired."""
    body = _away_page_section("## 8. If the network is down")
    assert "no fallback" in body and "retired" in body, (
        "section 8 no longer says there is no fallback now Telegram is retired")
    sentences = [s for s in body.replace("\n", " ").split(". ") if s.strip()]
    assert len(sentences) == 1, (
        "the network-down fallback is %d sentences, and the plan said one:\n%s"
        % (len(sentences), body)
    )


def test_the_word_tailnet_is_glossed_where_it_is_first_used():
    """Spec finding F2, adjudicated: KEEP the word -- it is what Tailscale's own
    admin console puts on screen, and sending the LA looking for a word the page
    does not use is worse than one piece of jargon. It may not stand unexplained,
    so the first use names it as Tailscale's term for the private network."""
    page = AWAY_FROM_HOME_PAGE.read_text(encoding="utf-8", errors="replace")
    lowered = page.lower()
    assert "tailnet" in lowered, (
        "the page no longer uses the word the Tailscale console shows"
    )
    first = lowered.index("tailnet")
    window = lowered[first:first + 220]
    assert "private network" in window, (
        "the first use of 'tailnet' is not glossed:\n%s" % page[first:first + 220]
    )


# ------------------------------------------------------- 7. the launchers


def test_both_launchers_exist_and_each_names_the_other():
    assert LOCAL_LAUNCHER.exists(), "the local IDE launcher is missing"
    assert EXPOSED_LAUNCHER.exists(), "the exposed IDE launcher is missing"
    local = LOCAL_LAUNCHER.read_text(encoding="utf-8", errors="replace")
    exposed = EXPOSED_LAUNCHER.read_text(encoding="utf-8", errors="replace")
    assert EXPOSED_LAUNCHER.name in local, "the local launcher never points at the phone one"
    assert LOCAL_LAUNCHER.name in exposed, "the exposed launcher never points back at the local one"


def test_the_exposed_launcher_asks_for_the_lan_and_the_local_one_does_not():
    local = LOCAL_LAUNCHER.read_text(encoding="utf-8", errors="replace")
    exposed = EXPOSED_LAUNCHER.read_text(encoding="utf-8", errors="replace")
    assert "--host 0.0.0.0" in exposed
    assert "--host 0.0.0.0" not in local
    assert "--host 127.0.0.1" in local


def test_the_exposed_launcher_keeps_the_warning_in_the_window_title():
    exposed = EXPOSED_LAUNCHER.read_text(encoding="utf-8", errors="replace")
    titles = [ln for ln in exposed.splitlines() if ln.strip().lower().startswith("title ")]
    assert titles, "the exposed launcher sets no window title"
    assert any("wifi" in ln.lower() for ln in titles)


def test_the_launchers_are_ascii_only():
    for path in (LOCAL_LAUNCHER, EXPOSED_LAUNCHER):
        path.read_bytes().decode("ascii", "strict")


# ------- 7b. the key that survives a restart, and where it is allowed to live


def _flat(text):
    """``text`` with every run of whitespace collapsed, so a sentence can be
    matched across the line breaks a batch file or a 68-column frame put in it.
    Where a ruled string BREAKS is display; what it SAYS is the ruling."""
    return " ".join((text or "").split())


def launcher_screen(path):
    """What a ``.bat`` actually PUTS ON THE SCREEN, as one flat string.

    Every display line in a batch file is its own ``echo``, so flattening the
    raw file leaves the word "echo" sitting in the middle of every sentence and
    no ruled string can be matched across two lines. The keyword is display --
    it is the batch-file equivalent of the 68-column wrap -- so it comes off
    before the words are read. ``echo.`` is a blank line and contributes
    nothing.
    """
    said = []
    for line in (path.read_text(encoding="ascii", errors="replace")).splitlines():
        stripped = line.strip()
        low = stripped.lower()
        if low == "echo." or low == "@echo off":
            continue
        if low.startswith("echo "):
            said.append(stripped[5:])
    assert said, "%s prints nothing at all" % path.name
    return _flat("\n".join(said))


def test_the_launcher_and_the_banner_say_the_same_thing_about_the_keys_life():
    """>>> THE TWO COPIES, PINNED, IN BOTH POLARITIES. <<<

    The key's lifetime is stated in two places that cannot share a string: this
    module's banner, printed by python, and
    ``Start_IDE_For_Phone_EXPOSED.bat``, printed by ``cmd`` before python is
    running at all. A batch file can import nothing, so the only thing that can
    stop them drifting is a test, and this is it -- edit one alone and this
    goes red.

    Both polarities, because presence alone would let the OLD claim stand
    beside the new one: the sentence that is now FALSE -- that the key changes
    every time the window is restarted -- must be absent from both, and the
    true one present in both. Compared case-insensitively on purpose: the
    clause opens a sentence in the launcher and closes one in the banner, and
    which letter is capital is display.
    """
    from server.phoneaccess import (
        CONSEQUENCE, KEY_LIFETIME, KEY_RESET_CLAUSE,
        KEY_ROTATES_ON_RESTART_CLAIM, PhoneAccessGate,
    )

    assert KEY_RESET_CLAUSE in KEY_LIFETIME, (
        "the banner's ruled paragraph no longer contains the ruled clause, so "
        "this test is pinning the launcher to nothing"
    )

    banner = _flat("\n".join(PhoneAccessGate("0.0.0.0").banner_lines(8080)))
    launcher = launcher_screen(EXPOSED_LAUNCHER)

    # The extractor's own control: it has to be reading the FILE. A helper that
    # returned "" -- or that lost the echo lines -- would make every absence
    # assertion below pass while measuring nothing.
    assert CONSEQUENCE in launcher, (
        "the launcher screen reader did not find the one sentence that has "
        "always been in that window, so it is not reading the file:\n%s"
        % launcher
    )

    assert KEY_LIFETIME in banner, (
        "the banner no longer carries the ruled paragraph about the key's "
        "life, whole:\n%s" % banner
    )
    for label, text in (("the banner", banner), ("the launcher window", launcher)):
        assert KEY_RESET_CLAUSE.lower() in text.lower(), (
            "%s does not say the ruled thing about how long the key lasts "
            "(%r)" % (label, KEY_RESET_CLAUSE)
        )
        assert KEY_ROTATES_ON_RESTART_CLAIM.lower() not in text.lower(), (
            "%s still claims the key %r, which stopped being true the day it "
            "started surviving restarts" % (label, KEY_ROTATES_ON_RESTART_CLAIM)
        )


def test_the_key_file_lives_outside_the_repo_and_is_ignored_if_it_ever_is_not(monkeypatch):
    """A secret inside the thing it protects protects nothing.

    Two independent walls, and BOTH are asserted because either alone is a
    single point of failure: the default path is not under this repo at all,
    AND ``.gitignore`` covers the file's name wherever it lands, because the
    directory is overridable and an override pointing at a checkout must not be
    able to make the key committable.

    The autouse fixture's override is REMOVED first. With it in place this
    would be measuring a temporary directory -- which is outside the repo by
    construction -- and would pass while the shipping default sat in the middle
    of the tree.
    """
    import subprocess

    from server import phonekey

    monkeypatch.delenv(phonekey.ENV_DIR, raising=False)
    default = phonekey.default_dir().resolve()
    inside = True
    try:
        default.relative_to(REPO_ROOT)
    except ValueError:
        inside = False
    assert not inside, (
        "the key's default home %s is INSIDE the repo, so the IDE is serving "
        "assets out of the directory holding the credential that guards them"
        % default
    )
    assert phonekey.KEY_FILENAME in (REPO_ROOT / ".gitignore").read_text(
        encoding="utf-8", errors="replace"), (
        ".gitignore does not name %r, so a store pointed inside the repo puts "
        "the key one `git add -A` away from being published"
        % phonekey.KEY_FILENAME
    )

    # Ask GIT, not the file: a pattern in .gitignore that does not actually
    # match is the failure this is looking for.
    for candidate in (phonekey.KEY_FILENAME,
                      "server/%s" % phonekey.KEY_FILENAME,
                      ".hyperrelay-state/%s" % phonekey.KEY_FILENAME):
        ignored = subprocess.run(
            ["git", "check-ignore", "-q", candidate],
            cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=60,
        )
        assert ignored.returncode == 0, (
            "git does not ignore %r (rc=%s), so a key written there would show "
            "up in `git status` and could be committed"
            % (candidate, ignored.returncode)
        )

    # The polarity that proves the probe above can say NO. Without it, a
    # check-ignore that had started answering 0 for everything would make the
    # three assertions above decorative.
    not_ignored = subprocess.run(
        ["git", "check-ignore", "-q", "server/phonekey.py"],
        cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=60,
    )
    assert not_ignored.returncode != 0, (
        "git reports a TRACKED source file as ignored, so this probe cannot "
        "tell an ignored path from a committed one"
    )


def test_a_stored_key_that_cannot_be_trusted_is_replaced_rather_than_used(tmp_path):
    """Section "edge cases named up front": missing, empty, or unreadable must
    mint a new key and never start with no key at all.

    Every shape is driven, and each is checked BOTH ways -- the bad file is not
    handed back as a key, AND ``token()`` still answers with a usable one. A
    store that answered None on a corrupt file would take the IDE down at boot;
    a store that handed the corrupt bytes back would put them in a URL and draw
    them into a code.
    """
    from server import phonekey

    store = phonekey.PhoneKeyStore(tmp_path)

    # missing
    assert store.read() is None
    minted = store.token()
    assert phonekey._is_well_shaped(minted)
    assert store.path.is_file(), "the minted key was not stored, so the next start loses it"
    assert store.read() == minted

    for label, content in (
        ("empty", b""),
        ("whitespace", b"   \n"),
        ("too short", b"abc"),
        ("wrong alphabet", b"a key with spaces and ! in it, which is not one"),
        ("not ascii", b"\xff\xfe\x00k\x00e\x00y"),
        ("far too long", b"A" * (phonekey.READ_LIMIT_BYTES + 10)),
    ):
        store.path.write_bytes(content)
        assert store.read() is None, "a %s file was accepted as the key" % label
        replacement = store.token()
        assert phonekey._is_well_shaped(replacement), (
            "a %s file left the IDE with no usable key" % label
        )
        assert replacement.encode("ascii") != content
        assert store.read() == replacement, (
            "the replacement for a %s file was not stored" % label
        )


def test_a_key_that_cannot_be_written_is_still_a_key_and_never_an_exception(tmp_path):
    """The IDE must start. A disk that refuses the file is the pre-2026-09-16
    behaviour -- a key for this process only -- and never a traceback on the
    startup path, and never a process with no key.
    """
    from server import phonekey

    # A FILE where the directory has to go: mkdir and open both fail, and they
    # fail the way a real refusal does rather than by a patched exception.
    blocked = tmp_path / "in-the-way"
    blocked.write_text("not a directory", encoding="ascii")
    store = phonekey.PhoneKeyStore(blocked / "nested")

    first = store.token()
    assert phonekey._is_well_shaped(first), "an unwritable home left the IDE with no key"
    assert not (blocked / "nested" / phonekey.KEY_FILENAME).exists()
    assert store.token() == first, (
        "an unwritable home handed out a DIFFERENT key on the second call, so "
        "the key is not even stable for the life of the process"
    )
    assert store.read() is None, "read() invented a key that is not on disk"


def test_the_stored_key_is_the_same_width_as_a_minted_one():
    """ADR-072-adjacent: ``phonekey`` cannot import ``phoneaccess``'s width
    without a circular import, so the two numbers are pinned here instead of
    left to agree by memory. A narrower stored key would silently weaken every
    door the gate guards."""
    from server import phoneaccess, phonekey

    assert phonekey.KEY_BYTES == phoneaccess.TOKEN_BYTES


def test_a_fresh_process_prints_the_same_key_on_its_banner(tmp_path):
    """The restart proof that needs NO PORT, so it runs whether or not the LA
    has a launcher window open on 8080.

    Its bigger sibling,
    ``test_the_key_the_phone_bookmarked_survives_a_real_restart``, starts the
    real ``server.py`` twice and is the end-to-end done-test -- and it REFUSES
    TO RUN while something holds the production port, by design, because a live
    verify against somebody else's server measures somebody else's server.

    This one covers the same claim over everything except the listener: two
    fresh interpreters, the production gate, and the key read out of the
    BANNER TEXT -- the same line the LA copies off the window -- not out of an
    attribute that happens to agree with it.
    """
    import subprocess

    home = tmp_path / "one-pc"
    script = (
        "import re, sys\n"
        "from server.phoneaccess import PhoneAccessGate\n"
        "from server.phonekey import PhoneKeyStore\n"
        "gate = PhoneAccessGate('0.0.0.0', key_store=PhoneKeyStore(sys.argv[1]))\n"
        "found = re.search(r'\\?k=([A-Za-z0-9_-]+)', ' '.join(gate.banner_lines(8080)))\n"
        "sys.stdout.write(found.group(1) if found else 'NO-KEY-ON-THE-BANNER')\n"
    )

    def start(where):
        done = subprocess.run(
            [sys.executable, "-c", script, str(where)],
            cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=120,
        )
        assert done.returncode == 0, (
            "the child process failed (rc=%s):\n%s\n%s"
            % (done.returncode, done.stdout, done.stderr)
        )
        key = done.stdout.strip()
        assert key != "NO-KEY-ON-THE-BANNER", "the banner carried no key at all"
        return key

    first = start(home)
    second = start(home)
    assert second == first, (
        "two separate processes printed different keys (%r then %r), so the "
        "phone's bookmark dies at every restart" % (first, second)
    )

    # POLARITY 2 -- an empty store on the same machine prints a DIFFERENT key,
    # so this is measuring the stored file and not a constant.
    assert start(tmp_path / "another-pc") != first


def test_resetting_the_key_changes_it_and_stores_the_new_one(tmp_path):
    """The store half of "Reset key". The gate half -- the OLD key REFUSED over
    a real socket -- is ``tests/test_phonemode.py``."""
    from server import phonekey

    store = phonekey.PhoneKeyStore(tmp_path)
    first = store.token()
    second = store.mint()
    assert second != first, "mint() handed back the key it was replacing"
    assert store.read() == second, "the new key was not stored, so a restart undoes the reset"
    assert store.token() == second


# ----------- 8. the BROWSER's copy of the key does not leave the house

#: What the gated IDE answers with on every response.
REFERRER_POLICY_HEADER = "Referrer-Policy"
REFERRER_POLICY_VALUE = "no-referrer"

#: A header this server writes on NO path. The negative half of the probe's
#: control: ``header_values`` has to be able to say "absent" about the same
#: bytes it says "present" about, or every assertion below is decorative.
NEVER_SENT_HEADER = "Permissions-Policy"


def test_the_header_probe_can_tell_a_header_that_is_there_from_one_that_is_not(exposed_gate):
    """The negative control for this section (ADR-126).

    Read off ONE response: a header this server does write, and one it never
    does. A probe that answered "present" to anything asked of it would pass
    every other test here while measuring nothing.
    """
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        raw = raw_get("127.0.0.1", srv.port, "/?k=%s" % exposed_gate.token)
    assert status_of(raw) == 200
    assert header_values(raw, "Cache-Control") == ["no-store"]
    assert header_values(raw, NEVER_SENT_HEADER) == []


def test_the_key_in_the_address_bar_is_never_sent_onward_in_a_referer(exposed_gate):
    """The half of the key's exposure the server-side strip cannot reach.

    ``strip_token`` takes the key off the REQUEST. It cannot touch the BROWSER's
    copy: the URL the LA typed stays in the address bar and in history, and a
    page served from it would put that whole URL -- key included -- in the
    ``Referer`` of any cross-origin request it makes. Only a header the page is
    served with stops that.
    """
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        raw = raw_get(lan_ip(), srv.port, "/?k=%s" % exposed_gate.token)
    assert status_of(raw) == 200
    assert header_values(raw, REFERRER_POLICY_HEADER) == [REFERRER_POLICY_VALUE]
    assert header_values(raw, NEVER_SENT_HEADER) == []


def test_the_refusal_page_carries_the_referrer_policy_too(exposed_gate):
    """A 403 is served bytes too, and it is reached from the SAME URL.

    A wrong or stale key in the address bar is still a key in a ``Referer``, and
    the refusal page is exactly what a phone with a stale bookmark loads.
    """
    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        raw = raw_get(lan_ip(), srv.port, "/?k=not-the-key")
    assert status_of(raw) == 403
    assert header_values(raw, REFERRER_POLICY_HEADER) == [REFERRER_POLICY_VALUE]


def test_a_local_start_sends_it_too_so_a_stale_bookmark_cannot_leak_the_key(local_gate):
    """The header is UNCONDITIONAL, and this is the case that decides it.

    A phone bookmark carrying ``?k=`` reused against a LOCAL start still has the
    key in the browser's address bar. The gate is disarmed there, so an
    armed-only header would leave that one path -- the path the LA uses every
    day -- as the only way the key gets out.
    """
    with _Serving("127.0.0.1", _gated_handler(local_gate)) as srv:
        without = raw_get("127.0.0.1", srv.port, "/")
        with_stale_key = raw_get("127.0.0.1", srv.port, "/?k=whatever-the-phone-had")
    assert status_of(without) == 200
    assert status_of(with_stale_key) == 200
    assert header_values(without, REFERRER_POLICY_HEADER) == [REFERRER_POLICY_VALUE]
    assert header_values(with_stale_key, REFERRER_POLICY_HEADER) == [REFERRER_POLICY_VALUE]


# ---------- 9. the one path the strip cannot reach, in BOTH directions


def test_a_malformed_request_line_reflects_the_key_but_the_gated_path_never_does(exposed_gate):
    """The scope of the module docstring's rule, measured (CQ review, F2).

    ``PhoneAccessMixin.parse_request`` calls ``super().parse_request()`` FIRST,
    so a request line the BASE parser rejects is answered by CPython before the
    gate or the strip has run, and CPython puts the raw request line into the
    status line and into the body. A key sent that way comes back -- to the
    caller that just sent it. That is a reflection to the holder, not a
    disclosure to anyone else, which is why the module scopes its "never in the
    served bytes" rule to the responses the gate reaches instead of stating an
    absolute it cannot keep.

    DIRECTION 1 is today's truth, asserted so that it cannot change in silence.
    If someone moves the strip in front of the base parser, these assertions go
    RED, and the right response is to read this docstring, confirm the
    reflection is gone on purpose, and INVERT them -- never to delete the test.

    DIRECTION 2 is the property that must never go red: the same key, the same
    server, a well-formed request, and nothing comes back.
    """
    token = exposed_gate.token
    four_words = "GET /?k=%s extra HTTP/1.1" % token   # one word too many
    one_word = token                                   # takes the HTTP/0.9 branch

    with _Serving("0.0.0.0", _gated_handler(exposed_gate)) as srv:
        malformed = raw_request_line("127.0.0.1", srv.port, four_words)
        http09 = raw_request_line("127.0.0.1", srv.port, one_word)
        well_formed = raw_get("127.0.0.1", srv.port, "/?k=%s" % token)

    reflection_is_gone = (
        "the reflection this test documents is GONE. That is an improvement, "
        "not a failure: read the module docstring, confirm it was deliberate, "
        "and invert this assertion rather than deleting the test."
    )

    # DIRECTION 1a -- rejected by the base parser, which echoes the whole line.
    assert status_of(malformed) == 400, (
        "a four-word request line no longer draws the base parser's own 400; "
        "the pre-gate path this test pins has moved"
    )
    assert token in malformed, reflection_is_gone
    assert header_values(malformed, REFERRER_POLICY_HEADER) == [REFERRER_POLICY_VALUE], (
        "this shape still reaches the mixin's end_headers, so it must still "
        "carry the one header that keeps the key out of a Referer"
    )

    # DIRECTION 1b -- the HTTP/0.9 shape: no status line, no header block at
    # all, so not even Referrer-Policy rides along. The module docstring says
    # so; this is where that sentence is measured.
    assert not http09.startswith("HTTP/"), "the HTTP/0.9 branch now writes a status line"
    assert token in http09, reflection_is_gone
    assert REFERRER_POLICY_HEADER not in http09, (
        "a response with no header block cannot carry Referrer-Policy -- if it "
        "now does, this branch has changed and the docstring needs re-reading"
    )

    # DIRECTION 2 -- the path that matters, and the one that must never turn.
    assert status_of(well_formed) == 200
    assert token not in well_formed, "the gated path handed the key back"


# ------ 10. THE LIVE VERIFY: the real server.py, started the way a launcher
#            starts it. THE MACHINE HALF (SUPERVISOR ruling, msg-002318).

# Imported here rather than at the top of the module: this section is the only
# thing in the file that starts a process or matches a pattern, and keeping its
# dependencies beside it keeps the change that added it purely additive.
import re
import subprocess

#: Everything above this line drives a STUB handler through ``_Serving`` and
#: reads the production host out of ``server.py``'s AST. That proves "the host
#: server.py's AST says it binds, served by a stub, refuses the LAN". It does
#: NOT prove "the real server.py, started the way the launcher starts it,
#: refuses the LAN" -- and those two differ exactly where a live defect lives,
#: in argument parsing and startup. This section closes that gap: it PARSES the
#: arguments out of the .bat files, starts ``server.py`` itself as a child with
#: them, probes it over real sockets from the LAN address, and stops it by the
#: PID it started.
#:
#: THREE RULES THIS SECTION KEEPS, WRITTEN DOWN BECAUSE EACH ONE HAS A REASON:
#:
#: 1. The arguments are PARSED, never retyped -- a launcher that drifts turns
#:    these tests RED (ADR-072's named enforcer). The parse matches on CONTENT,
#:    never on a line number (ADR-127).
#: 2. The child is stopped BY ITS PID, always, failure included. Never
#:    ``taskkill /IM``, and never ``restart_server.bat`` -- that file taskkills
#:    every python.exe on this machine, the one running this suite included.
#: 3. A SKIP IS A FAIL. A child that does not come up fails with the child's own
#:    output in the message; an undeterminable LAN address fails too. There is
#:    no ``pytest.skip`` in this section and there must never be one.

#: Two things the harness adds to the child's environment, named so nobody has
#: to guess what differs from a double-click:
#:
#: * ``PYTHONPATH`` gains a temp dir holding a ``sitecustomize.py`` that makes
#:   ``webbrowser.open`` a no-op. server.py opens a browser the moment it
#:   listens; a suite that popped browser windows would be trash. Nothing on
#:   the bind path is touched.
#: * ``PYTHONUNBUFFERED``, so a child that dies mid-startup leaves its reason in
#:   the log instead of in a lost block buffer.
_NO_BROWSER_SITECUSTOMIZE = (
    "import webbrowser\n"
    "webbrowser.open = lambda *a, **k: True\n"
    "webbrowser.open_new = lambda *a, **k: True\n"
    "webbrowser.open_new_tab = lambda *a, **k: True\n"
)

#: ``--host VALUE`` or ``--host=VALUE``, the two spellings ``resolve_bind_host``
#: accepts, so a launcher rewritten into the other one is still read correctly.
_HOST_ARGUMENT = re.compile(r"--host(?:\s+|=)(\S+)")

_COMMENT_PREFIXES = ("::", "rem ", "echo ", "echo.", "title ")


class ParsedInvocation:
    """The ``--host`` a launcher passes, and the text it was read out of."""

    def __init__(self, path, text, host):
        self.path = path
        self.text = text
        self.host = host

    def __repr__(self):
        return "ParsedInvocation(%s, host=%r, text=%r)" % (
            self.path.name, self.host, self.text,
        )


def _server_invocation_lines(path):
    """Every line in a .bat that RUNS ``server.py`` -- comments and echoes out.

    Content, not coordinates: the line number of the invocation is a fact about
    one tree at one commit, and nothing here may depend on it (ADR-127).
    """
    lines = []
    for raw in path.read_text(encoding="ascii", errors="replace").splitlines():
        line = raw.strip()
        lowered = line.lower()
        if not line or lowered.startswith(_COMMENT_PREFIXES):
            continue
        if "server.py" not in lowered:
            continue
        lines.append(line)
    return lines


def launcher_bind_host(path):
    """The ``--host`` value this launcher ACTUALLY passes to ``server.py``.

    Parsed out of the file every time it is asked for. If the file does not
    yield EXACTLY ONE ``--host``, this FAILS with what was found -- it never
    falls back to a literal, because a fallback is how an enforcer quietly
    becomes a decoration (CQ's mutant M2, fixed in 4f004366).
    """
    invocations = _server_invocation_lines(path)
    assert invocations, (
        "%s never runs server.py: no non-comment line mentions it. The live "
        "verify cannot start what the launcher does not start." % path.name
    )
    found = []
    for line in invocations:
        for match in _HOST_ARGUMENT.finditer(line):
            found.append((line, match.group(1).strip().strip('"')))
    assert len(found) == 1, (
        "%s must pass exactly one --host to server.py; found %d in %r. "
        "Refusing to guess." % (path.name, len(found), invocations)
    )
    text, host = found[0]
    assert host, "%s passes an empty --host: %r" % (path.name, text)
    return ParsedInvocation(path, text, host)


_SET_LINE = re.compile(r'^set\s+"?([A-Za-z_][A-Za-z0-9_]*)=([^"]*)"?\s*$', re.IGNORECASE)


def launcher_env(path):
    """The plain ``set NAME=VALUE`` lines a launcher exports before it starts.

    Values carrying ``%`` are batch expansions belonging to the launcher's own
    python-detection loop, not to the server's environment, so they are skipped
    rather than passed through half-expanded.
    """
    env = {}
    for raw in path.read_text(encoding="ascii", errors="replace").splitlines():
        line = raw.strip()
        if line.lower().startswith("::"):
            continue
        match = _SET_LINE.match(line)
        if not match:
            continue
        name, value = match.group(1), match.group(2).strip()
        if not value or "%" in value:
            continue
        env[name] = value
    return env


#: What the live children ask for: any free port, chosen by this PC.
#:
#: >>> THE IDE OWN PORT IS NEVER ASKED FOR BY THIS SUITE. <<< It used to be:
#: every live test below started the real server.py on 8080, so the suite was
#: green only while the human had their IDE closed -- and a red suite meaning
#: "your IDE is running" is indistinguishable, at a glance, from a red suite
#: meaning "the bind is broken". Worse, `allow_reuse_address` is 1, so a second
#: bind to 8080 does not fail on Windows: it TAKES the socket.
EPHEMERAL = 0

#: The line ``server.py`` prints once it HAS bound, naming the host and the port
#: it really got. With ``--port 0`` this is the only honest source for the
#: number: it comes off the socket rather than off an intention.
_BOUND_LINE = re.compile(r"Hyper-Relay Server running on (\S+):(\d+)")


def default_port():
    """The port the launchers get, read out of PRODUCTION and never retyped.

    ``server.py`` used to assign ``PORT = 8080`` twice at module level, and this
    helper read the last one out of the AST because a module body runs top to
    bottom. The `serverport` slice collapsed that to one definition and moved
    the number itself into ``server/phoneaccess.py``, beside the default host,
    so the honest place to read it is there.

    Nothing binds this. It is only ever COMPARED against -- it is the IDE own
    port, and the IDE may be running.
    """
    from server.phoneaccess import DEFAULT_BIND_PORT

    assert isinstance(DEFAULT_BIND_PORT, int) and 1 <= DEFAULT_BIND_PORT <= 65535
    return DEFAULT_BIND_PORT


class _RealServer:
    """``server.py`` itself, started as a child with a launcher's own arguments.

    Not a stub and not an import: the production file run as ``__main__``, its
    argument parsing and its startup included, which is the whole reason this
    exists. An IMPORT of server.py deliberately starts nothing at all now
    (`serverport`, 2026-09-16), so nothing short of a child process measures
    what a launcher does.
    """

    START_TIMEOUT_SEC = 150.0
    STOP_TIMEOUT_SEC = 30.0
    PORT_RELEASE_TIMEOUT_SEC = 20.0

    def __init__(self, launcher, workdir):
        self.launcher = launcher
        self.parsed = launcher_bind_host(launcher)
        self.host = self.parsed.host
        self.env_from_launcher = launcher_env(launcher)
        #: Filled in from the child own bound-port line. There is no port until
        #: the child has a socket, because ``--port 0`` is a request.
        self.port = None
        self.workdir = Path(str(workdir))
        self.log_path = self.workdir / ("%s.child.log" % launcher.stem)
        self.proc = None
        self.returncode = None
        self.port_free_after = None
        self.startup_seconds = None
        self._log_handle = None

    @property
    def local_probe_host(self):
        """A wildcard bind is not a destination; ask production what to dial."""
        from server.phoneaccess import browser_host
        return browser_host(self.host)

    def _child_env(self):
        no_browser = self.workdir / "no_browser"
        no_browser.mkdir(parents=True, exist_ok=True)
        (no_browser / "sitecustomize.py").write_text(
            _NO_BROWSER_SITECUSTOMIZE, encoding="ascii",
        )
        env = dict(os.environ)
        env.update(self.env_from_launcher)
        env["PYTHONPATH"] = str(no_browser) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONUNBUFFERED"] = "1"
        return env

    def output(self):
        """Every byte the child has written so far."""
        if not self.log_path.exists():
            return ""
        return self.log_path.read_text(encoding="utf-8", errors="replace")

    def __enter__(self):
        # There is no "is the port free?" precondition any more, and its
        # absence is the point of the `serverport` slice: the child asks for
        # port 0, so the port it gets is one nobody else holds, by
        # construction. The check that used to be here failed the whole live
        # section whenever the human had their own IDE open.
        self.workdir.mkdir(parents=True, exist_ok=True)
        self._log_handle = open(self.log_path, "wb")
        started = time.time()
        self.proc = subprocess.Popen(
            [sys.executable, SERVER_PY.name, "--host", self.host,
             "--port", str(EPHEMERAL)],
            cwd=str(REPO_ROOT),
            env=self._child_env(),
            stdout=self._log_handle,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
        try:
            while time.time() - started < self.START_TIMEOUT_SEC:
                if self.proc.poll() is not None:
                    raise AssertionError(
                        "the real server.py DIED during startup (rc=%s) when started as "
                        "`%s server.py --host %s --port %d` -- the way %s starts it, on "
                        "a port this PC picked.\nIts own output:\n%s"
                        % (self.proc.returncode, sys.executable, self.host, EPHEMERAL,
                           self.launcher.name, self.output()[-4000:])
                    )
                if self.port is None:
                    # THE READBACK. Port 0 asks for any free port, so the number
                    # exists only once the child holds the socket and the child
                    # is the only one who can say what it is. A test that
                    # assumed a port here would be probing somebody else.
                    found = _BOUND_LINE.search(self.output())
                    if found:
                        self.port = int(found.group(2))
                        assert self.port not in (0, default_port()), (
                            "the child reported port %d: 0 is the REQUEST rather "
                            "than an address, and the IDE own port is not one "
                            "this suite may take." % self.port
                        )
                if self.port is not None and not refused(
                        self.local_probe_host, self.port, timeout=1.5):
                    self.startup_seconds = time.time() - started
                    return self
                time.sleep(0.5)
            raise AssertionError(
                "the real server.py never came up on %s within %.0fs when started the "
                "way %s starts it (port: %s). THIS IS A FAILURE, NOT AN ENVIRONMENT "
                "PROBLEM: a skipped live verify is the lazy route wearing a green "
                "badge.\nIts own output:\n%s"
                % (self.local_probe_host, self.START_TIMEOUT_SEC, self.launcher.name,
                   self.port if self.port is not None else "never announced",
                   self.output()[-4000:])
            )
        except BaseException:
            self._stop()                          # ALWAYS stop it, failure included
            raise

    def __exit__(self, *exc):
        self._stop()
        return False

    def _stop(self):
        """Stop the child BY THE PID WE STARTED. Never by image name."""
        proc = self.proc
        if proc is not None and proc.poll() is None:
            proc.terminate()                      # this PID, and only this PID
            try:
                proc.wait(timeout=self.STOP_TIMEOUT_SEC)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=self.STOP_TIMEOUT_SEC)
        if proc is not None:
            self.returncode = proc.returncode
        if self._log_handle is not None and not self._log_handle.closed:
            self._log_handle.close()
        if self.port is None:                     # never got as far as a socket
            self.port_free_after = True
            return
        deadline = time.time() + self.PORT_RELEASE_TIMEOUT_SEC
        self.port_free_after = False
        while time.time() < deadline:
            if refused("127.0.0.1", self.port, timeout=1.5):
                self.port_free_after = True
                break
            time.sleep(0.5)


def _lan_address_or_fail():
    """This machine's LAN address. Undeterminable is a FAIL, never a skip."""
    address = lan_ip()
    assert address and not address.startswith("127."), (
        "this machine's LAN address could not be determined (got %r), so the "
        "half of this slice that matters -- what the wifi can reach -- cannot "
        "be measured. That is a FAILURE, not a skip." % (address,)
    )
    return address


def test_each_launcher_passes_exactly_one_host_and_the_parser_reads_the_file(tmp_path):
    """THE ENFORCER, in both polarities (ADR-072, ADR-126).

    The live tests below start the real server with whatever this returns, so
    this test has to prove two things about it: that it reports what the file
    says today, and that it would report something DIFFERENT if the file said
    something different. A parser that returned a constant would pass every live
    test below while measuring nothing.
    """
    local = launcher_bind_host(LOCAL_LAUNCHER)
    exposed = launcher_bind_host(EXPOSED_LAUNCHER)

    assert local.host == "127.0.0.1", (
        "the LOCAL launcher no longer starts the IDE on loopback; it passes %r "
        "(read from %r)" % (local.host, local.text)
    )
    assert exposed.host == "0.0.0.0", (
        "the EXPOSED launcher no longer starts the IDE on every interface; it "
        "passes %r (read from %r)" % (exposed.host, exposed.text)
    )
    for parsed in (local, exposed):
        assert "server.py" in parsed.text.lower(), (
            "%s: the --host was read off a line that does not run server.py: %r"
            % (parsed.path.name, parsed.text)
        )

    # POLARITY 2 -- a drifted launcher reads back DIFFERENT. The mutant is built
    # by rewriting the text this parser just matched, so nothing is retyped here
    # either.
    def mutate(parsed, replacement):
        original = parsed.path.read_text(encoding="ascii", errors="replace")
        mutant_line = parsed.text.replace(
            "--host " + parsed.host, replacement,
        ).replace(
            "--host=" + parsed.host, replacement,
        )
        assert mutant_line != parsed.text, "the mutation did not change the invocation"
        target = tmp_path / ("mutant-%d.bat" % abs(hash(replacement)))
        target.write_text(original.replace(parsed.text, mutant_line), encoding="ascii")
        return target

    drifted = launcher_bind_host(mutate(local, "--host 203.0.113.9"))
    assert drifted.host == "203.0.113.9", (
        "the parser did not read the mutated file -- it is reporting a constant, "
        "which would make every live test below decorative"
    )

    # And the two shapes that must FAIL rather than fall back to a literal.
    with pytest.raises(AssertionError):
        launcher_bind_host(mutate(local, ""))                     # no --host at all
    with pytest.raises(AssertionError):
        launcher_bind_host(mutate(local, "--host 127.0.0.1 --host 0.0.0.0"))    # two


def test_the_launchers_default_port_is_defined_exactly_once_and_read_from_production():
    """THE COLLAPSE, kept collapsed.

    ``server.py`` used to carry ``PORT = 8080`` TWICE at module level, with a
    comment explaining which of the two the bind site happened to read. A
    ``--port`` added to the loser would have passed every obvious test and
    moved nothing. There is one definition now, it is the command line, and the
    number it falls back to lives in ``server/phoneaccess.py``.
    """
    from server.phoneaccess import DEFAULT_BIND_PORT

    assert default_port() == DEFAULT_BIND_PORT
    assert 1 <= DEFAULT_BIND_PORT <= 65535

    # ANYWHERE in the file, not just ``tree.body``. Since 2026-09-16 the
    # startup lives in ``_build_runtime()``, so a module-body-only search would
    # find ZERO assignments and this test would have had to be rewritten to say
    # so -- which is exactly how a collapse quietly comes undone.
    tree = _server_py_ast()
    assignments = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "PORT" for t in node.targets)
        and isinstance(node.value, ast.Call)
        and getattr(node.value.func, "id", None) == "resolve_bind_port"
    ]
    assert len(assignments) == 1, (
        "server.py resolves PORT from the command line %d times (lines %r). One "
        "of them loses, silently, and a knob on the loser is decoration."
        % (len(assignments), [node.lineno for node in assignments])
    )
    call = assignments[0].value
    assert isinstance(call, ast.Call) and getattr(call.func, "id", None) == "resolve_bind_port", (
        "server.py no longer takes its port from the command line: %s" % ast.dump(call)
    )
    # POLARITY 2 -- the resolver really reads what it is given, in both
    # spellings, and really falls back to the default when it is given nothing.
    from server.phoneaccess import resolve_bind_port

    assert resolve_bind_port([]) == DEFAULT_BIND_PORT
    assert resolve_bind_port(["--host", "0.0.0.0"]) == DEFAULT_BIND_PORT
    assert resolve_bind_port(["--port", "51515"]) == 51515
    assert resolve_bind_port(["--port=51515"]) == 51515
    assert resolve_bind_port(["--port", "0"]) == 0
    for rubbish in (["--port", "eighty-eighty"], ["--port", "70000"],
                    ["--port", "-1"], ["--port=notanumber"]):
        with pytest.raises(SystemExit):
            resolve_bind_port(rubbish)


def test_the_live_verify_asks_for_an_ephemeral_port_and_never_for_the_ide_own():
    """>>> THE TRIPWIRE FOR THE SLICE THAT WROTE IT. <<<

    Every live child below used to start on the IDE own port, so this section
    was green only while the human had their IDE closed -- and on Windows the
    second bind does not fail, it TAKES the socket. The children ask for port 0
    now and read back what they got. If that ever regresses to a fixed port,
    this fails before any child is started.
    """
    assert EPHEMERAL == 0, "the live children must ask the OS for a free port"

    # Read as CODE, not as text: the class docstrings below talk about 8080 at
    # length, and a tripwire that cannot tell a literal from a sentence about
    # one fails on prose and teaches everybody to delete it.
    tree = ast.parse(pathlib.Path(__file__).read_text(encoding="utf-8", errors="replace"))
    klass = [
        node for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "_RealServer"
    ]
    assert len(klass) == 1, "the live verify no longer has one _RealServer"
    constants = [
        node.value for node in ast.walk(klass[0]) if isinstance(node, ast.Constant)
    ]
    assert "--port" in constants, (
        "the live child does not pass --port at all, so it takes whatever the "
        "default is -- which is the port the human IDE is on"
    )
    names = {node.id for node in ast.walk(klass[0]) if isinstance(node, ast.Name)}
    assert "EPHEMERAL" in names, (
        "the live child no longer asks for an ephemeral port"
    )
    for forbidden in (default_port(), str(default_port())):
        assert forbidden not in constants, (
            "the IDE own port %r is a literal inside _RealServer. Nothing in "
            "this suite may ask for it." % (forbidden,)
        )


def test_the_real_local_launcher_answers_on_loopback_and_is_refused_on_the_lan(tmp_path):
    """THE GAP, CLOSED, for the launcher the LA uses every day.

    Not a stub on an ephemeral port: server.py itself, started with the arguments
    parsed out of restart_server.bat, on the port server.py binds. A launcher
    that drifts to 0.0.0.0 makes the LAN answer here and turns this RED, which is
    exactly the defect this slice exists to prevent.
    """
    ip = _lan_address_or_fail()
    with _RealServer(LOCAL_LAUNCHER, tmp_path) as srv:
        # No guard on the parsed host here, deliberately: the launcher is started
        # with whatever it says, and the MEASUREMENT below is the discriminator.
        # A guard would fail first and this test would never once have proved
        # that the real process refuses the wifi.
        # The LAN first, because it is the property this slice exists for: on a
        # drifted launcher it must be the assertion that speaks, not a knock-on
        # symptom further down.
        assert refused(ip, srv.port, timeout=4), (
            "THE REAL server.py, started the way %s starts it (--host %s), ACCEPTED a "
            "connection on this machine's wifi address %s. The local launcher is "
            "putting the IDE on the LAN." % (LOCAL_LAUNCHER.name, srv.host, ip)
        )
        served = raw_get("127.0.0.1", srv.port)
        assert status_of(served) == 200, (
            "the LOCAL IDE did not answer on loopback; it served:\n%s" % served[:400]
        )
        printed = srv.output()
        assert "LOCAL: this machine only" in printed, (
            "the local start did not print the local banner:\n%s" % printed[-2000:]
        )
        assert "?k=" not in printed, (
            "a LOCAL start printed a key. There is no gate on loopback and no key to "
            "hand out:\n%s" % printed[-2000:]
        )
    assert srv.port_free_after, (
        "the child was stopped but port %d is still held -- a leaked server poisons "
        "every later run" % srv.port
    )


def test_the_real_exposed_launcher_answers_on_the_lan_and_gates_on_the_printed_key(tmp_path):
    """The other half, and the one the phone actually meets.

    The key is taken from the banner the REAL child printed -- the same line the
    LA reads off the launcher window -- so this also measures that the key is
    printed, with this machine's wifi address, by the process that holds it.
    """
    from server.phoneaccess import CONSEQUENCE

    ip = _lan_address_or_fail()
    with _RealServer(EXPOSED_LAUNCHER, tmp_path) as srv:
        # Same as the local test: no guard on the parsed host, so the failure a
        # drifted launcher produces here is the one that matters -- the phone
        # cannot reach the IDE -- stated in those terms rather than as a diff.
        assert not refused(ip, srv.port, timeout=4), (
            "THE REAL server.py, started the way %s starts it (--host %s), does NOT "
            "answer on this machine's wifi address %s. The phone the exposed launcher "
            "exists for cannot reach the IDE." % (EXPOSED_LAUNCHER.name, srv.host, ip)
        )
        printed = srv.output()
        assert CONSEQUENCE in printed, (
            "the exposed start never printed what it costs:\n%s" % printed[-2000:]
        )
        phone_url = re.search(
            r"http://%s:%d/\?k=([A-Za-z0-9_\-]+)" % (re.escape(ip), srv.port), printed,
        )
        assert phone_url, (
            "the exposed start printed no phone URL carrying this machine's wifi "
            "address %s and a key. Its output:\n%s" % (ip, printed[-3000:])
        )
        token = phone_url.group(1)
        assert len(token) >= 20, "the printed key is too short to be the real one: %r" % token

        denied_lan = raw_get(ip, srv.port, "/")
        denied_loopback = raw_get("127.0.0.1", srv.port, "/")
        allowed_lan = raw_get(ip, srv.port, "/?k=%s" % token)
        allowed_loopback = raw_get("127.0.0.1", srv.port, "/?k=%s" % token)
        missing = raw_get(ip, srv.port, "/no-such-asset-%s.txt?k=%s" % (token[:6], token))

        # it answers on BOTH addresses, and only with the key
        assert status_of(denied_lan) == 403, "the exposed IDE let the wifi in with no key"
        assert status_of(denied_loopback) == 403, (
            "the exposed IDE let this machine in with no key"
        )
        assert status_of(allowed_lan) == 200, (
            "the phone's own URL did not open the IDE:\n%s" % allowed_lan[:400]
        )
        assert status_of(allowed_loopback) == 200, "the key did not work on loopback"
        assert status_of(missing) == 404, (
            "expected a 404 for a path that does not exist:\n%s" % missing[:400]
        )

        # THE ONE THAT MUST NOT BE WEAKENED -- the 200, the 403 AND the 404.
        for label, raw in (("the 200", allowed_lan), ("the 403", denied_lan),
                           ("the 404", missing), ("the loopback 200", allowed_loopback)):
            assert token not in raw, (
                "%s served by the REAL server.py carries the key. The first live run of "
                "this slice found exactly this in the 404 (fixed in 4f004366)." % label
            )
    assert srv.port_free_after, (
        "the child was stopped but port %d is still held -- a leaked server poisons "
        "every later run" % srv.port
    )


_KEY_IN_BANNER = re.compile(r"\?k=([A-Za-z0-9_\-]+)")

#: How long the banner may take to follow the bound line. Generous on purpose:
#: the wait ends the moment the key line is out, so a healthy start never pays it.
KEY_LINE_TIMEOUT_SEC = 15.0


def _key_printed_by(srv):
    """The key off the banner the REAL child just printed, or a failure saying
    what it printed instead. This is the LA's own route to it: they read it off
    the launcher window.

    WAITS FOR THE KEY LINE (bookmarkflake). ``_RealServer`` is ready once the
    bound line is out and the port answers, but server.py prints the ``?k=``
    banner AFTER both, so a single read could land between the two prints.
    Poll until the key line is there, the child exits, or the deadline passes.
    """
    deadline = time.time() + KEY_LINE_TIMEOUT_SEC
    while True:
        printed = srv.output()
        found = _KEY_IN_BANNER.search(printed)
        if found or srv.proc.poll() is not None or time.time() >= deadline:
            break
        time.sleep(0.1)
    if not found:                  # the child may have exited mid-print
        printed = srv.output()
        found = _KEY_IN_BANNER.search(printed)
    assert found, (
        "the exposed start printed no key at all. Its output:\n%s" % printed[-3000:]
    )
    key = found.group(1)
    assert len(key) >= 20, "the printed key is too short to be the real one: %r" % key
    return key


def test_the_key_the_phone_bookmarked_survives_a_real_restart(tmp_path, monkeypatch):
    """>>> THE DONE-TEST OF PART A, AND THE TRIPWIRE IS THAT IT USED TO FAIL. <<<

    The LA's word was "they can bookmark it in their phone and they're set".
    Before ``phonemode-bookmark`` the key was minted in the gate's constructor,
    so the SECOND start below printed a different one and every bookmarked
    phone was locked out with a 403 it could not explain.

    A REAL restart: two separate ``server.py`` processes, started the way
    ``Start_IDE_For_Phone_EXPOSED.bat`` starts them, the first fully stopped and
    its port released before the second begins. Not one file read twice -- that
    would prove the file did not change and nothing whatever about whether a
    fresh process goes and reads it.

    And the key is taken from the BANNER both times, which is the same line the
    LA reads off the window, so this measures the thing the person actually
    copies rather than an internal that happens to agree with it.

    BOTH POLARITIES (ADR-126). Phase 3 points the store at a different, empty
    directory and requires a DIFFERENT key: without it, a harness that had
    started returning a cached string -- or a regex matching the wrong line --
    would pass phases 1 and 2 while measuring nothing.
    """
    from server import phonekey

    home = tmp_path / "one-pc"
    monkeypatch.setenv(phonekey.ENV_DIR, str(home))

    with _RealServer(EXPOSED_LAUNCHER, tmp_path / "run-1") as first:
        before = _key_printed_by(first)
    assert first.port_free_after, (
        "the first child was stopped but port %d is still held, so the restart "
        "below would measure the wrong process" % first.port
    )

    with _RealServer(EXPOSED_LAUNCHER, tmp_path / "run-2") as second:
        after = _key_printed_by(second)
        # Not just the same string: the key the SECOND process is really
        # gating on, proved over a socket on this machine's wifi address.
        assert status_of(raw_get("127.0.0.1", second.port, "/?k=%s" % before)) == 200, (
            "the key printed by the FIRST start no longer opens the IDE after a "
            "restart, so a phone that bookmarked it is locked out"
        )
    assert second.port_free_after

    assert after == before, (
        "the key changed across a restart: %r became %r. The phone's bookmark "
        "is dead and nothing told anybody." % (before, after)
    )

    # POLARITY 2 -- a different PC (an empty store) prints a DIFFERENT key.
    monkeypatch.setenv(phonekey.ENV_DIR, str(tmp_path / "another-pc"))
    with _RealServer(EXPOSED_LAUNCHER, tmp_path / "run-3") as elsewhere:
        other = _key_printed_by(elsewhere)
    assert elsewhere.port_free_after
    assert other != before, (
        "a start with an EMPTY key store printed the same key, so this test "
        "cannot tell a stored key from a constant"
    )


# ------- 9. restartsafe: restarting the IDE stops the IDE, and nothing else
#
# The LA, 2026-09-22: "the python for starting the IDE app stops all Python
# scripts and headless workers". ``restart_server.bat`` ran
# ``taskkill /F /IM python.exe`` and ``/IM py.exe``, so every headless worker,
# seat watcher and the relay died with the IDE; its netstat step then killed
# every PID on any line mentioning ``:8080``, client connections included.
#
# The rule now lives in ONE helper both launchers call, so it cannot drift
# between the two files. The helper stops a PID only when it is LISTENING on
# the exact local port AND its command line runs ``server.py``; anything else
# holding the port is named and left alone.
#
# The live tests below NEVER touch the IDE's own port and never stop a process
# they did not start: every process here is a throwaway child started by the
# test, on a port this PC picked, and every one is stopped by its own PID.

STOP_HELPER = REPO_ROOT / "tools" / "ide-restart" / "stop_ide.ps1"
STOP_HELPER_CALL = r"tools\ide-restart\stop_ide.ps1"

#: Exit codes the helper promises, and the launchers branch on.
HELPER_STOPPED_OR_FREE = 0
HELPER_REFUSED = 2


def _batch_code_lines(path):
    """Every line of a .bat that DOES something -- comments and echoes out."""
    lines = []
    for raw in path.read_text(encoding="ascii", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.lower().startswith(_COMMENT_PREFIXES):
            continue
        lines.append(line)
    return lines


def _ps_code_lines(path):
    """Every line of a .ps1 that DOES something -- ``#`` comments out."""
    lines = []
    for raw in path.read_text(encoding="ascii", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        lines.append(line)
    return lines


def test_neither_launcher_stops_python_by_image_name():
    """The defect itself: an image-name kill stops every Python on the PC."""
    for path in (LOCAL_LAUNCHER, EXPOSED_LAUNCHER):
        for line in _batch_code_lines(path):
            low = line.lower()
            assert not ("taskkill" in low and "/im" in low), (
                "%s kills by image name, which stops every headless worker, seat "
                "and the relay along with the IDE: %r" % (path.name, line)
            )
            assert "/im python.exe" not in low and "/im py.exe" not in low, (
                "%s: %r" % (path.name, line)
            )


def test_neither_launcher_parses_netstat_for_the_port_itself():
    """``findstr :8080`` matches client connections and ``:80800`` too."""
    for path in (LOCAL_LAUNCHER, EXPOSED_LAUNCHER):
        for line in _batch_code_lines(path):
            low = line.lower()
            assert "netstat" not in low and "taskkill" not in low, (
                "%s stops or finds the IDE on its own instead of through the "
                "shared helper: %r" % (path.name, line)
            )


def test_both_launchers_call_the_one_shared_stop_helper():
    assert STOP_HELPER.exists(), "the shared stop helper %s is missing" % STOP_HELPER
    for path in (LOCAL_LAUNCHER, EXPOSED_LAUNCHER):
        calls = [ln for ln in _batch_code_lines(path) if STOP_HELPER_CALL.lower() in ln.lower()]
        assert len(calls) == 1, (
            "%s must call %s exactly once; found %r" % (path.name, STOP_HELPER_CALL, calls)
        )
        assert "-port %d" % default_port() in calls[0].lower(), (
            "%s calls the helper without naming the IDE's port: %r" % (path.name, calls[0])
        )


def test_the_stop_helper_filters_on_listening_and_on_server_py():
    assert STOP_HELPER.exists(), "the shared stop helper %s is missing" % STOP_HELPER
    STOP_HELPER.read_bytes().decode("ascii", "strict")
    code = "\n".join(_ps_code_lines(STOP_HELPER))
    assert "Get-NetTCPConnection" in code and "-State Listen" in code, (
        "the helper does not restrict itself to LISTENING sockets"
    )
    assert "-LocalPort" in code, "the helper does not match on the LOCAL port"
    assert "Win32_Process" in code and "CommandLine" in code, (
        "the helper never reads the holder's command line"
    )
    assert "server\\.py" in code, "the helper does not filter on server.py"
    for forbidden in ("taskkill /im", "-name python", "-processname python"):
        assert forbidden not in code.lower(), (
            "the helper stops Python by name: %r" % forbidden
        )


def test_the_local_launcher_says_what_it_stops():
    screen = launcher_screen(LOCAL_LAUNCHER).lower()
    assert "every python.exe on this machine" not in screen
    assert "keep running" in screen, (
        "the local launcher no longer tells the person the loop survives a restart"
    )


# ---- the live half: throwaway children on a port this PC picked

_LISTENER_SRC = (
    "import pathlib, socket, sys, time\n"
    "s = socket.socket()\n"
    "s.bind(('127.0.0.1', 0))\n"
    "s.listen(5)\n"
    "pathlib.Path(sys.argv[1]).write_text(str(s.getsockname()[1]))\n"
    "while True:\n"
    "    time.sleep(1)\n"
)

#: Connects to the listener and holds the connection: its netstat line has the
#: listener's port as its FOREIGN address -- the line the old launcher killed.
_CLIENT_SRC = (
    "import pathlib, socket, sys, time\n"
    "c = socket.create_connection(('127.0.0.1', int(sys.argv[1])))\n"
    "pathlib.Path(sys.argv[2]).write_text('connected')\n"
    "while True:\n"
    "    time.sleep(1)\n"
)

_IDLE_SRC = (
    "import pathlib, sys, time\n"
    "pathlib.Path(sys.argv[1]).write_text('up')\n"
    "while True:\n"
    "    time.sleep(1)\n"
)


class _Throwaways:
    """Children this test starts, stopped by their own PIDs no matter what."""

    def __init__(self):
        self.procs = []

    def start(self, script, *args):
        proc = subprocess.Popen(
            [sys.executable, str(script)] + [str(a) for a in args],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.procs.append(proc)
        return proc

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=30)


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="ascii")
    return path


def _wait_for(path, proc, timeout=30.0):
    started = time.time()
    while time.time() - started < timeout:
        if path.exists() and path.read_text(encoding="ascii").strip():
            return path.read_text(encoding="ascii").strip()
        assert proc.poll() is None, "a throwaway child died before it was ready"
        time.sleep(0.1)
    raise AssertionError("a throwaway child never became ready: %s" % path)


def _run_helper(port):
    assert port != default_port(), "the live test may never aim at the IDE's own port"
    return subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
         "-File", str(STOP_HELPER), "-Port", str(port)],
        capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
    )


def _still_alive(proc, grace=3.0):
    """True when ``proc`` is still running ``grace`` seconds from now."""
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        return True
    return False


def test_the_stop_helper_stops_the_server_py_listener_and_nothing_else(tmp_path):
    """BOTH POLARITIES in one run (ADR-126).

    Three children, all named ``server.py`` where that is the test: the one
    LISTENING on the port must die; a client connected TO that port (the line
    the old netstat step matched) and an idle Python must live. Naming the
    survivors ``server.py`` too proves the helper does not stop by name.
    """
    assert STOP_HELPER.exists(), "the shared stop helper %s is missing" % STOP_HELPER
    listener_py = _write(tmp_path / "listener" / "server.py", _LISTENER_SRC)
    client_py = _write(tmp_path / "client" / "server.py", _CLIENT_SRC)
    idle_py = _write(tmp_path / "idle" / "server.py", _IDLE_SRC)

    with _Throwaways() as kids:
        listener = kids.start(listener_py, tmp_path / "port.txt")
        port = int(_wait_for(tmp_path / "port.txt", listener))
        assert port != default_port()
        client = kids.start(client_py, port, tmp_path / "client.txt")
        _wait_for(tmp_path / "client.txt", client)
        idle = kids.start(idle_py, tmp_path / "idle.txt")
        _wait_for(tmp_path / "idle.txt", idle)

        result = _run_helper(port)
        said = result.stdout + result.stderr
        assert result.returncode == HELPER_STOPPED_OR_FREE, (
            "the helper exited %d:\n%s" % (result.returncode, said)
        )
        listener.wait(timeout=30)
        assert "PID %d" % listener.pid in said, said
        assert "keep running" in said.lower(), said
        assert _still_alive(client), (
            "the helper stopped a CLIENT of the port, not only its listener:\n" + said
        )
        assert _still_alive(idle, grace=0.5), (
            "the helper stopped an idle Python process:\n" + said
        )
        assert refused("127.0.0.1", port), "the port is still answering after the stop"


def test_the_stop_helper_refuses_a_listener_that_is_not_server_py(tmp_path):
    assert STOP_HELPER.exists(), "the shared stop helper %s is missing" % STOP_HELPER
    other_py = _write(tmp_path / "other" / "someone_elses_program.py", _LISTENER_SRC)

    with _Throwaways() as kids:
        other = kids.start(other_py, tmp_path / "port.txt")
        port = int(_wait_for(tmp_path / "port.txt", other))
        assert port != default_port()

        result = _run_helper(port)
        said = result.stdout + result.stderr
        assert result.returncode == HELPER_REFUSED, (
            "the helper did not refuse a port held by something that is not the "
            "IDE (exit %d):\n%s" % (result.returncode, said)
        )
        assert "PID %d" % other.pid in said, "the refusal does not name the holder:\n" + said
        assert _still_alive(other), "the helper stopped a program that is not the IDE"


def test_the_stop_helper_says_so_when_nothing_holds_the_port():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    result = _run_helper(port)
    assert result.returncode == HELPER_STOPPED_OR_FREE, result.stdout + result.stderr
    assert "nothing" in result.stdout.lower(), result.stdout
