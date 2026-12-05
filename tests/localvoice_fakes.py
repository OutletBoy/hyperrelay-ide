"""Stand-ins for the localvoice tests (not collected: no test_ prefix).

DISCLOSED SUBSTITUTIONS, and only these:
- The engine: a real venv made from the Python running the tests
  (``--system-site-packages`` for numpy), holding a FAKE ``kokoro_onnx``
  whose ``create()`` makes a tone instead of speech. The real worker script
  (``server/localvoice/kokoro_worker.py``) runs in it, over the real pipe.
- The downloads: small files served from 127.0.0.1, with ``sources.py``'s
  pins pointed at them (their real sizes and SHA-256).
Everything else -- the folder checks, the jobs, the routes, the WAV bytes --
is the production code.
"""
import hashlib
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile

FAKE_KOKORO = r'''
import os, time, zipfile
import numpy as np

class Kokoro:
    def __init__(self, model, voices):
        with open(model, "rb") as handle:
            if handle.read(6) == b"BROKEN":
                raise RuntimeError("the model file is damaged")
        with zipfile.ZipFile(voices) as archive:
            self._voices = [n[:-4] for n in archive.namelist() if n.endswith(".npy")]
        open(os.path.join(os.path.dirname(model), "engine-started.flag"), "a").close()

    def get_voices(self):
        return list(self._voices)

    def create(self, text, voice, speed=1.0, lang="en-us"):
        if "FAIL-SENTENCE" in text:
            raise ValueError("no phonemes")
        if "HANG-SENTENCE" in text:
            time.sleep(60)
        if "CRASH-SENTENCE" in text:
            os._exit(3)
        seconds = max(0.2, 0.02 * len(text)) / speed
        t = np.arange(int(24000 * seconds), dtype=np.float32) / 24000
        return (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32), 24000
'''

VOICE_IDS = ("af_heart", "bf_emma", "jf_alpha", "zm_yunxi")


def voices_zip_bytes(ids=VOICE_IDS):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for voice in ids:
            archive.writestr(voice + ".npy", b"\x93NUMPY fake")
    return buf.getvalue()


MODEL_BYTES = b"fake-kokoro-model" * 64


def make_engine_venv(root):
    """A real venv at ``root/venv`` with the fake kokoro_onnx installed."""
    venv = os.path.join(root, "venv")
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", "--system-site-packages", venv],
                   check=True, capture_output=True, timeout=180)
    pkg = os.path.join(venv, "Lib", "site-packages", "kokoro_onnx")
    os.makedirs(pkg, exist_ok=True)
    with open(os.path.join(pkg, "__init__.py"), "w", encoding="utf-8") as handle:
        handle.write(FAKE_KOKORO)
    return venv


def pins_for(base_url, files):
    """``sources.MODEL_FILES``-shaped pins for {name: bytes} served at base_url."""
    return tuple({"name": name, "url": base_url + name, "size": len(body),
                  "sha256": hashlib.sha256(body).hexdigest()} for name, body in files.items())


def model_files():
    return {"kokoro-v1.0.onnx": MODEL_BYTES, "voices-v1.0.bin": voices_zip_bytes()}


def put_models(root, files=None):
    models = os.path.join(root, "models")
    os.makedirs(models, exist_ok=True)
    for name, body in (files or model_files()).items():
        with open(os.path.join(models, name), "wb") as handle:
            handle.write(body)


class FileServer(http.server.ThreadingHTTPServer):
    """Serves ``self.files`` ({name: bytes}) from 127.0.0.1; ``override`` swaps a body."""
    daemon_threads = True

    def __init__(self, files):
        super().__init__(("127.0.0.1", 0), _FileHandler)
        self.files = dict(files)
        self.override = {}
        self.gate = None          # a threading.Event a download waits on mid-file
        self.requests = []
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def base_url(self):
        return "http://127.0.0.1:%d/" % self.server_address[1]


class _FileHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        name = self.path.lstrip("/")
        self.server.requests.append(name)
        body = self.server.override.get(name, self.server.files.get(name))
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        half = len(body) // 2
        self.wfile.write(body[:half])
        self.wfile.flush()
        if self.server.gate is not None:
            self.server.gate.wait(20)
        self.wfile.write(body[half:])


class Handler:
    """Just enough of BaseHTTPRequestHandler for server.routes dispatch."""

    def __init__(self, path, body=None, peer="127.0.0.1"):
        raw = json.dumps(body).encode("utf-8") if body is not None else b""
        self.path = path
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.client_address = (peer, 50000)
        self.status = None
        self.sent = {}

        class _Conn:
            @staticmethod
            def getsockname():
                return ("127.0.0.1", 8765)
        self.connection = _Conn()

    def send_response(self, code, *_a):
        self.status = code

    def send_header(self, key, value):
        self.sent[key] = value

    def end_headers(self):
        pass

    def json(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def temp_root():
    return os.path.join(tempfile.mkdtemp(prefix="hr-localvoice-"), "voices", "kokoro")


def remove_tree(path):
    shutil.rmtree(path, ignore_errors=True)
