"""webreach (job 1) -- the AI reaches the web the way Claude Code does, in every mode.

Plan: docs/PLANS/ide-product/2026-11-14-webreach-the-ai-reaches-the-web-like-claude-code.md

Every case here runs through the REAL dispatcher (`dispatch_tool_use`) and the REAL
WebFetchTool with a mocked transport -- no network call, no model call. The A3
reviewer is replaced by a pass-through (or, where a case needs it, a reviewer that
cards); the audit stream is off.

The matrix: ONLY auto and bypass run a fetch of a new site with no question (D1);
the manual modes (manual = "code", accept-edits = "semi_auto") card it even when the
user pasted the link (D2). In every mode the narrowing inputs win: the "off" and
"only sites I point to" postures, and the SSRF guard (bypass never opens the local
network). A grant belongs to its call, never to its site (D2).
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import threading
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from server.engine_rebuild import agent_runner, mode_state, tool_dispatcher
from server.engine_rebuild.confinement import a3_overseer
from server.engine_rebuild.confinement import egress as egress_mod
from server.engine_rebuild.confinement.a3_verdict_application import A3ReviewResult
from server.engine_rebuild.confinement.egress import EgressPolicy
from server.engine_rebuild.confinement.security_settings import (
    EGRESS_OFF,
    EGRESS_POINTED_ONLY,
    SECURITY_SETTINGS_FILENAME,
)
from server.engine_rebuild.mode_policy import _TOOL_TIER, WEB_REACH_TIERS
from server.engine_rebuild.permission_engine import (
    PermissionDecision,
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.stream_events import ToolUseBlock
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
from server.engine_rebuild.tools import web_fetch
from server.engine_rebuild.tools.web_fetch import WebFetchTool

_PUBLIC_IP = "93.184.216.34"
_SITE = "docs.example.com"
_URL = f"https://{_SITE}/page"
_MANUAL_MODES = ("code", "semi_auto")      # manual, accept-edits
_QUIET_MODES = ("auto", "bypass")


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean_state():
    EgressPolicy._reset_mem_for_tests()
    yield
    EgressPolicy._reset_mem_for_tests()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """A booted-looking world: a relay dir (posture file + grants file), a live
    egress policy with a loopback-only seed, public DNS, a pass-through reviewer, a
    mocked transport that records every request it serves."""
    relay = tmp_path / "relay"
    (relay / "egress").mkdir(parents=True)
    monkeypatch.setattr("server.routes.shared_state.state.relay_dir", str(relay),
                        raising=False)
    monkeypatch.setattr(tool_dispatcher, "_get_audit_log", lambda: None)
    policy = EgressPolicy(provider_hosts=frozenset(),
                          grant_file=relay / "egress" / "host-grants.json")
    monkeypatch.setattr(web_fetch, "_get_egress_policy", lambda: policy)

    def _resolve(host: str) -> str:
        try:
            return str(ipaddress.ip_address(host.strip("[]")))
        except ValueError:
            pass
        if host in ("localhost", "0x7f.1"):
            return "127.0.0.1"
        return _PUBLIC_IP

    monkeypatch.setattr("server.engine_rebuild.utils.ssrf_guard._resolve_host", _resolve)

    async def _passthrough(effect_set, pre_decision, final_decision, **kw):
        return A3ReviewResult(final_decision, None, None, consulted=False)

    monkeypatch.setattr(a3_overseer, "review", _passthrough)

    served: list[str] = []
    routes: dict[str, httpx.Response] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        served.append(request.headers["Host"] + request.url.raw_path.decode())
        key = request.headers["Host"] + request.url.raw_path.decode()
        if key in routes:
            return routes[key]
        return httpx.Response(200, headers={"content-type": "text/plain"}, text="page text")

    def _client():
        return httpx.Client(transport=httpx.MockTransport(_handler), follow_redirects=False)

    monkeypatch.setattr(web_fetch, "_build_client", _client)
    sessions: list[str] = []

    class Env:
        pass

    e = Env()
    e.relay, e.policy, e.served, e.routes, e.ws = relay, policy, served, routes, tmp_path
    e.sessions = sessions
    yield e
    for sid in sessions:
        mode_state.clear(sid)


def _posture(env, posture: str) -> None:
    (env.relay / SECURITY_SETTINGS_FILENAME).write_text(
        json.dumps({"egress_posture": posture}), encoding="utf-8")


def _session(env, mode: str | None, name: str = "wr") -> str:
    sid = f"{name}-{mode}-{len(env.sessions)}"
    env.sessions.append(sid)
    if mode is not None:
        mode_state.set_mode(sid, mode)
    return sid


def _engine(env, text: str = "") -> PermissionEngine:
    return PermissionEngine(SessionPermConfig(working_dir=str(env.ws), user_turn_text=text))


def _ctx(env, sid: str, model: str | None = None) -> ToolContext:
    return ToolContext(session_id=sid, agent_id="pytest", working_dir=str(env.ws), model=model)


def _call(url: str = _URL, call_id: str = "tu-1", name: str = "web_fetch") -> ToolUseBlock:
    return ToolUseBlock(tool_use_id=call_id, name=name, input={"url": url})


async def _dispatch(env, sid, call, perm, approved=None, registry=None, model=None):
    tool = WebFetchTool()
    reg = registry or {tool.name: tool}
    return await dispatch_tool_use(call, _ctx(env, sid, model), reg, perm, approved_ids=approved)


def _run(env, sid, call=None, perm=None, **kw):
    return asyncio.run(_dispatch(env, sid, call or _call(), perm or _engine(env), **kw))


def _ran(block, log) -> bool:
    return (not block.is_error) and "page text" in block.content


def _carded(block, log) -> bool:
    return log.error_reason == "permission_ask_user" and log.decision_card_kind == "egress"


# ---------------------------------------------------------------------------
# D1 -- auto and bypass run a new site with no question; the manual modes card
# ---------------------------------------------------------------------------


def test_bypass_new_host_runs(env):
    """P1 / the LA's report: bypass refused every new site ("not on this project's
    egress allowlist"). Now it runs, and the grant it ran on is gone after."""
    sid = _session(env, "bypass")
    block, log = _run(env, sid)
    assert _ran(block, log), block.content
    assert env.served == [f"{_SITE}/page"]
    assert EgressPolicy.live_call_grants() == 0


def test_auto_web_allowed_runs(env):
    sid = _session(env, "auto")
    block, log = _run(env, sid)
    assert _ran(block, log), block.content


def test_auto_reviewer_cards_web_then_no_grant(env, monkeypatch):
    """"Auto with web set to ask -> card". Nothing in the product makes auto ask
    for a web fetch except the reviewer (A3) demoting the promotion to a card;
    then the seam must NOT grant, and the card shows."""
    async def _cards(effect_set, pre_decision, final_decision, **kw):
        return A3ReviewResult(pre_decision, "card", "held", consulted=True)

    monkeypatch.setattr(a3_overseer, "review", _cards)
    minted: list = []
    real = EgressPolicy.grant_call.__func__
    monkeypatch.setattr(EgressPolicy, "grant_call",
                        classmethod(lambda cls, *a, **k: (minted.append(a), real(cls, *a, **k))))
    sid = _session(env, "auto")
    block, log = _run(env, sid)
    assert _carded(block, log)
    assert minted == [] and env.served == []


@pytest.mark.parametrize("mode", _MANUAL_MODES)
def test_manual_modes_card_a_new_site(env, mode):
    sid = _session(env, mode)
    block, log = _run(env, sid)
    assert _carded(block, log)
    assert log.decision_resolved_path == _SITE
    assert env.served == []


@pytest.mark.parametrize("mode", _MANUAL_MODES)
def test_seam_mints_no_grant_in_manual_modes(env, mode, monkeypatch):
    """MUTANT: the seam grants in a manual mode with no Accept."""
    minted: list = []
    real = EgressPolicy.grant_call.__func__
    monkeypatch.setattr(EgressPolicy, "grant_call",
                        classmethod(lambda cls, *a, **k: (minted.append(a), real(cls, *a, **k))))
    sid = _session(env, mode)
    _run(env, sid)
    assert minted == []
    sid2 = _session(env, "bypass")
    _run(env, sid2)
    assert len(minted) == 1          # the same spy sees the bypass grant: it is live


def test_plan_mode_fetch_cards(env):
    """webfinish H4 (was test_plan_mode_does_not_offer_web_fetch): web_fetch has its
    own tier (NET_FETCH), which plan mode offers -- a new site cards like the manual
    modes, and nothing is fetched before the answer."""
    sid = _session(env, "plan")
    block, log = _run(env, sid)
    assert _carded(block, log), block.content
    assert env.served == []


def test_seam_no_mode_cards(env):
    sid = _session(env, None)               # no mode ever set: the safe default
    block, log = _run(env, sid)
    assert _carded(block, log)


def test_seam_unknown_mode_cards(env):
    sid = _session(env, None)
    with mode_state._registry_lock:
        mode_state._sessions[sid] = "warp-speed"    # a value no setter would store
    block, log = _run(env, sid)
    assert _carded(block, log)


def test_mode_change_mid_reply_each_call_reads_its_own(env):
    sid = _session(env, "bypass")
    perm = _engine(env)
    first = _run(env, sid, _call(call_id="tu-a"), perm)
    mode_state.set_mode(sid, "code")
    second = _run(env, sid, _call(call_id="tu-b"), perm)
    assert _ran(*first) and _carded(*second)


def test_bypass_grant_dies_with_its_call(env):
    """A bypass grant that minted, then the fetch raised: the grant is gone, and
    switching back to manual cards the next fetch of the same site."""
    sid = _session(env, "bypass")

    def _boom():
        raise RuntimeError("transport died")

    with patch.object(web_fetch, "_build_client", _boom):
        block, _ = _run(env, sid)
    assert block.is_error
    assert EgressPolicy.live_call_grants() == 0
    mode_state.set_mode(sid, "code")
    assert _carded(*_run(env, sid, _call(call_id="tu-2")))


# ---------------------------------------------------------------------------
# manual modes: Accept, "yes for this site", a pasted link
# ---------------------------------------------------------------------------


def _accept(env, sid, call, perm, scope=None):
    """What agent_runner's accept branch does: mint the grant for the card, then
    re-dispatch the approved id (the gate is skipped), then drop the call grant."""
    agent_runner._apply_grant_on_accept(
        card_kind="egress", target=_SITE, session_id=sid, scope=scope or "once",
        tool_name="web_fetch", tool_use_id=call.tool_use_id,
    )
    try:
        return _run(env, sid, call, perm, approved={call.tool_use_id})
    finally:
        agent_runner.drop_call_quietly(sid, call.tool_use_id)


@pytest.mark.parametrize("mode", _MANUAL_MODES)
def test_manual_accept_runs(env, mode):
    sid = _session(env, mode)
    perm = _engine(env)
    assert _carded(*_run(env, sid, _call(), perm))
    assert _ran(*_accept(env, sid, _call(), perm))
    assert EgressPolicy.live_call_grants() == 0
    # "yes once" was this call's only: the next call cards again.
    assert _carded(*_run(env, sid, _call(call_id="tu-next"), perm))


def test_manual_deny_refused_with_true_text(env):
    sid = _session(env, "code")
    assert _carded(*_run(env, sid))
    text = agent_runner._compose_deny("deny")
    assert "declined" in text and "card" not in text.lower() and env.served == []


@pytest.mark.parametrize("mode", _MANUAL_MODES)
def test_manual_modes_card_even_for_a_pasted_link(env, mode):
    """D2 (the LA 13:58): a link the user pasted still shows the card in the manual
    modes. MUTANT: a pasted link skips the card in a manual mode."""
    sid = _session(env, mode)
    perm = _engine(env, f"please read {_URL} and docs.example.com/other")
    assert _site_pointed(perm)
    block, log = _run(env, sid, _call(), perm)
    assert _carded(block, log) and env.served == []
    assert EgressPolicy._once_hosts == {}       # and no grant was left behind


def _site_pointed(perm) -> bool:
    return _SITE in perm.pointed_hosts


@pytest.mark.parametrize("scope", ["project", "session"])
def test_yes_for_this_site_then_next_fetch_quiet(env, scope):
    sid = _session(env, "code")
    perm = _engine(env)
    assert _carded(*_run(env, sid, _call(), perm))
    assert _ran(*_accept(env, sid, _call(), perm, scope=scope))
    block, log = _run(env, sid, _call("https://www.docs.example.com/next", "tu-2"), perm)
    assert _ran(block, log), block.content


def test_accept_works_for_every_call_in_a_parallel_batch(env):
    """D2: two same-site calls in one batch, both carded, both Accepted ("yes once"),
    run interleaved so the first call ENDS before the second reaches its own check.
    A host-keyed grant would be dropped by the first; a call-keyed one is not."""
    sid = _session(env, "code")
    perm = _engine(env)
    calls = [_call(call_id="tu-p1"), _call(call_id="tu-p2")]
    for c in calls:
        assert _carded(*_run(env, sid, c, perm))
        agent_runner._apply_grant_on_accept(
            card_kind="egress", target=_SITE, session_id=sid, scope="once",
            tool_name="web_fetch", tool_use_id=c.tool_use_id,
        )
    results = _interleaved(env, sid, calls, perm, approved={c.tool_use_id for c in calls})
    assert all(_ran(*r) for r in results), [r[0].content for r in results]


# ---------------------------------------------------------------------------
# parallel calls and the whole reply (D2)
# ---------------------------------------------------------------------------


def _interleaved(env, sid, calls, perm, approved=None):
    """Run calls at once, but hold the SECOND call's DNS step (which runs before its
    egress check) until the FIRST call has fully ended -- the order in which a
    host-keyed grant is stolen."""
    first_done = threading.Event()
    lock = threading.Lock()
    seen = {"n": 0}
    import server.engine_rebuild.utils.ssrf_guard as guard
    real = guard._resolve_host

    def _slow(host):
        with lock:
            seen["n"] += 1
            n = seen["n"]
        if n == 2:
            assert first_done.wait(10), "first call never finished"
        return real(host)

    async def _one(c):
        r = await _dispatch(env, sid, c, perm, approved=approved)
        first_done.set()
        return r

    async def _all():
        return await asyncio.gather(*(_one(c) for c in calls))

    with patch.object(guard, "_resolve_host", _slow):
        return asyncio.run(_all())


@pytest.mark.parametrize("posture", [None, EGRESS_POINTED_ONLY])
def test_two_same_host_parallel_fetches_both_run(env, posture):
    """P2: two fetches of one pasted site in one parallel batch, in bypass. Before,
    the first spent the site's once-grant and the second was refused."""
    if posture:
        _posture(env, posture)
    sid = _session(env, "bypass")
    perm = _engine(env, f"compare {_URL} with https://{_SITE}/other")
    calls = [_call(call_id="tu-a"), _call(f"https://{_SITE}/other", "tu-b")]
    results = _interleaved(env, sid, calls, perm)
    assert all(_ran(*r) for r in results), [r[0].content for r in results]
    assert EgressPolicy.live_call_grants() == 0


def test_pointed_site_lasts_the_whole_reply(env):
    """Five fetches of one pasted site in one reply, under "only sites I point to",
    in bypass: all run. MUTANT: the pasted link stops counting after one fetch."""
    _posture(env, EGRESS_POINTED_ONLY)
    sid = _session(env, "bypass")
    perm = _engine(env, f"use {_SITE} for this")      # schemeless, D3
    for i in range(5):
        block, log = _run(env, sid, _call(f"https://{_SITE}/p{i}", f"tu-{i}"), perm)
        assert _ran(block, log), (i, block.content)


def test_grant_without_call_id_is_still_per_call(env):
    """No call id: a fresh unique key, never the host."""
    sid = _session(env, "bypass")
    assert _ran(*_run(env, sid, _call(call_id="")))
    with egress_mod.call_scope(sid, "") as a, egress_mod.call_scope(sid, None) as b:
        assert a.key != b.key and _SITE not in (a.key, b.key)
    assert EgressPolicy.live_call_grants() == 0


def test_grant_huge_call_id(env):
    sid = _session(env, "bypass")
    assert _ran(*_run(env, sid, _call(call_id="x" * 10_240)))


def test_old_call_id_holds_no_grant(env):
    """A call id replayed from an earlier turn holds nothing: its grant died with
    the earlier call."""
    sid = _session(env, "bypass")
    perm = _engine(env)
    assert _ran(*_run(env, sid, _call(call_id="tu-old"), perm))
    mode_state.set_mode(sid, "code")
    assert _carded(*_run(env, sid, _call(call_id="tu-old"), perm))
    assert env.policy.verdict(_URL, sid, call_key="tu-old") == "novel"


def test_turn_end_drops_unspent_grants(env, monkeypatch):
    """The dispatcher stops part-way (an error escapes the call after the grant was
    minted): the scope still drops it. And a grant nobody closed is bounded."""
    sid = _session(env, "bypass")

    @egress_mod.in_call_scope
    async def _mint_then_die(tool_use, ctx, registry, permission_engine, **k):
        scope = egress_mod.current_call()
        EgressPolicy.grant_call(ctx.session_id, scope.key, host=_SITE, any_novel_host=True)
        assert EgressPolicy.live_call_grants() == 1
        raise RuntimeError("stopped mid-batch")

    with pytest.raises(RuntimeError):
        asyncio.run(_mint_then_die(_call(), _ctx(env, sid), {}, _engine(env)))
    assert EgressPolicy.live_call_grants() == 0

    @egress_mod.in_call_scope
    async def _cancelled(tool_use, ctx, registry, permission_engine, **k):
        EgressPolicy.grant_call(ctx.session_id, egress_mod.current_call().key, host=_SITE)
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(_cancelled(_call(), _ctx(env, sid), {}, _engine(env)))
    assert EgressPolicy.live_call_grants() == 0
    for i in range(egress_mod._MAX_CALL_GRANTS + 50):
        EgressPolicy.grant_call(sid, f"leak-{i}", host=_SITE)
    assert EgressPolicy.live_call_grants() == egress_mod._MAX_CALL_GRANTS


# ---------------------------------------------------------------------------
# the narrowing inputs win in EVERY mode
# ---------------------------------------------------------------------------

_ALL_MODES = _MANUAL_MODES + _QUIET_MODES


@pytest.mark.parametrize("mode", _ALL_MODES)
def test_posture_off_refuses_in_every_mode(env, mode):
    """MUTANT: the posture "off" check is skipped in bypass."""
    _posture(env, EGRESS_OFF)
    sid = _session(env, mode)
    block, log = _run(env, sid, _call(), _engine(env, f"read {_URL}"))
    assert block.is_error and log.error_reason == "permission_block", block.content
    assert env.served == []


class _PostureBlindPolicy:
    """A policy whose verdict does not know the posture -- so only the gate's own
    posture check stands between bypass and the fetch."""

    def verdict(self, url, session_id=None, consume=True, **kw):
        return "novel"


def test_posture_off_blocks_at_the_gate_before_the_verdict(env, monkeypatch):
    """The two posture layers are independent: with a verdict that ignores the
    posture, the gate's own "off" check still refuses in bypass, before any
    promotion. MUTANT: the gate's posture-off check is skipped."""
    _posture(env, EGRESS_OFF)
    monkeypatch.setattr(web_fetch, "_get_egress_policy", lambda: _PostureBlindPolicy())
    sid = _session(env, "bypass")
    block, log = _run(env, sid)
    assert log.error_reason == "permission_block", block.content
    assert "switched off" in block.content and env.served == []


@pytest.mark.parametrize("posture", [EGRESS_OFF, EGRESS_POINTED_ONLY])
def test_posture_refused_at_the_tool_layer_even_with_a_mode_grant(env, posture):
    """The other layer: inside a bypass call that holds a mode grant, the tool's
    own check still refuses under the posture (no fetch)."""
    _posture(env, posture)
    sid = _session(env, "bypass")
    with egress_mod.call_scope(sid, "tu-x"):
        EgressPolicy.grant_call(sid, "tu-x", host=_SITE, any_novel_host=True)
        result = WebFetchTool().execute({"url": _URL}, _ctx(env, sid))
    assert result.is_error and env.served == []


@pytest.mark.parametrize("mode", _ALL_MODES)
def test_pointed_only_refuses_an_unpointed_site_in_every_mode(env, mode):
    _posture(env, EGRESS_POINTED_ONLY)
    sid = _session(env, mode)
    block, log = _run(env, sid, _call(), _engine(env, "read https://other.example.org/x"))
    assert block.is_error and log.error_reason == "permission_block", block.content
    assert env.served == []


@pytest.mark.parametrize("mode", _QUIET_MODES)
def test_pointed_only_runs_a_pointed_site_in_auto_and_bypass(env, mode):
    _posture(env, EGRESS_POINTED_ONLY)
    sid = _session(env, mode)
    assert _ran(*_run(env, sid, _call(), _engine(env, f"read {_URL}")))


@pytest.mark.parametrize("mode", _MANUAL_MODES)
def test_pointed_only_cards_a_pointed_site_in_the_manual_modes(env, mode):
    _posture(env, EGRESS_POINTED_ONLY)
    sid = _session(env, mode)
    assert _carded(*_run(env, sid, _call(), _engine(env, f"read {_URL}")))


@pytest.mark.parametrize("url", [
    "http://localhost/x", "http://127.0.0.1/x", "http://[::1]/x", "http://0x7f.1/x",
    "http://10.0.0.5/x", "http://169.254.169.254/latest/meta-data", "//localhost/x",
    "\\\\127.0.0.1\\share",
])
@pytest.mark.parametrize("mode", _ALL_MODES)
def test_bypass_never_opens_the_local_network(env, url, mode):
    """Loopback, private, link-local and network-path spellings stay refused by the
    SSRF guard (or the scheme check) in EVERY mode, a pasted link included.
    MUTANT: the SSRF guard is skipped in bypass."""
    sid = _session(env, mode)
    block, log = _run(env, sid, _call(url), _engine(env, f"see {url}"))
    assert block.is_error and env.served == [], block.content
    assert "page text" not in block.content


@pytest.mark.parametrize("mode", _QUIET_MODES)
def test_unreadable_posture_reads_the_defaults(env, mode):
    """A broken settings file reads as the declared defaults (security_settings,
    unchanged by this job): the normal posture, so the mode decides."""
    (env.relay / SECURITY_SETTINGS_FILENAME).write_text("{not json", encoding="utf-8")
    sid = _session(env, mode)
    assert _ran(*_run(env, sid))


def test_posture_change_mid_reply(env):
    sid = _session(env, "bypass")
    perm = _engine(env)
    _posture(env, EGRESS_POINTED_ONLY)
    first = _run(env, sid, _call(call_id="tu-a"), perm)
    _posture(env, "normal")
    second = _run(env, sid, _call(call_id="tu-b"), perm)
    assert first[0].is_error and first[1].error_reason == "permission_block"
    assert _ran(*second)


# ---------------------------------------------------------------------------
# redirects (recursive-ancestor): each hop judged under the same rule
# ---------------------------------------------------------------------------


def test_redirect_to_another_site_in_bypass_runs(env):
    env.routes[f"{_SITE}/page"] = httpx.Response(302, headers={"Location": "https://cdn.example.net/p"})
    sid = _session(env, "bypass")
    block, log = _run(env, sid)
    assert _ran(block, log), block.content
    assert env.served == [f"{_SITE}/page", "cdn.example.net/p"]


def test_redirect_hops_judged_each_time(env):
    """Under "only sites I point to", a redirect from the pointed site to an
    unpointed one is refused at the hop, in bypass too."""
    _posture(env, EGRESS_POINTED_ONLY)
    env.routes[f"{_SITE}/page"] = httpx.Response(302, headers={"Location": "https://cdn.example.net/p"})
    sid = _session(env, "bypass")
    block, log = _run(env, sid, _call(), _engine(env, f"read {_URL}"))
    assert block.is_error and "cdn.example.net" in block.content
    assert env.served == [f"{_SITE}/page"]


def test_redirect_to_a_new_site_in_a_manual_mode_is_refused_truthfully(env):
    """Accepted in manual mode for one site; a redirect to another site cannot
    show a card mid-fetch, so the text says to fetch that site directly."""
    env.routes[f"{_SITE}/page"] = httpx.Response(302, headers={"Location": "https://cdn.example.net/p"})
    sid = _session(env, "code")
    perm = _engine(env)
    _run(env, sid, _call(), perm)
    block, _ = _accept(env, sid, _call(), perm)
    assert block.is_error and "cdn.example.net" in block.content
    assert "fetch it directly" in block.content


# ---------------------------------------------------------------------------
# D4 -- the refusal tells the truth in every mode
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", _ALL_MODES + ("heartbeat", "plan", "chat"))
def test_refusal_text_true_in_every_mode(env, mode):
    """MUTANT: the refusal names a card in bypass."""
    sid = _session(env, mode)
    text = web_fetch._novel_refusal_text(_SITE, sid).lower()
    asks = mode not in _QUIET_MODES
    assert ("asks the user first" in text) is asks
    assert ("no approval prompt will appear" in text) is (not asks)
    assert "allowlist" in text and "allowed automatically" not in text
    for posture in (EGRESS_OFF, EGRESS_POINTED_ONLY):
        _posture(env, posture)
        p = web_fetch._posture_refusal_text(_SITE).lower()
        assert "no approval prompt will appear for it in any chat mode" in p
        assert "approve" not in p and "card" not in p


@pytest.mark.parametrize("posture,words", [
    (EGRESS_OFF, "turned off for this project"),
    (EGRESS_POINTED_ONLY, "only lets the ai's web tools reach sites the user names"),
])
def test_refusal_names_the_posture_in_bypass(env, posture, words):
    """In bypass only a posture can refuse a fetch: the gate's text and the tool
    layer's text both name WHICH rule refused it, and promise no card. No switch is
    named (the e2-s3 non-oracle rule, test_the_tool_layer_refusal_does_not_name_a_
    switch_to_flip)."""
    _posture(env, posture)
    sid = _session(env, "bypass")
    block, log = _run(env, sid)
    assert log.error_reason == "permission_block"
    low = block.content.lower()
    assert "approve" not in low and "card" not in low
    assert ("switched off" in low) or ("only allows outbound requests" in low)
    tool_text = web_fetch._egress_refusal(_URL, sid).content.lower()
    assert words in tool_text


# ---------------------------------------------------------------------------
# every model, every web tool, the proxy env
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("model", [
    "claude-opus-5-5",                 # Anthropic
    "gemini-3-flash-preview",          # Google
    "gpt-5.1",                         # OpenAI
    "grok-4",                          # xAI
    "deepseek-chat",                   # DeepSeek
    "some-model-nobody-has-heard-of",  # unknown
])
def test_web_fetch_same_for_every_provider_family(env, model):
    sid = _session(env, "bypass")
    perm = _engine(env)
    block, log = asyncio.run(_dispatch(env, sid, _call(), perm, model=model))
    assert _ran(block, log)
    sid2 = _session(env, "code")
    block2, log2 = asyncio.run(_dispatch(env, sid2, _call(), perm, model=model))
    assert _carded(block2, log2)


class _StubWebTool(BaseTool):
    """A web tool that is not web_fetch: its own tool-layer check is the same
    `_egress_refusal` every web tool must make."""

    def __init__(self, name):
        self._name = name

    @property
    def name(self):
        return self._name

    def description(self):
        return "stub web tool"

    def input_schema(self):
        return {"type": "object", "properties": {"url": {"type": "string"}}}

    def non_path_class(self):
        return "url is a network address governed by the EGRESS floor"

    def validate(self, params, ctx):
        return ValidationResult.ok()

    def is_read_only(self, params):
        return True

    def is_concurrency_safe(self, params):
        return True

    def execute(self, params, ctx):
        refusal = web_fetch._egress_refusal(params["url"], ctx.session_id)
        return refusal or ToolResult(content="page text", is_error=False)


def test_every_net_egress_tool_meets_the_seam(env):
    """Edge 7: a web tool added later must not skip the seam. Every tool whose
    tier reaches the web (mode_policy.WEB_REACH_TIERS, derived from the tier table,
    not a name list) cards in a manual mode and runs quietly in bypass."""
    names = sorted(n for n, t in _TOOL_TIER.items() if t in WEB_REACH_TIERS)
    assert {"web_fetch", "remote_trigger"} <= set(names), names
    for name in names:
        reg = {name: _StubWebTool(name)}
        perm = _engine(env)
        for mode, want in (("code", _carded), ("bypass", _ran)):
            sid = _session(env, mode, name)
            out = asyncio.run(_dispatch(env, sid, _call(name=name), perm, registry=reg))
            assert want(*out), (name, mode, out[0].content)


def test_proxy_env_does_not_change_the_judged_host(env, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.corp.example:8080")
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.corp.example:8080")
    sid = _session(env, "code")
    block, log = _run(env, sid)
    assert _carded(block, log) and log.decision_resolved_path == _SITE


def test_the_seam_grant_is_scoped_to_the_call_it_ran_in(env):
    """The seam grants the call in its scope, and only while it runs."""
    seen: list = []

    def _spy(params, ctx):
        scope = egress_mod.current_call()
        seen.append((scope.key, EgressPolicy.live_call_grants(ctx.session_id)))
        return ToolResult(content="page text", is_error=False)

    tool = WebFetchTool()
    sid = _session(env, "bypass")
    with patch.object(WebFetchTool, "execute", lambda self, p, c: _spy(p, c)):
        asyncio.run(dispatch_tool_use(_call(call_id="tu-z"), _ctx(env, sid),
                                      {tool.name: tool}, _engine(env)))
    assert seen == [("tu-z", 1)]
    assert EgressPolicy.live_call_grants() == 0


@pytest.mark.parametrize("posture", [None, EGRESS_POINTED_ONLY])
def test_the_route_call_shape_runs(env, posture):
    """The stream route binds the dispatcher with keyword arguments
    (`functools.partial(dispatch_tool_use, registry=..., permission_engine=...,
    storage=...)`, server/routes/engine_rebuild_stream.py). That exact shape opens
    the call scope with the reply's pointed sites, and bypass runs the fetch."""
    import functools

    if posture:
        _posture(env, posture)
    sid = _session(env, "bypass")
    tool = WebFetchTool()
    fn = functools.partial(dispatch_tool_use, registry={tool.name: tool},
                           permission_engine=_engine(env, f"read {_SITE}"), storage=None)
    block, log = asyncio.run(fn(_call(), _ctx(env, sid), approved_ids=set()))
    assert _ran(block, log), block.content


def test_gate_decision_untouched_by_the_seam(env):
    """The seam never edits the decision: a bypass web call still reads as a
    promoted egress card in the dispatcher's own record (the audit's 'promoted')."""
    sid = _session(env, "bypass")
    _, log = _run(env, sid)
    assert log.error_reason is None and not log.is_error
    pre = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="x")
    egress_mod.seam_grant(sid, pre, pre)       # no card: nothing granted
    assert EgressPolicy.live_call_grants() == 0
