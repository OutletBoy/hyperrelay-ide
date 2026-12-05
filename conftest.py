"""Repo-root pytest conftest.

Track-3 S1b-m / ADR-038: arm the F1 anti-flatten guard in its DEV/CI posture for
the whole test suite. ``HYPERRELAY_GUARD_RAISE=1`` makes ``save_chat_messages``
RAISE on a flatten attempt (caller passes ``chat_uuid=None`` over a wrapped chat)
instead of silently preserving -- so a flatten bug becomes a red test before it
ships (the PRIMARY, pipeline-independent defense per ADR-038). Production (the var
unset) stays PRESERVE + OBSERVE. ``setdefault`` so a test that needs prod mode can
``monkeypatch.delenv`` it for the duration of that test.
"""
import ipaddress
import os
import socket
import sys
import tempfile
import threading
import time

import pytest

os.environ.setdefault("HYPERRELAY_GUARD_RAISE", "1")

# tiktoken keeps its downloaded encodings in <temp>/data-gym-cache. The stray
# temp fixture below moves <temp> into pytest's own folder for the session, so
# every run missed the cache and downloaded the encodings again (found by the
# no-network guard, stopkill-b). Read here, before the move: the machine's
# temp folder, where the app itself keeps them.
os.environ.setdefault("TIKTOKEN_CACHE_DIR", os.path.join(tempfile.gettempdir(), "data-gym-cache"))


# ---------------------------------------------------------------------------
# No test reaches the network (lesson 140, ADR-155; plan
# docs/PLANS/ide-chat-experience/2026-10-29-stopkill-b-stop-closes-every-side-call.md).
# A name lookup for anything but this machine is refused in the test run, and
# the test that tried fails at its end -- even when the code under test caught
# the refusal and carried on. A test that truly needs the network is marked
# ``live`` and is left out of the default run (pytest.ini).
# ---------------------------------------------------------------------------

_LOCAL_NAMES = frozenset({"localhost", "localhost.localdomain", "ip6-localhost",
                          "ip6-loopback"})
_net_lock = threading.Lock()
_net_tries: list = []            # refused lookups, in order, for the whole session
_net_open = {"live": False}      # True while a ``live`` test runs


def _host_text(host) -> str:
    if isinstance(host, (bytes, bytearray)):
        return bytes(host).decode("ascii", "replace")
    return "" if host is None else str(host)


_own: dict = {}


def _own_addresses() -> frozenset:
    """This machine's own addresses (its Wi-Fi address included -- the phone
    tests serve on it), read once with the real resolver: the machine's own
    name resolves on the machine. Plus the address it would send from, read
    from a UDP socket's connect (no packet is sent)."""
    if "addresses" not in _own:
        found = set()
        real = getattr(socket.getaddrinfo, "__wrapped__", socket.getaddrinfo)
        try:
            found.update(info[4][0] for info in real(socket.gethostname(), None))
        except OSError:
            pass
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect(("192.0.2.1", 9))     # TEST-NET-1: never routed, nothing sent
                found.add(probe.getsockname()[0])
        except OSError:
            pass
        _own["addresses"] = frozenset(a.split("%", 1)[0].lower() for a in found)
    return _own["addresses"]


def is_this_machine(host) -> bool:
    """True for a lookup that never leaves this machine: no host (a bind), a
    loopback or unspecified address, one of this machine's own addresses, a
    loopback name, or this machine's own name."""
    name = _host_text(host).strip().strip("[]").split("%", 1)[0].rstrip(".").lower()
    if not name:
        return True
    try:
        address = ipaddress.ip_address(name)
    except ValueError:
        own = socket.gethostname().lower()
        return name in _LOCAL_NAMES or name.endswith(".localhost") or name in (
            own, own.split(".", 1)[0])
    return address.is_loopback or address.is_unspecified or str(address) in _own_addresses()


def _refuse(host) -> None:
    with _net_lock:
        _net_tries.append(_host_text(host))
    raise socket.gaierror(socket.EAI_NONAME,
                          "tests never reach the network (%s)" % _host_text(host))


def _guarded(real):
    def lookup(host, *args, **kwargs):
        if not _net_open["live"] and not is_this_machine(host):
            _refuse(host)
        return real(host, *args, **kwargs)
    lookup.__wrapped__ = real
    return lookup


def _guard_aiohttp(patch) -> None:
    """aiohttp's c-ares resolver (aiodns) never calls ``getaddrinfo``."""
    try:
        from aiohttp import resolver as aiohttp_resolver
    except ImportError:
        return
    cls = getattr(aiohttp_resolver, "AsyncResolver", None)
    if cls is None:
        return
    real = cls.resolve

    async def resolve(self, host, *args, **kwargs):
        if not _net_open["live"] and not is_this_machine(host):
            _refuse(host)
        return await real(self, host, *args, **kwargs)

    patch.setattr(cls, "resolve", resolve)


@pytest.fixture(scope="session", autouse=True)
def _no_network_for_the_session():
    """The refusal is in place for the whole run, fixtures and threads
    included (a module or session fixture is covered too)."""
    with pytest.MonkeyPatch.context() as patch:
        for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex"):
            patch.setattr(socket, name, _guarded(getattr(socket, name)))
        _guard_aiohttp(patch)
        yield


@pytest.fixture(autouse=True)
def _no_network(request):
    """Fails the test that tried to reach the network; a ``live`` test is let
    through for its own duration only."""
    live = request.node.get_closest_marker("live") is not None
    with _net_lock:
        start = len(_net_tries)
    _net_open["live"] = live
    try:
        yield
    finally:
        _net_open["live"] = False
    with _net_lock:
        tried = _net_tries[start:]
    if tried:
        pytest.fail("this test tried to reach the network (%s). Give it a fake, or "
                    "mark it `live` if it truly needs the network."
                    % ", ".join(sorted(set(tried))), pytrace=False)


_no_login: dict = {}             # the session's one folder for the per-test login paths


@pytest.fixture(autouse=True)
def _no_test_reads_the_real_login(request, monkeypatch, tmp_path_factory):
    """testcreds (lesson 258): every test but a ``live`` one has the loop's
    login-file lookup (tools/cc-relay/lib/claude_login.py) pointed at a file
    that does not exist, so no test reads this PC's real login and no result
    follows whether that login is fresh. Set in the environment, so a child
    process a test starts inherits it; undone after the test. A test that
    needs a login writes its own and patches ``CREDENTIALS`` or sets the
    variable itself. One name per test under one session folder (no folder
    is made per test; the file itself is never made)."""
    if request.node.get_closest_marker("live") is None:
        if "dir" not in _no_login:
            _no_login["dir"] = tmp_path_factory.mktemp("no-login")
        name = "%d.credentials.json" % (hash(request.node.nodeid) & 0xFFFFFFFF)
        monkeypatch.setenv("CC_RELAY_CREDENTIALS_FILE", str(_no_login["dir"] / name))
    yield


@pytest.fixture(autouse=True)
def _no_integrity_window_left_open():
    """leakwin (2026-10-31): fails the test that leaves a protected-integrity
    window open, and closes it, so the next test starts with none. One test
    opened a window and never checked it; ``reset_state`` does not clear open
    windows, so three later tests that require none open went red in the
    nightly run only -- blamed on the wrong test. A window a test's own
    background tool still holds gets two seconds to close first."""
    yield
    pi = sys.modules.get("server.engine_rebuild.confinement.protected_integrity")
    if pi is None or not pi._open_windows_for_tests():
        return
    end = time.monotonic() + 2.0
    while pi._open_windows_for_tests() and time.monotonic() < end:
        time.sleep(0.02)
    left = pi._open_windows_for_tests()
    if left:
        with pi._lock:  # _forget expects its caller to hold the lock
            for window in left:
                pi._forget(window)
        pytest.fail("this test left %d protected-integrity window(s) open: close "
                    "each begin_window() with verify_and_restore()" % len(left),
                    pytrace=False)


@pytest.fixture(scope="session", autouse=True)
def _stray_temp_lands_in_pytests_own_folder(tmp_path_factory):
    """diskkeeper D2 (ADR-138): a bare ``tempfile.mkdtemp()`` / ``mkstemp()``
    in a test lands in one folder under pytest's own base temp for the whole
    session, not in the machine's temp folder. Pytest keeps its last three
    sessions and deletes older ones itself, so a test that forgot to clean
    up -- or a run that was killed -- no longer leaves anything behind for
    good. The 2026-09-23 census found 44 such calls in ~25 test files.

    In-process only: ``tempfile.tempdir`` is set, the environment is not, so
    a subprocess a test starts keeps the machine's temp folder. The factory
    is asked first, so pytest's own base temp is computed before the switch.
    """
    stray = tmp_path_factory.mktemp("stray-temp")
    previous = tempfile.tempdir
    tempfile.tempdir = str(stray)
    try:
        yield stray
    finally:
        tempfile.tempdir = previous
