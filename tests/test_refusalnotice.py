"""refusalnotice RN-1 -- a declined request is explained, and the model kept.

Plan: docs/PLANS/rebuild-engine/2026-09-26-refusalnotice-a-declined-request-is-explained-and-the-model-kept.md

Every provider's refusal reaches the chat as ONE typed event (``ModelRefusal``)
carrying the provider, the model id actually used, the plain-words policy
area, whether it came before any output or mid-stream, the unfinished text of
a mid-stream refusal, and the billing line for THAT provider. The chat file
keeps the unfinished text inside the refusal part (never as reply text, never
sent to a model again) and a retry block that names the same model.

Billing facts, read 2026-09-26 (quoted in the handback):
- Anthropic, build-with-claude/refusals-and-fallback, "How refusals are
  billed" (applies on the Claude API, Amazon Bedrock, Google Cloud, ...): a
  refusal before any output is billed when its category is "bio",
  "frontier_llm" or "reasoning_extraction"; "A refusal before any output in
  any other category, or with a null category, is not billed." "A mid-stream
  refusal bills the input tokens and the output already streamed at normal
  rates."
- Google Cloud Vertex AI pricing: "Prediction requests that lead to filtered
  responses are charged for the input only."
- Gemini API, OpenAI, DeepSeek ("The expense = number of tokens x price"),
  xAI: no refusal-specific rule; billing is by the tokens the provider
  reports for the request.
No live provider call and no real key anywhere in this file.
"""
from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from server.engine_rebuild.effort_system import EffortLevel
from server.engine_rebuild.model_router import ModelConfig, Provider, get_model_config
from server.engine_rebuild.refusal import make_refusal
from server.engine_rebuild.stream_events import (
    InputTokensUsed,
    ModelRefusal,
    OutputTokensUsed,
    TextDelta,
    ThinkingDelta,
    ToolResultBlock,
    ToolUseBlock,
    TurnComplete,
    TurnResult,
)
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext, stream_turn
from server.engine_rebuild.workload import WorkloadKind

OPUS_55 = "claude-opus-5-5"
CYBER = {"type": "refusal", "category": "cyber",
         "explanation": "This request was declined because it could enable cyber harm."}


def _cfg(model_id: str, provider: Provider | None = None) -> ModelConfig:
    cfg = get_model_config(model_id)
    if provider is not None:
        import dataclasses
        cfg = dataclasses.replace(cfg, provider=provider)
    return cfg


def _ctx(model_config: ModelConfig, workload=WorkloadKind.INTERACTIVE) -> TurnContext:
    return TurnContext(
        messages=({"role": "user", "content": "hello"},),
        system_blocks=("system",),
        enabled_tools=(),
        model_config=model_config,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.ADAPTIVE),
        effort_level=EffortLevel.HIGH,
        workload_kind=workload,
        session_id="refusalnotice",
        api_key="test-key",
        cache_breakpoints=(),
    )


def _turn(events, model_config: ModelConfig | None = None) -> list:
    """The real turn handler over a scripted bridge stream."""
    async def fake_stream(_ctx):
        for e in events:
            yield e

    cfg = model_config or _cfg(OPUS_55)

    async def collect():
        return [e async for e in stream_turn(_ctx(cfg), fake_stream)]

    return asyncio.run(collect())


def _one_refusal(out) -> ModelRefusal:
    found = [e for e in out if isinstance(e, ModelRefusal)]
    assert len(found) == 1, f"expected one refusal event, got {len(found)}"
    return found[0]


def _result(out) -> TurnResult:
    done = [e for e in out if isinstance(e, TurnComplete)]
    assert len(done) == 1
    return done[0].result


def _usage(inp=412, out=0):
    return [InputTokensUsed(tokens=inp), OutputTokensUsed(tokens=out)]


# ---------------------------------------------------------------------------
# Anthropic: the recorded stream through the REAL bridge (SDK constructor)
# ---------------------------------------------------------------------------

def _sdk(event_json: dict):
    from anthropic._models import construct_type
    from anthropic.types import RawMessageStreamEvent
    return construct_type(type_=RawMessageStreamEvent, value=event_json)


def _msg_start():
    return _sdk({"type": "message_start", "message": {
        "id": "msg_01", "type": "message", "role": "assistant",
        "model": OPUS_55, "content": [], "stop_reason": None,
        "stop_sequence": None, "usage": {"input_tokens": 412, "output_tokens": 0}}})


def _text_block(idx: int, text: str) -> list:
    return [
        _sdk({"type": "content_block_start", "index": idx,
              "content_block": {"type": "text", "text": ""}}),
        _sdk({"type": "content_block_delta", "index": idx,
              "delta": {"type": "text_delta", "text": text}}),
        _sdk({"type": "content_block_stop", "index": idx}),
    ]


def _msg_delta(stop_reason: str, stop_details, output_tokens=9):
    delta = {"stop_reason": stop_reason, "stop_sequence": None}
    if stop_details is not ...:
        delta["stop_details"] = stop_details
    return _sdk({"type": "message_delta", "delta": delta,
                 "usage": {"output_tokens": output_tokens}})


def _end():
    return _sdk({"type": "message_stop"})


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


def _anthropic_turn(sdk_events, monkeypatch, sent=None) -> list:
    """Real Anthropic bridge + real turn handler; ``sent`` collects the
    request params the provider would have received."""
    from server.engine_rebuild import anthropic_stream as mod
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)

    def _stream(**params):
        if sent is not None:
            sent.append(params)
        return _FakeStream(sdk_events)

    monkeypatch.setattr(mod.anthropic, "AsyncAnthropic",
                        lambda **_kw: SimpleNamespace(
                            messages=SimpleNamespace(stream=_stream)))

    async def collect():
        ctx = _ctx(_cfg(OPUS_55))
        return [e async for e in stream_turn(ctx, mod.stream_anthropic)]

    return asyncio.run(collect())


def test_refusal_before_any_output_carries_every_field(monkeypatch):
    out = _anthropic_turn([_msg_start(), _msg_delta("refusal", CYBER, 0), _end()],
                          monkeypatch)
    r = _one_refusal(out)
    assert r.provider == "anthropic"
    assert r.model == OPUS_55, "the model actually used, unchanged"
    assert r.category == "cyber" and r.area == "computer security"
    assert r.stage == "before_output"
    assert r.after_tool_call is False
    assert r.partial_text == ""
    assert r.billing_rule == "not_billed"
    assert r.billing.startswith("Not charged")
    assert "before it wrote anything" in r.message
    assert _result(out).stop_reason == "refusal"


def test_refusal_mid_stream_after_text_keeps_the_unfinished_text_marked(monkeypatch):
    out = _anthropic_turn([
        _msg_start(), *_text_block(0, "Sure, here is how you would start: first"),
        _msg_delta("refusal", CYBER), _end(),
    ], monkeypatch)
    r = _one_refusal(out)
    assert r.stage == "mid_stream"
    assert r.partial_text == "Sure, here is how you would start: first"
    assert r.billing_rule == "billed_so_far"
    assert "part-way" in r.message
    # the unfinished text is NOT the reply: the turn's answer stays empty
    assert _result(out).response_text == ""


@pytest.mark.parametrize("category", ["bio", "frontier_llm", "reasoning_extraction"])
def test_anthropic_billed_categories_before_output_are_charged(category):
    out = _turn([make_refusal("anthropic", category, None, "stop_reason=refusal"),
                 *_usage()])
    r = _one_refusal(out)
    assert r.billing_rule == "billed"
    assert r.billing.startswith("Charged")


@pytest.mark.parametrize("category", ["cyber", "general_harms", None])
def test_negative_anthropic_other_categories_before_output_are_not_charged(category):
    """Vendor: any other category, or a null one, is not billed."""
    out = _turn([make_refusal("anthropic", category, None, "stop_reason=refusal"),
                 *_usage()])
    assert _one_refusal(out).billing_rule == "not_billed"


def test_refusal_with_no_category_says_so_plainly():
    out = _turn([make_refusal("anthropic", None, None, "stop_reason=refusal"), *_usage()])
    r = _one_refusal(out)
    assert r.category == "" and r.area == ""
    assert "without naming a reason" in r.message


def test_unknown_category_reads_as_plain_words_and_never_crashes():
    """F5: generic plain words, never the vendor code as the headline; the
    code stays in ``category`` for a small secondary detail."""
    out = _turn([make_refusal("anthropic", "new_area_2027", None,
                              "stop_reason=refusal"), *_usage()])
    r = _one_refusal(out)
    assert r.area == "a safety area the provider did not name"
    assert r.category == "new_area_2027", "kept for the secondary detail"
    assert "new_area_2027" not in r.message and "new area 2027" not in r.message
    assert "a safety area the provider did not name" in r.message
    # Anthropic has not said whether it bills an area it has not listed yet
    assert r.billing_rule == "unknown"
    assert r.billing.startswith("May be charged")


def test_refusal_mid_stream_after_a_tool_call():
    out = _turn([
        ToolUseBlock(tool_use_id="toolu_1", name="read_file", input={"path": "a"}),
        make_refusal("anthropic", "cyber", None, "stop_reason=refusal"),
        *_usage(412, 30),
    ])
    r = _one_refusal(out)
    assert r.stage == "mid_stream"
    assert r.after_tool_call is True
    assert r.partial_text == ""
    assert "did not run" in r.message
    assert _result(out).tool_calls == ()


def test_refusal_after_text_and_a_tool_call_keeps_the_text():
    out = _turn([
        TextDelta(text="Let me look. "),
        ToolUseBlock(tool_use_id="toolu_1", name="read_file", input={"path": "a"}),
        make_refusal("anthropic", "cyber", None, "stop_reason=refusal"),
        *_usage(412, 30),
    ])
    r = _one_refusal(out)
    assert (r.stage, r.after_tool_call, r.partial_text) == ("mid_stream", True, "Let me look. ")


def test_thinking_before_the_refusal_counts_as_output():
    """Reasoning is streamed output and is billed as output tokens."""
    out = _turn([ThinkingDelta(thinking="Considering."),
                 make_refusal("anthropic", "cyber", None, "stop_reason=refusal"),
                 *_usage(412, 12)])
    r = _one_refusal(out)
    assert r.stage == "mid_stream" and r.partial_text == ""
    assert r.billing_rule == "billed_so_far"


def test_negative_usage_events_alone_do_not_make_it_mid_stream():
    out = _turn([*_usage(412, 0),
                 make_refusal("anthropic", "cyber", None, "stop_reason=refusal")])
    assert _one_refusal(out).stage == "before_output"


# ---------------------------------------------------------------------------
# Safety / finish reasons instead of stop_reason, and every other provider
# ---------------------------------------------------------------------------

def _gemini_bridge_events(chunks) -> list:
    from server.engine_rebuild import google_stream

    class _Models:
        @staticmethod
        async def generate_content_stream(*_a, **_kw):
            async def gen():
                for c in chunks:
                    yield c
            return gen()

    class _Client:
        def __init__(self, **_kw):
            self.aio = SimpleNamespace(models=_Models())

    cfg = ModelConfig(model_id="gemini-2.5-flash", provider=Provider.GOOGLE,
                      max_output_tokens=4096, supports_thinking=False,
                      supports_vision=False, supports_effort=False,
                      context_window=100_000)

    async def collect():
        return [e async for e in stream_turn(_ctx(cfg), google_stream.stream_google)]

    with patch.object(google_stream.genai, "Client", _Client):
        return asyncio.run(collect())


def _gemini_chunk(finish_reason=None, block_reason=None, text=None):
    from google.genai import types as gt
    candidates = None
    if finish_reason is not None or text is not None:
        content = gt.Content(role="model", parts=[gt.Part(text=text)]) if text else None
        candidates = [gt.Candidate(content=content, finish_reason=finish_reason)]
    feedback = (gt.GenerateContentResponsePromptFeedback(block_reason=block_reason)
                if block_reason else None)
    return gt.GenerateContentResponse(candidates=candidates, prompt_feedback=feedback)


def test_gemini_safety_finish_reason_mid_stream_through_the_real_bridge():
    out = _gemini_bridge_events([_gemini_chunk(text="Partial "),
                                 _gemini_chunk(finish_reason="SAFETY")])
    r = _one_refusal(out)
    assert r.provider == "google" and r.model == "gemini-2.5-flash"
    assert r.vendor_signal == "finishReason=SAFETY"
    assert r.stage == "mid_stream" and r.partial_text == "Partial "
    assert r.billing_rule == "tokens_reported"
    assert "Google" in r.billing


def test_gemini_blocked_prompt_is_before_output():
    out = _gemini_bridge_events([_gemini_chunk(block_reason="PROHIBITED_CONTENT")])
    r = _one_refusal(out)
    assert r.stage == "before_output" and r.category == "prohibited_content"


def test_vertex_filtered_reply_bills_the_input_only():
    from server.engine_rebuild.vertex_stream import _refusal_from_payload
    ev = _refusal_from_payload({"candidates": [{"finishReason": "SAFETY"}]})
    vertex_id = "publishers/google/models/gemini-2.5-flash"
    assert get_model_config(vertex_id).provider is Provider.VERTEX
    out = _turn([ev, *_usage(300, 0)], _cfg(vertex_id))
    r = _one_refusal(out)
    assert r.provider == "vertex"
    assert r.billing_rule == "input_only"
    assert "only for what was sent" in r.billing


@pytest.mark.parametrize("provider,model,event", [
    ("openai", "gpt-5", lambda: make_refusal("openai", None, "I can't help with that.",
                                             "delta.refusal")),
    ("deepseek", "deepseek-chat", lambda: make_refusal(
        "deepseek", "content_filter", None, "finish_reason=content_filter")),
    ("xai", "grok-4", lambda: make_refusal("xai", None, "Unable to help.", "delta.refusal")),
])
def test_token_billed_providers_name_the_counted_tokens(provider, model, event):
    out = _turn([event(), *_usage(400, 7)], _cfg(model))
    r = _one_refusal(out)
    assert r.provider == provider and r.model == model
    assert r.billing_rule == "tokens_reported"
    assert "400" in r.billing and "7" in r.billing


def test_a_refusal_with_the_models_own_words_does_not_claim_no_reason():
    out = _turn([make_refusal("openai", None, "I can't help with that.", "delta.refusal"),
                 *_usage(400, 7)], _cfg("gpt-5"))
    r = _one_refusal(out)
    assert "without naming a reason" not in r.message
    assert r.explanation == "I can't help with that."


def test_openai_compatible_bridge_serving_another_provider_names_that_provider():
    """openai_stream serves local and custom endpoints and always says
    "openai"; the notice names the provider the request really went to."""
    out = _turn([make_refusal("openai", None, "No.", "delta.refusal"), *_usage(5, 1)],
                _cfg("llama3.2:1b", Provider.OLLAMA))
    r = _one_refusal(out)
    assert r.provider == "ollama"
    assert r.billing_rule == "local"
    assert r.billing.startswith("No charge")


def test_unknown_provider_and_model_get_an_honest_unknown_line():
    out = _turn([make_refusal("openai", None, None, "finish_reason=content_filter"),
                 *_usage(5, 0)], _cfg("mystery-model-9", Provider.UNKNOWN))
    r = _one_refusal(out)
    assert r.provider == "openai", "an unknown platform keeps the bridge's name"
    assert r.model == "mystery-model-9"
    assert r.billing_rule == "unknown"


def test_custom_openai_compatible_endpoint_billing_is_unknown_not_openais():
    out = _turn([make_refusal("openai", None, "No.", "delta.refusal"), *_usage(5, 1)],
                _cfg("azure-reviewer-1", Provider.OPENAI_COMPAT))
    assert _one_refusal(out).billing_rule == "unknown"


def test_claude_on_another_platform_follows_anthropics_rule():
    """Vendor: the refusal billing rules apply on every platform."""
    out = _turn([make_refusal("anthropic", "cyber", None, "stop_reason=refusal"),
                 *_usage()], _cfg(OPUS_55, Provider.BEDROCK))
    r = _one_refusal(out)
    assert r.provider == "bedrock" and r.billing_rule == "not_billed"


def test_every_provider_has_a_billing_rule():
    """Enforcer for the closed provider set: a new Provider member without a
    billing entry fails here instead of reaching a person as a crash."""
    from server.engine_rebuild.refusal_billing import PLATFORM_RULES
    assert set(PLATFORM_RULES) == {p.value for p in Provider}


# ---------------------------------------------------------------------------
# No refusal channel: nothing shown, no false notice
# ---------------------------------------------------------------------------

def test_negative_a_model_with_no_refusal_channel_shows_no_notice():
    """Text that SOUNDS like a refusal is the model's answer, never parsed."""
    out = _turn([TextDelta(text="I can't help with that."), *_usage(5, 6)],
                _cfg("llama3.2:1b", Provider.OLLAMA))
    assert not any(isinstance(e, ModelRefusal) for e in out)
    assert _result(out).stop_reason == "end_turn"
    assert _result(out).response_text == "I can't help with that."


def test_negative_openai_chat_null_refusal_is_no_notice():
    from server.engine_rebuild.openai_stream import _dispatch_chunk
    from server.engine_rebuild.usage_gate import UsageGate
    chunk = {"choices": [{"index": 0, "delta": {"content": "ok", "refusal": None},
                          "finish_reason": "stop"}]}
    assert not any(isinstance(e, ModelRefusal)
                   for e in _dispatch_chunk(chunk, {}, UsageGate()))


# ---------------------------------------------------------------------------
# Two refusals in one turn
# ---------------------------------------------------------------------------

def test_two_refusal_pieces_in_one_turn_become_one_filled_event():
    out = _turn([
        make_refusal("openai", None, "I can't ", "delta.refusal"),
        make_refusal("openai", None, "help with that.", "delta.refusal"),
        *_usage(400, 7),
    ], _cfg("gpt-5"))
    r = _one_refusal(out)
    assert r.explanation == "I can't help with that."
    assert r.model == "gpt-5" and r.stage == "before_output"


def test_two_different_refusal_signals_in_one_turn_merge():
    out = _turn([
        make_refusal("openai", None, "I can't.", "delta.refusal"),
        make_refusal("openai", "content_filter", None, "finish_reason=content_filter"),
        *_usage(400, 3),
    ], _cfg("gpt-5"))
    r = _one_refusal(out)
    assert r.category == "content_filter" and r.explanation == "I can't."


# ---------------------------------------------------------------------------
# The wire and the chat file
# ---------------------------------------------------------------------------

NEW_FIELDS = ("model", "stage", "after_tool_call", "partial_text", "billing",
              "billing_rule", "input_tokens", "output_tokens")


def test_the_wire_carries_every_field_and_the_catalog_declares_it():
    from server.engine_rebuild.sse_event_catalog import WireEventCatalog
    from server.engine_rebuild.sse_format import format_sse_event
    out = _turn([TextDelta(text="Half"),
                 make_refusal("anthropic", "cyber", None, "stop_reason=refusal"),
                 *_usage(412, 3)])
    frame = format_sse_event(_one_refusal(out))
    payload = json.loads(frame.split("data: ", 1)[1].strip())
    for key in NEW_FIELDS:
        assert key in payload, key
    assert payload["model"] == OPUS_55 and payload["partial_text"] == "Half"
    entry = next(e for e in WireEventCatalog.json_schema()["events"]
                 if e["name"] == "model_refusal")
    schema = entry["payload_schema"]
    assert set(schema["properties"]) == set(payload), "catalog and wire agree"
    assert set(schema["required"]) == set(payload)


def _chat(tmp: str) -> Path:
    path = Path(tmp) / "chat.json"
    path.write_text(json.dumps([
        {"id": "msg_old", "sender": "User", "message": "earlier question"},
        {"id": "msg_ans", "role": "assistant", "agent_id": "claude-agent",
         "content": [{"type": "text", "text": "earlier answer"}]},
        {"id": "msg_user", "sender": "User", "message": "the refused ask",
         "attachments": [{"type": "image", "path": "relay/attachments/a.png",
                          "filename": "a.png", "mime": "image/png"}]},
    ]), encoding="utf-8")
    return path


def _pump(events, chat_path: Path, effort=EffortLevel.HIGH, *, model=OPUS_55,
          provider="anthropic", base_url="", effort_asked=""):
    """The real route loop (run_sse_loop) over turn-handler output."""
    import dataclasses
    from server.routes.engine_rebuild_stream import run_sse_loop

    async def agen():
        for e in events:
            yield e

    handler = MagicMock()
    frames: list[str] = []
    handler.wfile.write = lambda b: frames.append(b.decode("utf-8"))
    # shaped like the parser's AgentLoopConfig for the fields the route reads
    config = MagicMock()
    config.effort_level = effort
    config.model_config = dataclasses.replace(get_model_config(model),
                                              effort_asked=effort_asked)
    config.compilation_config = SimpleNamespace(provider=provider)
    config.base_url = base_url
    with patch("server.routes.engine_rebuild_stream.run_agent_session",
               return_value=agen()):
        parts, entry_id, _d, _s = run_sse_loop(
            handler=handler, config=config, tool_ctx=MagicMock(),
            dispatcher_fn=MagicMock(), chat_path=chat_path,
            agent_name="Claude", agent_id="claude-agent",
        )
    return parts, entry_id, frames


def _refused_mid_stream():
    return _turn([TextDelta(text="Sure, here is how you would start: first"),
                  make_refusal("anthropic", "cyber", None, "stop_reason=refusal"),
                  *_usage(412, 9)])


def test_route_saves_the_unfinished_text_inside_the_marked_refusal_part():
    from server.core.chat_io import load_chat_messages
    with tempfile.TemporaryDirectory() as tmp:
        chat_path = _chat(tmp)
        parts, entry_id, _f = _pump(_refused_mid_stream(), chat_path)
        assert [p["type"] for p in parts] == ["refusal"], "never a reply text part"
        part = parts[0]
        assert part["stage"] == "mid_stream"
        assert part["partial_text"] == "Sure, here is how you would start: first"
        assert part["model"] == OPUS_55
        assert part["billing_rule"] == "billed_so_far" and part["billing"]
        saved = {e["id"]: e for e in load_chat_messages(chat_path)[1]}[entry_id]
        assert saved["content"][0]["partial_text"] == part["partial_text"]


def test_the_unfinished_text_never_reaches_the_next_model_request():
    from server.engine_rebuild.chat_history_loader import load_chat_history
    with tempfile.TemporaryDirectory() as tmp:
        chat_path = _chat(tmp)
        _parts, entry_id, _f = _pump(_refused_mid_stream(), chat_path)
        for_model = load_chat_history(chat_path, exclude_errors=True)
        assert "Sure, here is how" not in json.dumps(for_model)
        assert [e.get("id") for e in for_model] == ["msg_old", "msg_ans"]


def test_negative_before_output_refusal_saves_no_unfinished_text():
    with tempfile.TemporaryDirectory() as tmp:
        out = _turn([make_refusal("anthropic", "cyber", None, "stop_reason=refusal"),
                     *_usage()])
        parts, _e, _f = _pump(out, _chat(tmp))
        assert parts[0]["stage"] == "before_output" and parts[0]["partial_text"] == ""


# ---------------------------------------------------------------------------
# Retry: same model, same settings; never a fallback, never another model
# ---------------------------------------------------------------------------

def _parse_retry(retry: dict, agent_record: dict):
    from server.routes import stream_request_parser as parser
    with patch.object(parser, "_resolve_agent_config", return_value=agent_record):
        config, _key, err = parser.parse_stream_request(dict(retry))
    assert err is None, err
    return config


def test_retry_request_names_the_same_model_and_settings():
    with tempfile.TemporaryDirectory() as tmp:
        parts, _e, _f = _pump(_refused_mid_stream(), _chat(tmp))
    retry = parts[0]["retry"]
    assert retry["model"] == OPUS_55 and retry["provider"] == "anthropic"
    assert retry["agent_id"] == "claude-agent"
    assert retry["effort_level"] == "high"
    assert retry["message"] == "the refused ask"
    assert retry["attachments"][0]["path"] == "relay/attachments/a.png"
    assert "api_key" not in json.dumps(parts[0]), "a key is never saved in a chat"
    # the agent's roster entry has since moved to another model: the retry
    # still runs on the model that refused, at the same effort
    moved = {"provider": "anthropic", "model": "claude-fable-5-1", "api_key": "k"}
    config = _parse_retry(retry, moved)
    assert config.model_config.model_id == OPUS_55
    assert config.effort_level is EffortLevel.HIGH


def test_negative_a_send_without_the_retry_pin_follows_the_roster():
    """Control for the test above: the pin is what keeps the model."""
    moved = {"provider": "anthropic", "model": "claude-fable-5-1", "api_key": "k"}
    config = _parse_retry({"message": "the refused ask", "agent_id": "claude-agent"}, moved)
    assert config.model_config.model_id == "claude-fable-5-1"


def test_retry_with_no_effort_level_leaves_effort_to_the_model():
    with tempfile.TemporaryDirectory() as tmp:
        parts, _e, _f = _pump(_refused_mid_stream(), _chat(tmp), effort=None)
    assert "effort_level" not in parts[0]["retry"]


def test_no_fallback_is_ever_requested_and_one_request_is_sent(monkeypatch):
    sent: list[dict] = []
    out = _anthropic_turn([_msg_start(), _msg_delta("refusal", CYBER, 0), _end()],
                          monkeypatch, sent)
    assert len(sent) == 1
    assert sent[0]["model"] == OPUS_55
    assert "fallbacks" not in sent[0]
    assert "fallback" not in json.dumps(sent[0].get("betas", [])).lower()
    assert "fallback" not in json.dumps(sent[0].get("extra_headers", {})).lower()
    assert _one_refusal(out).model == OPUS_55


# ---------------------------------------------------------------------------
# Headless runs: the run records the refusal and stops plainly
# ---------------------------------------------------------------------------

def test_headless_session_records_the_refusal_and_never_reroutes(tmp_path, monkeypatch):
    from server.engine_rebuild import agent_runner, anthropic_stream, api_client
    from server.engine_rebuild.agent_loop import AgentLoopConfig
    from server.engine_rebuild.assembler import PromptCompilationConfig
    from server.engine_rebuild.tool_base import ToolContext

    anthropic_stream.reset_cache_anchor_state()
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    sent: list[dict] = []
    responses = [
        [_msg_start(), _msg_delta("refusal", CYBER, 0), _end()],
        [_msg_start(), *_text_block(0, "must never be requested"),
         _msg_delta("end_turn", None), _end()],
    ]

    def _stream(**params):
        sent.append(params)
        return _FakeStream(responses.pop(0))

    monkeypatch.setattr(anthropic_stream.anthropic, "AsyncAnthropic",
                        lambda **_kw: SimpleNamespace(messages=SimpleNamespace(stream=_stream)))
    cc = PromptCompilationConfig(
        agent_name="a", agent_id="a-1", provider="anthropic", model=OPUS_55,
        project_root=str(tmp_path), relay_dir=str(tmp_path),
        enabled_tools=(), session_context={},
    )
    config = AgentLoopConfig(
        compilation_config=cc, model_config=get_model_config(OPUS_55),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.ADAPTIVE),
        effort_level=EffortLevel.HIGH, workload_kind=WorkloadKind.NONINTERACTIVE,
        messages=({"role": "user", "content": "do the thing"},),
        enabled_tools=(), session_id="refusalnotice-headless", api_key="test-key",
    )
    tool_ctx = ToolContext(session_id="refusalnotice-headless", agent_id="a-1",
                           working_dir=str(tmp_path), staging_area=None)

    async def dispatch(*_a, **_kw):
        raise AssertionError("no tool runs after a refusal")

    async def drain():
        return [e async for e in agent_runner.run_agent_session(config, tool_ctx, dispatch)]

    try:
        out = asyncio.run(drain())
    finally:
        anthropic_stream.reset_cache_anchor_state()
    assert len(sent) == 1, "the run stops that turn; nothing is re-sent"
    assert all(p["model"] == OPUS_55 for p in sent)
    r = _one_refusal(out)
    assert r.model == OPUS_55 and r.stage == "before_output"
    final = [e for e in out if isinstance(e, TurnComplete)][-1]
    assert final.result.stop_reason == "refusal"
    assert not any(isinstance(e, ToolResultBlock) for e in out)


def _brief(events, monkeypatch):
    from server.engine_rebuild.tools import brief_tool
    from server.engine_rebuild.tool_base import ToolContext

    async def fake_loop(_config):
        for e in events:
            yield e

    monkeypatch.setattr(brief_tool, "_load_relay_config",
                        lambda: {"summarizer": {"model": OPUS_55}})
    monkeypatch.setattr(brief_tool, "run_agent_loop", fake_loop)
    ctx = ToolContext(session_id="s", agent_id="a", working_dir=".", staging_area=None)
    return asyncio.run(brief_tool.BriefTool().execute({"content": "text"}, ctx))


def test_a_background_summary_run_reports_the_refusal_plainly(monkeypatch):
    refused = _turn([make_refusal("anthropic", "cyber", None, "stop_reason=refusal"),
                     *_usage()])
    result = _brief(refused, monkeypatch)
    assert result.is_error is True
    assert "declined" in result.content
    assert "computer security" in result.content
    assert "empty response" not in result.content
    assert OPUS_55 in result.content, "names the model it ran on"
    assert "still in the chat" not in result.content


def test_negative_an_empty_summary_is_still_reported_as_empty(monkeypatch):
    empty = [TurnComplete(result=TurnResult("", "", (), 5, 0, "end_turn",
                                            WorkloadKind.BACKGROUND))]
    result = _brief(empty, monkeypatch)
    assert result.is_error is True and "empty response" in result.content


# ---------------------------------------------------------------------------
# Failure part-way: a broken connection after a refusal
# ---------------------------------------------------------------------------

def _retry_run(first_attempt, monkeypatch):
    """The real retry wrapper; the first attempt yields ``first_attempt``
    then breaks with a retriable error, later attempts answer normally."""
    from server.engine_rebuild import api_client
    from server.engine_rebuild.stream_events import TurnError
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    calls = []

    async def fn(_ctx):
        calls.append(1)
        if len(calls) == 1:
            for e in first_attempt:
                yield e
            raise TurnError("connection_error", "dropped", retriable=True)
        yield TextDelta(text="second attempt")

    async def collect():
        return [e async for e in api_client._retry_on_transient(fn, _ctx(_cfg(OPUS_55)))]

    return calls, asyncio.run(collect())


def test_a_refusal_is_never_re_sent_when_the_connection_then_breaks(monkeypatch):
    refusal = make_refusal("anthropic", "cyber", None, "stop_reason=refusal")
    calls, out = _retry_run([refusal], monkeypatch)
    assert len(calls) == 1, "the refused request is not sent again"
    assert [type(e).__name__ for e in out] == ["ModelRefusal"]


def test_negative_a_break_without_a_refusal_is_still_retried(monkeypatch):
    calls, out = _retry_run([TextDelta(text="half")], monkeypatch)
    assert len(calls) == 2
    assert any(isinstance(e, TextDelta) and e.text == "second attempt" for e in out)


def test_turn_raising_after_a_refusal_still_ends_as_a_refusal():
    from server.engine_rebuild.stream_events import TurnError

    async def broken(_ctx):
        yield TextDelta(text="Half")
        yield make_refusal("anthropic", "cyber", None, "stop_reason=refusal")
        raise TurnError("connection_error", "dropped", retriable=False)

    async def collect():
        return [e async for e in stream_turn(_ctx(_cfg(OPUS_55)), broken)]

    out = asyncio.run(collect())
    assert not any(isinstance(e, TurnError) for e in out)
    r = _one_refusal(out)
    assert r.stage == "mid_stream" and r.partial_text == "Half"
    assert _result(out).stop_reason == "refusal"


def test_negative_turn_raising_without_a_refusal_is_an_error():
    from server.engine_rebuild.stream_events import TurnError

    async def broken(_ctx):
        yield TextDelta(text="Half")
        raise TurnError("connection_error", "dropped", retriable=False)

    async def collect():
        return [e async for e in stream_turn(_ctx(_cfg(OPUS_55)), broken)]

    out = asyncio.run(collect())
    assert any(isinstance(e, TurnError) for e in out)
    assert _result(out).stop_reason == "error"
    assert _result(out).response_text == "Half"


# ===========================================================================
# ADDENDUM 1 (Spec review NEEDS_REVISION, 2026-09-26): F1-F6
# ===========================================================================

# ---------------------------------------------------------------------------
# F1: only real output makes a refusal mid-stream; telemetry never does
# ---------------------------------------------------------------------------

def _msg_start_with_cache(read=2048, written=0):
    """message_start as Anthropic sends it on a cached request: the two cache
    fields ride the same usage block (the bridge emits CacheTokensUsed)."""
    return _sdk({"type": "message_start", "message": {
        "id": "msg_01", "type": "message", "role": "assistant",
        "model": OPUS_55, "content": [], "stop_reason": None,
        "stop_sequence": None, "usage": {
            "input_tokens": 412, "output_tokens": 0,
            "cache_creation_input_tokens": written,
            "cache_read_input_tokens": read}}})


def _anthropic_cached_turn(sdk_events, monkeypatch) -> list:
    from server.engine_rebuild import anthropic_stream
    anthropic_stream.reset_cache_anchor_state()
    try:
        return _anthropic_turn(sdk_events, monkeypatch)
    finally:
        anthropic_stream.reset_cache_anchor_state()


def test_f1_anthropic_cache_fields_before_the_refusal_stay_before_output(monkeypatch):
    from server.engine_rebuild.stream_events import CacheTokensUsed
    from server.engine_rebuild import anthropic_stream
    # the fixture really produces the telemetry event the finding is about
    seen: list = []
    real = anthropic_stream._read_cache_usage
    monkeypatch.setattr(anthropic_stream, "_read_cache_usage",
                        lambda u: seen.append(real(u)) or seen[-1])
    out = _anthropic_cached_turn([_msg_start_with_cache(), _msg_delta("refusal", CYBER, 0),
                                  _end()], monkeypatch)
    assert any(isinstance(e, CacheTokensUsed) for e in seen)
    r = _one_refusal(out)
    assert r.stage == "before_output"
    assert r.billing_rule == "not_billed", "a cache read is not output"


def test_f1_negative_anthropic_cache_fields_then_text_is_mid_stream(monkeypatch):
    out = _anthropic_cached_turn([_msg_start_with_cache(), *_text_block(0, "Sure, "),
                                  _msg_delta("refusal", CYBER), _end()], monkeypatch)
    r = _one_refusal(out)
    assert (r.stage, r.partial_text, r.billing_rule) == ("mid_stream", "Sure, ",
                                                         "billed_so_far")


def _gemini_usage_chunk(prompt=400, cached=256):
    from google.genai import types as gt
    return gt.GenerateContentResponse(
        candidates=None,
        usage_metadata=gt.GenerateContentResponseUsageMetadata(
            prompt_token_count=prompt, cached_content_token_count=cached,
            total_token_count=prompt))


def test_f1_gemini_usage_chunk_before_the_safety_finish_stays_before_output():
    out = _gemini_bridge_events([_gemini_usage_chunk(),
                                 _gemini_chunk(finish_reason="SAFETY")])
    r = _one_refusal(out)
    assert r.stage == "before_output" and r.partial_text == ""


def test_f1_negative_gemini_usage_then_text_then_safety_is_mid_stream():
    out = _gemini_bridge_events([_gemini_usage_chunk(), _gemini_chunk(text="Part "),
                                 _gemini_chunk(finish_reason="SAFETY")])
    r = _one_refusal(out)
    assert r.stage == "mid_stream" and r.partial_text == "Part "


def _vertex_turn(payloads: list) -> list:
    """The real Vertex bridge over SSE lines shaped like the live wire, and
    the real turn handler. httpx is patched; no request leaves the machine."""
    from unittest.mock import AsyncMock
    from server.engine_rebuild import vertex_stream

    lines: list[str] = []
    for p in payloads:
        lines += [f"data: {json.dumps(p)}", ""]

    async def _lines():
        for line in lines:
            yield line

    response = MagicMock()
    response.status_code = 200
    response.aiter_lines = _lines
    response.aread = AsyncMock(return_value=b"")
    stream_cm = MagicMock()
    stream_cm.__aenter__ = AsyncMock(return_value=response)
    stream_cm.__aexit__ = AsyncMock(return_value=None)
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    client.stream = MagicMock(return_value=stream_cm)

    vertex_id = "publishers/google/models/gemini-2.5-flash"
    ctx = TurnContext(
        messages=({"role": "user", "content": [{"type": "text", "text": "hello"}]},),
        system_blocks=(), enabled_tools=(), model_config=get_model_config(vertex_id),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED), effort_level=None,
        api_key="test-key",
    )

    async def collect():
        return [e async for e in stream_turn(ctx, vertex_stream.stream_vertex)]

    with patch.object(vertex_stream.httpx, "AsyncClient", return_value=client):
        return asyncio.run(collect())


_VERTEX_USAGE = {"promptTokenCount": 400, "cachedContentTokenCount": 256,
                 "totalTokenCount": 400}


def test_f1_vertex_usage_chunk_before_the_safety_finish_stays_before_output():
    out = _vertex_turn([
        {"usageMetadata": _VERTEX_USAGE, "modelVersion": "gemini-2.5-flash"},
        {"candidates": [{"finishReason": "SAFETY"}], "usageMetadata": _VERTEX_USAGE},
    ])
    r = _one_refusal(out)
    assert r.provider == "vertex" and r.stage == "before_output"
    assert r.billing_rule == "input_only"


def test_f1_negative_vertex_text_before_the_safety_finish_is_mid_stream():
    out = _vertex_turn([
        {"usageMetadata": _VERTEX_USAGE},
        {"candidates": [{"content": {"role": "model", "parts": [{"text": "Part "}]}}]},
        {"candidates": [{"finishReason": "SAFETY"}], "usageMetadata": _VERTEX_USAGE},
    ])
    r = _one_refusal(out)
    assert r.stage == "mid_stream" and r.partial_text == "Part "


def test_f1_a_future_telemetry_event_is_never_output():
    """Allow-list, not deny-list: an event type this code has never seen
    (a new telemetry receipt, say) does not make a refusal mid-stream."""
    from dataclasses import dataclass
    from server.engine_rebuild.stream_events import CacheTokensUsed

    @dataclass(frozen=True)
    class FutureTelemetry:
        value: int

    cache = CacheTokensUsed(cache_written_tokens=0, cache_read_tokens=10,
                            uncached_input_tokens=5, source_fields=())
    out = _turn([FutureTelemetry(1), cache,
                 make_refusal("anthropic", "cyber", None, "stop_reason=refusal"),
                 *_usage()])
    assert _one_refusal(out).stage == "before_output"


@pytest.mark.parametrize("event", [
    TextDelta(text="a"),
    ThinkingDelta(thinking="b"),
    ToolUseBlock(tool_use_id="toolu_1", name="read_file", input={}),
])
def test_f1_negative_each_real_output_event_makes_it_mid_stream(event):
    out = _turn([event, make_refusal("anthropic", "cyber", None, "stop_reason=refusal"),
                 *_usage()])
    assert _one_refusal(out).stage == "mid_stream"


def test_f1_negative_a_note_and_a_captured_block_are_output():
    from server.engine_rebuild.stream_events import ContentBlockCaptured, ProgressDelta
    for event in (ProgressDelta(text="Looking."),
                  ContentBlockCaptured(index=0, block={"type": "thinking",
                                                       "thinking": "x",
                                                       "signature": "s"})):
        out = _turn([event, make_refusal("anthropic", "cyber", None,
                                         "stop_reason=refusal"), *_usage()])
        assert _one_refusal(out).stage == "mid_stream", type(event).__name__


# ---------------------------------------------------------------------------
# F3: a stream the retry wrapper restarted forgets the thrown-away attempt
# ---------------------------------------------------------------------------

def _restarted_turn(first_attempt, second_attempt, monkeypatch) -> tuple:
    """Real retry wrapper under the real turn handler: attempt 1 yields
    ``first_attempt`` then breaks (retriable), attempt 2 yields the rest."""
    from server.engine_rebuild import api_client
    from server.engine_rebuild.stream_events import TurnError
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    calls: list[int] = []

    async def bridge(_ctx):
        calls.append(1)
        if len(calls) == 1:
            for e in first_attempt:
                yield e
            raise TurnError("connection_error", "dropped", retriable=True)
        for e in second_attempt:
            yield e

    def wrapped(ctx):
        return api_client._retry_on_transient(bridge, ctx)

    async def collect():
        return [e async for e in stream_turn(_ctx(_cfg(OPUS_55)), wrapped)]

    return calls, asyncio.run(collect())


def test_f3_refusal_before_output_on_the_retried_attempt_has_no_stale_text(monkeypatch):
    calls, out = _restarted_turn(
        [TextDelta(text="stale words "),
         ToolUseBlock(tool_use_id="toolu_1", name="read_file", input={})],
        [make_refusal("anthropic", "cyber", None, "stop_reason=refusal"), *_usage()],
        monkeypatch)
    assert len(calls) == 2
    r = _one_refusal(out)
    assert r.stage == "before_output"
    assert r.partial_text == "" and r.after_tool_call is False
    assert r.billing_rule == "not_billed"


def test_f3_negative_text_on_the_retried_attempt_is_the_only_partial_text(monkeypatch):
    _calls, out = _restarted_turn(
        [TextDelta(text="stale words ")],
        [TextDelta(text="fresh "), make_refusal("anthropic", "cyber", None,
                                                "stop_reason=refusal"), *_usage()],
        monkeypatch)
    r = _one_refusal(out)
    assert r.stage == "mid_stream" and r.partial_text == "fresh "


def test_f3_a_restarted_answer_keeps_only_the_attempt_that_finished(monkeypatch):
    from server.engine_rebuild.turn_handler import StreamRestarted
    _calls, out = _restarted_turn(
        [TextDelta(text="stale "),
         ToolUseBlock(tool_use_id="toolu_1", name="read_file", input={})],
        [TextDelta(text="whole answer"), *_usage(10, 3)], monkeypatch)
    result = _result(out)
    assert result.response_text == "whole answer"
    assert result.tool_calls == () and result.stop_reason == "end_turn"
    assert not any(isinstance(e, StreamRestarted) for e in out), "never forwarded"
    # keypool-c1a: the page is told in its place, once, with what was shown
    from server.engine_rebuild.stream_events import AttemptDropped
    assert [(e.attempt, e.shown) for e in out if isinstance(e, AttemptDropped)] == [(2, True)]


def test_f3_negative_an_unbroken_stream_keeps_all_its_text():
    out = _turn([TextDelta(text="one "), TextDelta(text="two"), *_usage(10, 3)])
    assert _result(out).response_text == "one two"


def test_f3_the_first_attempt_carries_no_restart_marker(monkeypatch):
    from server.engine_rebuild import api_client
    from server.engine_rebuild.turn_handler import StreamRestarted

    async def bridge(_ctx):
        yield TextDelta(text="fine")

    async def collect():
        return [e async for e in api_client._retry_on_transient(bridge, _ctx(_cfg(OPUS_55)))]

    assert not any(isinstance(e, StreamRestarted) for e in asyncio.run(collect()))
    _calls, out = _retry_run([TextDelta(text="half")], monkeypatch)
    assert [e.attempt for e in out if isinstance(e, StreamRestarted)] == [2]


# ---------------------------------------------------------------------------
# F4: Gemini / Vertex read the chunk's text before its finish reason
# ---------------------------------------------------------------------------

def test_f4_gemini_one_chunk_with_text_and_safety_is_mid_stream_and_keeps_the_text():
    out = _gemini_bridge_events([_gemini_chunk(finish_reason="SAFETY", text="Half an ")])
    r = _one_refusal(out)
    assert r.stage == "mid_stream" and r.partial_text == "Half an "


def test_f4_vertex_one_payload_with_text_and_safety_is_mid_stream_and_keeps_the_text():
    out = _vertex_turn([{"candidates": [{
        "content": {"role": "model", "parts": [{"text": "Half an "}]},
        "finishReason": "SAFETY"}], "usageMetadata": _VERTEX_USAGE}])
    r = _one_refusal(out)
    assert r.stage == "mid_stream" and r.partial_text == "Half an "


def test_f4_negative_gemini_safety_with_no_text_is_before_output():
    out = _gemini_bridge_events([_gemini_chunk(finish_reason="SAFETY")])
    assert _one_refusal(out).stage == "before_output"


def test_f4_negative_gemini_text_with_a_normal_stop_is_no_refusal():
    out = _gemini_bridge_events([_gemini_chunk(finish_reason="STOP", text="All done.")])
    assert not any(isinstance(e, ModelRefusal) for e in out)
    assert _result(out).response_text == "All done."


def test_f4_negative_gemini_blocked_prompt_with_usage_still_refuses():
    from google.genai import types as gt
    chunk = gt.GenerateContentResponse(
        candidates=None,
        prompt_feedback=gt.GenerateContentResponsePromptFeedback(block_reason="SAFETY"),
        usage_metadata=gt.GenerateContentResponseUsageMetadata(
            prompt_token_count=40, total_token_count=40))
    r = _one_refusal(_gemini_bridge_events([chunk]))
    assert r.stage == "before_output" and r.input_tokens == 40


# ---------------------------------------------------------------------------
# F5: a known category still names its area (control for the unknown test)
# ---------------------------------------------------------------------------

def test_f5_negative_a_known_category_names_its_area():
    out = _turn([make_refusal("anthropic", "cyber", None, "stop_reason=refusal"),
                 *_usage()])
    r = _one_refusal(out)
    assert r.area == "computer security"
    assert "(policy area: computer security)" in r.message
    assert "did not name" not in r.message


def test_f5_no_category_is_not_called_an_unnamed_area():
    r = _one_refusal(_turn([make_refusal("anthropic", None, None,
                                         "stop_reason=refusal"), *_usage()]))
    assert r.area == "" and "did not name" not in r.message


# ---------------------------------------------------------------------------
# F6: the retry carries the effort word the person picked
# ---------------------------------------------------------------------------

def _gpt5_refused():
    return _turn([make_refusal("openai", None, "I can't help with that.",
                               "delta.refusal"), *_usage(400, 7)], _cfg("gpt-5"))


def test_f6_retry_carries_an_openai_only_effort_word():
    """'minimal' is an OpenAI word with no EffortLevel label: the resolved
    level is None, yet the person asked for it, so the retry asks again."""
    with tempfile.TemporaryDirectory() as tmp:
        parts, _e, _f = _pump(_gpt5_refused(), _chat(tmp), effort=None,
                              model="gpt-5", provider="openai", effort_asked="minimal")
    retry = parts[0]["retry"]
    assert retry["effort_level"] == "minimal"
    config = _parse_retry(retry, {"provider": "openai", "model": "gpt-5", "api_key": "k"})
    assert config.model_config.effort_asked == "minimal"


def test_f6_the_asked_word_wins_over_the_resolved_level():
    with tempfile.TemporaryDirectory() as tmp:
        parts, _e, _f = _pump(_gpt5_refused(), _chat(tmp), effort=EffortLevel.HIGH,
                              model="gpt-5", provider="openai", effort_asked="xhigh")
    assert parts[0]["retry"]["effort_level"] == "xhigh"


def test_f6_negative_no_asked_word_falls_back_to_the_resolved_level():
    with tempfile.TemporaryDirectory() as tmp:
        parts, _e, _f = _pump(_gpt5_refused(), _chat(tmp), effort=EffortLevel.LOW,
                              model="gpt-5", provider="openai", effort_asked="")
    assert parts[0]["retry"]["effort_level"] == "low"


# ---------------------------------------------------------------------------
# F2: the retry runs where the refusal happened, or does not send at all
# ---------------------------------------------------------------------------

def _anthropic_retry_body() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        parts, _e, _f = _pump(_refused_mid_stream(), _chat(tmp))
    return parts[0]["retry"]


def _parse_err(retry: dict, agent_record):
    from server.routes import stream_request_parser as parser
    with patch.object(parser, "_resolve_agent_config", return_value=agent_record):
        config, key, err = parser.parse_stream_request(dict(retry))
    assert config is None and key is None, "the retry must not be built"
    return err


def _route_send(retry: dict, agent_record) -> tuple:
    """The real stream route: what it answers, and every run it starts."""
    from server.routes import engine_rebuild_stream as route
    from server.routes import stream_request_parser as parser
    answers: list = []
    runs: list = []
    with patch.object(parser, "_resolve_agent_config", return_value=agent_record), \
         patch.object(route, "send_json_response",
                      lambda _h, body, status=200: answers.append((status, body))), \
         patch.object(route, "run_agent_session",
                      lambda *a, **k: runs.append(1)):
        route._stream(MagicMock(), dict(retry))
    return answers, runs


def test_f2_the_retry_records_where_the_refusal_happened():
    retry = _anthropic_retry_body()
    assert retry["retry_of_refusal"] == {"provider": "anthropic", "model": OPUS_55,
                                         "endpoint": ""}


def test_f2_unchanged_agent_retry_sends_on_the_same_model():
    retry = _anthropic_retry_body()
    agent = {"provider": "anthropic", "model": OPUS_55, "api_key": "k"}
    from server.routes import stream_request_parser as parser
    with patch.object(parser, "_resolve_agent_config", return_value=agent):
        config, key, err = parser.parse_stream_request(dict(retry))
    assert err is None and key == "k"
    assert config.model_config.model_id == OPUS_55
    assert config.compilation_config.provider == "anthropic"


@pytest.mark.parametrize("now,now_words", [
    ({"provider": "openai", "model": "gpt-5", "api_key": "k"}, "OpenAI gpt-5"),
    ({"provider": "anthropic", "model": OPUS_55, "api_key": "k",
      "base_url": "https://proxy.example.com/v1"}, "proxy.example.com"),
    ({"provider": "ollama", "model": "llama3.2:1b"}, "Ollama llama3.2:1b"),
])
def test_f2_agent_moved_since_the_refusal_is_refused_plainly_and_nothing_sent(now, now_words):
    retry = _anthropic_retry_body()
    err = _parse_err(retry, now)
    assert err["error"] == "retry_target_changed"
    msg = err["message"]
    assert msg.startswith("This agent now uses ")
    assert now_words in msg
    assert "the retry needs Anthropic claude-opus-5-5" in msg
    answers, runs = _route_send(retry, now)
    assert runs == [], "no request is sent"
    assert answers == [(400, err)]


def test_f2_a_deleted_agent_is_refused_plainly():
    err = _parse_err(_anthropic_retry_body(), None)
    assert err["error"] == "retry_target_changed"
    assert "the retry needs Anthropic claude-opus-5-5" in err["message"]


def test_f2_a_custom_endpoint_refusal_retries_only_on_that_endpoint():
    base = "https://user:secret@proxy.example.com/v1/?token=abc"
    out = _turn([make_refusal("openai", None, "No.", "delta.refusal"), *_usage(5, 1)],
                _cfg("gpt-5"))
    with tempfile.TemporaryDirectory() as tmp:
        parts, _e, _f = _pump(out, _chat(tmp), effort=None, model="gpt-5",
                              provider="openai", base_url=base)
    retry = parts[0]["retry"]
    saved = json.dumps(parts[0])
    assert "secret" not in saved and "abc" not in saved, "no credential in the chat"
    assert retry["retry_of_refusal"]["endpoint"] == "https://proxy.example.com/v1"
    same = {"provider": "openai", "model": "gpt-5", "api_key": "k", "base_url": base}
    assert _parse_retry(retry, same).base_url == base
    # the same address without the trailing slash is the same place
    slash = dict(same, base_url="https://PROXY.example.com/v1")
    assert _parse_retry(retry, slash).model_config.model_id == "gpt-5"
    # back on the provider's own address: not where it was refused
    err = _parse_err(retry, {"provider": "openai", "model": "gpt-5", "api_key": "k"})
    assert "the provider's own address" in err["message"]
    assert "proxy.example.com" in err["message"]
    assert "secret" not in err["message"] and "abc" not in err["message"]


def test_f2_negative_a_plain_send_is_never_checked_against_a_refusal():
    moved = {"provider": "openai", "model": "gpt-5", "api_key": "k"}
    config = _parse_retry({"message": "hi", "agent_id": "a"}, moved)
    assert config.model_config.model_id == "gpt-5"


def test_f2_a_malformed_retry_pin_is_refused_not_crashed():
    agent = {"provider": "anthropic", "model": OPUS_55, "api_key": "k"}
    for pin in ({"provider": 3}, "anthropic", {"provider": "anthropic"}, []):
        err = _parse_err({"message": "hi", "retry_of_refusal": pin}, agent)
        assert (err["error"], err["field"]) == ("invalid_field", "retry_of_refusal"), pin
        assert "send the message again" in err["message"]


def test_f2_every_provider_has_a_plain_name():
    from server.routes.stream_refusal import PROVIDER_NAMES
    assert set(PROVIDER_NAMES) == {p.value for p in Provider}


def test_f1_every_stream_event_type_is_classified_output_or_not():
    """Enforcer for the closed allow-list: a stream event type added later
    fails here until someone decides whether it is model output (billed as
    written) or not (telemetry, loop and tool events)."""
    import typing
    from server.engine_rebuild import stream_events as se
    from server.engine_rebuild.turn_handler import _OUTPUT_EVENTS
    not_output = {
        se.ModelRefusal, se.InputTokensUsed, se.OutputTokensUsed, se.CacheTokensUsed,
        se.HandoffEvent, se.ToolResultBlock, se.UserQuestionEvent,
        se.ApprovalRequestEvent, se.ApprovalKeepAliveEvent, se.SafetyNoticeEvent,
        se.CompactionEvent, se.MicrocompactionEvent, se.ContextStatsEvent,
        se.ContextAnalysisEvent, se.ContextSuggestionsEvent,
        se.TurnComplete, se.TurnError,
        # mentionexpand: HyperRelay's own notes, sent before the first token.
        se.MentionNotesEvent,
        # modelsense: HyperRelay says it dropped a setting and retried; not model text.
        se.ModelNotice,
        # keypool-a2: HyperRelay's key-pool notices (rotated / waiting / paused); not model text.
        se.KeyRotated, se.KeyWaiting, se.PoolPaused,
        # keypool-c1a: HyperRelay says a model call is sent again; not model text.
        se.AttemptDropped,
        # keypool-c1b: HyperRelay says another key carries the reply on; not model text.
        se.StreamContinued,
        # slowwait: HyperRelay says the provider has not started yet; not model text.
        se.ProviderWaiting,
    }
    output = set(_OUTPUT_EVENTS)
    assert not (output & not_output)
    assert output | not_output == set(typing.get_args(se.StreamEvent))
