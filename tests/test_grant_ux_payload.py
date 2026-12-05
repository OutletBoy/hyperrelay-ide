"""T1-e1 grant-UX payload + route + accept-branch grant application.

Primary test file for the grant-model UX slice:
  * T2 -- the approve POST validates + copies `grant_scope`; the accept branch
          applies the grant to the canonical store BEFORE the re-dispatch.
  * T5 -- the grants GET/POST(revoke) routes are registered in BOTH dispatch
          tables and round-trip the canonical stores (views over state, ADR-026).

The reach/egress store internals are covered in test_confinement_grant_store.py
and test_confinement_egress.py; here we lock the ROUTE + RUNNER seams.
"""
import dataclasses

import pytest

from server.engine_rebuild import agent_runner, approval_broker
from server.engine_rebuild.confinement import grant_singleton
from server.engine_rebuild.confinement.egress import EgressPolicy
from server.engine_rebuild.stream_events import (
    ApprovalRequestEvent, ToolResultBlock, ToolUseBlock, TurnComplete, TurnResult,
)
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tool_dispatcher import DispatchLogEntry
from server.engine_rebuild.workload import WorkloadKind


@pytest.fixture(autouse=True)
def _fresh_stores():
    grant_singleton._reset_for_tests()
    EgressPolicy._reset_mem_for_tests()
    yield
    grant_singleton._reset_for_tests()
    EgressPolicy._reset_mem_for_tests()


# ===========================================================================
# T2 -- approve POST body validation (_build_approve_decision)
# ===========================================================================

def test_valid_grant_scope_reaches_decision_dict():
    from server.routes.engine_rebuild import _build_approve_decision
    for scope in ("once", "session", "project"):
        d = _build_approve_decision({"action": "accept", "grant_scope": scope})
        assert d["grant_scope"] == scope
        assert d["action"] == "accept"


def test_invalid_grant_scope_dropped_and_logged(caplog):
    from server.routes.engine_rebuild import _build_approve_decision
    import logging
    with caplog.at_level(logging.WARNING):
        d = _build_approve_decision({"action": "accept", "grant_scope": "forever"})
    assert "grant_scope" not in d          # dropped, never silently passed through
    assert d["action"] == "accept"         # the approval itself is NOT turned into a deny
    assert any("grant_scope" in r.getMessage() for r in caplog.records)


def test_absent_grant_scope_is_omitted():
    from server.routes.engine_rebuild import _build_approve_decision
    d = _build_approve_decision({"action": "accept"})
    assert "grant_scope" not in d
    # steer_text still threaded exactly as before (no regression on the sibling field)
    d2 = _build_approve_decision({"action": "steer", "steer_text": "do X"})
    assert d2["steer_text"] == "do X"


def test_non_hashable_grant_scope_dropped_not_typeerror(caplog):
    """F2 (CRITICAL/MAJOR): `["x"] in frozenset` raises TypeError -- a
    non-string grant_scope (list/dict payload) must be dropped + logged like
    any other invalid value, never crash the route."""
    from server.routes.engine_rebuild import _build_approve_decision
    import logging
    with caplog.at_level(logging.WARNING):
        d = _build_approve_decision({"action": "accept", "grant_scope": ["once"]})
    assert "grant_scope" not in d
    assert d["action"] == "accept"
    with caplog.at_level(logging.WARNING):
        d2 = _build_approve_decision({"action": "accept", "grant_scope": {"a": 1}})
    assert "grant_scope" not in d2


# ===========================================================================
# T2 -- _apply_grant_on_accept writes the canonical store
# ===========================================================================

def test_apply_grant_reach_writes_path_grant():
    agent_runner._apply_grant_on_accept(
        card_kind="reach", target="/abs/away", session_id="S1",
        scope="session", tool_name="file_write",
    )
    assert grant_singleton.get_grant_store().is_granted("/abs/away/x.py", "S1")


def test_apply_grant_egress_writes_host_grant(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "server.routes.shared_state.state.relay_dir", str(tmp_path), raising=False
    )
    agent_runner._apply_grant_on_accept(
        card_kind="egress", target="data.example.org", session_id="S1",
        scope="session", tool_name="web_fetch",
    )
    from server.engine_rebuild.confinement.egress import host_grant_policy
    hosts = {e["host"] for e in host_grant_policy().live_hosts(session_id="S1")}
    assert "data.example.org" in hosts


def test_apply_grant_ignores_non_card_kind_or_missing_target():
    # No card_kind / no target -> nothing granted (a plain non-confinement card).
    agent_runner._apply_grant_on_accept(
        card_kind="", target=None, session_id="S1", scope="session", tool_name="bash",
    )
    assert grant_singleton.get_grant_store().live_grants("S1") == []


# ===========================================================================
# T1-e1-R1 F5 -- _apply_grant_on_accept must swallow a store failure: never
# propagate, log it, and never block the caller's re-dispatch (lens 6).
# ===========================================================================

class _BoomReachStore:
    def grant(self, *a, **k):
        raise RuntimeError("disk full")

    def is_granted(self, *a, **k):
        return False  # the grant never landed -- consistent with the raise above


class _BoomEgressPolicy:
    def grant_host(self, *a, **k):
        raise RuntimeError("disk full")


def test_apply_grant_on_accept_swallows_reach_store_failure(caplog, monkeypatch):
    import logging
    monkeypatch.setattr(
        "server.engine_rebuild.confinement.grant_singleton.get_grant_store",
        lambda: _BoomReachStore(),
    )
    with caplog.at_level(logging.WARNING):
        agent_runner._apply_grant_on_accept(  # must NOT raise
            card_kind="reach", target="/abs/away", session_id="S1",
            scope="session", tool_name="file_write",
        )
    assert any("grant-on-accept" in r.getMessage() for r in caplog.records)


def test_apply_grant_on_accept_swallows_egress_store_failure(caplog, monkeypatch):
    import logging
    monkeypatch.setattr(
        "server.engine_rebuild.confinement.egress.host_grant_policy",
        lambda: _BoomEgressPolicy(),
    )
    with caplog.at_level(logging.WARNING):
        agent_runner._apply_grant_on_accept(  # must NOT raise
            card_kind="egress", target="data.example.org", session_id="S1",
            scope="session", tool_name="web_fetch",
        )
    assert any("grant-on-accept" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_accept_redispatch_survives_grant_store_failure(monkeypatch):
    """F5 end-to-end: a grant-application failure must never prevent the
    user's Accept from actually executing the tool (the re-dispatch runs
    regardless of whether the grant landed)."""
    outside = "/abs/away3"
    tool = ToolUseBlock(tool_use_id="tu1", name="file_write",
                        input={"path": outside + "/x.py", "content": "hi"})
    monkeypatch.setattr(agent_runner, "run_agent_loop", _make_fake_loop(tool))
    spy, seen = _make_reach_spy(outside)
    monkeypatch.setattr(
        "server.engine_rebuild.confinement.grant_singleton.get_grant_store",
        lambda: _BoomReachStore(),
    )
    ctx = ToolContext(session_id="sess-boom", agent_id="a", working_dir=".")
    agen = agent_runner.run_agent_session(_FakeConfig(), ctx, spy)

    await _drain_until(agen, ApprovalRequestEvent)
    approval_broker.resolve_decision("sess-boom", {"action": "accept", "grant_scope": "session"})
    await _drain_all(agen)  # must not raise despite the grant store exploding

    # The re-dispatch DID run via the approved_ids path (seen was populated,
    # not None) -- the grant never landed (store exploded), but Accept executed.
    assert seen["granted_at_redispatch"] is False


# ===========================================================================
# T2 -- the grant is applied BEFORE the Accept re-dispatch (ordering)
# ===========================================================================

@dataclasses.dataclass(frozen=True)
class _FakeConfig:
    messages: tuple = ()


def _turn_complete(stop_reason: str) -> TurnComplete:
    return TurnComplete(result=TurnResult(
        response_text="", thinking_text="", tool_calls=(),
        input_tokens=0, output_tokens=0, stop_reason=stop_reason,
        workload_kind=WorkloadKind.INTERACTIVE,
    ))


def _make_fake_loop(tool_block):
    state = {"calls": 0}

    async def fake_loop(config):
        state["calls"] += 1
        if state["calls"] == 1:
            yield tool_block
            yield _turn_complete("tool_use")
        else:
            yield _turn_complete("end_turn")

    return fake_loop


def _make_reach_spy(outside_path):
    """First call: ASK_USER reach card (carries card_kind + resolved_path).
    Re-dispatch (granted): records whether the grant was ALREADY live in the
    store at re-dispatch time -- the ordering assertion."""
    seen = {"granted_at_redispatch": None}

    async def spy(tu, ctx, *, approved_ids=None):
        if approved_ids and tu.tool_use_id in approved_ids:
            seen["granted_at_redispatch"] = grant_singleton.get_grant_store().is_granted(
                outside_path + "/x.py", ctx.session_id
            )
            return (
                ToolResultBlock(tool_use_id=tu.tool_use_id, content="EXECUTED", is_error=False),
                DispatchLogEntry(tool_name=tu.name, duration_ms=0.0, is_error=False,
                                 content_size=8, error_reason=None),
            )
        return (
            ToolResultBlock(tool_use_id=tu.tool_use_id, content="needs approval", is_error=True),
            DispatchLogEntry(tool_name=tu.name, duration_ms=0.0, is_error=True,
                             content_size=14, error_reason="permission_ask_user",
                             decision_card_kind="reach", decision_resolved_path=outside_path,
                             decision_never_auto=True),
        )

    return spy, seen


async def _drain_until(agen, event_type):
    while True:
        ev = await agen.__anext__()
        if isinstance(ev, event_type):
            return ev


async def _drain_all(agen):
    out = []
    try:
        while True:
            out.append(await agen.__anext__())
    except StopAsyncIteration:
        pass
    return out


@pytest.mark.asyncio
async def test_grant_applied_before_redispatch(monkeypatch):
    outside = "/abs/away"
    tool = ToolUseBlock(tool_use_id="tu1", name="file_write",
                        input={"path": outside + "/x.py", "content": "hi"})
    monkeypatch.setattr(agent_runner, "run_agent_loop", _make_fake_loop(tool))
    spy, seen = _make_reach_spy(outside)
    ctx = ToolContext(session_id="sess-grant", agent_id="a", working_dir=".")
    agen = agent_runner.run_agent_session(_FakeConfig(), ctx, spy)

    await _drain_until(agen, ApprovalRequestEvent)
    approval_broker.resolve_decision("sess-grant", {"action": "accept", "grant_scope": "session"})
    await _drain_all(agen)

    # The store was ALREADY granted when the tool re-ran -- the grant landed
    # BEFORE the re-dispatch, not after (T2's ordering contract).
    assert seen["granted_at_redispatch"] is True
    # And the grant persists in the session store post-turn.
    assert grant_singleton.get_grant_store().is_granted(outside + "/y.py", "sess-grant")


@pytest.mark.asyncio
async def test_plain_accept_no_scope_applies_no_store_grant(monkeypatch):
    """Zero behavior change for users who ignore the scope buttons: a plain
    Accept (no grant_scope) executes the tool but writes NO store grant."""
    outside = "/abs/away2"
    tool = ToolUseBlock(tool_use_id="tu1", name="file_write",
                        input={"path": outside + "/x.py", "content": "hi"})
    monkeypatch.setattr(agent_runner, "run_agent_loop", _make_fake_loop(tool))
    spy, seen = _make_reach_spy(outside)
    ctx = ToolContext(session_id="sess-plain", agent_id="a", working_dir=".")
    agen = agent_runner.run_agent_session(_FakeConfig(), ctx, spy)

    await _drain_until(agen, ApprovalRequestEvent)
    approval_broker.resolve_decision("sess-plain", {"action": "accept"})   # no grant_scope
    await _drain_all(agen)

    assert seen["granted_at_redispatch"] is False   # ran via approved_ids, NOT a grant
    assert grant_singleton.get_grant_store().live_grants("sess-plain") == []


# ===========================================================================
# e1s follow-up (2026-07-23) -- a bare accept on an EGRESS card defaults to a
# ONCE grant, so the fetch the user approved by clicking "Yes" (or Reviewer's
# Choice) actually proceeds instead of dead-ending at web_fetch's tool-internal
# re-verdict. Backend-sited default => entry-point-agnostic. The tripwire's
# third assertion (a bare REACH accept mints NOTHING -- the egress-only scoping
# held) is carried by test_plain_accept_no_scope_applies_no_store_grant above,
# which uses a reach spy and would go red if the default over-broadened.
# ===========================================================================

def _make_egress_spy(host):
    """Egress analog of _make_reach_spy: first call emits an ASK_USER EGRESS card
    (card_kind='egress', resolved_path=host); the re-dispatch records whether a
    ONCE host grant is live for that host at re-dispatch time."""
    seen = {"once_live_at_redispatch": None}

    async def spy(tu, ctx, *, approved_ids=None):
        if approved_ids and tu.tool_use_id in approved_ids:
            # webreach D2: "once" is now a grant for THIS call (keyed by its id), not
            # a session-wide host grant -- so it is read from the call-grant table.
            from server.engine_rebuild.confinement.egress import EgressPolicy
            grant = EgressPolicy._call_grants.get((ctx.session_id, tu.tool_use_id))
            seen["once_live_at_redispatch"] = (
                grant is not None and host in grant[0] and grant[1] is False
                and EgressPolicy.live_call_grants(ctx.session_id) == 1
            )
            return (
                ToolResultBlock(tool_use_id=tu.tool_use_id, content="EXECUTED", is_error=False),
                DispatchLogEntry(tool_name=tu.name, duration_ms=0.0, is_error=False,
                                 content_size=8, error_reason=None),
            )
        return (
            ToolResultBlock(tool_use_id=tu.tool_use_id, content="needs approval", is_error=True),
            DispatchLogEntry(tool_name=tu.name, duration_ms=0.0, is_error=True,
                             content_size=14, error_reason="permission_ask_user",
                             decision_card_kind="egress", decision_resolved_path=host,
                             decision_never_auto=True),
        )

    return spy, seen


@pytest.mark.asyncio
async def test_bare_egress_accept_mints_once_grant(monkeypatch, tmp_path):
    """(i) a bare egress Accept mints a host grant + (ii) it is ONCE (not an
    over-broad session/project grant): checking (host, "once") specifically
    fails the test if the default ever widens the scope."""
    monkeypatch.setattr(
        "server.routes.shared_state.state.relay_dir", str(tmp_path), raising=False
    )
    host = "data.example.org"
    tool = ToolUseBlock(tool_use_id="tu1", name="web_fetch",
                        input={"url": "https://" + host + "/x"})
    monkeypatch.setattr(agent_runner, "run_agent_loop", _make_fake_loop(tool))
    spy, seen = _make_egress_spy(host)
    ctx = ToolContext(session_id="sess-egress", agent_id="a", working_dir=".")
    agen = agent_runner.run_agent_session(_FakeConfig(), ctx, spy)

    await _drain_until(agen, ApprovalRequestEvent)
    approval_broker.resolve_decision("sess-egress", {"action": "accept"})   # bare, no grant_scope
    await _drain_all(agen)

    # Minted BEFORE the re-dispatch (so web_fetch would peek-allow), and ONCE.
    assert seen["once_live_at_redispatch"] is True


# ===========================================================================
# T5 -- grants routes: registration (BOTH tables) + list/revoke round-trip
# ===========================================================================

def test_both_dispatch_tables_route_grants_paths():
    """cd59c862 lesson: GET + POST are SEPARATE tables (the A3 GET was unrouted
    while its POST worked). Two things are asserted, not one (T1-e1-R1 F6 --
    the old version asserted ONLY resolution, which passes even with the
    DEDICATED rows deleted because the generic engine-rebuild catch-all also
    routes them -- a regression that deleted the explicit rows would go
    undetected):
      1. Routing RESOLVES both grants paths to the engine_rebuild module
         (works whether via a dedicated row or the catch-all).
      2. The DEDICATED rows are LITERALLY PRESENT in each table -- the
         self-documenting registration + tripwire anchor the catch-all cannot
         stand in for.
    """
    from server.routes import _GET_DISPATCH, _POST_DISPATCH
    from server.routes import engine_rebuild as er_module

    def _route(table, path):
        for prefix, module in table:
            if path.startswith(prefix) or path == prefix:
                return module
        return None

    assert _route(_GET_DISPATCH, "/api/engine-rebuild/grants") is er_module
    assert _route(_POST_DISPATCH, "/api/engine-rebuild/grants/revoke") is er_module

    # F6: the dedicated rows themselves, not merely a catch-all that shadows
    # their absence.
    assert ("/api/engine-rebuild/grants", er_module) in _GET_DISPATCH
    assert ("/api/engine-rebuild/grants/revoke", er_module) in _POST_DISPATCH


def test_grants_list_merges_both_stores_one_surface(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "server.routes.shared_state.state.relay_dir", str(tmp_path), raising=False
    )
    from server.routes.engine_rebuild import _grants_list_body
    from server.engine_rebuild.confinement.egress import host_grant_policy

    grant_singleton.get_grant_store().grant("/abs/proj", "S1", "session")
    host_grant_policy().grant_host("data.example.org", session_id="S1", scope="session")

    body = _grants_list_body("S1")
    kinds = {(g["kind"], g["target"], g["scope"]) for g in body["grants"]}
    assert ("reach", "/abs/proj", "session") in kinds
    assert ("egress", "data.example.org", "session") in kinds


def test_grant_revoke_round_trip_reach_and_egress(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "server.routes.shared_state.state.relay_dir", str(tmp_path), raising=False
    )
    from server.routes.engine_rebuild import _apply_grant_revoke, _grants_list_body
    from server.engine_rebuild.confinement.egress import host_grant_policy

    grant_singleton.get_grant_store().grant("/abs/proj", "S1", "session")
    host_grant_policy().grant_host("data.example.org", session_id="S1", scope="session")

    st, _ = _apply_grant_revoke(
        {"session_id": "S1", "kind": "reach", "scope": "session", "target": "/abs/proj"})
    assert st == 200
    st, _ = _apply_grant_revoke(
        {"session_id": "S1", "kind": "egress", "scope": "session", "target": "data.example.org"})
    assert st == 200

    # Fresh read (views over canonical state, ADR-026): both are gone.
    remaining = {(g["kind"], g["target"]) for g in _grants_list_body("S1")["grants"]}
    assert ("reach", "/abs/proj") not in remaining
    assert ("egress", "data.example.org") not in remaining


def test_grant_revoke_rejects_bad_input():
    from server.routes.engine_rebuild import _apply_grant_revoke
    st, body = _apply_grant_revoke({"session_id": "S1", "kind": "reach", "scope": "forever", "target": "/x"})
    assert st == 400
    st, body = _apply_grant_revoke({"session_id": "S1", "kind": "bogus", "scope": "session", "target": "/x"})
    assert st == 400
    st, body = _apply_grant_revoke({"session_id": "S1", "kind": "reach", "scope": "session", "target": ""})
    assert st == 400


def test_grant_revoke_rejects_non_hashable_scope_not_500(caplog):
    """F2 (CRITICAL/MAJOR): a list/dict `scope` must hit the same clean 400,
    never an unhandled 500 from `scope not in frozenset`."""
    from server.routes.engine_rebuild import _apply_grant_revoke
    st, body = _apply_grant_revoke({"session_id": "S1", "kind": "reach", "scope": ["once"], "target": "/x"})
    assert st == 400
    assert body["error"] == "invalid_revoke"
    st, body = _apply_grant_revoke({"session_id": "S1", "kind": "egress", "scope": {"a": 1}, "target": "h.example.org"})
    assert st == 400
    assert body["error"] == "invalid_revoke"


# ===========================================================================
# T1-e1-R2 T4a -- grant PROVENANCE: the listing carries an `origin` per grant.
#
# The 2026-07-20 smoke found a session-scope reach grant in GET /grants for a
# path whose audit entries all showed grant_applied=null. Confirmed at source: a
# path the user NAMES in their own turn text is seeded as a session grant by
# seed_pointed_grants ("pointing IS the grant", spec sec.6.2), which never routes
# through the scope-button accept path -- so grant_applied stays null and the
# panel cannot explain WHY the grant exists. This is a PROVENANCE gap, not a
# phantom grant: the grant is user-authorized, just unlabelled. T4a records the
# origin at grant time so the listing (and the panel) can say user_pointed vs
# scope_button.
# ===========================================================================


def test_grant_store_records_and_lists_origin(tmp_path):
    """Store-level: grant() records an origin (default scope_button) and
    live_grants surfaces it per session grant."""
    from server.engine_rebuild.confinement.grant_store import GrantStore
    s = GrantStore(project_file=tmp_path / "g.json")
    s.grant(str(tmp_path / "pointed"), "S1", "session", origin="user_pointed")
    s.grant(str(tmp_path / "clicked"), "S1", "session")  # default origin
    by_path = {g["path"]: g for g in s.live_grants("S1")}
    assert by_path[str(tmp_path / "pointed")]["origin"] == "user_pointed"
    assert by_path[str(tmp_path / "clicked")]["origin"] == "scope_button"


def test_grants_list_body_surfaces_origin_pointed_vs_button(monkeypatch, tmp_path):
    """End-to-end provenance: a user-pointed seeded grant reads origin=
    'user_pointed' in the route body; a scope-button accept reads 'scope_button';
    an egress grant reads 'scope_button' (there is no pointed-host mechanism).
    This is exactly the distinction the smoke's grants-listing anomaly needed."""
    monkeypatch.setattr(
        "server.routes.shared_state.state.relay_dir", str(tmp_path), raising=False
    )
    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
    from server.engine_rebuild.confinement.egress import host_grant_policy
    from server.routes.engine_rebuild import _grants_list_body

    ws = tmp_path / "ws"
    ws.mkdir()
    pointed_dir = tmp_path / "pointed"
    pointed_dir.mkdir()
    pointed_target = pointed_dir / "doc.txt"
    pointed_target.write_text("x", encoding="utf-8")  # exists -> canonicalizes cleanly

    # User-pointed: named in the user's OWN turn text -> seeded as a session grant.
    eng = PermissionEngine(SessionPermConfig(
        working_dir=str(ws), user_turn_text=f'please edit "{pointed_target}"',
    ))
    eng.seed_pointed_grants("S1")
    # Scope-button: the accept-branch grant path.
    agent_runner._apply_grant_on_accept(
        card_kind="reach", target=str(tmp_path / "clicked"), session_id="S1",
        scope="session", tool_name="file_write",
    )
    # Egress host grant (always scope_button -- no pointed-host mechanism).
    host_grant_policy().grant_host("data.example.org", session_id="S1", scope="session")

    body = _grants_list_body("S1")
    reach = [g for g in body["grants"] if g["kind"] == "reach"]
    egress = [g for g in body["grants"] if g["kind"] == "egress"]

    assert {g["origin"] for g in reach} == {"user_pointed", "scope_button"}
    pointed_row = next(g for g in reach if g["origin"] == "user_pointed")
    assert pointed_row["target"].endswith("doc.txt")
    button_row = next(g for g in reach if g["origin"] == "scope_button")
    assert button_row["target"].endswith("clicked")
    assert egress and all(g["origin"] == "scope_button" for g in egress)
