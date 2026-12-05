"""localvoice folder -- where the PC voice lives, and what is there.

One folder per user, outside the repo and outside HyperRelay's own Python:
``%LOCALAPPDATA%\\HyperRelay\\voices\\kokoro`` (plan D6/D9). Everything the
PC voice installs, downloads or remembers is inside it, so removing it is one
folder, and nothing else on the PC changes.

    python312/   the extracted Python 3.12 runtime (never registered)
    venv/        the engine's own packages
    models/      the voice model and the voice file
    downloads/   a download in progress (``*.part``), gone when it ends
    state.json   which devices have played the test sentence

Every check here reads the disk; none starts a process, so the status the
guide polls is cheap.
"""

import json
import os
import sys
import threading
import time
import zipfile

from server.localvoice import sources

_STATE_LOCK = threading.Lock()

# Kokoro voice ids start with a language letter and a gender letter
# (af_heart = American English, female). The espeak code is what the engine
# is told; the tag is what the page groups by. Every language was measured
# speaking on this PC (attempt 2, a short phrase per language).
LANGUAGES = {
    "a": ("en-US", "en-us", "American English"),
    "b": ("en-GB", "en-gb", "British English"),
    "e": ("es-ES", "es", "Spanish"),
    "f": ("fr-FR", "fr-fr", "French"),
    "h": ("hi-IN", "hi", "Hindi"),
    "i": ("it-IT", "it", "Italian"),
    "j": ("ja-JP", "ja", "Japanese"),
    "p": ("pt-BR", "pt-br", "Brazilian Portuguese"),
    "z": ("zh-CN", "cmn", "Mandarin Chinese"),
}
GENDERS = {"f": "female", "m": "male"}


def default_root():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(base, "HyperRelay", "voices", "kokoro")


class Folder:
    """The engine folder at ``root``; every path the other modules use."""

    def __init__(self, root=None):
        self.root = root or default_root()

    # -- paths -------------------------------------------------------------
    @property
    def runtime_dir(self):
        return os.path.join(self.root, "python312")

    @property
    def runtime_python(self):
        return os.path.join(self.runtime_dir, "python.exe")

    @property
    def venv_dir(self):
        return os.path.join(self.root, "venv")

    @property
    def venv_python(self):
        return os.path.join(self.venv_dir, "Scripts", "python.exe")

    @property
    def models_dir(self):
        return os.path.join(self.root, "models")

    @property
    def downloads_dir(self):
        return os.path.join(self.root, "downloads")

    @property
    def state_path(self):
        return os.path.join(self.root, "state.json")

    def model_path(self, name):
        return os.path.join(self.models_dir, name)

    # -- what is there -----------------------------------------------------
    def engine_found(self):
        """The engine's Python AND the kokoro-onnx package are in place."""
        if not os.path.isfile(self.venv_python):
            return False
        package = os.path.join(self.venv_dir, "Lib", "site-packages", "kokoro_onnx", "__init__.py")
        return os.path.isfile(package)

    def model_state(self):
        """Each model file present at its pinned size; a ``.part`` is never counted."""
        files = []
        for item in sources.MODEL_FILES:
            path = self.model_path(item["name"])
            size = os.path.getsize(path) if os.path.isfile(path) else 0
            files.append({"name": item["name"], "present": size == item["size"]})
        return {"downloaded": all(f["present"] for f in files), "files": files}

    def voices(self):
        """The voices in the voice file: it is a zip of ``<id>.npy`` arrays, so
        its names are read without numpy and without starting the engine."""
        path = self.model_path(sources.MODEL_FILES[1]["name"])
        try:
            with zipfile.ZipFile(path) as archive:
                names = [n[:-4] for n in archive.namelist() if n.endswith(".npy")]
        except (OSError, zipfile.BadZipFile):
            return []
        return [describe_voice(name) for name in sorted(names)]

    def lang_for(self, voice_id):
        info = LANGUAGES.get((voice_id or " ")[0])
        return info[1] if info else "en-us"

    # -- which devices have played the test sentence -------------------------
    def read_state(self):
        try:
            with open(self.state_path, encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def mark_played(self, device):
        """Remembered across restarts: the default must not fall back to the
        browser voice every time the IDE starts (plan D1 amended)."""
        with _STATE_LOCK:
            data = self.read_state()
            played = data.get("played") if isinstance(data.get("played"), dict) else {}
            played[device] = time.strftime("%Y-%m-%dT%H:%M:%S")
            data["played"] = played
            os.makedirs(self.root, exist_ok=True)
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            os.replace(tmp, self.state_path)
        return played

    def played(self):
        played = self.read_state().get("played")
        return played if isinstance(played, dict) else {}


def describe_voice(voice_id):
    """``af_heart`` -> Heart, American English, female, en-US."""
    lang = LANGUAGES.get(voice_id[:1])
    gender = GENDERS.get(voice_id[1:2], "")
    name = voice_id.split("_", 1)[1] if "_" in voice_id else voice_id
    return {
        "id": voice_id,
        "name": name[:1].upper() + name[1:],
        "language": lang[2] if lang else "Other",
        "lang": lang[0] if lang else "",
        "gender": gender,
    }


def platform_problem():
    """The PC voice's runtime and packages are built for 64-bit Windows on an
    x64 processor. Anything else gets a plain reason, never a failed install."""
    if sys.platform != "win32":
        return "The PC voice can be set up on Windows only for now."
    machine = (os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE") or "").upper()
    if machine and machine not in ("AMD64", "X86_64"):
        return "The PC voice needs a 64-bit Intel or AMD processor; this PC has %s." % machine
    return ""
