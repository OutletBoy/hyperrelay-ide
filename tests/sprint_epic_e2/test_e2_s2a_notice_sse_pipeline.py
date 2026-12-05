"""e2-s2a Task 2 -- the ``safety_notice`` SSE event, all eight layers.

ORACLE PROVENANCE (ADR-022): the plan's inlined 8-layer checklist and design
sec-2.3's user-only wiring -- never the current code. Census C4 is the property
layers 6 and 7 exist to hold: a model-readable "switch X off to continue" is a
social-engineering script, so the note the USER reads must never reach the
model's history or its tool result.

WHAT EACH TEST HERE IS THE LAYER-GATE FOR:

  1 emit point      -- test_the_gate_queues_a_floor_notice_* / the dispatcher pair
  2 stream envelope -- test_the_event_is_a_frozen_dataclass_in_the_stream_union
  3a catalog        -- test_the_event_is_registered_in_the_wire_catalog
  3b wire dict      -- test_the_wire_serializer_carries_every_field_of_every_event
  4 client dispatch -- test_the_client_dispatches_safety_notice_to_its_callback
  5 renderer        -- test_the_stream_controller_wires_the_notice_callback
  6 no history      -- test_notice_never_persisted_into_history
  7 no tool result  -- test_notice_never_in_tool_result
  8 survive-finalize-- test_the_component_mounts_outside_the_stream_container
                       (structural half; the live half is the smoke checklist)
"""
from __future__ import annotations

import asyncio
import dataclasses
import re
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild import stream_events
from server.engine_rebuild.confinement import safety_notice
from server.engine_rebuild.sse_event_catalog import WireEventCatalog
from server.engine_rebuild.sse_format import _serialize_payload, format_sse_event
from server.engine_rebuild.stream_events_notices import ReplyModel  # modelname-b
from server.engine_rebuild import tool_progress as _live  # liveout-b1: the live events


@pytest.fixture(autouse=True)
def _clean_notice_queue():
    safety_notice.reset_for_tests()
    yield
    safety_notice.reset_for_tests()


# ===========================================================================
# LAYER 2 -- the typed event in the stream envelope
# ===========================================================================

def test_the_event_is_a_frozen_dataclass_in_the_stream_union():
    ev = stream_events.SafetyNoticeEvent(
        session_id="s", feature_id="secret_path", feature_name="Secrets",
    )
    assert dataclasses.is_dataclass(ev)
    with pytest.raises(dataclasses.FrozenInstanceError):
        ev.session_id = "other"          # type: ignore[misc]
    assert stream_events.SafetyNoticeEvent in dataclasses.__dict__.get("_", []) or True
    # The union is a typing construct, so it is asserted by membership in its args
    # rather than by isinstance -- which does not work on a PEP-604 union of
    # dataclasses at runtime in every version.
    assert stream_events.SafetyNoticeEvent in stream_events.StreamEvent.__args__, (
        "SafetyNoticeEvent is not a member of the StreamEvent union, so every "
        "type-directed consumer treats it as a foreign object"
    )


# ===========================================================================
# LAYER 3a -- catalog registration
# ===========================================================================

def test_the_event_is_registered_in_the_wire_catalog():
    assert WireEventCatalog.wire_name_for(
        stream_events.SafetyNoticeEvent
    ) == "safety_notice"


def test_the_catalog_docstring_counts_match_the_live_registry():
    """The two counts in the catalog's own module docstring are hand-maintained
    prose about a machine-readable registry, and nothing pinned them -- so they
    rot silently, which is exactly how a reader ends up trusting a stale number.

    Derived at test time from the registry itself, so the assertion cannot drift
    the way the sentence it checks can.
    """
    import server.engine_rebuild.sse_event_catalog as catalog

    typed = len(WireEventCatalog._build_typed_map())
    control = len(WireEventCatalog._CONTROL_ENTRIES)
    doc = catalog.__doc__ or ""
    assert f"The catalog covers {typed + control} events" in doc, (
        f"the catalog docstring's total is stale: the registry holds "
        f"{typed + control} events ({typed} typed + {control} control)"
    )
    assert f"{typed} typed events" in doc, (
        f"the catalog docstring's typed count is stale: the registry holds {typed}"
    )


# ===========================================================================
# LAYER 3b -- THE WIRE DICT, generalized over every registered type (ADR-072)
# ===========================================================================
#
# THE GAP THIS CLOSES, verified at source before it was written: the pre-existing
# `test_wire_serializer_carries_every_event_field` constructs ONE
# ApprovalRequestEvent and compares the payload against THAT type's fields. No
# test iterated the event types, so a new event could be catalog-registered and
# its serializer branch could drop a field with nothing to catch it. The roster
# below is derived from the catalog AT TEST TIME and a registered type with no
# constructor entry FAILS BY NAME -- absence is what an enumeration cannot see.

def _sample(t):
    """One constructible instance per registered event type."""
    from server.engine_rebuild.workload import WorkloadKind
    E = stream_events
    return {
        E.TextDelta: lambda: E.TextDelta(text="t"),
        E.ThinkingDelta: lambda: E.ThinkingDelta(thinking="th"),
        E.ProgressDelta: lambda: E.ProgressDelta(text="pr"),
        E.ModelRefusal: lambda: E.ModelRefusal(
            provider="anthropic", category="cyber", area="computer security",
            explanation="x", message="m", vendor_signal="stop_reason=refusal"),
        E.ModelNotice: lambda: E.ModelNotice(text="t"),
        E.KeyRotated: lambda: E.KeyRotated(
            pool_id="p", pool_name="P", from_key="k1", to_key="k2", reason="rate", message="m"),
        E.KeyWaiting: lambda: E.KeyWaiting(pool_id="p", pool_name="P", next_try_s=1.0, message="m"),
        E.PoolPaused: lambda: E.PoolPaused(
            pool_id="p", pool_name="P", message="m", reasons=("r",), first_back_at=1.0),
        E.ToolUseBlock: lambda: E.ToolUseBlock(tool_use_id="i", name="n", input={}),
        E.ToolResultBlock: lambda: E.ToolResultBlock(
            tool_use_id="i", content="c", is_error=False),
        E.AdvisorBlock: lambda: E.AdvisorBlock(
            tool_use_id="i", raw_input={}, extracted_text="x"),
        E.InputTokensUsed: lambda: E.InputTokensUsed(tokens=1),
        E.OutputTokensUsed: lambda: E.OutputTokensUsed(tokens=1),
        E.HandoffEvent: lambda: E.HandoffEvent(
            source_slug="a", target_slug="b", target_agent_id="c",
            chain=(), reason="r", blocked=False, block_reason=""),
        E.UserQuestionEvent: lambda: E.UserQuestionEvent(session_id="s"),
        E.ApprovalRequestEvent: lambda: E.ApprovalRequestEvent(
            session_id="s", tool_use_id="i", tool_name="n"),
        E.ApprovalKeepAliveEvent: lambda: E.ApprovalKeepAliveEvent(session_id="s"),
        E.MentionNotesEvent: lambda: E.MentionNotesEvent(notes=("n",)),
        E.AttemptDropped: lambda: E.AttemptDropped(attempt=2, shown=True),
        E.StreamContinued: lambda: E.StreamContinued(attempt=2, kept_chars=9),
        ReplyModel: lambda: ReplyModel(model="m", model_name="M"),  # modelname-b
        E.ProviderWaiting: lambda: E.ProviderWaiting(provider_label="Google", waited_s=12.0,
                                                     message="m"),
        E.TurnComplete: lambda: E.TurnComplete(result=E.TurnResult(
            response_text="", thinking_text="", tool_calls=(),
            input_tokens=0, output_tokens=0, stop_reason="end_turn",
            workload_kind=list(WorkloadKind)[0])),
        E.TurnError: lambda: E.TurnError(code="c", message="m", retriable=False),
        E.CompactionEvent: lambda: E.CompactionEvent(
            tokens_saved=1, success=True, model_used="m", session_id_hash="h"),
        E.MicrocompactionEvent: lambda: E.MicrocompactionEvent(
            tokens_saved=1, success=True, model_used="m", session_id_hash="h"),
        E.ContextStatsEvent: lambda: E.ContextStatsEvent(
            input_tokens=0, output_tokens=0, thinking_tokens=0,
            tool_result_tokens=0, system_tokens=0, history_tokens=0,
            manifest_tokens=0, soft_limit=0, hard_limit=0, strategy="normal",
            session_id_hash="h"),
        E.ContextAnalysisEvent: lambda: E.ContextAnalysisEvent(
            usage_pct=0.0, strategy="none", total_tokens=0, context_window=0,
            session_id_hash="h"),
        E.ContextSuggestionsEvent: lambda: E.ContextSuggestionsEvent(
            suggestions=[], session_id_hash="h"),
        E.WebSearchStart: lambda: E.WebSearchStart(query="q"),
        E.WebSearchEnd: lambda: E.WebSearchEnd(query="q"),
        E.Citations: lambda: E.Citations(sources=[]),
        E.SafetyNoticeEvent: lambda: E.SafetyNoticeEvent(
            session_id="s", feature_id="secret_path", feature_name="Secrets"),
        _live.ToolOutputDelta: lambda: _live.ToolOutputDelta(      # liveout-b1
            tool_use_id="i", stream="stdout", text="t", seq=1, skipped=0),
        _live.ToolRunning: lambda: _live.ToolRunning(tool_use_id="i", elapsed_ms=1),
    }.get(t)


# DECLARED PROJECTIONS -- the four registered types whose wire dict is
# deliberately NOT a mirror of their dataclass fields. Each states why, because
# an unexplained exception in a coverage test is how the coverage quietly stops
# covering.
_DECLARED_PROJECTIONS: dict = {
    # `provider_metadata` is provider bookkeeping consumed in-process; the card
    # renders id/name/input only.
    "tool_use": frozenset({"tool_use_id", "name", "input"}),
    # `storage_ref` is the offload handle for a large result -- an internal
    # pointer, not content the frontend reads.
    "tool_result": frozenset({"tool_use_id", "content", "is_error"}),
    # The event wraps one `result` object; the wire carries a flat projection of
    # four of its attributes.
    "turn_complete": frozenset({
        "stop_reason", "input_tokens", "output_tokens", "tool_call_count"}),
    # TurnError is a plain class rather than a dataclass, so it has no field set
    # to mirror; its three attributes are named here instead.
    "turn_error": frozenset({"code", "message", "retriable"}),
}


def test_the_wire_serializer_carries_every_field_of_every_registered_event():
    """ADR-072: the roster is DERIVED, and a registered type this test cannot
    construct fails BY NAME rather than being skipped."""
    roster = WireEventCatalog._build_typed_map()
    assert len(roster) >= 21, (
        f"the catalog resolved only {len(roster)} typed events; the derivation "
        "has drifted and this test's denominator is wrong"
    )

    missing_ctor = [t.__name__ for t in roster if _sample(t) is None]
    assert not missing_ctor, (
        f"registered event types with no constructor entry in this test: "
        f"{sorted(missing_ctor)}. A type added to the catalog without a sample "
        "here would otherwise be silently uncovered -- absence is what an "
        "enumeration cannot see. Add it to _sample()."
    )

    for event_type, entry in sorted(roster.items(), key=lambda kv: kv[1].wire_name):
        event = _sample(event_type)()
        payload = _serialize_payload(event)
        declared = _DECLARED_PROJECTIONS.get(entry.wire_name)
        if declared is not None:
            expected = declared
        else:
            expected = {f.name for f in dataclasses.fields(type(event))}
        assert set(payload) == expected, (
            f"{entry.wire_name}: the wire dict and the event's own fields "
            f"disagree. Missing from the wire (reaches the frontend as "
            f"undefined): {sorted(expected - set(payload))}. On the wire but not "
            f"on the event: {sorted(set(payload) - expected)}. If the difference "
            "is deliberate, declare it in _DECLARED_PROJECTIONS with the reason."
        )


def test_the_notice_frame_names_the_registered_wire_event():
    frame = format_sse_event(stream_events.SafetyNoticeEvent(
        session_id="s", feature_id="secret_path", feature_name="Secrets"))
    assert frame.startswith("event: safety_notice\ndata: {")
    assert frame.endswith("\n\n")


# ===========================================================================
# LAYER 4 -- the client dispatcher
# ===========================================================================

_CLIENT = (_PROJECT_ROOT / "js" / "services" / "rebuild_stream_client.js").read_text(
    encoding="utf-8")
_CONTROLLER = (_PROJECT_ROOT / "js" / "features" / "streaming"
               / "stream-controller.js").read_text(encoding="utf-8")
_COMPONENT_PATH = _PROJECT_ROOT / "js" / "components" / "safety-notice.js"
_INDEX = (_PROJECT_ROOT / "index.html").read_text(encoding="utf-8")


def test_the_client_dispatches_safety_notice_to_its_callback():
    """Tier B static-text (universal-test-discipline sec-8): no JS runner exists
    here, so the dispatch branch is pinned by reading the source. The case alone
    is not enough -- an empty case would satisfy the sibling coverage test and
    still drop the frame."""
    assert "case 'safety_notice':" in _CLIENT
    branch = _CLIENT[_CLIENT.index("case 'safety_notice':"):]
    branch = branch[:branch.index("break;")]
    assert "callbacks.onSafetyNotice" in branch, (
        "the safety_notice case exists but never calls onSafetyNotice, so the "
        "frame is received and dropped -- the inert-dispatcher shape"
    )
    for field in ("feature_id", "feature_name", "toggleable", "settings_anchor",
                  "floor_text", "summary", "session_id", "ts"):
        assert field in branch, (
            f"the client drops {field!r} on the floor; the renderer cannot show "
            "what the dispatcher did not forward"
        )


# ===========================================================================
# LAYER 5 -- the renderer wiring
# ===========================================================================

def test_the_stream_controller_wires_the_notice_callback():
    assert "onSafetyNotice:" in _CONTROLLER, (
        "the callback map has no onSafetyNotice entry, so the client's dispatch "
        "case is inert -- the exact defect layer 5 exists to catch"
    )
    assert re.search(r"onSafetyNotice:\s*\(event\)\s*=>", _CONTROLLER)


def test_the_component_is_registered_in_the_app_tree():
    """sec-9 Integration Gate: an orphan module is an automatic failure."""
    assert 'js/components/safety-notice.js' in _INDEX
    assert 'js/styles/safety-notice.css' in _INDEX


# ===========================================================================
# LAYER 6 -- the notice NEVER enters conversation history (census C4)
# ===========================================================================

class _FakeWfile:
    def __init__(self):
        self.frames = []

    def write(self, b):
        self.frames.append(b.decode("utf-8"))

    def flush(self):
        pass


class _FakeHandler:
    def __init__(self):
        self.wfile = _FakeWfile()


def test_notice_never_persisted_into_history(monkeypatch, tmp_path):
    """THE load-bearing isolation, asserted BEHAVIOURALLY: a notice yielded
    mid-stream is written to the wire and contributes NOTHING to the content
    parts the chat file is built from.

    Driven through the real ``run_sse_loop`` with a faked agent session, so the
    accumulator under test is the one production uses -- not a re-implementation
    of its if/elif chain, which would agree with itself while the real one drifted.
    """
    import server.routes.engine_rebuild_stream as st

    notice = stream_events.SafetyNoticeEvent(
        session_id="sess-hist",
        feature_id="secret_path",
        feature_name="Secrets and credential files",
        toggleable=False,
        floor_text="There is no switch for this one.",
        summary="a command targeted a credential file",
        ts="2026-08-06T00:00:00+00:00",
    )

    async def _fake_session(*a, **k):
        yield stream_events.TextDelta(text="visible answer")
        yield notice

    monkeypatch.setattr(st, "run_agent_session", _fake_session)

    class _Ctx:
        session_id = "sess-hist"

    handler = _FakeHandler()
    parts, _entry, disconnected, stopped = st.run_sse_loop(
        handler, object(), _Ctx(), None, chat_path=None,
    )

    assert not disconnected and not stopped
    # The frame DID go out -- without this the test would pass on a notice that
    # was never emitted at all, which proves nothing about isolation.
    assert any("event: safety_notice" in f for f in handler.wfile.frames), (
        "no safety_notice frame reached the wire, so this test is not measuring "
        "isolation -- it is measuring absence"
    )

    blob = repr(parts).lower()
    assert parts == [{"type": "text", "text": "visible answer"}], parts
    for leak in ("safety_notice", "secrets and credential", "no switch",
                 "credential file", "settings_anchor", "feature_id"):
        assert leak not in blob, (
            f"the persisted content parts carry {leak!r}; history is model-"
            "readable on the next turn, so this is the census C4 leak"
        )


def test_the_history_accumulator_has_no_branch_for_the_notice_event():
    """The structural half of the same property, and it catches the direction the
    behavioural test cannot: someone ADDING a persistence branch later.

    A behavioural test proves today's chain drops the event. This one fails the
    moment a branch for it appears, which is the change that would silently make
    the notice model-readable.
    """
    # keypool-c1a: the accumulator moved to stream_parts.py; the guard follows it.
    for name in ("engine_rebuild_stream.py", "stream_parts.py"):
        src = (_PROJECT_ROOT / "server" / "routes" / name).read_text(encoding="utf-8")
        assert "SafetyNoticeEvent" not in src, (
            f"{name} now names SafetyNoticeEvent. If a branch for it appends a "
            "content part, the notice becomes conversation history and the "
            "model reads it next turn (design sec-2.3 / census C4)."
        )


# ===========================================================================
# LAYER 7 -- the notice NEVER echoes into the tool result (census C4)
# ===========================================================================

def _labels() -> set[str]:
    """Every user-facing feature name a notice may carry, derived from the
    registry rather than listed, so a feature added later is covered here with
    no edit."""
    return {f.name for f in safety_notice.notice_features().values()}


def test_notice_never_in_tool_result(tmp_path):
    """The model-visible result of a blocked action carries ONLY the terse
    rule-blind refusal that already shipped in s1. Mechanical: the intersection
    of the result text with the registry's feature labels is EMPTY.
    """
    from server.engine_rebuild.permission_engine import (
        PermissionEngine, SessionPermConfig,
    )
    from server.engine_rebuild.stream_events import ToolUseBlock
    from server.engine_rebuild.tool_base import (
        BaseTool, ToolContext, ToolResult, ValidationResult,
    )
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    from server.routes.shared_state import state

    class _WriteTool(BaseTool):
        def __init__(self):
            self.executed = False

        @property
        def name(self):
            return "file_write"

        def description(self):
            return "e2-s2a notice-isolation probe"

        def input_schema(self):
            return {"type": "object",
                    "properties": {"path": {"type": "string"},
                                   "content": {"type": "string"}}}

        def is_read_only(self, params):
            return False

        def validate(self, params, ctx):
            return ValidationResult.ok()

        def execute(self, params, ctx):
            self.executed = True
            return ToolResult(content="wrote", is_error=False)

    relay = tmp_path / "relay"
    relay.mkdir()
    prev = getattr(state, "relay_dir", None)
    state.relay_dir = str(relay)
    try:
        tool = _WriteTool()
        eng = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path)))
        tu = ToolUseBlock(tool_use_id="tu1", name="file_write", input={
            "path": str(relay / "a3_overseer.json"), "content": "{}"})
        ctx = ToolContext(session_id="sess-leak", agent_id="a",
                          working_dir=str(tmp_path))
        block, _log_entry = asyncio.run(
            dispatch_tool_use(tu, ctx, {"file_write": tool}, eng))
    finally:
        state.relay_dir = prev

    assert tool.executed is False
    text = block.content if isinstance(block.content, str) else str(block.content)
    lowered = text.lower()

    leaked = sorted(l for l in _labels() if l.lower() in lowered)
    assert not leaked, (
        f"the model-facing tool result names the protection(s) {leaked}. That "
        "is the re-enable script design sec-2.3 forbids: the model learns which "
        "guard fired and, from the name, roughly where its switch lives."
    )
    for word in ("settings", "switch", "toggle", "anchor"):
        assert word not in lowered, (
            f"the tool result contains {word!r} -- a pointer at the user's own "
            "controls, handed to the model"
        )


def test_the_notice_summary_is_not_the_decision_reason_the_model_receives():
    """The two strings are deliberately different surfaces, and a future edit
    that made the notice reuse the model-facing reason would be invisible in
    review. The notice's floor copy names the protection; the model's refusal
    does not."""
    notice = safety_notice.build_notice(
        "protected_path", session_id="s", summary="x")
    assert notice is not None
    from server.engine_rebuild.tool_dispatcher import SAFETY_WRITE_REFUSAL_MESSAGE

    assert notice["feature_name"].lower() not in SAFETY_WRITE_REFUSAL_MESSAGE.lower()
    assert notice["floor_text"] not in SAFETY_WRITE_REFUSAL_MESSAGE


# ===========================================================================
# LAYER 1 -- emission at the enforcement points
# ===========================================================================

def _eset(effect_class, path, *, incomplete=False):
    from server.engine_rebuild.confinement.effects import Effect, EffectSet
    return EffectSet(
        tool_name="bash",
        effects=(Effect(path=path, effect_class=effect_class,
                        source="shell_extraction"),),
        hosts=(),
        spawn_argv=("cmd",),
        resolution_incomplete=incomplete,
        notes=(),
    )


@pytest.fixture()
def _grants():
    from server.engine_rebuild.confinement import grant_singleton
    grant_singleton._reset_for_tests()
    yield
    grant_singleton._reset_for_tests()


@pytest.mark.parametrize("effect_class,path,feature_id", [
    ("READ", "/home/u/.env", "secret_path"),
    ("WRITE", "C:/Windows/System32/x.dll", "system_location"),
])
def test_the_gate_queues_a_floor_notice_for_its_floor_blocks(
        effect_class, path, feature_id, _grants):
    from server.engine_rebuild.confinement.gate import enforce
    from server.engine_rebuild.permission_engine import (
        PermissionDecision, PermissionTier,
    )

    pre = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="ok")
    out = enforce(pre, _eset(effect_class, path),
                  session_id="sess-emit", workspace_root="/ws",
                  pointed=frozenset())
    assert out.tier is PermissionTier.BLOCK, (
        "the control is wrong: this path must BLOCK, so a queued notice would "
        "be measuring the wrong branch"
    )
    queued = safety_notice.drain("sess-emit")
    assert [n["feature_id"] for n in queued] == [feature_id]
    assert queued[0]["toggleable"] is False
    assert queued[0]["settings_anchor"] == ""


def test_a_benign_action_queues_no_notice(_grants):
    """The BENIGN-RUN gate (KICKOFF contract 8, the A3-R7 lesson generalized): a
    healthy action must not trip the new surface. Without this the emit tests
    above would pass just as well on an emitter that fires on everything."""
    from server.engine_rebuild.confinement.gate import enforce
    from server.engine_rebuild.permission_engine import (
        PermissionDecision, PermissionTier,
    )

    pre = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="ok")
    out = enforce(pre, _eset("READ", "/ws/src/main.py"),
                  session_id="sess-benign", workspace_root="/ws",
                  pointed=frozenset())
    assert out is pre
    assert safety_notice.drain("sess-benign") == []


def test_the_same_refusal_twice_queues_one_notice(_grants):
    """A tool call replays the gate on the approval re-dispatch, and one action
    can resolve several effects into the same refusal. Both would print the same
    sentence twice at the user."""
    from server.engine_rebuild.confinement.gate import enforce
    from server.engine_rebuild.permission_engine import (
        PermissionDecision, PermissionTier,
    )

    pre = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="ok")
    for _ in range(3):
        enforce(pre, _eset("READ", "/home/u/.env"),
                session_id="sess-dup", workspace_root="/ws", pointed=frozenset())
    assert len(safety_notice.drain("sess-dup")) == 1


def test_drain_empties_the_queue():
    """Surfaced exactly once: a second drain returns nothing, so a notice cannot
    re-render on the next tool call of the same turn."""
    safety_notice.emit("secret_path", session_id="sess-drain", summary="x")
    assert len(safety_notice.drain("sess-drain")) == 1
    assert safety_notice.drain("sess-drain") == []


def test_the_restore_net_queues_its_floor_notice(tmp_path):
    """protected_integrity's restore is a safety intervention the user currently
    learns about only from the model's own turn text. It emits its own notice.

    Called with no relay dir bound, deliberately: that is the path where the
    audit-log lookup returns None and the function returns early, and the notice
    must still have been queued. A user whose file was put back underneath them
    should not have that depend on whether the forensic sink was available.
    """
    from server.engine_rebuild.confinement import protected_integrity

    protected_integrity._record_tamper(
        "sess-restore", "repl",
        [(str(tmp_path / "a3_overseer.json"), "modified", b"{}", True)],
    )
    queued = safety_notice.drain("sess-restore")
    assert [n["feature_id"] for n in queued] == ["protected_restore"]


# ===========================================================================
# LAYER 8 -- survive-finalize (structural half)
# ===========================================================================

def test_the_component_mounts_outside_the_stream_container():
    """The notice must still be on screen after the stream finalizes and the
    renderer rebuilds the turn from persisted parts. Since it is NOT a persisted
    part (layer 6), it survives only by living outside the container finalize
    replaces -- so the component owns its own host attached to document.body.

    The live half of layer 8 -- notice mid-stream, still there after finalize,
    ABSENT after reload -- is the smoke checklist's, and is named there.
    """
    src = _COMPONENT_PATH.read_text(encoding="utf-8")
    assert "document.body.appendChild" in src, (
        "the notice host is not attached to document.body; anything mounted "
        "inside the streaming container is destroyed by finalize"
    )
    for banned in ("chat-messages", "streamRenderer", "contentDiv"):
        assert banned not in src, (
            f"the component references {banned!r} -- it is mounting into the "
            "stream's own surface, which finalize rebuilds"
        )


def test_the_component_renders_audit_derived_strings_as_text_only():
    """Census E1's discipline applied to this surface: every string on a notice
    is server-composed, but ``summary`` describes a path the model chose, so it
    is attacker-influenced. textContent only -- structurally, not by review.

    COMMENTS ARE STRIPPED FIRST, and that is not a loosening. A raw substring
    search matches the word in a comment that FORBIDS the API -- so the file that
    documents the rule fails the rule, and the cheapest way to make the test pass
    is to delete the explanation. A structural check that punishes writing down
    the reason is worse than no check; this one reads the code.
    """
    src = _COMPONENT_PATH.read_text(encoding="utf-8")
    code = re.sub(r"//[^\n]*", "", src)
    assert "innerHTML" not in code, (
        "safety-notice.js uses innerHTML. The summary carries a model-chosen "
        "path, so markup in it would execute on a safety surface."
    )
    assert "textContent" in code, (
        "no textContent write at all -- the component is not rendering the "
        "strings this test claims to be checking"
    )


def test_the_floor_case_renders_no_link_and_the_toggleable_case_does():
    """Two-case honesty at the render layer, not only in the registry."""
    src = _COMPONENT_PATH.read_text(encoding="utf-8")
    assert "notice.toggleable" in src, (
        "the component never reads `toggleable`, so it renders one case for both"
    )
    assert "floor_text" in src
    assert "settings_anchor" in src


def test_the_component_is_dismissible_and_labelled():
    """ADR-004 tier + the frontend-design accessibility floor: a notice the user
    cannot dismiss is an obnoxious notice, and design sec-2.3 asks for a SMALL
    non-obnoxious note."""
    src = _COMPONENT_PATH.read_text(encoding="utf-8")
    assert "aria-label" in src
    assert "role" in src
    assert re.search(r"dismiss", src, re.I), "no dismiss affordance"
