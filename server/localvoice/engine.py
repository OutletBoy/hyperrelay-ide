"""localvoice engine -- starts, talks to and stops the PC voice's process.

The process (``kokoro_worker.py``) runs on the engine's own Python and is
started the first time a voice is needed. It stays loaded while it is used
(a cold start costs ~3-5 s of model load; a warm sentence ~1.3 s, measured
in attempt 1's D6), and is stopped:

- when the IDE exits (``atexit``), and by itself if the IDE is killed,
  because its stdin closes;
- after ``IDLE_STOP_S`` unused, so 600 MB does not sit in memory all day;
- when the folder is removed, or the engine answers nonsense.

One sentence at a time: requests queue on a lock. A sentence that takes
longer than ``SPEAK_TIMEOUT_S`` means the process is stuck; it is stopped and
the caller gets a plain error, and the next request starts a fresh one.
"""

import atexit
import json
import os
import queue
import subprocess
import sys
import threading
import time

from server.localvoice import sources

WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kokoro_worker.py")

IDLE_STOP_S = 15 * 60
START_TIMEOUT_S = 180.0   # a busy PC measured 20.7 s of model load (D6); room above it
SPEAK_TIMEOUT_S = 120.0
LOCK_WAIT_S = 150.0
MAX_TEXT = 4000


class EngineError(Exception):
    """A plain sentence for the person, and the HTTP status that carries it."""

    def __init__(self, message, status=503):
        super().__init__(message)
        self.message = message
        self.status = status


class Engine:
    def __init__(self, folder):
        self.folder = folder
        self._proc = None
        self._frames = None
        self._lock = threading.Lock()
        self._idle_timer = None
        self._last_used = 0.0
        self._atexit = False
        self.starts = 0

    # -- life ----------------------------------------------------------------
    def running(self):
        return self._proc is not None and self._proc.poll() is None

    def _start(self):
        if not self.folder.engine_found():
            raise EngineError("The PC voice is not set up on this PC yet.", status=409)
        if not self.folder.model_state()["downloaded"]:
            raise EngineError("The PC voice has no voice downloaded yet.", status=409)
        model = self.folder.model_path(sources.MODEL_FILES[0]["name"])
        voices = self.folder.model_path(sources.MODEL_FILES[1]["name"])
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}
        flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
        self._proc = subprocess.Popen(
            [self.folder.venv_python, "-I", "-u", WORKER, model, voices],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=env, creationflags=flags)
        self.starts += 1
        if not self._atexit:
            atexit.register(self.stop)
            self._atexit = True
        self._frames = queue.Queue()
        threading.Thread(target=self._read, args=(self._proc, self._frames),
                         name="localvoice-reader", daemon=True).start()
        header, _body = self._next(START_TIMEOUT_S, starting=True)
        if not header.get("ready"):
            self.stop()
            raise EngineError("The PC voice could not start: %s" % (header.get("error") or "no reason given"))

    @staticmethod
    def _read(proc, frames):
        """Header line, then exactly the body bytes it announces."""
        out = proc.stdout
        try:
            while True:
                line = out.readline()
                if not line:
                    break
                header = json.loads(line.decode("utf-8"))
                size = int(header.get("bytes") or 0)
                body = out.read(size) if size else b""
                if size and len(body) != size:
                    break
                frames.put((header, body))
        except (OSError, ValueError):
            pass
        frames.put(None)

    def _next(self, timeout, starting=False):
        try:
            frame = self._frames.get(timeout=timeout)
        except queue.Empty:
            self.stop()
            what = "start" if starting else "finish that sentence"
            raise EngineError("The PC voice took too long to %s and was stopped. Try again." % what)
        if frame is None:
            self.stop()
            raise EngineError("The PC voice stopped unexpectedly. It will start again next time.")
        return frame

    def stop(self):
        proc, self._proc = self._proc, None
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()      # the worker ends on end-of-file
            proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    def _arm_idle(self):
        if self._idle_timer is not None:
            self._idle_timer.cancel()
        timer = threading.Timer(IDLE_STOP_S, self._idle_check)
        timer.daemon = True
        timer.start()
        self._idle_timer = timer

    def _idle_check(self):
        if not self._lock.acquire(blocking=False):
            return                       # busy: the next speak re-arms the timer
        try:
            if time.monotonic() - self._last_used >= IDLE_STOP_S - 1:
                self.stop()
        finally:
            self._lock.release()

    # -- work -----------------------------------------------------------------
    def speak(self, text, voice, speed=1.0):
        """WAV bytes for one reply part. Raises EngineError with plain words."""
        text = str(text or "").strip()
        if not text:
            raise EngineError("There is nothing to read.", status=400)
        if len(text) > MAX_TEXT:
            raise EngineError("That part is too long to read in one go.", status=413)
        try:
            speed = float(speed)
        except (TypeError, ValueError):
            speed = 1.0
        speed = min(2.0, max(0.5, speed))
        if not self._lock.acquire(timeout=LOCK_WAIT_S):
            raise EngineError("The PC voice is busy. Try again in a moment.")
        try:
            if not self.running():
                self._start()
            ask = {"text": text, "voice": voice, "speed": speed, "lang": self.folder.lang_for(voice)}
            try:
                self._proc.stdin.write((json.dumps(ask) + "\n").encode("utf-8"))
                self._proc.stdin.flush()
            except (OSError, ValueError):
                self.stop()
                raise EngineError("The PC voice stopped unexpectedly. It will start again next time.")
            header, body = self._next(SPEAK_TIMEOUT_S)
            self._last_used = time.monotonic()
            self._arm_idle()
            if not header.get("ok"):
                raise EngineError("The PC voice could not read that part: %s"
                                  % (header.get("error") or "no reason given"), status=422)
            return body
        finally:
            self._lock.release()
