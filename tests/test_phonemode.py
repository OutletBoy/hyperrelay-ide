"""phonemode -- the switch in the IDE, the code you point a camera at, and OFF.

Contract under test (plan
docs/PLANS/done/away-from-home/2026-09-15-phonemode-turn-on-phone-mode-from-inside-the-ide-and-scan-a-code.md
section 4, "Done-tests"):

* OFF is the default and the wifi address REFUSES;
* ON answers on the wifi address, refuses a caller without the key, accepts one
  with it, and the key is never in the served bytes;
* **OFF again refuses the wifi address WITHIN ONE SECOND** -- the one failure
  that matters most is a switch that says off and is not, so this is measured
  over a real socket and never by reading a flag. A cookie that worked a moment
  ago used to stop working too; since tsguide-2 (D5, by ruling) it SURVIVES
  off/on and dies only on Reset key -- both arms measured below;
* the code endpoint answers 404 when OFF, 403 from anywhere that is not this
  machine, and an SVG carrying the URL when ON from this machine -- both
  polarities (ADR-072);
* Tailscale detection has three branches and each is driven here;
* no string this slice renders uses a word the person cannot be expected to know.

Every network assertion is MEASURED against a real socket on a real EPHEMERAL
port. Nothing here binds 8080: a test that needs the IDE's own port free
produces a red that means "your IDE is running" and looks exactly like a red
that means "the code is broken" (the ``serverport`` foot-gun).
"""

import http.server
import re
import socket
import sys
import time
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# The helpers are the phoneaccess suite's, deliberately reused rather than
# re-written: the two slices measure the same socket, and a second copy of
# ``raw_get`` would drift away from the first one silently.
from test_phoneaccess_bind import (            # noqa: E402
    lan_ip, raw_get, raw_request, refused, served_headers, status_of,
)

from server.phoneaccess import PhoneAccessMixin, TOKEN_QUERY_KEY   # noqa: E402

# >>> IMPORTED HERE, AT MODULE IMPORT, AND NEVER INSIDE A REQUEST HANDLER. <<<
#
# ``server.routes`` is a 65-module package. Imported inside ``do_GET`` it is
# paid on the SERVING THREAD, the first time any test opens a socket -- while
# that test's own socket is already counting against ``raw_get``'s fixed 6s
# timeout. Measured on this machine: 8.99s with no compiled bytecode on disk,
# 3.89s with it. So a tree that has never run this suite -- a fresh clone, a
# new worktree, any CI leg with a cold cache -- saw the first socket test time
# out, deterministically 3 for 3, and the red said
# "test_turning_it_on_answers_on_the_wifi_address", which reads exactly like
# the feature being broken.
#
# Paid here it is paid during collection, before any clock starts, and no
# measurement in this file straddles it. The cause is fixed rather than the
# timeout raised: a padded timeout leaves the same red one loaded machine
# away, and the next one would read as a flake and be rerun.
from server.routes import dispatch_get, dispatch_post   # noqa: E402


# ---------------------------------------------------------------- helpers


INDEX_BODY = b"<html>the IDE</html>"


def _base_handler():
    """A handler shaped like production: the mixin FIRST, a SimpleHTTP base
    second, and the real ``/api/phonemode`` route module wired into do_GET /
    do_POST exactly as ``server/routes/__init__.py`` wires it.

    Production is ``RelayHandler``. It is not imported here, but the reason
    changed on 2026-09-16 and the old one is worth not repeating: server.py's
    module body used to call ``serve_forever()``, so loading the file started
    an IDE. It no longer does anything at all on load (serverbody) -- the
    remaining reason is simply that ``RelayHandler`` is only ever reached as
    ``server.py``'s own module attribute, and building the MRO here keeps this
    file independent of that. This is the same MRO and the same dispatch, and
    the routes it serves are the REAL ones -- a stub answering 200 to
    everything would hide every refusal this file exists to measure.
    """

    class _Handler(PhoneAccessMixin, http.server.SimpleHTTPRequestHandler):
        phoneaccess_gate = None

        def _dispatch(self, verb):
            # The REAL dispatcher, not the route module directly: the prefix
            # tables are where a route goes missing (a row in one table and not
            # the other, or a broader row above this one swallowing it), and a
            # test that called the module by hand would pass through every one
            # of those defects.
            return dispatch_get(self) if verb == "GET" else dispatch_post(self)

        def do_GET(self):
            if self._dispatch("GET"):
                return
            if self.path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(INDEX_BODY)))
                self.end_headers()
                self.wfile.write(INDEX_BODY)
                return
            self.send_error(404, "Not Found")

        def do_POST(self):
            if self._dispatch("POST"):
                return
            self.send_error(404, "Not Found")

        def log_message(self, *args):
            pass

    return _Handler


def _address_is_free(port):
    """True when NOTHING holds ``0.0.0.0:port`` -- asked of the kernel, by
    trying to take the address.

    This is the instrument the one-second test needs, and it exists because the
    obvious one does not work on this machine. ``refused()`` reports "nothing
    answered", which is the right SAFETY answer but is reached by TIMING OUT:
    measured here on 2026-09-15, a connection to a closed port is silently
    dropped on both the wifi address AND loopback, so the probe always takes
    its full timeout and a "within one second" assertion would be measuring the
    probe rather than the door.

    Binding is immediate in both directions, and it is not a flag read: a
    listening socket makes its address unavailable (``PhoneMode`` leaves
    ``SO_REUSEADDR`` off precisely so that stays true), so a bind that SUCCEEDS
    is the kernel saying the listener is gone. The negative control is in the
    test itself -- the same probe must fail while phone mode is on.
    """
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def _held_port():
    """A port on 0.0.0.0 that something else is already holding, and the socket
    holding it. Ephemeral, so this never collides with the IDE's own 8080."""
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    holder.bind(("0.0.0.0", 0))
    holder.listen(1)
    return holder.getsockname()[1], holder


@pytest.fixture(autouse=True)
def key_home(tmp_path, monkeypatch):
    """>>> NO TEST IN THIS FILE TOUCHES THE KEY ON THIS MACHINE. <<<

    Since ``phonemode-bookmark`` the key is a real file on a real per-user path
    (``server/phonekey.py``). The person running this suite has that key in
    their phone's bookmark, and this file contains tests that RESET it. Autouse,
    so a test added later cannot forget to ask for it.
    """
    from server import phonekey

    home = tmp_path / "state"
    monkeypatch.setenv(phonekey.ENV_DIR, str(home))
    return home


@pytest.fixture()
def phone_mode(key_home):
    """A PhoneMode on an EPHEMERAL port, always left off."""
    from server.phonemode import PhoneMode
    mode = PhoneMode(_base_handler(), port=0)
    try:
        yield mode
    finally:
        mode.turn_off()


@pytest.fixture()
def wired(phone_mode):
    """``phone_mode`` reachable from the route module the way server.py wires
    it -- through the shared-state singleton, restored afterwards."""
    from server.routes.shared_state import state
    previous = getattr(state, "phone_mode", None)
    state.phone_mode = phone_mode
    try:
        yield phone_mode
    finally:
        state.phone_mode = previous


def _lan():
    address = lan_ip()
    assert address and not address.startswith("127."), (
        "this machine reports %r as its wifi address, so nothing about reaching "
        "it from the wifi can be measured. That is a FAILURE, not a skip." % (address,)
    )
    return address


# --------------------------------------------- 1. the switch, over a socket


def test_phone_mode_is_off_by_default_and_holds_no_address(phone_mode):
    """OFF is the default, and it is exactly today's local-only IDE."""
    assert phone_mode.is_on is False
    assert phone_mode.port is None, "a switch that is off is not holding an address"


def test_turning_it_on_answers_on_the_wifi_address(phone_mode):
    result = phone_mode.turn_on()
    assert result["ok"] is True, result
    assert phone_mode.is_on is True
    served = raw_get(_lan(), phone_mode.port, "/?%s=%s" % (TOKEN_QUERY_KEY, phone_mode.key))
    assert status_of(served) == 200, served[:200]


def test_the_wifi_address_refuses_a_visitor_who_does_not_carry_the_key(phone_mode):
    phone_mode.turn_on()
    served = raw_get(_lan(), phone_mode.port, "/")
    assert status_of(served) == 403, served[:200]


def test_the_key_is_never_in_the_bytes_the_second_listener_serves(phone_mode):
    """The phoneaccess rule, re-measured on the listener this slice opens."""
    phone_mode.turn_on()
    key = phone_mode.key
    for path in ("/", "/?%s=%s" % (TOKEN_QUERY_KEY, key), "/does-not-exist"):
        served = raw_get(_lan(), phone_mode.port, path)
        assert key not in served, "the key came back in the bytes served for %r" % path


def test_turning_it_off_closes_the_wifi_address_within_one_second(phone_mode):
    """>>> THE ONE FAILURE THAT MATTERS MOST: a switch that says OFF and is not.

    Proven over a real socket, never by reading a flag: a person who believes
    phone mode is off while the door is open has been actively misled by the
    thing that was supposed to protect them, and they will never find out on
    their own.
    """
    phone_mode.turn_on()
    lan, port = _lan(), phone_mode.port

    # Polarity 1 -- the door is open on the wifi address RIGHT NOW, and the
    # probe about to be used can see that it is.
    assert status_of(raw_get(lan, port, "/?%s=%s" % (TOKEN_QUERY_KEY, phone_mode.key))) == 200
    assert not _address_is_free(port), (
        "the bind probe says the address is free while phone mode is ON, so it "
        "is not sensitive to the thing this test measures"
    )

    # Polarity 2 -- and it is shut, inside the budget. See ``_address_is_free``
    # for why the clock runs on a bind and not on a connect.
    start = time.monotonic()
    phone_mode.turn_off()
    closed = _address_is_free(port)
    elapsed = time.monotonic() - start

    assert closed, "the wifi address is still held after the switch says off"
    assert phone_mode.is_on is False
    assert elapsed < 1.0, "the door took %.2fs to close; the contract is one second" % elapsed

    # And end to end, untimed: nothing answers the phone at that address.
    assert refused(lan, port, timeout=3.0), (
        "the wifi address still answers a connection after the switch says off"
    )


def test_a_cookie_that_worked_a_moment_ago_still_works_after_off_and_on_until_reset(phone_mode):
    """>>> THIS CONTRACT WAS REVERSED ON 2026-09-22, BY RULING (tsguide-2, D5). <<<

    It was ``test_a_cookie_that_worked_a_moment_ago_stops_working_after_off``:
    OFF minted a fresh session at the next ON, so a phone holding only its
    cookie was locked out and had to rescan. The LA: *"the user should still be
    able to simply turn on phone mode and go to his bookmarked page of the IDE
    without needing to scan the QR code again."* With phone mode off the
    listener is closed, so nothing is reachable anyway; the session is now
    derived from the key.

    What did NOT change is asserted in the same test so neither half can be
    satisfied by breaking the other: OFF still closes the door and drops the
    gate, and Reset key still kills the cookie on the next request.
    """
    from server.phoneaccess import SESSION_COOKIE_NAME

    phone_mode.turn_on()
    lan = _lan()
    first = raw_get(lan, phone_mode.port, "/?%s=%s" % (TOKEN_QUERY_KEY, phone_mode.key))
    assert status_of(first) == 200
    cookie = {"Cookie": "%s=%s" % (SESSION_COOKIE_NAME, phone_mode.session)}
    assert status_of(raw_get(lan, phone_mode.port, "/", headers=cookie)) == 200

    phone_mode.turn_off()
    assert phone_mode.key is None, "the gate survived the switch being turned off"

    phone_mode.turn_on()
    served = raw_get(lan, phone_mode.port, "/", headers=cookie)
    assert status_of(served) == 200, (
        "the phone's saved sign-in died when phone mode went off and on, so the "
        "person has to scan the code again"
    )

    assert phone_mode.reset_key()["ok"] is True
    assert status_of(raw_get(lan, phone_mode.port, "/", headers=cookie)) == 403, (
        "a cookie from before Reset key still opens the IDE"
    )


def test_turning_it_on_again_keeps_the_key_the_phone_bookmarked(phone_mode):
    """>>> THIS CONTRACT WAS REVERSED ON 2026-09-16, DELIBERATELY. <<<

    It was ``test_turning_it_on_again_mints_a_different_key``, and that test
    passed for a fortnight while describing a defect. The old key rotation was
    never a decision: it fell out of the key being born in
    ``PhoneAccessGate.__init__``, so every flick of the switch silently locked
    out the phone that had already been set up -- the same failure as the key
    dying at a restart, in different clothes.

    The two acts are now separate, and the separation is the feature. **OFF
    closes the door; Reset key changes the lock.** So the key survives the
    switch -- and since tsguide-2 (D5, by ruling, 2026-09-22) so does the
    session, which is derived from the key: a phone holding only its cookie
    walks straight back in once the switch is on again. The cookie test
    directly above this one measures the Reset-key half.
    """
    from server.phoneaccess import SESSION_COOKIE_NAME

    phone_mode.turn_on()
    first_key, first_session = phone_mode.key, phone_mode.session
    lan = _lan()
    assert status_of(raw_get(lan, phone_mode.port, "/?%s=%s" % (TOKEN_QUERY_KEY, first_key))) == 200

    phone_mode.turn_off()
    phone_mode.turn_on()

    assert phone_mode.key == first_key, (
        "the switch minted a new key, so the phone's bookmark died the moment "
        "somebody pressed Off and On again"
    )
    assert status_of(raw_get(lan, phone_mode.port, "/?%s=%s" % (TOKEN_QUERY_KEY, first_key))) == 200, (
        "the bookmarked url no longer opens the IDE after the switch was cycled"
    )
    assert phone_mode.session == first_session, (
        "the session changed across off/on, so a phone holding only its saved "
        "sign-in is locked out"
    )
    saved = {"Cookie": "%s=%s" % (SESSION_COOKIE_NAME, first_session)}
    assert status_of(raw_get(lan, phone_mode.port, "/", headers=saved)) == 200


def test_the_switch_says_what_went_wrong_and_stays_off_when_the_address_is_taken():
    """Section 6, first edge case: another program holding the address is one
    plain line in the panel and never a crash."""
    from server.phonemode import PhoneMode

    port, holder = _held_port()
    try:
        mode = PhoneMode(_base_handler(), port=port)
        result = mode.turn_on()
        assert result["ok"] is False
        assert mode.is_on is False
        assert result["problem"], "the refusal carries no sentence for the panel"
        assert result["problem"].isascii()
    finally:
        holder.close()


def test_a_launcher_start_shows_on_and_says_which_window_turns_it_off(tmp_path):
    """Decision 1, second half: one state, two doors. The process was started
    already open to the wifi, so the switch reads ON and the panel says where
    the off button actually is."""
    from server.phoneaccess import PhoneAccessGate
    from server.phonemode import PhoneMode

    gate = PhoneAccessGate("0.0.0.0")
    # A FAKE door, never the default: a launcher-locked start now opens the
    # loop door too (this file's `test_a_launcher_held_start_opens_the_loop_door_too`
    # covers that), and this test is not about the loop door at all -- it must
    # never touch this machine's real runtime directory to find that out.
    mode = PhoneMode(_base_handler(), port=0, launcher_gate=gate,
                     dashboard_door=_door(tmp_path))
    try:
        assert mode.is_on is True
        assert mode.locked_by_launcher is True
        assert mode.key == gate.token, "the launcher's own key is the one in the code"
        state = mode.state(loopback=True)
        assert state["on"] is True
        assert state["locked_by_launcher"] is True
        assert state["locked_note"]
    finally:
        mode.turn_off()


def test_the_launcher_start_refuses_to_pretend_it_can_turn_itself_off(tmp_path):
    """The second door is the launcher window; the panel must not pretend it
    can close a listener it did not open."""
    from server.phoneaccess import PhoneAccessGate
    from server.phonemode import PhoneMode

    # A FAKE door -- see the comment in the test above this one.
    mode = PhoneMode(_base_handler(), port=0, launcher_gate=PhoneAccessGate("0.0.0.0"),
                     dashboard_door=_door(tmp_path))
    result = mode.turn_off()
    assert result["ok"] is False
    assert mode.is_on is True
    assert result["problem"]


# ------------------------------------- 1b. Reset key: the lock, not the door


def test_resetting_the_key_refuses_the_old_one_and_accepts_the_new_one(phone_mode):
    """>>> ADR-126, AND THE FIRST HALF IS THE ONE THAT MATTERS. <<<

    A reset that merely made a new code appear looks, on screen, exactly like a
    reset that did nothing -- and the person who pressed it because the key had
    leaked would walk away believing they had closed something. So the OLD key
    being REFUSED is asserted first, over a real socket on this machine's wifi
    address, and the new one being accepted second.

    The cookie is in here too, because it is the other way an old phone stays
    in: a session minted under the old key has to die with it, or "reset" means
    "reset for anybody who has not visited yet".
    """
    from server.phoneaccess import SESSION_COOKIE_NAME

    phone_mode.turn_on()
    lan = _lan()
    old_key, old_session = phone_mode.key, phone_mode.session
    old_cookie = {"Cookie": "%s=%s" % (SESSION_COOKIE_NAME, old_session)}

    # The control: both of them work BEFORE the reset. Without this the
    # refusals below would also be produced by a door that was never open.
    assert status_of(raw_get(lan, phone_mode.port, "/?%s=%s" % (TOKEN_QUERY_KEY, old_key))) == 200
    assert status_of(raw_get(lan, phone_mode.port, "/", headers=old_cookie)) == 200

    result = phone_mode.reset_key()
    assert result["ok"] is True, result
    new_key = phone_mode.key
    assert new_key and new_key != old_key, "Reset key handed back the same key"

    # POLARITY 1 -- the old key is REFUSED. This is the whole point.
    assert status_of(raw_get(lan, phone_mode.port, "/?%s=%s" % (TOKEN_QUERY_KEY, old_key))) == 403, (
        "the OLD key still opens the IDE after Reset key, so the reset changed "
        "the code on screen and nothing else"
    )
    assert status_of(raw_get(lan, phone_mode.port, "/", headers=old_cookie)) == 403, (
        "a session minted under the old key survived the reset"
    )

    # POLARITY 2 -- the new key works, without the listener having moved.
    assert status_of(raw_get(lan, phone_mode.port, "/?%s=%s" % (TOKEN_QUERY_KEY, new_key))) == 200, (
        "the NEW key does not open the IDE, so Reset key locked the person out "
        "of their own machine"
    )
    assert phone_mode.is_on is True, "Reset key turned phone mode off"
    assert phone_mode.state(loopback=True)["wifi_url"].endswith(new_key), (
        "the panel would still print the code the reset just revoked"
    )


def test_the_reset_key_outlives_the_process_the_way_the_first_one_did(phone_mode, key_home):
    """A reset that lived only in memory would come undone at the next restart
    and quietly re-admit the phone the person had just locked out."""
    from server.phonekey import PhoneKeyStore

    phone_mode.turn_on()
    phone_mode.reset_key()
    assert PhoneKeyStore(key_home).read() == phone_mode.key, (
        "the new key was not stored, so the next start goes back to the old one"
    )


def test_reset_key_is_refused_while_phone_mode_is_off(phone_mode):
    """Decided rather than inherited: while the switch is OFF there is no second
    listener and the loopback one is not gated, so the key opens nothing and
    there is nothing to revoke. It says so in a plain sentence instead of
    pretending to act."""
    from server.phonemode import NOTHING_TO_RESET

    assert phone_mode.is_on is False
    result = phone_mode.reset_key()
    assert result["ok"] is False
    assert result["problem"] == NOTHING_TO_RESET
    assert phone_mode.key is None
    assert phone_mode.is_on is False, "a refused reset moved the switch"


def test_a_launcher_held_start_can_still_change_its_key(tmp_path):
    """The other half of the decision above, and it is NOT the same as
    ``turn_off``. Turning off would close the listener the launcher window is
    running the IDE on; changing the key touches two strings. Refusing here
    would leave somebody who started from the launcher unable to revoke a
    leaked key at all."""
    from server.phoneaccess import PhoneAccessGate
    from server.phonemode import PhoneMode

    gate = PhoneAccessGate("0.0.0.0")
    # A FAKE door -- see the comment on the first launcher-start test above.
    mode = PhoneMode(_base_handler(), port=0, launcher_gate=gate,
                     dashboard_door=_door(tmp_path))
    try:
        before = gate.token
        assert mode.reset_key()["ok"] is True
        assert gate.token != before, "the launcher's own gate kept the old key"
        assert mode.key == gate.token, "the panel and the launcher disagree about the key"
        # ...while turn_off is still refused, so the two acts have not been
        # quietly merged.
        assert mode.turn_off()["ok"] is False
    finally:
        mode._gate = None


def test_the_reset_route_answers_the_phone_as_it_answers_this_pc(ide, wired):
    """phoneparity (2026-09-23): the phone makes a new key as the PC does. The
    guard that stays is the one on ANOTHER PAGE -- the answer carries the new
    key in its body."""
    from test_phoneaccess_bind import raw_request

    assert _json(raw_request("POST", "127.0.0.1", ide.port, "/api/phonemode/on"))["ok"] is True
    old = wired.key

    from_another_page = raw_request(
        "POST", "127.0.0.1", ide.port, "/api/phonemode/reset",
        headers={"Origin": "http://evil.example:9"},
    )
    assert status_of(from_another_page) == 403, "another page can change the key"
    assert wired.key == old, "a refused request changed the key anyway"

    from_the_wifi = _json(raw_request("POST", _lan(), ide.port, "/api/phonemode/reset"))
    assert from_the_wifi["ok"] is True, "the phone could not make a new key"
    assert wired.key != old
    old = wired.key

    answered = _json(raw_request("POST", "127.0.0.1", ide.port, "/api/phonemode/reset"))
    assert answered["ok"] is True
    assert wired.key != old
    assert answered["wifi_url"].endswith(wired.key), (
        "the route answered with a url carrying a key that is not the live one"
    )


# ------------------------------------------- 2. Tailscale, detected not assumed


def _cli(answers):
    """A stand-in for the ``tailscale`` command line.

    Substituted at the ONE place ``detect_tailscale`` touches the outside world
    rather than by patching ``subprocess`` wholesale: a command this machine
    does not have is not a shape any of these branches is about, and a mock
    that swallowed the argument list could not tell the two CLI calls apart.
    ``None`` is what the real runner returns for every failure shape.
    """
    def run(args):
        return answers.get(" ".join(args))
    return run


def test_tailscale_is_ready_when_the_command_gives_an_address():
    """Branch 1: installed and signed in."""
    from server.phonemode_tailscale import detect_tailscale

    found = detect_tailscale(
        run=_cli({
            "tailscale ip -4": "100.101.102.103\n",
            "tailscale status --json": '{"Self":{"DNSName":"this-pc.example-net.ts.net."}}',
        }),
        cli=_a_cli,
        addresses=list,
    )
    assert found["installed"] is True
    assert found["ready"] is True
    assert found["address"] == "100.101.102.103"
    assert found["name_source"] == "cli"
    assert found["name"] == "this-pc.example-net.ts.net", (
        "the name is what the from-anywhere code is built from (decision 4), so "
        "a trailing dot left on it would be baked into every code"
    )


def test_tailscale_is_installed_but_not_signed_in_when_it_gives_no_address():
    """Branch 2, section 6's honest middle state: the command answers and has
    nothing to say, which must NOT send the person to re-install software they
    already have."""
    from server.phonemode_tailscale import detect_tailscale

    found = detect_tailscale(run=_cli({"tailscale ip -4": "\n"}), cli=_a_cli, addresses=list)
    assert found["installed"] is True
    assert found["ready"] is False
    assert found["address"] is None


def test_tailscale_is_found_by_its_address_when_the_command_is_missing():
    """Branch 3: Tailscale can be running with no command line on PATH, and an
    address inside 100.64.0.0/10 is the thing that actually matters."""
    from server.phonemode_tailscale import detect_tailscale

    found = detect_tailscale(
        run=_cli({}),
        cli=_no_cli,
        addresses=lambda: ["192.168.1.40", "100.90.80.70"],
    )
    # What ``installed`` may say on this branch is measured by
    # test_installed_is_never_claimed_on_a_sweep_only_answer, below.
    assert found["ready"] is True
    assert found["address"] == "100.90.80.70"
    assert found["name"] is None


def test_an_ordinary_wifi_address_is_not_mistaken_for_tailscale():
    """The other polarity of branch 3 (ADR-072): 192.168.x and 10.x are private
    too, and neither of them is Tailscale."""
    from server.phonemode_tailscale import detect_tailscale

    found = detect_tailscale(
        run=_cli({}),
        cli=_no_cli,
        addresses=lambda: ["192.168.1.40", "10.0.0.7", "169.254.1.1", "not-an-address"],
    )
    assert found["installed"] is False
    assert found["ready"] is False


def test_detection_answers_rather_than_raising_when_everything_fails():
    """Never a stack trace (decision 3). The panel runs this every time it
    opens, on a machine where the command may be absent, broken or hung."""
    from server.phonemode_tailscale import detect_tailscale

    def explode(*args, **kwargs):
        raise RuntimeError("the command line blew up")

    found = detect_tailscale(run=lambda args: None, cli=explode, addresses=explode)
    assert found["installed"] is False
    assert found["ready"] is False


def test_the_real_runner_answers_none_for_a_command_that_is_not_there():
    """The injected runner is only honest if the real one has the shape the
    fakes stand in for -- so the real one is measured, on a name nothing has."""
    from server.phonemode_tailscale import _run_cli

    assert _run_cli(["hyperrelay-no-such-command-2026", "--version"]) is None


# ------------------------------- the command line is RESOLVED, not wished for
#
# The defect this section exists for, measured on this PC 2026-09-16:
# ``shutil.which("tailscale")`` answers None while
# ``C:\Program Files\Tailscale\tailscale.exe`` is installed, signed in and
# answering -- the installer's directory is not on the PATH the IDE's process
# inherits. Detection called the command by its BARE NAME, so every CLI call
# failed before it left the house, and the panel fell through to the address
# sweep. Nothing downstream could tell that from "Tailscale is not here".


def _fs(*present):
    """An ``exists`` that says yes to exactly these paths, no to every other."""
    known = set(present)
    return lambda path: path in known


def _no_cli():
    """A machine with no ``tailscale`` binary anywhere. Injected EXPLICITLY by
    every detection test: the default resolver reads the real machine, and a
    branch test whose answer changes with whether the person running it happens
    to have Tailscale installed is not a test."""
    return None


def _a_cli():
    """A machine that has the binary. The path is the vendor's own Windows
    location, which is also the one this PC has."""
    return r"C:\Program Files\Tailscale\tailscale.exe"


def test_the_command_line_is_found_where_its_installer_put_it_when_path_has_not_heard_of_it():
    """>>> THE DEFECT, IN ONE TEST. <<< PATH is asked first and is allowed to
    answer nothing: the Tailscale installer does not put its directory on the
    PATH a GUI-launched process inherits. A resolver that asks PATH and stops
    reports a working, signed-in Tailscale as absent and sends the person off to
    install software they already have.

    RED the moment CLI resolution is reverted to bare-name-only.
    """
    from server.phonemode_tailscale import TAILSCALE_CLI_FALLBACKS, _tailscale_cli

    put_by_the_installer = TAILSCALE_CLI_FALLBACKS[0]
    found = _tailscale_cli(which=lambda name: None, exists=_fs(put_by_the_installer))
    assert found == put_by_the_installer


def test_path_answers_first_and_the_known_places_are_not_even_looked_at():
    """The other polarity (ADR-072). PATH is the truth when it has one -- a
    person who put a newer binary somewhere of their own gets theirs, and the
    hard-coded list never overrides a live answer."""
    from server.phonemode_tailscale import _tailscale_cli

    probed = []

    def exists(path):
        probed.append(path)
        return True

    found = _tailscale_cli(which=lambda name: r"C:\theirs\tailscale.exe", exists=exists)
    assert found == r"C:\theirs\tailscale.exe"
    assert probed == [], (
        "PATH already answered and the fallback list was probed anyway, so a "
        "stale copy in a standard location can win over the live one"
    )


def test_there_is_no_command_line_when_neither_path_nor_the_known_places_have_one():
    """The absence has to stay reachable: a resolver that could not answer None
    would make "not installed" unsayable."""
    from server.phonemode_tailscale import _tailscale_cli

    assert _tailscale_cli(which=lambda name: None, exists=lambda path: False) is None


def test_every_known_place_is_an_absolute_path_to_the_command_itself():
    """ADR-072's named enforcer for the fallback list. The set is CLOSED to the
    locations Tailscale's own installers write, and a relative path in it would
    resolve against whatever directory the IDE happened to be started in."""
    import ntpath
    import posixpath

    from server.phonemode_tailscale import TAILSCALE_CLI_FALLBACKS

    assert TAILSCALE_CLI_FALLBACKS, "an empty fallback list is bare-name-only again"
    assert len(set(TAILSCALE_CLI_FALLBACKS)) == len(TAILSCALE_CLI_FALLBACKS)
    for path in TAILSCALE_CLI_FALLBACKS:
        assert ntpath.isabs(path) or posixpath.isabs(path), path
        leaf = ntpath.basename(posixpath.basename(path)).lower()
        assert leaf.startswith("tailscale"), path


def test_the_real_runner_spawns_the_resolved_binary_and_not_the_bare_name(monkeypatch):
    """Resolution lives at the ONE place the command is actually spawned. Put it
    anywhere else and the detection path goes on handing a bare name to a PATH
    that does not have it."""
    import subprocess as real_subprocess

    import server.phonemode_tailscale as phonemode

    seen = {}

    def fake_run(args, **kwargs):
        seen["argv"] = list(args)
        raise RuntimeError("this test never spawns anything")

    monkeypatch.setattr(phonemode, "_tailscale_cli", _a_cli)
    monkeypatch.setattr(real_subprocess, "run", fake_run)

    assert phonemode._run_cli(["tailscale", "ip", "-4"]) is None
    assert seen["argv"] == [_a_cli(), "ip", "-4"]


def test_the_real_runner_spawns_nothing_at_all_when_there_is_no_binary(monkeypatch):
    """Detection runs every time the panel opens, on machines that have no
    Tailscale. Spawning a name that cannot resolve costs a process launch for an
    answer that is already known."""
    import subprocess as real_subprocess

    import server.phonemode_tailscale as phonemode

    def fake_run(args, **kwargs):
        raise AssertionError("spawned %r with no binary resolved" % (args,))

    monkeypatch.setattr(phonemode, "_tailscale_cli", _no_cli)
    monkeypatch.setattr(real_subprocess, "run", fake_run)

    assert phonemode._run_cli(["tailscale", "ip", "-4"]) is None


# --------------------------- what the answer is, and where the answer came from


def test_installed_is_never_claimed_on_a_sweep_only_answer():
    """>>> THE ITEM THAT MATTERS. <<< 100.64.0.0/10 is shared carrier-grade-NAT
    space, so a machine with NO Tailscale can hold an address inside it. The
    sweep is a fine last resort for the ADDRESS; it cannot establish that the
    software is here. A fallback that silently upgrades "I found an address"
    into "it is installed" makes the two unrecoverable for every caller
    downstream, and downstream is where the person is told what to do next.

    RED the moment ``installed`` is allowed to be true on a sweep-only answer.
    """
    from server.phonemode_tailscale import TAILSCALE_SOURCE_SWEEP, detect_tailscale

    found = detect_tailscale(
        run=_cli({}),
        cli=_no_cli,
        addresses=lambda: ["192.168.1.40", "100.90.80.70"],
    )
    assert found["installed"] is False, (
        "no command line was ever reached, so the only thing measured was an "
        "address in a range anyone's carrier can hand out"
    )
    assert found["ready"] is True
    assert found["address"] == "100.90.80.70"
    assert found["source"] == TAILSCALE_SOURCE_SWEEP


def test_an_answer_from_the_command_line_says_it_came_from_the_command_line():
    """The other polarity of the same field: a CLI answer is the strong one, and
    a caller must be able to tell it from the guess without reading any other
    field."""
    from server.phonemode_tailscale import TAILSCALE_SOURCE_CLI, detect_tailscale

    found = detect_tailscale(
        run=_cli({
            "tailscale ip -4": "100.101.102.103\n",
            "tailscale status --json": '{"Self":{"DNSName":"this-pc.example-net.ts.net."}}',
        }),
        cli=_a_cli,
        addresses=list,
    )
    assert found["installed"] is True
    assert found["source"] == TAILSCALE_SOURCE_CLI


def test_a_command_line_that_times_out_is_not_a_command_line_that_is_missing():
    """``CLI_TIMEOUT_SEC`` is 4.0 and bounded on purpose, and every failure
    shape collapses to None at the runner -- including a hang. A timeout is NOT
    absence: the binary is still resolvable, so the answer is the honest middle
    state, and never "go and install it"."""
    from server.phonemode_tailscale import detect_tailscale

    found = detect_tailscale(run=lambda args: None, cli=_a_cli, addresses=list)
    assert found["installed"] is True, (
        "a hung command line was read as no command line, which sends a person "
        "who already has Tailscale to the download page"
    )
    assert found["ready"] is False
    assert found["address"] is None
    assert found["source"] is None


def test_a_binary_that_is_there_while_the_address_sweep_answers_says_both():
    """Tailscale running with the CLI unreachable: the address carries the code
    AND the binary is genuinely here, so both are reported, each from its own
    evidence."""
    from server.phonemode_tailscale import TAILSCALE_SOURCE_SWEEP, detect_tailscale

    found = detect_tailscale(
        run=lambda args: None,
        cli=_a_cli,
        addresses=lambda: ["100.90.80.70"],
    )
    assert found["installed"] is True
    assert found["ready"] is True
    assert found["source"] == TAILSCALE_SOURCE_SWEEP


# ---------------------------------------------- the name, and how sure we are


def test_an_unreachable_status_call_is_not_a_name_that_is_absent():
    """Decision 4 builds the from-anywhere code out of the NAME when there is
    one, because a name survives a re-login and an address may not. So "the self
    node has no name" and "we never got to ask" must not arrive as the same
    answer -- the first is final, the second is a failure a caller can act on."""
    from server.phonemode_tailscale import TAILSCALE_NAME_UNREACHABLE, detect_tailscale

    found = detect_tailscale(
        run=_cli({"tailscale ip -4": "100.101.102.103\n"}),   # status answers nothing
        cli=_a_cli,
        addresses=list,
    )
    assert found["ready"] is True
    assert found["address"] == "100.101.102.103"
    assert found["name"] is None
    assert found["name_source"] == TAILSCALE_NAME_UNREACHABLE


def test_a_status_call_that_answers_without_a_name_says_the_name_is_absent():
    """The other polarity: the command answered and the document carried no
    name. The address is then the honest thing to build the code from."""
    from server.phonemode_tailscale import TAILSCALE_NAME_ABSENT, detect_tailscale

    found = detect_tailscale(
        run=_cli({
            "tailscale ip -4": "100.101.102.103\n",
            "tailscale status --json": '{"Self":{"HostName":"this-pc"}}',
        }),
        cli=_a_cli,
        addresses=list,
    )
    assert found["name"] is None
    assert found["name_source"] == TAILSCALE_NAME_ABSENT


def test_the_panel_does_not_lead_with_the_anywhere_code_when_tailscale_is_stopped(phone_mode):
    """Tailscale installed but STOPPED or signed out: the daemon answers
    nothing, so every CLI call fails, and the tailnet address is gone from every
    interface, so the sweep finds only the wifi one. ``ready`` goes false, there
    is no from-anywhere URL and no code to draw -- the panel must not lead with
    a code that cannot work."""
    from server.phonemode_tailscale import detect_tailscale

    phone_mode._detect = lambda: detect_tailscale(
        run=lambda args: None,
        cli=_a_cli,
        addresses=lambda: ["192.168.1.40", "10.0.0.37"],
    )
    phone_mode.turn_on()
    state = phone_mode.state(loopback=True)
    assert state["tailscale"]["installed"] is True, "the binary is still on the disk"
    assert state["tailscale"]["ready"] is False
    assert state["anywhere_url"] == ""
    assert phone_mode.qr_for("anywhere") is None


def test_this_machine_answers_with_its_own_real_tailscale_name():
    """The live half: no injection at all -- the real resolver and the real
    command line on whatever machine is running this. Skipped where Tailscale is
    not installed; on a machine that has it, this is the test that would have
    caught the bare-name defect the day it shipped.

    The device name is read for its SHAPE only: nothing about this tailnet is
    asserted, and nothing from ``status`` is printed."""
    from server.phonemode_tailscale import (
        TAILSCALE_NAME_FROM_CLI,
        TAILSCALE_SOURCE_CLI,
        _tailscale_cli,
        detect_tailscale,
    )

    if _tailscale_cli() is None:
        pytest.skip("no Tailscale command line on this machine")

    found = detect_tailscale()
    assert found["installed"] is True
    if not found["ready"]:
        pytest.skip("Tailscale is installed here but not signed in or not running")
    assert found["source"] == TAILSCALE_SOURCE_CLI
    assert found["name_source"] == TAILSCALE_NAME_FROM_CLI, (
        "the command line answered with an address and then could not be asked "
        "for the name, so the from-anywhere code would fall back to the address"
    )
    name = found["name"]
    assert name and not name.endswith("."), (
        "a trailing dot would be baked into every code this PC ever draws"
    )
    assert name == name.strip() and " " not in name


# ------------------------------------------------ 3. the code, and who gets it


def test_the_code_is_a_picture_of_this_url():
    """The URL is written into the picture's own description, which is what
    lets this assert the code is a code for THIS url without decoding a bitmap.
    It discloses nothing: anything that can fetch the picture can scan it."""
    from server.phonemode import qr_svg

    url = "http://192.168.1.23:8080/?k=an-example-key"
    svg = qr_svg(url)
    assert svg, "no picture was drawn at all"
    assert svg.lstrip().startswith("<?xml") or svg.lstrip().startswith("<svg")
    assert url in svg


def test_the_picture_is_drawn_from_the_url_and_not_only_labelled_with_it():
    """A tripwire, not a behaviour driver.

    The test above reads the url out of the picture's description, and on its
    own that would still pass if the drawing were a fixed blank square with a
    caption. Two different urls have to produce two different DRAWINGS, so the
    part a camera actually reads is pinned to the data as well.
    """
    from server.phonemode import qr_svg

    def drawing(svg):
        return svg.split("<desc>")[0] + svg.split("</desc>")[-1]

    one = qr_svg("http://192.168.1.23:8080/?k=first-example-key")
    two = qr_svg("http://192.168.1.23:8080/?k=second-example-key")
    assert one and two
    assert drawing(one) != drawing(two), (
        "two different urls drew the same picture, so the code a camera reads "
        "is not built from the url at all"
    )
    assert "<path" in one, "the picture has no drawing in it"


def test_the_from_anywhere_code_is_built_from_the_name_when_there_is_one(phone_mode):
    """Decision 4. A Tailscale address can change when the account is signed out
    and back in; the name survives it, and a code that quietly stops working is
    one the person cannot tell from a broken one."""
    phone_mode._detect = lambda: {
        "installed": True, "ready": True,
        "name": "this-pc.example-net.ts.net", "address": "100.101.102.103",
    }
    phone_mode.turn_on()
    _, anywhere, _ = phone_mode.urls()
    assert anywhere.startswith("http://this-pc.example-net.ts.net:")
    assert phone_mode.key in anywhere


def test_there_is_no_from_anywhere_code_when_tailscale_is_not_there(phone_mode):
    """The detector is INJECTED, exactly as its sibling above injects a present
    one.

    >>> IT USED TO READ THE REAL MACHINE, AND THAT WAS THE BUG IN IT. <<< It
    passed for as long as this PC had no Tailscale address, and went red on
    2026-09-16 the moment Tailscale came up here -- reporting a defect in code
    nothing had touched, while never once having measured "no Tailscale" as a
    property of the code. An absence test the environment can answer is not
    measuring the code. Fixed in the slice that made the ready/absent branch
    load-bearing for the whole panel layout.
    """
    from server.phonemode_tailscale import TAILSCALE_ABSENT

    phone_mode._detect = lambda: dict(TAILSCALE_ABSENT)
    phone_mode.turn_on()
    _, anywhere, tailscale = phone_mode.urls()
    assert anywhere == ""
    assert tailscale["ready"] is False
    assert phone_mode.qr_for("anywhere") is None


# ------------------------------------------ 4. where the caller is, both ways


@pytest.fixture()
def ide(wired):
    """The IDE's OWN listener, on every interface, serving the real routes.

    Separate from the switch's second listener on purpose: it is what lets the
    same request be made from this machine AND from the wifi address while
    phone mode is independently on or off, which is the only way to measure all
    four corners of the two refusals.
    """
    from test_phoneaccess_bind import _Serving
    with _Serving("0.0.0.0", _base_handler()) as serving:
        yield serving


def _json(raw):
    import json
    body = raw.split("\r\n\r\n", 1)[1] if "\r\n\r\n" in raw else ""
    return json.loads(body)


def test_there_is_no_code_to_fetch_while_phone_mode_is_off(ide, wired):
    """404 when OFF, asked from this machine -- the polarity that proves the
    403 below is about WHERE the caller is and not about the switch."""
    assert wired.is_on is False
    served = raw_get("127.0.0.1", ide.port, "/api/phonemode/qr?which=wifi")
    assert status_of(served) == 404, served[:200]


def test_the_code_is_served_to_this_pc_while_phone_mode_is_on(ide, wired):
    wired.turn_on()
    served = raw_get("127.0.0.1", ide.port, "/api/phonemode/qr?which=wifi")
    assert status_of(served) == 200, served[:200]
    assert "image/svg+xml" in served.lower()
    wifi, _, _ = wired.urls()
    assert wifi and wifi in served, "the picture served is not a picture of the wifi url"


def test_the_code_is_served_to_the_phone_as_to_this_pc(ide, wired):
    """phoneparity (2026-09-23): the phone shows the code too. It carries the
    key the phone already showed to get in, so it lets in nobody new."""
    wired.turn_on()
    served = raw_get(_lan(), ide.port, "/api/phonemode/qr?which=wifi")
    assert status_of(served) == 200, served[:200]
    assert "image/svg+xml" in served.lower()


def test_there_is_no_code_for_the_phone_either_while_phone_mode_is_off(ide, wired):
    served = raw_get(_lan(), ide.port, "/api/phonemode/qr?which=wifi")
    assert status_of(served) == 404, served[:200]


def test_a_code_that_does_not_exist_is_not_quietly_the_wifi_one(ide, wired):
    wired.turn_on()
    served = raw_get("127.0.0.1", ide.port, "/api/phonemode/qr?which=somewhere-else")
    assert status_of(served) == 404, served[:200]


def test_the_panel_answers_the_phone_with_the_same_state(ide, wired):
    """phoneparity (2026-09-23): the phone reads the real status, URLs and
    all -- the same payload this PC gets."""
    wired.turn_on()
    served = raw_get(_lan(), ide.port, "/api/phonemode")
    assert status_of(served) == 200, served[:200]
    payload = _json(served)
    assert payload["on"] is True
    assert payload["wifi_url"].endswith(wired.key)


def test_the_panel_answers_this_pc_with_the_url_and_the_words_it_renders(ide, wired):
    wired.turn_on()
    served = raw_get("127.0.0.1", ide.port, "/api/phonemode")
    assert status_of(served) == 200, served[:200]
    payload = _json(served)
    assert payload["on"] is True
    assert payload["wifi_url"].startswith("http://")
    assert payload["text"]["chip_text"]


# ------------------- 4b. being on this PC is not being this IDE (CQ F1, F3)
#
# ``is_loopback_caller`` asks the kernel where the connection came from. A web
# page open in a browser ON THIS PC connects from 127.0.0.1 and passes it, the
# same as the IDE's own page. Two different things therefore have to be
# refused that page, and each one is measured here on its own, because
# stopping either one alone leaves the door open:
#
#   1. READING the answer -- refused by writing no allow-origin header. Two of
#      these routes answer with the key in the body.
#   2. The request HAPPENING -- refused by reading Origin. A cross-origin POST
#      with no unusual headers is a CORS *simple* request: no preflight stands
#      in its way, the server acts on it, and the page never needs to read
#      what came back.
#
# Measured before any of this was written (CQ's own cors.py, re-run on this
# tree): both JSON routes served ``access-control-allow-origin: *`` with the
# key in the body, and a press carrying ``Origin: http://evil.example``
# returned 200 and MOVED THE SWITCH.


FOREIGN_ORIGINS = (
    "http://evil.example",
    "https://evil.example",
    "http://127.0.0.1.evil.example",
    "null",
    "http://10.0.0.37",
)


def _origins_of_this_ide(port):
    """Every spelling of this listener's own origin a browser might send."""
    return (
        "http://127.0.0.1:%d" % port,
        "http://localhost:%d" % port,
        "http://[::1]:%d" % port,
        "http://127.9.9.9:%d" % port,
    )


def test_the_panel_is_never_handed_to_a_page_on_another_origin(ide, wired):
    """Half one, on the route that carries the key.

    ``Access-Control-Allow-Origin: *`` on this response is the browser being
    told that any page may read it -- and what it would read is ``wifi_url``,
    which carries the key. This route must write no such header.
    """
    from test_phoneaccess_bind import header_values

    wired.turn_on()
    served = raw_get("127.0.0.1", ide.port, "/api/phonemode")
    assert status_of(served) == 200, served[:200]
    assert wired.key in served, (
        "this response does not carry the key, so it is not the response this "
        "test exists to guard -- the assertion below would pass for free"
    )
    assert header_values(served, "Content-Type") == ["application/json"], (
        "the header reader cannot see this response's headers at all, so its "
        "answer about allow-origin is worth nothing"
    )
    assert header_values(served, "Access-Control-Allow-Origin") == [], (
        "the panel's own answer, key and all, is offered to any page in the "
        "browser: %r" % header_values(served, "Access-Control-Allow-Origin")
    )


def test_the_switch_never_hands_its_answer_to_another_origin(ide, wired):
    """Half one again, on the POST. It answers with the whole state, key
    included, so it is the same leak by a different verb."""
    from test_phoneaccess_bind import header_values, raw_request

    served = raw_request("POST", "127.0.0.1", ide.port, "/api/phonemode/on")
    assert status_of(served) == 200, served[:200]
    assert wired.key in served, "the press does not answer with the key any more"
    assert header_values(served, "Content-Type") == ["application/json"]
    assert header_values(served, "Access-Control-Allow-Origin") == [], (
        "pressing the switch answers any page that asked: %r"
        % header_values(served, "Access-Control-Allow-Origin")
    )


@pytest.mark.parametrize("origin", FOREIGN_ORIGINS)
def test_a_press_from_another_page_is_refused_and_the_switch_does_not_move(
        ide, wired, origin):
    """>>> HALF TWO, AND IT IS THE ONE THAT IS EASY TO MISS. <<<

    Dropping the allow-origin header stops a foreign page READING the reply.
    It does not stop the request EXECUTING. This asserts the switch itself --
    ``is_on`` -- and not only the status, because a page that presses the
    on-switch and ignores the answer has still exposed the machine.
    """
    from test_phoneaccess_bind import raw_request

    assert wired.is_on is False
    served = raw_request("POST", "127.0.0.1", ide.port, "/api/phonemode/on",
                         headers={"Origin": origin})
    assert status_of(served) == 403, served[:200]
    assert wired.is_on is False, (
        "a page at %r pressed the on-switch and the switch MOVED" % origin
    )
    assert not wired.key or wired.key not in served


def test_a_page_on_another_origin_cannot_turn_it_off_either(ide, wired):
    """Both non-GET routes, not only the interesting one. Off is a denial of
    service from a foreign page, which is a smaller harm and the same hole."""
    from test_phoneaccess_bind import raw_request

    wired.turn_on()
    served = raw_request("POST", "127.0.0.1", ide.port, "/api/phonemode/off",
                         headers={"Origin": "http://evil.example"})
    assert status_of(served) == 403, served[:200]
    assert wired.is_on is True, "a foreign page turned phone mode off"


def test_sec_fetch_site_is_read_as_a_second_check(ide, wired):
    """Never a substitute for Origin -- a client that omits it is not trusted
    more for the omission -- but a browser that sends it and says the request
    came from another page is taken at its word."""
    from test_phoneaccess_bind import raw_request

    served = raw_request("POST", "127.0.0.1", ide.port, "/api/phonemode/on",
                         headers={"Sec-Fetch-Site": "cross-site"})
    assert status_of(served) == 403, served[:200]
    assert wired.is_on is False


@pytest.mark.parametrize("spelling", ("127.0.0.1", "localhost", "[::1]", "127.9.9.9"))
def test_the_ide_itself_still_presses_its_own_switch(ide, wired, spelling):
    """The other polarity, and the reason this guard is about Origin and not
    about refusing everything: the IDE's own page IS a browser, and it is
    reached at several spellings of this machine. Every one of them is this
    server's own origin and every one must work.
    """
    from test_phoneaccess_bind import raw_request

    origin = "http://%s:%d" % (spelling, ide.port)
    served = raw_request("POST", "127.0.0.1", ide.port, "/api/phonemode/on",
                         headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"})
    assert status_of(served) == 200, served[:200]
    assert wired.is_on is True, "the IDE's own page at %r cannot work its switch" % origin


def test_a_client_that_is_not_a_browser_still_presses_the_switch(ide, wired):
    """No Origin at all is curl, the launchers, the probes and every script.
    They are not browsers, nothing is deciding on their behalf what they may
    read, and this guard is not about them."""
    from test_phoneaccess_bind import raw_request

    served = raw_request("POST", "127.0.0.1", ide.port, "/api/phonemode/on")
    assert status_of(served) == 200, served[:200]
    assert wired.is_on is True


def test_the_same_port_on_another_scheme_is_another_origin(ide, wired):
    """Scheme is part of an origin. This listener speaks http, so an https
    page on the same host and port is somebody else by the browser's own
    rule -- and this is the assertion that fails if the check ever decays
    into comparing host and port alone."""
    from test_phoneaccess_bind import raw_request

    served = raw_request("POST", "127.0.0.1", ide.port, "/api/phonemode/on",
                         headers={"Origin": "https://127.0.0.1:%d" % ide.port})
    assert status_of(served) == 403, served[:200]
    assert wired.is_on is False


def test_the_same_host_on_another_port_is_another_origin(ide, wired):
    """And port is part of an origin too. Another program serving a page on
    127.0.0.1 is the realistic attacker here, not a site on the internet."""
    from test_phoneaccess_bind import raw_request

    served = raw_request("POST", "127.0.0.1", ide.port, "/api/phonemode/on",
                         headers={"Origin": "http://127.0.0.1:%d" % (ide.port + 1)})
    assert status_of(served) == 403, served[:200]
    assert wired.is_on is False


# ------------------- 4c. the switch itself, from the wifi
#
# Until phoneparity (2026-09-23) these pinned a loopback guard that refused the
# phone. The LA ruled the phone is the desktop, so they now pin the opposite:
# the phone presses the switch, and another PAGE still cannot.


def test_the_phone_presses_the_switch_on(ide, wired):
    """phoneparity (2026-09-23): the phone works the switch as the PC does."""
    from test_phoneaccess_bind import raw_request

    assert wired.is_on is False
    served = raw_request("POST", _lan(), ide.port, "/api/phonemode/on")
    assert status_of(served) == 200, served[:200]
    assert wired.is_on is True


def test_the_phone_presses_the_switch_off(ide, wired):
    """Off from the phone closes the door the phone is using; the PAGE asks
    first (phone-mode-toggle.js confirmCutOff). The route does as it is told."""
    from test_phoneaccess_bind import raw_request

    wired.turn_on()
    served = raw_request("POST", _lan(), ide.port, "/api/phonemode/off")
    assert status_of(served) == 200, served[:200]
    assert wired.is_on is False


def test_another_page_still_cannot_press_the_switch_from_the_wifi(ide, wired):
    """The other polarity: the wall that kept the PHONE out is gone; the one
    that keeps a PAGE out is not."""
    from test_phoneaccess_bind import raw_request

    wired.turn_on()
    served = raw_request("POST", _lan(), ide.port, "/api/phonemode/off",
                         headers={"Origin": "http://evil.example:9"})
    assert status_of(served) == 403, served[:200]
    assert wired.is_on is True, "another page on the phone turned phone mode off"


def test_the_switch_answers_this_pc(ide, wired):
    """The same press, from this machine, works."""
    from test_phoneaccess_bind import raw_request

    served = raw_request("POST", "127.0.0.1", ide.port, "/api/phonemode/on")
    assert status_of(served) == 200, served[:200]
    assert wired.is_on is True


# ------------------------------------------------- 5. wired, not an orphan


def _server_py_ast():
    import ast
    return ast.parse((REPO_ROOT / "server.py").read_text(encoding="utf-8", errors="replace"))


def _calls_named(tree, name):
    import ast
    return [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == name
    ]


def test_the_switch_is_registered_in_both_route_tables():
    """GET and POST are SEPARATE tables, and a route present in one and absent
    from the other 404s on half its surface with nothing to show for it. Both
    are read here for the same reason the grants rows carry that note."""
    from server.routes import __init__ as routes_pkg           # noqa: F401
    from server.routes import _GET_DISPATCH, _POST_DISPATCH, phonemode as module

    assert any(prefix == "/api/phonemode" and mod is module for prefix, mod in _GET_DISPATCH), (
        "nothing routes GET /api/phonemode, so the panel cannot read anything"
    )
    assert any(prefix == "/api/phonemode" and mod is module for prefix, mod in _POST_DISPATCH), (
        "nothing routes POST /api/phonemode/on, so the switch does not move"
    )


def test_the_switch_prefix_is_not_swallowed_by_an_earlier_row():
    """The tables match top to bottom by prefix. A row that matches
    /api/phonemode and sits ABOVE this one takes every request here."""
    from server.routes import _GET_DISPATCH, _POST_DISPATCH, phonemode as module

    for table, label in ((_GET_DISPATCH, "GET"), (_POST_DISPATCH, "POST")):
        assert any(mod is module for _, mod in table), (
            "the phonemode row is absent from the %s table, so this check has "
            "nothing to measure" % label
        )
        for prefix, mod in table:
            if mod is module:
                break
            assert not "/api/phonemode".startswith(prefix), (
                "the %s row %r sits above the phonemode row and swallows it"
                % (label, prefix)
            )


def test_the_shared_state_has_a_place_for_the_switch():
    """The route module reads it from here; a field that does not exist would
    make initialize_shared_state raise at startup by design."""
    from server.routes.shared_state import ServerState

    assert hasattr(ServerState, "phone_mode")


def test_server_py_builds_one_switch_and_hands_it_to_the_routes():
    """Read out of server.py's own AST, never out of a comment.

    The AST, not an import, because the switch is BUILT during startup and
    this asks a question about the source: that exactly one switch is made
    and handed to the routes. (server.py used to call serve_forever() in its
    module body and so could not be imported at all; since serverbody,
    2026-09-16, it loads in a tenth of a second and does nothing.)
    """
    tree = _server_py_ast()
    built = _calls_named(tree, "PhoneMode")
    assert len(built) == 1, (
        "expected exactly one PhoneMode() in server.py, found %d" % len(built)
    )
    handed = [
        call for call in _calls_named(tree, "initialize_shared_state")
        if any(kw.arg == "phone_mode" for kw in call.keywords)
    ]
    assert handed, (
        "server.py builds the switch and never hands it to the routes, so every "
        "request to it answers as though there were no switch at all"
    )


def test_the_switch_is_built_with_the_port_and_the_gate_the_ide_started_with():
    """One state, two doors (decision 1). A start from the exposed launcher has
    to reach PhoneMode as the launcher's own gate, or the panel shows OFF while
    the IDE is on the wifi -- the exact lie this slice exists to prevent."""
    import ast

    call = _calls_named(_server_py_ast(), "PhoneMode")[0]
    keywords = {kw.arg: kw.value for kw in call.keywords}
    assert "port" in keywords, "the switch is not told which address to open"
    assert isinstance(keywords["port"], ast.Name) and keywords["port"].id == "PORT", (
        "the switch's port is a literal; it must be the PORT server.py binds"
    )
    assert "launcher_gate" in keywords, (
        "the switch is not told about a start that is ALREADY on the wifi"
    )
    assert isinstance(keywords["launcher_gate"], ast.Name), (
        "launcher_gate is not the gate object server.py armed"
    )


def test_the_components_the_ide_loads_include_the_switch_and_the_panel():
    """An orphan file is an automatic failure (sec-9): a component nothing
    loads is a component nobody sees."""
    page = (REPO_ROOT / "index.html").read_text(encoding="utf-8", errors="replace")
    for asset in (
        "js/components/phone-mode-toggle.js",
        "js/components/phone-mode-panel.js",
        "js/components/phone-mode.css",
    ):
        assert (REPO_ROOT / asset).exists(), "%s is not on disk" % asset
        assert asset in page, "index.html never loads %s" % asset


# -------------------------------------- 6. the words, and the things that say them


TOGGLE_JS = REPO_ROOT / "js" / "components" / "phone-mode-toggle.js"
PANEL_JS = REPO_ROOT / "js" / "components" / "phone-mode-panel.js"
PANEL_CSS = REPO_ROOT / "js" / "components" / "phone-mode.css"
INDEX_HTML = REPO_ROOT / "index.html"


def _js_strings(path):
    """Every single- or double-quoted literal in a JavaScript file.

    Approximate by construction and deliberately so: it over-collects (every
    selector and url comes with the prose), which is the safe direction for a
    sweep that is looking for a word that must not be there. It does NOT read
    comments, because a comment is not a thing anybody renders.
    """
    import re
    source = path.read_text(encoding="utf-8", errors="replace")
    source = re.sub(r"/\*.*?\*/", " ", source, flags=re.S)
    source = re.sub(r"(?m)^\s*//.*$", " ", source)
    return re.findall(r"'([^'\\\n]*)'|\"([^\"\\\n]*)\"", source)


def test_the_switch_loads_after_the_toolbar_that_would_erase_it():
    """ide-toolbar.js writes its own markup into the toolbar on DOMContentLoaded.
    Loaded BEFORE it, the switch is mounted and then wiped, and the IDE looks
    exactly like a build where the switch was never written."""
    page = INDEX_HTML.read_text(encoding="utf-8", errors="replace")
    toolbar = page.index("js/components/ide-toolbar.js")
    switch = page.index("js/components/phone-mode-toggle.js")
    assert toolbar < switch, (
        "phone-mode-toggle.js loads before ide-toolbar.js, which erases it"
    )


def test_the_phone_carries_the_off_pages_words_verbatim():
    """The off page renders when the server is GONE, so the phone cannot ask
    for those words and has to carry them. Two copies of a ruled string drift;
    this is the thing that stops them."""
    from server.phonemode import UI_TEXT

    source = TOGGLE_JS.read_text(encoding="utf-8", errors="replace")
    for key in ("off_page_title", "off_page_body", "off_page_retry"):
        ruled = UI_TEXT[key]
        assert ruled in source, (
            "the phone's copy of %s has drifted from the ruled one:\n  %r"
            % (key, ruled)
        )


def test_the_chip_offers_nothing_but_off_while_phone_mode_is_on():
    """Decision 5, and it is the console-banner lesson: the warning people
    actually read is the one that cannot be dismissed. A chip with a close
    affordance is a failed slice, so the chip's ONE control is asserted here
    rather than left to review."""
    source = TOGGLE_JS.read_text(encoding="utf-8", errors="replace")
    start = source.index("function buildChip()")
    end = source.index("\n    function ", start + 1)
    chip = source[start:end]
    assert chip.count("el('button'") == 1, (
        "the chip builds %d buttons; while phone mode is on its only control "
        "is Off" % chip.count("el('button'")
    )
    assert "phone-mode-chip-off" in chip
    hides = [line for line in source.splitlines() if "chip.hidden" in line]
    assert len(hides) == 1 and "!on" in hides[0], (
        "something other than the switch's own state hides the chip: %r" % hides
    )


def test_the_panel_says_only_what_the_server_ruled():
    """Every word the panel renders comes from UI_TEXT over the wire. The
    fallbacks after || are there so a torn response degrades to blank rather
    than to a wrong sentence -- each one is either empty or the SAME ruled
    string, never a second wording."""
    from server.phonemode import UI_TEXT

    ruled = set(UI_TEXT.values())
    allowed = ruled | {
        "", "#", "Copy", "Copied", "Close", "Working...", "Phone mode",
        "Turn phone mode off",
    }
    import re
    source = PANEL_JS.read_text(encoding="utf-8", errors="replace")
    source = re.sub(r"/\*.*?\*/", " ", source, flags=re.S)
    prose = re.findall(r"\|\|\s*'([^']*)'", source)
    strays = [line for line in prose if line not in allowed]
    assert not strays, (
        "the panel carries wording the server never ruled: %r" % strays
    )


#: The strings the LA ruled for the one-code panel, written out here so the
#: ruling lives somewhere a reviewer can read it without opening the plan.
#: WHAT THEY SAY is the ruling; where they break across lines is display, and
#: the first letter's case is display too -- two of these are quoted mid-prose
#: in the plan and are rendered as sentences, and one ("a free app that...")
#: is rendered with its subject named so the fragment IS a sentence.
RULED_BY_THE_PLAN = {
    "anywhere_lead_heading": "Your phone, anywhere",
    "anywhere_lead_hint": "Works at home and away. Bookmark it once.",
    "anywhere_app_note": "keep the Tailscale app switched on on your phone.",
    "wifi_fold_label": "No Tailscale on this phone?",
    "chip_text_anywhere": "Phone mode on -- your devices, anywhere",
    "tailscale_what_it_is": (
        "a free app that lets your own devices reach each other from anywhere, "
        "privately."
    ),
}


def test_the_one_code_panel_says_the_words_the_la_ruled():
    """Decision 10's strings, verbatim.

    They are ruled, so a reviewer reading this file can see the ruling rather
    than being asked to trust that somebody transcribed it. Compared with the
    opening letter's case allowed to differ, and nothing else: the plan quotes
    two of them mid-sentence, and a lower-case sentence opening in a panel is a
    visible defect.
    """
    from server.phonemode import UI_TEXT

    for key, ruled in sorted(RULED_BY_THE_PLAN.items()):
        assert key in UI_TEXT, "the panel has no ruled string called %r" % key
        shipped = UI_TEXT[key]
        assert ruled.lower() in shipped.lower(), (
            "the ruled string %r was not shipped.\n  ruled:   %r\n  shipped: %r"
            % (key, ruled, shipped)
        )

    # The sentence about what Tailscale IS needs its subject, and having it is
    # the difference between a sentence and a fragment on the screen.
    assert UI_TEXT["tailscale_what_it_is"].startswith("Tailscale is "), (
        "the one-sentence explanation does not name what it is explaining: %r"
        % UI_TEXT["tailscale_what_it_is"]
    )

    # >>> ONE SENTENCE, NO MORE. <<< The plan is explicit about the quantity,
    # and a second sentence here is a paragraph nobody reads.
    body = UI_TEXT["tailscale_what_it_is"].rstrip()
    assert body.count(".") == 1 and body.endswith("."), (
        "the explanation of Tailscale is more than one sentence: %r" % body
    )

    for key, value in sorted(RULED_BY_THE_PLAN.items()):
        assert UI_TEXT[key].isascii(), "%s is not ASCII" % key


def test_the_panel_has_everything_it_needs_to_lead_on_ready(phone_mode):
    """The layout branch is READY plus a url, and both come off the wire.

    The panel cannot make this decision from anything it holds itself, so the
    two fields it branches on are asserted to be in the payload in every state
    -- a missing ``tailscale`` key would send the panel down the ABSENT branch
    on a PC that has Tailscale running, silently.
    """
    from server.phonemode_tailscale import TAILSCALE_ABSENT

    phone_mode._detect = lambda: {
        "installed": True, "ready": True,
        "name": "this-pc.example-net.ts.net", "address": "100.1.2.3",
    }
    phone_mode.turn_on()
    ready = phone_mode.state(loopback=True)
    assert ready["tailscale"]["ready"] is True
    assert ready["anywhere_url"].startswith("http://this-pc.example-net.ts.net:")
    assert ready["wifi_url"], "the wifi code must still be there, under the fold"

    # Installed but NOT signed in: the panel must not lead with a code that
    # cannot work, and the payload is what tells it so.
    phone_mode._detect = lambda: {
        "installed": True, "ready": False, "name": None, "address": None,
    }
    middle = phone_mode.state(loopback=True)
    assert middle["tailscale"]["installed"] is True
    assert middle["tailscale"]["ready"] is False
    assert middle["anywhere_url"] == "", (
        "a PC that is not signed in was handed an anywhere url, so the panel "
        "would lead with a code that cannot work"
    )

    phone_mode._detect = lambda: dict(TAILSCALE_ABSENT)
    absent = phone_mode.state(loopback=True)
    assert absent["tailscale"] == dict(TAILSCALE_ABSENT)
    assert absent["anywhere_url"] == ""


def test_nothing_this_slice_renders_uses_a_word_nobody_knows():
    """The JavaScript half of the sweep.

    The ruled Python strings are swept by
    tests/test_phoneaccess_bind.py::test_the_banner_never_calls_this_authentication,
    which is the one home for that check (the dispatch: do not write a second,
    parallel one). This covers the one surface that check cannot reach -- the
    literals the two components carry themselves.
    """
    from test_phoneaccess_bind import FORBIDDEN_IN_PLAIN_SPEECH

    offenders = []
    for path in (TOGGLE_JS, PANEL_JS):
        for pair in _js_strings(path):
            literal = pair[0] or pair[1]
            hit = FORBIDDEN_IN_PLAIN_SPEECH.search(literal)
            if hit:
                offenders.append("%s: %r says %r" % (path.name, literal, hit.group(0)))
    assert not offenders, (
        "%d literal(s) across 2 inspected component(s) use a word the reader "
        "has never heard:\n%s" % (len(offenders), "\n".join(offenders))
    )


def test_the_components_render_in_a_console_and_an_editor_that_are_ascii():
    for path in (TOGGLE_JS, PANEL_JS, PANEL_CSS):
        source = path.read_text(encoding="utf-8", errors="replace")
        assert source.isascii(), "%s is not ASCII" % path.name


def test_the_panel_is_announced_the_way_a_dialog_has_to_be():
    """Role, label and state, all three (universal-frontend-design-master
    section 7). A panel with a role and no label is announced as "dialog" and
    nothing else."""
    source = PANEL_JS.read_text(encoding="utf-8", errors="replace")
    for piece in ("role: 'dialog'", "'aria-labelledby': 'phone-mode-panel-title'",
                  "'aria-modal'"):
        assert piece in source, "the panel never sets %s" % piece
    assert "event.key === 'Escape'" in source, "the panel cannot be dismissed by keyboard"
    assert "opener.focus()" in source, (
        "closing the panel leaves the caret nowhere instead of back on the switch"
    )
    toggle = TOGGLE_JS.read_text(encoding="utf-8", errors="replace")
    assert "'aria-pressed'" in toggle, "the switch never says which way it is set"
    assert "'aria-live'" in toggle, "nothing is announced when the switch moves"


def test_the_component_styles_use_the_projects_own_vocabulary():
    """No hardcoded colour outside the component's own alias block: the next
    vocabulary revision would otherwise surface every one as a refactor
    (universal-frontend-design-master section 10 rule 1)."""
    import re
    css = PANEL_CSS.read_text(encoding="utf-8", errors="replace")
    alias_block = css[css.index(":root {"):css.index("}", css.index(":root {"))]
    body = css.replace(alias_block, "")
    hexes = re.findall(r"#[0-9a-fA-F]{3,8}\b", body)
    assert not hexes, "hardcoded colours outside the alias block: %r" % hexes
    assert "prefers-reduced-motion" in css, "the stylesheet ignores reduced motion"
    assert "prefers-reduced-transparency" in css


# ---------------------------------------- 7. the guide ships with the module


RUNBOOK = REPO_ROOT / "docs" / "Master-Project-Guide" / "services" / "away-from-home.md"
SELECTORS = REPO_ROOT / "docs" / "LLM_HYPERRELAY_USE_GUIDE" / "selectors" / "phone-mode.md"
SELECTORS_README = REPO_ROOT / "docs" / "LLM_HYPERRELAY_USE_GUIDE" / "README.md"
FRONTEND_GUIDE = (REPO_ROOT / "docs" / "Master-Project-Guide" / "rebuild" / "frontend"
                  / "phone-mode.md")
EXPOSED_LAUNCHER = REPO_ROOT / "Start_IDE_For_Phone_EXPOSED.bat"


def test_the_runbook_leads_with_the_easy_way():
    """Decision 6. Someone opening this page wants to be on their phone, and
    the shortest way there is now one press of a switch -- so a page that puts
    the launcher first sends most readers the long way round for no reason."""
    page = RUNBOOK.read_text(encoding="utf-8", errors="replace")
    assert page.isascii(), "the runbook must read in a cp1252 console and editor"
    lowered = page.lower()
    assert "the easy way" in lowered, (
        "the runbook never mentions the switch inside the IDE at all"
    )
    easy = lowered.index("the easy way")
    launcher = lowered.index("start_ide_for_phone_exposed.bat")
    assert easy < launcher, (
        "the runbook puts the launcher above the easy way, so the reader does "
        "the five-minute route before they are told about the one-press route"
    )
    assert "phone mode" in lowered
    assert "scan" in lowered or "camera" in lowered, (
        "the easy way never says what the person actually does with the code"
    )


def test_the_runbook_tells_the_person_to_bookmark_it_and_how_to_revoke_it():
    """The two halves of Part A, on the page the person actually follows.

    The promise is worth nothing if nobody is told to bookmark it, and the
    revocation is worth nothing if the page still tells them to close the
    launcher window -- which is what it said before, and which stopped working
    the day the key started surviving restarts. BOTH polarities: the new
    instruction present, the stale one gone.
    """
    from server.phonemode import UI_TEXT

    page = RUNBOOK.read_text(encoding="utf-8", errors="replace")
    lowered = page.lower()

    assert "bookmark this address once" in lowered, (
        "the runbook never tells the person to bookmark the address, which is "
        "the whole promise of a key that survives a restart"
    )
    assert UI_TEXT["reset_key_label"].lower() in lowered, (
        "the runbook never names the button that changes the key"
    )
    assert "if the key leaks" in lowered, "the runbook lost its revocation section"
    leak = lowered.index("if the key leaks")
    section = lowered[leak:leak + 900]
    assert UI_TEXT["reset_key_label"].lower() in section, (
        "the leaked-key section does not name Reset key:\n%s" % page[leak:leak + 900]
    )
    assert "start it again" not in section, (
        "the leaked-key section still tells the person to restart the launcher "
        "window, which no longer changes the key"
    )


def test_the_launcher_says_the_switch_exists_too():
    """One state, two doors: somebody who double-clicks the launcher should
    learn, in that window, that they did not have to."""
    text = EXPOSED_LAUNCHER.read_text(encoding="ascii", errors="replace")
    assert text.isascii()
    assert "Phone mode" in text, (
        "the launcher window never mentions the switch inside the IDE"
    )


def test_the_new_selectors_are_written_down_where_a_smoke_tester_looks():
    """Every selector this slice adds, in the corpus every browser agent reads
    before its first tool call (sec-8.1)."""
    assert SELECTORS.exists(), "the phone-mode selector inventory is missing: %s" % SELECTORS
    page = SELECTORS.read_text(encoding="utf-8", errors="replace")
    assert page.isascii()
    for selector in (
        "#phone-mode-toggle", "#phone-mode-chip", "#phone-mode-chip-off",
        "#phone-mode-panel", "#phone-mode-switch-btn", "#phone-mode-problem",
        "#phone-mode-off-page", "#phone-mode-wifi-qr", "#phone-mode-wifi-copy",
        "#phone-mode-reset-btn",
    ):
        assert selector in page, "the selector inventory never names %s" % selector
    index = SELECTORS_README.read_text(encoding="utf-8", errors="replace")
    assert "phone-mode.md" in index, (
        "the selector inventory is not listed in the guide's own directory "
        "layout, so nothing leads a reader to it"
    )


def test_every_selector_the_guide_promises_is_one_the_components_create():
    """The other polarity: a selector inventory that promises an id nothing
    renders sends every smoke run looking for an element that was never there.
    """
    import re
    page = SELECTORS.read_text(encoding="utf-8", errors="replace")
    source = (TOGGLE_JS.read_text(encoding="utf-8", errors="replace")
              + PANEL_JS.read_text(encoding="utf-8", errors="replace"))
    promised = sorted(set(re.findall(r"#(phone-mode-[a-z0-9-]+)", page)))
    assert promised, "the inventory names no phone-mode ids at all"
    missing = [name for name in promised if name not in source]
    assert not missing, (
        "%d of %d promised selectors are created by nothing: %r"
        % (len(missing), len(promised), missing)
    )


def test_the_components_have_a_guide_entry():
    """sec-8.1: the guide ships with the module, in the same task."""
    assert FRONTEND_GUIDE.exists(), "the frontend guide entry is missing: %s" % FRONTEND_GUIDE
    page = FRONTEND_GUIDE.read_text(encoding="utf-8", errors="replace")
    assert page.isascii()
    for named in (
        "js/components/phone-mode-toggle.js",
        "js/components/phone-mode-panel.js",
        "js/components/phone-mode.css",
        "server/phonemode.py",
        "server/routes/phonemode.py",
        "tests/test_phonemode.py",
    ):
        assert named in page, "the guide never names %s" % named
    for section in ("## Purpose", "## Location", "## Public API", "## Error Modes",
                    "## Design Decisions", "## Known Quirks", "## See Also"):
        assert section in page, "the guide is missing the required section %r" % section


def test_the_components_render_in_every_state_they_can_be_in():
    """The renderer, EXECUTED -- not read, and not merely parsed.

    Everything above reads the two components as text, which proves the strings
    are right and proves nothing about whether the renderer runs. node --check
    is weaker still: it parses. tests/test_phone_mode_components.js walks both
    components through every state the panel can be in, against a DOM shim, and
    is run from here so the slice's one check line covers it.

    Mutation-proofed 2026-09-15 before it was trusted: a title that stops
    following the switch's state fails it, and so does a chip that can be
    hidden while phone mode is on.

    A missing node is a FAILURE, not a skip. A skip here would quietly remove
    the only place these components are ever executed.
    """
    import shutil
    import subprocess

    harness = REPO_ROOT / "tests" / "test_phone_mode_components.js"
    assert harness.exists(), "the render harness is missing: %s" % harness
    node = shutil.which("node")
    assert node, (
        "node is not on PATH, so the two phone-mode components are never "
        "executed by anything. Install Node and re-run; this is not a skip."
    )
    completed = subprocess.run(
        [node, str(harness)],
        capture_output=True, text=True, timeout=180, cwd=str(REPO_ROOT),
    )
    tail = (completed.stdout or "")[-4000:] + (completed.stderr or "")[-2000:]
    assert completed.returncode == 0, "the components failed to render:\n" + tail
    assert "0 failed" in (completed.stdout or ""), (
        "the harness did not report its own summary line, so its exit code is "
        "the only thing claiming it passed:\n" + tail
    )


def test_pressing_the_switch_is_the_whole_of_what_the_person_does(ide, wired):
    """The user story, end to end, over real sockets.

    Everything above measures a piece. This one does what the person does: it
    presses the switch through the real route, takes the url the panel would
    put under the code, opens exactly that url from the wifi, and then presses
    Off and finds the door shut. If this passes and any of the pieces is wrong,
    the pieces are wrong about something that does not matter.

    It is an acceptance test, not a behaviour driver: no production code was
    written for it.
    """
    from test_phoneaccess_bind import raw_request

    assert _json(raw_get("127.0.0.1", ide.port, "/api/phonemode"))["on"] is False

    pressed = _json(raw_request("POST", "127.0.0.1", ide.port, "/api/phonemode/on"))
    assert pressed["ok"] is True, pressed
    assert pressed["on"] is True
    url = pressed["wifi_url"]
    assert url.startswith("http://"), url

    rest = url.split("http://", 1)[1]
    hostport, _, path = rest.partition("/")
    host, _, port = hostport.partition(":")
    assert host == _lan(), "the panel prints %r, which is not this machine's wifi address" % host

    # The phone opens exactly the url the code encodes -- nothing typed, nothing
    # edited -- and the IDE answers.
    assert status_of(raw_get(host, int(port), "/" + path)) == 200

    # The same address without what the code carried is still refused.
    assert status_of(raw_get(host, int(port), "/")) == 403

    released = _json(raw_request("POST", "127.0.0.1", ide.port, "/api/phonemode/off"))
    assert released["ok"] is True
    assert released["on"] is False
    assert released["wifi_url"] == "", "the panel would still print a door that is shut"
    assert _address_is_free(int(port)), "the address is still held after Off"


# ------------------------------------------------- the second door (dash)
#
# Slice phonemode-dash: one switch, one key, TWO doors. Everything below is
# measured over a real socket on a real ephemeral port, exactly like the rest
# of this file, and every key assertion is made in BOTH POLARITIES (ADR-126) --
# a check that only showed the key being ACCEPTED would pass just as happily
# against a door with no lock on it at all, which is the defect the `phonemode`
# slice actually shipped once and R1 had to fix.


def _fake_loop(tmp_path):
    """A project root the loop will load: config, roster, runtime dir, page.

    A TEMPORARY loop, never this machine's real one. The real runtime directory
    holds the seat mailboxes and the loop's notes, and a test that served it --
    even on loopback, even for a moment -- would be publishing the thing this
    slice exists to put a key in front of.
    """
    import json
    import shutil

    root = tmp_path / "fakeproj"
    (root / "tools" / "cc-relay").mkdir(parents=True)
    runtime = tmp_path / "loopruntime"
    runtime.mkdir()
    (runtime / "dashboard.html").write_text(
        "<html><body>LOOP PAGE __CC_RELAY_TOKEN__</body></html>", encoding="utf-8")
    (runtime / "notes").mkdir()
    (runtime / "notes" / "private.md").write_text("seat notes", encoding="utf-8")
    shutil.copyfile(REPO_ROOT / "tools" / "cc-relay" / "roster-default.json",
                    root / "tools" / "cc-relay" / "roster-default.json")
    (root / "tools" / "cc-relay" / "ccrelay.config.json").write_text(json.dumps({
        "runtime_dir": str(runtime),
        "roster_file": "tools/cc-relay/roster-default.json",
    }), encoding="utf-8")
    return root


def _door(root, port=0):
    """A DashboardDoor on an EPHEMERAL port by default.

    It is handed the switch's own timing contract and sentence-picker, the way
    ``PhoneMode`` hands them over in production -- so a change to either is
    measured here rather than quietly diverging.
    """
    from server.phonedash import DashboardDoor
    from server.phonemode import SHUTDOWN_POLL_SEC, THREAD_JOIN_SEC, _problem_for

    return DashboardDoor(SHUTDOWN_POLL_SEC, THREAD_JOIN_SEC, _problem_for,
                         port=port, project_root=root)


@pytest.fixture()
def two_doors(key_home, tmp_path):
    """Phone mode with a loop door attached, always left off."""
    from server.phonemode import PhoneMode

    door = _door(_fake_loop(tmp_path))
    mode = PhoneMode(_base_handler(), port=0, dashboard_door=door)
    try:
        yield mode, door
    finally:
        mode.turn_off()


def test_turning_phone_mode_on_opens_the_loop_door_too(two_doors):
    mode, door = two_doors
    assert mode.turn_on()["ok"] is True
    assert door.is_open is True, "the switch was turned on and only one door opened"
    assert door.port and door.port != mode.port, (
        "the loop is being served on the IDE's own listener, so it cannot be "
        "closed or refused separately from it"
    )


def test_the_loop_door_refuses_without_the_key_and_answers_with_it(two_doors):
    """BOTH polarities, and the refusal is the half that matters.

    Without this direction the test would pass against a door standing wide
    open -- and what is behind this one is the whole relay runtime directory,
    not a page.
    """
    mode, door = two_doors
    mode.turn_on()

    refused_raw = raw_get("127.0.0.1", door.port, "/dashboard.html")
    assert status_of(refused_raw) == 403, (
        "the loop door served its page to a caller with no key"
    )

    allowed_raw = raw_get("127.0.0.1", door.port,
                          "/dashboard.html?%s=%s" % (TOKEN_QUERY_KEY, mode.key))
    assert status_of(allowed_raw) == 200
    assert "LOOP PAGE" in allowed_raw, "the key opened something, but not the loop page"

    wrong = raw_get("127.0.0.1", door.port,
                    "/dashboard.html?%s=%s" % (TOKEN_QUERY_KEY, "wrong-" + mode.key))
    assert status_of(wrong) == 403, "a key that is merely the right SHAPE was accepted"


def test_one_key_opens_both_doors(two_doors):
    """The same string, measured at both listeners -- not two keys that happen
    to be equal, and not a claim read off the panel's own state."""
    mode, door = two_doors
    mode.turn_on()
    key = mode.key

    ide = raw_get("127.0.0.1", mode.port, "/?%s=%s" % (TOKEN_QUERY_KEY, key))
    loop = raw_get("127.0.0.1", door.port,
                   "/dashboard.html?%s=%s" % (TOKEN_QUERY_KEY, key))
    assert status_of(ide) == 200
    assert status_of(loop) == 200


def test_the_loop_door_serves_no_index_of_the_runtime_directory(two_doors):
    """The key is not also a browsable map -- nor a named read of the room.

    THIS TEST CHANGED WITH THE RULING, and the half that changed is named
    here so the next reader does not think it drifted. Suppressing the index
    was R1's, and it stands. What is new is the second half: a NAMED file the
    page does not reference is refused too, because the ruling is that the
    exposed door serves the dashboard and nothing else. The page is still
    served, which is the polarity that keeps this from passing against a door
    that refuses everything.
    """
    mode, door = two_doors
    mode.turn_on()
    keyed = "?%s=%s" % (TOKEN_QUERY_KEY, mode.key)

    listing = raw_get("127.0.0.1", door.port, "/notes/" + keyed)
    assert status_of(listing) == 404, "the wifi door handed out a directory listing"

    named = raw_get("127.0.0.1", door.port, "/notes/private.md" + keyed)
    assert status_of(named) == 404, (
        "the wifi door served a named file out of the loop's runtime "
        "directory that the dashboard page never asks for"
    )

    page = raw_get("127.0.0.1", door.port, "/dashboard.html" + keyed)
    assert status_of(page) == 200, (
        "narrowing the room also shut the door: the page itself is refused"
    )


@pytest.mark.parametrize("first", ["loop", "ide"])
def test_reset_key_revokes_both_doors_whichever_is_checked_first(two_doors, first):
    """ADR-126 on the RESET: the OLD key must be REFUSED at BOTH doors.

    Parametrised on the order the two doors are checked in because the doors
    share one gate object: an implementation that rearmed only the door it
    happened to look at first would pass one order and fail the other, and a
    single-order test would have a fifty-fifty chance of never noticing.
    """
    mode, door = two_doors
    mode.turn_on()
    old = mode.key

    assert mode.reset_key()["ok"] is True
    new = mode.key
    assert new != old, "reset_key did not change the key at all"

    ide_old = "/?%s=%s" % (TOKEN_QUERY_KEY, old)
    loop_old = "/dashboard.html?%s=%s" % (TOKEN_QUERY_KEY, old)
    order = [("loop", door.port, loop_old), ("ide", mode.port, ide_old)]
    if first == "ide":
        order.reverse()
    for name, port, path in order:
        assert status_of(raw_get("127.0.0.1", port, path)) == 403, (
            "the OLD key still opens the %s door after Reset key" % name
        )

    assert status_of(raw_get("127.0.0.1", mode.port,
                             "/?%s=%s" % (TOKEN_QUERY_KEY, new))) == 200
    assert status_of(raw_get("127.0.0.1", door.port,
                             "/dashboard.html?%s=%s" % (TOKEN_QUERY_KEY, new))) == 200


def test_turning_phone_mode_off_closes_the_loop_door_within_a_second(two_doors):
    """Measured AT the loop door, never inferred from the IDE's.

    The one-second contract is the switch's promise and it now has two doors to
    keep it at. A flag is not evidence: this reconnects.
    """
    mode, door = two_doors
    mode.turn_on()
    loop_port, ide_port = door.port, mode.port

    started = time.time()
    mode.turn_off()
    elapsed = time.time() - started

    assert refused("127.0.0.1", loop_port, timeout=1), (
        "phone mode says off and the loop door is still answering"
    )
    assert refused("127.0.0.1", ide_port, timeout=1)
    assert elapsed < 1.0, "both doors took %.2fs to close" % elapsed


def test_a_door_that_did_not_open_is_reported_and_never_claimed(key_home, tmp_path):
    """>>> THE FAILURE PATH, PROVED BY HOLDING THE PORT FIRST. <<<

    The holder sets SO_REUSEADDR, because that is what a holder looks like in
    real life -- stock ``ThreadingHTTPServer`` sets it, so the loop's OWN
    loopback dashboard is exactly such a holder. MEASURED on this machine
    2026-09-16: against a holder like that, a second wildcard bind SUCCEEDS
    SILENTLY unless the second socket refuses to re-use the address. So this
    test fails if ``build_server`` ever stops turning re-use off for the
    exposed door, and what it would be reporting then is a panel showing a
    person a code for a door that belongs to another program.

    Phone mode itself still turns ON: the IDE door opened, and one door failing
    is not the switch failing.
    """
    from server import phonedash
    from server.phonemode import PhoneMode

    root = _fake_loop(tmp_path)

    holder = socket.socket()
    holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    holder.bind(("0.0.0.0", 0))
    holder.listen(1)
    held = holder.getsockname()[1]
    blocked = PhoneMode(_base_handler(), port=0,
                        dashboard_door=_door(root, port=held))
    try:
        assert blocked.turn_on()["ok"] is True, "one shut door failed the whole switch"
        assert blocked.port is not None, "the IDE door did not open either"
        state = blocked.state(loopback=True)
        assert state["loop_problem"] == phonedash.LOOP_ADDRESS_TAKEN, (
            "the panel was given %r for a port another program holds"
            % state["loop_problem"]
        )
        assert state["loop_url"] == "", (
            "the panel was handed an address for a door that did not open -- "
            "the dead code the plan forbids"
        )
    finally:
        blocked.turn_off()
        holder.close()


def test_a_pc_with_no_loop_on_it_is_told_so_and_nothing_breaks(key_home, tmp_path):
    """Most PCs running the IDE have no loop on them. That is an ordinary
    state, not an error, so it is a sentence and the switch carries on."""
    from server import phonedash
    from server.phonemode import PhoneMode

    bare = tmp_path / "no-loop-here"
    bare.mkdir()
    mode = PhoneMode(_base_handler(), port=0, dashboard_door=_door(bare))
    try:
        assert mode.turn_on()["ok"] is True
        state = mode.state(loopback=True)
        assert state["loop_problem"] == phonedash.NO_LOOP_HERE
        assert state["loop_url"] == ""
    finally:
        mode.turn_off()


def test_a_loop_that_never_drew_its_page_shows_a_sentence_not_a_dead_code(key_home, tmp_path):
    """The plan's edge case, in its own words: a dead code the person scans and
    gets nothing from is worse than no code."""
    from server import phonedash
    from server.phonemode import PhoneMode

    root = _fake_loop(tmp_path)
    import json
    config = root / "tools" / "cc-relay" / "ccrelay.config.json"
    runtime = json.loads(config.read_text(encoding="utf-8"))["runtime_dir"]
    (Path(runtime) / "dashboard.html").unlink()

    mode = PhoneMode(_base_handler(), port=0, dashboard_door=_door(root))
    try:
        assert mode.turn_on()["ok"] is True
        state = mode.state(loopback=True)
        assert state["loop_problem"] == phonedash.NO_LOOP_PAGE
        assert state["loop_url"] == ""
    finally:
        mode.turn_off()


def test_the_panel_never_gets_a_loop_address_and_a_problem_at_once(two_doors):
    """Exactly one of the two is ever non-empty. A panel holding both would
    have to choose, and whichever it chose would be wrong half the time."""
    mode, door = two_doors

    off = mode.state(loopback=True)
    assert (off["loop_url"], off["loop_problem"]) == ("", "")

    mode.turn_on()
    on = mode.state(loopback=True)
    assert on["loop_url"] and not on["loop_problem"]
    assert mode.key in on["loop_url"], "the loop address does not carry the key"
    assert "/dashboard.html" in on["loop_url"], (
        "the loop address points at a directory, which the wifi door now 404s"
    )

    mode.turn_off()
    after = mode.state(loopback=True)
    assert (after["loop_url"], after["loop_problem"]) == ("", ""), (
        "a stale loop address or excuse survived the switch being turned off"
    )


def test_the_loop_code_is_a_code_the_route_will_actually_serve(two_doors):
    """The third code exists in ONE place. ``server/routes/phonemode.py`` reads
    ``QR_KINDS``, so this pins the set the panel may ask for to the set the
    route will draw -- the two cannot drift apart into a code that renders a
    404."""
    from server import phonemode as pm

    mode, door = two_doors
    assert "loop" in pm.QR_KINDS
    mode.turn_on()
    drawn = mode.qr_for("loop")
    assert drawn, "the loop code did not draw while the loop door was open"
    assert mode.loop_url() in drawn, (
        "the picture is not a picture of the loop's own address"
    )


def test_the_loop_doors_sentences_are_in_words_the_reader_knows():
    """The same bar every other string in this feature is held to, applied to
    the module that owns the second door's sentences."""
    from test_phoneaccess_bind import forbidden_words_in
    from server import phonedash

    inspected = {}
    for name in ("NO_LOOP_HERE", "NO_LOOP_PAGE", "LOOP_ADDRESS_TAKEN",
                 "LOOP_COULD_NOT_OPEN"):
        inspected[name] = getattr(phonedash, name)
    assert len(inspected) == 4

    offenders = []
    for where, value in sorted(inspected.items()):
        assert value.isascii(), "%s is not ASCII: %r" % (where, value)
        for hit in forbidden_words_in(value):
            offenders.append("%s says %r in: %s" % (where, hit, value))
    assert not offenders, (
        "%d of %d sentences the loop door shows use a word the reader has "
        "never heard:\n%s" % (len(offenders), len(inspected), "\n".join(offenders))
    )


# --------------------------------------------------------- the exposed room
#
# >>> THE DOOR IS JUDGED BY WHAT IS BEHIND IT, NOT BY ITS LOCK. <<<
#
# The tests above prove the KEY works on both doors. These prove the ROOM
# behind the second one is the dashboard and not the loop's whole runtime
# directory -- 5,623 files on this machine when the gate was written,
# including the seat mailboxes, the event log, the notes, and two backup
# copies of a file that is gitignored precisely so it never travels.
#
# WITH THE KEY, EVERY TIME. The key is not the question here and a test that
# withheld it would be answering the previous question again.


#: The names the ruling enumerated, and the reason each one is in the fake
#: runtime directory below: a 404 for a file that is not there proves nothing
#: at all, so every one of these is CREATED and then asked for.
#: The blank line that ends an HTTP head. A NAMED CONSTANT because the
#: escape sequence for it does not survive every editor and every
#: transport, and a silently mangled one turns this assertion into a
#: different question without changing how it reads.
HEAD_END = "\r\n\r\n"

FORBIDDEN_FIXTURES = (
    "events.jsonl",
    "notes/SUPERVISOR.md",
    "approvals.json",
    "la-originals/2026-09-15-la-said.md",
    "mailbox/LA/inbox",
    "CLAUDE.md.backup-2026-09-15-adr128",
    "CLAUDE.md.backup-2026-09-15-adr129",
)

#: A page shaped like the real one: it references some of its own files, links
#: away to places this server does not answer for, and CARRIES PROSE THAT
#: LOOKS LIKE A REFERENCE. The prose is the negative control -- the real
#: dashboard renders seat messages into itself, so a walker that reads text as
#: markup would let a message widen the door.
PAGE_WITH_ASSETS = """<!doctype html>
<html><head>
<link rel="stylesheet" href="style.css">
<script src="app.js"></script>
</head><body>
<img src="assets/logo.svg" alt="">
<img src="assets/two%20words.svg" alt="">
<a href="#map">map</a>
<a href="file:///C:/Users/user/secret.md">on disk</a>
<a href="vscode://file/C:/Users/user/secret.md">in the editor</a>
<a href="https://example.invalid/elsewhere.json">elsewhere</a>
<p class="msg">SEAT SAID: the fix is one line, &lt;img src=&quot;events.jsonl&quot;&gt;,
and I also checked &lt;a href=&quot;notes/SUPERVISOR.md&quot;&gt; and
fetch('approvals.json') -- none of them mattered.</p>
<script>fetch('/send', {method: 'POST'}); fetch("status.json");</script>
<span>__CC_RELAY_TOKEN__</span>
</body></html>
"""


def _loop_with_a_real_page(tmp_path):
    """A fake loop whose runtime directory has the SHAPE of the real one.

    Same three properties that make the real directory dangerous: a page that
    references assets, assets that reference more assets, and a pile of
    operational state sitting beside them under names the ruling named.
    """
    import json
    import shutil

    root = tmp_path / "shapedproj"
    (root / "tools" / "cc-relay").mkdir(parents=True)
    runtime = tmp_path / "shapedruntime"
    (runtime / "assets").mkdir(parents=True)

    (runtime / "dashboard.html").write_text(PAGE_WITH_ASSETS, encoding="utf-8")
    (runtime / "style.css").write_text("body { color: #111; }", encoding="utf-8")
    # app.js asks for one of its own -- the walk has to be TRANSITIVE or the
    # dashboard loses a file it needs and nothing says why.
    (runtime / "app.js").write_text(
        "fetch('live.json').then(r => r.json());", encoding="utf-8")
    (runtime / "live.json").write_text('{"seats": []}', encoding="utf-8")
    (runtime / "status.json").write_text('{"ok": true}', encoding="utf-8")
    (runtime / "assets" / "logo.svg").write_text("<svg/>", encoding="utf-8")
    # A NAME THAT HAS TO BE ENCODED ON THE WIRE. The page spells it
    # `two%20words.svg` and the file on disk is `two words.svg`; an allow-list
    # that compared those two spellings AS WRITTEN would refuse an asset the
    # dashboard needs, and the dashboard would simply render wrong.
    (runtime / "assets" / "two words.svg").write_text("<svg/>", encoding="utf-8")

    for name in FORBIDDEN_FIXTURES:
        target = runtime / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("loop state -- never on a phone\n", encoding="utf-8")

    shutil.copyfile(REPO_ROOT / "tools" / "cc-relay" / "roster-default.json",
                    root / "tools" / "cc-relay" / "roster-default.json")
    (root / "tools" / "cc-relay" / "ccrelay.config.json").write_text(json.dumps({
        "runtime_dir": str(runtime),
        "roster_file": "tools/cc-relay/roster-default.json",
    }), encoding="utf-8")
    return root, runtime


def _files_under(runtime):
    """Every file in the directory, as the path a browser would ask for."""
    import os

    found = set()
    for folder, _dirs, names in os.walk(runtime):
        for name in names:
            rel = os.path.relpath(os.path.join(folder, name), runtime)
            found.add("/" + rel.replace(os.sep, "/"))
    return found


class _Referenced(HTMLParser):
    """The page's own references, read with a REAL HTML PARSER.

    >>> DELIBERATELY NOT THE PRODUCTION WALKER. <<<

    ``serve_http``'s boundary is derived with regular expressions. If this
    test asked that same code what the page references, the assertion below
    would compare the shipped answer with itself and pass however wrong both
    were. An HTML parser reaches the same question by a different road, so
    agreement between them is evidence.
    """

    URL_ATTRS = ("src", "href", "data", "poster", "action")

    def __init__(self):
        HTMLParser.__init__(self)
        self.urls = []
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self._in_script = True
        for name, value in attrs:
            if name.lower() in self.URL_ATTRS and value:
                self.urls.append(value)

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_script = False

    def handle_data(self, data):
        # Script TEXT, never page text: a fetch() written in prose is prose.
        if self._in_script:
            self.urls.extend(re.findall(r"""fetch\(\s*["']([^"']+)["']""", data))


def _references_of(runtime, document="/dashboard.html", seen=None):
    """Walk the page and everything it pulls in, transitively."""
    import posixpath

    seen = set() if seen is None else seen
    if document in seen:
        return seen
    seen.add(document)
    local = runtime / document.lstrip("/")
    if not local.is_file():
        return seen
    text = local.read_text(encoding="utf-8", errors="replace")
    parser = _Referenced()
    parser.feed(text)
    urls = list(parser.urls)
    if local.suffix in (".js", ".json", ".css"):
        urls += re.findall(r"""fetch\(\s*["']([^"']+)["']""", text)
    for url in urls:
        if not url or url.startswith("#") or url.startswith("//"):
            continue
        if ":" in url.split("/", 1)[0]:
            continue
        resolved = posixpath.normpath(
            url if url.startswith("/")
            else posixpath.join(posixpath.dirname(document), url))
        resolved = urllib.parse.unquote(resolved)
        if (runtime / resolved.lstrip("/")).is_file():
            _references_of(runtime, resolved, seen)
    return seen


@pytest.fixture()
def shaped_door(key_home, tmp_path):
    """Phone mode with a loop door onto a runtime directory shaped like the
    real one. Always left off."""
    from server.phonemode import PhoneMode

    root, runtime = _loop_with_a_real_page(tmp_path)
    door = _door(root)
    mode = PhoneMode(_base_handler(), port=0, dashboard_door=door)
    try:
        yield mode, door, runtime
    finally:
        mode.turn_off()


def _served_with_the_key(mode, door, paths):
    """Which of ``paths`` the wifi door answers 200 for, WITH the key."""
    keyed = "?%s=%s" % (TOKEN_QUERY_KEY, mode.key)
    served = set()
    for path in sorted(paths):
        # ENCODED ON THE WIRE, COMPARED DECODED. A request line carrying a raw
        # space is not a request line at all, so the encoding is not optional;
        # and the set has to be keyed on one spelling or the comparison below
        # is about percent signs rather than about files.
        raw = raw_get("127.0.0.1", door.port,
                      urllib.parse.quote(path) + keyed)
        if status_of(raw) == 200:
            served.add(path)
    return served


def test_the_wifi_door_serves_the_page_and_exactly_what_the_page_asks_for(
        shaped_door):
    """>>> EQUALS, NOT "IS A SUBSET OF". <<<

    Both directions are failures and only an equality catches both. A file
    served that the page never asked for is the hole this slice exists to
    close; a file the page asks for and cannot fetch is a dashboard that
    renders wrong on the phone and says nothing about why.

    The expected set is WALKED OUT OF THE PAGE by this test, with an HTML
    parser rather than the shipped regexes -- so this is two answers to one
    question being compared, not the code agreeing with itself. The served
    set is MEASURED over a real socket, one request per file in the
    directory, not read off the handler class.
    """
    mode, door, runtime = shaped_door
    mode.turn_on()

    on_disk = _files_under(runtime)
    expected = {p for p in _references_of(runtime) if p in on_disk}
    assert "/dashboard.html" in expected
    assert len(expected) == 7, (
        "the fixture page stopped referencing what this test is about: %s"
        % sorted(expected)
    )
    assert on_disk - expected, "the fixture has nothing to withhold"

    served = _served_with_the_key(mode, door, on_disk)

    assert served == expected, (
        "the wifi door's read surface is not the page's own references.\n"
        "  served but never referenced (a hole): %s\n"
        "  referenced but refused (a broken dashboard): %s"
        % (sorted(served - expected), sorted(expected - served))
    )


def test_a_referenced_name_that_needs_encoding_is_still_served(shaped_door):
    """The quiet half of an allow-list defect: the DASHBOARD breaking.

    The page asks for `assets/two%20words.svg`; the file on disk is
    `assets/two words.svg`. A boundary that compared the request's spelling
    with the walk's spelling would refuse it, the image would not render, and
    nothing anywhere would say why -- the door would look perfectly healthy.
    """
    mode, door, runtime = shaped_door
    mode.turn_on()
    keyed = "?%s=%s" % (TOKEN_QUERY_KEY, mode.key)

    assert (runtime / "assets" / "two words.svg").is_file()
    encoded = status_of(raw_get("127.0.0.1", door.port,
                                "/assets/two%20words.svg" + keyed))
    assert encoded == 200, (
        "the page references this file and the door refused it (%d)" % encoded)

    # And the encoding is not a way IN: the same trick on a file the page
    # never references is still refused.
    sneaky = status_of(raw_get("127.0.0.1", door.port,
                               "/events%2Ejsonl" + keyed))
    assert sneaky == 404, "an encoded spelling of a refused name was served"


def test_the_wifi_door_404s_the_loops_own_state_even_for_a_caller_with_the_key(
        shaped_door):
    """The named ones, one by one, and every CLAUDE.md copy by walking for it.

    >>> 404 AND NOT 403, ASSERTED AS A CODE. <<< A 403 answers "that exists
    and you may not have it", which hands a prober the map this slice took
    away. And each file is CREATED FIRST and asserted present, because a 404
    for a name that was never there is not a refusal, it is an absence.
    """
    mode, door, runtime = shaped_door
    mode.turn_on()
    keyed = "?%s=%s" % (TOKEN_QUERY_KEY, mode.key)

    claude_copies = sorted(p for p in _files_under(runtime) if "CLAUDE.md" in p)
    assert len(claude_copies) >= 2, (
        "the real runtime directory held two backup copies of CLAUDE.md; the "
        "fixture must hold at least as many for this to be the same test"
    )
    asked = sorted(set(["/" + n for n in FORBIDDEN_FIXTURES] + claude_copies))

    refused_wrongly = []
    for path in asked:
        assert (runtime / path.lstrip("/")).is_file(), (
            "%s is not on disk, so refusing it proves nothing" % path)
        code = status_of(raw_get("127.0.0.1", door.port, path + keyed))
        if code != 404:
            refused_wrongly.append("%s -> %d" % (path, code))
    assert not refused_wrongly, (
        "%d of %d files the ruling named are not answered 404 with the key: %s"
        % (len(refused_wrongly), len(asked), refused_wrongly))

    # And the directories holding them, which used to render as an index.
    for folder in ("/mailbox/", "/la-originals/", "/notes/", "/"):
        code = status_of(raw_get("127.0.0.1", door.port, folder + keyed))
        assert code == 404, "%s answered %d" % (folder, code)


def test_prose_in_a_message_cannot_widen_what_the_wifi_door_serves(shaped_door):
    """The negative control for the derivation itself.

    The dashboard renders seat messages INTO the page. The fixture page
    carries a message that says, in escaped text, exactly what a reference to
    the loop's state would look like -- ``&lt;img src=&quot;events.jsonl&quot;``
    and a ``fetch('approvals.json')`` in a paragraph. A walker that read text
    as markup would serve all three, and every other test here would still be
    green, because they all pass for a door whose set is merely SMALL.
    """
    mode, door, runtime = shaped_door
    mode.turn_on()
    keyed = "?%s=%s" % (TOKEN_QUERY_KEY, mode.key)

    page = (runtime / "dashboard.html").read_text(encoding="utf-8")
    for named in ("events.jsonl", "notes/SUPERVISOR.md", "approvals.json"):
        assert named in page, (
            "the control is gone: the page no longer mentions %s in prose, so "
            "this test can no longer tell a text-reader from a markup-reader"
            % named)
        assert status_of(raw_get("127.0.0.1", door.port,
                                 "/" + named + keyed)) == 404, (
            "prose naming %s opened it" % named)


def test_a_phone_browsers_head_of_the_page_reports_the_length_it_would_get(
        shaped_door):
    """A phone browser issues HEAD; the inherited one answers the wrong length.

    The page is served with this process's token substituted into it, so the
    bytes on the wire are NOT the bytes on disk. The three-way assertion is
    the discriminator: equal to what GET sends, and DIFFERENT from the file's
    own size -- an inherited ``do_HEAD`` passes the first and fails the second.
    """
    mode, door, runtime = shaped_door
    mode.turn_on()
    keyed = "/dashboard.html?%s=%s" % (TOKEN_QUERY_KEY, mode.key)

    got = raw_get("127.0.0.1", door.port, keyed)
    assert status_of(got) == 200
    head = raw_request("HEAD", "127.0.0.1", door.port, keyed)
    assert status_of(head) == 200

    get_len = int(dict(served_headers(got))["content-length"])
    head_len = int(dict(served_headers(head))["content-length"])
    on_disk = (runtime / "dashboard.html").stat().st_size

    assert head_len == get_len, (
        "HEAD promised %d bytes and GET sent %d" % (head_len, get_len))
    assert head_len != on_disk, (
        "HEAD reported the file's own size (%d), which is the bytes BEFORE "
        "the token was substituted -- the inherited do_HEAD, not this one"
        % on_disk)
    assert head.split("\r\n\r\n", 1)[1] == "", "HEAD sent a body"
    assert len(got.split("\r\n\r\n", 1)[1].encode("utf-8")) == get_len


def test_a_head_of_the_loops_own_state_is_refused_like_a_get_of_it(shaped_door):
    """The allow-list covers the verb a phone uses to ask 'is it there?'.

    Without this, HEAD would be the way around the whole slice: same file,
    same key, different verb, and the answer tells you whether it exists.
    """
    mode, door, _runtime = shaped_door
    mode.turn_on()
    keyed = "?%s=%s" % (TOKEN_QUERY_KEY, mode.key)

    for name in FORBIDDEN_FIXTURES:
        refusal = raw_request("HEAD", "127.0.0.1", door.port,
                              "/" + name + keyed)
        code = status_of(refusal)
        assert code == 404, "HEAD /%s answered %d" % (name, code)
        # AND NO BODY ON THE REFUSAL. `_not_found` leans on `send_error`
        # suppressing the body for HEAD; that is CPython's behaviour and not
        # this repo's, so it is measured here rather than assumed forever.
        assert refusal.split(HEAD_END, 1)[1] == "", (
            "the refusal of HEAD /%s carried a body" % name)

    allowed = status_of(raw_request("HEAD", "127.0.0.1", door.port,
                                    "/style.css" + keyed))
    assert allowed == 200, (
        "HEAD is refusing a file the page references, so the allow-list is "
        "not the same set for both verbs")


def test_a_path_that_walks_out_of_the_allowed_set_is_refused_too(shaped_door):
    """``/notes/../events.jsonl`` names an allowed-looking path and an
    unallowed file. Both sides of the comparison are spelled the same way so
    this cannot be the way in."""
    mode, door, _runtime = shaped_door
    mode.turn_on()
    keyed = "?%s=%s" % (TOKEN_QUERY_KEY, mode.key)

    for path in ("/notes/../events.jsonl", "/./events.jsonl",
                 "/assets/../events.jsonl"):
        code = status_of(raw_get("127.0.0.1", door.port, path + keyed))
        assert code == 404, "%s answered %d" % (path, code)

    # And the same spelling in the ALLOWED direction still reaches the page,
    # so this is a normalisation and not a blanket refusal of odd paths.
    code = status_of(raw_get("127.0.0.1", door.port,
                             "/assets/../dashboard.html" + keyed))
    assert code == 200, "a normalised path to the page was refused (%d)" % code


def test_the_loopback_dashboard_still_serves_the_whole_runtime_directory():
    """>>> THE POLARITY THAT OUTRANKS THE FIX. <<<

    The loop's own dashboard is a different door with a different audience,
    and narrowing it is a separate slice that has not been ruled on. This is
    the test that goes red if this slice quietly narrowed it: the loopback
    server, built with NO gate, still answers for a file the page never
    references.
    """
    import sys as _sys
    import threading as _threading

    relay_lib = REPO_ROOT / "tools" / "cc-relay"
    if str(relay_lib) not in _sys.path:
        _sys.path.insert(0, str(relay_lib))
    from lib import serve_http as servelib

    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        runtime = Path(folder)
        (runtime / "dashboard.html").write_text(
            "<html>LOOP __CC_RELAY_TOKEN__</html>", encoding="utf-8")
        (runtime / "notes").mkdir()
        (runtime / "notes" / "private.md").write_text("notes", encoding="utf-8")

        server = servelib.build_server(runtime, ("LA",), port=0,
                                       host="127.0.0.1")
        port = server.server_address[1]
        thread = _threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            unreferenced = raw_get("127.0.0.1", port, "/notes/private.md")
            page = raw_get("127.0.0.1", port, "/dashboard.html")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    assert status_of(page) == 200, "the loopback dashboard stopped serving"
    assert status_of(unreferenced) == 200, (
        "this slice narrowed the LOOPBACK door as well. That door was ruled "
        "out of scope -- it is the `dashfiles` finding, not this one."
    )


def test_a_launcher_held_start_opens_the_loop_door_too(key_home, tmp_path):
    """Both wires in one test, which is the thing that was missing.

    ``launcher_gate=`` and ``dashboard_door=`` had three and four call sites
    in this file and ZERO overlap, so nothing constructed the combination the
    behaviour was claimed for.

    >>> THIS IS THE FIX (servehost, 2026-09-16), NOT THE FLOOR IT REPLACES. <<<
    Before it, a launcher-held start left BOTH ``loop_url`` and
    ``loop_problem`` blank while phone mode was ON -- the panel said nothing
    at all about a door nobody tried, the worst of the three states
    ``state()`` distinguishes. The invariant this test proves: a
    launcher-locked start opens the loop door on the SAME call the switch
    makes, so the panel always has either an address or a reason.
    """
    from server.phoneaccess import PhoneAccessGate
    from server.phonemode import PhoneMode

    # A WILDCARD BIND HOST, because that is what arms the gate -- the same
    # construction `server.py` performs for an exposed launcher start, and the
    # same one `test_a_launcher_held_start_can_still_change_its_key` uses.
    gate = PhoneAccessGate("0.0.0.0")
    assert gate.armed is True, "the fixture did not build a launcher-held gate"
    root, _runtime = _loop_with_a_real_page(tmp_path)
    door = _door(root)
    mode = PhoneMode(_base_handler(), port=0, launcher_gate=gate,
                     dashboard_door=door)
    try:
        assert mode.is_on is True, "a launcher-held start is on by definition"
        assert mode.locked_by_launcher is True
        assert door.is_open is True, (
            "the launcher-locked start never opened the loop door -- the "
            "panel would show neither an address nor a reason for it"
        )
        state = mode.state(loopback=True)
        assert state["loop_url"], (
            "the door opened but the panel has no address for it: %r" % (state,)
        )
        assert state["loop_problem"] == "", (
            "the door opened; a problem sentence beside it would be a lie: %r"
            % (state,)
        )
        assert mode.key in state["loop_url"], (
            "the loop address does not carry the launcher's own key"
        )
        # The switch is a no-op here: the door is already open (opened by
        # __init__, not by this call), so pressing it must not close and
        # reopen it, or spawn a second listener on a second port.
        before_port = door.port
        assert mode.turn_on()["ok"] is True
        assert door.port == before_port, (
            "pressing the switch under a launcher hold moved the loop door"
        )
    finally:
        mode.turn_off()
        door.close()


def test_a_launcher_held_start_that_cannot_open_the_door_says_why(key_home, tmp_path):
    """The other polarity, and it is the point of the invariant.

    Force the door to fail to open (no loop configured at the project root
    the door is pointed at) under a launcher-held start, and require the
    panel to carry the REASON rather than say nothing.
    """
    from server import phonedash
    from server.phoneaccess import PhoneAccessGate
    from server.phonemode import PhoneMode

    gate = PhoneAccessGate("0.0.0.0")
    assert gate.armed is True, "the fixture did not build a launcher-held gate"
    bare = tmp_path / "no-loop-here"
    bare.mkdir()
    door = _door(bare)
    mode = PhoneMode(_base_handler(), port=0, launcher_gate=gate,
                     dashboard_door=door)
    try:
        assert mode.locked_by_launcher is True
        assert door.is_open is False, "there is no loop config at this root to open"
        state = mode.state(loopback=True)
        assert state["loop_url"] == "", (
            "a door that never opened has no address: %r" % (state,)
        )
        assert state["loop_problem"] == phonedash.NO_LOOP_HERE, (
            "the panel is blank where a reason belongs: %r" % (state,)
        )
    finally:
        mode.turn_off()
        door.close()
