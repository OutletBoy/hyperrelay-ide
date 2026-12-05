"""localvoice setup jobs -- install the engine, download the voice, remove it.

Each job runs only when the person presses its button, and the button has
already said what it fetches and how big it is (plan D5/D7). One job at a
time; the guide polls ``state()`` for progress.

Every download goes to ``downloads/<name>.part``, is checked against its
pinned size and SHA-256 (``sources.py``), and only then moves into place, so
a half-finished or tampered file is never used. A job that fails or is
cancelled removes what it wrote (plan D9 amended): the ``.part`` file, and
any part of the engine this job created -- the whole folder when the job
created the folder -- whatever the failure was. The words the guide shows
never carry a file path or the Windows account name (``plain``).
"""

import hashlib
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile

from server.localvoice import sources
from server.localvoice.folder import platform_problem
from server.pathguard import is_within

CHUNK = 1024 * 256
NET_TIMEOUT_S = 30
PIP_TIMEOUT_S = 20 * 60
SPACE_MARGIN = 200 * 1024 * 1024


class JobError(Exception):
    pass


class Cancelled(JobError):
    pass


# A quoted absolute path (drive, UNC or /), or an unquoted drive / UNC path up to a space.
_PATH = re.compile(r"""(['"])(?:[A-Za-z]:[\\/]|\\\\|/)[^'"\r\n]*?\1|(?:[A-Za-z]:[\\/]|\\\\)[^\s'"()]*""")


def plain(text):
    """Words a person may see: no file path, no Windows account name."""
    text = _PATH.sub("a file on this PC", str(text or ""))
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if len(user) > 2:
        text = re.sub(r"(?i)(?<!\w)%s(?!\w)" % re.escape(user), "(your account)", text)
    return text


def _reason(exc):
    """Why a step failed, in the system's words, without the file it was about."""
    reason = getattr(exc, "reason", None)
    if isinstance(reason, BaseException):
        exc = reason
    elif reason:
        return plain(reason)
    if isinstance(exc, OSError) and exc.strerror:
        return plain(exc.strerror)
    return plain(exc) or type(exc).__name__


def _mb(size):
    return "%d MB" % max(1, round(size / 1_000_000))


def _default_run(cmd, cancelled, timeout):
    """Run one step; its output is kept only to name the failure."""
    flags = 0x08000000 if sys.platform == "win32" else 0
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, env=env, creationflags=flags)
    started = time.monotonic()
    while proc.poll() is None:
        if cancelled() or time.monotonic() - started > timeout:
            proc.kill()
            proc.wait()
            if cancelled():
                raise Cancelled("Stopped.")
            raise JobError("A setup step took too long and was stopped.")
        time.sleep(0.2)
    out = (proc.stdout.read() or b"").decode("utf-8", "replace").strip().splitlines()
    return proc.returncode, (out[-1] if out else "")


class Jobs:
    def __init__(self, folder, engine, run=None):
        self.folder = folder
        self.engine = engine
        self._run = run or _default_run
        self._lock = threading.Lock()
        self._start_lock = threading.Lock()   # a double click starts one job
        self._thread = None
        self._cancel = threading.Event()
        self._state = {"kind": "", "phase": "", "done": 0, "total": 0, "problem": "",
                       "running": False, "finished": ""}

    # -- the state the guide reads -------------------------------------------
    def state(self):
        with self._lock:
            return dict(self._state)

    def _set(self, **fields):
        with self._lock:
            self._state.update(fields)

    def busy(self):
        return self._thread is not None and self._thread.is_alive()

    def _begin(self, kind, work):
        with self._start_lock:
            if self.busy():
                return False, "Another setup step is still running."
            problem = platform_problem()
            if problem:
                return False, problem
            self._cancel.clear()
            self._set(kind=kind, phase="Starting", done=0, total=0, problem="", running=True, finished="")
            self._thread = threading.Thread(target=self._wrap, args=(kind, work),
                                            name="localvoice-" + kind, daemon=True)
            self._thread.start()
            return True, ""

    def _wrap(self, kind, work):
        try:
            work()
            self._set(running=False, phase="Done", finished=kind)
        except Cancelled:
            self._set(running=False, phase="Stopped", problem="Stopped. Nothing was left half-done.")
        except JobError as exc:
            self._set(running=False, phase="Failed", problem=plain(exc))
        except Exception as exc:  # noqa: BLE001 - the guide must say something
            self._set(running=False, phase="Failed",
                      problem="Setup could not finish on this PC (%s). What it had started was removed; "
                              "close anything that may be using the voice folder and try again." % _reason(exc))

    def cancel(self):
        self._cancel.set()

    def wait(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)

    # -- the jobs -------------------------------------------------------------
    def start_install(self):
        return self._begin("install", self._install)

    def start_download(self):
        return self._begin("download", self._download_models)

    def remove(self):
        """Delete the whole engine folder. Refused while a job runs."""
        if self.busy():
            return False, "Wait for the setup step to finish, or stop it first."
        self.engine.stop()
        root = self.folder.root
        if os.path.isdir(root):
            shutil.rmtree(root, ignore_errors=True)
        if os.path.exists(root):
            return False, "Some files could not be removed. Close anything using them and try again."
        self._set(kind="", phase="", done=0, total=0, problem="", running=False, finished="remove")
        return True, ""

    def _need_space(self, size):
        probe = self.folder.root
        while probe and not os.path.exists(probe):
            parent = os.path.dirname(probe)
            if parent == probe:
                break
            probe = parent
        try:
            free = shutil.disk_usage(probe).free
        except OSError:
            return
        if free < size + SPACE_MARGIN:
            raise JobError("Not enough free space: this needs about %s and the drive has %s free."
                           % (_mb(size + SPACE_MARGIN), _mb(free)))

    def _install(self):
        folder = self.folder
        made_root = not os.path.isdir(folder.root)
        made = []
        try:
            self._need_space(sources.ENGINE_DISK_BYTES + sources.RUNTIME["size"])
            os.makedirs(folder.root, exist_ok=True)
            if not os.path.isfile(folder.runtime_python):
                made.append(folder.runtime_dir)
                zip_path = os.path.join(folder.downloads_dir, "python-runtime.zip")
                self._set(phase="Downloading Python 3.12 for the voice engine")
                self._fetch(sources.RUNTIME, zip_path, 0, sources.engine_download_bytes())
                self._set(phase="Unpacking Python 3.12")
                self._extract(zip_path, folder.runtime_dir)
            if not os.path.isfile(folder.venv_python):
                made.append(folder.venv_dir)
                self._set(phase="Making the voice engine's own space")
                self._step([folder.runtime_python, "-m", "venv", folder.venv_dir], 300)
            self._set(phase="Installing the voice engine (about %s)" % _mb(
                sources.engine_download_bytes() - sources.RUNTIME["size"]),
                done=sources.RUNTIME["size"], total=sources.engine_download_bytes())
            os.makedirs(folder.downloads_dir, exist_ok=True)
            req = os.path.join(folder.downloads_dir, "requirements.txt")
            with open(req, "w", encoding="utf-8") as handle:
                handle.write(sources.requirements_text())
            self._step([folder.venv_python, "-m", "pip", "install", "--require-hashes",
                        "--only-binary=:all:", "--no-deps", "--disable-pip-version-check",
                        "--no-input", "-r", req], PIP_TIMEOUT_S)
            os.remove(req)
            if not folder.engine_found():
                raise JobError("The voice engine was installed but cannot be found. Try Install again.")
            self._set(done=sources.engine_download_bytes())
        except Exception:
            self._undo(made_root, made)
            raise
        finally:
            shutil.rmtree(folder.downloads_dir, ignore_errors=True)

    def _undo(self, made_root, made):
        self.engine.stop()
        if made_root:
            shutil.rmtree(self.folder.root, ignore_errors=True)
            return
        for path in made:
            shutil.rmtree(path, ignore_errors=True)

    def _step(self, cmd, timeout):
        code, last = self._run(cmd, self._cancel.is_set, timeout)
        if self._cancel.is_set():
            raise Cancelled("Stopped.")
        if code != 0:
            raise JobError("A setup step failed. Check the internet connection and try again."
                           + (" (%s)" % last[:200] if last else ""))

    def _extract(self, zip_path, dest):
        tmp = dest + ".unpacking"
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            with zipfile.ZipFile(zip_path) as archive:
                for name in archive.namelist():
                    # by component, links resolved: never a string prefix (pathguard)
                    if not is_within(tmp, os.path.join(tmp, name)):
                        raise JobError("The Python download has an unsafe file in it and was not used.")
                archive.extractall(tmp)
        except zipfile.BadZipFile:
            raise JobError("The Python download is damaged. Try Install again.")
        finally:
            if os.path.exists(zip_path):
                os.remove(zip_path)
        if not os.path.isfile(os.path.join(tmp, "python.exe")):
            shutil.rmtree(tmp, ignore_errors=True)
            raise JobError("The Python download did not contain python.exe and was not used.")
        os.replace(tmp, dest)

    def _download_models(self):
        folder = self.folder
        todo = [item for item in sources.MODEL_FILES
                if not (os.path.isfile(folder.model_path(item["name"]))
                        and os.path.getsize(folder.model_path(item["name"])) == item["size"])]
        total = sources.model_download_bytes()
        done = total - sum(item["size"] for item in todo)
        try:
            self._need_space(sum(item["size"] for item in todo))
            os.makedirs(folder.models_dir, exist_ok=True)
            for item in todo:
                self._set(phase="Downloading %s" % item["name"])
                self._fetch(item, folder.model_path(item["name"]), done, total)
                done += item["size"]
        finally:
            shutil.rmtree(folder.downloads_dir, ignore_errors=True)

    def _fetch(self, item, dest, done_before, total):
        """Download ``item`` to ``dest`` via a checked ``.part`` file."""
        os.makedirs(self.folder.downloads_dir, exist_ok=True)
        part = os.path.join(self.folder.downloads_dir, os.path.basename(dest) + ".part")
        digest = hashlib.sha256()
        got = 0
        try:
            with urllib.request.urlopen(item["url"], timeout=NET_TIMEOUT_S) as reply, \
                    open(part, "wb") as out:
                while True:
                    if self._cancel.is_set():
                        raise Cancelled("Stopped.")
                    block = reply.read(CHUNK)
                    if not block:
                        break
                    got += len(block)
                    if got > item["size"]:
                        raise JobError("The download was bigger than expected and was not used.")
                    digest.update(block)
                    out.write(block)
                    self._set(done=done_before + got, total=total)
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            self._drop(part)
            raise JobError("The download could not finish. Check the internet connection and try again."
                           + (" (%s)" % _reason(exc)))
        except JobError:
            self._drop(part)
            raise
        if got != item["size"] or digest.hexdigest() != item["sha256"]:
            self._drop(part)
            raise JobError("The download did not match the published file and was not used. Try again.")
        os.replace(part, dest)

    @staticmethod
    def _drop(path):
        try:
            os.remove(path)
        except OSError:
            pass
