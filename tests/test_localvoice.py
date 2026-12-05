"""localvoice -- the PC voice's server side, through its real routes.

Plan: docs/PLANS/ide-phone/2026-09-22-localvoice-a-free-pc-voice-for-desktop-and-phone.md
Dispatch: docs/superpowers/dispatch-queue/2026-09-23-localvoice-build-implement.md

Every request goes through ``server.routes.dispatch_get``/``dispatch_post``,
the entry point the live server uses. The substitutions are named in
``tests/localvoice_fakes.py``: a fake kokoro_onnx (a tone, not speech) in a
real venv run by the real worker over the real pipe, and small downloads
served from 127.0.0.1.

Run: py -m pytest tests/test_localvoice.py -q
"""
import os
import shutil
import sys
import threading
import time
import zipfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import localvoice_fakes as fakes  # noqa: E402
from server import localvoice  # noqa: E402
from server.localvoice import engine as engine_mod  # noqa: E402
from server.localvoice import setup_jobs, sources  # noqa: E402
from server.routes import dispatch_get, dispatch_post  # noqa: E402
from server.routes import localvoice as lv_route  # noqa: E402

PHONE_PEER = "203.0.113.7"   # TEST-NET-3: never an address of this PC


@pytest.fixture(scope="module")
def engine_venv():
    pytest.importorskip("numpy")
    base = fakes.temp_root()
    venv = fakes.make_engine_venv(base)
    yield venv
    fakes.remove_tree(os.path.dirname(os.path.dirname(base)))


@pytest.fixture
def files_server():
    srv = fakes.FileServer(fakes.model_files())
    yield srv
    if srv.gate is not None:
        srv.gate.set()
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def svc(monkeypatch, files_server):
    """A service on a temp folder, its pins pointed at the local file server."""
    monkeypatch.setattr(sources, "MODEL_FILES", fakes.pins_for(files_server.base_url, fakes.model_files()))
    monkeypatch.setattr(setup_jobs, "platform_problem", lambda: "")
    monkeypatch.setattr(localvoice, "platform_problem", lambda: "")
    root = fakes.temp_root()
    service = localvoice.Service(root)
    localvoice.set_service(service)
    yield service
    service.jobs.cancel()
    service.jobs.wait(20)
    service.engine.stop()
    localvoice.set_service(None)
    fakes.remove_tree(os.path.dirname(os.path.dirname(root)))


def installed(service, venv, models=True):
    os.makedirs(service.folder.root, exist_ok=True)
    shutil.copytree(venv, service.folder.venv_dir)
    if models:
        fakes.put_models(service.folder.root)


def get(path, peer="127.0.0.1"):
    handler = fakes.Handler(path, peer=peer)
    assert dispatch_get(handler), path
    return handler


def post(path, body=None, peer="127.0.0.1"):
    handler = fakes.Handler(path, body if body is not None else {}, peer=peer)
    assert dispatch_post(handler), path
    return handler


def wait_job(service, timeout=30):
    service.jobs.wait(timeout)
    return service.jobs.state()


# ------------------------------------------------------------ status

def test_nothing_set_up_says_so_and_names_every_size_and_licence(svc):
    status = get("/api/localvoice").json()
    assert status["engine_found"] is False and status["model_downloaded"] is False
    assert status["ready_here"] is False and status["device"] == "pc"
    assert status["sizes"]["engine_download"] == sources.engine_download_bytes() > 60_000_000
    assert status["sizes"]["model_download"] == sources.model_download_bytes()
    assert {"Apache-2.0", "GPL-3.0"} <= {item["licence"] for item in status["licences"]}
    assert "phonemizer" in " ".join(item["what"] for item in status["licences"])
    assert not os.path.exists(svc.folder.root), "reading the status must create nothing"
    assert status["folder"].startswith("%LOCALAPPDATA%"), "shown without the account name in it"


def test_the_shipped_pins_are_the_measured_ones():
    assert sources.model_download_bytes() == 325505369 + 28214398
    assert sources.RUNTIME["size"] == 32399361
    req = sources.requirements_text()
    assert req.count("--hash=sha256:") == len(sources.PACKAGES) == 13
    assert "kokoro-onnx==0.6.1" in req


def test_the_guide_names_the_voice_and_language_counts_of_the_pinned_file():
    """N5 (ADR-072): the guide's "54 voices in 9 languages" has an enforcer."""
    import re
    from server.localvoice import folder
    with open(os.path.join(os.path.dirname(HERE), "js", "components", "settings", "settings-pcvoice.js"),
              encoding="utf-8") as handle:
        said = re.search(r"(\d+) voices in (\d+) languages", handle.read())
    assert said, "the guide names how many voices and languages"
    assert int(said.group(2)) == len(folder.LANGUAGES)
    pin = [f for f in sources.MODEL_FILES if f["name"] == "voices-v1.0.bin"][0]["sha256"]
    # 54 was counted in this exact file (Kokoro v1.0: 20+8+5+8+3+1+4+2+3); a new pin is counted again.
    assert (int(said.group(1)), pin) == (54, "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d")


def test_voices_are_listed_from_the_voice_file_with_their_language(svc, engine_venv):
    assert get("/api/localvoice/voices").json()["voices"] == [], "no voice file yet: an empty list"
    installed(svc, engine_venv)
    voices = {v["id"]: v for v in get("/api/localvoice/voices").json()["voices"]}
    assert sorted(voices) == sorted(fakes.VOICE_IDS)
    assert voices["af_heart"] == {"id": "af_heart", "name": "Heart", "language": "American English",
                                  "lang": "en-US", "gender": "female"}
    assert voices["zm_yunxi"]["language"] == "Mandarin Chinese" and voices["zm_yunxi"]["gender"] == "male"
    assert not svc.engine.running(), "listing voices must not start the engine"


# ------------------------------------------------------------ speaking

def test_speak_makes_wav_audio_for_one_reply_part(svc, engine_venv):
    installed(svc, engine_venv)
    reply = post("/api/localvoice/speak", {"text": "I found the bug in the settings panel.",
                                           "voice": "af_heart", "speed": 1.0})
    assert reply.status == 200, reply.wfile.getvalue()[:200]
    audio = reply.wfile.getvalue()
    assert reply.sent["Content-Type"] == "audio/wav" and reply.sent["Cache-Control"] == "no-store"
    assert audio[:4] == b"RIFF" and audio[8:12] == b"WAVE" and len(audio) > 24000
    assert int(reply.sent["Content-Length"]) == len(audio)
    assert svc.engine.running() and svc.engine.starts == 1
    again = post("/api/localvoice/speak", {"text": "Second part.", "voice": "bf_emma", "speed": 2.0})
    assert again.status == 200 and svc.engine.starts == 1, "a warm engine is reused"
    audio_files = [n for n in os.listdir(svc.folder.models_dir) if n.endswith(".wav")]
    assert audio_files == [], "audio lives in memory only (plan D8)"


def test_missing_engine_answers_plainly_and_starts_nothing(svc):
    reply = post("/api/localvoice/speak", {"text": "Hello.", "voice": "af_heart"})
    assert reply.status == 409
    assert reply.json() == {"ok": False, "error": "The PC voice is not set up on this PC yet."}
    assert not svc.engine.running() and svc.engine.starts == 0


def test_engine_without_a_voice_downloaded_answers_plainly(svc, engine_venv):
    installed(svc, engine_venv, models=False)
    reply = post("/api/localvoice/speak", {"text": "Hello.", "voice": "af_heart"})
    assert reply.status == 409 and "not set up" in reply.json()["error"]


@pytest.mark.parametrize("body,status,words", [
    ({"text": "   ", "voice": "af_heart"}, 400, "nothing to read"),
    ({"text": "x" * (engine_mod.MAX_TEXT + 1), "voice": "af_heart"}, 413, "too long"),
    ({"text": "Hello.", "voice": "zz_nobody"}, 400, "not available"),
])
def test_bad_requests_are_refused_in_plain_words(svc, engine_venv, body, status, words):
    installed(svc, engine_venv)
    reply = post("/api/localvoice/speak", body)
    assert reply.status == status and words in reply.json()["error"].lower()


def test_one_bad_sentence_does_not_end_the_engine(svc, engine_venv):
    installed(svc, engine_venv)
    bad = post("/api/localvoice/speak", {"text": "FAIL-SENTENCE", "voice": "af_heart"})
    assert bad.status == 422 and "could not read that part" in bad.json()["error"]
    good = post("/api/localvoice/speak", {"text": "Still here.", "voice": "af_heart"})
    assert good.status == 200 and svc.engine.starts == 1


def test_an_engine_that_dies_mid_sentence_is_restarted_next_time(svc, engine_venv):
    installed(svc, engine_venv)
    dead = post("/api/localvoice/speak", {"text": "CRASH-SENTENCE", "voice": "af_heart"})
    assert dead.status == 503 and "stopped unexpectedly" in dead.json()["error"]
    assert not svc.engine.running()
    back = post("/api/localvoice/speak", {"text": "Back again.", "voice": "af_heart"})
    assert back.status == 200 and svc.engine.starts == 2


def test_a_stuck_sentence_is_stopped_and_said(svc, engine_venv, monkeypatch):
    installed(svc, engine_venv)
    assert post("/api/localvoice/speak", {"text": "Warm up.", "voice": "af_heart"}).status == 200
    monkeypatch.setattr(engine_mod, "SPEAK_TIMEOUT_S", 1.0)
    stuck = post("/api/localvoice/speak", {"text": "HANG-SENTENCE", "voice": "af_heart"})
    assert stuck.status == 503 and "took too long" in stuck.json()["error"]
    assert not svc.engine.running()


def test_a_damaged_model_says_it_could_not_start(svc, engine_venv):
    installed(svc, engine_venv)
    path = svc.folder.model_path("kokoro-v1.0.onnx")
    body = b"BROKEN" + fakes.MODEL_BYTES[6:]
    with open(path, "wb") as handle:
        handle.write(body)
    reply = post("/api/localvoice/speak", {"text": "Hello.", "voice": "af_heart"})
    assert reply.status == 503 and "could not start" in reply.json()["error"]
    assert not svc.engine.running()


def test_the_engine_stops_when_idle_and_on_exit(svc, engine_venv, monkeypatch):
    installed(svc, engine_venv)
    monkeypatch.setattr(engine_mod, "IDLE_STOP_S", 1.0)
    assert post("/api/localvoice/speak", {"text": "Hello.", "voice": "af_heart"}).status == 200
    proc = svc.engine._proc
    deadline = time.time() + 15
    while svc.engine.running() and time.time() < deadline:
        time.sleep(0.2)
    assert not svc.engine.running()
    assert proc.wait(timeout=10) is not None, "the process itself has ended"
    assert svc.engine._atexit, "stop() is registered to run when the IDE exits"


def test_the_engine_ends_by_itself_when_its_pipe_closes(svc, engine_venv):
    """The IDE killed hard: nothing calls stop(), the pipe just closes."""
    installed(svc, engine_venv)
    assert post("/api/localvoice/speak", {"text": "Hello.", "voice": "af_heart"}).status == 200
    proc = svc.engine._proc
    proc.stdin.close()
    proc.wait(timeout=15)
    assert proc.returncode == 0


def test_the_worker_opens_no_network_port():
    src = open(engine_mod.WORKER, encoding="utf-8").read()
    for word in ("import socket", "http.server", "socketserver", "bind(", "listen("):
        assert word not in src
    eng = open(engine_mod.__file__, encoding="utf-8").read()
    assert "stdin=subprocess.PIPE" in eng and "stdout=subprocess.PIPE" in eng


# ------------------------------------------------------------ played / ready

def test_ready_needs_engine_voice_and_a_test_played_on_this_device(svc, engine_venv, monkeypatch):
    installed(svc, engine_venv)
    assert get("/api/localvoice").json()["ready_here"] is False
    mode = type("Mode", (), {"is_on": True, "gate": None})()
    monkeypatch.setattr(lv_route, "_phone_mode", lambda: mode)
    monkeypatch.setattr(lv_route, "own_addresses", lambda gate, local: {"127.0.0.1"})
    phone = post("/api/localvoice/played", peer=PHONE_PEER).json()
    assert phone["device"] == "phone" and phone["played"]["phone"] and phone["ready_here"] is True
    pc = get("/api/localvoice").json()
    assert pc["device"] == "pc" and pc["ready_here"] is False, "the phone's test does not count for the PC"
    assert pc["phone_mode_on"] is True
    post("/api/localvoice/played")
    again = localvoice.Service(svc.folder.root).status("pc")
    assert again["ready_here"] is True, "remembered across a restart of the IDE"


# ------------------------------------------------------------ downloading the voice

def test_download_fetches_checked_files_with_progress(svc, files_server):
    started = post("/api/localvoice/download").json()
    assert started["ok"] is True and started["job"]["running"] is True
    state = wait_job(svc)
    assert state["finished"] == "download" and state["problem"] == ""
    assert state["done"] == state["total"] == sources.model_download_bytes()
    assert svc.folder.model_state()["downloaded"] is True
    assert not os.path.exists(svc.folder.downloads_dir), "no .part left behind"
    assert sorted(files_server.requests) == ["kokoro-v1.0.onnx", "voices-v1.0.bin"]
    files_server.requests.clear()
    post("/api/localvoice/download")
    wait_job(svc)
    assert files_server.requests == [], "files already in place are not fetched again"


def test_a_download_that_does_not_match_its_pin_is_not_used(svc, files_server):
    body = fakes.MODEL_BYTES
    files_server.override["kokoro-v1.0.onnx"] = body[:-1] + b"X"
    post("/api/localvoice/download")
    state = wait_job(svc)
    assert "did not match the published file" in state["problem"]
    assert not os.path.exists(svc.folder.model_path("kokoro-v1.0.onnx"))
    assert not os.path.exists(svc.folder.downloads_dir)


def test_offline_download_says_so_and_leaves_nothing(svc, monkeypatch):
    dead = "http://127.0.0.1:9/"
    monkeypatch.setattr(sources, "MODEL_FILES", fakes.pins_for(dead, fakes.model_files()))
    post("/api/localvoice/download")
    state = wait_job(svc)
    assert "Check the internet connection" in state["problem"]
    assert svc.folder.model_state()["downloaded"] is False
    assert not os.path.exists(svc.folder.downloads_dir)


def test_cancel_mid_download_leaves_nothing(svc, files_server):
    files_server.gate = threading.Event()
    post("/api/localvoice/download")
    deadline = time.time() + 10
    while not files_server.requests and time.time() < deadline:
        time.sleep(0.05)
    post("/api/localvoice/cancel")
    files_server.gate.set()
    state = wait_job(svc)
    assert state["phase"] == "Stopped" and "Nothing was left half-done" in state["problem"]
    assert not os.path.exists(svc.folder.downloads_dir)
    assert svc.folder.model_state()["downloaded"] is False


def test_one_job_at_a_time(svc, files_server):
    files_server.gate = threading.Event()
    post("/api/localvoice/download")
    second = post("/api/localvoice/install")
    assert second.status == 409 and second.json()["problem"] == "Another setup step is still running."
    files_server.gate.set()
    wait_job(svc)


def test_not_enough_space_is_said_before_anything_is_fetched(svc, files_server, monkeypatch):
    usage = type("U", (), {"free": 1000})()
    monkeypatch.setattr(setup_jobs.shutil, "disk_usage", lambda path: usage)
    post("/api/localvoice/download")
    state = wait_job(svc)
    assert state["problem"].startswith("Not enough free space")
    assert files_server.requests == []


# ------------------------------------------------------------ installing the engine

def _runtime_zip(names=("python.exe", "Lib/venv/__init__.py")):
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name in names:
            archive.writestr(name, b"x")
    return buf.getvalue()


def _fake_runner(service, fail_on=None):
    calls = []

    def run(cmd, cancelled, timeout):
        calls.append(cmd)
        if fail_on and fail_on in cmd:
            return 1, "ERROR: could not reach the package index"
        if cmd[1:3] == ["-m", "venv"]:
            os.makedirs(os.path.dirname(service.folder.venv_python), exist_ok=True)
            open(service.folder.venv_python, "w").close()
        if "pip" in cmd:
            pkg = os.path.join(service.folder.venv_dir, "Lib", "site-packages", "kokoro_onnx")
            os.makedirs(pkg, exist_ok=True)
            open(os.path.join(pkg, "__init__.py"), "w").close()
        return 0, ""
    return run, calls


def _install_service(monkeypatch, files_server, fail_on=None):
    runtime = _runtime_zip()
    files_server.files["python.zip"] = runtime
    monkeypatch.setattr(sources, "RUNTIME", dict(sources.RUNTIME, url=files_server.base_url + "python.zip",
                                                 size=len(runtime),
                                                 sha256=__import__("hashlib").sha256(runtime).hexdigest()))
    service = localvoice.Service(fakes.temp_root())
    run, calls = _fake_runner(service, fail_on)
    service.jobs._run = run
    localvoice.set_service(service)
    return service, calls


def test_install_runs_the_pinned_hash_checked_steps_in_order(monkeypatch, files_server, svc):
    service, calls = _install_service(monkeypatch, files_server)
    try:
        assert post("/api/localvoice/install").json()["ok"] is True
        state = wait_job(service)
        assert state["finished"] == "install", state
        assert calls[0][1:] == ["-m", "venv", service.folder.venv_dir]
        assert calls[0][0] == service.folder.runtime_python
        pip = calls[1]
        assert pip[0] == service.folder.venv_python
        for flag in ("--require-hashes", "--only-binary=:all:", "--no-deps"):
            assert flag in pip
        assert os.path.isfile(service.folder.runtime_python)
        assert get("/api/localvoice").json()["engine_found"] is True
        assert not os.path.exists(service.folder.downloads_dir)
    finally:
        fakes.remove_tree(os.path.dirname(os.path.dirname(service.folder.root)))


def test_a_failed_install_removes_the_folder_it_made(monkeypatch, files_server, svc):
    service, _calls = _install_service(monkeypatch, files_server, fail_on="pip")
    try:
        post("/api/localvoice/install")
        state = wait_job(service)
        assert state["phase"] == "Failed" and "could not reach the package index" in state["problem"]
        assert not os.path.exists(service.folder.root), "the PC is back as it was"
    finally:
        fakes.remove_tree(os.path.dirname(os.path.dirname(service.folder.root)))


def test_a_failed_install_keeps_what_was_there_before(monkeypatch, files_server, svc):
    service, _calls = _install_service(monkeypatch, files_server, fail_on="pip")
    try:
        fakes.put_models(service.folder.root)
        post("/api/localvoice/install")
        wait_job(service)
        assert not os.path.exists(service.folder.venv_dir) and not os.path.exists(service.folder.runtime_dir)
        assert service.folder.model_state()["downloaded"] is True, "the voice already downloaded is kept"
    finally:
        fakes.remove_tree(os.path.dirname(os.path.dirname(service.folder.root)))


def test_a_runtime_zip_that_writes_outside_its_folder_is_refused(monkeypatch, files_server, svc):
    evil = _runtime_zip(("python.exe", "../../escaped.txt"))
    files_server.files["python.zip"] = evil
    service, _calls = _install_service(monkeypatch, files_server)
    files_server.files["python.zip"] = evil
    monkeypatch.setattr(sources, "RUNTIME", dict(sources.RUNTIME, size=len(evil),
                                                 sha256=__import__("hashlib").sha256(evil).hexdigest()))
    try:
        post("/api/localvoice/install")
        state = wait_job(service)
        assert "unsafe file" in state["problem"]
        assert not os.path.exists(service.folder.root)
    finally:
        fakes.remove_tree(os.path.dirname(os.path.dirname(service.folder.root)))


USER = "Zorbatester"
HELD = "C:\\Users\\%s\\AppData\\Local\\HyperRelay\\voices\\kokoro\\runtime\\python.exe" % USER


def _assert_plain(problem):
    assert problem, "the person is told something"
    assert USER not in problem, problem
    assert ":\\" not in problem and "\\Users" not in problem, problem


def test_an_extract_that_raises_oserror_removes_the_folder_and_shows_no_path(monkeypatch, files_server, svc):
    monkeypatch.setenv("USERNAME", USER)
    service, _calls = _install_service(monkeypatch, files_server)

    def held(self, path=None, *a, **k):
        raise PermissionError(13, "Access is denied", HELD)
    monkeypatch.setattr(setup_jobs.zipfile.ZipFile, "extractall", held)
    try:
        post("/api/localvoice/install")
        state = wait_job(service)
        assert state["phase"] == "Failed"
        assert "Access is denied" in state["problem"], state["problem"]
        _assert_plain(state["problem"])
        assert not os.path.exists(service.folder.root), "the PC is back as it was"
    finally:
        fakes.remove_tree(os.path.dirname(os.path.dirname(service.folder.root)))


def test_a_step_that_cannot_start_keeps_what_was_there_and_shows_no_path(monkeypatch, files_server, svc):
    monkeypatch.setenv("USERNAME", USER)
    service, _calls = _install_service(monkeypatch, files_server)

    def missing(cmd, cancelled, timeout):
        raise FileNotFoundError(2, "The system cannot find the file specified", HELD)
    service.jobs._run = missing
    try:
        fakes.put_models(service.folder.root)
        post("/api/localvoice/install")
        state = wait_job(service)
        assert state["phase"] == "Failed"
        _assert_plain(state["problem"])
        assert not os.path.exists(service.folder.runtime_dir) and not os.path.exists(service.folder.venv_dir)
        assert service.folder.model_state()["downloaded"] is True, "the voice already downloaded is kept"
    finally:
        fakes.remove_tree(os.path.dirname(os.path.dirname(service.folder.root)))


def test_a_failing_steps_own_words_lose_their_paths(monkeypatch, files_server, svc):
    monkeypatch.setenv("USERNAME", USER)
    service, _calls = _install_service(monkeypatch, files_server, fail_on="pip")
    service.jobs._run = lambda cmd, cancelled, timeout: (
        (1, "ERROR: [WinError 5] Access is denied: '%s'" % HELD) if "pip" in cmd else _fake_runner(service)[0](cmd, cancelled, timeout))
    try:
        post("/api/localvoice/install")
        state = wait_job(service)
        assert state["phase"] == "Failed" and "Access is denied" in state["problem"], state["problem"]
        _assert_plain(state["problem"])
    finally:
        fakes.remove_tree(os.path.dirname(os.path.dirname(service.folder.root)))


def test_two_starts_at_once_start_one_job(svc, files_server, monkeypatch):
    files_server.gate = threading.Event()
    slow = threading.Event()
    monkeypatch.setattr(setup_jobs, "platform_problem", lambda: (slow.wait(0.3), "")[1])
    answers = []
    starters = [threading.Thread(target=lambda: answers.append(svc.jobs.start_download())) for _ in range(2)]
    for t in starters:
        t.start()
    for t in starters:
        t.join(10)
    files_server.gate.set()
    wait_job(svc)
    assert sorted(ok for ok, _ in answers) == [False, True], answers


def test_an_unsupported_pc_is_told_why_and_nothing_starts(svc, monkeypatch):
    monkeypatch.setattr(setup_jobs, "platform_problem",
                        lambda: "The PC voice needs a 64-bit Intel or AMD processor; this PC has ARM64.")
    reply = post("/api/localvoice/install")
    assert reply.status == 409 and "ARM64" in reply.json()["problem"]
    assert not os.path.exists(svc.folder.root)


def test_platform_problem_reads_the_processor(monkeypatch):
    from server.localvoice import folder
    monkeypatch.setattr(folder.sys, "platform", "win32")
    monkeypatch.setenv("PROCESSOR_ARCHITECTURE", "ARM64")
    monkeypatch.delenv("PROCESSOR_ARCHITEW6432", raising=False)
    assert "ARM64" in folder.platform_problem()
    monkeypatch.setenv("PROCESSOR_ARCHITECTURE", "AMD64")
    assert folder.platform_problem() == ""
    monkeypatch.setattr(folder.sys, "platform", "linux")
    assert "Windows" in folder.platform_problem()


# ------------------------------------------------------------ removing it

def test_remove_stops_the_engine_and_deletes_the_folder(svc, engine_venv):
    installed(svc, engine_venv)
    assert post("/api/localvoice/speak", {"text": "Hello.", "voice": "af_heart"}).status == 200
    reply = post("/api/localvoice/remove").json()
    assert reply["ok"] is True and reply["engine_found"] is False
    assert not svc.engine.running() and not os.path.exists(svc.folder.root)


def test_routes_answer_in_both_tables_and_leave_other_paths_alone():
    from server import routes
    assert ("/api/localvoice", lv_route) in routes._GET_DISPATCH
    assert ("/api/localvoice", lv_route) in routes._POST_DISPATCH
    assert lv_route.handle_get(fakes.Handler("/api/localvoice/nope"), "/api/localvoice/nope", {}) is False
    assert lv_route.handle_post(fakes.Handler("/api/localvoicex", {}), "/api/localvoicex") is False


# ------------------------------------------------------------ gatered (bug 25): no behaviour change
# Plan: docs/PLANS/loop-cost-and-ops/2026-10-06-gatered-the-merge-gate-goes-green-and-stays-green.md
# Three string-prefix path compares left the code; each test below pins that what the person gets
# is exactly what they got before.

def _gatered_zip(path, names):
    """A zip whose entry names are kept EXACTLY as written (a ZipInfo per name, so neither
    zipfile nor the test cleans them); python.exe is always in it, so a removed check
    would let the extract succeed and the refusal test would fail."""
    with zipfile.ZipFile(path, "w") as archive:
        for name in ("python.exe",) + tuple(names):
            archive.writestr(zipfile.ZipInfo(name), b"x")
    with zipfile.ZipFile(path) as archive:
        assert archive.namelist()[1:] == list(names), "the entry names survived as written"


def _gatered_other_drive(drive):
    for letter in "QRSTUVWXYZ":
        if (letter + ":").lower() != drive.lower():
            return letter + ":"


class TestGateredExtract:
    """``Jobs._extract`` refuses every entry that would land outside the folder (zip-slip)."""

    @pytest.fixture
    def place(self):
        top = fakes.temp_root()
        os.makedirs(top)
        yield top
        fakes.remove_tree(os.path.dirname(os.path.dirname(top)))

    def _extract(self, place, names):
        zip_path = os.path.join(place, "python.zip")
        _gatered_zip(zip_path, names)
        dest = os.path.join(place, "runtime")
        setup_jobs.Jobs(None, None)._extract(zip_path, dest)
        return dest

    def _refused(self, place, names):
        with pytest.raises(setup_jobs.JobError, match="unsafe file"):
            self._extract(place, names)
        assert not os.path.exists(os.path.join(place, "runtime")), "nothing was moved into place"
        assert not os.path.exists(os.path.join(place, "python.zip")), "the download is removed"
        assert sorted(os.listdir(place)) == [], "nothing was unpacked anywhere beside it"

    def test_a_dotdot_entry_is_refused(self, place):
        self._refused(place, ["../x"])

    def test_an_absolute_entry_on_the_same_drive_is_refused(self, place):
        drive = os.path.splitdrive(place)[0]
        self._refused(place, [drive + "/gatered-elsewhere/x"])

    def test_an_entry_on_another_drive_is_refused(self, place):
        drive = os.path.splitdrive(place)[0]
        if not drive:
            pytest.skip("drive letters exist only on Windows")
        self._refused(place, [_gatered_other_drive(drive) + "/gatered/x"])

    def test_an_entry_in_a_sibling_folder_whose_name_starts_with_the_folders_is_refused(self, place):
        # the folder is runtime.unpacking; runtime.unpackingx is its string-prefix sibling
        self._refused(place, ["../runtime.unpackingx/x"])

    def test_a_normal_nested_entry_is_accepted(self, place):
        dest = self._extract(place, ["Lib/venv/__init__.py", "DLLs/a/b/c.pyd"])
        assert os.path.isfile(os.path.join(dest, "python.exe"))
        assert os.path.isfile(os.path.join(dest, "Lib", "venv", "__init__.py"))
        assert os.path.isfile(os.path.join(dest, "DLLs", "a", "b", "c.pyd"))
        assert not os.path.exists(dest + ".unpacking")


def _gatered_display_before(path):
    """``_display`` exactly as it stood before gatered: the oracle."""
    base = os.environ.get("LOCALAPPDATA") or ""
    if base and os.path.normcase(path).startswith(os.path.normcase(base) + os.sep):
        return "%LOCALAPPDATA%" + path[len(base):]
    return os.path.join("...", os.path.basename(os.path.dirname(path)), os.path.basename(path))


_GATERED_BASE = os.path.join(os.path.abspath(os.sep), "Users", "Zorba", "AppData", "Local")
_GATERED_HR = os.path.join(_GATERED_BASE, "HyperRelay", "voices", "kokoro")


class TestGateredDisplay:
    """The folder the guide shows is byte-identical to what it showed before gatered."""

    CASES = [
        # (LOCALAPPDATA, or None for unset; the path shown)
        (_GATERED_BASE, _GATERED_HR),
        (_GATERED_BASE, _GATERED_BASE),                               # equal to LOCALAPPDATA
        (_GATERED_BASE + os.sep, _GATERED_HR),                        # LOCALAPPDATA ending in a separator
        (_GATERED_BASE.upper(), _GATERED_HR),                         # different case
        (_GATERED_BASE.lower(), _GATERED_HR.upper()),
        (None, _GATERED_HR),                                          # unset
        ("", _GATERED_HR),                                            # set but empty
        (_GATERED_BASE, os.path.join("voices", "kokoro")),            # a relative path
        (os.path.join("AppData", "Local"), os.path.join("AppData", "Local", "x", "y")),  # both relative
        (_GATERED_BASE, _GATERED_BASE + "x" + os.sep + "kokoro"),     # a string-prefix sibling
        (_GATERED_BASE, _GATERED_BASE + os.sep + os.sep + "kokoro"),  # a doubled separator
        (_GATERED_BASE, os.path.join(_GATERED_BASE, "..", "Roaming", "kokoro")),  # a '..' inside
        (_GATERED_BASE, _GATERED_HR.replace(os.sep, "/")),            # forward slashes
        (_GATERED_BASE, os.path.join(_GATERED_BASE, "kokoro") + os.sep),  # a trailing separator
        (_GATERED_BASE, os.path.join(os.path.dirname(_GATERED_BASE), "kokoro")),  # its parent's child
    ]

    @pytest.mark.parametrize("base,path", CASES)
    def test_the_shown_folder_is_what_it_was_before(self, monkeypatch, base, path):
        if base is None:
            monkeypatch.delenv("LOCALAPPDATA", raising=False)
        else:
            monkeypatch.setenv("LOCALAPPDATA", base)
        assert localvoice._display(path) == _gatered_display_before(path)

    def test_the_usual_folder_hides_the_account_name(self, monkeypatch):
        monkeypatch.setenv("LOCALAPPDATA", _GATERED_BASE)
        shown = localvoice._display(_GATERED_HR)
        assert shown == "%LOCALAPPDATA%" + os.sep + os.path.join("HyperRelay", "voices", "kokoro")
        assert "Zorba" not in shown

    def test_a_folder_outside_it_shows_only_its_last_two_names(self, monkeypatch):
        monkeypatch.setenv("LOCALAPPDATA", _GATERED_BASE)
        assert localvoice._display(_GATERED_BASE) == os.path.join("...", "AppData", "Local")
        monkeypatch.delenv("LOCALAPPDATA")
        assert localvoice._display(_GATERED_HR) == os.path.join("...", "voices", "kokoro")


def _gatered_route_before(path):
    """The job verb ``handle_post`` picked before gatered: the oracle."""
    prefix = lv_route.PREFIX
    verb = path[len(prefix) + 1:] if path.startswith(prefix + "/") else ""
    return verb if verb in ("install", "download", "cancel", "remove") else None


class TestGateredJobRoute:
    """The four job routes still dispatch; everything else under the prefix is left alone."""

    PATHS = ["/api/localvoice/install", "/api/localvoice/download", "/api/localvoice/cancel",
             "/api/localvoice/remove", "/api/localvoice", "/api/localvoice/", "/api/localvoice/nope",
             "/api/localvoice/install/", "/api/localvoice/install/x", "/api/localvoice/INSTALL",
             "/api/localvoice//install", "/api/localvoiceinstall", "/api/localvoicex/install",
             "/api/localvoice/install?x=1", "/api/localvoice/ install", "/install", ""]

    @pytest.mark.parametrize("path", PATHS)
    def test_the_route_picks_the_same_job_as_before(self, monkeypatch, path):
        picked = []
        monkeypatch.setattr(lv_route, "_job", lambda handler, verb: picked.append(verb) or True)
        answered = lv_route.handle_post(fakes.Handler(path, {}), path)
        want = _gatered_route_before(path)
        assert picked == ([want] if want else []), (path, picked)
        assert answered is bool(want), path

    @pytest.mark.parametrize("verb", ["install", "download", "cancel", "remove"])
    def test_each_job_verb_reaches_its_job_through_the_live_dispatch(self, monkeypatch, verb):
        picked = []
        monkeypatch.setattr(lv_route, "_job", lambda handler, v: picked.append(v) or True)
        post("/api/localvoice/" + verb)
        assert picked == [verb]

    @pytest.mark.parametrize("path", ["/api/localvoice", "/api/localvoice/nope"])
    def test_an_unknown_verb_and_the_bare_prefix_are_refused(self, monkeypatch, path):
        picked = []
        monkeypatch.setattr(lv_route, "_job", lambda handler, v: picked.append(v) or True)
        assert lv_route.handle_post(fakes.Handler(path, {}), path) is False
        assert picked == []
