"""diskkeeper D2: the browser driver leaves no profile folder behind.

tools/cdp/driver.py makes a throwaway Chrome profile (`hr-cdp-*`, ~3 to
~110 MB each) for every browser it starts. On 2026-09-23 ~120 of them were
left in the temp folder, the largest single leak on a disk that reached
41 MB free (ADR-138). Three ways it leaked, one test each:

  * close() gave up after two seconds while Chrome's child processes still
    held files in the profile (only the launcher was terminated);
  * a script that raised before close() never ran it (no exit hook);
  * a script that was KILLED left its Chrome running and its profile on
    disk forever (nothing ties Chrome's life to its owner, nothing reaps).

A profile that contains a read-only file is the fourth, and needs no browser.

Every deletion rule has its keep-case beside it (plan D6): a profile whose
owner is alive is kept, and a folder that is not the driver's is kept.
The live tests skip with a named reason when no usable Chrome is here.
"""

import os
import stat
import subprocess
import tempfile
import sys
import textwrap
import time

import pytest

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
sys.path.insert(0, TOOLS)

from cdp import driver  # noqa: E402
from cdp.driver import Chrome  # noqa: E402


@pytest.fixture(autouse=True)
def _own_temp_folder(tmp_path, monkeypatch):
    """Every profile a test makes -- and every folder the reaper that runs in
    Chrome() may remove -- is inside this test's own tmp_path, never the
    machine's temp folder (a test deletes only what it made)."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    yield


def _live_skip_reason():
    """Named reason to skip a live-browser test, or None if it can run.
    The same three conditions as tests/test_cdp_driver.py's."""
    binary = driver.find_chrome()
    if binary is None:
        return "no Chromium-family browser on this machine"
    try:
        major = driver.chrome_major_version(binary)
    except driver.CdpError as err:
        return str(err)
    if major < 109:
        return "Chrome %s does not support --headless=new (need 109+)" % major
    return None


_LIVE_SKIP = _live_skip_reason()

live = pytest.mark.skipif(_LIVE_SKIP is not None,
                          reason=_LIVE_SKIP or "live browser available")


def _browsers_on(profile):
    """Command lines of live processes started with this profile folder.

    The positive control is the caller's: every test that asserts none are
    left first asserts at least one was there while the browser ran.
    """
    needle = os.path.basename(profile)
    query = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine "
             "-like '*%s*' -and $_.ProcessId -ne $PID } | "
             "ForEach-Object { $_.ProcessId }" % needle)
    out = subprocess.run(["powershell", "-NoProfile", "-Command", query],
                         capture_output=True, text=True, timeout=60,
                         stdin=subprocess.DEVNULL)
    return [line for line in out.stdout.split() if line.strip().isdigit()]


def _none_left_within(profile, seconds=10):
    """A process that was ENDED can stay in the process list for a moment
    while Windows tears it down (measured: under a second). Running is what
    matters, so the list gets a short, bounded settle -- never a pass on a
    browser that is still there after it."""
    deadline = time.time() + seconds
    left = _browsers_on(profile)
    while left and time.time() < deadline:
        time.sleep(0.5)
        left = _browsers_on(profile)
    return left


def _gone_within(path, seconds):
    deadline = time.time() + seconds
    while os.path.exists(path) and time.time() < deadline:
        time.sleep(0.2)
    return not os.path.exists(path)


def _script(body):
    return ("import sys, time\nsys.path.insert(0, %r)\n"
            "from cdp.driver import Chrome\n" % TOOLS) + textwrap.dedent(body)


def _spawn(tmp_path, body):
    """The owner's temp folder is this test's own, so every profile it makes
    -- and every one the reaper then removes -- is inside tmp_path."""
    path = tmp_path / "owner.py"
    path.write_text(_script(body), encoding="utf-8")
    env = dict(os.environ, TMP=str(tmp_path), TEMP=str(tmp_path),
               TMPDIR=str(tmp_path))
    return subprocess.Popen([sys.executable, str(path)], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=env,
                            stdin=subprocess.DEVNULL)


# ------------------------------------------------------------ no browser needed


def test_close_removes_a_profile_holding_a_read_only_file(monkeypatch):
    """shutil.rmtree(ignore_errors=True) cannot delete a read-only file on
    Windows and says nothing; the folder stayed. close() must still empty it."""
    monkeypatch.setattr(driver, "find_chrome", lambda: r"C:\fake\chrome.exe")
    chrome = Chrome(timeout=1.0)
    locked = os.path.join(chrome.profile, "Default", "read-only.bin")
    os.makedirs(os.path.dirname(locked))
    with open(locked, "wb") as handle:
        handle.write(b"x" * 64)
    os.chmod(locked, stat.S_IREAD)
    chrome.close()
    assert not os.path.exists(chrome.profile), "a read-only file kept the profile"


def test_a_profile_names_the_process_that_owns_it(monkeypatch):
    """The reaper can only tell a dead owner's profile from a live one if the
    name says whose it is."""
    monkeypatch.setattr(driver, "find_chrome", lambda: r"C:\fake\chrome.exe")
    chrome = Chrome(timeout=1.0)
    try:
        assert driver.profile_owner(chrome.profile) == os.getpid()
    finally:
        chrome.close()


def _dead_pid():
    done = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"],
                          capture_output=True, text=True, timeout=60,
                          stdin=subprocess.DEVNULL)
    return int(done.stdout.strip())


def test_reaper_removes_a_dead_owners_profile_and_keeps_the_rest(tmp_path):
    """Both polarities in one base folder: only the dead owner's goes."""
    dead = tmp_path / ("hr-cdp-%d-deadxyz1" % _dead_pid())
    alive = tmp_path / ("hr-cdp-%d-liveabc2" % os.getpid())
    legacy = tmp_path / "hr-cdp-noowner9"
    stranger = tmp_path / "not-a-driver-profile"
    for folder in (dead, alive, legacy, stranger):
        (folder / "Default").mkdir(parents=True)
        (folder / "Default" / "Cookies").write_bytes(b"c")
    removed = driver.reap_orphan_profiles(base=str(tmp_path), min_age_sec=0)
    assert not dead.exists(), "a dead owner's profile was left"
    assert alive.exists(), "a LIVE owner's profile was deleted"
    assert legacy.exists(), "a profile with no owner in its name was guessed at"
    assert stranger.exists(), "a folder that is not the driver's was touched"
    assert removed == [str(dead)]


def test_reaper_keeps_a_dead_owners_profile_younger_than_the_bound(tmp_path):
    """A pid can be reused; a fresh folder is never the reaper's."""
    young = tmp_path / ("hr-cdp-%d-young123" % _dead_pid())
    young.mkdir()
    assert driver.reap_orphan_profiles(base=str(tmp_path), min_age_sec=3600) == []
    assert young.exists()


# ----------------------------------------------------------------- live Chrome


@live
def test_profile_and_browser_are_gone_after_close():
    """Three rounds: a leak that only shows sometimes is still a leak."""
    for _round in range(3):
        with Chrome() as browser:
            browser.navigate("data:text/html,<p>diskkeeper</p>", wait_ms=200)
            profile = browser.profile
            assert _browsers_on(profile), "control: no browser seen on the profile"
        assert not os.path.exists(profile), "close() left the profile folder"
        assert _none_left_within(profile) == [], "close() left Chrome processes running"


@live
def test_profile_is_gone_after_the_owner_raises_without_close(tmp_path):
    """The crash-style exit: an exception, no close(), no `with`."""
    owner = _spawn(tmp_path, """
        browser = Chrome().start()
        print(browser.profile, flush=True)
        raise RuntimeError("the script died before close()")
    """)
    out, err = owner.communicate(timeout=120)
    assert owner.returncode != 0, "control: the owner did not fail"
    profile = out.strip().splitlines()[0]
    assert os.path.dirname(profile) == str(tmp_path), "control: profile not in tmp_path"
    assert _gone_within(profile, 15), "the profile outlived an owner that raised"
    assert _none_left_within(profile) == [], "Chrome outlived an owner that raised"


@live
def test_a_killed_owners_browser_dies_and_its_profile_is_reaped(tmp_path):
    """The hard kill: no Python code runs in the owner at all. Chrome must die
    with it, and the next reaper pass removes the profile."""
    owner = _spawn(tmp_path, """
        browser = Chrome().start()
        print(browser.profile, flush=True)
        time.sleep(120)
    """)
    profile = owner.stdout.readline().strip()
    assert _browsers_on(profile), "control: no browser seen on the profile"
    owner.kill()
    owner.communicate(timeout=60)
    assert _none_left_within(profile, 20) == [], "Chrome outlived its killed owner"
    assert os.path.dirname(profile) == str(tmp_path), "control: profile not in tmp_path"
    removed = driver.reap_orphan_profiles(base=str(tmp_path), min_age_sec=0)
    assert profile in removed
    assert not os.path.exists(profile)
