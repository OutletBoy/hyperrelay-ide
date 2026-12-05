"""T5 -- context_inspect tool: session-self context statistics for the model.

Governing spec: docs/superpowers/specs/2026-07-04-tool-loop-mechanics-design.md sec-5.
Strictly read-side over the built Sprint-4 context service: no compaction
triggers, no writes, honest empty-state payload.
"""
from __future__ import annotations

import json
import time

from server.engine_rebuild import context_fill as cf
from server.engine_rebuild.context_stats import get_session_stats_store
from server.engine_rebuild.permission_engine import SessionPermConfig
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tool_registry import build_session_registry
from server.engine_rebuild.tools.context_inspect import ContextInspectTool


def _ctx(session: str, model: str | None = "claude-sonnet-5") -> ToolContext:
    return ToolContext(session_id=session, agent_id="ci-agent", working_dir=".",
                       model=model)


def _fresh_session() -> str:
    return f"ci-{time.perf_counter_ns()}"


def test_class_contract():
    tool = ContextInspectTool()
    assert tool.is_read_only({}) is True
    assert tool.is_concurrency_safe({}) is True
    assert tool.allow_offload is False


def _reading(tokens, window=1_000_000, known=True, at=None):
    return cf.FillReading(tokens=tokens, window=window, window_known=known,
                          basis=cf.BASIS_PROMPT, at=time.time() if at is None else at)


def _inspect(session, model="claude-sonnet-5"):
    res = ContextInspectTool().execute({}, _ctx(session, model=model))
    assert not res.is_error, res.content
    return json.loads(res.content)


def test_populated_store_reports_the_reading_not_the_sums():
    """chatsize-c C3: the model gets the chat's size as last read -- the
    summed billed tokens (1_000 + 2_000 in, 200 + 300 out) are not it."""
    session = _fresh_session()
    store = get_session_stats_store(session)
    store.record_turn(1_000, 200)
    store.record_turn(2_000, 300)
    store.record_fill(_reading(166_700))

    payload = _inspect(session)
    assert payload["kind"] == "context_fill"
    assert payload["tokens"] == 166_700
    assert payload["window"] == 1_000_000 and payload["window_known"] is True
    assert payload["percent"] == 16.7
    assert payload["tokens_left_in_window"] == 1_000_000 - 166_700
    assert payload["fresh"] is True and payload["basis"] == "prompt_figure"
    for summed in ("input_tokens", "output_tokens", "total_tokens", "turn_count"):
        assert summed not in payload, summed
    assert "does not refresh a chat by itself" in payload["note"]


def test_inspect_no_reading():
    session = _fresh_session()
    get_session_stats_store(session).record_turn(10, 10)    # calls, but none reported a size
    payload = _inspect(session)
    assert payload["kind"] == "no_reading_yet"
    assert payload["words"] == "size not read yet"
    assert "tokens" not in payload                            # never a 0 for an unread size


def test_inspect_over_100():
    session = _fresh_session()
    get_session_stats_store(session).record_fill(_reading(250_000, window=200_000))
    payload = _inspect(session)
    assert payload["percent"] == 125.0
    assert payload["tokens_left_in_window"] == -50_000
    assert payload["words"] == "250K of 200K, 125%"


def test_inspect_says_its_age():
    session = _fresh_session()
    get_session_stats_store(session).record_fill(_reading(8_000, at=time.time() - 16 * 60 - 5))
    payload = _inspect(session)
    assert payload["fresh"] is False
    assert payload["age_sec"] >= 16 * 60
    assert payload["words"] == "size not read for 16 min"
    assert payload["tokens"] == 8_000                         # the numbers stay, with their age


def test_inspect_only_its_own_chat():
    mine, other = _fresh_session(), _fresh_session()
    get_session_stats_store(other).record_fill(_reading(900_000))
    assert _inspect(mine)["kind"] == "no_reading_yet"
    get_session_stats_store(mine).record_fill(_reading(1_000))
    assert _inspect(mine)["tokens"] == 1_000


def test_inspect_words():
    """The same words as the meter (context_fill.fill_words)."""
    session = _fresh_session()
    reading = _reading(64_000, window=128_000, known=False)
    get_session_stats_store(session).record_fill(reading)
    payload = _inspect(session)
    assert payload["words"] == cf.fill_words(reading) == "64K of 128K (window not known), 50%"


def test_inspect_needs_no_model_binding():
    """The reading carries the window of the model that made the call, so a
    context with no model bound still reads it (it used to be an error)."""
    session = _fresh_session()
    get_session_stats_store(session).record_fill(_reading(5_000))
    assert _inspect(session, model=None)["tokens"] == 5_000


def test_output_is_deterministic_for_same_state():
    session = _fresh_session()
    store = get_session_stats_store(session)
    store.record_turn(500, 100)
    store.record_fill(_reading(600, at=4_000_000_000.0))   # dated ahead: age 0 on every call
    ctx = _ctx(session)
    tool = ContextInspectTool()
    first = tool.execute({}, ctx).content
    assert json.loads(first)["kind"] == "context_fill"
    assert first == tool.execute({}, ctx).content


def test_registry_surfaces_context_inspect_in_restricted_modes():
    for mode in ("code", "strict_chat", "plan"):
        reg = build_session_registry(SessionPermConfig(working_dir="."), mode=mode)
        assert "context_inspect" in reg, f"context_inspect missing in mode={mode}"
