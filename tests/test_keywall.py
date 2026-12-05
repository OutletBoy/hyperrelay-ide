"""keywall -- a saved provider key never leaves this PC.

History: keywall (plan
docs/PLANS/ide-phone/2026-09-23-keywall-a-saved-key-never-leaves-this-pc.md)
walled ``GET /api/agents/key`` -- the one route that returned a saved key in
full, for the legacy key-sharing form -- to callers on this PC. settingslift S4
(plan docs/PLANS/ide-phone/2026-09-22-settingslift-build-the-eight-slices.md,
the S4/S5 security ruling) REMOVED that route: the form now asks the server to
copy a key from one model to another (``POST /api/agents/share-key``), so no
caller -- this PC or a phone -- is ever sent a key.

Contract under test, both polarities (ADR-072):

* the key read is gone for EVERY caller: the agents routes do not answer
  ``/api/agents/key`` for loopback, a remote address, or an unparseable one;
* the routes that remain (the key list, share, add, check) answer a remote
  caller too -- a phone manages keys like the PC -- and NO answer carries the
  key, searched case-insensitively over the whole body;
* the loopback check itself (``is_loopback_caller``, which still walls the
  phone-mode switch) keeps failing closed.

The fixture key is invented for this file, shaped like a provider key so the
search is a real test and not a search for an empty string.
"""
import copy
import io
import json

import pytest

from server.routes import agents, agent_keys
from server.routes.phonemode import is_loopback_caller
from server.routes.shared_state import state

FIXTURE_KEY = "sk-keywall-TEST-FIXTURE-0000000000000000"
CALLERS = [("127.0.0.1", 51000), ("::1", 51000), ("8.8.8.8", 51000), ("2001:db8::1", 51000),
           ("not-an-ip", 51000), ()]


class FakeHandler:
    """A RelayHandler stand-in that captures the JSON answer."""

    def __init__(self, client_address=("127.0.0.1", 51000), path="/api/agents/key", body=None):
        raw = json.dumps(body).encode("utf-8") if body is not None else b""
        self.rfile = io.BytesIO(raw)
        self.headers = {"Content-Length": str(len(raw))}
        self.wfile = io.BytesIO()
        self.status = None
        self.client_address = client_address
        self.path = path

    def send_response(self, status):
        self.status = status

    def send_header(self, key, value):
        pass

    def end_headers(self):
        pass

    @property
    def raw_body(self):
        return self.wfile.getvalue().decode("utf-8")


class FakeAgentManager:
    """The roster the key store reads and writes, in memory."""

    def __init__(self):
        self._disk = {"agents": [
            {"id": "a-one", "name": "Model One", "provider": "anthropic", "model": "m1",
             "api_key": FIXTURE_KEY, "api_key_name": "Work"},
            {"id": "a-two", "name": "Model Two", "provider": "anthropic", "model": "m2", "api_key": ""},
        ], "active_agent_id": "a-one"}
        self._roster = copy.deepcopy(self._disk)

    def _load_roster(self):
        self._roster = copy.deepcopy(self._disk)

    def _save_roster(self):
        self._disk = copy.deepcopy(self._roster)

    def get_agent(self, agent_id):
        return next((a for a in self._roster["agents"] if a["id"] == agent_id), None)

    def list_agents(self, redact_keys=True, include_disabled=False):
        return [dict(a) for a in self._disk["agents"]]


@pytest.fixture
def manager(monkeypatch):
    m = FakeAgentManager()
    monkeypatch.setattr(state, "get_agent_manager", lambda relay_dir: m)
    return m


def _no_key(text):
    return FIXTURE_KEY.lower() not in text.lower() and FIXTURE_KEY[10:-6].lower() not in text.lower()


# -- the key read is gone for everyone ----------------------------------

@pytest.mark.parametrize("caller", CALLERS)
def test_the_key_read_route_is_gone_for_every_caller(manager, caller):
    handler = FakeHandler(client_address=caller, path="/api/agents/key?id=a-one")
    assert agents.handle_get(handler, "/api/agents/key", {"id": ["a-one"]}) is False
    assert agent_keys.handle_get(handler, "/api/agents/key", {"id": ["a-one"]}) is False
    assert handler.raw_body == "" and handler.status is None
    assert not hasattr(agents, "_get_agent_key")


# -- what remains answers everyone, and never with the key --------------

@pytest.mark.parametrize("caller", [("127.0.0.1", 51000), ("8.8.8.8", 51000)])
def test_the_key_list_carries_no_key(manager, caller):
    handler = FakeHandler(client_address=caller, path="/api/agents/keys")
    assert agent_keys.handle_get(handler, "/api/agents/keys", {}) is True
    assert handler.status == 200 and _no_key(handler.raw_body), handler.raw_body
    keys = json.loads(handler.raw_body)["keys"]
    assert [k["name"] for k in keys] == ["Work"] and keys[0]["agent_ids"] == ["a-one"]


@pytest.mark.parametrize("caller", [("127.0.0.1", 51000), ("8.8.8.8", 51000)])
def test_share_copies_on_the_server_and_answers_without_the_key(manager, caller):
    handler = FakeHandler(client_address=caller, path="/api/agents/share-key",
                          body={"to_agent_id": "a-two", "from_agent_id": "a-one"})
    assert agent_keys.handle_post(handler, "/api/agents/share-key") is True
    assert handler.status == 200 and _no_key(handler.raw_body), handler.raw_body
    assert manager._disk["agents"][1]["api_key"] == FIXTURE_KEY


def test_adding_the_same_key_names_it_and_does_not_echo_it(manager):
    handler = FakeHandler(path="/api/agents/keys/add",
                          body={"provider": "anthropic", "name": "Again", "api_key": FIXTURE_KEY.upper()})
    agent_keys.handle_post(handler, "/api/agents/keys/add")
    assert _no_key(handler.raw_body), handler.raw_body
    handler = FakeHandler(path="/api/agents/keys/add",
                          body={"provider": "anthropic", "name": "Again", "api_key": FIXTURE_KEY})
    agent_keys.handle_post(handler, "/api/agents/keys/add")
    assert handler.status == 409 and _no_key(handler.raw_body), handler.raw_body
    assert json.loads(handler.raw_body)["duplicate"]["name"] == "Work"


# -- the wall that stays: the loopback check fails closed ----------------

def _peer(address):
    return FakeHandler(client_address=address)


def test_loopback_check_admits_this_pc_only():
    assert is_loopback_caller(_peer(("127.0.0.1", 51000))) is True
    assert is_loopback_caller(_peer(("::1", 51000))) is True
    assert is_loopback_caller(_peer(("8.8.8.8", 51000))) is False
    assert is_loopback_caller(_peer(("2001:db8::1", 51000))) is False


def test_loopback_check_refuses_what_it_cannot_read():
    assert is_loopback_caller(_peer(("not-an-ip", 51000))) is False
    assert is_loopback_caller(_peer(())) is False


def test_the_google_probe_reads_a_shared_key_on_the_server(manager, monkeypatch):
    """The legacy add form's Google endpoint probe names the model whose key
    it chose (from_agent_id); the server reads the key, the answer has none."""
    from server.routes import agent_probe
    seen = {}

    async def fake_probe(api_key, model):
        seen["key"] = api_key
        return {"recommended": "ai_studio", "resolved_model": model, "resolved_base_url": ""}

    monkeypatch.setattr(agent_probe, "probe_endpoints", fake_probe)
    handler = FakeHandler(path="/api/agents/probe-key", body={"from_agent_id": "a-one", "model": "m1"})
    assert agent_probe.handle_probe_key_post(handler) is True
    assert seen["key"] == FIXTURE_KEY and _no_key(handler.raw_body), handler.raw_body
    handler = FakeHandler(path="/api/agents/probe-key", body={"from_agent_id": "nobody", "model": "m1"})
    agent_probe.handle_probe_key_post(handler)
    assert handler.status == 400 and _no_key(handler.raw_body)


# -- an Azure key is only ever sent to its own Azure address ------------------
# (settingslift S4 attempt 5, blocking A.) An Azure key rides an ``openai``
# record with an Azure address; without that address the only place it could
# go is OpenAI itself, which is someone else's service.

AZURE_KEY = "0123456789abcdef0123456789abcdef"   # invented; Azure's shape (32 hex)
AZURE_BASE = "https://fixture-resource.openai.azure.com/openai/v1"
OPENAI_SPARE = "sk-proj-keywallOPENAIspare0000000000000000"   # invented


def _outbound(monkeypatch):
    """Record every provider call a check or a model listing would make."""
    from server.engine_rebuild.capabilities import adapters, cache_writer
    calls = []

    async def fake_discover(api_key, base_url="", *args, **kwargs):
        calls.append((api_key, base_url))
        return []

    for name in list(adapters.ADAPTERS):
        monkeypatch.setitem(adapters.ADAPTERS, name, fake_discover)
    monkeypatch.setattr(cache_writer, "write_models", lambda *a, **k: None)
    return calls


def _azure_host(url):
    from urllib.parse import urlsplit
    return (urlsplit(url or "").hostname or "").endswith(".openai.azure.com")


def _list_every_provider():
    """Run the live model listing for every provider it lists, over the saved
    records the route hands it (the Azure surface included)."""
    import asyncio
    from server.engine_rebuild.capabilities import roster_listing
    from server.routes import engine_rebuild_agent_capabilities as caps
    for provider in sorted(set(roster_listing._PROVIDER_SURFACES) | {"azure_openai"}):
        asyncio.run(roster_listing.list_live_models(provider, caps._saved_records()))


def test_an_azure_key_with_no_address_is_left_out_of_the_model_listing(manager, monkeypatch):
    """Attempt 6 fix 3: the outbound calls themselves -- the model listing
    never carries an Azure key to an address that is not Azure's."""
    from server import api_key_store as store
    calls = _outbound(monkeypatch)
    assert store.add_key(manager, "azure_openai", "Azure spare", AZURE_KEY)[0] == 200
    # the control: a plain OpenAI key in the same list IS listed, so the
    # recorder sees what a key-list key sends
    assert store.add_key(manager, "openai", "OpenAI spare", OPENAI_SPARE)[0] == 200
    _list_every_provider()
    assert any(key == OPENAI_SPARE for key, _base in calls), calls
    carried = [base for key, base in calls if key == AZURE_KEY]
    assert all(_azure_host(base) for base in carried), carried
    assert all(r.get("api_key") != AZURE_KEY for r in store.unused_key_records(manager))


def test_checking_an_azure_key_with_no_address_says_why_and_calls_nobody(manager, monkeypatch):
    from server import api_key_store as store
    calls = _outbound(monkeypatch)
    status, body = store.add_key(manager, "azure_openai", "Azure spare", AZURE_KEY)
    assert status == 200
    handler = FakeHandler(path="/api/agents/keys/check", body={"id": body["key"]["id"]})
    agent_keys.handle_post(handler, handler.path)
    answer = json.loads(handler.raw_body)
    assert handler.status == 200 and answer["ok"] is False, answer
    # attempt 6 fix 4: a state that waits on the person, not a failure, and
    # it names the next step
    assert answer["kind"] == "needs_address", answer
    assert answer["reason"] == ("This Azure key cannot be checked until a model gives its "
                                "Azure address. Add an Azure model that uses this key, then "
                                "check it."), answer
    assert calls == [], calls
    assert AZURE_KEY not in handler.raw_body


def test_checking_an_azure_key_a_model_holds_uses_that_models_azure_address(manager, monkeypatch):
    from server import api_key_store as store
    calls = _outbound(monkeypatch)
    manager._disk["agents"].append({"id": "a-azure", "name": "Azure model", "provider": "openai",
                                    "model": "gpt-5.5", "api_key": AZURE_KEY, "base_url": AZURE_BASE})
    key = next(k for k in store.list_keys(manager) if k["provider"] == "azure_openai")
    handler = FakeHandler(path="/api/agents/keys/check", body={"id": key["id"]})
    agent_keys.handle_post(handler, handler.path)
    assert handler.status == 200, handler.raw_body
    assert calls == [(AZURE_KEY, AZURE_BASE)], calls
    assert AZURE_KEY not in handler.raw_body


# -- attempt 5 minors 6 and 9: the server's own rules ---------------------------

def _post(path, body):
    handler = FakeHandler(path=path, body=body)
    agent_keys.handle_post(handler, handler.path)
    return handler.status, json.loads(handler.raw_body)


def _work_id(manager):
    from server import api_key_store as store
    return next(k["id"] for k in store.list_keys(manager) if k["name"] == "Work")


@pytest.mark.parametrize("pasted, words", [
    ("sk-proj-" + "a" * 40, "This looks like an OpenAI key; this entry is for Anthropic."),
    ("xai-" + "b" * 40, "This looks like an xAI key; this entry is for Anthropic."),
    ("AIza" + "c" * 35, "This looks like a Google AI Studio key; this entry is for Anthropic."),
])
def test_replace_refuses_a_key_with_another_providers_prefix(manager, pasted, words):
    status, body = _post("/api/agents/keys/replace", {"id": _work_id(manager), "api_key": pasted})
    assert status == 400 and body.get("field") == "api_key", body
    assert body["error"] == words
    assert manager._disk["agents"][0]["api_key"] == FIXTURE_KEY   # unchanged


@pytest.mark.parametrize("pasted", ["sk-ant-api03-" + "d" * 40, "sk-" + "e" * 40, "unknownshape" + "f" * 30])
def test_replace_allows_its_own_prefix_and_an_unrecognised_one(manager, pasted):
    status, body = _post("/api/agents/keys/replace", {"id": _work_id(manager), "api_key": pasted})
    assert status == 200, body
    assert manager._disk["agents"][0]["api_key"] == pasted


def test_a_google_prefix_fits_a_vertex_key(manager):
    from server import api_key_store as store
    status, body = store.add_key(manager, "vertex", "Vertex", "AIza" + "g" * 35)
    assert status == 200, body
    status, body = _post("/api/agents/keys/replace", {"id": body["key"]["id"], "api_key": "AIza" + "h" * 35})
    assert status == 200, body


@pytest.mark.parametrize("value", [12345, ["sk-ant-x"], {"k": "v"}, True])
@pytest.mark.parametrize("route", ["add", "replace"])
def test_a_key_that_is_not_text_is_a_plain_400(manager, route, value):
    body = {"api_key": value, "provider": "anthropic", "name": "Numbers"}
    if route == "replace":
        body["id"] = _work_id(manager)
    status, answer = _post("/api/agents/keys/" + route, body)
    assert status == 400 and answer.get("field") == "api_key", answer
    assert answer["error"] == "Paste the key as text."
    assert all(k.get("name") != "Numbers" for k in manager._disk.get("api_keys", []))


def test_the_page_reads_the_servers_prefix_table():
    """One source: the table lives in server/api_key_prefixes.json; the list
    route hands it to the page, and the page keeps no table of its own."""
    import os
    import re
    from server import api_key_store as store
    here = os.path.dirname(os.path.abspath(__file__))
    repo = os.path.dirname(here)
    with open(os.path.join(repo, "server", "api_key_prefixes.json"), encoding="utf-8") as handle:
        table = json.load(handle)["prefixes"]
    assert store.KEY_PREFIXES == table and table
    for rel in ("js/components/settings/api-keys-dialogs.js", "js/components/settings/api-keys-shared.js"):
        with open(os.path.join(repo, *rel.split("/")), encoding="utf-8") as handle:
            text = handle.read()
        for row in table:
            assert not re.search(r"['\"]%s['\"]" % re.escape(row["prefix"]), text), (rel, row["prefix"])


def test_the_key_list_carries_the_prefix_table(manager):
    from server import api_key_store as store
    handler = FakeHandler(path="/api/agents/keys")
    agent_keys.handle_get(handler, "/api/agents/keys", {})
    body = json.loads(handler.raw_body)
    assert body["key_prefixes"] == store.KEY_PREFIXES
    assert _no_key(handler.raw_body)


def test_each_check_is_numbered_and_timed_to_the_millisecond(manager, monkeypatch):
    calls = _outbound(monkeypatch)
    key_id = _work_id(manager)
    status, first = _post("/api/agents/keys/check", {"id": key_id})
    status2, second = _post("/api/agents/keys/check", {"id": key_id})
    assert status == status2 == 200 and len(calls) == 2
    assert isinstance(first["seq"], int) and second["seq"] == first["seq"] + 1, (first, second)
    import re
    assert re.search(r"T\d\d:\d\d:\d\d\.\d{3}", second["at"]), second["at"]
    from server import api_key_store as store
    kept = next(k for k in store.list_keys(manager) if k["id"] == key_id)["last_check"]
    assert kept["seq"] == second["seq"] and kept["at"] == second["at"]


def test_replace_skips_the_prefix_rule_for_a_key_with_no_provider(manager):
    """A key only an old model record holds, with no provider on it: there is
    nothing to compare a prefix with, so Replace does not refuse it."""
    from server import api_key_store as store
    manager._disk["agents"].append({"id": "a-old", "name": "Old", "provider": "", "model": "m",
                                    "api_key": "legacy-" + "q" * 30})
    key = next(k for k in store.list_keys(manager) if "a-old" in k["agent_ids"])
    status, body = _post("/api/agents/keys/replace", {"id": key["id"], "api_key": "sk-proj-" + "r" * 40})
    assert status == 200, body


# -- the page's provider list is the server's (attempt 6 fix 7; ADR-072) ------

def test_every_provider_the_page_offers_is_one_the_server_accepts():
    """Enforcer: the ids in KEY_PROVIDERS (js/components/settings/api-keys-shared.js)
    are each in ``api_key_store.known_providers()`` -- so a provider the page
    offers is never one the server would refuse."""
    import os
    import re
    from server import api_key_store as store
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "js", "components", "settings", "api-keys-shared.js")
    with open(path, "r", encoding="utf-8") as handle:
        source = handle.read()
    block = re.search(r"var KEY_PROVIDERS = \[(.*?)\];", source, re.S)
    assert block, "KEY_PROVIDERS is not where this test reads it"
    ids = re.findall(r"\{\s*id:\s*'([^']+)'", block.group(1))
    assert len(ids) >= 5, ids
    known = store.known_providers()
    assert [i for i in ids if i not in known] == [], (ids, sorted(known))
