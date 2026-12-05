"""T1 — the audit stream records DECISIONS, not just cards.

Pre-plan gap (verified at source 2026-07-24): _audit_record fires only on the
initial gated dispatch, and the runner's deny/steer/plain-accept branches wrote
NO line -- so a Deny left only "card shown" and never "user denied". Pointed
grants (permission_engine.seed_pointed_grants) widened the jail with no record
at all. This file is the tripwire for both, plus the reach+once no-op.
"""

import dataclasses
import json

import pytest

from server.engine_rebuild.confinement.audit_log import AuditLog
from server.engine_rebuild.confinement import grant_singleton
from server.engine_rebuild.confinement.egress import EgressPolicy


@pytest.fixture(autouse=True)
def _fresh_stores():
    grant_singleton._reset_for_tests()
    EgressPolicy._reset_mem_for_tests()
    yield
    grant_singleton._reset_for_tests()
    EgressPolicy._reset_mem_for_tests()


def _lines(base, session_id):
    path = base / f"{session_id}.jsonl"
    if not path.exists():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


# --- AuditLog: the additive field + the reader ------------------------------

def test_record_accepts_decision_outcome_kwarg(tmp_path):
    log = AuditLog(tmp_path)
    log.record(
        "s1", mode="code", tool_name="web_fetch", tier="ASK_USER",
        never_auto=False, promoted=False, reason="user resolved the approval card: denied",
        resolved_path="example.com", decision_outcome="denied",
    )
    rows = _lines(tmp_path, "s1")
    assert len(rows) == 1
    assert rows[0]["decision_outcome"] == "denied"


def test_record_without_outcome_stays_null(tmp_path):
    log = AuditLog(tmp_path)
    log.record(
        "s1", mode="code", tool_name="file_write", tier="ASK_USER",
        never_auto=False, promoted=False, reason="card", resolved_path="/x",
    )
    assert _lines(tmp_path, "s1")[0]["decision_outcome"] is None


def test_entries_returns_newest_first_and_caps(tmp_path):
    log = AuditLog(tmp_path)
    for i in range(5):
        log.record(
            f"s1", mode="code", tool_name=f"t{i}", tier="ASK_USER",
            never_auto=False, promoted=False, reason="r", resolved_path=None,
        )
    got = log.entries("s1", limit=3)
    assert [e["tool_name"] for e in got] == ["t4", "t3", "t2"]   # newest first, capped


def test_entries_unknown_session_is_empty_not_error(tmp_path):
    assert AuditLog(tmp_path).entries("never-existed") == []


def test_entries_skips_corrupt_lines(tmp_path):
    log = AuditLog(tmp_path)
    log.record("s1", mode="code", tool_name="ok", tier="ASK_USER",
               never_auto=False, promoted=False, reason="r", resolved_path=None)
    (tmp_path / "s1.jsonl").write_text(
        (tmp_path / "s1.jsonl").read_text(encoding="utf-8") + "{not json\n", encoding="utf-8"
    )
    got = AuditLog(tmp_path).entries("s1")
    assert len(got) == 1 and got[0]["tool_name"] == "ok"


# --- the reach+once no-op (spec rider B) ------------------------------------

def test_reach_once_on_the_wire_mints_nothing(tmp_path, monkeypatch):
    """A stale frontend (or any non-UI POST) sending grant_scope 'once' on a
    REACH card must NOT mint the orphan grant this redesign removes."""
    from server.engine_rebuild import agent_runner
    agent_runner._apply_grant_on_accept(
        card_kind="reach", target="/abs/away", session_id="S1",
        scope="once", tool_name="file_write",
    )
    assert grant_singleton.get_grant_store().live_grants("S1") == []


def test_reach_session_and_project_still_mint(tmp_path):
    from server.engine_rebuild import agent_runner
    agent_runner._apply_grant_on_accept(
        card_kind="reach", target="/abs/away", session_id="S1",
        scope="session", tool_name="file_write",
    )
    assert grant_singleton.get_grant_store().is_granted("/abs/away/x.py", "S1")


def test_egress_once_still_mints(tmp_path, monkeypatch):
    """Egress once is REQUIRED (a4caafa7 bare-Yes) -- the no-op is reach-only."""
    monkeypatch.setattr(
        "server.routes.shared_state.state.relay_dir", str(tmp_path), raising=False
    )
    from server.engine_rebuild import agent_runner
    from server.engine_rebuild.confinement.egress import host_grant_policy
    agent_runner._apply_grant_on_accept(
        card_kind="egress", target="data.example.org", session_id="S1",
        scope="once", tool_name="web_fetch",
    )
    live = {(e["host"], e["scope"]) for e in host_grant_policy().live_hosts(session_id="S1")}
    assert ("data.example.org", "once") in live


# --- pointed grants are audited (spec Half A2) ------------------------------

def test_pointed_grant_writes_one_audit_line_per_new_path(tmp_path, monkeypatch):
    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
    from server.engine_rebuild import tool_dispatcher

    log = AuditLog(tmp_path)
    monkeypatch.setattr(tool_dispatcher, "_get_audit_log", lambda: log)
    ws = tmp_path / "ws"
    ws.mkdir()
    perm = PermissionEngine(SessionPermConfig(
        working_dir=str(ws), user_turn_text='please read "C:/outside/notes.md"',
    ))
    perm.seed_pointed_grants("sess-pointed")
    rows = [r for r in _lines(tmp_path, "sess-pointed") if r.get("decision_outcome")]
    assert len(rows) == 1
    assert rows[0]["decision_outcome"] == "granted:pointed"

    # Re-seeding the SAME path on a later turn must NOT append a duplicate line.
    perm.seed_pointed_grants("sess-pointed")
    rows2 = [r for r in _lines(tmp_path, "sess-pointed") if r.get("decision_outcome")]
    assert len(rows2) == 1, "re-seed duplicated the pointed-grant audit line"


def test_pointed_grant_audit_never_raises(monkeypatch, tmp_path):
    """Lens-6: an audit failure must never break pointing.

    R1-b (iii): the mock RECORDS that it was called. The original version only
    asserted "did not raise" + "grant landed", both of which stay true against a
    mutant that DELETES the audit call entirely -- the exploding mock is simply
    never invoked, so the test passed for the wrong reason. Asserting the ATTEMPT
    happened is what makes this a real tripwire on the call site."""
    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
    from server.engine_rebuild import tool_dispatcher

    class _Boom:
        def __init__(self):
            self.calls = 0

        def record(self, *a, **k):
            self.calls += 1
            raise RuntimeError("disk full")

    boom = _Boom()
    monkeypatch.setattr(tool_dispatcher, "_get_audit_log", lambda: boom)
    ws = tmp_path / "ws"
    ws.mkdir()
    perm = PermissionEngine(SessionPermConfig(
        working_dir=str(ws), user_turn_text='read "C:/outside/notes.md"',
    ))
    perm.seed_pointed_grants("sess-boom")          # must NOT raise
    assert boom.calls == 1, "the pointed-grant audit write was never even attempted"
    assert grant_singleton.get_grant_store().live_grants("sess-boom")   # grant still landed


# --- the decision writer itself (R1-b / CQ#1: nothing exercised it) ----------

def _card_entry(**over):
    """A pre-execute ASK_USER DispatchLogEntry -- the shape the runner captures
    as `_card_entry` before the accept branch rebinds `log_entry`."""
    from server.engine_rebuild.tool_dispatcher import DispatchLogEntry
    kw = dict(
        tool_name="file_write", duration_ms=0.0, is_error=True, content_size=14,
        error_reason="permission_ask_user", decision_card_kind="reach",
        decision_resolved_path="/abs/away", decision_never_auto=True,
    )
    kw.update(over)
    return DispatchLogEntry(**kw)


@pytest.mark.parametrize(
    "outcome",
    ["accepted", "accepted:session", "denied", "steered", "interrupted"],
)
def test_record_card_decision_writes_outcome_and_card_fields(tmp_path, monkeypatch, outcome):
    """DIRECT unit test of the decision writer for every outcome token: the token
    round-trips, and never_auto/resolved_path are taken from the CARD entry (not
    defaulted) -- a mutant that hardcodes either one goes red here."""
    from server.engine_rebuild.confinement import audit_hooks
    from server.engine_rebuild import tool_dispatcher

    log = AuditLog(tmp_path)
    monkeypatch.setattr(tool_dispatcher, "_get_audit_log", lambda: log)
    audit_hooks.record_card_decision("s-unit", "file_write", _card_entry(), outcome)

    rows = _lines(tmp_path, "s-unit")
    assert len(rows) == 1
    assert rows[0]["decision_outcome"] == outcome
    assert rows[0]["tool_name"] == "file_write"
    assert rows[0]["resolved_path"] == "/abs/away"   # from the card entry
    assert rows[0]["never_auto"] is True             # from the card entry
    assert rows[0]["tier"] == "ASK_USER"


def test_record_card_decision_never_raises(tmp_path, monkeypatch):
    """Lens-6 sibling of the pointed-grant guard: a write failure must never
    propagate into the decision branch that called it, and the ATTEMPT is
    asserted (not merely the silence)."""
    from server.engine_rebuild.confinement import audit_hooks
    from server.engine_rebuild import tool_dispatcher

    class _Boom:
        def __init__(self):
            self.calls = 0

        def record(self, *a, **k):
            self.calls += 1
            raise RuntimeError("disk full")

    boom = _Boom()
    monkeypatch.setattr(tool_dispatcher, "_get_audit_log", lambda: boom)
    audit_hooks.record_card_decision("s-boom", "file_write", _card_entry(), "denied")
    assert boom.calls == 1


# --- end-to-end: the writer is WIRED into the runner's decision branches -----
#
# The unit tests above prove the writer is CALLABLE. These prove it is CALLED --
# the distinction CQ#1 named: deleting the writer's call at the runner's decision
# seam would go unnoticed. Harness mirrors tests/test_grant_ux_payload.py.


@dataclasses.dataclass(frozen=True)
class _FakeConfig:
    messages: tuple = ()


def _turn_complete(stop_reason: str):
    from server.engine_rebuild.stream_events import TurnComplete, TurnResult
    from server.engine_rebuild.workload import WorkloadKind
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
    from server.engine_rebuild.stream_events import ToolResultBlock
    from server.engine_rebuild.tool_dispatcher import DispatchLogEntry

    async def spy(tu, ctx, *, approved_ids=None):
        if approved_ids and tu.tool_use_id in approved_ids:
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

    return spy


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


async def _resolve_and_collect(monkeypatch, tmp_path, session_id, decision):
    """Drive one gated tool through run_agent_session, resolve the card with
    `decision`, and return the decision rows the audit stream recorded."""
    from server.engine_rebuild import agent_runner, approval_broker, tool_dispatcher
    from server.engine_rebuild.stream_events import ApprovalRequestEvent, ToolUseBlock
    from server.engine_rebuild.tool_base import ToolContext

    log = AuditLog(tmp_path)
    monkeypatch.setattr(tool_dispatcher, "_get_audit_log", lambda: log)
    monkeypatch.setattr(
        "server.routes.shared_state.state.relay_dir", str(tmp_path), raising=False
    )
    outside = "/abs/away"
    tool = ToolUseBlock(tool_use_id="tu1", name="file_write",
                        input={"path": outside + "/x.py", "content": "hi"})
    monkeypatch.setattr(agent_runner, "run_agent_loop", _make_fake_loop(tool))
    ctx = ToolContext(session_id=session_id, agent_id="a", working_dir=".")
    agen = agent_runner.run_agent_session(_FakeConfig(), ctx, _make_reach_spy(outside))

    await _drain_until(agen, ApprovalRequestEvent)
    approval_broker.resolve_decision(session_id, decision)
    await _drain_all(agen)

    return [r for r in _lines(tmp_path, session_id) if r.get("decision_outcome")]


@pytest.mark.asyncio
async def test_e2e_deny_records_a_denied_decision_row(monkeypatch, tmp_path):
    """CQ#1's headline: before the fix a Deny left NO trace at all. This is the
    test that proves the writer is WIRED, not merely callable -- deleting the
    call at the runner's call site turns it red."""
    rows = await _resolve_and_collect(monkeypatch, tmp_path, "sess-deny", {"action": "deny"})
    assert [r["decision_outcome"] for r in rows] == ["denied"]
    assert rows[0]["tool_name"] == "file_write"
    assert rows[0]["resolved_path"] == "/abs/away"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "decision, expected",
    [
        ({"action": "accept"}, "accepted"),
        ({"action": "accept", "grant_scope": "session"}, "accepted:session"),
        ({"action": "steer", "steer_text": "do X instead"}, "steered"),
        ({"action": "cancel"}, "interrupted"),
        ({"action": "stop"}, "interrupted"),
    ],
)
async def test_e2e_every_decision_branch_records_its_token(
    monkeypatch, tmp_path, decision, expected
):
    """CQ#1's second half: "miscomputing _outcome on ANY branch would go
    unnoticed". Each runner branch is driven end-to-end and its token pinned, so
    a mutant that swaps or drops a branch's _outcome goes red."""
    session_id = "sess-" + expected.replace(":", "-") + "-" + decision["action"]
    rows = await _resolve_and_collect(monkeypatch, tmp_path, session_id, decision)
    assert [r["decision_outcome"] for r in rows] == [expected]


# --- the read route ---------------------------------------------------------

def test_audit_body_returns_newest_first(tmp_path, monkeypatch):
    from server.engine_rebuild import tool_dispatcher
    from server.routes.engine_rebuild import _audit_list_body

    log = AuditLog(tmp_path)
    monkeypatch.setattr(tool_dispatcher, "_get_audit_log", lambda: log)
    log.record("s1", mode="code", tool_name="first", tier="ASK_USER",
               never_auto=False, promoted=False, reason="r", resolved_path=None)
    log.record("s1", mode="code", tool_name="second", tier="ASK_USER",
               never_auto=False, promoted=False, reason="r", resolved_path=None)
    body = _audit_list_body("s1")
    assert [e["tool_name"] for e in body["entries"]] == ["second", "first"]


def test_audit_body_unbound_log_is_empty_not_error(monkeypatch):
    from server.engine_rebuild import tool_dispatcher
    from server.routes.engine_rebuild import _audit_list_body
    monkeypatch.setattr(tool_dispatcher, "_get_audit_log", lambda: None)
    assert _audit_list_body("s1") == {"entries": []}


def test_get_dispatch_table_routes_audit_path():
    """The cd59c862 lesson: GET and POST are SEPARATE tables, so a route must be
    asserted in the table it actually lives in. This route is GET-only -- there
    is no POST counterpart -- so this proves GET-table reachability ONLY. (R1-d:
    the old name said "both dispatch tables", which claimed a POST assertion the
    body never made.)"""
    from server.routes import _GET_DISPATCH
    from server.routes import engine_rebuild as er_module

    def _route(table, path):
        for prefix, mod in table:
            if path.startswith(prefix):
                return mod
        return None

    assert _route(_GET_DISPATCH, "/api/engine-rebuild/audit") is er_module
