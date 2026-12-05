"""tests for tools/cdp/driver.py -- the instrument, not any page.

A red here means the driver broke. A red in test_phone_shell.py can then be
read as a product failure, not an untested instrument.

Most cases use fakes. Tests that genuinely need a live browser skip with a
named reason when Chrome is absent or the major version cannot be used.
They never pass vacuously.
"""

import json
import os
import subprocess
import sys
import time

import pytest

sys.path.insert(
    0,
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"),
)

from cdp import driver  # noqa: E402
from cdp.driver import CdpError, Chrome, find_chrome  # noqa: E402


FAKE_CHROME = r"C:\fake\chrome.exe"


def _unlaunched(monkeypatch, timeout=1.0):
    monkeypatch.setattr(driver, "find_chrome", lambda: FAKE_CHROME)
    return Chrome(timeout=timeout)


class FakeSocket(object):
    """A DevTools socket that the tests drive. No real Chrome."""

    def __init__(self, replies=None, recv_exc=None, send_exc=None):
        self.replies = list(replies or [])
        self.recv_exc = recv_exc
        self.send_exc = send_exc
        self.sent = []
        self.closed = False

    def send(self, payload):
        if self.send_exc:
            raise self.send_exc
        if self.closed:
            raise RuntimeError("send on closed socket")
        self.sent.append(json.loads(payload))

    def recv(self):
        if self.recv_exc:
            raise self.recv_exc
        if self.closed:
            raise RuntimeError("recv on closed socket")
        if not self.replies:
            time.sleep(0.05)
            raise RuntimeError("no replies left")
        item = self.replies.pop(0)
        if callable(item):
            return item()
        if isinstance(item, str):
            return item
        return json.dumps(item)

    def close(self):
        self.closed = True


class LiveProc(object):
    """A launcher that is still running. close() must terminate it."""

    def __init__(self):
        self.returncode = None
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 1

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = 1


class DeadProc(object):
    def __init__(self, returncode=1):
        self.returncode = returncode
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 1

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = 1


class GatedProc(object):
    """A launcher whose poll() the test pins. pid is set so the tree-kill
    path can see it. terminate/kill leave poll() unchanged -- that is the
    still-alive-after-kill case the gate keeps."""

    def __init__(self, poll_value, pid=4242):
        self.pid = pid
        self.returncode = poll_value
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.killed = True


def _taskkill_spy(monkeypatch):
    """Record subprocess.run argv. Never a real taskkill, never a real Chrome."""
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))

    monkeypatch.setattr(driver.subprocess, "run", fake_run)
    monkeypatch.setattr(driver.os, "name", "nt")
    return calls


def _taskkill_calls(calls):
    return [c for c in calls if c and c[0] == "taskkill"]


# ---------------------------------------------------------------- find_chrome


def test_find_chrome_absent_is_none_not_a_timeout_or_bare_exception(monkeypatch, tmp_path):
    """Absence is simulated. This must not depend on Chrome being installed."""
    monkeypatch.setattr(
        driver, "CHROME_CANDIDATES", (str(tmp_path / "no-such-chrome.exe"),)
    )
    monkeypatch.setattr(driver.shutil, "which", lambda name: None)
    started = time.time()
    found = find_chrome()
    elapsed = time.time() - started
    assert found is None
    assert elapsed < 2.0, "find_chrome hung looking for a missing binary (%.2fs)" % elapsed


def test_chrome_without_a_binary_raises_named_cdp_error(monkeypatch, tmp_path):
    monkeypatch.setattr(
        driver, "CHROME_CANDIDATES", (str(tmp_path / "no-such-chrome.exe"),)
    )
    monkeypatch.setattr(driver.shutil, "which", lambda name: None)
    with pytest.raises(CdpError, match="No Chromium-family browser found"):
        Chrome()


def test_cdp_error_carries_the_named_reason():
    err = CdpError("Chrome never published a debugging port.")
    assert isinstance(err, RuntimeError)
    assert "debugging port" in str(err)
    assert type(err).__name__ == "CdpError"


def test_eval_page_exception_is_named_cdp_error(monkeypatch):
    chrome = _unlaunched(monkeypatch)
    chrome.ws = FakeSocket(
        replies=[
            {
                "id": 1,
                "result": {
                    "exceptionDetails": {
                        "text": "Uncaught",
                        "exception": {"description": "ReferenceError: nope is not defined"},
                    }
                },
            }
        ]
    )
    try:
        with pytest.raises(CdpError, match="evaluate failed: ReferenceError"):
            chrome.eval("nope")
    finally:
        chrome.ws = None
        chrome.close()


def test_protocol_error_is_named_cdp_error(monkeypatch):
    chrome = _unlaunched(monkeypatch)
    chrome.ws = FakeSocket(
        replies=[{"id": 1, "error": {"code": -32601, "message": "Method not found"}}]
    )
    try:
        with pytest.raises(CdpError, match="Runtime.evaluate ->"):
            chrome.eval("1")
    finally:
        chrome.ws = None
        chrome.close()


# ---------------------------------------------------------------- lifecycle


def test_failed_launch_is_named_cdp_error_not_a_hang(monkeypatch):
    dead = DeadProc()
    monkeypatch.setattr(driver.subprocess, "Popen", lambda *a, **k: dead)
    chrome = _unlaunched(monkeypatch, timeout=0.4)
    started = time.time()
    try:
        with pytest.raises(CdpError, match="exited before it published a debugging port"):
            chrome.start()
        elapsed = time.time() - started
        assert elapsed < 2.0, "failed launch hung (%.2fs)" % elapsed
        assert dead.terminated or chrome.proc is not None
    finally:
        chrome.close()


def test_context_manager_closes_after_a_failed_start(monkeypatch):
    hung = LiveProc()
    monkeypatch.setattr(driver.subprocess, "Popen", lambda *a, **k: hung)
    monkeypatch.setattr(driver, "find_chrome", lambda: FAKE_CHROME)
    with pytest.raises(CdpError, match="never published a debugging port"):
        with Chrome(timeout=0.3):
            pass
    assert hung.terminated, "a failed start leaked the Chrome process"


def test_closed_socket_mid_command_is_named_cdp_error(monkeypatch):
    chrome = _unlaunched(monkeypatch, timeout=0.5)
    chrome.ws = FakeSocket(recv_exc=RuntimeError("socket closed mid-command"))
    try:
        with pytest.raises(CdpError, match="Runtime.evaluate"):
            chrome.eval("1")
    finally:
        chrome.ws = None
        chrome.close()


def test_command_after_close_is_named_cdp_error(monkeypatch):
    chrome = _unlaunched(monkeypatch, timeout=0.5)
    chrome.ws = FakeSocket(replies=[{"id": 1, "result": {"result": {"value": 1}}}])
    chrome.close()
    started = time.time()
    with pytest.raises(CdpError, match="after close"):
        chrome.eval("1")
    elapsed = time.time() - started
    assert elapsed < 2.0, "send after close hung (%.2fs)" % elapsed


# ---------------------------------------------------------------- timeouts


def test_wait_for_timeout_names_the_wait_and_is_bounded(monkeypatch):
    chrome = _unlaunched(monkeypatch, timeout=1.0)
    monkeypatch.setattr(chrome, "eval", lambda expression: False)
    started = time.time()
    try:
        with pytest.raises(CdpError, match=r"wait_for timed out after 0\.2s"):
            chrome.wait_for("false", timeout=0.2, interval=0.05)
        elapsed = time.time() - started
        assert elapsed < 2.0, "wait_for hung past its ceiling (%.2fs)" % elapsed
    finally:
        chrome.close()


def test_send_timeout_names_the_method_and_is_bounded(monkeypatch):
    chrome = _unlaunched(monkeypatch, timeout=0.3)
    chrome.ws = FakeSocket()
    chrome.ws.recv = lambda: json.dumps({"method": "Runtime.consoleAPICalled"})
    started = time.time()
    try:
        with pytest.raises(CdpError, match=r"Runtime.evaluate timed out after 0\.3s"):
            chrome.eval("1")
        elapsed = time.time() - started
        assert elapsed < 2.0, "send hung past its ceiling (%.2fs)" % elapsed
    finally:
        chrome.ws = None
        chrome.close()


# ---------------------------------------------------------------- wait_until_near


def test_wait_until_near_does_not_return_a_value_that_has_not_reached_the_target(monkeypatch):
    """A not-started reading of 0 is stable, and is not the target.

    wait_until_stable returned 0 here. Waiting for the expected value cannot:
    the wait is unsatisfied until the action produces that value.
    """
    chrome = _unlaunched(monkeypatch)
    values = [0, 0, 0, 0, 900]
    monkeypatch.setattr(chrome, "eval", lambda expression: values.pop(0))
    try:
        assert chrome.wait_until_near("scrollTop", 900, tolerance=10, timeout=1.0, interval=0.01) == 900
    finally:
        chrome.close()


def test_wait_until_near_returns_once_within_tolerance_of_the_target(monkeypatch):
    chrome = _unlaunched(monkeypatch)
    values = [0, 400, 895]
    monkeypatch.setattr(chrome, "eval", lambda expression: values.pop(0))
    try:
        assert chrome.wait_until_near("scrollTop", 900, tolerance=10, timeout=1.0, interval=0.01) == 895
    finally:
        chrome.close()


def test_wait_until_near_times_out_when_a_48px_drift_never_reaches_the_target(monkeypatch):
    chrome = _unlaunched(monkeypatch)
    monkeypatch.setattr(chrome, "eval", lambda expression: 852)
    started = time.time()
    try:
        with pytest.raises(
            CdpError,
            match=r"wait_until_near timed out after 0\.2s: scrollTop \(expected 900 \+/- 10, last 852\)",
        ):
            chrome.wait_until_near("scrollTop", 900, tolerance=10, timeout=0.2, interval=0.03)
        elapsed = time.time() - started
        assert elapsed < 2.0, "wait_until_near hung past its ceiling (%.2fs)" % elapsed
    finally:
        chrome.close()


# ---------------------------------------------------------------- taskkill gate


def test_close_does_not_taskkill_when_the_launcher_has_already_exited(monkeypatch):
    """poll() non-None: the parent is gone. /T cannot reap through it (rc=128)."""
    calls = _taskkill_spy(monkeypatch)
    chrome = _unlaunched(monkeypatch)
    chrome.proc = GatedProc(poll_value=1)
    chrome.close()
    assert _taskkill_calls(calls) == []


def test_close_taskkills_once_when_the_launcher_is_still_alive(monkeypatch):
    calls = _taskkill_spy(monkeypatch)
    chrome = _unlaunched(monkeypatch)
    chrome.proc = GatedProc(poll_value=None)
    chrome.close()
    taskkills = _taskkill_calls(calls)
    assert len(taskkills) == 1
    assert "4242" in taskkills[0]


# ---------------------------------------------------------------- version, isolation, live skip


def test_chrome_major_version_parses_chrome_output(monkeypatch):
    def fake_run(argv, **kwargs):
        class Result(object):
            stdout = "Google Chrome 128.0.6613.85\n"
            stderr = ""
        return Result()

    monkeypatch.setattr(driver.subprocess, "run", fake_run)
    assert driver.chrome_major_version(FAKE_CHROME) == 128


def test_chrome_major_version_reads_install_dir_without_launching(tmp_path, monkeypatch):
    app = tmp_path / "Application"
    app.mkdir()
    binary = app / "chrome.exe"
    binary.write_bytes(b"x")
    (app / "152.0.7977.84").mkdir()

    def boom(*args, **kwargs):
        raise AssertionError("must not launch Chrome to read the version")

    monkeypatch.setattr(driver.subprocess, "run", boom)
    assert driver.chrome_major_version(str(binary)) == 152


def test_chrome_major_version_timeout_is_named_not_a_hang(monkeypatch):
    def hang(argv, **kwargs):
        raise subprocess.TimeoutExpired(cmd=argv, timeout=kwargs.get("timeout", 0.2))

    monkeypatch.setattr(driver.subprocess, "run", hang)
    started = time.time()
    with pytest.raises(CdpError, match=r"chrome --version timed out after 0\.2s"):
        driver.chrome_major_version(FAKE_CHROME, timeout=0.2)
    elapsed = time.time() - started
    assert elapsed < 2.0, "chrome --version hang escaped (%.2fs)" % elapsed


def test_unreadable_chrome_version_is_named_cdp_error(monkeypatch):
    def fake_run(argv, **kwargs):
        class Result(object):
            stdout = "not a version string"
            stderr = ""
        return Result()

    monkeypatch.setattr(driver.subprocess, "run", fake_run)
    with pytest.raises(CdpError, match="could not parse Chrome version"):
        driver.chrome_major_version(FAKE_CHROME)


def live_browser_skip_reason():
    """Named reason to skip a live-browser test, or None if it can run."""
    binary = driver.find_chrome()
    if binary is None:
        return "no Chromium-family browser on this machine"
    try:
        major = driver.chrome_major_version(binary)
    except CdpError as err:
        return str(err)
    if major < 109:
        return (
            "Chrome major version %s does not support --headless=new (need 109+)"
            % major
        )
    return None


def test_old_chrome_major_becomes_a_named_skip_reason(monkeypatch):
    monkeypatch.setattr(driver, "find_chrome", lambda: FAKE_CHROME)

    def fake_run(argv, **kwargs):
        class Result(object):
            stdout = "Google Chrome 90.0.4430.212\n"
            stderr = ""
        return Result()

    monkeypatch.setattr(driver.subprocess, "run", fake_run)
    reason = live_browser_skip_reason()
    assert reason is not None
    assert "major version 90" in reason
    assert "109+" in reason


def test_two_drivers_get_distinct_profile_directories(monkeypatch):
    a = _unlaunched(monkeypatch)
    b = _unlaunched(monkeypatch)
    try:
        assert a.profile != b.profile
        assert os.path.isdir(a.profile)
        assert os.path.isdir(b.profile)
    finally:
        a.close()
        b.close()
    assert not os.path.isdir(a.profile)
    assert not os.path.isdir(b.profile)


def test_free_port_is_ephemeral_and_never_8080():
    seen = set()
    for _ in range(8):
        port = driver.free_port()
        assert port != 8080
        assert 0 < port < 65536
        seen.add(port)
    assert len(seen) >= 1


def test_launch_argv_is_headless_and_binds_an_ephemeral_port(monkeypatch):
    captured = []

    def fake_popen(argv, **kwargs):
        captured.append(list(argv))
        return DeadProc()

    monkeypatch.setattr(driver.subprocess, "Popen", fake_popen)
    chrome = _unlaunched(monkeypatch, timeout=0.3)
    try:
        with pytest.raises(CdpError):
            chrome.start()
    finally:
        chrome.close()
    assert captured, "start never launched a process"
    argv = captured[0]
    assert "--headless=new" in argv
    assert "--remote-debugging-port=0" in argv
    assert "--do-not-de-elevate" in argv
    assert all("8080" not in str(part) for part in argv)


try:
    _LIVE_SKIP = live_browser_skip_reason()
except AttributeError as err:
    _LIVE_SKIP = str(err)


@pytest.mark.skipif(_LIVE_SKIP is not None, reason=_LIVE_SKIP or "live browser available")
def test_live_chrome_eval_returns_typed_values():
    with Chrome() as browser:
        assert browser.eval("1 + 1") == 2
        assert browser.eval("'ok'") == "ok"
        assert browser.eval("[1, true, null]") == [1, True, None]


@pytest.mark.skipif(_LIVE_SKIP is not None, reason=_LIVE_SKIP or "live browser available")
def test_live_chrome_closes_its_profile_and_does_not_bind_8080():
    with Chrome() as browser:
        path = browser.profile
        assert os.path.isdir(path)
        port_path = os.path.join(path, "DevToolsActivePort")
        assert os.path.isfile(port_path)
        with open(port_path, "r", encoding="utf-8") as handle:
            port = int(handle.readline().strip())
        assert port != 8080, "driver bound 8080, which is the human's IDE"
        assert browser.eval("document.readyState") in ("interactive", "complete")
    assert not os.path.isdir(path), "close() left a profile directory behind"
