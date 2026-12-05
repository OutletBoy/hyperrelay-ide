"""phonesession -- a phone stays signed in until the key is reset, and a phone
that is refused is told what to do (plan
docs/PLANS/done/ide-phone/2026-09-22-tsguide2-steps-turn-green-before-the-phone-ever-connects.md,
decisions D5, D6 and D8, added 2026-09-22 on the LA's word: "the user should
still be able to simply turn on phone mode and go to his bookmarked page of the
IDE without needing to scan the QR code again").

D5 -- the sign-in cookie's value is DERIVED from the key (a keyed hash of the
key and a fixed label), never stored, so it survives a restart and phone mode
off/on, and Reset key still changes it at once (ADR-126: the old key AND every
old cookie are refused on the next request). The cookie lives 30 days and is
renewed on every request it admits.

D6 -- the bare 403 becomes a small plain page: what to do, in words, and
nothing else. Still a 403; no key, no address, no IDE content.

Every network assertion is a real socket on an ephemeral port. Nothing binds
8080 and nothing touches the key on the machine running this.
"""

import html
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from test_phoneaccess_bind import (            # noqa: E402
    INDEX_BODY, _Serving, _gated_handler, header_values, lan_ip, raw_get,
    raw_request, status_of,
)

THIRTY_DAYS_SEC = 30 * 24 * 60 * 60

#: The ruled sentence (plan D6), verbatim.
REFUSAL_SENTENCE = (
    "This phone needs to sign in again. On your PC, open Phone mode (the phone "
    "icon in the top bar) and scan the code, or open Settings > Integrations > "
    "Tailscale."
)


@pytest.fixture(autouse=True)
def key_home(tmp_path, monkeypatch):
    """No test here reads or writes the key on the machine running it."""
    from server import phonekey

    home = tmp_path / "state"
    monkeypatch.setenv(phonekey.ENV_DIR, str(home))
    return home


def _cookie(session):
    from server.phoneaccess import SESSION_COOKIE_NAME
    return {"Cookie": "%s=%s" % (SESSION_COOKIE_NAME, session)}


def _gate(home):
    from server.phoneaccess import PhoneAccessGate
    from server.phonekey import PhoneKeyStore
    return PhoneAccessGate("0.0.0.0", key_store=PhoneKeyStore(home))


def _set_cookie_session(raw):
    from server.phoneaccess import SESSION_COOKIE_NAME
    values = header_values(raw, "Set-Cookie")
    assert len(values) == 1, "expected one Set-Cookie, got %r" % values
    first = values[0].split(";")[0]
    name, _, value = first.partition("=")
    assert name.strip() == SESSION_COOKIE_NAME
    return value.strip(), values[0]


# ------------------------------------------ D5: the session is derived


def test_the_session_is_derived_from_the_key_and_is_not_the_key(key_home):
    from server.phoneaccess import PhoneAccessGate

    first = _gate(key_home)
    again = _gate(key_home)
    assert first.token == again.token
    assert first.session == again.session, (
        "two gates on the same key minted different sessions, so a restart "
        "signs the phone out"
    )
    assert first.session != first.token and first.token not in first.session
    assert first.token not in first.set_cookie_value()
    assert re.fullmatch(r"[A-Za-z0-9_\-]{32,}", first.session), first.session

    other = PhoneAccessGate("0.0.0.0", token="a-different-key-" + "x" * 16)
    assert other.session != first.session, "the session does not depend on the key"


def _session_in_another_process(home):
    completed = subprocess.run(
        [sys.executable, "-c",
         "import sys; from server.phoneaccess import PhoneAccessGate; "
         "from server.phonekey import PhoneKeyStore; "
         "sys.stdout.write(PhoneAccessGate('0.0.0.0', "
         "key_store=PhoneKeyStore(sys.argv[1])).session)",
         str(home)],
        cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.strip()


def test_a_saved_sign_in_survives_a_real_restart(key_home, tmp_path):
    """A restart is a SECOND PYTHON PROCESS, not this one asking twice. The
    other polarity -- a different PC's key -- proves the match is not a
    constant."""
    gate = _gate(key_home)
    assert _session_in_another_process(key_home) == gate.session, (
        "a restarted server would refuse the cookie the phone is holding"
    )
    elsewhere = _session_in_another_process(tmp_path / "another-pc")
    assert elsewhere and elsewhere != gate.session

    # And over a socket: the cookie minted by the first gate opens the door of
    # a gate built afresh from the same store.
    first = _gate(key_home)
    with _Serving("0.0.0.0", _gated_handler(first)) as srv:
        minted, _ = _set_cookie_session(raw_get("127.0.0.1", srv.port, "/?k=%s" % first.token))
    restarted = _gate(key_home)
    with _Serving("0.0.0.0", _gated_handler(restarted)) as srv:
        assert status_of(raw_get("127.0.0.1", srv.port, "/", headers=_cookie(minted))) == 200
        assert status_of(raw_get("127.0.0.1", srv.port, "/?k=%s" % first.token)) == 200, (
            "the bookmark with the key does not survive a restart"
        )


@pytest.fixture()
def phone_mode(key_home):
    from server.phonemode import PhoneMode
    from test_phonemode import _base_handler
    mode = PhoneMode(_base_handler(), port=0)
    try:
        yield mode
    finally:
        mode.turn_off()


def test_a_bookmark_and_a_saved_sign_in_both_survive_off_and_on(phone_mode):
    phone_mode.turn_on()
    lan = lan_ip()
    key = phone_mode.key
    first = raw_get(lan, phone_mode.port, "/?k=%s" % key)
    assert status_of(first) == 200
    minted, _ = _set_cookie_session(first)

    phone_mode.turn_off()
    assert phone_mode.key is None
    phone_mode.turn_on()

    assert status_of(raw_get(lan, phone_mode.port, "/", headers=_cookie(minted))) == 200, (
        "the phone's saved sign-in died when phone mode went off and on"
    )
    assert status_of(raw_get(lan, phone_mode.port, "/?k=%s" % key)) == 200, (
        "the bookmark with the key died when phone mode went off and on"
    )


def test_reset_key_signs_out_the_bookmark_and_the_saved_sign_in_even_after_a_restart(phone_mode, key_home):
    from server.phoneaccess import PhoneAccessGate
    from server.phonekey import PhoneKeyStore

    phone_mode.turn_on()
    lan = lan_ip()
    old_key = phone_mode.key
    old_session, _ = _set_cookie_session(raw_get(lan, phone_mode.port, "/?k=%s" % old_key))
    assert status_of(raw_get(lan, phone_mode.port, "/", headers=_cookie(old_session))) == 200

    assert phone_mode.reset_key()["ok"] is True
    assert status_of(raw_get(lan, phone_mode.port, "/?k=%s" % old_key)) == 403
    assert status_of(raw_get(lan, phone_mode.port, "/", headers=_cookie(old_session))) == 403, (
        "a saved sign-in from before Reset key still opens the IDE"
    )
    assert status_of(raw_get(lan, phone_mode.port, "/?k=%s" % phone_mode.key)) == 200

    # Off and on, and a fresh gate from the store (a restart): the old
    # credentials stay dead, because the session is derived from the NEW key.
    phone_mode.turn_off()
    phone_mode.turn_on()
    assert status_of(raw_get(lan, phone_mode.port, "/", headers=_cookie(old_session))) == 403
    restarted = PhoneAccessGate("0.0.0.0", key_store=PhoneKeyStore(key_home))
    assert restarted.session != old_session and restarted.token != old_key
    with _Serving("0.0.0.0", _gated_handler(restarted)) as srv:
        assert status_of(raw_get("127.0.0.1", srv.port, "/", headers=_cookie(old_session))) == 403
        assert status_of(raw_get("127.0.0.1", srv.port, "/?k=%s" % old_key)) == 403


def test_the_sign_in_lasts_thirty_days_and_is_renewed_on_use(key_home):
    gate = _gate(key_home)
    with _Serving("0.0.0.0", _gated_handler(gate)) as srv:
        by_key = raw_get("127.0.0.1", srv.port, "/?k=%s" % gate.token)
        session, header = _set_cookie_session(by_key)
        by_cookie = raw_get("127.0.0.1", srv.port, "/js/app.js", headers=_cookie(session))
        refused = raw_get("127.0.0.1", srv.port, "/")
    parts = [p.strip() for p in header.split(";")]
    assert "Max-Age=%d" % THIRTY_DAYS_SEC in parts, header
    for flag in ("HttpOnly", "SameSite=Lax", "Path=/"):
        assert flag in parts, header
    assert status_of(by_cookie) == 200
    renewed, renewed_header = _set_cookie_session(by_cookie)
    assert renewed == session and "Max-Age=%d" % THIRTY_DAYS_SEC in renewed_header, (
        "a request admitted by the cookie did not renew it"
    )
    assert status_of(refused) == 403 and header_values(refused, "Set-Cookie") == []


def test_the_session_is_never_written_down(key_home):
    """Derived, not stored: no file under the key's home holds it. The key
    file is the positive control -- the same probe finds the key there."""
    gate = _gate(key_home)
    files = [p for p in key_home.rglob("*") if p.is_file()]
    assert files, "the key store wrote nothing, so this probe has nothing to read"
    blob = b"".join(p.read_bytes() for p in files)
    assert gate.session.encode() not in blob, "the session was written to disk"
    assert gate.token.encode() in blob, "the probe cannot see the key it should"


# ------------------------------------------ D6: a refused phone is told what to do


def _visible_text(raw):
    body = raw.split("\r\n\r\n", 1)[1] if "\r\n\r\n" in raw else ""
    text = re.sub(r"<style.*?</style>", " ", body, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(html.unescape(text).split())


def test_a_refused_phone_gets_a_page_that_says_what_to_do(key_home):
    gate = _gate(key_home)
    with _Serving("0.0.0.0", _gated_handler(gate)) as srv:
        raw = raw_get(lan_ip(), srv.port, "/")
    assert status_of(raw) == 403, "the refusal is no longer a refusal"
    assert REFUSAL_SENTENCE in _visible_text(raw), _visible_text(raw)
    content_type = header_values(raw, "Content-Type")
    assert content_type and content_type[0].startswith("text/html"), content_type
    assert 'name="viewport"' in raw, "the page is not readable on a phone screen"
    assert header_values(raw, "Referrer-Policy") == ["no-referrer"]
    assert header_values(raw, "Set-Cookie") == []


_TOKEN_SHAPE = re.compile(r"[A-Za-z0-9_\-]{20,}")
_IPV4_SHAPE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")


def _secret_shapes(text):
    return _TOKEN_SHAPE.findall(text) + _IPV4_SHAPE.findall(text)


def _get_by_name(port, name, path="/"):
    """GET with ONE Host header naming ``name`` (raw_get always sends its own)."""
    import socket
    sock = socket.create_connection(("127.0.0.1", port), timeout=6)
    try:
        sock.sendall(("GET %s HTTP/1.1\r\nHost: %s:%d\r\nConnection: close\r\n\r\n"
                      % (path, name, port)).encode("ascii"))
        out = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            out.append(chunk)
        return b"".join(out).decode("utf-8", "replace")
    finally:
        sock.close()


def test_the_refusal_page_carries_no_key_no_address_and_nothing_of_the_ide(key_home, monkeypatch):
    """A shape scan of every byte of the page, over four refusals: no key, a
    wrong key of the right shape, a Host naming the PC, and a path. The planted
    copy at the end proves the scan can see a key and an address.

    Since the Host check (httpgate, 2026-09-27) a NAME reaches the gate only
    when origin_guard vouches for it on the arrival interface, so the name case
    stands in for a request arriving on the Tailscale interface: ONE Host
    header, the vouched name. (Two Host headers are refused before the gate,
    with httpgate's own message -- not this page.)"""
    from server import origin_guard
    from server.phonerefusal import REFUSAL_PAGE

    name = "sample-pc.tail0000.ts.net"
    monkeypatch.setattr(origin_guard, "names_answered_on", lambda local: frozenset([name]))
    gate = _gate(key_home)
    wrong = "WRONG-TOKEN-OF-THE-SAME-SHAPE-AAAAAAAAAAAA"
    lan = lan_ip()
    with _Serving("0.0.0.0", _gated_handler(gate)) as srv:
        pages = [
            raw_get(lan, srv.port, "/"),
            raw_get(lan, srv.port, "/?k=%s" % wrong),
            _get_by_name(srv.port, name),
            raw_get(lan, srv.port, "/a-path-the-page-must-not-echo?x=1"),
        ]
    for raw in pages:
        assert status_of(raw) == 403
        body = raw.split("\r\n\r\n", 1)[1]
        assert _secret_shapes(body) == [], _secret_shapes(body)
        for needle in (gate.token, gate.session, wrong, lan, "sample-pc", INDEX_BODY.decode(),
                       "a-path-the-page-must-not-echo"):
            assert needle not in raw, "the refusal carried %r" % needle
        # The page is a CONSTANT: byte-equal to the module's, whatever was asked.
        # A shape scan alone passes a page that echoes a path with no secret in it.
        assert body == REFUSAL_PAGE.decode("utf-8"), "the refusal page is built from the request"

    planted = "<p>%s at %s</p>" % (gate.token, lan)
    assert gate.token in _secret_shapes(planted) and lan in _secret_shapes(planted), (
        "the scan is blind, so its silence above means nothing"
    )


def test_a_head_refusal_has_the_page_headers_and_no_body(key_home):
    gate = _gate(key_home)
    with _Serving("0.0.0.0", _gated_handler(gate)) as srv:
        raw = raw_request("HEAD", "127.0.0.1", srv.port, "/")
    assert status_of(raw) == 403
    assert raw.split("\r\n\r\n", 1)[1] == "", "a HEAD refusal carried a body"
