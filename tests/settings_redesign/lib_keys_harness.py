"""settingslift S4 -- the server, the fake provider and the invented keys the
API-keys checks run against.

NOT a test file (pytest collects ``test_*.py``). Shared by
``test_api_keys.py``, ``walk_settingslift_s4.py`` and
``capture_settingslift_s4.py``.

WHAT IS REAL: the actual HyperRelay server with its actual routes and page,
started the way ``tests/lib_phone_shell_harness.py`` starts it (port 0, the
desktop tab neutered), except its data folder is a fresh temp folder -- the
``tests/test_phonesend_repro.py`` launcher -- so the roster it reads is the
one written below and no saved key of this PC is ever loaded, shown or sent.
Provider-key variables are dropped from the server's environment for the
same reason, and every address off this PC is sent to a proxy that is not
there, so no call -- not even with an invented key -- reaches a real provider.

WHAT IS FAKE, AND WHY: the provider. "Check key" asks a provider for its
model list; a test must not reach a real provider with any key. The fake
answers on this PC only, keyed by the header the real adapter sends
(``x-api-key`` for Anthropic, ``Authorization: Bearer`` for OpenAI-shaped
providers), with the answer SHAPES the providers document:

* a good key -> 200 and a two-model list;
* a key with ``BADKEY`` in it -> 401, Anthropic ``authentication_error``;
* a key with ``NOCREDIT`` in it -> 400, Anthropic ``invalid_request_error``
  "Your credit balance is too low ..." (the words Anthropic's API returns
  for an account with no credits);
* a key with ``QUOTA`` in it -> 429, OpenAI ``insufficient_quota``;
* a key with ``WEIRD`` in it -> 500 with a provider message the checker has
  no plain-words class for (it must show the provider's own words).

Every key here is invented, shaped like a provider key so a case-insensitive
search of a response body for it is a real test and not a search for "".
"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(HERE)
REPO = os.path.dirname(TESTS)
sys.path.insert(0, TESTS)

import lib_phone_shell_harness as harness  # noqa: E402

# ---------------------------------------------------------------- the keys
# Anthropic-shaped, 44+ chars, with a middle no preview shows.
GOOD_KEY = "sk-ant-api03-FIXTUREgoodKEY7d1e4c2b9a8f60e1d2c3b4a5f6e7"
BAD_KEY = "sk-ant-api03-FIXTUREBADKEYx0x1x2x3x4x5x6x7x8x9aabbccdd"
NOCREDIT_KEY = "sk-ant-api03-FIXTURENOCREDITq9w8e7r6t5y4u3i2o1pzzxxcc"
OPENAI_KEY = "sk-proj-FIXTUREopenaiQUOTAkey00112233445566778899aabb"
AWAY_KEY = "sk-ant-api03-FIXTUREawayKEYnobodyhome44556677889900aabbcc"
FIXTURE_KEYS = (GOOD_KEY, BAD_KEY, NOCREDIT_KEY, OPENAI_KEY, AWAY_KEY)
# a key the tests type in; never in the roster at start
NEW_KEY = "sk-ant-api03-FIXTUREtypedNEWkey5566778899aabbccddeeff00112"


class _Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):  # quiet
        pass

    def _send(self, status, body):
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        key = self.headers.get("x-api-key") or ""
        auth = self.headers.get("Authorization") or ""
        if not key and auth.lower().startswith("bearer "):
            key = auth[7:]
        self.server.seen.append({"path": self.path, "key_tail": key[-4:]})
        if "SLOW" in key:   # a provider that takes a while: the page moves on meanwhile
            import time
            time.sleep(3.0)
        if "BADKEY" in key:
            return self._send(401, {"type": "error", "error": {
                "type": "authentication_error", "message": "invalid x-api-key"}})
        if "NOCREDIT" in key:
            return self._send(400, {"type": "error", "error": {
                "type": "invalid_request_error",
                "message": "Your credit balance is too low to access the Anthropic API. "
                           "Please go to Plans & Billing to upgrade or purchase credits."}})
        if "QUOTA" in key:
            return self._send(429, {"error": {
                "message": "You exceeded your current quota, please check your plan and billing details.",
                "type": "insufficient_quota", "code": "insufficient_quota"}})
        if "WEIRD" in key:
            return self._send(500, {"error": {"message": "Upstream overloaded, try later"}})
        if self.path.startswith("/anthropic/"):
            return self._send(200, {"data": [
                {"type": "model", "id": "claude-fixture-one", "display_name": "Claude Fixture One"},
                {"type": "model", "id": "claude-fixture-two", "display_name": "Claude Fixture Two"},
            ], "has_more": False})
        return self._send(200, {"data": [{"id": "gpt-fixture-one"}, {"id": "gpt-fixture-two"}]})


class FakeProvider:
    """A provider on this PC only, on a port the PC picks."""

    def __init__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Provider)
        self.httpd.seen = []
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self

    @property
    def base(self):
        return "http://127.0.0.1:%d" % self.httpd.server_address[1]

    @property
    def seen(self):
        return self.httpd.seen

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def dead_base():
    """A base URL nothing listens on (bound, read, then closed)."""
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return "http://127.0.0.1:%d/anthropic" % port


def fixture_agents(provider_base, dead):
    """The roster a person with three Anthropic keys and one OpenAI key has.

    ``Work`` (good) is used by two models, ``Old laptop`` (rejected) by two,
    ``Personal`` (no credits) by one, an OpenAI key (quota) by one, and
    ``Travel`` by one model whose provider address answers nothing.
    """
    anth = provider_base + "/anthropic"
    oai = provider_base + "/openai"

    def agent(aid, name, provider, model, key, key_name, base):
        return {"id": aid, "name": name, "provider": provider, "model": model,
                "api_key": key, "api_key_name": key_name, "api_key_created_at": "2026-09-01",
                "base_url": base, "enabled": True, "identity_profile_id": "shared-default",
                "parameters": {}}
    return [
        agent("claude-opus", "Claude Opus", "anthropic", "claude-opus-5-5", GOOD_KEY, "Work", anth),
        agent("claude-sonnet", "Claude Sonnet", "anthropic", "claude-sonnet-5", GOOD_KEY, "Work", anth),
        agent("claude-old", "Claude Old", "anthropic", "claude-opus-5-5", BAD_KEY, "Old laptop", anth),
        agent("claude-home", "Claude Home", "anthropic", "claude-sonnet-5", NOCREDIT_KEY, "Personal", anth),
        agent("gpt-main", "GPT main", "openai", "gpt-5.5", OPENAI_KEY, "OpenAI team", oai),
        agent("claude-away", "Claude Away", "anthropic", "claude-sonnet-5", AWAY_KEY, "Travel", dead),
        # a second model on the rejected key: the one the share check moves
        agent("claude-spare", "Claude Spare", "anthropic", "claude-sonnet-5", BAD_KEY, "Old laptop", anth),
    ]


_KEY_VARS = ("API_KEY", "APIKEY", "_TOKEN", "CREDENTIALS")

_LAUNCHER = '''
import os, sys, webbrowser, runpy
REPO = %(repo)r
sys.path.insert(0, REPO)
os.chdir(%(data)r)
webbrowser.open = lambda *a, **k: True
webbrowser.open_new = lambda *a, **k: True
webbrowser.open_new_tab = lambda *a, **k: True
%(prelude)s
sys.argv = ["server.py", "--port", "0"]
runpy.run_path(os.path.join(REPO, "server.py"), run_name="__main__")
'''


def make_data_dir(project_root, agents):
    """A fresh data folder holding exactly ``agents`` and nothing of this PC."""
    data = tempfile.mkdtemp(prefix="hr-keys-data-")
    relay = os.path.join(data, "relay")
    os.makedirs(os.path.join(relay, "chats"))
    with open(os.path.join(relay, "last_opened.json"), "w", encoding="utf-8") as handle:
        json.dump({"last_project": project_root}, handle)
    with open(os.path.join(relay, "config.json"), "w", encoding="utf-8") as handle:
        json.dump({"providers": {}, "active_provider": None,
                   "feature_flags": {"engine_mode": "rebuild"}}, handle)
    with open(os.path.join(relay, "roster.json"), "w", encoding="utf-8") as handle:
        json.dump({"agents": agents,
                   "active_agent_id": agents[0]["id"] if agents else None,
                   "active_role_id": None}, handle)
    return data


def http(base_url, method, path, body=None, timeout=20.0):
    """(status, text) of one request to the real server, as a plain client."""
    import urllib.error
    import urllib.request
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(base_url.rstrip("/") + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as err:
        return err.code, err.read().decode("utf-8", "replace")


def read_roster(data_dir):
    with open(os.path.join(data_dir, "relay", "roster.json"), "r", encoding="utf-8") as handle:
        return json.load(handle)


class KeysServer(harness.Server):
    """The real server with its data in ``data_dir``.

    ``prelude`` (keypool-b2a fold 3, empty by default): Python run inside the
    started server process before ``server.py`` -- a test's fake for a
    provider call, so no server code changes for a test."""

    def __init__(self, project_root, data_dir, prelude=""):
        super().__init__(project_root)
        self.data_dir = data_dir
        self.prelude = prelude or ""

    def start(self, timeout=180.0):
        env = {k: v for k, v in os.environ.items()
               if not any(tag in k.upper() for tag in _KEY_VARS)
               and "PROXY" not in k.upper()}
        # Nothing leaves this PC: every address but this PC's own goes to a
        # proxy that is not there, so a provider call fails as "could not
        # reach" instead of reaching a real provider (httpx reads these).
        dead = dead_base().rsplit("/", 1)[0]
        env.update({"HTTP_PROXY": dead, "HTTPS_PROXY": dead, "ALL_PROXY": dead,
                    "NO_PROXY": "127.0.0.1,localhost"})
        launcher = _LAUNCHER % {"repo": REPO, "data": self.data_dir, "prelude": self.prelude}
        return self._launch("hr-keys-srv-", launcher, env=env, timeout=timeout)


class Stack:
    """Provider + project + data folder + server, torn down as one."""

    def __init__(self, agents_fn=fixture_agents, prelude=""):
        self.provider = FakeProvider().start()
        self.dead = dead_base()
        self.project = harness.make_project()
        self.data = make_data_dir(self.project, agents_fn(self.provider.base, self.dead))
        self.server = KeysServer(self.project, self.data, prelude)

    def start(self):
        self.server.start()
        return self

    @property
    def url(self):
        return self.server.url

    def roster(self):
        return read_roster(self.data)

    def http(self, method, path, body=None, timeout=20.0):
        return http(self.url, method, path, body, timeout)

    def stop(self):
        try:
            self.server.stop()
        finally:
            self.provider.stop()
            harness.cleanup_project(self.project)
            harness.cleanup_project(self.data)
