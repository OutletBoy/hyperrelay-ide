"""opus55bridge-e (plan D9) -- the tool-loop assistant turn replays the model's own blocks.

Plan: docs/PLANS/rebuild-engine/2026-09-22-opus55bridge-the-engine-meets-opus-5-5s-breaking-changes.md
Dispatch: docs/superpowers/dispatch-queue/2026-09-23-opus55bridge-e-implement.md (addenda 1, 2)

Vendor lines built to (platform.claude.com/docs/en/build-with-claude/thinking.md,
fetched 2026-09-23):
- Thinking with tool use: "when you return tool results, you must pass the
  thinking blocks from the assistant message back to the API, complete and
  unmodified."
- Preserving thinking blocks: "Within the latest assistant message, the sequence
  of consecutive `thinking` blocks must match what the model generated in the
  original request: you can't rearrange, edit, or partially drop them. This
  includes `redacted_thinking` blocks." / "Modified thinking blocks are rejected
  with a 400 error." / "Allowed: outside tool use, omit prior turns' thinking."
- Controlling thinking display: "`"omitted"`: thinking blocks are returned with
  an empty `thinking` field. The `signature` field still carries the encrypted
  full thinking" (the default on Claude Opus 5.5) / "When streaming with
  `display: "omitted"` ... Each thinking block streams a `thinking_delta` with
  an empty `thinking` string, then its `signature_delta`."
- Progress updates: "Each one comes back as its own `thinking` block with its
  own `signature` ... It sits immediately before the `tool_use` ... block it
  introduces." / "Pass progress-update blocks back unchanged with the rest of
  the assistant turn, like any other `thinking` block."
- Redacted thinking: "A `redacted_thinking` block contains encrypted thinking
  content in a `data` field" / "pass `redacted_thinking` blocks back to the API
  unchanged" / "Filtering on `block.type == "thinking"` alone silently drops
  `redacted_thinking` blocks".

CAPTURE TABLE (what streams -> what is kept -> what the next request sends):

  stream event                     block              kept                         replayed
  content_block_start              thinking           {thinking:"", signature:""}  -
  content_block_delta thinking_delta thinking         thinking += text, whatever   -
                                                      the UI shows (ThinkingDelta,
                                                      ProgressDelta, or nothing)
  content_block_delta signature_delta thinking        signature = value            -
  content_block_start              redacted_thinking  {data: value}                -
  content_block_delta text_delta   text               text += text                 -
  content_block_start + input_json tool_use           id, name, input              -
  content_block_stop               any of the above   one captured block, in       Anthropic only: the
                                                      stream order                 blocks in that order;
                                                                                   an empty text block
                                                                                   omitted, an empty
                                                                                   thinking block kept

Every test here drives RECORDED stream shapes (the vendor's own SSE traces)
through the real Anthropic bridge, turn handler and tool loop. No network.
"""
from __future__ import annotations

import asyncio
import copy
import json
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from server.engine_rebuild.effort_system import EffortLevel
from server.engine_rebuild.model_router import get_model_config
from server.engine_rebuild.stream_events import (
    ProgressDelta, TextDelta, ThinkingDelta, ToolUseBlock, TurnComplete,
)
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.workload import WorkloadKind

OPUS_55 = "claude-opus-5-5"          # display "updates": reasoning empty, notes shown
SUMMARIZED = "claude-sonnet-4-6"     # display defaults to "summarized"
GEMINI = "gemini-2.5-flash"

SIG_REASON = "EqMBCkYICxIMreasoning+sig/fixture=="
SIG_NOTE = "Es8CCkYICxIMprogress+sig/fixture=="
SIG_2 = "ErUBCkYICxIMsecond+reasoning/sig=="
DATA_REDACTED = "EmwKAhgBEgy3redacted+opaque/data=="
PROGRESS_NOTE = ("Confirmed the retry path never refreshes the expired token. "
                 "Editing auth.py to add the refresh call.")


# ---------------------------------------------------------------------------
# Recorded stream shapes
# ---------------------------------------------------------------------------

def _ev(**kw):
    return SimpleNamespace(**kw)


def _start(idx, btype, **extra):
    return _ev(type="content_block_start", index=idx, content_block=_ev(type=btype, **extra))


def _delta(idx, dtype, **fields):
    return _ev(type="content_block_delta", index=idx, delta=_ev(type=dtype, **fields))


def _stop(idx):
    return _ev(type="content_block_stop", index=idx)


def _thinking(idx, sig, *chunks, deltas=True):
    """Vendor order: start, thinking_delta(s), ONE signature_delta, stop."""
    evs = [_start(idx, "thinking", thinking="", signature="")]
    if deltas:
        evs += [_delta(idx, "thinking_delta", thinking=c) for c in (chunks or ("",))]
    return evs + [_delta(idx, "signature_delta", signature=sig), _stop(idx)]


def _redacted(idx, data):
    return [_start(idx, "redacted_thinking", data=data), _stop(idx)]


def _text(idx, *chunks):
    return ([_start(idx, "text", text="")]
            + [_delta(idx, "text_delta", text=c) for c in chunks] + [_stop(idx)])


def _tool(idx, tool_id, name, input_json):
    return [_start(idx, "tool_use", id=tool_id, name=name, input={}),
            _delta(idx, "input_json_delta", partial_json=input_json), _stop(idx)]


def _response(*blocks, stop="tool_use"):
    events = [_ev(type="message_start", message=_ev(usage=_ev(input_tokens=42)))]
    for block in blocks:
        events += block
    return events + [_ev(type="message_delta", usage=_ev(output_tokens=77),
                         delta=_ev(stop_reason=stop)),
                     _ev(type="message_stop")]


FINAL = _response(_text(0, "Fixed."), stop="end_turn")


def _T(sig, text=""):
    return {"type": "thinking", "thinking": text, "signature": sig}


def _R(data):
    return {"type": "redacted_thinking", "data": data}


def _TU(tool_id, name="read_file", **inp):
    return {"type": "tool_use", "id": tool_id, "name": name, "input": inp}


# ---------------------------------------------------------------------------
# Harness: the real bridge behind a scripted client, the real tool loop
# ---------------------------------------------------------------------------

class _FakeStream:
    def __init__(self, events):
        self._events = events

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        async def gen():
            for e in self._events:
                if isinstance(e, BaseException):
                    raise e
                yield e
        return gen()


class _Script:
    """Serves one recorded response per request and keeps what was sent."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.sent: list[dict] = []

    def client(self, **_kw):
        return SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **params):
        self.sent.append(copy.deepcopy(params))
        return _FakeStream(self.responses.pop(0))


def _loop_config(tmp_path, model_id, provider="anthropic"):
    from server.engine_rebuild.agent_loop import AgentLoopConfig
    from server.engine_rebuild.assembler import PromptCompilationConfig
    cc = PromptCompilationConfig(
        agent_name="a", agent_id="a-1", provider=provider, model=model_id,
        project_root=str(tmp_path), relay_dir=str(tmp_path),
        enabled_tools=(), session_context={},
    )
    return AgentLoopConfig(
        compilation_config=cc, model_config=get_model_config(model_id),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.ADAPTIVE),
        effort_level=EffortLevel.HIGH, workload_kind=WorkloadKind.INTERACTIVE,
        messages=({"role": "user", "content": "fix the login test"},),
        enabled_tools=(), session_id=f"opus55-tool-turn-{model_id}", api_key="test-key",
    )


async def _dispatch(tu, _ctx, *, approved_ids=None):
    from server.engine_rebuild.tool_dispatcher import DispatchLogEntry, ToolResultBlock
    return (ToolResultBlock(tool_use_id=tu.tool_use_id, content="x = 1", is_error=False),
            DispatchLogEntry(tool_name=tu.name, duration_ms=1.0, is_error=False,
                             content_size=5))


def _tool_ctx(tmp_path):
    from server.engine_rebuild.tool_base import ToolContext
    return ToolContext(session_id="opus55-tool-turn", agent_id="a-1",
                       working_dir=str(tmp_path), staging_area=None)


@pytest.fixture(autouse=True)
def _clean_bridge_state(monkeypatch):
    from server.engine_rebuild import anthropic_stream, api_client
    anthropic_stream.reset_cache_anchor_state()
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    yield
    anthropic_stream.reset_cache_anchor_state()


def _session(tmp_path, monkeypatch, model_id, responses):
    """Run one request end to end; return (wire params per call, events out)."""
    from server.engine_rebuild import agent_runner, anthropic_stream
    script = _Script(responses)
    monkeypatch.setattr(anthropic_stream.anthropic, "AsyncAnthropic", script.client)
    events: list = []

    async def drain():
        async for e in agent_runner.run_agent_session(
                _loop_config(tmp_path, model_id), _tool_ctx(tmp_path), _dispatch):
            events.append(e)

    asyncio.run(drain())
    return script.sent, events


def _strip_markers(node):
    """cache_control markers are wire decoration, not part of a replayed block."""
    if isinstance(node, dict):
        return {k: _strip_markers(v) for k, v in node.items() if k != "cache_control"}
    if isinstance(node, list):
        return [_strip_markers(v) for v in node]
    return node


def _assistant_turn(params, n=0):
    """The n-th assistant message the request sent, markers removed."""
    turns = [m for m in params["messages"] if m["role"] == "assistant"]
    return _strip_markers(turns[n]["content"])


# ---------------------------------------------------------------------------
# (a) omitted-display reasoning then a tool call
# ---------------------------------------------------------------------------

def test_a_empty_thinking_then_tool_use_replays_that_block_first(tmp_path, monkeypatch):
    sent, _ = _session(tmp_path, monkeypatch, OPUS_55, [
        _response(_thinking(0, SIG_REASON), _tool(1, "toolu_a1", "read_file", '{"path": "auth.py"}')),
        FINAL,
    ])
    assert len(sent) == 2, "positive control: one tool round, two requests"
    turn = _assistant_turn(sent[1])
    assert turn == [_T(SIG_REASON), _TU("toolu_a1", path="auth.py")]
    assert turn[0]["signature"].encode("utf-8") == SIG_REASON.encode("utf-8")


# ---------------------------------------------------------------------------
# (b) two thinking blocks and a redacted block keep their order and content
# ---------------------------------------------------------------------------

def test_b_two_thinking_and_a_redacted_block_keep_order(tmp_path, monkeypatch):
    sent, _ = _session(tmp_path, monkeypatch, OPUS_55, [
        _response(_thinking(0, SIG_REASON), _redacted(1, DATA_REDACTED),
                  _thinking(2, SIG_2), _tool(3, "toolu_b1", "read_file", '{"path": "a.py"}')),
        FINAL,
    ])
    assert _assistant_turn(sent[1]) == [
        _T(SIG_REASON), _R(DATA_REDACTED), _T(SIG_2), _TU("toolu_b1", path="a.py")]


# ---------------------------------------------------------------------------
# (c) summarized thinking text goes back unchanged, and is still shown
# ---------------------------------------------------------------------------

def test_c_summarized_thinking_text_passes_back_unchanged(tmp_path, monkeypatch):
    sent, events = _session(tmp_path, monkeypatch, SUMMARIZED, [
        _response(_thinking(0, SIG_REASON, "Let me look ", "at auth.py first."),
                  _tool(1, "toolu_c1", "read_file", '{"path": "auth.py"}')),
        FINAL,
    ])
    assert _assistant_turn(sent[1]) == [
        _T(SIG_REASON, "Let me look at auth.py first."), _TU("toolu_c1", path="auth.py")]
    # Capturing sits beside displaying: the reasoning still reached the UI.
    shown = "".join(e.thinking for e in events if isinstance(e, ThinkingDelta))
    assert shown == "Let me look at auth.py first."


# ---------------------------------------------------------------------------
# (d) a non-Anthropic provider's tool turn is unchanged (negative polarity)
# ---------------------------------------------------------------------------

def _gemini_session(tmp_path, monkeypatch, first_turn_events, *, model_id=GEMINI,
                    provider="google", out=None):
    from server.engine_rebuild import agent_runner
    from server.engine_rebuild.agent_loop import run_agent_loop as real_loop
    seen: list[tuple] = []

    async def fake_stream(ctx):
        seen.append(tuple(copy.deepcopy(ctx.messages)))
        if len(seen) == 1:
            for e in first_turn_events:
                yield e
        else:
            yield TextDelta(text="done")

    monkeypatch.setattr(agent_runner, "run_agent_loop",
                        lambda cfg: real_loop(cfg, stream_fn=fake_stream))

    async def drain():
        async for e in agent_runner.run_agent_session(
                _loop_config(tmp_path, model_id, provider=provider), _tool_ctx(tmp_path), _dispatch):
            if out is not None:
                out.append(e)

    asyncio.run(drain())
    return seen


_GEMINI_TURN = [
    TextDelta(text="Checking."),
    ToolUseBlock(tool_use_id="call_g1", name="read_file", input={"path": "a.py"},
                 provider_metadata={"gemini_thought_signature": "c2lnbmF0dXJl"}),
]
_GEMINI_EXPECTED = [
    {"type": "text", "text": "Checking."},
    {"type": "tool_use", "id": "call_g1", "name": "read_file", "input": {"path": "a.py"},
     "provider_metadata": {"gemini_thought_signature": "c2lnbmF0dXJl"}},
]


def test_d_negative_gemini_tool_turn_is_text_then_tools_as_before(tmp_path, monkeypatch):
    seen = _gemini_session(tmp_path, monkeypatch, _GEMINI_TURN)
    assert len(seen) == 2, "positive control: one tool round"
    assistant = [m for m in seen[1] if m["role"] == "assistant"]
    assert assistant == [{"role": "assistant", "content": _GEMINI_EXPECTED}]


def test_d_negative_the_replay_is_gated_on_the_anthropic_provider(tmp_path, monkeypatch):
    """Even a captured block on a Google turn changes nothing: the gate is the provider."""
    from server.engine_rebuild.stream_events import ContentBlockCaptured
    seen = _gemini_session(tmp_path, monkeypatch, [
        ContentBlockCaptured(index=0, block=_T(SIG_REASON)), *_GEMINI_TURN])
    assistant = [m for m in seen[1] if m["role"] == "assistant"]
    assert assistant == [{"role": "assistant", "content": _GEMINI_EXPECTED}]


# ---------------------------------------------------------------------------
# (e) outside the tool loop the prior turn's thinking is still left out
# ---------------------------------------------------------------------------

def _pump(events) -> list[dict]:
    from unittest.mock import MagicMock, patch
    from server.routes.engine_rebuild_stream import run_sse_loop

    async def fake_agen():
        for e in events:
            yield e

    with patch("server.routes.engine_rebuild_stream.run_agent_session",
               return_value=fake_agen()):
        parts, _eid, _disc, _stopped = run_sse_loop(
            handler=MagicMock(), config=MagicMock(), tool_ctx=MagicMock(),
            dispatcher_fn=MagicMock(),
        )
    return parts


def test_e_saved_and_reloaded_history_carries_no_signed_block(tmp_path, monkeypatch):
    from server.routes import stream_request_parser as srp
    from server.routes.shared_state import state
    sent, events = _session(tmp_path, monkeypatch, OPUS_55, [
        _response(_thinking(0, SIG_REASON), _redacted(1, DATA_REDACTED),
                  _tool(2, "toolu_e1", "read_file", '{"path": "a.py"}')),
        FINAL,
    ])
    # Positive control: INSIDE the tool loop the signed blocks did go back.
    assert SIG_REASON in json.dumps(sent[1]) and DATA_REDACTED in json.dumps(sent[1])
    parts = _pump(events)
    # keypool-c1f fold 1 (pin moved on purpose): the signed blocks are saved,
    # but only inside the step record on the call, for a Continue to send the
    # step again (tool_turn_history.tool_exchange) -- never as a part of their
    # own, and (below) never in the history a later question loads.
    record = [p for p in parts if p.get("type") == "tool_use"][0].pop("step")
    assert [b["type"] for b in record["blocks"]] == ["thinking", "redacted_thinking", "tool_use"]
    assert SIG_REASON not in json.dumps(parts) and DATA_REDACTED not in json.dumps(parts)
    [p for p in parts if p.get("type") == "tool_use"][0]["step"] = record
    chats = tmp_path / "chats"
    chats.mkdir()
    stored = [{"sender": "User", "message": "fix the login test"},
              {"role": "assistant", "sender": "Opus", "author": "Opus", "agent_id": "a-1",
               "content": parts},
              {"sender": "User", "message": "thanks, now the signup test"}]
    (chats / "c.json").write_text(json.dumps({"chat_uuid": "u1", "messages": stored}),
                                  encoding="utf-8")
    monkeypatch.setattr(state, "chats_dir", str(chats), raising=False)
    loaded = srp._load_chat_history("c.json", "a-1")
    assert [m["role"] for m in loaded] == ["user", "assistant", "user"]
    assert SIG_REASON not in json.dumps(loaded) and DATA_REDACTED not in json.dumps(loaded)


# ---------------------------------------------------------------------------
# (f) capturing is not displaying
# ---------------------------------------------------------------------------

def test_f_captured_blocks_open_no_thought_bubble_and_never_reach_the_wire(tmp_path, monkeypatch):
    from server.engine_rebuild.sse_format import format_sse_event
    sent, events = _session(tmp_path, monkeypatch, OPUS_55, [
        _response(_thinking(0, SIG_REASON), _thinking(1, SIG_NOTE, PROGRESS_NOTE),
                  _tool(2, "toolu_f1", "read_file", '{"path": "a.py"}')),
        FINAL,
    ])
    # Positive control: both blocks WERE captured and replayed.
    assert [b["type"] for b in _assistant_turn(sent[1])] == ["thinking", "thinking", "tool_use"]
    assert not any(isinstance(e, ThinkingDelta) for e in events)
    assert [e.text for e in events if isinstance(e, ProgressDelta)] == [PROGRESS_NOTE]
    for e in events:  # every event the caller sees has an SSE frame
        format_sse_event(e)
    done = [e for e in events if isinstance(e, TurnComplete)]
    assert done and all(d.result.thinking_text == "" for d in done)


def test_f_negative_a_model_without_a_reasoning_channel_shows_and_sends_no_thinking(
        tmp_path, monkeypatch):
    """Even a captured thinking block on such a model opens no bubble and goes nowhere."""
    from server.engine_rebuild.sse_format import format_sse_event
    from server.engine_rebuild.stream_events import ContentBlockCaptured
    assert get_model_config("gpt-4o").supports_thinking is False, "control: no channel"
    events: list = []
    seen = _gemini_session(tmp_path, monkeypatch, [
        ContentBlockCaptured(index=0, block=_T(SIG_REASON, "private reasoning")),
        TextDelta(text="Checking."),
        ToolUseBlock(tool_use_id="call_o1", name="read_file", input={"path": "a.py"})],
        model_id="gpt-4o", provider="openai", out=events)
    assert len(seen) == 2, "positive control: one tool round"
    assert not any(isinstance(e, (ThinkingDelta, ContentBlockCaptured)) for e in events)
    for e in events:
        format_sse_event(e)
    assert "private reasoning" not in json.dumps([m for m in seen[1]])
    assert SIG_REASON not in json.dumps([m for m in seen[1]])


# ---------------------------------------------------------------------------
# (g) interleaved order survives, and each turn stays byte-identical later
# ---------------------------------------------------------------------------

def test_g_interleaved_thinking_and_tools_keep_their_order(tmp_path, monkeypatch):
    sent, _ = _session(tmp_path, monkeypatch, OPUS_55, [
        _response(_thinking(0, SIG_REASON), _tool(1, "toolu_g1", "read_file", '{"path": "a.py"}'),
                  _thinking(2, SIG_2), _tool(3, "toolu_g2", "read_file", '{"path": "b.py"}')),
        FINAL,
    ])
    assert _assistant_turn(sent[1]) == [
        _T(SIG_REASON), _TU("toolu_g1", path="a.py"), _T(SIG_2), _TU("toolu_g2", path="b.py")]


def test_g_an_earlier_tool_turn_is_sent_again_byte_identical(tmp_path, monkeypatch):
    sent, _ = _session(tmp_path, monkeypatch, OPUS_55, [
        _response(_thinking(0, SIG_REASON), _tool(1, "toolu_h1", "read_file", '{"path": "a.py"}')),
        _response(_thinking(0, SIG_2), _tool(1, "toolu_h2", "read_file", '{"path": "b.py"}')),
        FINAL,
    ])
    assert len(sent) == 3, "positive control: two tool rounds"
    first_then = json.dumps(_assistant_turn(sent[1], 0), sort_keys=True)
    first_later = json.dumps(_assistant_turn(sent[2], 0), sort_keys=True)
    assert first_then == first_later
    assert _assistant_turn(sent[2], 1) == [_T(SIG_2), _TU("toolu_h2", path="b.py")]


# ---------------------------------------------------------------------------
# (h) a progress note is shown AND goes back as its signed block
# ---------------------------------------------------------------------------

def test_h_progress_update_block_round_trips(tmp_path, monkeypatch):
    sent, events = _session(tmp_path, monkeypatch, OPUS_55, [
        _response(_thinking(0, SIG_REASON), _thinking(1, SIG_NOTE, PROGRESS_NOTE),
                  _tool(2, "toolu_p1", "edit_file", '{"path": "auth.py"}')),
        FINAL,
    ])
    assert [e.text for e in events if isinstance(e, ProgressDelta)] == [PROGRESS_NOTE]
    assert _assistant_turn(sent[1]) == [
        _T(SIG_REASON), _T(SIG_NOTE, PROGRESS_NOTE), _TU("toolu_p1", "edit_file", path="auth.py")]


# ---------------------------------------------------------------------------
# (i) a redacted block keeps its opaque data, and only its data
# ---------------------------------------------------------------------------

def test_i_redacted_thinking_keeps_its_data_byte_identical(tmp_path, monkeypatch):
    sent, _ = _session(tmp_path, monkeypatch, OPUS_55, [
        _response(_redacted(0, DATA_REDACTED), _tool(1, "toolu_r1", "read_file", '{"path": "a.py"}')),
        FINAL,
    ])
    block = _assistant_turn(sent[1])[0]
    assert block == _R(DATA_REDACTED)
    assert block["data"].encode("utf-8") == DATA_REDACTED.encode("utf-8")


# ---------------------------------------------------------------------------
# (j) omitted display on the Opus 5.5 row; empty text omitted, empty thinking kept
# ---------------------------------------------------------------------------

def test_j_omitted_display_blocks_go_back_empty_with_their_signature(tmp_path, monkeypatch):
    sent, _ = _session(tmp_path, monkeypatch, OPUS_55, [
        _response(_thinking(0, SIG_REASON),                      # empty thinking_delta
                  _thinking(1, SIG_2, deltas=False),             # signature only
                  _text(2),                                      # an empty text block
                  _tool(3, "toolu_j1", "read_file", '{"path": "a.py"}')),
        FINAL,
    ])
    assert _assistant_turn(sent[1]) == [_T(SIG_REASON), _T(SIG_2), _TU("toolu_j1", path="a.py")]


def test_text_between_blocks_stays_where_the_model_wrote_it(tmp_path, monkeypatch):
    sent, _ = _session(tmp_path, monkeypatch, OPUS_55, [
        _response(_thinking(0, SIG_REASON), _text(1, "Reading ", "a.py."),
                  _tool(2, "toolu_t1", "read_file", '{"path": "a.py"}'),
                  _text(3, "And b.py."), _tool(4, "toolu_t2", "read_file", '{"path": "b.py"}')),
        FINAL,
    ])
    assert _assistant_turn(sent[1]) == [
        _T(SIG_REASON), {"type": "text", "text": "Reading a.py."}, _TU("toolu_t1", path="a.py"),
        {"type": "text", "text": "And b.py."}, _TU("toolu_t2", path="b.py")]


# ---------------------------------------------------------------------------
# A retried stream replays only the attempt that finished
# ---------------------------------------------------------------------------

def test_a_retried_stream_replays_only_the_final_attempt(tmp_path, monkeypatch):
    broke = anthropic.APIConnectionError(
        request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    first_try = _response(_thinking(0, "EqOLDattempt/sig=="))[:-2] + [broke]
    sent, _ = _session(tmp_path, monkeypatch, OPUS_55, [
        first_try,
        _response(_thinking(0, SIG_REASON), _tool(1, "toolu_k1", "read_file", '{"path": "a.py"}')),
        FINAL,
    ])
    assert len(sent) == 3, "positive control: a retry, then the tool round"
    assert _assistant_turn(sent[2]) == [_T(SIG_REASON), _TU("toolu_k1", path="a.py")]
