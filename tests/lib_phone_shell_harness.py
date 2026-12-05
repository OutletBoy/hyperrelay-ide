"""The server and the browser that tests/test_phone_shell.py measures against.

NOT a test file and not collected: pytest collects ``test_*.py``, and this is
named so it cannot be mistaken for a suite.

WHAT IS REAL HERE, AND WHY IT MATTERS. This starts the ACTUAL HyperRelay
server with the actual routes, serving the actual index.html, against a real
project folder on disk. Nothing about the page is stubbed. A fixture whose
shape differs from production is how a layout test goes green over a layout
nobody can use.

Exactly two things are changed, and both are about not disturbing the person
whose machine this is:

  * ``webbrowser.open`` is neutered, because server.py opens a desktop tab
    1.5 seconds after it binds and there is no flag to stop it. A test must
    not throw a browser window at somebody who is working.
  * the port is ``--port 0``, an ephemeral one this PC hands out. The human's
    own IDE is on 8080 and nothing here may go near it.

The project the server opens is a small folder written fresh in the system
temp directory, so the file the viewer test opens has bytes this file wrote
and can compare against.
"""

import json
import os
import subprocess
import sys
import tempfile
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The server dies with this process however it ends, and its log is removed
# on stop (diskkeeper D2, ADR-138: 211 `hr-phone-srv-*` logs were left behind).
sys.path.insert(0, os.path.join(REPO_ROOT, "tools"))
from cdp import owned_process  # noqa: E402
from cdp.profile_keeper import remove_tree  # noqa: E402

# The launcher. runpy with run_name="__main__" so server.py's real entry block
# runs -- importing it would build the runtime without ever binding a socket.
_LAUNCHER = '''
import os, sys, tempfile, webbrowser, runpy
sys.path.insert(0, os.getcwd())
webbrowser.open = lambda *a, **k: True
webbrowser.open_new = lambda *a, **k: True
webbrowser.open_new_tab = lambda *a, **k: True
# The test server never reads this PC's own PC-voice install: a folder that
# does not exist, so read aloud uses the device voice the tests watch.
from server.localvoice import folder as _voice_folder
_no_voices = os.path.join(tempfile.gettempdir(), "hr-test-no-voices-%d" % os.getpid(), "kokoro")
_voice_folder.default_root = lambda: _no_voices
sys.argv = ["server.py", "--port", "0"]
runpy.run_path("server.py", run_name="__main__")
'''

# What the viewer test opens. Small, textual, and with a line nothing else in
# the repo contains, so "the viewer is showing THIS file" is checkable.
FIXTURE_FILE = "hello_phone.py"
FIXTURE_BYTES = (
    "# a small file the phone viewer opens\n"
    "MARKER = 'phone-viewer-marker-7f3a'\n"
    "\n"
    "def greet(name):\n"
    "    return 'hello ' + name\n"
)

# Past the shell's BIG_FILE_BYTES (256 KB), for the large-file edge case.
BIG_FILE = "big_generated.txt"
BIG_LINE_COUNT = 20000


def make_project():
    """A throwaway project folder with a marker file the tests can recognise."""
    root = tempfile.mkdtemp(prefix="hr-phone-proj-")
    with open(os.path.join(root, ".hyperrelay"), "w", encoding="utf-8") as handle:
        handle.write(json.dumps({"project_id": "phone-shell-test"}))
    with open(os.path.join(root, FIXTURE_FILE), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(FIXTURE_BYTES)
    with open(os.path.join(root, BIG_FILE), "w", encoding="utf-8", newline="\n") as handle:
        for index in range(BIG_LINE_COUNT):
            handle.write("line %05d -- padding so this file is bigger than the phone cap\n" % index)
    return root


def point_workspace_at(project_root):
    """Tell the server which project to open, the way the IDE itself does.

    server/workspace.py:231 reads relay/last_opened.json at boot. Writing it is
    how a person's last project gets restored, so the test opens a project down
    the same path a person does rather than through a back door.

    Returns what was there before, so the caller can put it back.
    """
    relay_dir = os.path.join(REPO_ROOT, "relay")
    os.makedirs(relay_dir, exist_ok=True)
    path = os.path.join(relay_dir, "last_opened.json")
    previous = None
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            previous = handle.read()
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"last_project": project_root}, handle)
    return previous


def load_at(browser, url, size, mobile=True):
    """Apply the viewport, then navigate into a document that loaded at it.

    Device metrics apply one frame after the CDP ack. Navigating in that
    gap boots the IDE at the previous size: the phone stylesheet hides the
    editor and the module graph can stall. about:blank does not always
    honour the override, so the innerWidth wait is only required when a
    real page is already showing.
    """
    width, height = size
    browser.set_viewport(width, height, mobile=mobile)
    href = None
    try:
        href = browser.eval("String(location.href || '')")
    except Exception:
        href = None
    if href and "about:blank" not in href:
        try:
            browser.wait_for("Math.abs(window.innerWidth - %d) < 2" % width, timeout=10)
        except Exception:
            pass
    browser.navigate(url)


def assert_explorer_is_desktop_column(browser):
    """Files is the existing .file-explorer in body.ide, never a sheet child."""
    assert browser.eval("document.querySelector('.file-explorer') !== null")
    assert browser.eval(
        "document.querySelector('.file-explorer').closest('#hr-phone-sheet') === null"
    )
    assert browser.eval(
        "document.querySelector('.file-explorer').parentElement === document.body"
    )
    assert browser.eval(
        "document.querySelectorAll('.file-explorer [data-path]').length > 0"
    )


def restore_workspace(previous):
    path = os.path.join(REPO_ROOT, "relay", "last_opened.json")
    if previous is None:
        if os.path.isfile(path):
            os.remove(path)
        return
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(previous)


class Server:
    """The real server, on a port this PC just handed out."""

    def __init__(self, project_root):
        self.project_root = project_root
        self.proc = None
        self.port = None
        self.log_path = None
        self._job = None

    def start(self, timeout=180.0):
        return self._launch("hr-phone-srv-", _LAUNCHER, timeout=timeout)

    def _launch(self, log_prefix, launcher, env=None, timeout=180.0):
        """Start the real server inside a job this process holds, so a test
        that is killed takes its server with it; `stop` runs at exit too."""
        handle, self.log_path = tempfile.mkstemp(prefix=log_prefix, suffix=".log")
        os.close(handle)
        self.log = open(self.log_path, "w", encoding="utf-8", errors="replace")
        options = {"cwd": REPO_ROOT, "stdout": self.log, "stderr": subprocess.STDOUT}
        # A test server never writes into the person's own persona home (~/HyperRelay):
        # the real server.py moves its relay folder's souls and dreams there at start
        # (persona b1), so every test server gets a throwaway home unless it names one.
        env = dict(os.environ if env is None else env)
        if not env.get("HYPERRELAY_PERSONA_HOME"):
            self.persona_home = tempfile.mkdtemp(prefix="hr-test-persona-home-")
            env["HYPERRELAY_PERSONA_HOME"] = self.persona_home
        # persona-movefix: and it never runs that move at all. A server started from the
        # repo reads the repo's relay/ -- in the main tree the person's own -- and its move
        # record would then name this throwaway home (the start hook in
        # server/background_services.py reads the switch). A test that wants the move at
        # start passes the switch in *env* itself.
        env.setdefault("HYPERRELAY_PERSONA_MOVE", "off")
        options["env"] = env
        self.proc, self._job = owned_process.popen(
            [sys.executable, "-c", launcher], **options)
        owned_process.track(self)
        self.port = self._await_port(timeout)
        return self

    def _await_port(self, timeout):
        """Read the port off the banner the server prints once the bind is a fact."""
        deadline = time.time() + timeout
        needle = "Hyper-Relay Server running on 127.0.0.1:"
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("server exited early:\n" + self.tail())
            with open(self.log_path, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read()
            if needle in text:
                line = text.split(needle, 1)[1].split("\n", 1)[0]
                return int(line.strip())
            time.sleep(0.2)
        raise RuntimeError("server never announced a port:\n" + self.tail())

    @property
    def url(self):
        return "http://127.0.0.1:%d/" % self.port

    def tail(self, lines=40):
        try:
            with open(self.log_path, "r", encoding="utf-8", errors="replace") as handle:
                return "\n".join(handle.read().splitlines()[-lines:])
        except OSError:
            return "(no server log)"

    def stop(self):
        owned_process.untrack(self)
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        job = getattr(self, "_job", None)
        if job is not None:
            job.end()
            job.close()
        try:
            self.log.close()
        except Exception:
            pass
        if self.log_path:
            try:
                os.remove(self.log_path)
            except OSError:
                pass
        home = getattr(self, "persona_home", "")
        if home:
            remove_tree(home)
            self.persona_home = ""

    close = stop


def cleanup_project(root):
    remove_tree(root)
