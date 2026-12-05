"""phonearrival -- the Tailscale guide's steps 5 and 6 turn green only when a
phone has really arrived (plan
docs/PLANS/done/ide-phone/2026-09-22-tsguide2-steps-turn-green-before-the-phone-ever-connects.md,
decisions D1, D4 and D7).

The defect this measures: the guide said "Done" for "Open this address on your
phone" and "Enter the phone key" the moment an address existed, with no phone
anywhere near the PC. The server now notes two times, in memory only, for the
life of the process:

* the first request from ANOTHER DEVICE (step 5, "your phone reached this PC"),
  admitted or not;
* the first request from another device that PASSED THE GATE, by key or by
  cookie (step 6, "your phone signed in").

No address, no key and no cookie is kept -- only the two times -- and only a
caller at this PC can read them.

Every request here goes over a real socket through the production mixin. A
phone cannot be summoned inside a test, so the requests that stand in for one
come in over loopback with the PEER ADDRESS replaced by a documentation address
(``192.0.2.x``, RFC 5737) at ``setup()`` -- after the kernel has accepted the
connection and before the mixin runs, which is exactly where production reads
it. The same-machine and loopback polarities are real sockets with real peers.
"""

import json
import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from test_phoneaccess_bind import (            # noqa: E402
    _Serving, _gated_handler, lan_ip, raw_get, status_of,
)

#: The stand-in phone. TEST-NET-1, so it can never be anybody's real device.
PHONE_IP = "192.0.2.10"


@pytest.fixture(autouse=True)
def _the_key_store_is_never_the_real_one(tmp_path, monkeypatch):
    """No test here reads or writes the key on the machine running it."""
    from server import phonekey

    home = tmp_path / "state"
    monkeypatch.setenv(phonekey.ENV_DIR, str(home))
    return home


def _record():
    from server.phonearrival import PhoneArrivals
    return PhoneArrivals()


def _armed_gate(record):
    from server.phoneaccess import PhoneAccessGate
    return PhoneAccessGate("0.0.0.0", arrivals=record)


def _as_seen_from(peer_ip, handler_cls):
    """``handler_cls`` with the kernel's peer address replaced by ``peer_ip``.

    ``BaseRequestHandler.__init__`` sets ``client_address`` and THEN calls
    ``setup()``, so this is the earliest point a test can stand in for a
    connection from elsewhere, and it is upstream of ``parse_request`` where
    the gate reads it.
    """
    class _Elsewhere(handler_cls):
        def setup(self):
            super().setup()
            self.client_address = (peer_ip, 50123)
    return _Elsewhere


def _seen(record):
    snap = record.snapshot()
    return snap["reached_at"], snap["signed_in_at"]


# ------------------------------------------------------ D1: what gets noted


def test_a_request_from_this_pc_records_nothing():
    """Loopback is the PC itself, admitted or refused. The positive control at
    the end is the SAME record on the SAME gate, so a record that never noted
    anything cannot pass this test."""
    record = _record()
    gate = _armed_gate(record)
    with _Serving("0.0.0.0", _gated_handler(gate)) as srv:
        assert status_of(raw_get("127.0.0.1", srv.port, "/")) == 403
        assert status_of(raw_get("127.0.0.1", srv.port, "/?k=%s" % gate.token)) == 200
    assert _seen(record) == (None, None), "a request from this PC was noted as a phone"

    with _Serving("0.0.0.0", _as_seen_from(PHONE_IP, _gated_handler(gate))) as srv:
        assert status_of(raw_get("127.0.0.1", srv.port, "/?k=%s" % gate.token)) == 200
    reached, signed_in = _seen(record)
    assert reached is not None and signed_in is not None, (
        "the control failed: a request from another device noted nothing, so "
        "the empty record above measured nothing"
    )


def test_this_pc_on_its_own_wifi_address_is_not_a_phone():
    """Opening the phone address in the PC's own browser is not a phone
    arriving. A real socket: this machine's wifi address to itself, where the
    peer and the address it reached are the same address."""
    address = lan_ip()
    assert address and not address.startswith("127."), (
        "this machine reports %r as its wifi address, so this cannot be measured" % address
    )
    record = _record()
    gate = _armed_gate(record)
    with _Serving("0.0.0.0", _gated_handler(gate)) as srv:
        assert status_of(raw_get(address, srv.port, "/?k=%s" % gate.token)) == 200
    assert _seen(record) == (None, None), (
        "the PC reaching itself on its wifi address turned the phone steps green"
    )


def test_a_request_from_this_pcs_own_wifi_address_records_nothing():
    """Ruling 4 (2026-09-22): an address that belongs to this PC is not a
    remote device, WHEREVER the connection arrived. The peer here is this PC's
    own wifi address and the connection came in on loopback, so a rule that only
    compared the peer with the address it reached would count it. The SAME gate
    then sees a different address, which must record: both polarities."""
    address = lan_ip()
    assert address and not address.startswith("127."), (
        "this machine reports %r as its wifi address, so this cannot be measured" % address
    )
    record = _record()
    gate = _armed_gate(record)
    with _Serving("0.0.0.0", _as_seen_from(address, _gated_handler(gate))) as srv:
        assert status_of(raw_get("127.0.0.1", srv.port, "/")) == 403
        assert status_of(raw_get("127.0.0.1", srv.port, "/?k=%s" % gate.token)) == 200
    assert _seen(record) == (None, None), (
        "a request from this PC's own wifi address was noted as another device"
    )

    with _Serving("0.0.0.0", _as_seen_from(PHONE_IP, _gated_handler(gate))) as srv:
        assert status_of(raw_get("127.0.0.1", srv.port, "/?k=%s" % gate.token)) == 200
    reached, signed_in = _seen(record)
    assert reached is not None and signed_in is not None, (
        "the control failed: a different address noted nothing"
    )


def test_this_pcs_own_tailscale_address_records_nothing(tmp_path):
    """Ruling 4: the Tailscale address the server computed for its own
    "from anywhere" link is this PC too. The PhoneMode reads its status once,
    as the guide does, and its gate then refuses to count that address -- and
    still counts a different one."""
    from server.phonemode import PhoneMode
    from server.phonekey import PhoneKeyStore
    from test_phonemode import _base_handler

    own_tailscale = _fake_detect()["address"]
    record = _record()
    mode = PhoneMode(_base_handler(), port=0, detect=_fake_detect,
                     key_store=PhoneKeyStore(tmp_path / "keys"), arrivals=record)
    try:
        assert mode.turn_on()["ok"] is True
        assert own_tailscale in mode.state(loopback=True)["tailscale"]["address"]
        gate = mode._gate
        with _Serving("0.0.0.0", _as_seen_from(own_tailscale, _gated_handler(gate))) as srv:
            assert status_of(raw_get("127.0.0.1", srv.port, "/?k=%s" % gate.token)) == 200
        assert _seen(record) == (None, None), (
            "this PC's own Tailscale address was noted as another device"
        )
        with _Serving("0.0.0.0", _as_seen_from("100.64.0.7", _gated_handler(gate))) as srv:
            assert status_of(raw_get("127.0.0.1", srv.port, "/?k=%s" % gate.token)) == 200
        reached, signed_in = _seen(record)
        assert reached is not None and signed_in is not None, (
            "the control failed: a different Tailscale address noted nothing"
        )
    finally:
        mode.turn_off()


def test_a_phone_that_reaches_the_pc_without_the_key_records_step_5_only():
    record = _record()
    gate = _armed_gate(record)
    with _Serving("0.0.0.0", _as_seen_from(PHONE_IP, _gated_handler(gate))) as srv:
        assert status_of(raw_get("127.0.0.1", srv.port, "/")) == 403
    reached, signed_in = _seen(record)
    assert reached is not None, "a phone that reached the PC and was refused was not noted"
    assert signed_in is None, "a REFUSED phone was noted as signed in"


def test_a_phone_that_passes_the_gate_with_the_key_records_step_6():
    record = _record()
    gate = _armed_gate(record)
    with _Serving("0.0.0.0", _as_seen_from(PHONE_IP, _gated_handler(gate))) as srv:
        assert status_of(raw_get("127.0.0.1", srv.port, "/?k=%s" % gate.token)) == 200
    reached, signed_in = _seen(record)
    assert reached is not None and signed_in is not None


def test_a_phone_arriving_on_its_saved_cookie_counts_like_a_fresh_scan():
    """D7: a bookmark or a saved sign-in is a phone signing in, exactly like
    scanning the code again."""
    from server.phoneaccess import SESSION_COOKIE_NAME

    record = _record()
    gate = _armed_gate(record)
    cookie = {"Cookie": "%s=%s" % (SESSION_COOKIE_NAME, gate.session)}
    with _Serving("0.0.0.0", _as_seen_from(PHONE_IP, _gated_handler(gate))) as srv:
        assert status_of(raw_get("127.0.0.1", srv.port, "/", headers=cookie)) == 200
    reached, signed_in = _seen(record)
    assert reached is not None and signed_in is not None, (
        "a phone that came back on its cookie was not counted as signed in"
    )


def test_the_first_arrival_is_the_one_kept():
    from server.phonearrival import PhoneArrivals

    now = [1000.0]
    record = PhoneArrivals(clock=lambda: now[0])
    record.note(PHONE_IP, "192.0.2.1", signed_in=False)
    now[0] = 2000.0
    record.note(PHONE_IP, "192.0.2.1", signed_in=True)
    now[0] = 3000.0
    record.note(PHONE_IP, "192.0.2.1", signed_in=True)
    assert _seen(record) == (1000000, 2000000), (
        "the record did not keep the FIRST arrival and the FIRST sign-in, in ms"
    )


@pytest.mark.parametrize("peer, local, counts", [
    ("127.0.0.1", "127.0.0.1", False),
    ("127.0.0.5", "127.0.0.1", False),
    ("::1", "::1", False),
    ("::ffff:127.0.0.1", "::ffff:127.0.0.1", False),
    ("192.168.1.20", "192.168.1.20", False),       # this PC, on its own wifi address
    ("100.101.102.103", "100.101.102.103", False),  # this PC, on its own Tailscale address
    ("not-an-address", "127.0.0.1", False),         # unparseable: never a claim of done
    ("", "127.0.0.1", False),
    ("192.168.1.21", "", False),                    # where it arrived is unknown: silence
    ("0.0.0.0", "192.168.1.20", False),
    ("192.168.1.21", "192.168.1.20", True),         # a phone on the wifi
    ("100.64.0.7", "100.101.102.103", True),        # a phone over Tailscale
    ("::ffff:192.168.1.21", "::ffff:192.168.1.20", True),
    # Ruling 4: every address this PC is known by, not only the one reached.
    ("192.168.1.20", ("127.0.0.1", "192.168.1.20"), False),        # own wifi, over loopback
    ("100.101.102.103", ("192.168.1.20", "100.101.102.103"), False),  # own Tailscale
    ("192.168.1.21", ("127.0.0.1", "192.168.1.20", "100.101.102.103"), True),
    ("192.168.1.21", (), False),                                   # nothing known: silence
])
def test_who_counts_as_another_device(peer, local, counts):
    from server.phonearrival import is_another_device
    assert is_another_device(peer, local) is counts, (peer, local)


def test_a_record_that_cannot_read_its_peer_never_breaks_the_gate():
    """The note is a side effect of the gate and must never become its
    failure: a broken peer answers the request exactly as before."""
    record = _record()
    gate = _armed_gate(record)

    class _NoPeer(_gated_handler(gate)):
        def setup(self):
            super().setup()
            self.client_address = None

    with _Serving("0.0.0.0", _NoPeer) as srv:
        assert status_of(raw_get("127.0.0.1", srv.port, "/")) == 403
        assert status_of(raw_get("127.0.0.1", srv.port, "/?k=%s" % gate.token)) == 200
    assert _seen(record) == (None, None)


# --------------------------------------- D1: nothing but two times is kept


def test_the_record_keeps_no_address_no_key_and_no_cookie(capsys):
    """Asserted on everything the record object holds and on everything the
    process printed while it noted a phone. The planted copy at the end proves
    the probe can see what it is looking for."""
    from server.phoneaccess import SESSION_COOKIE_NAME

    record = _record()
    gate = _armed_gate(record)
    cookie = {"Cookie": "%s=%s" % (SESSION_COOKIE_NAME, gate.session)}
    with _Serving("0.0.0.0", _as_seen_from(PHONE_IP, _gated_handler(gate))) as srv:
        raw_get("127.0.0.1", srv.port, "/?k=%s" % gate.token)
        raw_get("127.0.0.1", srv.port, "/", headers=cookie)
    held = repr(vars(record)) + repr(record.snapshot())
    printed = capsys.readouterr()
    for needle in (PHONE_IP, gate.token, gate.session):
        assert needle not in held, "the record holds %r" % needle
        assert needle not in printed.out + printed.err, "the record printed %r" % needle
    assert all(v is None or isinstance(v, int) for v in record.snapshot().values())

    planted = repr({"peer": PHONE_IP, "key": gate.token})
    assert PHONE_IP in planted and gate.token in planted, "the probe is blind"


# ---------------------------------------- D1: only this PC can read the times


def _fake_detect():
    return {"installed": True, "ready": True, "name": "sample-pc.tail0000.ts.net",
            "address": "100.101.102.103", "source": "cli", "name_source": "cli"}


@pytest.fixture()
def seen_mode(tmp_path):
    """A PhoneMode on an ephemeral port whose record already holds both times."""
    from server.phonemode import PhoneMode
    from server.phonekey import PhoneKeyStore
    from test_phonemode import _base_handler

    record = _record()
    record.note(PHONE_IP, "192.0.2.1", signed_in=True)
    mode = PhoneMode(_base_handler(), port=0, detect=_fake_detect,
                     key_store=PhoneKeyStore(tmp_path / "keys"), arrivals=record)
    try:
        yield mode, record
    finally:
        mode.turn_off()


def test_only_a_caller_at_this_pc_is_handed_the_times(seen_mode):
    mode, record = seen_mode
    mode.turn_on()
    at_pc = mode.state(loopback=True)["phone_seen"]
    elsewhere = mode.state(loopback=False)["phone_seen"]
    assert at_pc == record.snapshot() and at_pc["reached_at"] and at_pc["signed_in_at"]
    # phonelink D6 added the third time, blank here like the other two.
    assert elsewhere == {"reached_at": None, "signed_in_at": None, "last_seen_at": None}, (
        "a caller not at this PC was handed the times"
    )


def test_the_status_route_hands_the_times_to_the_phone_as_to_this_pc(seen_mode):
    """phoneparity (2026-09-23): the status route answers every caller that got
    in with the same payload, times included. Until then it refused a caller
    that was not on this machine."""
    from server.routes.shared_state import state as shared_state
    from test_phonemode import _base_handler, _json

    mode, record = seen_mode
    mode.turn_on()
    previous = getattr(shared_state, "phone_mode", None)
    shared_state.phone_mode = mode
    try:
        with _Serving("0.0.0.0", _base_handler()) as ide:
            here = raw_get("127.0.0.1", ide.port, "/api/phonemode")
            away = raw_get(lan_ip(), ide.port, "/api/phonemode")
    finally:
        shared_state.phone_mode = previous
    assert status_of(here) == 200 and status_of(away) == 200
    assert _json(here)["phone_seen"] == record.snapshot()
    assert _json(away)["phone_seen"] == record.snapshot()


_TOKEN_SHAPE = re.compile(r"[A-Za-z0-9_\-]{20,}")
_IPV4_SHAPE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")


def _secret_shapes(text):
    return _TOKEN_SHAPE.findall(text) + _IPV4_SHAPE.findall(text)


def _leaf_strings(node):
    """Every string VALUE in a JSON-shaped object. Values, not keys: a key such
    as ``tailscale_what_it_is`` is a name this module chose, not data, and it is
    token-shaped by accident."""
    if isinstance(node, dict):
        return [s for v in node.values() for s in _leaf_strings(v)]
    if isinstance(node, (list, tuple)):
        return [s for v in node for s in _leaf_strings(v)]
    return [node] if isinstance(node, str) else []


def test_nothing_secret_rides_in_the_status_payload_beside_the_urls(seen_mode):
    """A shape scan of the payload this PC reads, with the three fields that
    carry the key BY DESIGN (loopback only, ruled long before this slice)
    blanked. The same scan over those fields is the positive control."""
    mode, _ = seen_mode
    mode.turn_on()
    payload = mode.state(loopback=True)
    by_design = {k: payload.pop(k) for k in ("wifi_url", "anywhere_url", "loop_url")}
    payload.pop("tailscale")   # this PC's own Tailscale name and address, shown to it by design
    scanned = json.dumps(payload)
    assert _leaf_strings(payload["phone_seen"]) == [], "the times came back as text"
    found = [hit for s in _leaf_strings(payload) for hit in _secret_shapes(s)]
    assert found == [], found
    assert PHONE_IP not in scanned
    assert mode.session not in json.dumps(by_design) + scanned, "the cookie is in the payload"

    control = _secret_shapes(by_design["wifi_url"])
    assert mode.key in control, "the scan cannot see a key, so its silence means nothing"
    assert PHONE_IP in _secret_shapes("peer " + PHONE_IP)


# --------------------------------------- D2: Reset key signs the phone out


def test_reset_key_forgets_the_sign_in_and_keeps_the_arrival(seen_mode):
    """After Reset key the phone is refused, so step 6 must stop saying it is
    signed in. Step 5 stays: the phone did reach this PC."""
    mode, record = seen_mode
    mode.turn_on()
    reached, signed_in = _seen(record)
    assert reached and signed_in
    assert mode.reset_key()["ok"] is True
    assert _seen(record) == (reached, None)


def test_the_gates_the_ide_builds_share_one_record_for_the_life_of_the_process():
    """Off and on again builds a NEW gate; the record lives in the process, so
    it must be the same object every gate reaches unless a test hands one in."""
    from server.phoneaccess import PhoneAccessGate
    from server.phonearrival import ARRIVALS

    assert PhoneAccessGate("0.0.0.0").arrivals is ARRIVALS
    assert PhoneAccessGate("0.0.0.0").arrivals is ARRIVALS
    mine = _record()
    assert PhoneAccessGate("0.0.0.0", arrivals=mine).arrivals is mine
