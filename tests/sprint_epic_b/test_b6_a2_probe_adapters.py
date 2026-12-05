"""Epic B Slice B6-a2 -- PROBE + ADAPTERS.

Oracle (ADR-022): the B6 design spec
(docs/superpowers/specs/2026-07-13-epic-b6-local-llm-design.md) Sec 4 (probe
contract + the operator-input invariant), Sec 7 (capability posture, no
carve-out), Sec 8 (offline UX) + the plan Tasks 4-5 + the a2 FIRE Task C -- NEVER
the code under test. Zero live network: every probe/adapter drive uses a fake
httpx transport or a fake response shape.

Three surfaces:
  A -- the classification probe route (shape-not-port, guardrailed, data-only).
  B -- local ADAPTERS (live enumeration) + the HONEST-ABSENCE pin (unreachable
       runtime => NO absence claim, the vertex no-listing rule extended).
  C -- the two routed a1-CQ forward findings (local default base_url never a
       cloud URL; the compaction keyless-compat arms).
"""
from __future__ import annotations

import asyncio
import inspect
import json

import pytest


_LOCAL_CLASSES = ("ollama", "lmstudio", "openai_compat")
_OLLAMA_DEFAULT = "http://localhost:11434"
_LMSTUDIO_DEFAULT = "http://localhost:1234"


# ===========================================================================
# Fake httpx transport for the PROBE route (Task A). No live network.
# ===========================================================================

class _FakeResp:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx
            raise httpx.HTTPStatusError("err", request=None, response=None)


class _FakeProbeClient:
    """Stands in for httpx.AsyncClient in the probe module. RESPONDER maps a URL
    to a _FakeResp (or raises to model an unreachable runtime). Records every
    (method, url) + the client's init kwargs so the GET-only / suffix-allowlist /
    follow_redirects / timeout guardrails are behaviourally tripwired."""
    responder = staticmethod(lambda url: _FakeResp(404, {}))
    calls: list = []
    inits: list = []

    def __init__(self, *a, **kw):
        _FakeProbeClient.inits.append(kw)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, **kw):
        _FakeProbeClient.calls.append(("GET", url))
        return _FakeProbeClient.responder(url)


def _install_fake_probe_client(monkeypatch, responder):
    """Point the probe module's httpx.AsyncClient at the fake, keeping the REAL
    exception classes so the module's except-clauses still catch."""
    import httpx
    # ADR-029 evolution (a2 CQ extraction): the probe machinery moved from the
    # route module into the capabilities service; the fake targets ITS httpx.
    import server.engine_rebuild.capabilities.local_probe as mod
    import types
    fake_httpx = types.SimpleNamespace(
        AsyncClient=_FakeProbeClient,
        ConnectError=httpx.ConnectError,
        ConnectTimeout=httpx.ConnectTimeout,
        TimeoutException=httpx.TimeoutException,
        HTTPError=httpx.HTTPError,
    )
    _FakeProbeClient.calls = []
    _FakeProbeClient.inits = []
    _FakeProbeClient.responder = staticmethod(responder)
    monkeypatch.setattr(mod, "httpx", fake_httpx)
    return mod


def _ollama_tags(*names):
    return _FakeResp(200, {"models": [{"name": n, "model": n} for n in names]})


def _v1_models(*ids):
    return _FakeResp(200, {"object": "list",
                           "data": [{"id": i, "object": "model"} for i in ids]})


def _detect(mod, base_url=None):
    return asyncio.run(mod._detect_runtimes(base_url))


# ===========================================================================
# TASK A -- classification probe route
# ===========================================================================

def test_probe_get_only_fixed_suffixes(monkeypatch):
    """Spec Sec 4 guardrail: only GET, only the two fixed well-known suffixes are
    ever composed -- no other path is reachable through the probe."""
    def responder(url):
        if url.endswith("/api/tags"):
            return _ollama_tags("llama3.2:1b")
        return _FakeResp(404, {})
    mod = _install_fake_probe_client(monkeypatch, responder)
    assert mod._ALLOWED_SUFFIXES == ("/api/tags", "/v1/models")

    _detect(mod, _OLLAMA_DEFAULT)
    assert _FakeProbeClient.calls, "the probe must issue at least one request"
    for method, url in _FakeProbeClient.calls:
        assert method == "GET", f"non-GET probe request: {method} {url}"
        assert any(url.endswith(s) for s in mod._ALLOWED_SUFFIXES), \
            f"probe composed a non-allowlisted path: {url}"


def test_probe_never_follows_redirects(monkeypatch):
    """Spec Sec 4 guardrail: the probe client is built with follow_redirects=False
    (a redirect must never be chased to an unintended host)."""
    mod = _install_fake_probe_client(monkeypatch, lambda url: _ollama_tags("m"))
    _detect(mod, _OLLAMA_DEFAULT)
    assert _FakeProbeClient.inits, "no probe client was constructed"
    for kw in _FakeProbeClient.inits:
        assert kw.get("follow_redirects") is False, \
            f"probe client did not disable redirects: {kw}"


def test_classification_by_shape_not_port(monkeypatch):
    """Spec Sec 4: classification is by RESPONSE SHAPE, never port. An Ollama-shaped
    /api/tags answer on an off-default port (:9999) still classifies as ollama."""
    odd = "http://localhost:9999"

    def responder(url):
        if url == odd + "/api/tags":
            return _ollama_tags("llama3.2:1b")
        return _FakeResp(404, {})
    mod = _install_fake_probe_client(monkeypatch, responder)
    runtimes = _detect(mod, odd)
    assert len(runtimes) == 1
    assert runtimes[0]["provider"] == "ollama"
    assert runtimes[0]["base_url"] == odd


def test_lmstudio_only_on_its_default_port(monkeypatch):
    """Spec Sec 4: a /v1/models answer classifies lmstudio ONLY on the LM Studio
    default port; the same shape on any other base is the generic openai_compat."""
    # default LM Studio port -> lmstudio
    mod = _install_fake_probe_client(
        monkeypatch,
        lambda url: _v1_models("qwen2.5-7b") if url.endswith("/v1/models") else _FakeResp(404),
    )
    rt = _detect(mod, _LMSTUDIO_DEFAULT)
    assert len(rt) == 1 and rt[0]["provider"] == "lmstudio"

    # same /v1/models shape on a non-default base -> openai_compat
    other = "http://192.168.1.50:8000"
    mod = _install_fake_probe_client(
        monkeypatch,
        lambda url: _v1_models("mixtral") if url.endswith("/v1/models") else _FakeResp(404),
    )
    rt = _detect(mod, other)
    assert len(rt) == 1 and rt[0]["provider"] == "openai_compat"


def test_unreachable_candidate_omitted_no_error_echo(monkeypatch):
    """Spec Sec 4: an unreachable candidate is SILENTLY absent from runtimes; the
    route stays data-only (no error field, no body echo). Both defaults down -> []."""
    import httpx

    def responder(url):
        raise httpx.ConnectError("Connection refused")
    mod = _install_fake_probe_client(monkeypatch, responder)
    runtimes = _detect(mod, None)  # no base_url -> both defaults probed
    assert runtimes == [], f"unreachable defaults must yield no runtimes: {runtimes}"


def test_model_ids_sanitized(monkeypatch):
    """Spec Sec 4: model ids/names are serialized through the SAME single sanitizer
    detect-key uses -- display_name via sanitize_display_name (the ONE sanitization
    point), model_id RAW (byte-identical to agent_key_detect's model list, so an
    Ollama colon-bearing routing id survives intact)."""
    from server.engine_rebuild.capabilities.cache_writer import sanitize_display_name
    hostile = "llama3.2:1b\n<script>alert(1)</script>"

    mod = _install_fake_probe_client(
        monkeypatch,
        lambda url: _ollama_tags(hostile) if url.endswith("/api/tags") else _FakeResp(404),
    )
    rt = _detect(mod, _OLLAMA_DEFAULT)
    entry = rt[0]["models"][0]
    # display_name bounded by the one sanitizer (no newline, no angle brackets)
    assert entry["display_name"] == sanitize_display_name(hostile)
    assert "<" not in entry["display_name"] and "\n" not in entry["display_name"]
    # model_id passes through RAW exactly as detect-key does -- the colon-bearing
    # Ollama routing id is preserved (sanitizing it would break routing).
    assert entry["model_id"] == hostile


def test_probe_body_never_echoed(monkeypatch):
    """Spec Sec 4: response bodies are shape-classified and mined for model ids
    only -- never echoed into the runtimes payload beyond the sanitized model
    fields. A stray top-level body key must not surface anywhere in the result."""
    secret = "SENSITIVE-DIAGNOSTIC-BLOB"

    def responder(url):
        if url.endswith("/api/tags"):
            return _FakeResp(200, {"models": [{"name": "m1"}], "server_note": secret})
        return _FakeResp(404)
    mod = _install_fake_probe_client(monkeypatch, responder)
    runtimes = _detect(mod, _OLLAMA_DEFAULT)
    assert secret not in json.dumps(runtimes), "probe leaked a raw body field"
    assert runtimes[0]["models"] == [{"model_id": "m1", "display_name": "m1"}]


def test_probe_route_docstring_quotes_the_operator_input_invariant():
    """Spec Sec 4 (BINDING): the route module docstring states the operator-input
    invariant + the ADR-049 escalation rule -- so the safety argument travels with
    the code, not just the spec."""
    import server.routes.local_runtime_detect as mod
    doc = (mod.__doc__ or "")
    low = doc.lower()
    assert "operator" in low and "invariant" in low
    assert "adr-049" in low
    # names the untrusted-source escalation (any future untrusted base_url writer
    # is the ADR-049 untrusted-input->egress class + its own Full-SDD guard)
    assert "untrusted" in low


@pytest.mark.gate
def test_probe_route_has_no_untrusted_call_sites():
    """Spec Sec 4 SOURCE TRIPWIRE: the detect route path is referenced ONLY by the
    route module itself + its registration. At a2 time there is NO caller that
    receives model/agent-authored input (a3 adds the add-flow UI caller and evolves
    this tripwire per ADR-029 -- see the comment)."""
    import os
    import server.routes.local_runtime_detect as mod
    path_literal = "/api/engine-rebuild/local-runtimes/detect"
    repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    hits = []
    for base in ("server", "js"):
        root = os.path.join(repo, base)
        for dirpath, _dirs, files in os.walk(root):
            for fn in files:
                if not fn.endswith((".py", ".js")):
                    continue
                fp = os.path.join(dirpath, fn)
                try:
                    with open(fp, encoding="utf-8") as fh:
                        if path_literal in fh.read():
                            hits.append(os.path.relpath(fp, repo).replace("\\", "/"))
                except (OSError, UnicodeDecodeError):
                    continue
    # a2: only the route module + the POST-dispatch registration may name it.
    # ADR-029 evolution (a3): the add-flow Local-branch module is now the operator-
    # input caller that POSTs this route -- an add-flow/roster-path call site (the
    # invariant holds: it carries first-party operator input, never model-authored).
    allowed = {
        "server/routes/local_runtime_detect.py",
        "server/routes/__init__.py",
        "js/components/settings-tabs/agent-add-flow-local.js",
        # realauto-b fix2 (16749033d): the confinement table names the route
        # to mark it person-only (the agent is refused it). A deny entry, not
        # a caller: it narrows who reaches the route, never widens it.
        "server/engine_rebuild/confinement/person_only_routes.py",
    }
    assert set(hits) <= allowed, f"unexpected caller of the probe route path: {hits}"


# ===========================================================================
# TASK B -- local adapters + honest absence
# ===========================================================================

def _fresh_manager(tmp_path):
    from server.agent_manager import AgentManager
    relay = tmp_path / "relay"
    relay.mkdir()
    (relay / "roster.json").write_text(json.dumps({"agents": []}), encoding="utf-8")
    return AgentManager(str(relay))


def test_local_adapters_registered_for_the_three_classes():
    """Plan Task 5: the three local classes resolve to a discovery adapter -- both
    in the ADAPTERS registry and in the agent_key_detect family mapping."""
    from server.engine_rebuild.capabilities.adapters import ADAPTERS
    from server.routes.agent_key_detect import _adapter_key_for_record
    for cls in _LOCAL_CLASSES:
        assert cls in ADAPTERS, f"{cls} missing from ADAPTERS"
        key = _adapter_key_for_record({"provider": cls, "model": "llama3.2:1b"})
        assert key == cls, f"{cls} record did not map to its adapter ({key})"


def test_ollama_adapter_enumerates_via_api_tags(monkeypatch):
    """Ollama adapter enumerates against the agent base_url via /api/tags, mapping
    each entry to a DiscoveredModel (id raw, display raw -- cache_writer sanitizes)."""
    import server.engine_rebuild.capabilities.adapters.local as loc
    captured = {}

    class _Client:
        def __init__(self, *a, **k):
            captured["init"] = k

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **k):
            captured["url"] = url
            return _FakeResp(200, {"models": [{"name": "llama3.2:1b"},
                                              {"name": "qwen3:0.6b"}]})
    monkeypatch.setattr(loc.httpx, "AsyncClient", _Client)
    models = asyncio.run(ADAPTERS_ollama()("", "http://localhost:11434"))
    assert captured["url"] == "http://localhost:11434/api/tags"
    assert [m.model_id for m in models] == ["llama3.2:1b", "qwen3:0.6b"]


def ADAPTERS_ollama():
    from server.engine_rebuild.capabilities.adapters import ADAPTERS
    return ADAPTERS["ollama"]


def test_runtime_down_never_flags_rostered_models_absent(tmp_path, monkeypatch):
    """THE PIN (spec Sec 7, load-bearing): an UNREACHABLE local runtime yields
    models == [] AND absent_model_ids == [] -- runtime-off is unreachable, NOT
    retired. The adapter RAISES on connection failure so refresh flows through the
    SAME no-absence-claim branch a vertex-empty refresh uses (never a local special
    case in the route; never rostered-minus-empty)."""
    import httpx
    from server.routes import agent_key_detect as akd
    from server.engine_rebuild.capabilities.adapters import ADAPTERS

    async def _down(api_key="", base_url=""):
        raise httpx.ConnectError("Connection refused")
    monkeypatch.setitem(ADAPTERS, "ollama", _down)

    mgr = _fresh_manager(tmp_path)
    mgr.add_agent({"id": "olla", "name": "Local", "provider": "ollama",
                   "model": "llama3.2:1b", "api_key": "",
                   "base_url": "http://localhost:11434"})
    record = mgr.get_agent("olla")
    result = asyncio.run(akd._refresh_agent(mgr, record))
    assert result["absent_model_ids"] == [], \
        "a downed runtime must NOT flag its rostered models retired"
    assert result["models"] == []


def test_runtime_up_missing_model_IS_absent(tmp_path, monkeypatch):
    """Absence STILL works when the runtime answers: a live listing that lacks a
    rostered same-surface model flags it absent (the Sec-15 signal survives)."""
    from server.routes import agent_key_detect as akd
    from server.engine_rebuild.capabilities.adapters import ADAPTERS, DiscoveredModel

    async def _up(api_key="", base_url=""):
        return [DiscoveredModel(model_id="llama3.2:1b", display_name="llama3.2:1b")]
    monkeypatch.setitem(ADAPTERS, "ollama", _up)

    mgr = _fresh_manager(tmp_path)
    mgr.add_agent({"id": "a-present", "name": "Present", "provider": "ollama",
                   "model": "llama3.2:1b", "api_key": "",
                   "base_url": "http://localhost:11434"})
    mgr.add_agent({"id": "a-gone", "name": "Gone", "provider": "ollama",
                   "model": "retired:13b", "api_key": "",
                   "base_url": "http://localhost:11434"})
    record = mgr.get_agent("a-present")
    result = asyncio.run(akd._refresh_agent(mgr, record))
    assert "retired:13b" in result["absent_model_ids"]
    assert "llama3.2:1b" not in result["absent_model_ids"]


@pytest.mark.parametrize("cls", list(_LOCAL_CLASSES))
def test_local_native_search_false_is_authoritative(cls, tmp_path):
    """Spec Sec 7: every local class resolves native_search False (authoritative via
    the floor -- a local id matches no manifest entry) AND is never in the delegate
    pool (census the gate's frozenset)."""
    from server.engine_rebuild.capabilities.resolver import resolve
    from server.engine_rebuild.web_search_delegate import (
        _DELEGATE_PROVIDERS, delegate_provider_supported,
    )
    from server.engine_rebuild.model_router import Provider

    record = {"provider": cls, "model": "llama3.2:1b",
              "base_url": "http://localhost:11434"}
    profile = resolve("llama3.2:1b", record, relay_dir=str(tmp_path))
    assert profile.native_search is False

    prov = Provider(cls)
    assert prov not in _DELEGATE_PROVIDERS, f"{cls} must never be a search delegate"
    assert delegate_provider_supported(prov) is False


def test_local_agents_inherit_the_permission_floors():
    """Spec Sec 7 + ADR-055 rider (sec-14 slice, made EXPLICIT): the permission /
    mode-gate path carries NO provider-class carve-out -- it keys on tool tier +
    interaction mode, never on provider identity. Source assertion against the gate:
    approval_posture takes (mode, tier) only, and no local class string appears."""
    import server.engine_rebuild.mode_policy as mp
    src = inspect.getsource(mp)
    for cls in _LOCAL_CLASSES:
        assert cls not in src, f"mode gate leaked a {cls} carve-out"
    sig = inspect.signature(mp.approval_posture)
    assert list(sig.parameters) == ["mode", "tier"], \
        f"approval_posture must key on mode/tier, not provider: {list(sig.parameters)}"
    assert "provider" not in [p for p in inspect.signature(mp.is_tool_available).parameters]


# ===========================================================================
# TASK C -- the two routed a1-CQ findings
# ===========================================================================

def test_local_default_base_url_never_a_cloud_url():
    """a1-CQ finding 1: _get_default_base_url resolves each local class to a
    loopback/empty default -- NEVER the OpenAI cloud fallback a local class would
    otherwise inherit from the unknown-provider branch."""
    from server.agent_manager import AgentManager
    fn = AgentManager._get_default_base_url
    # bound-free call: the method reads no instance state
    inst = AgentManager.__new__(AgentManager)
    assert fn(inst, "ollama") == "http://localhost:11434"
    assert fn(inst, "lmstudio") == "http://localhost:1234"
    assert fn(inst, "openai_compat") == ""  # no sensible default; the record supplies it
    for cls in _LOCAL_CLASSES:
        url = fn(inst, cls)
        assert "openai.com" not in url and "api." not in url, \
            f"{cls} resolved to a cloud URL: {url}"


# --- compaction keyless-compat arms (both services) ------------------------

def _fake_openai_capturing(monkeypatch, target_module):
    """Point target_module's `import openai` at a real AsyncOpenAI wrapped with an
    httpx MockTransport, so the REAL SDK auth logic runs (empty key -> no auth
    header per openai 2.x) but zero live network happens. Returns the capture dict."""
    import openai
    import httpx
    cap = {}

    def _handler(request):
        cap["url"] = str(request.url)
        cap["headers"] = {k.lower(): v for k, v in request.headers.items()}
        return httpx.Response(200, json={"choices": [{"message": {"content": "SUM"}}]})

    real_ctor = openai.AsyncOpenAI

    def _ctor(**kw):
        kw["http_client"] = httpx.AsyncClient(transport=httpx.MockTransport(_handler))
        return real_ctor(**kw)
    monkeypatch.setattr(openai, "AsyncOpenAI", _ctor)
    return cap


@pytest.mark.parametrize("svc_name", ["compact_service", "microcompact_service"])
def test_compaction_local_class_does_not_raise(svc_name, monkeypatch):
    """a1-CQ finding 2: a local-class compaction dispatch no longer hits the
    RuntimeError else-branch -- it routes into the EXISTING _call_openai_compatible
    with the agent's REAL base_url and NO Authorization header (keyless)."""
    import importlib
    from server.engine_rebuild.model_router import Provider
    svc = importlib.import_module(f"server.engine_rebuild.{svc_name}")
    dispatch = getattr(svc, "_dispatch_compaction_call", None) or \
        getattr(svc, "_dispatch_microcompaction_call")

    cap = _fake_openai_capturing(monkeypatch, svc)
    out = asyncio.run(dispatch(prompt="summarize", model="llama3.2:1b",
                               provider=Provider.OLLAMA, api_key="",
                               agent_base_url="http://localhost:11434/v1"))
    assert out == "SUM"
    assert cap["url"].startswith("http://localhost:11434/v1")
    assert "authorization" not in cap["headers"], \
        f"keyless local compaction leaked an auth header: {cap['headers']}"


@pytest.mark.parametrize("svc_name", ["compact_service", "microcompact_service"])
def test_compaction_cloud_arms_unchanged(svc_name, monkeypatch):
    """Mutant guard: the cloud arms stay byte-identical -- an openai compaction with
    a real key still carries the Bearer auth header and hits the SDK default host."""
    import importlib
    from server.engine_rebuild.model_router import Provider
    svc = importlib.import_module(f"server.engine_rebuild.{svc_name}")
    dispatch = getattr(svc, "_dispatch_compaction_call", None) or \
        getattr(svc, "_dispatch_microcompaction_call")

    cap = _fake_openai_capturing(monkeypatch, svc)
    out = asyncio.run(dispatch(prompt="summarize", model="gpt-5",
                               provider=Provider.OPENAI, api_key="sk-real-key"))
    assert out == "SUM"
    assert cap["headers"].get("authorization") == "Bearer sk-real-key"


@pytest.mark.parametrize("svc_name", ["compact_service", "microcompact_service"])
def test_compaction_unmapped_provider_still_raises(svc_name):
    """Mutant guard: a genuinely-unmapped provider STILL raises RuntimeError -- the
    else-branch is preserved for everything outside the cloud + local arms."""
    import importlib
    from server.engine_rebuild.model_router import Provider
    svc = importlib.import_module(f"server.engine_rebuild.{svc_name}")
    dispatch = getattr(svc, "_dispatch_compaction_call", None) or \
        getattr(svc, "_dispatch_microcompaction_call")

    with pytest.raises(RuntimeError):
        asyncio.run(dispatch(prompt="x", model="mystery", provider=Provider.UNKNOWN,
                             api_key=""))

def test_probe_timeouts_are_the_two_named_constants(monkeypatch):
    """Spec-review catch (a2): the timeout guardrail had no tripwire. The
    concurrent default sweep must use the FAST timeout and an explicit
    operator URL the LONGER one -- collapsing or swapping them silently slows
    the zero-typing happy path. Mutant: swap the constants and both fail."""
    mod = _install_fake_probe_client(monkeypatch, lambda url: _ollama_tags("m"))
    _detect(mod, None)
    assert _FakeProbeClient.inits, "default sweep must construct probe clients"
    assert all(kw.get("timeout") == mod._DEFAULT_PROBE_TIMEOUT
               for kw in _FakeProbeClient.inits), (
        "the no-base_url sweep must use _DEFAULT_PROBE_TIMEOUT")
    _FakeProbeClient.inits = []
    _detect(mod, "http://box:9999")
    assert _FakeProbeClient.inits, "explicit probe must construct a client"
    assert all(kw.get("timeout") == mod._EXPLICIT_PROBE_TIMEOUT
               for kw in _FakeProbeClient.inits), (
        "the explicit-base_url probe must use _EXPLICIT_PROBE_TIMEOUT")
    assert mod._DEFAULT_PROBE_TIMEOUT < mod._EXPLICIT_PROBE_TIMEOUT, (
        "the sweep timeout must stay the fast one")

def test_compaction_keyless_without_base_url_raises_not_cloud_default():
    """a2 CQ catch: with agent_base_url empty, a keyless local class used to omit
    the base_url kwarg entirely -- the openai SDK then targets ITS OWN default
    host (api.openai.com): a silent cloud egress for a keyless local request.
    Both services must fail LOUDLY instead. Mutant: drop the guard and the SDK
    default resumes (this test constructs no client at all when the guard fires,
    so a raise is the only pass)."""
    import asyncio
    import pytest
    from server.engine_rebuild.model_router import Provider
    from server.engine_rebuild import compact_service, microcompact_service
    for svc in (compact_service, microcompact_service):
        with pytest.raises(RuntimeError, match="base_url"):
            asyncio.run(svc._call_openai_compatible(
                "prompt", "llama3.2:1b", Provider.OLLAMA, "", agent_base_url="",
            ))
