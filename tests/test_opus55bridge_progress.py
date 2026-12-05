"""opus55bridge-b D3 -- Opus 5.5's progress notes between tool calls reach the chat.

Plan: docs/PLANS/rebuild-engine/2026-09-22-opus55bridge-the-engine-meets-opus-5-5s-breaking-changes.md

Vendor facts (read 2026-09-23):
- whats-new-opus-5-5: "text between tool calls comes back in `thinking` blocks
  whose text is empty at the default `display` setting. An application that
  streams that text to its users as progress updates goes quiet between tool
  calls until it sets a `display` value that returns the text."
- build-with-claude/thinking: `"updates"` (beta) returns reasoning blocks empty
  and progress-update blocks as readable text; it "Requires the beta header
  `thinking-display-updates-2026-08-18`". "Under `"updates"`, treat a block as
  a progress update as soon as one of its `thinking_delta` events carries
  non-empty text." Progress blocks are NOT marked by a field -- under
  `"updates"` a non-empty thinking block IS the marker.

The class: models that write progress-update thinking blocks (manifest axis
``thinking_progress_updates``). Every other model's wire and stream are
unchanged (negative polarity pinned below).
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from server.engine_rebuild.effort_system import EffortLevel
from server.engine_rebuild.model_router import get_model_config
from server.engine_rebuild.stream_events import (
    ProgressDelta,
    TextDelta,
    ThinkingDelta,
    ToolUseBlock,
)
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext
from server.engine_rebuild.workload import WorkloadKind

OPUS_55 = "claude-opus-5-5"
OPUS_5 = "claude-opus-5"            # no progress-update blocks (vendor list)
SUMMARIZED_MODEL = "claude-sonnet-4-6"  # display default "summarized"
UPDATES_BETA = "thinking-display-updates-2026-08-18"


def _ctx(model_id: str, mode: ThinkingMode = ThinkingMode.ADAPTIVE,
         level: EffortLevel | None = EffortLevel.HIGH) -> TurnContext:
    return TurnContext(
        messages=({"role": "user", "content": "hello"},),
        system_blocks=("system",),
        enabled_tools=(),
        model_config=get_model_config(model_id),
        thinking_spec=ThinkingSpec(mode=mode),
        effort_level=level,
        workload_kind=WorkloadKind.INTERACTIVE,
        session_id="opus55-progress",
        api_key="test-key",
        cache_breakpoints=(),
    )


def _params(model_id: str, **kw) -> dict:
    from server.engine_rebuild.anthropic_stream import _build_request_params
    return _build_request_params(_ctx(model_id, **kw))


def _betas(params: dict) -> list[str]:
    raw = params.get("extra_headers", {}).get("anthropic-beta", "")
    return [h.strip() for h in raw.split(",") if h.strip()]


# ---------------------------------------------------------------------------
# The capability: declared by data, not by an id list in the bridge
# ---------------------------------------------------------------------------

def test_opus_55_declares_progress_updates():
    assert get_model_config(OPUS_55).thinking_progress_updates is True


def test_negative_opus_5_does_not_declare_progress_updates():
    assert get_model_config(OPUS_5).thinking_progress_updates is False


# ---------------------------------------------------------------------------
# The request: Opus 5.5 asks for the display value that returns the notes
# ---------------------------------------------------------------------------

def test_opus_55_request_asks_for_display_updates_with_its_beta(monkeypatch):
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    params = _params(OPUS_55)
    # opus55bridge-c: Opus 5.5 also binds replayed thinking, so its thinking
    # object carries the drop_block safety net (tests/test_opus55_thinking_binding.py).
    assert params["thinking"] == {
        "type": "adaptive", "display": "updates",
        "block_binding": {"prefix_mismatch_behavior": "drop_block"},
    }
    assert UPDATES_BETA in _betas(params)


def test_opus_55_keeps_the_notes_when_thinking_spec_is_disabled(monkeypatch):
    """Opus 5.5 thinking cannot be off (vendor): omitting the key means
    adaptive at display "omitted", i.e. a quiet chat. Adaptive is the
    documented equivalent of omission, so sending it with display "updates"
    changes nothing but the notes' visibility."""
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    params = _params(OPUS_55, mode=ThinkingMode.DISABLED)
    # opus55bridge-c: Opus 5.5 also binds replayed thinking, so its thinking
    # object carries the drop_block safety net (tests/test_opus55_thinking_binding.py).
    assert params["thinking"] == {
        "type": "adaptive", "display": "updates",
        "block_binding": {"prefix_mismatch_behavior": "drop_block"},
    }
    assert UPDATES_BETA in _betas(params)


@pytest.mark.parametrize("model_id", [OPUS_5, SUMMARIZED_MODEL])
def test_negative_other_models_request_is_unchanged(model_id, monkeypatch):
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    params = _params(model_id)
    assert "display" not in params.get("thinking", {})
    assert UPDATES_BETA not in _betas(params)


def test_negative_disabled_spec_on_other_model_still_omits_thinking(monkeypatch):
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    params = _params(OPUS_5, mode=ThinkingMode.DISABLED)
    assert "thinking" not in params


# ---------------------------------------------------------------------------
# The stream: a recorded Opus 5.5 response shaped like the vendor's trace
# ---------------------------------------------------------------------------

def _ev(**kw):
    return SimpleNamespace(**kw)


def _block_start(idx, btype, **extra):
    return _ev(type="content_block_start", index=idx,
               content_block=_ev(type=btype, **extra))


def _delta(idx, dtype, **fields):
    return _ev(type="content_block_delta", index=idx,
               delta=_ev(type=dtype, **fields))


def _stop(idx):
    return _ev(type="content_block_stop", index=idx)


PROGRESS_NOTE = ("Confirmed the retry path never refreshes the expired token. "
                 "Editing auth.py to add the refresh call.")

# Vendor trace (thinking.md, "updates" streaming): an empty reasoning block,
# then a progress-update block whose thinking_delta carries text, then the
# tool_use it introduces.
RECORDED_UPDATES_RESPONSE = [
    _ev(type="message_start", message=_ev(usage=_ev(input_tokens=42))),
    _block_start(0, "thinking", thinking="", signature=""),
    _delta(0, "thinking_delta", thinking=""),
    _delta(0, "signature_delta", signature="EqMBCkYICxIM..."),
    _stop(0),
    _block_start(1, "thinking", thinking="", signature=""),
    _delta(1, "thinking_delta", thinking=PROGRESS_NOTE),
    _delta(1, "signature_delta", signature="Es8CCkYICxIM..."),
    _stop(1),
    _block_start(2, "tool_use", id="toolu_01D7", name="edit_file", input={}),
    _delta(2, "input_json_delta", partial_json='{"path": "auth.py"}'),
    _stop(2),
    _ev(type="message_delta", usage=_ev(output_tokens=77)),
    _ev(type="message_stop"),
]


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
                yield e
        return gen()


class _FakeClient:
    sent: list[dict] = []

    def __init__(self, events):
        self.messages = SimpleNamespace(stream=self._stream)
        self._events = events

    def _stream(self, **params):
        _FakeClient.sent.append(params)
        return _FakeStream(self._events)


def _run(model_id: str, events, monkeypatch) -> list:
    from server.engine_rebuild import anthropic_stream as mod
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    monkeypatch.setattr(mod.anthropic, "AsyncAnthropic",
                        lambda **_kw: _FakeClient(events))

    async def collect():
        return [e async for e in mod.stream_anthropic(_ctx(model_id))]

    return asyncio.run(collect())


def test_opus_55_progress_block_reaches_ui_as_progress_not_reasoning(monkeypatch):
    out = _run(OPUS_55, RECORDED_UPDATES_RESPONSE, monkeypatch)
    progress = [e for e in out if isinstance(e, ProgressDelta)]
    assert [p.text for p in progress] == [PROGRESS_NOTE]
    # the note never rides the private-reasoning channel, and the EMPTY
    # reasoning blocks of this display mode open no empty thought bubble:
    # vendor, under "updates": "render those and nothing else".
    assert not any(isinstance(e, ThinkingDelta) for e in out)
    assert not any(isinstance(e, TextDelta) for e in out)
    # order: the note precedes the tool call it introduces
    kinds = [type(e).__name__ for e in out
             if isinstance(e, (ProgressDelta, ToolUseBlock))]
    assert kinds == ["ProgressDelta", "ToolUseBlock"]


def test_negative_summarized_model_thinking_text_stays_reasoning(monkeypatch):
    """A model whose non-empty thinking is REASONING (display summarized) must
    keep routing it to the thought bubble -- never re-labelled progress."""
    out = _run(SUMMARIZED_MODEL, RECORDED_UPDATES_RESPONSE, monkeypatch)
    assert not any(isinstance(e, ProgressDelta) for e in out)
    assert PROGRESS_NOTE in "".join(
        e.thinking for e in out if isinstance(e, ThinkingDelta))


# ---------------------------------------------------------------------------
# The engine pipeline: turn handler forwards it, the wire names it
# ---------------------------------------------------------------------------

def test_turn_handler_forwards_progress_and_keeps_it_out_of_reply_and_reasoning():
    from server.engine_rebuild.turn_handler import stream_turn
    from server.engine_rebuild.stream_events import TurnComplete

    async def fake_stream(_ctx):
        yield ProgressDelta(text=PROGRESS_NOTE)
        yield TextDelta(text="done")

    async def collect():
        return [e async for e in stream_turn(_ctx(OPUS_55), fake_stream)]

    out = asyncio.run(collect())
    assert ProgressDelta(text=PROGRESS_NOTE) in out
    done = [e for e in out if isinstance(e, TurnComplete)]
    assert done, "turn must complete"
    result = done[-1].result
    assert result.response_text == "done"
    assert PROGRESS_NOTE not in result.thinking_text


def test_sse_wire_names_progress_delta():
    from server.engine_rebuild.sse_format import format_sse_event
    frame = format_sse_event(ProgressDelta(text=PROGRESS_NOTE))
    assert frame.startswith("event: progress_delta\n")
    assert PROGRESS_NOTE in frame


# ---------------------------------------------------------------------------
# Step 3 -- the saved turn keeps the notes in place, for the eye only
# ---------------------------------------------------------------------------

def _pump(events) -> list[dict]:
    from unittest.mock import MagicMock, patch
    from server.routes.engine_rebuild_stream import run_sse_loop

    async def fake_agen():
        for e in events:
            yield e

    handler = MagicMock()
    with patch("server.routes.engine_rebuild_stream.run_agent_session",
               return_value=fake_agen()):
        parts, _eid, _disc, _stopped = run_sse_loop(
            handler=handler, config=MagicMock(), tool_ctx=MagicMock(),
            dispatcher_fn=MagicMock(),
        )
    return parts


def test_saved_turn_keeps_each_note_before_the_tool_it_introduces():
    from server.engine_rebuild.stream_events import ToolResultBlock
    parts = _pump([
        ThinkingDelta(thinking=""),
        ProgressDelta(text="Reading the config "),
        ProgressDelta(text="first."),          # a chunked note stays ONE part
        ToolUseBlock(tool_use_id="t1", name="read_file", input={"path": "a"}),
        ToolResultBlock(tool_use_id="t1", content="ok", is_error=False),
        ProgressDelta(text="Found it. Editing now."),
        ToolUseBlock(tool_use_id="t2", name="edit_file", input={"path": "a"}),
        ToolResultBlock(tool_use_id="t2", content="ok", is_error=False),
        TextDelta(text="Done."),
    ])
    shape = [(p["type"], p.get("text")) for p in parts if p["type"] != "thought"]
    assert shape == [
        ("progress", "Reading the config first."),
        ("tool_use", None),
        ("tool_result", None),
        ("progress", "Found it. Editing now."),
        ("tool_use", None),
        ("tool_result", None),
        ("text", "Done."),
    ]


def test_saved_notes_never_reach_the_models_history(tmp_path, monkeypatch):
    """Display-only: the next request's history is built from `text` parts
    alone, so a saved note is never replayed to the model as its own words."""
    import json
    from server.routes import stream_request_parser as srp
    monkeypatch.setattr(srp.state, "chats_dir", str(tmp_path))
    (tmp_path / "c.json").write_text(json.dumps([
        {"sender": "User", "message": "fix it"},
        {"role": "assistant", "agent_id": "a1", "content": [
            {"type": "progress", "text": "Reading the config first."},
            {"type": "text", "text": "Done."},
        ]},
    ]), encoding="utf-8")
    history = srp._load_chat_history("c.json", "a1")
    flat = json.dumps(history)
    assert "Done." in flat
    assert "Reading the config first." not in flat


# ---------------------------------------------------------------------------
# Step 3 -- the frontend contract (static, the house convention: no JS runner;
# the real-browser proof is verification/opus55bridge_progress_browser.py)
# ---------------------------------------------------------------------------

from pathlib import Path as _Path

_REPO = _Path(__file__).resolve().parents[1]


def _js(rel: str) -> str:
    return (_REPO / rel).read_text(encoding="utf-8")


def test_saved_note_renders_through_the_text_path_on_reload():
    src = _js("js/renderer.js")
    assert "part.type === 'progress'" in src


def test_live_note_is_wired_to_the_text_stream_handlers():
    ctl = _js("js/features/streaming/stream-controller.js")
    for cb in ("onProgressStart", "onProgress:", "onProgressEnd"):
        assert cb in ctl, cb
    assert "export const progressHandlers" in _js(
        "js/features/streaming/handlers/text-stream.js")


def test_client_closes_the_note_before_reply_text():
    src = _js("js/services/rebuild_stream_client.js")
    assert "_progressActive" in src
    assert "onProgressEnd" in src


def test_negative_opus_5_empty_thinking_still_reaches_the_thought_path(monkeypatch):
    """Opus 5 (display "omitted", no progress class) keeps today's stream:
    its empty thinking deltas still arrive as ThinkingDelta."""
    out = _run(OPUS_5, RECORDED_UPDATES_RESPONSE[:5], monkeypatch)
    assert [e.thinking for e in out if isinstance(e, ThinkingDelta)] == ['']
    assert not any(isinstance(e, ProgressDelta) for e in out)
