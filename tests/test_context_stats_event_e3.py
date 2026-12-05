"""
Phase E E3 -- ContextStatsEvent emission tests
=================================================
Covers:
  - ContextStatsEvent dataclass shape (stream_events.py)
  - ContextStatsEvent is part of the StreamEvent union
  - WireEventCatalog registers 'context_stats' with correct payload schema
  - sse_format serializes ContextStatsEvent to the correct wire frame
  - turn_handler.stream_turn emits ContextStatsEvent after TurnComplete
  - Frontend rebuild_stream_client.js has case 'context_stats' in _routeEvent

TDD RED written first, implementation follows.
"""

from __future__ import annotations

import asyncio
import json
import pathlib

import pytest

# ---------------------------------------------------------------------------
# Imports under test -- many will fail RED until implementation lands
# ---------------------------------------------------------------------------

# Part 1: ContextStatsEvent dataclass
from server.engine_rebuild.stream_events import ContextStatsEvent, StreamEvent

# Part 2: catalog + format
from server.engine_rebuild.sse_event_catalog import WireEventCatalog
from server.engine_rebuild.sse_format import format_sse_event, _SSE_NAMES

# Part 3: turn_handler + TurnContext
from server.engine_rebuild.turn_handler import stream_turn, TurnContext
from server.engine_rebuild.stream_events import (
    TextDelta, TurnComplete, TurnResult, TurnError, InputTokensUsed, OutputTokensUsed,
)
from server.engine_rebuild.model_router import ModelConfig
from server.engine_rebuild.thinking_config import ThinkingSpec, ThinkingMode
from server.engine_rebuild.effort_system import EffortLevel
from server.engine_rebuild.workload import WorkloadKind


# ---------------------------------------------------------------------------
# Helper: parse SSE frame
# ---------------------------------------------------------------------------

def _parse_sse_frame(frame: str) -> tuple[str, dict]:
    """Extract (event_name, payload_dict) from a complete SSE frame string."""
    lines = frame.strip().split("\n")
    event_line = next(l for l in lines if l.startswith("event:"))
    data_line = next(l for l in lines if l.startswith("data:"))
    event_name = event_line[len("event: "):]
    payload = json.loads(data_line[len("data: "):])
    return event_name, payload


# ---------------------------------------------------------------------------
# Part 1: ContextStatsEvent dataclass shape
# ---------------------------------------------------------------------------

class TestContextStatsEventShape:
    """ContextStatsEvent must be a frozen dataclass with the (j) payload contract fields."""

    def test_context_stats_event_is_importable(self):
        """ContextStatsEvent must be importable from server.engine_rebuild.stream_events."""
        from server.engine_rebuild.stream_events import ContextStatsEvent
        assert ContextStatsEvent is not None

    def test_context_stats_event_fields_present(self):
        """ContextStatsEvent must carry exactly the (j) 11-field payload contract."""
        from dataclasses import fields
        field_names = {f.name for f in fields(ContextStatsEvent)}
        required = {
            "input_tokens", "output_tokens", "thinking_tokens", "tool_result_tokens",
            "system_tokens", "history_tokens", "manifest_tokens",
            "soft_limit", "hard_limit", "strategy", "session_id_hash",
        }
        assert required <= field_names, (
            f"Missing fields: {required - field_names}"
        )

    def test_context_stats_event_field_set_lock(self):
        """Structural lock: ContextStatsEvent carries exactly the 11 (j) fields.

        Mirror of the ContextStats dataclass lock test; ensures the frozen wire
        payload and the in-process snapshot stay in lock-step.
        """
        from dataclasses import fields
        field_names = {f.name for f in fields(ContextStatsEvent)}
        expected = {
            "input_tokens",
            "output_tokens",
            "thinking_tokens",
            "tool_result_tokens",
            "system_tokens",
            "history_tokens",
            "manifest_tokens",
            "soft_limit",
            "hard_limit",
            "strategy",
            "session_id_hash",
            "fill",     # chatsize-c: the chat's true size (the event only, not ContextStats)
        }
        assert field_names == expected, (
            f"ContextStatsEvent field set drift.\n"
            f"Expected (j contract): {sorted(expected)}\n"
            f"Got: {sorted(field_names)}\n"
            f"Extra: {sorted(field_names - expected)}\n"
            f"Missing: {sorted(expected - field_names)}"
        )

    def test_context_stats_event_is_frozen(self):
        """ContextStatsEvent must be a frozen dataclass (immutable after construction)."""
        event = ContextStatsEvent(
            input_tokens=100, output_tokens=50, thinking_tokens=0,
            tool_result_tokens=0, system_tokens=0, history_tokens=0,
            manifest_tokens=0, soft_limit=170_000, hard_limit=200_000,
            strategy="normal", session_id_hash="abc" * 21 + "a",
        )
        with pytest.raises((AttributeError, TypeError)):
            event.input_tokens = 999  # frozen -- must raise

    def test_context_stats_event_integer_fields_accept_int(self):
        """Numeric fields must accept int values."""
        event = ContextStatsEvent(
            input_tokens=1000, output_tokens=500, thinking_tokens=75,
            tool_result_tokens=30, system_tokens=10, history_tokens=20,
            manifest_tokens=5, soft_limit=85_000, hard_limit=100_000,
            strategy="approaching_soft", session_id_hash="x" * 64,
        )
        assert event.input_tokens == 1000
        assert event.output_tokens == 500
        assert event.thinking_tokens == 75
        assert event.tool_result_tokens == 30
        assert event.system_tokens == 10
        assert event.history_tokens == 20
        assert event.manifest_tokens == 5
        assert event.soft_limit == 85_000
        assert event.hard_limit == 100_000
        assert event.strategy == "approaching_soft"
        assert event.session_id_hash == "x" * 64

    def test_context_stats_event_is_part_of_stream_event_union(self):
        """ContextStatsEvent must be usable wherever a StreamEvent is expected.

        The StreamEvent union type alias in stream_events.py must include ContextStatsEvent.
        """
        import typing
        # The union type alias is checked structurally: ContextStatsEvent must appear
        # as one of the union args. In Python 3.11, get_args on a type alias works.
        # We verify by confirming ContextStatsEvent is listed in the union's __args__.
        from server.engine_rebuild.stream_events import ContextStatsEvent
        args = typing.get_args(StreamEvent)
        assert ContextStatsEvent in args, (
            f"ContextStatsEvent is not in the StreamEvent union args. "
            f"Add it to the StreamEvent union in stream_events.py."
        )


# ---------------------------------------------------------------------------
# Part 2: WireEventCatalog registration
# ---------------------------------------------------------------------------

class TestContextStatsEventCatalog:
    """ContextStatsEvent must be registered in WireEventCatalog with wire name 'context_stats'."""

    def test_catalog_wire_name_for_context_stats_event(self):
        """wire_name_for(ContextStatsEvent) must return 'context_stats'."""
        name = WireEventCatalog.wire_name_for(ContextStatsEvent)
        assert name == "context_stats", f"Expected 'context_stats', got {name!r}"

    def test_catalog_json_schema_includes_context_stats(self):
        """json_schema() must list 'context_stats' as a registered event."""
        schema = WireEventCatalog.json_schema()
        names = {e["name"] for e in schema["events"]}
        assert "context_stats" in names, (
            f"'context_stats' not found in schema export. Names: {sorted(names)}"
        )

    def test_catalog_context_stats_payload_schema_has_required_fields(self):
        """The payload schema for 'context_stats' must declare exactly the (j) 11 fields."""
        schema = WireEventCatalog.json_schema()
        entry = next(e for e in schema["events"] if e["name"] == "context_stats")
        props = entry["payload_schema"].get("properties", {})
        required_props = {
            "input_tokens", "output_tokens", "thinking_tokens", "tool_result_tokens",
            "system_tokens", "history_tokens", "manifest_tokens",
            "soft_limit", "hard_limit", "strategy", "session_id_hash",
            "fill",     # chatsize-c: the chat's true size, or null
        }
        missing = required_props - set(props.keys())
        extra = set(props.keys()) - required_props
        assert not missing, (
            f"'context_stats' payload schema missing properties: {sorted(missing)}"
        )
        # Lock against re-introduction of retired fields (context_limit, turn_count, total_tokens)
        assert not extra, (
            f"'context_stats' payload schema has unexpected extra properties: {sorted(extra)}. "
            f"The (j) contract is exactly 11 fields; any extras indicate regression."
        )

    def test_registry_event_roster_matches_the_frozen_name_list(self):
        """The catalog's registered event names must match a frozen, sorted roster.

        A bare integer only fails with arithmetic and tells the reader nothing;
        a frozen NAME list fails with a readable diff naming the exact event
        that was added or retired (ADR-072: the literal stands for a class and
        the class needs an enforcer). Both directions matter (ADR-126): an
        event registered here without updating the roster below must fail,
        and an event retired from the catalog without updating the roster
        below must also fail -- a roster that only ever grows lets a silent
        retirement through unnoticed.
        """
        schema = WireEventCatalog.json_schema()
        actual_names = {e["name"] for e in schema["events"]}
        expected_names = {
            "advisor", "approval_keepalive", "approval_request", "citations",
            "compaction", "context_analysis", "context_stats",
            "context_suggestions", "error", "handoff", "input_tokens",
            "key_rotated", "key_waiting", "pool_paused",  # keypool-a2, on purpose
            "attempt_dropped",  # keypool-c1a, on purpose
            "stream_continued",  # keypool-c1b, on purpose
            "reply_model",  # modelname-b, on purpose
            "provider_waiting",  # slowwait, on purpose
            "tool_output_delta", "tool_running",  # liveout-b1, on purpose
            "mention_notes", "microcompaction", "model_notice", "model_refusal", "output_tokens",
            "progress_delta",
            "safety_notice", "stream_end",
            "text_delta", "thinking_delta", "tool_result", "tool_use",
            "turn_complete", "turn_error", "turn_saved", "user_question",
            "web_search_end", "web_search_start",
        }
        missing = expected_names - actual_names
        extra = actual_names - expected_names
        assert not missing and not extra, (
            f"Catalog event roster drift. "
            f"Missing (in the frozen roster but no longer registered -- update "
            f"the roster below to retire it): {sorted(missing)}. "
            f"Extra (newly registered but not added to the roster below): "
            f"{sorted(extra)}."
        )


# ---------------------------------------------------------------------------
# Part 3: SSE format serialization
# ---------------------------------------------------------------------------

class TestContextStatsEventSerialization:
    """format_sse_event(ContextStatsEvent) must produce the correct wire frame."""

    def _make_event(self, **overrides) -> ContextStatsEvent:
        defaults = dict(
            input_tokens=1000, output_tokens=500, thinking_tokens=0,
            tool_result_tokens=0,
            system_tokens=0, history_tokens=0, manifest_tokens=0,
            soft_limit=170_000, hard_limit=200_000,
            strategy="normal", session_id_hash="a" * 64,
        )
        defaults.update(overrides)
        return ContextStatsEvent(**defaults)

    def test_format_sse_event_produces_context_stats_wire_name(self):
        """format_sse_event must emit 'event: context_stats' for ContextStatsEvent."""
        event = self._make_event()
        frame = format_sse_event(event)
        name, _ = _parse_sse_frame(frame)
        assert name == "context_stats", f"Expected 'context_stats', got {name!r}"

    def test_format_sse_event_frame_ends_with_double_newline(self):
        """SSE frame must end with double newline terminator."""
        event = self._make_event()
        frame = format_sse_event(event)
        assert frame.endswith("\n\n"), f"Frame does not end with \\n\\n: {frame!r}"

    def test_format_sse_event_payload_has_required_keys(self):
        """Serialized payload must contain exactly the (j) 11 contract fields."""
        event = self._make_event()
        frame = format_sse_event(event)
        _, payload = _parse_sse_frame(frame)
        required = {
            "input_tokens", "output_tokens", "thinking_tokens", "tool_result_tokens",
            "system_tokens", "history_tokens", "manifest_tokens",
            "soft_limit", "hard_limit", "strategy", "session_id_hash",
            "fill",     # chatsize-c: the chat's true size, or null
        }
        assert set(payload.keys()) == required, (
            f"Payload keys mismatch.\nExpected: {sorted(required)}\nGot: {sorted(payload.keys())}"
        )

    def test_format_sse_event_payload_values_are_correct(self):
        """Serialized payload values must match the event's field values."""
        event = self._make_event(
            input_tokens=1500, output_tokens=700, thinking_tokens=200,
            tool_result_tokens=100,
            system_tokens=11, history_tokens=22, manifest_tokens=33,
            soft_limit=127_500, hard_limit=150_000,
            strategy="over_soft", session_id_hash="z" * 64,
        )
        frame = format_sse_event(event)
        _, payload = _parse_sse_frame(frame)
        assert payload["input_tokens"] == 1500
        assert payload["output_tokens"] == 700
        assert payload["thinking_tokens"] == 200
        assert payload["tool_result_tokens"] == 100
        assert payload["system_tokens"] == 11
        assert payload["history_tokens"] == 22
        assert payload["manifest_tokens"] == 33
        assert payload["soft_limit"] == 127_500
        assert payload["hard_limit"] == 150_000
        assert payload["strategy"] == "over_soft"
        assert payload["session_id_hash"] == "z" * 64

    def test_context_stats_event_in_sse_names_dict(self):
        """_SSE_NAMES must include ContextStatsEvent -> 'context_stats' mapping."""
        assert ContextStatsEvent in _SSE_NAMES, (
            "ContextStatsEvent not found in _SSE_NAMES dict in sse_format.py."
        )
        assert _SSE_NAMES[ContextStatsEvent] == "context_stats"


# ---------------------------------------------------------------------------
# Part 4: turn_handler.stream_turn emits ContextStatsEvent
# ---------------------------------------------------------------------------

def _make_model_config(model: str = "claude-3-haiku-20240307") -> ModelConfig:
    """Create a minimal ModelConfig for testing."""
    from server.engine_rebuild.model_router import ModelConfig, Provider
    return ModelConfig(
        model_id=model,
        provider=Provider.ANTHROPIC,
        max_output_tokens=4096,
        supports_thinking=False,
        supports_vision=False,
        supports_effort=False,
        context_window=200_000,
    )


def _make_turn_context(session_id: str = "test-session-e3") -> TurnContext:
    """Build a minimal TurnContext with a session_id for E3 wiring."""
    return TurnContext(
        messages=({"role": "user", "content": "hello"},),
        system_blocks=("You are a test agent.",),
        enabled_tools=(),
        model_config=_make_model_config(),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED),
        workload_kind=WorkloadKind.INTERACTIVE,
        session_id=session_id,
    )


async def _collect_events_async(context: TurnContext, stream_fn) -> list:
    """Drain stream_turn and return all yielded events."""
    events = []
    async for event in stream_turn(context, stream_fn):
        events.append(event)
    return events


def _collect_events(context: TurnContext, stream_fn) -> list:
    """Synchronous wrapper: run _collect_events_async in a fresh event loop."""
    return asyncio.run(_collect_events_async(context, stream_fn))


async def _simple_stream_fn(context: TurnContext):
    """Minimal bridge: yields text + token accounting, then stops."""
    yield TextDelta(text="hello")
    yield InputTokensUsed(tokens=100)
    yield OutputTokensUsed(tokens=50)


class TestStreamTurnEmitsContextStatsEvent:
    """stream_turn must emit a ContextStatsEvent after TurnComplete."""

    def test_stream_turn_emits_context_stats_event(self):
        """stream_turn must yield exactly one ContextStatsEvent per turn."""
        context = _make_turn_context()
        events = _collect_events(context, _simple_stream_fn)
        context_stats_events = [e for e in events if isinstance(e, ContextStatsEvent)]
        assert len(context_stats_events) == 1, (
            f"Expected exactly 1 ContextStatsEvent, got {len(context_stats_events)}. "
            f"Events: {[type(e).__name__ for e in events]}"
        )

    def test_context_stats_event_emitted_after_turn_complete(self):
        """ContextStatsEvent must appear in the event stream after TurnComplete."""
        context = _make_turn_context()
        events = _collect_events(context, _simple_stream_fn)
        types = [type(e).__name__ for e in events]
        assert "TurnComplete" in types, "TurnComplete not in stream"
        assert "ContextStatsEvent" in types, "ContextStatsEvent not in stream"
        turn_complete_idx = next(i for i, e in enumerate(events) if isinstance(e, TurnComplete))
        context_stats_idx = next(i for i, e in enumerate(events) if isinstance(e, ContextStatsEvent))
        assert context_stats_idx > turn_complete_idx, (
            f"ContextStatsEvent (idx {context_stats_idx}) must come AFTER "
            f"TurnComplete (idx {turn_complete_idx})"
        )

    def test_context_stats_event_reflects_turn_token_counts(self):
        """ContextStatsEvent.input_tokens must match the turn's InputTokensUsed count."""
        context = _make_turn_context(session_id="test-e3-token-reflect")
        events = _collect_events(context, _simple_stream_fn)
        cse = next(e for e in events if isinstance(e, ContextStatsEvent))
        # After one turn with 100 input + 50 output, input_tokens >= 100
        assert cse.input_tokens >= 100, (
            f"Expected input_tokens >= 100, got {cse.input_tokens}"
        )
        assert cse.output_tokens >= 50, (
            f"Expected output_tokens >= 50, got {cse.output_tokens}"
        )

    def test_context_stats_event_has_session_id_hash(self):
        """ContextStatsEvent must carry a 64-char SHA-256 hash of the session_id."""
        context = _make_turn_context(session_id="session-hash-check-e3")
        events = _collect_events(context, _simple_stream_fn)
        cse = next(e for e in events if isinstance(e, ContextStatsEvent))
        assert len(cse.session_id_hash) == 64, (
            f"Expected 64-char SHA-256 hash, got {len(cse.session_id_hash)} chars"
        )
        assert all(c in "0123456789abcdef" for c in cse.session_id_hash), (
            "session_id_hash must be lowercase hex"
        )

    def test_context_stats_event_strategy_is_string(self):
        """ContextStatsEvent.strategy must be a string (enum.value serialization)."""
        context = _make_turn_context(session_id="strategy-str-check-e3")
        events = _collect_events(context, _simple_stream_fn)
        cse = next(e for e in events if isinstance(e, ContextStatsEvent))
        assert isinstance(cse.strategy, str), (
            f"strategy must be a string, got {type(cse.strategy).__name__}"
        )

    def test_stream_turn_without_session_id_still_emits_context_stats_event(self):
        """stream_turn with session_id=None must still emit a ContextStatsEvent.

        When session_id is absent, the stats store cannot be resolved and
        thinking_tokens / tool_result_tokens default to 0; all other fields
        are still populated from the token accounting events.
        """
        context = TurnContext(
            messages=({"role": "user", "content": "hi"},),
            system_blocks=(),
            enabled_tools=(),
            model_config=_make_model_config(),
            thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED),
            workload_kind=WorkloadKind.INTERACTIVE,
            session_id=None,
        )
        events = _collect_events(context, _simple_stream_fn)
        cse_list = [e for e in events if isinstance(e, ContextStatsEvent)]
        assert len(cse_list) == 1, (
            f"Expected 1 ContextStatsEvent even without session_id, got {len(cse_list)}"
        )

    def test_context_stats_event_not_emitted_on_turn_error(self):
        """ContextStatsEvent must NOT be emitted when the turn terminates with an error.

        Partial state after an error is unreliable; emitting stats could mislead.
        The turn_handler skips ContextStatsEvent emission on the error path.
        """
        async def error_stream(context):
            yield TextDelta(text="partial")
            raise TurnError(code="E_TEST", message="forced error", retriable=False)

        context = _make_turn_context(session_id="error-path-check-e3")
        events = _collect_events(context, error_stream)
        cse_list = [e for e in events if isinstance(e, ContextStatsEvent)]
        assert len(cse_list) == 0, (
            f"Expected no ContextStatsEvent on error path, got {len(cse_list)}"
        )


# ---------------------------------------------------------------------------
# Part 5: Frontend _routeEvent has case 'context_stats'
# ---------------------------------------------------------------------------

_REPO_ROOT = pathlib.Path(__file__).parent.parent
_CLIENT_PATH = _REPO_ROOT / "js" / "services" / "rebuild_stream_client.js"


class TestFrontendContextStatsRoute:
    """The frontend rebuild_stream_client.js must have a 'context_stats' case."""

    def _client_source(self) -> str:
        return _CLIENT_PATH.read_text(encoding="utf-8")

    def test_frontend_has_context_stats_case(self):
        """_routeEvent switch must contain case 'context_stats'."""
        source = self._client_source()
        assert "case 'context_stats':" in source, (
            f"No 'case context_stats:' found in {_CLIENT_PATH.name}. "
            "Add a 'context_stats' case branch to _routeEvent()."
        )

    def test_frontend_context_stats_case_calls_on_context_stats(self):
        """The context_stats case must forward to callbacks.onContextStats when present."""
        source = self._client_source()
        # Locate the context_stats case block and check it mentions onContextStats
        idx = source.find("case 'context_stats':")
        assert idx != -1, "case 'context_stats': not found"
        # Find the next 'break;' after the case to bound the block tightly
        break_idx = source.find("break;", idx)
        block = source[idx: break_idx + 6] if break_idx != -1 else source[idx: idx + 1200]
        assert "onContextStats" in block, (
            "case 'context_stats' block must reference callbacks.onContextStats. "
            "Forward the stats payload so callers can update UI indicators."
        )

    def test_frontend_context_stats_case_logs_event(self):
        """The context_stats case must emit a console.log line for observability."""
        source = self._client_source()
        idx = source.find("case 'context_stats':")
        assert idx != -1, "case 'context_stats': not found"
        break_idx = source.find("break;", idx)
        block = source[idx: break_idx + 6] if break_idx != -1 else source[idx: idx + 1200]
        assert "console.log(" in block, (
            "case 'context_stats' block must include a console.log call for "
            "PII-safe observability (log only numeric fields, not free text)."
        )


# ---------------------------------------------------------------------------
# Slice 1b-RENDER regression: stream_turn MUST forward the native web-search
# render events. The closed if/elif in stream_turn previously dropped any
# unlisted event type; WebSearchStart/WebSearchEnd/Citations (emitted by
# responses_stream) were silently swallowed before reaching the SSE serializer,
# so the search-activity card + Sources footer never reached the client even
# though the catalog<->frontend parity test was green (it checks name coverage,
# not stream_turn pass-through). This tripwire forbids the regression.
# ---------------------------------------------------------------------------

class TestStreamTurnForwardsWebSearchRenderEvents:

    def test_stream_turn_forwards_web_search_start_end_citations(self):
        from server.engine_rebuild.stream_events import (
            WebSearchStart, WebSearchEnd, Citations,
        )

        async def _search_stream_fn(context):
            yield WebSearchStart(query="NASA Artemis")
            yield TextDelta(text="Here is the answer.")
            yield WebSearchEnd(query="NASA Artemis")
            yield Citations(sources=[{"url": "https://a.test", "title": "A", "index": 1}])
            yield InputTokensUsed(tokens=10)
            yield OutputTokensUsed(tokens=5)

        events = _collect_events(_make_turn_context(), _search_stream_fn)
        types = [type(e).__name__ for e in events]
        assert "WebSearchStart" in types, f"WebSearchStart dropped by stream_turn. Got: {types}"
        assert "WebSearchEnd" in types, f"WebSearchEnd dropped by stream_turn. Got: {types}"
        assert "Citations" in types, f"Citations dropped by stream_turn. Got: {types}"

        starts = [e for e in events if isinstance(e, WebSearchStart)]
        ends = [e for e in events if isinstance(e, WebSearchEnd)]
        cits = [e for e in events if isinstance(e, Citations)]
        assert starts[0].query == "NASA Artemis"
        assert ends[0].query == "NASA Artemis"
        assert cits[0].sources == [{"url": "https://a.test", "title": "A", "index": 1}]


# ---------------------------------------------------------------------------
# 1b-render-persistence regression: the SequentialRenderer (renderer.js) must
# re-mount the web-search card + Sources footer from PERSISTED content-parts so
# they SURVIVE finalize (the post-turn re-render rebuilds the message DOM from
# saved parts). Without a 'web_search' part-type branch the card would vanish on
# finalize even though it renders live. Static checks (project convention: no JS
# test runner -> Python static parsing for cross-layer contracts).
# ---------------------------------------------------------------------------

class TestPersistenceRendererWebSearch:

    @staticmethod
    def _renderer_source() -> str:
        return (pathlib.Path(__file__).parent.parent / "js" / "renderer.js").read_text(encoding="utf-8")

    def test_renderer_has_web_search_card_branch(self):
        src = self._renderer_source()
        assert "part.type === 'web_search'" in src, (
            "renderer.js SequentialRenderer must have a `part.type === 'web_search'` branch so "
            "the search-activity card re-mounts from persisted parts and survives finalize."
        )
        idx = src.find("part.type === 'web_search'")
        block = src[idx: idx + 1200]
        assert "web-search-card" in block, "persisted web_search branch must render .web-search-card (match live card)"
        assert "search-query-text" in block, "persisted web_search card must render the query (.search-query-text)"

    def test_renderer_has_citations_footer_branch(self):
        src = self._renderer_source()
        assert "part.type === 'citations'" in src, (
            "renderer.js must keep the `part.type === 'citations'` branch so the Sources footer "
            "re-mounts from the persisted citations part on finalize."
        )
        idx = src.find("part.type === 'citations'")
        block = src[idx: idx + 1200]
        assert "web-search-citations" in block, "persisted citations branch must render .web-search-citations footer"
