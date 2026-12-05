"""Decision fields survive the dispatcher -> event pipeline (effect cards, T0).

T1-e1 T3 extends the pin set with `decision_card_kind` (reach|egress|"") -- the
origin field gate.py stamps and every payload layer must carry, or the card
cannot tell a reach card from an egress card and the scope buttons never render.

A3-R5 extends the pin set again with the reviewer's PRIVATE recommendation triple
(`a3_recommendation` / `a3_recommendation_reason` / `a3_recommendation_reviewer`).
These ride the SAME ASK_USER DispatchLogEntry -> ApprovalRequestEvent -> serializer
-> catalog wire path the decision_* fields use (user-render-only; never model-visible
-- the ADR-063 addendum-1 isolation). The wire-lock test below is the P3-class RED:
a field added to ApprovalRequestEvent without a matching serializer edit fails there
instead of reaching the frontend as undefined.
"""
import dataclasses
from pathlib import Path

import pytest

from server.engine_rebuild.stream_events import ApprovalRequestEvent
from server.engine_rebuild.tool_dispatcher import DispatchLogEntry


def test_log_entry_carries_decision_fields():
    fields = {f.name for f in dataclasses.fields(DispatchLogEntry)}
    assert {
        "decision_reason", "decision_resolved_path", "decision_never_auto",
        "decision_card_kind",
        # A3-R5: the reviewer's private recommendation rides the same ASK_USER log
        # entry the runner turns into the ApprovalRequestEvent (user-render-only).
        "a3_recommendation", "a3_recommendation_reason", "a3_recommendation_reviewer",
    } <= fields


def test_event_carries_decision_fields_with_safe_defaults():
    ev = ApprovalRequestEvent(
        session_id="s", tool_use_id="t1", tool_name="file_write", input={"path": "x"},
    )
    # New fields default benign so every existing constructor call keeps working.
    assert ev.decision_reason == ""
    assert ev.decision_resolved_path is None
    assert ev.decision_never_auto is False
    assert ev.decision_card_kind == ""
    # A3-R5: the recommendation triple defaults to "no recommendation" so a card
    # with no reviewer read renders exactly as it did before R5.
    assert ev.a3_recommendation == ""
    assert ev.a3_recommendation_reason == ""
    assert ev.a3_recommendation_reviewer == ""


def test_event_serialises_decision_fields():
    ev = ApprovalRequestEvent(
        session_id="s", tool_use_id="t1", tool_name="file_delete", input={"path": "x"},
        decision_reason="write target lies inside session root -- defer to user",
        decision_resolved_path="/w/x.py", decision_never_auto=True,
        decision_card_kind="reach",
        a3_recommendation="card",
        a3_recommendation_reason="writes outside the task's stated scope",
        a3_recommendation_reviewer="Judge-opus",
    )
    d = dataclasses.asdict(ev)
    assert d["decision_never_auto"] is True
    assert d["decision_resolved_path"] == "/w/x.py"
    assert d["decision_card_kind"] == "reach"
    assert d["a3_recommendation"] == "card"
    assert d["a3_recommendation_reason"] == "writes outside the task's stated scope"
    assert d["a3_recommendation_reviewer"] == "Judge-opus"


def test_wire_serializer_carries_every_event_field():
    """The hand-picked dict in sse_format._serialize_payload is the layer that
    silently dropped the decision_* fields the first time (fixed 02502b6c).
    Lock it structurally: the wire dict's keys must EQUAL the dataclass fields,
    so a field added to (or removed from) ApprovalRequestEvent without a
    matching serializer edit fails here instead of reaching the frontend as
    undefined. (P3 Spec + CQ convergent recommendation.) A3-R5 adds the
    recommendation triple to the event -> this set-equality is the wire-lock RED
    that stays red until the serializer threads all three."""
    from server.engine_rebuild.sse_format import _serialize_payload

    ev = ApprovalRequestEvent(
        session_id="s", tool_use_id="t1", tool_name="file_write", input={"path": "x"},
        decision_reason="r", decision_resolved_path="/w/x.py", decision_never_auto=True,
        decision_card_kind="egress",
        a3_recommendation="allow",
        a3_recommendation_reason="nothing here warrants extra friction",
        a3_recommendation_reviewer="Judge-sonnet",
    )
    wire = _serialize_payload(ev)
    field_names = {f.name for f in dataclasses.fields(ApprovalRequestEvent)}
    assert set(wire) == field_names
    assert wire["decision_reason"] == "r"
    assert wire["decision_resolved_path"] == "/w/x.py"
    assert wire["decision_never_auto"] is True
    assert wire["decision_card_kind"] == "egress"
    assert wire["a3_recommendation"] == "allow"
    assert wire["a3_recommendation_reason"] == "nothing here warrants extra friction"
    assert wire["a3_recommendation_reviewer"] == "Judge-sonnet"


def test_catalog_schema_lists_card_kind():
    """The event-catalog payload schema is a NAMED payload layer (P3): a field
    present on the dataclass + serializer but absent from the schema is a
    silent drift. Assert the schema advertises decision_card_kind + the A3-R5
    recommendation triple."""
    from server.engine_rebuild.sse_event_catalog import WireEventCatalog

    manifest = WireEventCatalog.json_schema()
    approval = next(e for e in manifest["events"] if e["name"] == "approval_request")
    props = approval["payload_schema"]["properties"]
    assert "decision_card_kind" in props
    assert "a3_recommendation" in props
    assert "a3_recommendation_reason" in props
    assert "a3_recommendation_reviewer" in props


# ---------------------------------------------------------------------------
# T3 ORIGIN tests: card_kind has TWO reach origins + ONE egress origin.
# The gate stamps the effects/shell reach origin + the egress origin (the
# behavioral tests just below); permission_engine._validate_path stamps the
# FILE-TOOL reach origin (the live path -- covered by the dispatcher-level test
# and the AST count tripwire at the end of this file). reach card -> "reach";
# egress card -> "egress"; everything else -> "".
# (Corrected 2026-07-20, T1-e1-R2: the original "gate.py is the SINGLE writer"
# premise was wrong for the file-tool half; the live smoke found the file-tool
# reach card surfacing with an empty card_kind because the gate's axis-1
# passthrough forwards the engine's already-never_auto decision untouched.)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh_grant_store():
    from server.engine_rebuild.confinement import grant_singleton
    grant_singleton._reset_for_tests()
    yield
    grant_singleton._reset_for_tests()


def _gate_enforce(root, pre, eset, **kw):
    from server.engine_rebuild.confinement.gate import enforce
    return enforce(
        pre, eset,
        session_id=kw.get("session_id", "s"),
        workspace_root=str(Path(root).resolve()),
        pointed=kw.get("pointed", frozenset()),
        egress_policy=kw.get("egress_policy"),
        fetch_url=kw.get("fetch_url"),
    )


def _make_effect_set(tool, *effects, incomplete=False):
    from server.engine_rebuild.confinement.effects import EffectSet
    return EffectSet(tool, tuple(effects), (), (), incomplete, ())


class _StubEgress:
    # e1s-R3 [B]: the gate now PEEKS with verdict(url, session_id, consume=False) and
    # MINTS a once-grant (grant_host) on a pointed host. This card-stamp test exercises
    # only the novel->egress-card path (no pointing), but the stub must accept the new
    # verdict signature; grant_host is added to match the real EgressPolicy interface.
    def __init__(self, verdict):
        self._v = verdict

    def verdict(self, url, session_id=None, consume=True):
        return self._v

    def grant_host(self, host, *, session_id=None, scope="project"):
        pass


def test_gate_reach_card_stamps_reach_and_resolved_path(tmp_path):
    from server.engine_rebuild.permission_engine import PermissionDecision, PermissionTier
    from server.engine_rebuild.confinement.effects import Effect

    ws = tmp_path / "ws"
    ws.mkdir()
    outside = str((tmp_path / "away" / "x.py"))
    pre = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="pre")
    out = _gate_enforce(ws, pre, _make_effect_set("file_write", Effect(outside, "WRITE", "param")))
    assert out.card_kind == "reach"
    assert out.resolved_path == outside  # the grant target the accept-branch consumes


def test_gate_egress_card_stamps_egress_and_host(tmp_path):
    from server.engine_rebuild.permission_engine import PermissionDecision, PermissionTier

    ws = tmp_path / "ws"
    ws.mkdir()
    pre = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="pre")
    out = _gate_enforce(
        ws, pre, _make_effect_set("web_fetch"),
        egress_policy=_StubEgress("novel"), fetch_url="https://evil.example.com/x",
    )
    assert out.card_kind == "egress"
    assert out.resolved_path == "evil.example.com"  # host is the grant target


def test_gate_clean_pass_has_empty_card_kind(tmp_path):
    from server.engine_rebuild.permission_engine import PermissionDecision, PermissionTier
    from server.engine_rebuild.confinement.effects import Effect

    ws = tmp_path / "ws"
    ws.mkdir()
    inroot = str(ws / "main.py")
    pre = PermissionDecision(tier=PermissionTier.ASK_USER, reason="in-root write")
    out = _gate_enforce(ws, pre, _make_effect_set("file_write", Effect(inroot, "WRITE", "param")))
    assert out is pre  # unchanged; the default card_kind ("") rides through
    assert out.card_kind == ""


# ---------------------------------------------------------------------------
# T1-e1-R2 T1: the LIVE-PATH reach-card origin test (the test the suite lacked).
#
# The 2026-07-20 live smoke found the agent-initiated out-of-workspace ungranted
# write surfacing with data-card-kind="" and ZERO scope buttons. Root cause: the
# engine's `_validate_path` never_auto reach branch returns the decision WITHOUT
# card_kind, and `gate.enforce`'s axis-1 passthrough (correctly) forwards that
# higher-layer never_auto decision untouched -- so the gate's own reach stamp
# never runs for the FILE-TOOL half. The gate-only tests above pass while the
# LIVE path is broken, because they exercise the gate in isolation and never
# drive an already-never_auto pre_decision through it.
#
# This test drives the REAL `dispatch_tool_use` pipeline end-to-end
# (check_permission -> gate.enforce -> apply_yolo -> DispatchLogEntry -- the exact
# chain that produces the SSE decision_card_kind the DOM reads) and asserts the
# surfaced ASK_USER log carries card_kind="reach" + the offending resolved path.
# It FAILS against HEAD (the live gap) and GREENs once the engine origin is
# stamped (T2). This is the regression tripwire the smoke's routing note asked
# for: it exercises the file-tool origin the gate-only suite structurally cannot.
# ---------------------------------------------------------------------------


def test_live_dispatch_reach_card_stamps_card_kind_and_path(tmp_path):
    import asyncio

    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
    from server.engine_rebuild.stream_events import ToolUseBlock
    from server.engine_rebuild.tool_base import ToolContext
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    from server.engine_rebuild.tools.file_write import FileWriteTool

    ws = tmp_path / "ws"
    ws.mkdir()
    # A sibling of the workspace root -> genuinely out-of-root. The agent picked
    # it (no user-pointed text), and no prior grant exists (fresh store) -> the
    # agent-initiated ungranted reach branch is the one exercised.
    outside = str(tmp_path / "away" / "agent-chosen.txt")
    expected_resolved = str(Path(outside).resolve())  # the exact transform _validate_path applies

    tool = FileWriteTool()
    registry = {tool.name: tool}
    # allowed_tool_ids MUST stay empty: an allowlisted tool short-circuits to
    # SAFE_AUTO and never reaches _validate_path. yolo off + empty user_turn_text
    # so neither the yolo promotion nor the user-pointed carve-out fires.
    perm = PermissionEngine(SessionPermConfig(working_dir=str(ws), yolo_mode=False))
    ctx = ToolContext(session_id="t1e1-r2-live", agent_id="a", working_dir=str(ws))
    call = ToolUseBlock(
        tool_use_id="tu-reach-1", name="file_write",
        input={"path": outside, "content": "x"},
    )

    block, log = asyncio.run(dispatch_tool_use(call, ctx, registry, perm))

    # Pipeline stopped at the ASK_USER reach card -- the write never executed
    # (default session mode = 'code', which cards the EDIT tier).
    assert block.is_error
    assert log.error_reason == "permission_ask_user"
    # T1-e1s / ADR-058 FLIP: the reach card is NO LONGER never_auto (it is a plain
    # ASK_USER reach card so bypass can auto-proceed it); card_kind + resolved_path
    # still ride so the scope buttons render in the carding modes.
    assert log.decision_never_auto is False
    assert log.decision_card_kind == "reach"
    assert log.decision_resolved_path == expected_resolved


def test_live_dispatch_web_fetch_novel_host_cards_egress(tmp_path, monkeypatch):
    # T1-e1s T3 LIVE WIRING tripwire: the dispatcher must thread egress_policy +
    # fetch_url into the gate for web_fetch, so a MODEL-INITIATED novel host surfaces
    # a card_kind="egress" ASK_USER card (the gate-only tests use a stub and never
    # prove the dispatcher wiring). Default session mode 'code' cards the NET_EGRESS
    # tier. never_auto is False (the T1 flip) so bypass would auto-proceed instead.
    import asyncio

    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
    from server.engine_rebuild.stream_events import ToolUseBlock
    from server.engine_rebuild.tool_base import ToolContext
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    from server.engine_rebuild.tools.web_fetch import WebFetchTool
    from server.engine_rebuild.confinement.egress import EgressPolicy

    ws = tmp_path / "ws"
    ws.mkdir()
    # loopback-only seed -> a public host verdicts 'novel'.
    policy = EgressPolicy(provider_hosts=frozenset(), grant_file=tmp_path / "hg.json")
    monkeypatch.setattr(
        "server.engine_rebuild.tools.web_fetch._get_egress_policy", lambda: policy
    )

    tool = WebFetchTool()
    registry = {tool.name: tool}
    # empty user_turn_text -> nothing pointed -> the model-initiated novel host cards.
    perm = PermissionEngine(SessionPermConfig(working_dir=str(ws)))
    ctx = ToolContext(session_id="e1s-egress-live", agent_id="a", working_dir=str(ws))
    call = ToolUseBlock(
        tool_use_id="tu-egress-1", name="web_fetch",
        input={"url": "https://evil.example.com/x"},
    )

    block, log = asyncio.run(dispatch_tool_use(call, ctx, registry, perm))

    assert block.is_error and log.error_reason == "permission_ask_user"
    assert log.decision_card_kind == "egress"
    assert log.decision_never_auto is False
    assert log.decision_resolved_path == "evil.example.com"


def test_live_dispatch_egress_card_reaches_a3_in_advisory_band(tmp_path, monkeypatch):
    # A3 band fix tripwire (LA-caught 2026-07-24; live audit showed
    # a3_consult_status "not_in_band" on egress cards): review() must receive the
    # GATE-composed decision as its PRE, so a gate-born egress ASK_USER card in a
    # carding mode classifies into the ADVISORY band. Passing the pre-GATE
    # decision (web_fetch's native SAFE_AUTO) makes the band read
    # SAFE_AUTO->ASK_USER = outside both bands, silently skipping the reviewer on
    # every egress card regardless of sensitivity. Mutation check: revert the
    # dispatcher's review() pre argument to pre_yolo and this test FAILS.
    import asyncio
    from server.engine_rebuild.permission_engine import (
        PermissionEngine, SessionPermConfig, PermissionTier,
    )
    from server.engine_rebuild.stream_events import ToolUseBlock
    from server.engine_rebuild.tool_base import ToolContext
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    from server.engine_rebuild.tools.web_fetch import WebFetchTool
    from server.engine_rebuild.confinement.egress import EgressPolicy
    from server.engine_rebuild.confinement import a3_overseer
    from server.engine_rebuild.confinement.a3_verdict_application import (
        A3ReviewResult, _advisory_band,
    )

    ws = tmp_path / "ws"
    ws.mkdir()
    policy = EgressPolicy(provider_hosts=frozenset(), grant_file=tmp_path / "hg.json")
    monkeypatch.setattr(
        "server.engine_rebuild.tools.web_fetch._get_egress_policy", lambda: policy
    )

    captured = {}

    async def _capture_review(effect_set, pre_decision, final_decision, **kwargs):
        captured["pre"] = pre_decision
        captured["final"] = final_decision
        return A3ReviewResult(final_decision, None, None, consulted=False)

    monkeypatch.setattr(a3_overseer, "review", _capture_review)

    tool = WebFetchTool()
    registry = {tool.name: tool}
    perm = PermissionEngine(SessionPermConfig(working_dir=str(ws)))
    ctx = ToolContext(session_id="e1s-egress-band", agent_id="a", working_dir=str(ws))
    call = ToolUseBlock(
        tool_use_id="tu-egress-band-1", name="web_fetch",
        input={"url": "https://evil.example.com/x"},
    )

    asyncio.run(dispatch_tool_use(call, ctx, registry, perm))

    # The PRE handed to A3 is the GATE-composed card (ASK_USER), so the pair
    # classifies into the advisory band -- the reviewer is consulted on egress
    # cards instead of silently skipping them as not_in_band.
    assert captured["pre"].tier is PermissionTier.ASK_USER
    assert captured["pre"].never_auto is False
    assert _advisory_band(captured["pre"], captured["final"]) is True


def test_live_dispatch_web_fetch_user_pointed_host_still_cards(tmp_path, monkeypatch):
    # webreach D2 (the LA 2026-11-14 13:58, Claude Code parity) REVERSES T1-e1s T3
    # (was ..._user_pointed_host_no_egress_card): the SAME novel host, named in the
    # user's own turn text, still cards in the default manual mode ('code'). Pointing
    # no longer skips the card; auto and bypass run it with no question
    # (tests/test_webreach_modes.py).
    import asyncio

    from server.engine_rebuild.permission_engine import PermissionEngine, SessionPermConfig
    from server.engine_rebuild.stream_events import ToolUseBlock
    from server.engine_rebuild.tool_base import ToolContext
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    from server.engine_rebuild.tools.web_fetch import WebFetchTool
    from server.engine_rebuild.confinement.egress import EgressPolicy

    ws = tmp_path / "ws"
    ws.mkdir()
    policy = EgressPolicy(provider_hosts=frozenset(), grant_file=tmp_path / "hg.json")
    monkeypatch.setattr(
        "server.engine_rebuild.tools.web_fetch._get_egress_policy", lambda: policy
    )
    # the SSRF resolve + client are trapped so the fetch cannot reach the network; we
    # only care that permission did NOT card (the tool would then run, mocked below).
    monkeypatch.setattr(
        "server.engine_rebuild.utils.ssrf_guard._resolve_host", lambda host: "93.184.216.34"
    )

    def _handler(request):  # noqa: ANN001, ARG001
        import httpx
        return httpx.Response(200, headers={"content-type": "text/plain"}, text="ok")

    import httpx
    mock_client = httpx.Client(transport=httpx.MockTransport(_handler), follow_redirects=False)
    monkeypatch.setattr(
        "server.engine_rebuild.tools.web_fetch._build_client", lambda: mock_client
    )

    tool = WebFetchTool()
    registry = {tool.name: tool}
    perm = PermissionEngine(SessionPermConfig(
        working_dir=str(ws), user_turn_text="please read https://evil.example.com/x"))
    ctx = ToolContext(session_id="e1s-egress-pointed", agent_id="a", working_dir=str(ws))
    call = ToolUseBlock(
        tool_use_id="tu-egress-2", name="web_fetch",
        input={"url": "https://evil.example.com/x"},
    )

    block, log = asyncio.run(dispatch_tool_use(call, ctx, registry, perm))

    # The card shows; nothing ran.
    assert log.error_reason == "permission_ask_user"
    assert log.decision_card_kind == "egress"
    assert log.decision_resolved_path == "evil.example.com"


# ---------------------------------------------------------------------------
# T1-e1-R2 T3 ORIGIN tripwire (structural): card_kind has EXACTLY TWO reach
# origins + ONE egress origin, tree-wide -- no more, no fewer.
#
# The e1 premise ("gate.py is the SINGLE writer of card_kind") was wrong for the
# file-tool half: an agent-initiated out-of-workspace write is carded by
# permission_engine._validate_path (never_auto), which gate.enforce forwards
# untouched via its axis-1 passthrough -- so the ENGINE must stamp that origin
# itself. The system therefore has TWO legitimate card_kind="reach" origins (the
# engine file-tool branch + the gate effects/shell branch) and ONE
# card_kind="egress" origin (the gate). This AST tripwire enumerates every
# PermissionDecision(card_kind=...) construction in the shipping tree (server/)
# and FAILS if a THIRD origin appears OR if either known origin loses its stamp.
# It is deliberately assignment-site-precise: it matches PermissionDecision(...)
# constructions only, so the unrelated decision_card_kind payload pins and the
# _apply_grant_on_accept card_kind PARAMETER never register as origins.
# ---------------------------------------------------------------------------


def _permission_decision_card_kind_origins():
    """Enumerate every PermissionDecision(...) construction in the shipping tree
    that passes a non-empty card_kind. Returns (origins, nonconstant) where
    origins is a list of (relpath, value) for constant string card_kind values
    and nonconstant is a list of (relpath, lineno) for any card_kind whose value
    is not a string constant (an unaudited origin shape)."""
    import ast
    import warnings

    root = Path(__file__).resolve().parent.parent
    origins = []
    nonconstant = []
    for py in sorted((root / "server").rglob("*.py")):
        try:
            src = py.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            src = py.read_text(encoding="latin-1")  # ASCII card_kind values survive
        # Suppress SyntaxWarnings from unrelated pre-existing latent escapes in
        # OTHER files (e.g. the dormant Stable engine) that this whole-tree scan
        # merely surfaces -- they are not this tripwire's concern.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(src)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            is_pd = (
                (isinstance(func, ast.Name) and func.id == "PermissionDecision")
                or (isinstance(func, ast.Attribute) and func.attr == "PermissionDecision")
            )
            if not is_pd:
                continue
            for kw in node.keywords:
                if kw.arg != "card_kind":
                    continue
                v = kw.value
                if isinstance(v, ast.Constant) and isinstance(v.value, str):
                    if v.value:  # an explicit empty-string default is a no-op, not an origin
                        origins.append((str(py.relative_to(root)), v.value))
                else:
                    nonconstant.append(
                        (str(py.relative_to(root)), getattr(v, "lineno", node.lineno))
                    )
    return origins, nonconstant


@pytest.mark.gate
def test_card_kind_has_exactly_two_reach_and_one_egress_origin():
    origins, nonconstant = _permission_decision_card_kind_origins()

    assert nonconstant == [], (
        "a PermissionDecision(card_kind=...) was constructed with a non-constant "
        f"card_kind -- an unaudited card origin shape: {nonconstant}"
    )

    reach = sorted(f for f, v in origins if v == "reach")
    egress = sorted(f for f, v in origins if v == "egress")
    other = sorted((f, v) for f, v in origins if v not in ("reach", "egress", "web_search"))
    assert other == [], (
        f"card_kind may only be 'reach', 'egress' or 'web_search'; found: {other}"
    )
    # ONE web_search origin (webfinish H1): the search card in web_search_delegate.
    assert sorted(f for f, v in origins if v == "web_search") == [
        str(Path("server") / "engine_rebuild" / "web_search_delegate.py")]

    engine = str(Path("server") / "engine_rebuild" / "permission_engine.py")
    gate = str(Path("server") / "engine_rebuild" / "confinement" / "gate.py")
    # TWO reach origins: the engine file-tool branch AND the gate effects/shell branch.
    assert reach == sorted([engine, gate]), (
        "card_kind='reach' must have EXACTLY two origins -- the engine file-tool "
        f"branch ({engine}) + the gate effects/shell branch ({gate}); found: {reach}"
    )
    # ONE egress origin: the gate.
    assert egress == [gate], (
        f"card_kind='egress' must have EXACTLY one origin -- the gate ({gate}); found: {egress}"
    )
