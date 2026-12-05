"""localvoice -- a free voice made on this PC, for the desktop and the phone.

Plan: docs/PLANS/ide-phone/2026-09-22-localvoice-a-free-pc-voice-for-desktop-and-phone.md

Kokoro-82M (kokoro-onnx on the CPU) runs in its own process on its own
Python, in its own folder (``folder.py``). HyperRelay talks to it through
``engine.py`` only; the phone gets the audio through HyperRelay's own routes
(``server/routes/localvoice.py``), never from the engine. Nothing is
installed or downloaded until the person presses a button that says what and
how big (``setup_jobs.py``, ``sources.py``).

``service()`` is the one instance the routes use.
"""

import os
import threading

from server.localvoice import sources
from server.localvoice.engine import Engine, EngineError
from server.localvoice.folder import Folder, platform_problem
from server.localvoice.setup_jobs import Jobs

__all__ = ["Service", "service", "EngineError"]


class Service:
    def __init__(self, root=None, run=None):
        self.folder = Folder(root)
        self.engine = Engine(self.folder)
        self.jobs = Jobs(self.folder, self.engine, run=run)

    def status(self, device, phone_mode_on=False):
        """Everything the guide paints, for the device that asked."""
        engine_found = self.folder.engine_found()
        model = self.folder.model_state()
        played = self.folder.played()
        played_here = bool(played.get(device))
        return {
            "device": device,
            "supported": not platform_problem(),
            "unsupported_reason": platform_problem(),
            "engine_found": engine_found,
            "model_downloaded": model["downloaded"],
            "played": {"pc": played.get("pc") or "", "phone": played.get("phone") or ""},
            "played_here": played_here,
            "ready_here": engine_found and model["downloaded"] and played_here,
            "phone_mode_on": bool(phone_mode_on),
            "running": self.engine.running(),
            "job": self.jobs.state(),
            "sizes": {
                "engine_download": sources.engine_download_bytes(),
                "engine_disk": sources.ENGINE_DISK_BYTES,
                "model_download": sources.model_download_bytes(),
            },
            "licences": [dict(item) for item in sources.LICENCES],
            "folder": _display(self.folder.root),
        }

    def voices(self):
        return self.folder.voices() if self.folder.model_state()["downloaded"] else []

    def speak(self, text, voice, speed=1.0):
        known = {v["id"] for v in self.voices()}
        if not self.folder.engine_found() or not known:
            raise EngineError("The PC voice is not set up on this PC yet.", status=409)
        if voice not in known:
            raise EngineError("That PC voice is not available. Pick another in Settings > Speech.", status=400)
        return self.engine.speak(text, voice, speed)


def _display(path):
    """The folder as a person can type it, without their account name in it."""
    base = os.environ.get("LOCALAPPDATA") or ""
    if base and _below(base, path):
        return "%LOCALAPPDATA%" + path[len(base):]
    return os.path.join("...", os.path.basename(os.path.dirname(path)), os.path.basename(path))


def _below(base, path):
    """True when ``path`` is strictly beneath ``base``, compared component by
    component on the strings as written (case folded where the file system folds
    it). Nothing is resolved, so the text shown is cut from exactly the string
    that matched. For the display above only -- a guard uses server.pathguard."""
    head = os.path.normcase(base).split(os.sep)
    parts = os.path.normcase(path).split(os.sep)
    return len(parts) > len(head) and parts[:len(head)] == head


_SERVICE = None
_SERVICE_LOCK = threading.Lock()


def service():
    global _SERVICE
    with _SERVICE_LOCK:
        if _SERVICE is None:
            _SERVICE = Service()
        return _SERVICE


def set_service(svc):
    """Tests put a service on a temp folder here; production never calls it."""
    global _SERVICE
    with _SERVICE_LOCK:
        _SERVICE = svc
