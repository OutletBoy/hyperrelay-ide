"""EgressPolicy: allowlist sources, verdicts, normalization, grant persistence.

Also covers web_fetch's do-time consult of the policy at BOTH SSRF call sites
(first request + every redirect hop), composing with (never replacing) the SSRF
guard -- SSRF first, allowlist second.
"""
import json
import os
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from server.engine_rebuild.confinement.egress import EgressPolicy
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools.web_fetch import WebFetchTool


def _ctx(working_dir: str) -> ToolContext:
    return ToolContext(session_id="t1d1-egress", agent_id="pytest", working_dir=working_dir)


@pytest.fixture()
def store_file():
    d = Path(tempfile.mkdtemp())
    return d / "host-grants.json"


def _policy(store_file, provider_hosts=("api.anthropic.com", "generativelanguage.googleapis.com")):
    return EgressPolicy(provider_hosts=frozenset(provider_hosts), grant_file=store_file)


def test_provider_hosts_allowed(store_file):
    p = _policy(store_file)
    assert p.verdict("https://api.anthropic.com/v1/messages") == "allowed"


def test_loopback_allowed(store_file):
    p = _policy(store_file)
    assert p.verdict("http://127.0.0.1:8321/api/config") == "allowed"
    assert p.verdict("http://localhost:8321/x") == "allowed"


def test_novel_host_is_novel(store_file):
    p = _policy(store_file)
    assert p.verdict("https://evil.example.com/exfil") == "novel"


def test_normalization_case_and_port(store_file):
    p = _policy(store_file)
    assert p.verdict("https://API.Anthropic.COM:443/v1") == "allowed"


def test_grant_persists_and_allows(store_file):
    p = _policy(store_file)
    p.grant_host("data.example.org")
    assert p.verdict("https://data.example.org/api") == "allowed"
    p2 = _policy(store_file)  # fresh instance, same file
    assert p2.verdict("https://data.example.org/api") == "allowed"


def test_unparseable_url_is_novel_not_crash(store_file):
    p = _policy(store_file)
    assert p.verdict("not a url ://") == "novel"


def test_corrupt_grant_file_fails_safe(store_file):
    store_file.parent.mkdir(parents=True, exist_ok=True)
    store_file.write_text("{corrupt", encoding="utf-8")
    p = _policy(store_file)
    assert p.verdict("https://previously-granted.example.com/x") == "novel"  # shrink to seed
    assert p.verdict("https://api.anthropic.com/v1") == "allowed"            # seed intact


# ---------------------------------------------------------------------------
# web_fetch do-time enforcement (both SSRF call sites; SSRF first, allowlist second)
# ---------------------------------------------------------------------------


def test_web_fetch_refuses_novel_host_with_no_network(monkeypatch, tmp_path, store_file):
    """A novel host is refused at the FIRST site before any network I/O.

    The SSRF guard is made to pass (public IP) so the ONLY thing that can refuse
    a public host is the egress allowlist. _build_client is booby-trapped: if the
    egress gate fails to short-circuit, the network build fires and the flag trips.
    """
    policy = EgressPolicy(provider_hosts=frozenset(), grant_file=store_file)  # loopback-only seed
    monkeypatch.setattr(
        "server.engine_rebuild.tools.web_fetch._get_egress_policy", lambda: policy
    )
    monkeypatch.setattr(
        "server.engine_rebuild.utils.ssrf_guard._resolve_host", lambda host: "93.184.216.34"
    )
    built = {"n": 0}

    def _boom():
        built["n"] += 1
        raise AssertionError("network client must not be built for a novel host")

    monkeypatch.setattr("server.engine_rebuild.tools.web_fetch._build_client", _boom)

    result = WebFetchTool().execute(
        {"url": "https://evil.example.com/exfil"}, _ctx(str(tmp_path))
    )
    assert result.is_error
    assert "evil.example.com" in result.content
    assert "allowlist" in result.content.lower()
    assert built["n"] == 0  # egress refused BEFORE any network client was opened


def test_web_fetch_allows_seeded_host_past_egress_gate(monkeypatch, tmp_path, store_file):
    """An allowed host clears the egress gate and the fetch proceeds (mock transport)."""
    policy = EgressPolicy(provider_hosts=frozenset({"example.com"}), grant_file=store_file)
    monkeypatch.setattr(
        "server.engine_rebuild.tools.web_fetch._get_egress_policy", lambda: policy
    )
    monkeypatch.setattr(
        "server.engine_rebuild.utils.ssrf_guard._resolve_host", lambda host: "93.184.216.34"
    )

    def _handler(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        return httpx.Response(200, headers={"content-type": "text/plain"}, text="ok")

    mock_client = httpx.Client(transport=httpx.MockTransport(_handler), follow_redirects=False)
    with patch(
        "server.engine_rebuild.tools.web_fetch._build_client", return_value=mock_client
    ):
        result = WebFetchTool().execute({"url": "https://example.com/"}, _ctx(str(tmp_path)))
    assert not result.is_error
    assert "ok" in result.content


def test_web_fetch_refuses_novel_redirect_hop(monkeypatch, tmp_path, store_file):
    """First hop allowed; a redirect Location to a novel host is refused AT THE HOP.

    Mirrors the SSRF per-hop discipline in web_fetch._follow_with_validation --
    every redirect target is re-validated through the egress gate, not just the
    first request.
    """
    policy = EgressPolicy(provider_hosts=frozenset({"start.example.com"}), grant_file=store_file)
    monkeypatch.setattr(
        "server.engine_rebuild.tools.web_fetch._get_egress_policy", lambda: policy
    )
    monkeypatch.setattr(
        "server.engine_rebuild.utils.ssrf_guard._resolve_host", lambda host: "93.184.216.34"
    )

    def _handler(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        return httpx.Response(302, headers={"Location": "https://evil.example.com/"})

    mock_client = httpx.Client(transport=httpx.MockTransport(_handler), follow_redirects=False)
    with patch(
        "server.engine_rebuild.tools.web_fetch._build_client", return_value=mock_client
    ):
        result = WebFetchTool().execute(
            {"url": "https://start.example.com/"}, _ctx(str(tmp_path))
        )
    assert result.is_error
    assert "evil.example.com" in result.content
    assert "allowlist" in result.content.lower()


# ---------------------------------------------------------------------------
# e1s-R3 [B]: web_fetch threads ctx.session_id -> the tool layer honors + CONSUMES
# the once-grant the gate mints for a pointed host (end-to-end at the tool layer)
# ---------------------------------------------------------------------------


def test_web_fetch_consumes_once_grant_then_recards(monkeypatch, tmp_path, store_file):
    """A session once-grant (the host tier, still offered to direct callers; since
    webreach D2 a card's Accept mints a CALL grant instead) lets the fetch proceed
    EXACTLY ONCE; because web_fetch threads ctx.session_id into the authoritative
    verdict (default consume=True), the single-shot grant is spent on the real fetch and
    the next attempt to the same host re-cards."""
    sid = "t1d1-egress"  # == _ctx(...).session_id
    policy = EgressPolicy(provider_hosts=frozenset(), grant_file=store_file)  # loopback-only seed
    policy.grant_host("docs.example.com", session_id=sid, scope="once")
    monkeypatch.setattr(
        "server.engine_rebuild.tools.web_fetch._get_egress_policy", lambda: policy
    )
    monkeypatch.setattr(
        "server.engine_rebuild.utils.ssrf_guard._resolve_host", lambda host: "93.184.216.34"
    )

    def _handler(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        return httpx.Response(200, headers={"content-type": "text/plain"}, text="ok")

    with patch(
        "server.engine_rebuild.tools.web_fetch._build_client",
        return_value=httpx.Client(transport=httpx.MockTransport(_handler), follow_redirects=False),
    ):
        first = WebFetchTool().execute({"url": "https://docs.example.com/x"}, _ctx(str(tmp_path)))
    assert not first.is_error and "ok" in first.content
    # once-grant consumed on the real fetch -> the second attempt re-cards (refused).
    with patch(
        "server.engine_rebuild.tools.web_fetch._build_client",
        return_value=httpx.Client(transport=httpx.MockTransport(_handler), follow_redirects=False),
    ):
        second = WebFetchTool().execute({"url": "https://docs.example.com/x"}, _ctx(str(tmp_path)))
    assert second.is_error and "allowlist" in second.content.lower()


def test_web_fetch_redirect_target_not_allowed_by_initial_once_grant(monkeypatch, tmp_path, store_file):
    """A once-grant for the INITIAL host does NOT extend to a redirect target: the per-hop
    egress check threads the same session_id but a novel redirect host has no grant of its
    own (pointing was only for the initial URL), so an open-redirect cannot ride the initial
    pointing -- the hop refuses."""
    sid = "t1d1-egress"  # == _ctx(...).session_id
    policy = EgressPolicy(provider_hosts=frozenset(), grant_file=store_file)  # loopback-only seed
    policy.grant_host("start.example.com", session_id=sid, scope="once")
    monkeypatch.setattr(
        "server.engine_rebuild.tools.web_fetch._get_egress_policy", lambda: policy
    )
    monkeypatch.setattr(
        "server.engine_rebuild.utils.ssrf_guard._resolve_host", lambda host: "93.184.216.34"
    )

    def _handler(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        return httpx.Response(302, headers={"Location": "https://evil.example.com/"})

    mock_client = httpx.Client(transport=httpx.MockTransport(_handler), follow_redirects=False)
    with patch(
        "server.engine_rebuild.tools.web_fetch._build_client", return_value=mock_client
    ):
        result = WebFetchTool().execute({"url": "https://start.example.com/"}, _ctx(str(tmp_path)))
    assert result.is_error
    assert "evil.example.com" in result.content       # refused AT the redirect hop
    assert "allowlist" in result.content.lower()


# ---------------------------------------------------------------------------
# T1-e1 T1 (rider 2): atomic-write + in-memory once/session host-grant tier
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_egress_mem():
    """Class-level in-memory host tiers are process-global; reset around each
    test so once/session grants never leak between tests."""
    EgressPolicy._reset_mem_for_tests()
    yield
    EgressPolicy._reset_mem_for_tests()


def test_grant_host_project_write_is_atomic_no_partial(store_file, monkeypatch):
    """Project host-grants persist via tmp + os.replace (rider 2) -- a crash
    mid-write leaves the prior file intact, never a truncated one."""
    p = _policy(store_file)
    p.grant_host("data.example.org")  # establishes a good file
    assert store_file.exists()

    # Force the atomic swap to fail AFTER the tmp file is written: the live file
    # must still be the last-good content, and no .tmp is left masquerading as it.
    orig_replace = os.replace

    def _boom_replace(src, dst):
        raise OSError("simulated crash during replace")

    monkeypatch.setattr("server.engine_rebuild.confinement.egress.os.replace", _boom_replace)
    with pytest.raises(OSError):
        p.grant_host("second.example.org")
    monkeypatch.undo()
    # The original grant survives; the failed one did not corrupt the live file.
    p2 = _policy(store_file)
    assert p2.verdict("https://data.example.org/x") == "allowed"
    assert p2.verdict("https://second.example.org/x") == "novel"


def test_grant_host_shared_json_convention(store_file):
    """Both stores share ONE JSON convention (rider 2): sorted `hosts`, 2-space
    indent, trailing newline -- the same shape grant_store.py writes."""
    p = _policy(store_file)
    p.grant_host("b.example.org")
    p.grant_host("a.example.org")
    text = store_file.read_text(encoding="utf-8")
    assert text.endswith("\n")
    data = json.loads(text)
    assert data["hosts"] == ["a.example.org", "b.example.org"]  # sorted


def test_session_host_grant_lives_for_session_not_persisted(store_file):
    p = _policy(store_file)
    p.grant_host("live.example.org", session_id="S1", scope="session")
    # Consulted only when the session_id is supplied to verdict.
    assert p.verdict("https://live.example.org/x", session_id="S1") == "allowed"
    assert p.verdict("https://live.example.org/x") == "novel"  # no session -> not seen
    assert p.verdict("https://live.example.org/x", session_id="OTHER") == "novel"
    # NOT persisted: a fresh instance (new process proxy) does not see it.
    assert not store_file.exists() or "live.example.org" not in store_file.read_text(encoding="utf-8")


def test_once_host_grant_is_single_shot(store_file):
    p = _policy(store_file)
    p.grant_host("once.example.org", session_id="S1", scope="once")
    assert p.verdict("https://once.example.org/x", session_id="S1") == "allowed"
    # consumed -> the next consult is novel again
    assert p.verdict("https://once.example.org/x", session_id="S1") == "novel"


def test_once_grant_survives_gate_peek_then_consumed_at_tool(store_file):
    # e1s-R3 [B] B1: the load-bearing peek/consume split. The gate PEEKS at permission
    # time (consume=False) so the once-grant is not spent before the real fetch; the tool
    # layer enforces with the default consume=True (single-shot on the actual fetch).
    pol = _policy(store_file)                   # provider_hosts seed + a fresh grant file
    sid = "sess-1"
    pol.grant_host("api.example.com", session_id=sid, scope="once")
    # gate peek must NOT consume:
    assert pol.verdict("https://api.example.com/x", sid, consume=False) == "allowed"
    # still present after the peek:
    assert pol.verdict("https://api.example.com/x", sid, consume=False) == "allowed"
    # tool-layer consuming call allows once, then it's gone:
    assert pol.verdict("https://api.example.com/x", sid) == "allowed"
    assert pol.verdict("https://api.example.com/x", sid) == "novel"


def test_live_hosts_merges_project_and_session_one_surface(store_file):
    p = _policy(store_file)
    p.grant_host("proj.example.org")                                   # project (file)
    p.grant_host("sess.example.org", session_id="S1", scope="session")  # session (memory)
    listing = p.live_hosts(session_id="S1")
    by_host = {e["host"]: e["scope"] for e in listing}
    assert by_host.get("proj.example.org") == "project"
    assert by_host.get("sess.example.org") == "session"
    # seed hosts are NOT grants -- never listed as revocable.
    assert "api.anthropic.com" not in by_host


def test_revoke_host_project_and_session(store_file):
    p = _policy(store_file)
    p.grant_host("proj.example.org")
    p.grant_host("sess.example.org", session_id="S1", scope="session")
    p.revoke_host("proj.example.org")
    p.revoke_host("sess.example.org", session_id="S1", scope="session")
    assert p.verdict("https://proj.example.org/x") == "novel"
    assert p.verdict("https://sess.example.org/x", session_id="S1") == "novel"


def test_host_grant_policy_binds_relay_file(monkeypatch, tmp_path):
    """host_grant_policy() resolves the live relay host-grant file (the one
    surface the route + accept-branch write through)."""
    from server.engine_rebuild.confinement import egress as egress_mod
    monkeypatch.setattr(
        "server.routes.shared_state.state.relay_dir", str(tmp_path), raising=False
    )
    pol = egress_mod.host_grant_policy()
    pol.grant_host("routed.example.org")
    assert (tmp_path / "egress" / "host-grants.json").exists()


# ---------------------------------------------------------------------------
# T1-e1-R1 F1: class-level project-scope lock (lost-update / resurrection fix)
# ---------------------------------------------------------------------------


def test_class_lock_identity_shared_across_instances(store_file):
    """F1: the project-scope lock must be a CLASS attribute, not per-instance --
    every project-grant caller (host_grant_policy()/_get_egress_policy()) mints
    a fresh EgressPolicy per call, so a per-instance lock is uncontended by
    construction and cannot serialize anything."""
    a = _policy(store_file)
    b = _policy(store_file)
    assert a._file_lock is b._file_lock is EgressPolicy._file_lock


def test_project_grant_revoke_serialize_across_instances_no_resurrection(store_file):
    """F1 repro: revoking a host from one FRESH instance while a DIFFERENT
    FRESH instance is mid-grant must never resurrect the revoked host. Holding
    EgressPolicy._file_lock directly from the test thread proves a concurrent
    revoke_host call on an unrelated instance blocks on the SAME lock (not an
    uncontended per-instance one) until released, and that the revoke's full
    read-modify-write lands atomically relative to a subsequent grant."""
    seed = _policy(store_file)
    seed.grant_host("keep.example.org")

    revoker = _policy(store_file)   # fresh instance, mirrors host_grant_policy()
    granter = _policy(store_file)   # fresh instance, mirrors host_grant_policy()

    started = threading.Event()
    finished = threading.Event()

    def _revoke():
        started.set()
        revoker.revoke_host("keep.example.org")
        finished.set()

    EgressPolicy._file_lock.acquire()
    try:
        t = threading.Thread(target=_revoke)
        t.start()
        assert started.wait(timeout=2.0)
        # The background revoke must be BLOCKED on the SAME lock we hold --
        # the file must be unchanged while we hold it.
        assert not finished.wait(timeout=0.3)
        assert "keep.example.org" in json.loads(store_file.read_text(encoding="utf-8"))["hosts"]
    finally:
        EgressPolicy._file_lock.release()

    t.join(timeout=2.0)
    assert finished.is_set()

    # Only now (strictly after the revoke's critical section closed) does the
    # granter run -- a correct fix guarantees this ordering is enforceable;
    # a per-instance lock would have let `granter` race ahead while `revoker`
    # was blocked above, producing a lost-update resurrection of "keep".
    granter.grant_host("other.example.org")

    final = json.loads(store_file.read_text(encoding="utf-8"))["hosts"]
    assert "keep.example.org" not in final   # revoke survived -- never resurrected
    assert "other.example.org" in final


# ---------------------------------------------------------------------------
# T1-e1-R1 F3+F4: bounded + LRU-touch in-memory once/session host maps
# (rider-6-symmetric with grant_store's _MAX_SESSIONS bound)
# ---------------------------------------------------------------------------


def test_session_host_map_bounded_over_cap(store_file):
    """F3: the process-global in-memory session/once host maps must be
    BOUNDED -- previously unbounded, growing one key per session_id forever."""
    p = _policy(store_file)
    for i in range(300):
        p.grant_host(f"h{i}.example.org", session_id=f"sess{i}", scope="session")
    assert len(EgressPolicy._session_hosts) <= 256


def test_old_but_active_session_host_survives_eviction(store_file):
    """F4 (symmetric with grant_store): a session touched mid-stream (via a
    verdict() hit) must survive a flood of 256+ newer sessions -- eviction is
    LRU, not pure insertion-order FIFO."""
    p = _policy(store_file)
    p.grant_host("old.example.org", session_id="old-sess", scope="session")
    for i in range(128):
        p.grant_host(f"h{i}.example.org", session_id=f"s{i}", scope="session")
    assert p.verdict("https://old.example.org/x", session_id="old-sess") == "allowed"  # touch
    for i in range(128, 260):
        p.grant_host(f"h{i}.example.org", session_id=f"s{i}", scope="session")
    assert p.verdict("https://old.example.org/x", session_id="old-sess") == "allowed"
    assert len(EgressPolicy._session_hosts) <= 256


def test_accessor_failure_with_relay_dir_set_warns_once(monkeypatch, caplog):
    """d1-CQ #1 tripwire: relay_dir SET + AgentManager accessor raising must
    leave a forensic trail (a booted server's gate going dark is the case the
    silent branch hid), and the warn-once latch must not spam per hop."""
    import logging

    from server.engine_rebuild.tools import web_fetch as wf

    monkeypatch.setattr(wf, "_accessor_failure_warned", False)
    monkeypatch.setattr(
        "server.routes.shared_state.state.relay_dir", "/tmp/relay", raising=False
    )

    def _boom():
        raise RuntimeError("accessor exploded")

    monkeypatch.setattr("server.agent_manager.get_agent_manager", _boom)

    with caplog.at_level(logging.WARNING):
        assert wf._get_egress_policy() is None
        assert wf._get_egress_policy() is None  # second call: latch holds

    warnings = [r for r in caplog.records
                if r.levelno == logging.WARNING and "egress" in r.getMessage()]
    assert len(warnings) == 1
    assert "ABSENT" in warnings[0].getMessage()


# ---------------------------------------------------------------------------
# T1-e1s T3: user-pointed egress host (extraction + taint scoping + SSRF-untouched)
# ---------------------------------------------------------------------------

from server.engine_rebuild.confinement.egress import pointed_hosts


def test_pointed_hosts_extracts_user_url_hosts():
    hosts = pointed_hosts("please fetch https://Docs.Example.com/page then http://api.test/x.")
    assert hosts == frozenset({"docs.example.com", "api.test"})


def test_pointed_hosts_empty_when_no_url():
    assert pointed_hosts("just some prose, no links here") == frozenset()
    assert pointed_hosts("") == frozenset()


def test_pointed_hosts_strips_trailing_sentence_punctuation():
    # e1s-R3 [C]: a bare-host URL at a sentence end must yield the CLEAN host, not one
    # with trailing punctuation that never matches the canonical fetch host.
    assert "docs.example.com" in pointed_hosts("please read https://docs.example.com.")
    assert "docs.example.com" in pointed_hosts("see https://docs.example.com!")
    # backtick (markdown code span) -- the case ultra named; the regex char class
    # excludes "'<>)]} + whitespace but NOT the backtick, so it rides into the token:
    assert "api.example.com" in pointed_hosts("call `https://api.example.com`")
    # path-bearing URL host stays clean and unaffected (comma is inside the path):
    assert "x.io" in pointed_hosts("fetch https://x.io/a, then stop")


def test_engine_pointed_hosts_are_user_turn_scoped(tmp_path):
    # TAINT PROOF (Helper rider): pointed_hosts is sourced STRICTLY from
    # SessionPermConfig.user_turn_text (= data['message'], the genuine current human
    # turn). A host the user named is pointed; a host that would only appear in chat
    # history / a tool result / a Team-Protocol peer message -- none of which feed
    # user_turn_text -- is NOT pointed and would still card at the gate.
    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig

    eng = PermissionEngine(SessionPermConfig(
        working_dir=str(tmp_path), user_turn_text="grab https://good.example/x for me"))
    assert "good.example" in eng.pointed_hosts
    assert "evil.example" not in eng.pointed_hosts  # never named in the user's own turn


def test_web_fetch_refusal_string_no_false_localhost_claim_and_names_unlocks(monkeypatch, store_file):
    # T4 (rider 5, BCG): the old refusal string falsely claimed "localhost ... allowed
    # automatically" -- FALSE, since the SSRF guard blocks loopback unconditionally
    # ahead of the allowlist. The corrected string must (1) drop that false claim and
    # (2) name the user-side unlock paths (approve the card / name the URL in your message).
    from server.engine_rebuild.tools import web_fetch as wf

    policy = EgressPolicy(provider_hosts=frozenset(), grant_file=store_file)  # loopback-only seed
    monkeypatch.setattr(wf, "_get_egress_policy", lambda: policy)
    refusal = wf._egress_refusal("https://evil.example.com/x")
    assert refusal is not None and refusal.is_error
    text = refusal.content
    low = text.lower()
    assert "evil.example.com" in text          # names the offending host
    assert "allowlist" in low                    # existing contract (do-time tests rely on it)
    assert "allowed automatically" not in low    # the stale FALSE capability claim is GONE
    # webreach D4: in a manual mode (no session -> the default 'code') the one true
    # unlock is the user's approval; pointing at the URL no longer unlocks anything
    # (D2), so the old "name the URL in their own message" promise is GONE.
    assert "approve" in low
    assert "own message" not in low


def test_pointed_loopback_url_still_ssrf_blocked_by_web_fetch(tmp_path):
    # T1-e1s T3 SSRF-UNTOUCHED FLOOR: pointing is a GATE (permission-layer) concept.
    # web_fetch's OWN SSRF guard blocks loopback/private targets at execute time,
    # independent of any permission decision -- so a user-pointed loopback URL is
    # refused regardless. "Pointing IS the grant" NEVER relaxes the SSRF core.
    result = WebFetchTool().execute({"url": "http://127.0.0.1:9/x"}, _ctx(str(tmp_path)))
    assert result.is_error
    assert "127.0.0.1" in result.content or "loopback" in result.content.lower() \
        or "private" in result.content.lower() or "ssrf" in result.content.lower()


# ---------------------------------------------------------------------------
# webreach (2026-11-14): host folding, schemeless pointed links (D3), call grants (D2)
# ---------------------------------------------------------------------------

from server.engine_rebuild.confinement import egress as _egress_mod  # noqa: E402


@pytest.mark.parametrize("url", [
    "https://docs.example.com/x",
    "https://DOCS.Example.COM/x",                 # case
    "https://docs.example.com./x",                # trailing dot
    "https://www.docs.example.com/x",             # www. vs bare
    "https://docs.example.com:8443/x",            # port
    "https://user:pw@docs.example.com/x",         # userinfo
])
def test_host_spellings_fold_to_one(store_file, url):
    """Checklist item 2: every spelling of one host is ONE key, at the verdict, at
    the grant and in the pointed set -- `egress._host_of`, the one helper."""
    assert _egress_mod._host_of(url) == "docs.example.com"
    p = _policy(store_file)
    p.grant_host("WWW.Docs.Example.com.")
    assert p.verdict(url) == "allowed"
    assert "docs.example.com" in pointed_hosts(f"see {url} please")


def test_idn_host_folds_to_punycode(store_file):
    assert _egress_mod._host_of("https://b\u00fccher.example/x") == "xn--bcher-kva.example"
    p = _policy(store_file)
    p.grant_host("xn--bcher-kva.example")
    assert p.verdict("https://B\u00dcCHER.example/x") == "allowed"


def test_fold_host_rejects_what_it_cannot_spell():
    assert _egress_mod.fold_host("") is None
    assert _egress_mod.fold_host(None) is None
    assert _egress_mod.fold_host("\udcff.example") is None       # unencodable
    assert _egress_mod.fold_host("www.com") == "www.com"          # never folds to a TLD


def test_schemeless_pointed_links():
    """D3: a link without https:// is a link."""
    hosts = pointed_hosts("look at example.com/page and www.other.org, or docs.python.org/3/")
    assert hosts == frozenset({"example.com", "other.org", "docs.python.org"})


@pytest.mark.parametrize("word", [
    "file.py", "notes.md", "run.sh", "main.rs", "script.pl", "lib.so", "a.zip",
    "v1.2", "e.g.", "i.e.", "127.0.0.1", "10.0.0.5:8080", "bob@example.com",
    "config.json", "README.txt", "..", ".", "a..b.com",
])
def test_schemeless_words_that_are_not_sites(word):
    assert pointed_hosts(f"please check {word} now") == frozenset(), word


def test_unknown_tld_not_pointed():
    """Item 3: an ending not in the short list is NOT pointed (fails closed: the
    card or the mode decides). With a scheme, any host is pointed."""
    assert pointed_hosts("see thing.notarealtld/x") == frozenset()
    assert pointed_hosts("see https://thing.notarealtld/x") == frozenset({"thing.notarealtld"})


def test_site_tlds_exclude_file_extensions():
    """The parity test for the typed TLD list (item 3): letters only, lower case,
    and no common file ending -- each would make a file name a site."""
    file_endings = {"py", "md", "sh", "rs", "pl", "so", "zip", "mov", "pt", "js", "ts",
                    "cc", "json", "txt", "yaml", "yml", "toml", "cfg", "ini", "log",
                    "csv", "html", "css", "c", "h", "go", "rb", "java", "lock", "bak",
                    "in", "ai"}  # requirements.in, MANIFEST.in, logo.ai (spec N1)
    tlds = _egress_mod.SITE_TLDS
    assert tlds and all(t.isascii() and t.isalpha() and t == t.lower() for t in tlds)
    assert not (tlds & file_endings), sorted(tlds & file_endings)


def test_pointed_broken_url_skipped():
    """Item 4: a URL that does not parse is skipped, the rest are read."""
    hosts = pointed_hosts("bad https://[::1 then good https://good.example.com/x and \udcff.com")
    assert hosts == frozenset({"good.example.com"})


def test_pointed_huge_message_capped():
    """Item 4: a 1 MB message is read once and capped at 200 sites; a site past
    the cap is NOT pointed (never "allowed")."""
    sites = [f"https://s{i}.example.com/x" for i in range(400)]
    text = " ".join(sites) + " " + ("filler " * 150_000)
    assert len(text) > 1_000_000
    hosts = pointed_hosts(text)
    assert len(hosts) == _egress_mod._MAX_POINTED_HOSTS
    assert "s399.example.com" not in hosts


def test_pointed_markdown_and_quoted_links():
    text = ('[the docs](https://md.example.com/a) "https://dq.example.com/b" '
            "'sq.example.com' <https://angle.example.com> `code.example.com/x` "
            "(paren.example.com), {curly.example.com}.")
    assert pointed_hosts(text) == frozenset({
        "md.example.com", "dq.example.com", "sq.example.com", "angle.example.com",
        "code.example.com", "paren.example.com", "curly.example.com",
    })


def test_call_grant_keyed_by_call_not_host(store_file):
    """D2: two calls to one site each hold their own grant; closing one leaves the
    other's. Outside any call, nothing is granted."""
    p = _policy(store_file)
    url = "https://docs.example.com/x"
    with _egress_mod.call_scope("S", "call-1"):
        EgressPolicy.grant_call("S", "call-1", host="docs.example.com")
        with _egress_mod.call_scope("S", "call-2"):
            EgressPolicy.grant_call("S", "call-2", host="docs.example.com")
        # call-2 ended; call-1's grant is untouched (the inner scope's reset restored it)
        assert p.verdict(url, "S") == "allowed"
    assert p.verdict(url, "S") == "novel"
    assert EgressPolicy.live_call_grants() == 0


def test_call_grant_belongs_to_its_session(store_file):
    p = _policy(store_file)
    with _egress_mod.call_scope("S", "call-1"):
        EgressPolicy.grant_call("S", "call-1", any_novel_host=True)
        assert p.verdict("https://any.example.org/", "S") == "allowed"
        assert p.verdict("https://any.example.org/", "OTHER") == "novel"


def test_call_grant_never_lifts_a_posture_refusal(store_file, tmp_path, monkeypatch):
    """A mode grant (bypass) never turns "refused" into "allowed": off, and an
    unpointed site under pointed_only, stay refused."""
    from server.engine_rebuild.confinement.security_settings import SECURITY_SETTINGS_FILENAME
    relay = tmp_path / "relay"
    relay.mkdir()
    monkeypatch.setattr("server.routes.shared_state.state.relay_dir", str(relay), raising=False)
    p = _policy(store_file)
    for posture, pointed, want in (("off", {"a.example.com"}, "refused"),
                                   ("pointed_only", set(), "refused"),
                                   ("pointed_only", {"a.example.com"}, "allowed")):
        (relay / SECURITY_SETTINGS_FILENAME).write_text(
            json.dumps({"egress_posture": posture}), encoding="utf-8")
        with _egress_mod.call_scope("S", "c", frozenset(pointed)):
            EgressPolicy.grant_call("S", "c", any_novel_host=True)
            assert p.verdict("https://a.example.com/x", "S") == want, (posture, pointed)


def test_grant_call_needs_a_key():
    with pytest.raises(ValueError):
        EgressPolicy.grant_call("S", "", host="x.example.com")


def test_in_and_ai_file_names_are_not_pointed():
    """Spec nit N1 (lander fold): `requirements.in` and `logo.ai` are file names,
    never pointed sites; a `https://` link on either ending still is."""
    assert _egress_mod.pointed_hosts("see requirements.in and logo.ai") == set()
    assert "x.ai" in _egress_mod.pointed_hosts("read https://x.ai/news")
