"""phonelink -- the phone address says "bookmark me", when it was made, and when
it changes (plan docs/PLANS/done/ide-phone/2026-09-22-phonelink-the-phone-address-
says-bookmark-me.md, D2-D7, and the SUPERVISOR addendum of 2026-09-22).

What is measured, both polarities each:

* D3 -- the key carries WHEN IT WAS MADE beside it (``phone-key.meta``), written
  by ``mint()``, surviving a restart; a key with no record, or a record that
  belongs to another key, reads "made before this was tracked" (None).
* D4 -- the address is stale when the name it was built from is not the live
  one, and stops being stale the moment a phone comes in by the NEW name.
* D6 -- "open now" is a last-seen time under ``OPEN_WINDOW_SEC`` old, noted
  only for an ADMITTED request from another device.
* D7 -- a new key changes the code's payload and refuses the old key.
* Addendum 2 -- the status route's refusal tells "this PC on another of its
  own addresses" apart from "a phone", and says nothing else.

No real key or machine name is used: every store is a temporary directory and
every name is a ``.invalid``-style fixture. The file name carries ``phonekey``
so the dispatch's check line (``-k "phonekey or phonemode or tailscale"``)
collects it.
"""

import json
import os
import socket
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from test_phoneaccess_bind import (            # noqa: E402
    _Serving, _gated_handler, lan_ip, raw_get, status_of,
)

PHONE_IP = "192.0.2.10"                         # TEST-NET-1: never a real device
NAME_A = "fixture-pc.tail0000.ts.net"
NAME_B = "renamed-pc.tail0000.ts.net"


@pytest.fixture(autouse=True)
def _the_key_store_is_never_the_real_one(tmp_path, monkeypatch):
    from server import phonekey
    monkeypatch.setenv(phonekey.ENV_DIR, str(tmp_path / "state"))


class _Clock:
    def __init__(self, at):
        self.at = float(at)

    def __call__(self):
        return self.at


def _store(tmp_path, clock=None):
    from server.phonekey import PhoneKeyStore
    return PhoneKeyStore(tmp_path / "keys", clock=clock or _Clock(1_800_000_000))


# ------------------------------------------------------ D3: minted_at


def test_phonekey_mint_records_when_the_key_was_made_and_a_restart_keeps_it(tmp_path):
    clock = _Clock(1_800_000_000.25)
    token = _store(tmp_path, clock).mint()
    again = _store(tmp_path, _Clock(1_900_000_000))        # a new process
    assert again.token() == token
    assert again.minted_at(token) == 1_800_000_000_250


def test_phonekey_a_key_with_no_record_reads_made_before_tracking(tmp_path):
    from server.phonekey import FILE_MODE
    store = _store(tmp_path)
    store.directory.mkdir(parents=True)
    old = "OlderKeyWrittenBeforeTracking0123"
    fd = os.open(str(store.path), os.O_WRONLY | os.O_CREAT, FILE_MODE)
    os.write(fd, old.encode("ascii"))
    os.close(fd)
    assert store.token() == old, "an older key file was not honoured"
    assert store.minted_at(old) is None
    assert not store.meta_path.exists(), "reading a key wrote a record it cannot vouch for"


def test_phonekey_a_record_for_another_key_is_not_believed(tmp_path):
    store = _store(tmp_path)
    first = store.mint()
    assert store.minted_at(first) is not None
    store._write("HandPlacedReplacementKey0123456")     # the key changed underneath
    assert store.minted_at("HandPlacedReplacementKey0123456") is None
    assert store.minted_at(first) is not None, "the control: the record itself is readable"


def test_phonekey_a_new_key_gets_a_new_time_and_forgets_the_old_address(tmp_path):
    clock = _Clock(1_800_000_000)
    store = _store(tmp_path, clock)
    first = store.mint()
    store.write_meta(first, {"minted_at": 1_800_000_000_000, "address_for": "x" * 32,
                             "address_made_at": 1_800_000_000_000})
    clock.at = 1_800_000_500
    second = store.mint()
    meta = store.read_meta(second)
    assert meta["minted_at"] == 1_800_000_500_000
    assert "address_for" not in meta and "address_made_at" not in meta


def test_phonekey_the_record_never_holds_the_key_or_the_name(tmp_path):
    from server.phonelink import address_facts
    store = _store(tmp_path)
    token = store.mint()
    address_facts(store, token, NAME_A, "", 1_800_000_000_000)
    raw = store.meta_path.read_text(encoding="ascii")
    assert token not in raw and NAME_A not in raw and "fixture-pc" not in raw, raw
    assert json.loads(raw)["address_for"], "the control: the record did note the address"
    if os.name != "nt":
        assert (os.stat(store.meta_path).st_mode & 0o777) == 0o600


def test_phonekey_a_broken_record_is_ignored_never_raised(tmp_path):
    store = _store(tmp_path)
    token = store.mint()
    store.meta_path.write_bytes(b"\xff\xfe not json")
    assert store.minted_at(token) is None
    store.meta_path.write_bytes(b"[1, 2, 3]")
    assert store.read_meta(token) == {}


# ------------------------------------------------------ D4: a stale address


def test_phonekey_address_first_seen_is_current_and_made_now(tmp_path):
    from server.phonelink import address_facts
    store = _store(tmp_path)
    token = store.mint()
    facts = address_facts(store, token, NAME_A, "", 1_800_000_100_000)
    assert facts == {"key_made_at": 1_800_000_000_000,
                     "address_made_at": 1_800_000_100_000, "address_changed": False}
    later = address_facts(store, token, NAME_A, "", 1_800_000_900_000)
    assert later["address_made_at"] == 1_800_000_100_000, "the time moved without a change"


def test_phonekey_a_renamed_computer_is_caught_and_cleared_by_the_phone(tmp_path):
    from server.phonelink import address_facts
    store = _store(tmp_path)
    token = store.mint()
    address_facts(store, token, NAME_A, "", 1_800_000_100_000)
    renamed = address_facts(store, token, NAME_B, "", 1_800_000_200_000)
    assert renamed["address_changed"] is True
    assert renamed["address_made_at"] == 1_800_000_200_000
    # A phone arriving by the OLD name does not clear it.
    still = address_facts(store, token, NAME_B, NAME_A, 1_800_000_300_000)
    assert still["address_changed"] is True
    assert still["address_made_at"] == 1_800_000_200_000
    # A phone arriving by the NEW name does, and the record survives a restart.
    cleared = address_facts(store, token, NAME_B, NAME_B, 1_800_000_400_000)
    assert cleared["address_changed"] is False
    assert cleared["address_made_at"] == 1_800_000_200_000
    fresh = address_facts(_store(tmp_path), token, NAME_B, "", 1_800_000_500_000)
    assert fresh["address_changed"] is False


def test_phonekey_a_name_changed_back_is_no_longer_stale(tmp_path):
    from server.phonelink import address_facts
    store = _store(tmp_path)
    token = store.mint()
    address_facts(store, token, NAME_A, "", 1_800_000_100_000)
    assert address_facts(store, token, NAME_B, "", 1_800_000_200_000)["address_changed"]
    back = address_facts(store, token, NAME_A, "", 1_800_000_300_000)
    assert back == {"key_made_at": 1_800_000_000_000,
                    "address_made_at": 1_800_000_100_000, "address_changed": False}


def test_phonekey_an_untracked_key_says_so_instead_of_inventing_a_time(tmp_path):
    from server.phonelink import address_facts
    store = _store(tmp_path)
    store._write("OlderKeyWrittenBeforeTracking0123")
    facts = address_facts(store, "OlderKeyWrittenBeforeTracking0123", NAME_A, "",
                          1_800_000_100_000)
    assert facts == {"key_made_at": None, "address_made_at": None, "address_changed": False}


def test_phonekey_no_address_means_no_claim(tmp_path):
    from server.phonelink import address_facts
    store = _store(tmp_path)
    token = store.mint()
    assert address_facts(store, token, "", "", 1)["address_changed"] is False
    assert not store.read_meta(token).get("address_for")


# ------------------------------------------------------ D6: open now


def test_phonekey_last_seen_is_noted_only_for_an_admitted_other_device():
    from server.phonearrival import PhoneArrivals
    clock = _Clock(1_800_000_000)
    record = PhoneArrivals(clock=clock)
    record.note(PHONE_IP, "192.0.2.1", signed_in=False)
    assert record.snapshot()["last_seen_at"] is None, "a refused request counted as open"
    record.note("127.0.0.1", "192.0.2.1", signed_in=True)
    record.note("192.0.2.1", "192.0.2.1", signed_in=True)
    assert record.snapshot()["last_seen_at"] is None, "this PC counted as the phone"
    record.note(PHONE_IP, "192.0.2.1", signed_in=True)
    assert record.snapshot()["last_seen_at"] == 1_800_000_000_000
    clock.at += 30
    record.note(PHONE_IP, "192.0.2.1", signed_in=True)
    assert record.snapshot()["last_seen_at"] == 1_800_000_030_000, "last seen did not move"
    record.forget_sign_in()
    assert record.snapshot()["last_seen_at"] is None, "a new key left the old phone open"


def test_phonekey_open_now_is_a_fresh_last_seen_and_nothing_else():
    from server.phonelink import OPEN_WINDOW_SEC, link_state
    now = 1_800_000_000_000
    facts = {"key_made_at": None, "address_made_at": None, "address_changed": False}
    fresh = link_state({"last_seen_at": now - 5_000, "signed_in_at": now - 60_000}, facts, now)
    stale = link_state({"last_seen_at": now - (OPEN_WINDOW_SEC + 5) * 1000,
                        "signed_in_at": now - 600_000}, facts, now)
    never = link_state({"last_seen_at": None, "signed_in_at": None}, facts, now)
    assert fresh["open_now"] is True
    assert stale["open_now"] is False
    assert never["open_now"] is False
    assert fresh["signed_in_until"] == now - 5_000 + 30 * 24 * 3600 * 1000
    assert never["signed_in_until"] is None


def _fake_detect(name=NAME_A):
    def detect():
        return {"installed": True, "ready": True, "name": name,
                "address": "100.101.102.103", "source": "cli", "name_source": "cli"}
    return detect


@pytest.fixture()
def link_mode(tmp_path):
    from server.phonearrival import PhoneArrivals
    from server.phonekey import PhoneKeyStore
    from server.phonemode import PhoneMode
    from test_phonemode import _base_handler

    made = []

    def build(record=None, detect=None):
        record = record or PhoneArrivals()
        mode = PhoneMode(_base_handler(), port=0, detect=detect or _fake_detect(),
                         key_store=PhoneKeyStore(tmp_path / "keys"), arrivals=record)
        made.append(mode)
        return mode, record
    try:
        yield build
    finally:
        for mode in made:
            mode.turn_off()


def test_phonemode_state_says_open_only_while_the_phone_is_fresh(link_mode):
    from server.phonearrival import PhoneArrivals
    mode, record = link_mode(PhoneArrivals(clock=time.time))
    mode.turn_on()
    record.note(PHONE_IP, "192.0.2.1", signed_in=True)
    assert mode.state(loopback=True)["phone_link"]["open_now"] is True

    old, old_record = link_mode(PhoneArrivals(clock=lambda: time.time() - 120))
    old.turn_on()
    old_record.note(PHONE_IP, "192.0.2.1", signed_in=True)
    link = old.state(loopback=True)["phone_link"]
    assert link["open_now"] is False and link["address_changed"] is False

    never, _ = link_mode()
    never.turn_on()
    assert never.state(loopback=True)["phone_link"]["open_now"] is False


def test_phonemode_a_caller_elsewhere_gets_no_link_facts(link_mode):
    from server.phonelink import NOT_LINKED
    mode, record = link_mode()
    mode.turn_on()
    record.note(PHONE_IP, "192.0.2.1", signed_in=True)
    state = mode.state(loopback=False)
    assert state["phone_link"] == NOT_LINKED
    assert state["phone_seen"]["last_seen_at"] is None
    assert mode.state(loopback=True)["phone_link"]["address_made_at"], "the control"


def test_phonemode_a_renamed_computer_turns_the_address_stale(link_mode, tmp_path):
    names = {"now": NAME_A}
    mode, _ = link_mode(detect=lambda: _fake_detect(names["now"])())
    mode.turn_on()
    assert mode.state(loopback=True)["phone_link"]["address_changed"] is False
    names["now"] = NAME_B
    assert mode.state(loopback=True)["phone_link"]["address_changed"] is True


# ------------------------------------------------------ D4 by the phone's Host


def _get_with_host(port, host_header, path="/", headers=None):
    sock = socket.create_connection(("127.0.0.1", port), timeout=6)
    try:
        req = "GET %s HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n" % (path, host_header)
        for key, value in (headers or {}).items():
            req += "%s: %s\r\n" % (key, value)
        sock.sendall((req + "\r\n").encode("ascii"))
        out = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            out += chunk
        return out.decode("latin-1")
    finally:
        sock.close()


def _as_seen_from(peer_ip, handler_cls):
    class _Elsewhere(handler_cls):
        def setup(self):
            super().setup()
            self.client_address = (peer_ip, 50123)
    return _Elsewhere


def test_phonekey_a_phone_arriving_by_the_current_name_is_noted_and_no_other(tmp_path, monkeypatch):
    from server import origin_guard
    from server.phoneaccess import PhoneAccessGate
    from server.phonearrival import PhoneArrivals
    from server.phonelink import remember_own_name

    # Since the Host check (httpgate, 2026-09-27) a NAME reaches the gate only
    # when origin_guard vouches for it on the interface the request arrived on.
    # These requests stand in for ones arriving on the Tailscale interface,
    # where both names are vouched, so note_host's own comparison is what is
    # tested here -- the Host check itself is test_httpgate's.
    monkeypatch.setattr(origin_guard, "names_answered_on",
                        lambda local: frozenset([NAME_A, NAME_B]))
    gate = PhoneAccessGate("0.0.0.0", arrivals=PhoneArrivals())
    remember_own_name(gate, NAME_B)
    with _Serving("0.0.0.0", _as_seen_from(PHONE_IP, _gated_handler(gate))) as srv:
        first = _get_with_host(srv.port, "%s:%d" % (NAME_A, srv.port), "/?k=%s" % gate.token)
        assert status_of(first) != 403, "the old-name request never reached the gate"
        assert getattr(gate, "came_by_name", "") == "", "the old name counted"
        _get_with_host(srv.port, "%s:%d" % (NAME_B.upper(), srv.port), "/")   # refused: no key
        assert getattr(gate, "came_by_name", "") == "", "a refused request counted"
        _get_with_host(srv.port, "%s.:%d" % (NAME_B.upper(), srv.port), "/?k=%s" % gate.token)
    assert gate.came_by_name == NAME_B


# ------------------------------------------------------ D7: a new key


def test_phonemode_a_new_key_changes_the_code_and_refuses_the_old_one(link_mode):
    mode, _ = link_mode()
    mode.turn_on()
    old_key = mode.key
    old_code = mode.qr_for("anywhere")
    before = mode.state(loopback=True)["phone_link"]
    time.sleep(0.01)
    assert mode.reset_key()["ok"] is True
    new_code = mode.qr_for("anywhere")
    after = mode.state(loopback=True)["phone_link"]
    if old_code is not None:        # the drawing library is installed here
        assert old_code != new_code and old_key not in new_code
    assert mode.key != old_key
    assert mode._gate.authorize("/?k=%s" % old_key)[0] is False, "the old key still opens"
    assert mode._gate.authorize("/?k=%s" % mode.key)[0] is True
    assert after["key_made_at"] and after["key_made_at"] >= before["key_made_at"]
    assert after["address_made_at"] >= before["address_made_at"]


def test_phonemode_the_button_says_make_a_new_key():
    from server.phonemode import UI_TEXT
    assert UI_TEXT["reset_key_label"] == "Make a new key"


def test_phonemode_the_guide_switch_falls_back_to_the_ruled_words():
    """Step 3's switch (addendum 3) paints the status's ``text``; its fallback
    words are pinned here to ``UI_TEXT`` so the two copies cannot drift."""
    from server.phonemode import UI_TEXT
    src = (Path(__file__).resolve().parent.parent / "js" / "components" / "settings"
           / "settings-tailscale-switch.js").read_text(encoding="utf-8")
    for js_key, ruled_key in (("on", "turn_on_label"), ("off", "turn_off_label"),
                              ("busy", "busy_label")):
        assert "%s: '%s'" % (js_key, UI_TEXT[ruled_key]) in src, ruled_key


# ------------------------------------------------------ addendum 2: this PC elsewhere


def test_phonemode_the_phone_and_this_pc_elsewhere_both_read_the_status(link_mode):
    """phoneparity (2026-09-23): there is no refusal left to tell them apart --
    this PC on its own wifi address and a phone both read the real status."""
    from server.routes.shared_state import state as shared_state
    from test_phonemode import _base_handler, _json

    mode, _ = link_mode()
    mode.turn_on()
    previous = getattr(shared_state, "phone_mode", None)
    shared_state.phone_mode = mode
    try:
        with _Serving("0.0.0.0", _base_handler()) as ide:
            own = raw_get(lan_ip(), ide.port, "/api/phonemode")
        with _Serving("0.0.0.0", _as_seen_from(PHONE_IP, _base_handler())) as ide:
            phone = raw_get("127.0.0.1", ide.port, "/api/phonemode")
    finally:
        shared_state.phone_mode = previous
    assert status_of(own) == 200 and status_of(phone) == 200
    for body in (_json(own), _json(phone)):
        assert body["on"] is True and "phone_link" in body, body


def test_phonekey_no_key_or_name_reaches_the_test_output(link_mode, capsys):
    mode, record = link_mode()
    mode.turn_on()
    record.note(PHONE_IP, "192.0.2.1", signed_in=True)
    mode.state(loopback=True)
    mode.reset_key()
    printed = capsys.readouterr()
    for needle in (mode.key, NAME_A):
        assert needle not in printed.out + printed.err
