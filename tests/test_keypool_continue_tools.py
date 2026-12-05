"""keypool-c1f -- Continue across tool calls (GP7b job 4, part 1f).

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c1f-continue-across-tool-calls.md
(items 1-3 and 5-8, plan check folds 1-9; item 4 and the moved ``used_tools`` pin
are in tests/test_keypool_continue_request.py). A fake provider and fixture keys
drive every test, in a temporary folder; no network. The saved reply is written by
the real ``StreamParts`` from the events the tool loop yields; the request is built
by the real ``parse_stream_request``; the Continue runs through the route's
``run_sse_loop``, ``stream_turn``, ``api_client.stream_api_call`` and the pool.
"""
from __future__ import annotations

import ast
import base64
import json
import os
import re
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from server.core.chat_io import load_chat_messages
from server.engine_rebuild import api_client, google_stream, key_pool_stream as kps, stop_broker
from server.engine_rebuild import vertex_stream
from server.engine_rebuild.anthropic_cache_markers import normalize_message_content
from server.engine_rebuild.capabilities.detection import _TO_STORE
from server.engine_rebuild.effort_system import EffortLevel
from server.engine_rebuild.key_pool_continue import (
    CONTINUE_INSTRUCTION, continued_messages, drop_unanswered_calls, steps_taken, tool_steps_of,
)
from server.engine_rebuild.model_router import Provider, get_model_config
from server.engine_rebuild.model_notes import clock_note, with_clock_note
from server.engine_rebuild.openai_compat_history import translate_messages as openai_compat
from server.engine_rebuild.stream_events import (
    AttemptDropped, PoolPaused, TextDelta, ThinkingDelta, ToolResultBlock, ToolUseBlock,
    TurnComplete, TurnError, TurnResult,
)
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild import tool_turn_history as tth
from server.engine_rebuild.tool_turn_history import (
    STEP_KEY, build_tool_turn, step_record, tool_exchange,
)
from server.engine_rebuild.turn_handler import TurnContext, stream_turn
from server.engine_rebuild.workload import WorkloadKind
from server.routes import chat_history_writer as writer
from server.routes import stream_parts
from server.routes import stream_request_parser as parser_mod
from server.routes.shared_state import state

ROOT = Path(__file__).resolve().parent.parent
SESSION = "kpct-session"
AGENT = "gemini-agent"
PAUSED_ID = "msg_paused000"
ASKED_AT = "2026-01-01T00:00:00+00:00"
SIG_B64 = base64.b64encode(b"gemini-signature").decode("ascii")
SIGNED = {"type": "thinking", "thinking": "plan the read", "signature": "claude-signature"}


@pytest.fixture(autouse=True)
def _no_stale_stop():
    stop_broker.clear_stop(SESSION)
    yield
    stop_broker.clear_stop(SESSION)


def _pool_providers() -> list:
    """The providers a key pool serves, read from the pool's own list (the
    saved-key store ids the detection table maps to)."""
    return sorted({Provider(v) for v in _TO_STORE.values()}, key=lambda p: p.value)


def _config(provider):
    return SimpleNamespace(model_config=SimpleNamespace(provider=provider))


def _card():
    return {"type": stream_parts.POOL_CARD, "pool_id": "pool_w", "pool_name": "Work",
            "message": "Every key in Work is paused.", "reasons": [], "first_back_at": None,
            "stopped_by_you": False}


def _step(provider, call_id="t1", text="Let me look.", name="file_read", content="file body",
          is_error=False, calls=1):
    """One tool step as the tool loop yields it: its reasoning and text, the
    calls, the model call's end (with the captured blocks on Claude), and the
    results. Returns the events and what the loop builds from them mid-turn."""
    ids = [call_id] if calls == 1 else ["%s_%d" % (call_id, i) for i in range(calls)]
    gemini = provider in (Provider.GOOGLE, Provider.VERTEX)
    tools = [ToolUseBlock(tool_use_id=i, name=name, input={"path": "a.txt"},
                          provider_metadata={"gemini_thought_signature": SIG_B64} if gemini else None)
             for i in ids]
    blocks = ()
    if provider is Provider.ANTHROPIC:
        blocks = (dict(SIGNED), {"type": "text", "text": text}) + tuple(
            {"type": "tool_use", "id": i, "name": name, "input": {"path": "a.txt"}} for i in ids)
    result = TurnResult(response_text=text, thinking_text="plan the read", tool_calls=tuple(tools),
                        input_tokens=1, output_tokens=1, stop_reason="tool_use",
                        workload_kind=WorkloadKind.INTERACTIVE, content_blocks=blocks)
    results = [ToolResultBlock(tool_use_id=i, content=content, is_error=is_error) for i in ids]
    events = [ThinkingDelta(thinking="plan the read"), TextDelta(text=text), *tools,
              TurnComplete(result=result), *results]
    # Exactly what agent_runner appends mid-turn (agent_runner.py ~376 and ~654-663).
    mid_turn = [build_tool_turn(result, tools, provider),
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": r.tool_use_id,
                                              "content": r.content, "is_error": r.is_error}
                                             for r in results]}]
    return events, mid_turn


def _saved_parts(provider, *steps, tail=("The file says",), chat=None, config=None):
    """The parts the route saves for a reply that took ``steps`` and then
    paused on every key (``tail`` is the text after the last result)."""
    acc = stream_parts.StreamParts(chat_path=chat, entry_id=PAUSED_ID, sender="Gemini",
                                   target=AGENT, config=config or _config(provider))
    for events in steps:
        for event in events:
            acc.take(event)
    for text in tail:
        acc.take(TextDelta(text=text))
    acc.take(PoolPaused("pool_w", "Work", "Every key in Work is paused."))
    acc.finish()
    stream_parts.save_reply(chat, PAUSED_ID, "Gemini", AGENT, acc.parts, False)  # the route's seal
    return acc.parts


# =================================================================================
# Fold 1 / item 1: what a step saves, and the exchange it is sent again as
# =================================================================================

def test_a_step_saves_its_record_and_each_call_its_signature():
    events, _mid = _step(Provider.GOOGLE)
    parts = _saved_parts(Provider.GOOGLE, events)
    call = next(p for p in parts if p["type"] == "tool_use")
    assert call["provider_metadata"] == {"gemini_thought_signature": SIG_B64}
    assert call[STEP_KEY] == {"provider": "google", "blocks": []}
    events, _mid = _step(Provider.ANTHROPIC)
    call = next(p for p in _saved_parts(Provider.ANTHROPIC, events) if p["type"] == "tool_use")
    assert call[STEP_KEY]["provider"] == "anthropic" and call[STEP_KEY]["blocks"][0] == SIGNED
    assert "provider_metadata" not in call


def test_negative_a_refused_or_dropped_step_saves_no_record():
    """A model call that ended without tool calls (a refusal drops them) adds
    no record; a dropped attempt takes its call, record and all."""
    acc = stream_parts.StreamParts(chat_path=None, entry_id="m", sender="s", target=AGENT,
                                   config=_config(Provider.ANTHROPIC))
    acc.take(ToolUseBlock(tool_use_id="t9", name="file_read", input={}))
    acc.take(TurnComplete(result=TurnResult("", "", (), 0, 0, "refusal", WorkloadKind.INTERACTIVE)))
    assert STEP_KEY not in acc.parts[-1]
    acc = stream_parts.StreamParts(chat_path=None, entry_id="m", sender="s", target=AGENT,
                                   config=_config(Provider.ANTHROPIC))
    acc.take(ToolUseBlock(tool_use_id="t9", name="file_read", input={}))
    acc.take(AttemptDropped(attempt=2, shown=True, message="m"))
    assert not any(p.get("type") == "tool_use" for p in acc.parts)


def test_step_record_reads_the_provider_and_keeps_only_blocks():
    assert step_record(Provider.XAI, [SIGNED, "junk", None]) == {"provider": "xai", "blocks": [SIGNED]}
    assert step_record(None, ()) == {"provider": "", "blocks": []}


@pytest.mark.parametrize("provider", _pool_providers(), ids=lambda p: p.value)
def test_the_rebuilt_exchange_is_what_the_tool_loop_built_mid_turn(provider):
    """Every provider the pool serves: the saved step goes back exactly as the
    tool loop built it mid-turn -- the same builder, the same fields."""
    events, mid_turn = _step(provider)
    exchange, steps, reason = tool_exchange(_saved_parts(provider, events), provider,
                                            needs_signed=True, offered={"file_read"})
    assert reason == "" and steps == 1
    assert list(exchange) == mid_turn


def _anthropic(messages):
    content = normalize_message_content(messages)[0]["content"]
    assert content[0] == SIGNED                      # signed thinking first, unchanged
    return [b["type"] for b in content]


def _google(messages):
    contents = google_stream._translate_messages(messages)
    call = next(p for p in contents[0].parts if p.function_call is not None)
    assert call.thought_signature == b"gemini-signature"
    assert contents[1].parts[0].function_response.name == "file_read"
    return [c.role for c in contents]


def _vertex(messages):
    contents = vertex_stream._translate_messages(messages)
    call = next(p for p in contents[0]["parts"] if "functionCall" in p)
    assert call["thoughtSignature"] == SIG_B64
    return [c["role"] for c in contents]


def _openai_compatible(messages):
    wire = openai_compat((), messages)
    assert wire[0]["tool_calls"][0]["id"] == "t1"
    assert wire[1]["role"] == "tool" and wire[1]["tool_call_id"] == "t1"
    return [m["role"] for m in wire]


#: Each pool provider's own wire projection, read through its own bridge code.
PROJECTIONS = {
    Provider.ANTHROPIC: (_anthropic, ["thinking", "text", "tool_use"]),
    Provider.GOOGLE: (_google, ["model", "user"]),
    Provider.VERTEX: (_vertex, ["model", "user"]),
    Provider.OPENAI: (_openai_compatible, ["assistant", "tool"]),
    Provider.XAI: (_openai_compatible, ["assistant", "tool"]),
    Provider.DEEPSEEK: (_openai_compatible, ["assistant", "tool"]),
}


def test_every_pool_provider_has_its_wire_projection_checked():
    assert set(_pool_providers()) <= set(PROJECTIONS)


@pytest.mark.parametrize("provider", _pool_providers(), ids=lambda p: p.value)
def test_the_rebuilt_exchange_is_each_providers_own_shape_on_its_wire(provider):
    events, _mid = _step(provider)
    exchange, _steps, _reason = tool_exchange(_saved_parts(provider, events), provider,
                                              needs_signed=True)
    project, expected = PROJECTIONS[provider]
    assert project(exchange) == expected


# =================================================================================
# Fold 1 / item 2: a step saved before this build
# =================================================================================

def _old(parts):
    """The same parts as a build before this one saved them: no record, no
    signature (fold 1)."""
    out = []
    for part in parts:
        part = {k: v for k, v in part.items() if k not in (STEP_KEY, "provider_metadata")}
        out.append(part)
    return out


@pytest.mark.parametrize("provider", _pool_providers(), ids=lambda p: p.value)
def test_an_older_step_on_a_model_that_needs_its_fields_refuses_and_otherwise_runs(provider):
    """keypool-c1f-fix fold 2 (moved on purpose, the c1f spec review's nit 1):
    only a wire that replays signed reasoning refuses an older step while
    thinking is on; OpenAI-shaped wires replay nothing signed and run."""
    events, _mid = _step(provider)
    old = _old(_saved_parts(provider, events))
    signs = provider.value in tth.SIGNED_REASONING
    assert tool_exchange(old, provider, needs_signed=True)[2] == ("old_reply" if signs else "")
    exchange, steps, reason = tool_exchange(old, provider, needs_signed=False)
    assert reason == "" and steps == 1
    assert exchange[0]["content"] == [{"type": "text", "text": "Let me look."},
                                      {"type": "tool_use", "id": "t1", "name": "file_read",
                                       "input": {"path": "a.txt"}}]


@pytest.mark.parametrize("parts", [
    [{"type": "tool_use", "name": "file_read", "input": {}},
     {"type": "tool_result", "content": "x"}],
    [{"type": "tool_use", "id": "", "name": "file_read", "input": {}},
     {"type": "tool_result", "tool_use_id": "", "content": "x"}],
    [{"type": "tool_use", "id": "t1", "input": {}}, {"type": "tool_result", "tool_use_id": "t1"}],
    [{"type": "tool_result", "tool_use_id": "t1", "content": "x"}],
    [{"type": "tool_use", "id": "t1", "name": "a", "input": {}},
     {"type": "tool_use", "id": "t2", "name": "a", "input": {}},
     {"type": "tool_result", "tool_use_id": "t1"}, {"type": "text", "text": "x"},
     {"type": "tool_use", "id": "t3", "name": "a", "input": {}},
     {"type": "tool_result", "tool_use_id": "t3"}],
    [{"type": "tool_use", "id": "t1", "name": "a", "input": {}},
     {"type": "tool_use", "id": "t1", "name": "a", "input": {}},
     {"type": "tool_result", "tool_use_id": "t1"}, {"type": "tool_result", "tool_use_id": "t1"}],
], ids=["no_ids", "empty_ids", "no_name", "a_result_without_its_call",
        "a_call_unanswered_in_an_earlier_step", "an_id_used_twice"])
def test_a_saved_step_that_cannot_be_rebuilt_refuses(parts):
    """keypool-c1f-fix item 2 moved two cases out on purpose: a call left
    unanswered in the LAST step (``a_call_unanswered``, ``a_call_after_the_
    last_result``) never ran, so it is not a step and the reply heals
    (test_a_call_that_never_ran_is_not_a_step). One in an earlier step still
    refuses."""
    assert tool_steps_of(parts) == ([], "old_reply")
    assert tool_exchange(parts, Provider.OPENAI, needs_signed=False) == ((), 0, "old_reply")


# =================================================================================
# Edge cases of the exchange (plan "Edge cases"; folds 6, 7, 9)
# =================================================================================

def test_several_calls_in_one_step_go_back_as_one_pair():
    events, mid_turn = _step(Provider.OPENAI, calls=3)
    exchange, steps, _r = tool_exchange(_saved_parts(Provider.OPENAI, events), Provider.OPENAI,
                                        needs_signed=True)
    assert steps == 1 and list(exchange) == mid_turn
    assert [b["id"] for b in exchange[0]["content"] if b["type"] == "tool_use"] == [
        "t1_0", "t1_1", "t1_2"]
    assert [b["tool_use_id"] for b in exchange[1]["content"]] == ["t1_0", "t1_1", "t1_2"]


def test_three_steps_go_back_as_three_pairs_in_order():
    steps = [_step(Provider.GOOGLE, call_id="t%d" % i, text="step %d." % i)[0] for i in range(3)]
    parts = _saved_parts(Provider.GOOGLE, *steps)
    exchange, count, _r = tool_exchange(parts, Provider.GOOGLE, needs_signed=True)
    assert count == 3 == steps_taken(parts)
    assert [m["role"] for m in exchange] == ["assistant", "user"] * 3
    assert [m["content"][0]["text"] for m in exchange[0::2]] == ["step 0.", "step 1.", "step 2."]
    assert [m["content"][0]["tool_use_id"] for m in exchange[1::2]] == ["t0", "t1", "t2"]


def test_a_tool_that_errored_goes_back_as_an_error():
    events, _mid = _step(Provider.DEEPSEEK, content="no such file", is_error=True)
    exchange, _s, _r = tool_exchange(_saved_parts(Provider.DEEPSEEK, events), Provider.DEEPSEEK,
                                     needs_signed=False)
    assert exchange[1]["content"][0]["is_error"] is True
    assert exchange[1]["content"][0]["content"] == "no such file"


def test_a_very_large_result_goes_back_as_saved_after_the_mid_turn_trim():
    """The saved result is what the turn budget left mid-turn (it trims or
    offloads before the result is yielded and saved), so it goes back byte
    for byte -- no second trim, nothing lost."""
    big = "x" * 300_000
    events, mid_turn = _step(Provider.XAI, content=big)
    exchange, _s, _r = tool_exchange(_saved_parts(Provider.XAI, events), Provider.XAI,
                                     needs_signed=False)
    assert exchange[1]["content"][0]["content"] == big and list(exchange) == mid_turn


def test_a_picture_tool_result_goes_through_the_same_builder():
    picture = [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                            "data": "QUJD"}}, {"type": "text", "text": "a chart"}]
    for provider in (Provider.ANTHROPIC, Provider.OPENAI):
        events, mid_turn = _step(provider, content=picture)
        exchange, _s, _r = tool_exchange(_saved_parts(provider, events), provider, needs_signed=True)
        assert list(exchange) == mid_turn
    assert openai_compat((), exchange) == openai_compat((), tuple(mid_turn))


def test_text_before_the_first_call_and_text_between_calls_stay_in_the_step():
    parts = [{"type": "text", "text": "First. "},
             {"type": "tool_use", "id": "a", "name": "file_read", "input": {}, STEP_KEY: {}},
             {"type": "text", "text": "Then. "},
             {"type": "tool_use", "id": "b", "name": "file_read", "input": {}},
             {"type": "tool_result", "tool_use_id": "a"}, {"type": "tool_result", "tool_use_id": "b"},
             {"type": "progress", "text": "note"}, {"type": "text", "text": "kept"}]
    steps, _r = tool_steps_of(parts)
    assert len(steps) == 1 and steps[0]["text"] == "First. Then. "
    exchange, _n, _r = tool_exchange(parts, Provider.OPENAI, needs_signed=True)
    assert exchange[0]["content"][0] == {"type": "text", "text": "First. Then. "}


def test_a_reply_with_no_tool_steps_adds_no_exchange():
    assert tool_exchange([{"type": "text", "text": "hi"}, _card()], Provider.GOOGLE,
                         needs_signed=True) == ((), 0, "")


@pytest.mark.parametrize("change,reason", [
    (dict(offered={"file_write"}), "tools_changed"),
    (dict(provider=Provider.OPENAI), "tools_changed"),
    (dict(), ""),
], ids=["a_tool_no_longer_offered", "another_providers_ids", "same_provider_same_tools"])
def test_an_agent_changed_since_the_pause_is_checked(change, reason):
    events, _mid = _step(Provider.GOOGLE)
    parts = _saved_parts(Provider.GOOGLE, events)
    _ex, _n, got = tool_exchange(parts, change.get("provider", Provider.GOOGLE), needs_signed=True,
                                 offered=change.get("offered", {"file_read", "bash"}))
    assert got == reason


# =================================================================================
# The request: parse_stream_request
# =================================================================================

class FakeManager:
    def __init__(self, roster):
        self._roster = roster

    def _load_roster(self):
        pass


def _roster(provider="google"):
    members = [{"name": "Key %d" % i, "api_key": "fixture-key-%d" % i} for i in (1, 2)]
    return {"api_keys": [], "api_key_pools": [
        {"id": "pool_w", "name": "Work", "provider": provider, "members": members}]}


@pytest.fixture
def relay(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "relay_dir", str(tmp_path / "relay"))
    monkeypatch.setattr(state, "chats_dir", str(tmp_path))
    (tmp_path / "relay" / "attachments").mkdir(parents=True)
    return tmp_path


def _chat(folder: Path, parts, question=None) -> Path:
    path = folder / "chat.json"
    asked = {"id": "msg_user", "sender": "User", "message": "read a.txt", "turn_id": 1,
             "timestamp": ASKED_AT}
    asked.update(question or {})
    paused = {"id": PAUSED_ID, "role": "assistant", "sender": "Gemini", "author": "Gemini",
              "agent_id": AGENT, "target": AGENT, "timestamp": ASKED_AT, "content": parts,
              "completed": True, "interrupted": False, "turn_id": 2, "stop_reason": "pool_paused"}
    path.write_text(json.dumps([asked, paused]), encoding="utf-8")
    return path


def _parse(monkeypatch, *, model="gemini-2.5-flash", body=None, provider="google"):
    record = {"name": "Gem", "provider": provider, "model": model, "api_key_pool": "pool_w"}
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda data: record)
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m, *_a: False)
    monkeypatch.setattr(state, "get_agent_manager",
                        lambda relay_dir: FakeManager(_roster(provider)), raising=False)
    data = {"chat": "chat.json", "agent_id": AGENT, "continue_of": PAUSED_ID}
    data.update(body or {})
    return parser_mod.parse_stream_request(data)


def test_the_continues_request_carries_the_step_after_the_question(relay, monkeypatch):
    events, mid_turn = _step(Provider.GOOGLE)
    _chat(relay, _saved_parts(Provider.GOOGLE, events))
    config, _key, err = _parse(monkeypatch)
    assert err is None, err
    # toolsfirst S1: the saved question replays behind its own clock note.
    assert config.messages[0]["role"] == "user" and         config.messages[0]["content"] == with_clock_note("read a.txt", ASKED_AT)
    assert list(config.messages[1:]) == mid_turn


def test_the_parser_reads_the_models_need_from_its_resolved_profile(relay, monkeypatch):
    """gemini-2.5-flash reasons (an older step is refused in words);
    gemini-2.0-flash does not (the same step runs)."""
    events, _mid = _step(Provider.GOOGLE)
    _chat(relay, _old(_saved_parts(Provider.GOOGLE, events)))
    _config, _key, err = _parse(monkeypatch)
    assert err["reason"] == "old_reply"
    assert err["message"] == ("This reply was paused by an older version and cannot be continued; "
                              "send your question again.")
    assert writer.refusal_status(err) == 409
    config, _key, err = _parse(monkeypatch, model="gemini-2.0-flash")
    assert err is None and [m["role"] for m in config.messages] == ["user", "assistant", "user"]


def test_an_unknown_model_gets_the_route_knob_and_never_a_crash(relay, monkeypatch):
    """A model with no manifest row of its own runs at the safe floor, apart
    from its route's facts: a step saved by this build goes back with its
    signature; an older step is refused in words, never a crash, because the
    Google route's reasoning knob (reasonday-a) makes it a reasoning model --
    as gemini-2.5-flash is above. With the knob removed (a no-knob route) the
    older step is not refused for fields the floor does not ask for."""
    events, mid_turn = _step(Provider.GOOGLE)
    _chat(relay, _saved_parts(Provider.GOOGLE, events))
    config, _key, err = _parse(monkeypatch, model="gemini-9-ultra")
    assert err is None and list(config.messages[1:]) == mid_turn
    _chat(relay, _old(_saved_parts(Provider.GOOGLE, events)))
    _config, _key, err = _parse(monkeypatch, model="gemini-9-ultra")
    assert err["reason"] == "old_reply"
    from server.engine_rebuild.capabilities import resolver
    stripped = {r: {a: v for a, v in f.items() if a not in resolver.REASONING_AXES}
                for r, f in resolver.load_route_facts().items()}
    monkeypatch.setattr(resolver, "_cached_route_facts", lambda: stripped)
    config, _key, err = _parse(monkeypatch, model="gemini-9-ultra")
    assert err is None and [m["role"] for m in config.messages] == ["user", "assistant", "user"]


def test_an_older_chat_file_without_tool_ids_is_refused_in_words(relay, monkeypatch):
    _chat(relay, [{"type": "text", "text": "Hi"}, {"type": "tool_use", "name": "file_read"},
                  {"type": "tool_result", "content": "x"}, _card()])
    _config, _key, err = _parse(monkeypatch, model="gemini-2.0-flash")
    assert err["reason"] == "old_reply" and "older version" in err["message"]


def test_a_tool_no_longer_offered_is_refused_in_words(relay, monkeypatch):
    events, _mid = _step(Provider.GOOGLE)
    _chat(relay, _saved_parts(Provider.GOOGLE, events))
    _config, _key, err = _parse(monkeypatch, body={"enabled_tools": ["bash"]})
    assert err["reason"] == "tools_changed"
    assert err["message"] == writer.CONTINUE_REFUSALS["tools_changed"]


# =================================================================================
# Item 5 / folds 2-3: the question's pictures go with the Continue
# =================================================================================

PNG = b"\x89PNG fixture bytes"


def _picture(relay: Path, name="photo.png", data=PNG) -> dict:
    (relay / "relay" / "attachments" / name).write_bytes(data)
    return {"type": "image", "path": "relay/attachments/" + name, "filename": name,
            "mime": "image/png", "size": len(data)}


def _parse_with(relay, monkeypatch, question):
    _chat(relay, [{"type": "text", "text": "Hello wor"}, _card()], question=question)
    config, _key, err = _parse(monkeypatch)
    assert err is None, err
    return config


def _images(config):
    content = config.messages[0]["content"]
    return [] if isinstance(content, str) else [p for p in content if p.get("type") == "image"]


def test_a_picture_attached_to_the_question_goes_with_the_continue(relay, monkeypatch):
    config = _parse_with(relay, monkeypatch, {"attachments": [_picture(relay)]})
    assert _images(config) == [{"type": "image", "source": {
        "type": "base64", "media_type": "image/png", "data": base64.b64encode(PNG).decode()}}]
    assert config.messages[0]["content"][-1] == {"type": "text",
                                                 "text": with_clock_note("read a.txt", ASKED_AT)}
    told = [p["text"] for p in config.messages[0]["content"] if p.get("type") == "text"]
    assert "".join(told).count("[Sent ") == 1, "the clock note is said once: %s" % told
    assert config.mention_notes == ()


def test_an_inline_picture_keeps_its_place(relay, monkeypatch):
    att = _picture(relay)
    question = {"attachments": [att], "content_parts": [
        {"type": "text", "text": "before"}, {"type": "image", "path": att["path"],
                                             "filename": "photo.png"},
        {"type": "text", "text": "after"}]}
    config = _parse_with(relay, monkeypatch, question)
    # toolsfirst S1: the saved question's clock note stays in front of its parts
    # on a Continue too, as on the first send (stream_request_parser._keep_clock_note).
    assert [p["type"] for p in config.messages[0]["content"]] == ["text", "text", "image", "text"]
    assert config.messages[0]["content"][0] == {"type": "text", "text": clock_note(ASKED_AT)}


@pytest.mark.parametrize("make", ["gone", "dotdot", "absolute", "network", "failed_save",
                                  "no_path_inline"])
def test_a_picture_that_cannot_be_read_is_named_and_the_continue_runs(relay, monkeypatch, make,
                                                                     tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "secret.png"
    outside.write_bytes(b"SECRET BYTES")
    att = {"type": "image", "filename": "photo.png", "mime": "image/png"}
    question = {"attachments": [att]}
    if make == "gone":
        att["path"] = "relay/attachments/photo.png"
    elif make == "dotdot":
        rel = os.path.relpath(outside, relay / "relay" / "attachments")   # a real file, outside
        att["path"] = "relay/attachments/" + rel.replace("\\", "/")
        assert ".." in att["path"] and (relay / "relay" / "attachments" / rel).is_file()
    elif make == "absolute":
        att["path"] = str(outside)
    elif make == "network":
        att["path"] = "\\\\fileserver\\share\\photo.png"
    elif make == "no_path_inline":
        question = {"content_parts": [{"type": "image", "path": "", "filename": "photo.png"},
                                      {"type": "text", "text": "read a.txt"}]}
    else:
        att["note"] = "[Save Failed: disk full]"
    resolved: list = []
    real_resolve = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, *a, **k: resolved.append(str(self))
                        or real_resolve(self, *a, **k))
    config = _parse_with(relay, monkeypatch, question)
    assert _images(config) == []
    note = ("HyperRelay did not send the picture photo.png again: it is no longer saved in "
            "HyperRelay's attachments folder.")
    assert note in config.mention_notes                     # the person reads it
    told = [p["text"] for p in config.messages[0]["content"] if p.get("type") == "text"]
    assert any(note in t for t in told)                     # and so does the model
    assert "SECRET" not in json.dumps(config.messages)
    if make in ("network", "absolute"):                     # refused before anything is touched
        assert not any("fileserver" in r or "secret" in r for r in resolved)


def test_a_link_pointing_out_of_the_folder_is_not_followed(relay, monkeypatch, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside_link") / "secret.png"
    outside.write_bytes(b"SECRET BYTES")
    link = relay / "relay" / "attachments" / "photo.png"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError) as exc:
        pytest.skip("this machine cannot make a link: %s" % exc)
    config = _parse_with(relay, monkeypatch, {"attachments": [
        {"type": "image", "path": "relay/attachments/photo.png", "filename": "photo.png"}]})
    assert _images(config) == [] and "SECRET" not in json.dumps(config.messages)
    assert len(config.mention_notes) == 1


def test_a_folder_junction_pointing_out_of_the_folder_is_not_followed(relay, monkeypatch,
                                                                      tmp_path_factory):
    """The same guard through a folder junction, which Windows makes without
    the link privilege (so this machine proves it even where the file link
    above is skipped)."""
    _winapi = pytest.importorskip("_winapi")
    if not hasattr(_winapi, "CreateJunction"):
        pytest.skip("no folder junctions on this system")
    outside = tmp_path_factory.mktemp("outside_junction")
    (outside / "photo.png").write_bytes(b"SECRET BYTES")
    _winapi.CreateJunction(str(outside), str(relay / "relay" / "attachments" / "inside"))
    config = _parse_with(relay, monkeypatch, {"attachments": [
        {"type": "image", "path": "relay/attachments/inside/photo.png", "filename": "photo.png"}]})
    assert _images(config) == [] and "SECRET" not in json.dumps(config.messages)
    assert len(config.mention_notes) == 1


def test_a_picture_too_large_is_named_not_read(relay, monkeypatch):
    from server.routes import stream_request_continue as continue_mod   # moved there (c1f-fix item 5)
    monkeypatch.setattr(continue_mod, "MAX_PICTURE_BYTES", 4)
    config = _parse_with(relay, monkeypatch, {"attachments": [_picture(relay)]})
    assert _images(config) == []
    assert config.mention_notes == (
        "HyperRelay did not send the picture photo.png again: it is larger than 20 MB.",)


def test_a_non_picture_attachment_with_its_bytes_is_sent_as_stored(relay, monkeypatch):
    stored = {"type": "file", "filename": "notes.txt", "data": "data:image/png;base64,QUJD"}
    config = _parse_with(relay, monkeypatch, {"attachments": [stored]})
    assert _images(config)[0]["source"]["data"] == "QUJD"


def test_negative_a_question_with_no_attachments_adds_nothing(relay, monkeypatch):
    config = _parse_with(relay, monkeypatch, {"attachments": "not a list"})
    assert config.messages[0]["content"] == with_clock_note("read a.txt", ASKED_AT)
    assert config.mention_notes == ()


# =================================================================================
# Item 6 / fold 4: one table decides the status, for both checks
# =================================================================================

def test_the_status_table_covers_every_refusal():
    assert set(writer.CONTINUE_REFUSALS) | {"key_removed"} == set(writer.CONTINUE_REFUSAL_STATUS)
    assert writer.CONTINUE_REFUSAL_STATUS["not_found"] == 404
    assert {code for reason, code in writer.CONTINUE_REFUSAL_STATUS.items()
            if reason != "not_found"} == {409}
    assert writer.refusal_status({"error": "missing_field", "field": "message"}) == 400
    assert writer.refusal_status(None) == 400


@pytest.mark.parametrize("reason", sorted(writer.CONTINUE_REFUSAL_STATUS))
def test_the_table_answers_the_same_through_the_parser_and_the_claim(tmp_path, monkeypatch, reason):
    from server.routes import engine_rebuild_stream as route
    body = dict(writer.continue_refusal("not_found"), reason=reason)
    sent: list = []
    monkeypatch.setattr(route, "send_json_response",
                        lambda h, b, status=200: sent.append(status))
    monkeypatch.setattr(state, "chats_dir", str(tmp_path))
    monkeypatch.setattr(route, "parse_stream_request", lambda data: (None, None, body))
    route._stream(MagicMock(), {"chat": "chat.json", "continue_of": PAUSED_ID})
    monkeypatch.setattr(route, "parse_stream_request",
                        lambda data: (SimpleNamespace(key_pool=None), "k", None))
    monkeypatch.setattr(route, "claim_continue", lambda *a: (None, body))
    route._stream(MagicMock(), {"chat": "chat.json", "continue_of": PAUSED_ID})
    assert sent == [writer.CONTINUE_REFUSAL_STATUS[reason]] * 2


def test_two_devices_continuing_at_once_get_409_whoever_checks_first(relay, monkeypatch):
    """Device B's request arrives after device A claimed: the parser's read
    sees the claim (``busy``) -- 409, as A's lost claim would have been."""
    from server.routes import engine_rebuild_stream as route
    chat = _chat(relay, [{"type": "text", "text": "Hello wor"}, _card()])
    _config, _key, err = _parse(monkeypatch)
    assert err is None
    writer._claim_paused_reply(chat, PAUSED_ID, AGENT)            # device A
    _config, _key, err = _parse(monkeypatch)                       # device B, parser first
    assert err["reason"] == "busy" and writer.refusal_status(err) == 409
    assert stream_parts.claim_continue(chat, PAUSED_ID, AGENT, None)[1]["reason"] == "busy"
    sent: list = []
    monkeypatch.setattr(route, "send_json_response",
                        lambda h, b, status=200: sent.append((status, b["reason"])))
    route._stream(MagicMock(), {"chat": "chat.json", "agent_id": AGENT, "continue_of": PAUSED_ID})
    assert sent == [(409, "busy")]


def test_a_malformed_request_is_still_400(relay, monkeypatch):
    from server.routes import engine_rebuild_stream as route
    sent: list = []
    monkeypatch.setattr(route, "send_json_response", lambda h, b, status=200: sent.append(status))
    route._stream(MagicMock(), {"chat": "chat.json"})
    assert sent == [400]


# =================================================================================
# The done-test: every key failed after a tool call, then one is back
# =================================================================================

class FakeProvider:
    def __init__(self, **scripts):
        self.scripts = {k: list(v) for k, v in scripts.items()}
        self.asked: list = []

    async def __call__(self, context):
        self.asked.append(context.messages)
        for item in self.scripts.get(context.api_key) or [TextDelta(text="(no script)")]:
            yield item


def _run_continue(relay, monkeypatch, provider, *, session=None):
    """The route's own steps for a Continue: parse, claim, run_sse_loop, the
    final save, the release (engine_rebuild_stream._stream)."""
    from server.routes import engine_rebuild_stream as route
    chat = relay / "chat.json"
    config, _key, err = _parse(monkeypatch)
    assert err is None, err
    monkeypatch.setattr(google_stream, "stream_google", provider)
    claim, refusal = stream_parts.claim_continue(chat, PAUSED_ID, AGENT, config.key_pool)
    assert refusal is None, refusal
    context = TurnContext(messages=config.messages, system_blocks=("system",), enabled_tools=(),
                          model_config=config.model_config,
                          thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED), session_id=SESSION,
                          api_key=config.key_pool.current().api_key, key_pool=config.key_pool)

    async def streamed(*a, **k):
        async for event in stream_turn(context, api_client.stream_api_call):
            yield event
    handler = MagicMock()
    tool_ctx = MagicMock()
    tool_ctx.session_id = SESSION
    run_config = SimpleNamespace(key_pool=config.key_pool, model_config=config.model_config)
    try:
        with patch.object(route, "run_agent_session", side_effect=session or streamed):
            parts, entry_id, gone, stopped = route.run_sse_loop(
                handler=handler, config=run_config, tool_ctx=tool_ctx, dispatcher_fn=MagicMock(),
                chat_path=chat, agent_name="Gemini", agent_id=AGENT, resume=claim["entry"])
        stream_parts.save_reply(chat, entry_id, "Gemini", AGENT, parts, gone or stopped)
    finally:
        stream_parts.release_continue(chat, claim["entry"]["id"])
    return config, next(e for e in load_chat_messages(chat)[1] if e.get("id") == PAUSED_ID)


def test_done_test_continue_resumes_the_reply_with_the_tool_results_in_the_request(relay,
                                                                                   monkeypatch):
    events, mid_turn = _step(Provider.GOOGLE)
    chat = _chat(relay, [])
    _saved_parts(Provider.GOOGLE, events, chat=chat)              # the stream saves it paused
    paused = next(e for e in load_chat_messages(chat)[1] if e.get("id") == PAUSED_ID)
    assert paused["stop_reason"] == "pool_paused" and paused["content"][-1]["type"] == "key_pool_paused"
    provider = FakeProvider(**{"fixture-key-1": [TextDelta(text=" more.")]})
    config, entry = _run_continue(relay, monkeypatch, provider)
    asked = provider.asked[0]
    assert asked == continued_messages(config.messages, "The file says")
    assert list(asked[1:3]) == mid_turn                           # the tool results, as sent mid-turn
    assert asked[-1]["content"][0]["text"] == CONTINUE_INSTRUCTION
    texts = [p["text"] for p in entry["content"] if p["type"] == "text"]
    assert texts == ["Let me look.", "The file says more."]
    assert [p["type"] for p in entry["content"]] == ["thought", "text", "tool_use", "tool_result",
                                                      "text"]
    assert entry["completed"] is True and "stop_reason" not in entry


def test_a_pause_right_after_a_tool_result_starts_a_fresh_step(relay, monkeypatch):
    events, mid_turn = _step(Provider.GOOGLE)
    chat = _chat(relay, [])
    _saved_parts(Provider.GOOGLE, events, tail=(), chat=chat)
    provider = FakeProvider(**{"fixture-key-1": [TextDelta(text="It says hello.")]})
    config, entry = _run_continue(relay, monkeypatch, provider)
    assert provider.asked[0] == config.messages                    # no kept text, no continue ask
    assert provider.asked[0][-1]["role"] == "user" and list(provider.asked[0][1:]) == mid_turn
    assert [p["text"] for p in entry["content"] if p["type"] == "text"] == [
        "Let me look.", "It says hello."]


def test_the_tool_ceiling_counts_the_steps_the_reply_already_took(monkeypatch):
    from server.routes import engine_rebuild_stream as route
    from server.routes import stream_request_continue as continue_mod
    for module in (route, continue_mod):      # keypool-c1g item 1: a Continue reads continue_mod's
        monkeypatch.setattr(module, "read_tool_ceiling", lambda relay_dir: 5)
    steps = [_step(Provider.GOOGLE, call_id="t%d" % i)[0] for i in range(3)]
    resume = {"id": PAUSED_ID, "content": _saved_parts(Provider.GOOGLE, *steps)}
    assert route._entry_and_tool_ceiling(resume) == (PAUSED_ID, 2)
    for module in (route, continue_mod):
        monkeypatch.setattr(module, "read_tool_ceiling", lambda relay_dir: 2)
    assert route._entry_and_tool_ceiling(resume) == (PAUSED_ID, 0)
    entry_id, ceiling = route._entry_and_tool_ceiling(None)       # a new reply: the whole ceiling
    assert entry_id.startswith("msg_") and ceiling == 2


# =================================================================================
# Item 7: undo after a continued reply that wrote a file
# =================================================================================

def test_undo_after_a_continued_reply_puts_the_file_back(tmp_path, monkeypatch):
    from server.engine_rebuild.edit_log import get_default_edit_log
    from server.engine_rebuild.staging import StagingArea
    from server.routes import shared_state
    from server.routes.engine_rebuild_revert_execute import execute_revert_action
    chats = tmp_path / "chats"
    chats.mkdir()
    (tmp_path / "relay" / "attachments").mkdir(parents=True)
    monkeypatch.setattr(state, "relay_dir", str(tmp_path / "relay"))
    monkeypatch.setattr(state, "chats_dir", str(chats))
    monkeypatch.setattr(shared_state.state, "project_uuid", tmp_path.name, raising=False)
    monkeypatch.setattr(shared_state.state, "active_project_root", str(tmp_path), raising=False)
    monkeypatch.setattr(shared_state.state, "get_active_project_root", lambda: str(tmp_path),
                        raising=False)
    target = tmp_path / "notes.txt"
    target.write_text("as it was", encoding="utf-8")
    session_id = "kpct-undo-%s" % uuid.uuid4().hex
    events, _mid = _step(Provider.GOOGLE)
    _saved_parts(Provider.GOOGLE, events, chat=_chat(chats, []))

    async def wrote_a_file(*a, **k):
        yield TextDelta(text=" -- I will write it.")
        call = ToolUseBlock(tool_use_id="w1", name="file_write", input={"path": "notes.txt"})
        yield call
        yield TurnComplete(result=TurnResult(" -- I will write it.", "", (call,), 0, 0, "tool_use",
                                             WorkloadKind.INTERACTIVE))
        area = StagingArea(str(tmp_path))                          # the write tool's own path
        area.set_session_context(session_id)
        area.stage_write(str(target), "changed by the continue")
        area.commit()
        yield ToolResultBlock(tool_use_id="w1", content="written")
        yield TextDelta(text="Done.")
    try:
        _config, entry = _run_continue(chats, monkeypatch, None,
                                       session=wrote_a_file)
        assert target.read_text(encoding="utf-8") == "changed by the continue"
        assert entry["completed"] is True and entry["id"] == PAUSED_ID
        outcome = execute_revert_action(scope="fork_and_rewind", chat_file="chat.json",
                                        session_id=session_id, chats_dir=str(chats),
                                        working_dir=str(tmp_path), at_message_index=0)
        assert outcome.status == "ok", outcome
        assert target.read_text(encoding="utf-8") == "as it was"
    finally:
        get_default_edit_log().reset_session(session_id)


# =================================================================================
# A restart during the Continue (c1d's restore still holds)
# =================================================================================

def test_a_restart_during_a_continue_keeps_the_steps_and_the_new_text_paused(relay, monkeypatch):
    events, _mid = _step(Provider.GOOGLE)
    chat = _chat(relay, [])
    _saved_parts(Provider.GOOGLE, events, chat=chat)
    claim, _r = writer._claim_paused_reply(chat, PAUSED_ID, AGENT)
    acc = stream_parts.StreamParts(chat_path=chat, entry_id=PAUSED_ID, sender="Gemini",
                                   target=AGENT, config=_config(Provider.GOOGLE),
                                   resume=claim["entry"])
    acc.take(TextDelta(text=" more"))                             # drafted, then the server dies
    boot = relay / "relay_boot"
    (boot / "chats").mkdir(parents=True)
    (boot / "chats" / "chat.json").write_text(chat.read_text(encoding="utf-8"), encoding="utf-8")
    writer._recovery_scan_at_boot(boot)
    entry = next(e for e in load_chat_messages(boot / "chats" / "chat.json")[1]
                 if e.get("id") == PAUSED_ID)
    assert entry["completed"] is True and entry["stop_reason"] == "pool_paused"
    assert [p["type"] for p in entry["content"]] == ["thought", "text", "tool_use", "tool_result",
                                                      "text", "key_pool_paused"]
    assert entry["content"][2][STEP_KEY]["provider"] == "google"
    assert tool_exchange(entry["content"], Provider.GOOGLE, needs_signed=True)[2] == ""


def test_an_error_after_a_new_tool_step_keeps_the_step_and_pauses_again(relay, monkeypatch):
    """Item 4 with tools: the Continue ran a tool, then every key gets an
    error -- the new step stays and the next Continue sends both steps."""
    events, _mid = _step(Provider.GOOGLE)
    _saved_parts(Provider.GOOGLE, events, chat=_chat(relay, []))
    second, _m = _step(Provider.GOOGLE, call_id="t2", text=" next")

    async def tool_then_error(*a, **k):
        for event in second[1:]:
            yield event
        yield TurnError("client_error", "400 bad", retriable=False, status=400)
    _config, entry = _run_continue(relay, monkeypatch, None, session=tool_then_error)
    assert entry["content"][-1]["type"] == "key_pool_paused" and entry["stop_reason"] == "pool_paused"
    assert steps_taken(entry["content"]) == 2


# =================================================================================
# Item 8: the long functions shrink; no file passes 700
# =================================================================================

def _length(path: str, name: str) -> int:
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name)
    return node.end_lineno - node.lineno + 1


def test_the_long_functions_end_shorter_and_no_file_passes_700():
    assert _length("server/routes/engine_rebuild_stream.py", "run_sse_loop") < 178
    assert _length("server/routes/engine_rebuild_stream.py", "_stream_parsed") < 198
    # keypool-c1f-fix fold 3 (moved on purpose): the sec-9 limit itself, not "shorter".
    assert _length("server/routes/stream_request_parser.py", "parse_stream_request") <= 120
    for path in ("server/routes/chat_history_writer.py", "server/routes/stream_request_parser.py",
                 "server/routes/stream_request_continue.py",
                 "server/routes/engine_rebuild_stream.py", "server/routes/stream_parts.py",
                 "server/engine_rebuild/key_pool_continue.py",
                 "server/engine_rebuild/key_pool_stream.py",
                 "server/engine_rebuild/tool_turn_history.py"):
        assert len((ROOT / path).read_text(encoding="utf-8").splitlines()) <= 700, path


def test_the_continue_module_is_reached_and_imports_nothing_from_the_parser():
    """keypool-c1f-fix item 5 / minor 10: the Continue reading lives in its
    own module, the parser reaches it, and it never imports the parser."""
    from server.routes import stream_request_continue as continue_mod
    tree = ast.parse((ROOT / "server/routes/stream_request_continue.py").read_text(encoding="utf-8"))
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    imported |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert not any("stream_request_parser" in (m or "") for m in imported)
    for name in ("continue_turn", "continue_request", "continue_pictures", "with_picture_notes"):
        assert getattr(parser_mod, name) is getattr(continue_mod, name), name


# =================================================================================
# keypool-c1f-fix: no dead-end Continue
# Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c1f-fix-no-dead-end-continue.md
# (items 1-4, plan check folds 1-5, minors 7-9). The CQ review's two dead ends are
# replayed through the route's run_sse_loop and the REAL tool loop
# (agent_runner.run_agent_session, its tool ceiling included); only the model call
# is faked.
# =================================================================================

def _ceiling(relay, ticks):
    """relay/config.json as the person sets the tool ceiling: a number, "off"
    (the ceiling switched off: unlimited) or None (no file: the default 25)."""
    cfg = relay / "relay" / "config.json"
    if ticks is None:
        cfg.unlink(missing_ok=True)
        return
    flags = ({"agentic_max_ticks_enabled": False} if ticks == "off"
             else {"agentic_max_ticks_enabled": True, "agentic_max_ticks": ticks})
    cfg.write_text(json.dumps({"feature_flags": flags}), encoding="utf-8")


def _paused(relay, n_steps, *, tail=("The file says",), extra=(), provider=Provider.GOOGLE,
            config=None):
    """A reply saved paused by the real StreamParts after ``n_steps`` finished
    tool steps, then ``extra`` events (a call that never ran), then ``tail``."""
    chat = _chat(relay, [])
    steps = [_step(provider, call_id="t%d" % i)[0] for i in range(1, n_steps + 1)]
    if extra:
        steps.append(list(extra))
    _saved_parts(provider, *steps, tail=tail, chat=chat, config=config)
    return chat


def _never_ran(call_id="t9", text="Next I read b.txt."):
    """A call the model made that never ran (the limit or an error came first)."""
    events = [ToolUseBlock(tool_use_id=call_id, name="file_read", input={"path": "b.txt"},
                           provider_metadata={"gemini_thought_signature": SIG_B64})]
    return ([TextDelta(text=text)] if text else []) + events


def _calls_then(calls, end):
    """One model call: text, ``calls`` tool calls, then ``end`` -- a
    ``TurnComplete`` (the call finished) or an error."""
    tools = [ToolUseBlock(tool_use_id="n%d" % i, name="file_read", input={"path": "c.txt"})
             for i in range(calls)]
    if end == "complete":
        end = TurnComplete(result=TurnResult(" and then", "", tuple(tools), 1, 1, "tool_use",
                                             WorkloadKind.INTERACTIVE))
    return [TextDelta(text=" and then")] + tools + [end]


def _bad(n=0):
    return TurnError("client_error", "400 bad request %d" % n, retriable=False, status=400)


def _real_continue(relay, monkeypatch, *model_calls, model="gemini-2.5-flash"):
    """A Continue through the route's own steps -- parse, claim, run_sse_loop,
    the final save, the release -- with the REAL tool loop; each of
    ``model_calls`` is one model call's events. Returns the chat's entries."""
    from server.engine_rebuild import agent_runner
    from server.routes import engine_rebuild_stream as route
    chat = relay / "chat.json"
    config, _key, err = _parse(monkeypatch, model=model)
    assert err is None, err
    calls = [list(c) for c in model_calls]

    async def model_call(_config):
        for event in calls.pop(0):
            yield event
    monkeypatch.setattr(agent_runner, "run_agent_loop", model_call)
    claim, refusal = stream_parts.claim_continue(chat, PAUSED_ID, AGENT, config.key_pool)
    assert refusal is None, refusal
    tool_ctx = MagicMock()
    tool_ctx.session_id = SESSION
    try:
        parts, entry_id, gone, stopped = route.run_sse_loop(
            MagicMock(), config, tool_ctx, MagicMock(), chat_path=chat, agent_name="Gemini",
            agent_id=AGENT, resume=claim["entry"])
        stream_parts.save_reply(chat, entry_id, "Gemini", AGENT, parts, gone or stopped)
    finally:
        stream_parts.release_continue(chat, claim["entry"]["id"])
    return load_chat_messages(chat)[1]


def _reply(entries):
    return next(e for e in entries if e.get("id") == PAUSED_ID)


def _texts_of(entry):
    return [p["text"] for p in entry["content"] if p["type"] == "text"]


def _unanswered(parts):
    answered = {p.get("tool_use_id") for p in parts if p.get("type") == "tool_result"}
    return [p["id"] for p in parts if p.get("type") == "tool_use" and p.get("id") not in answered]


# -- Item 1: a Continue that hits the tool limit ends finished ---------------------

@pytest.mark.parametrize("calls", [1, 2])
def test_done_test_a_continue_that_hits_the_tool_limit_ends_finished_with_its_notice(
        relay, monkeypatch, calls):
    """The CQ review's finding 1, replayed: the reply took the whole ceiling
    and paused inside its final text; its Continue calls a tool and the real
    tool loop answers ``max_tool_iterations`` -- the reply ends finished, its
    notice saved after it, no card, and Continue is not offered again."""
    _ceiling(relay, 1)
    _paused(relay, 1)
    entries = _real_continue(relay, monkeypatch, _calls_then(calls, "complete"))
    reply = _reply(entries)
    assert reply["completed"] is True and reply["interrupted"] is False
    assert "stop_reason" not in reply and "paused_card" not in reply
    assert not any(p["type"] == "key_pool_paused" for p in reply["content"])
    assert _texts_of(reply)[-1] == "The file says and then"
    assert [e.get("role") for e in entries[1:]] == ["assistant", "error"]
    assert "ceiling" in entries[-1]["message"]
    _config, _key, err = _parse(monkeypatch)
    assert err["reason"] == "finished"


def test_negative_a_new_reply_that_hits_the_tool_limit_is_unchanged():
    """Pinned: a reply that is not a Continue keeps today's shape at the
    limit -- the call it made stays, nothing is added."""
    acc = stream_parts.StreamParts(chat_path=None, entry_id="msg_new", sender="Gemini",
                                   target=AGENT, config=_config(Provider.GOOGLE))
    for event in _calls_then(1, "complete"):
        acc.take(event)
    acc.take(TurnError("max_tool_iterations", "ceiling", retriable=False))
    acc.finish()
    acc.end_continue(shown=True)
    assert [p["type"] for p in acc.parts] == ["text", "tool_use"]


# -- Item 1 / fold 4: an error after a call drops the call, the card goes back -----

def test_done_test_an_error_after_a_tool_call_leaves_a_reply_that_continues(relay, monkeypatch):
    """The CQ review's second dead end: a provider error after a tool call in
    the same model call. The call never ran: it is removed, the card goes
    back after the kept text, and the next press continues."""
    _ceiling(relay, None)
    _paused(relay, 1)
    reply = _reply(_real_continue(relay, monkeypatch, _calls_then(1, _bad())))
    assert reply["stop_reason"] == "pool_paused" and reply["content"][-1]["type"] == "key_pool_paused"
    assert _unanswered(reply["content"]) == []
    assert _texts_of(reply)[-1] == "The file says and then"
    reply = _reply(_real_continue(relay, monkeypatch, [TextDelta(text=" Done.")]))
    assert reply["completed"] is True and "stop_reason" not in reply
    assert _texts_of(reply)[-1] == "The file says and then Done."


def test_an_error_after_only_a_call_puts_the_reply_back_as_it_was(relay, monkeypatch):
    """The call was the Continue's only new part: once it is removed nothing
    new is left, so the reply goes back exactly as it was, card last."""
    _paused(relay, 1)
    before = _reply(load_chat_messages(relay / "chat.json")[1])["content"]
    tool = ToolUseBlock(tool_use_id="n0", name="file_read", input={"path": "c.txt"})
    reply = _reply(_real_continue(relay, monkeypatch, [tool, _bad()]))
    assert reply["content"] == before and reply["stop_reason"] == "pool_paused"


def test_two_calls_in_the_failed_model_call_both_go(relay, monkeypatch):
    _paused(relay, 1)
    reply = _reply(_real_continue(relay, monkeypatch, _calls_then(2, _bad())))
    assert _unanswered(reply["content"]) == [] and reply["stop_reason"] == "pool_paused"


# -- Item 2 / fold 4: a reply saved in the broken state heals ----------------------

def test_a_call_that_never_ran_is_not_a_step():
    """Read-time guard (item 2): calls left unanswered in the last step are
    skipped, never refused; the step record moves to the call kept."""
    parts = [{"type": "tool_use", "id": "t1", "name": "a", "input": {}},
             {"type": "tool_result", "tool_use_id": "t1"},
             {"type": "tool_use", "id": "t2", "name": "a", "input": {}}, {"type": "text", "text": "x"}]
    steps, reason = tool_steps_of(parts)
    assert reason == "" and [c["id"] for s in steps for c in s["calls"]] == ["t1"]
    record = {"provider": "google", "blocks": []}
    minor8 = [{"type": "tool_use", "id": "B", "name": "a", "input": {}, STEP_KEY: record},
              {"type": "tool_use", "id": "A", "name": "a", "input": {}},
              {"type": "tool_result", "tool_use_id": "A"}]
    steps, reason = tool_steps_of(minor8)
    assert reason == "" and [c["id"] for c in steps[0]["calls"]] == ["A"]
    assert steps[0]["calls"][0][STEP_KEY] == record and STEP_KEY not in minor8[1]   # a copy
    assert tool_steps_of([{"type": "text", "text": "hi"},
                          {"type": "tool_use", "id": "t1", "name": "a", "input": {}}]) == ([], "")


def test_a_reply_saved_with_an_unanswered_call_continues(relay, monkeypatch):
    _paused(relay, 1, extra=_never_ran(), tail=())
    config, _key, err = _parse(monkeypatch)
    assert err is None, err
    assert [m["role"] for m in config.messages] == ["user", "assistant", "user"]
    assert "t9" not in json.dumps(config.messages)


def test_heal_continue_take_a_step_then_continue_again(relay, monkeypatch):
    """Fold 4: the healed Continue saves a clean reply -- no unanswered call is
    left on disk -- so the Continue one step later runs too."""
    _paused(relay, 1, extra=_never_ran(), tail=())
    second, _m = _step(Provider.GOOGLE, call_id="t2", text=" b says")

    async def a_step_then_pause(*a, **k):
        for event in second:
            yield event
        yield PoolPaused("pool_w", "Work", "Every key in Work is paused.")
    _config, entry = _run_continue(relay, monkeypatch, None, session=a_step_then_pause)
    assert _unanswered(entry["content"]) == [] and steps_taken(entry["content"]) == 2
    assert entry["stop_reason"] == "pool_paused"
    _config, _key, err = _parse(monkeypatch)
    assert err is None, err
    reply = _reply(_real_continue(relay, monkeypatch, [TextDelta(text="Both read.")]))
    assert reply["completed"] is True and "stop_reason" not in reply


def test_a_healed_continue_that_writes_nothing_still_saves_the_clean_reply(relay, monkeypatch):
    _paused(relay, 1, extra=_never_ran(), tail=())
    reply = _reply(_real_continue(relay, monkeypatch, [_bad()]))
    assert reply["stop_reason"] == "pool_paused" and _unanswered(reply["content"]) == []
    assert _texts_of(reply) == ["Let me look.", "Next I read b.txt."]


def test_a_last_step_with_one_call_answered_keeps_it_and_continues(relay, monkeypatch):
    """Minor 8: calls A and B, only A answered -- B goes, A and its result
    stay, the Continue runs."""
    record = step_record(Provider.GOOGLE, ())
    parts = [{"type": "text", "text": "Two reads."},
             {"type": "tool_use", "id": "A", "name": "file_read", "input": {}, STEP_KEY: record,
              "provider_metadata": {"gemini_thought_signature": SIG_B64}},
             {"type": "tool_use", "id": "B", "name": "file_read", "input": {}},
             {"type": "tool_result", "tool_use_id": "A", "content": "a body", "is_error": False},
             {"type": "text", "text": "A says"}, _card()]
    _chat(relay, parts)
    config, _key, err = _parse(monkeypatch)
    assert err is None, err
    sent = json.dumps(config.messages)
    assert '"A"' in sent and '"B"' not in sent


# -- Item 3 / fold 5: no Continue without a tool step left -------------------------

TOOL_LIMIT_WORDS = ("This reply used all of its tool steps, so it cannot go on. Send your "
                    "question again to start a new reply.")


@pytest.mark.parametrize("ticks,steps,tail,refused", [
    (2, 2, (), True),                     # ends on a finished step at the ceiling
    (2, 3, (), True),                     # minor 7: taken ABOVE a lowered ceiling
    (None, 25, (), True),                 # no config file: the default 25 counts the same
    (3, 2, (), False),                    # one under the ceiling runs
    (None, 24, (), False),
    ("off", 3, (), False),                # minor 7: the ceiling switched off (9999)
    (2, 2, ("The file says",), False),    # fold 5: paused inside its final text
    (2, 2, ("  \n",), True),              # only whitespace after the step is no final text
    (0, 0, ("Hello wor",), False),        # no step taken: nothing to refuse
], ids=["at", "above", "default_25", "under", "default_24", "off", "final_text", "whitespace",
        "zero_no_steps"])
def test_a_reply_that_used_all_its_tool_steps_is_refused_before_sending(
        relay, monkeypatch, ticks, steps, tail, refused):
    _ceiling(relay, ticks)
    if steps:
        _paused(relay, steps, tail=tail)
    else:
        _chat(relay, [{"type": "text", "text": tail[0]}, _card()])
    _config, _key, err = _parse(monkeypatch)
    if refused:
        assert err["reason"] == "tool_limit" and err["message"] == TOOL_LIMIT_WORDS
        assert writer.refusal_status(err) == 409
    else:
        assert err is None, err


def test_a_healed_reply_at_the_ceiling_is_refused_for_its_limit_not_its_age(relay, monkeypatch):
    _ceiling(relay, 1)
    _paused(relay, 1, extra=_never_ran(text=""), tail=())
    _config, _key, err = _parse(monkeypatch)
    assert err["reason"] == "tool_limit"


def test_the_route_and_the_refusal_read_the_one_ceiling(relay, monkeypatch):
    """One reader: the ceiling the route gives the tool loop and the one the
    refusal checks are the same ``read_tool_ceiling``, minus the same steps."""
    from server.routes import engine_rebuild_stream as route
    from server.routes import stream_request_continue as continue_mod
    _ceiling(relay, 4)
    chat = _paused(relay, 3)
    resume = {"id": PAUSED_ID, "content": _reply(load_chat_messages(chat)[1])["content"]}
    assert route._entry_and_tool_ceiling(resume) == (PAUSED_ID, 1)
    assert continue_mod.tool_steps_left(resume["content"]) == 1


# -- Item 4 / folds 1-2: a thinking setting changed since the pause ----------------

CLAUDE = "claude-sonnet-4-5"     # reasons; no depth-control effort, so thinking can be off


def _without_reasoning(events):
    """The same step as a model call that did not reason: no thinking text,
    no signed block in its captured blocks."""
    out = []
    for event in events:
        if isinstance(event, ThinkingDelta):
            continue
        if isinstance(event, TurnComplete):
            blocks = tuple(b for b in event.result.content_blocks if b.get("type") != "thinking")
            event = TurnComplete(result=TurnResult(
                event.result.response_text, "", event.result.tool_calls, 1, 1, "tool_use",
                WorkloadKind.INTERACTIVE, content_blocks=blocks))
        out.append(event)
    return out


def _thinking(model, on):
    return SimpleNamespace(model_config=get_model_config(model), effort_level=None,
                           thinking_spec=ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=4000)
                           if on else ThinkingSpec(mode=ThinkingMode.DISABLED))


def _claude_paused(relay, *, thinking_at_pause, reasoned=None, legacy=False, model=CLAUDE):
    """A Claude reply saved paused after one step, by the real StreamParts,
    with the send's thinking on or off when it was written."""
    events, _mid = _step(Provider.ANTHROPIC)
    if not (thinking_at_pause if reasoned is None else reasoned):
        events = _without_reasoning(events)
    chat = _paused(relay, 0, extra=events, provider=Provider.ANTHROPIC,
                   config=_thinking(model, thinking_at_pause))
    if legacy:                          # saved by keypool-c1f, before the record said
        body = json.loads(chat.read_text(encoding="utf-8"))
        rows = body["messages"] if isinstance(body, dict) else body
        call = next(p for p in _reply(rows)["content"] if p["type"] == "tool_use")
        call[STEP_KEY].pop("thinking")
        chat.write_text(json.dumps(body), encoding="utf-8")
    return chat


SETTINGS_WORDS = ("This agent's settings changed since the reply paused (its thinking is now "
                  "on), so it cannot go on. Send your question again.")


@pytest.mark.parametrize("at_pause,now_off,reason", [
    (False, False, "settings_changed"),   # off then on: refused before sending
    (True, False, ""),                    # on at both runs
    (False, True, ""),                    # off at both runs on a thinking-capable Claude model
    (True, True, ""),                     # on then off runs
], ids=["off_then_on", "on_both", "off_both", "on_then_off"])
def test_a_claude_step_against_this_sends_thinking(relay, monkeypatch, at_pause, now_off, reason):
    if now_off:
        monkeypatch.setenv("HYPERRELAY_DISABLE_THINKING", "1")
    _claude_paused(relay, thinking_at_pause=at_pause)
    config, _key, err = _parse(monkeypatch, model=CLAUDE, provider="anthropic")
    if reason:
        assert err["reason"] == reason and err["message"] == SETTINGS_WORDS
        assert writer.refusal_status(err) == 409
    else:
        assert err is None, err
        assert config.messages[1]["role"] == "assistant"


def test_a_step_the_model_did_not_reason_on_runs_while_thinking_was_on_at_both(relay, monkeypatch):
    """Adaptive thinking may skip a step's reasoning: thinking was on when it
    was saved and is on now, so the step goes back as it was -- never refused
    as a changed setting (its record says thinking was on)."""
    _claude_paused(relay, thinking_at_pause=True, reasoned=False)
    _config, _key, err = _parse(monkeypatch, model=CLAUDE, provider="anthropic")
    assert err is None, err


def test_a_c1f_record_without_the_thinking_state_is_refused_as_older(relay, monkeypatch):
    _claude_paused(relay, thinking_at_pause=False, legacy=True)
    _config, _key, err = _parse(monkeypatch, model=CLAUDE, provider="anthropic")
    assert err["reason"] == "old_reply"


def test_a_gemini_step_without_its_signature_is_refused_while_thinking_is_on(relay, monkeypatch):
    events, _mid = _step(Provider.GOOGLE)
    events = [ToolUseBlock(tool_use_id=e.tool_use_id, name=e.name, input=e.input)
              if isinstance(e, ToolUseBlock) else e for e in events]
    _paused(relay, 0, extra=events, config=_thinking("gemini-2.5-flash", False))
    _config, _key, err = _parse(monkeypatch)
    assert err["reason"] == "settings_changed"
    monkeypatch.setenv("HYPERRELAY_DISABLE_THINKING", "1")
    _config, _key, err = _parse(monkeypatch)
    assert err is None, err


def test_every_pool_wire_says_how_it_replays_signed_reasoning():
    """ADR-072: the table of wires that replay signed reasoning is closed --
    every provider a pool serves is either in it or declared to replay
    nothing signed."""
    named = set(tth.SIGNED_REASONING) | set(tth.NO_SIGNED_REASONING)
    assert {p.value for p in _pool_providers()} <= named
    assert not set(tth.SIGNED_REASONING) & set(tth.NO_SIGNED_REASONING)


@pytest.mark.parametrize("provider", [Provider.OPENAI, Provider.XAI, Provider.DEEPSEEK,
                                      Provider.UNKNOWN], ids=lambda p: p.value)
def test_a_wire_with_no_signed_reasoning_is_never_refused_for_it(provider):
    events, _mid = _step(provider)
    old = _old(_saved_parts(provider, events))
    assert tool_exchange(old, provider, needs_signed=True)[2] == ""


def test_this_sends_thinking_is_read_from_the_resolved_profile():
    """Fold 1: the spec this send resolves; a profile that cannot turn
    thinking off (adaptive-only with between-call notes) counts as on; an
    effort level on a reasoning model counts as on; the safe floor is off."""
    on, off = ThinkingSpec(mode=ThinkingMode.ADAPTIVE), ThinkingSpec(mode=ThinkingMode.DISABLED)
    claude, floor = get_model_config(CLAUDE), get_model_config("mystery-model-9")
    assert tth.thinking_on(on, None, claude) is True
    assert tth.thinking_on(off, None, claude) is False
    assert tth.thinking_on(off, EffortLevel.MEDIUM, claude) is True
    assert tth.thinking_on(off, EffortLevel.MEDIUM, floor) is False
    assert tth.thinking_on(off, None, get_model_config("claude-opus-5-5")) is True
    assert tth.thinking_on(None, None, claude) is None


# -- Minor 9: one error notice per reply ------------------------------------------

def test_three_failed_continues_leave_one_notice(relay, monkeypatch):
    _paused(relay, 1)
    seen = []
    for attempt in range(3):
        entries = _real_continue(relay, monkeypatch, [_bad(attempt)])
        seen.append([e["id"] for e in entries if e.get("role") == "error"])
    assert [len(ids) for ids in seen] == [1, 1, 1]
    assert len({ids[0] for ids in seen}) == 3                  # each press's own notice
    assert [e.get("role") for e in entries[1:]] == ["assistant", "error"]
    assert _reply(entries)["stop_reason"] == "pool_paused"


# =================================================================================
# keypool-c1g -- the Continue server tidy (plan: docs/PLANS/ide-seats-in-the-loop/
# 2026-10-28-keypool-c1g-continue-server-tidy.md)
# =================================================================================

# -- Item 6: the refusal table in its own module ------------------------------------

def test_the_refusal_table_is_one_object_from_its_new_home_and_the_writer():
    from server.routes import continue_refusals as refusals
    from server.routes import stream_request_continue as continue_mod
    for name in ("CONTINUE_REFUSALS", "CONTINUE_REFUSAL_STATUS", "continue_refusal",
                 "refusal_status"):
        assert getattr(writer, name) is getattr(refusals, name), name
    assert continue_mod.CONTINUE_REFUSALS is refusals.CONTINUE_REFUSALS
    tree = ast.parse((ROOT / "server/routes/continue_refusals.py").read_text(encoding="utf-8"))
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert not {m for m in imported if m and m.startswith("server.")}   # imports nothing back: no cycle


def test_the_writer_has_room_under_the_size_limit():
    lines = (ROOT / "server/routes/chat_history_writer.py").read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 690, len(lines)


# -- Item 1: one calculation of steps left ------------------------------------------

@pytest.mark.parametrize("ceiling,taken,left", [
    (5, 3, 2),          # under
    (3, 3, 0),          # at
    (2, 3, 0),          # over a lowered ceiling: never below zero
    ("off", 3, None),   # the ceiling switched off
    (None, 0, 25),      # no file: the default, nothing taken
], ids=["under", "at", "over_lowered", "off", "default"])
def test_the_route_gives_the_tool_loop_the_one_steps_left(relay, monkeypatch, ceiling, taken, left):
    from server.routes import engine_rebuild_stream as route
    from server.routes import stream_request_continue as continue_mod
    _ceiling(relay, ceiling)
    chat = _paused(relay, taken)
    resume = {"id": PAUSED_ID, "content": _reply(load_chat_messages(chat)[1])["content"]}
    one = continue_mod.tool_steps_left(resume["content"])
    assert left is None or one == left
    assert route._entry_and_tool_ceiling(resume) == (PAUSED_ID, one)
    asked: list = []
    monkeypatch.setattr(route, "tool_steps_left", lambda parts: asked.append(parts) or 7)
    assert route._entry_and_tool_ceiling(resume) == (PAUSED_ID, 7)    # its answer, not a copy
    assert asked == [resume["content"]]


def test_no_second_steps_left_subtraction_remains_in_the_server():
    pattern = re.compile(r"read_tool_ceiling\([^)]*\)\s*-(?!>)")      # a subtraction, never "->"
    found = sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "server").rglob("*.py")
                   if path.relative_to(ROOT / "server").parts[0] != "engine"
                   and pattern.search(path.read_text(encoding="utf-8", errors="replace")))
    assert found == ["server/routes/stream_request_continue.py"], found


# -- Item 2: a thinking-on c1f Claude step with no thinking block -----------------

def _first_record(relay):
    return next(p for p in _reply(load_chat_messages(relay / "chat.json")[1])["content"]
                if p["type"] == "tool_use")[STEP_KEY]


def test_a_c1f_claude_step_saved_with_thinking_on_and_no_reasoning_stays_older(relay, monkeypatch):
    """Decided at source (keypool-c1g item 2): keypool-c1f saved no thinking
    state, so such a step's record is the same bytes as one saved with
    thinking off -- nothing tells them apart. Sending it into a thinking-on
    request could fail at the provider on every press; ``old_reply`` is the
    honest answer. With thinking off now, it runs."""
    _claude_paused(relay, thinking_at_pause=False, legacy=True)
    off_record = _first_record(relay)
    _claude_paused(relay, thinking_at_pause=True, reasoned=False, legacy=True)
    assert _first_record(relay) == off_record
    _config, _key, err = _parse(monkeypatch, model=CLAUDE, provider="anthropic")
    assert err["reason"] == "old_reply" and err["message"] == writer.CONTINUE_REFUSALS["old_reply"]
    monkeypatch.setenv("HYPERRELAY_DISABLE_THINKING", "1")
    _config, _key, err = _parse(monkeypatch, model=CLAUDE, provider="anthropic")
    assert err is None, err


# -- Item 3: one reader of "this send carries thinking" ---------------------------

_CLAUDES = ("claude-sonnet-4-5", "claude-opus-4-6", "claude-opus-4-7", "claude-opus-5-5",
            "claude-sonnet-5")


def _sent_thinking(model_config, spec, effort):
    from server.engine_rebuild import anthropic_stream as bridge
    context = TurnContext(messages=({"role": "user", "content": "hi"},), system_blocks=("system",),
                          enabled_tools=(), model_config=model_config, thinking_spec=spec,
                          session_id=SESSION, api_key="fixture-key-1", effort_level=effort)
    sent = bridge._build_request_params(context).get("thinking")
    return isinstance(sent, dict) and sent.get("type") in ("adaptive", "enabled")


@pytest.mark.parametrize("model", _CLAUDES)
def test_this_sends_thinking_on_claude_is_what_the_bridge_sends(model):
    config = get_model_config(model)
    for spec in (ThinkingSpec(mode=ThinkingMode.DISABLED), ThinkingSpec(mode=ThinkingMode.ADAPTIVE),
                 ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=4000)):
        for effort in (None, EffortLevel.LOW, EffortLevel.MEDIUM, EffortLevel.MAX):
            assert tth.thinking_on(spec, effort, config) is _sent_thinking(config, spec, effort), (
                model, spec, effort)


def test_an_unsatisfiable_budget_sends_no_thinking_and_the_check_agrees():
    """A budget model whose cap leaves no room for the documented minimum
    budget: the bridge omits thinking, so the send is not thinking-on."""
    import dataclasses
    small = dataclasses.replace(get_model_config("claude-sonnet-4-5"), max_output_tokens=1000)
    spec = ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=4000)
    assert _sent_thinking(small, spec, None) is False
    assert tth.thinking_on(spec, None, small) is False


def test_the_check_reads_the_bridge_quietly(caplog):
    """The check asks the bridge's resolver without its warnings or its
    warn-once latch: the send itself still warns, once."""
    import logging
    from server.engine_rebuild import anthropic_stream as bridge
    bridge.reset_thinking_substitution_warned()
    config = get_model_config("claude-opus-4-7")
    spec = ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=4000)
    try:
        with caplog.at_level(logging.WARNING):
            assert tth.thinking_on(spec, EffortLevel.MEDIUM, config) is True
        assert not caplog.records
        with caplog.at_level(logging.WARNING):
            _sent_thinking(config, spec, None)
        assert any("substituting" in r.getMessage() for r in caplog.records)
    finally:
        bridge.reset_thinking_substitution_warned()


def test_the_env_switch_and_an_effort_on_a_model_without_budget_control_is_no_change(relay,
                                                                                    monkeypatch):
    """CQ nit 1: thinking switched off on the server, an effort level set, on
    a model that takes no thinking budget -- the bridge sends no thinking, so
    a step saved with thinking off is not refused ``settings_changed``."""
    monkeypatch.setenv("HYPERRELAY_DISABLE_THINKING", "1")
    _claude_paused(relay, thinking_at_pause=False, model="claude-opus-4-7")
    _config, _key, err = _parse(monkeypatch, model="claude-opus-4-7", provider="anthropic",
                                body={"effort_level": "medium"})
    assert err is None, err


def test_negative_the_same_effort_on_a_budget_model_still_turns_thinking_on(relay, monkeypatch):
    """The nearest neighbour: a model that takes a budget gets one from the
    effort level, so the send IS thinking-on and the thinking-off step is
    refused."""
    monkeypatch.setenv("HYPERRELAY_DISABLE_THINKING", "1")
    _claude_paused(relay, thinking_at_pause=False)
    _config, _key, err = _parse(monkeypatch, model=CLAUDE, provider="anthropic",
                                body={"effort_level": "medium"})
    assert err["reason"] == "settings_changed"


@pytest.mark.parametrize("model", ["gemini-2.5-flash", "gpt-5", "mystery-model-9"])
def test_other_wires_keep_reading_the_resolved_profile(model):
    """Only the Claude bridge reports; Gemini, an OpenAI-shaped model and an
    unknown model (the safe floor) read the resolved profile as before."""
    config = get_model_config(model)
    off, on = ThinkingSpec(mode=ThinkingMode.DISABLED), ThinkingSpec(mode=ThinkingMode.ADAPTIVE)
    assert tth.thinking_on(on, None, config) is True
    assert tth.thinking_on(off, None, config) is False
    assert tth.thinking_on(off, EffortLevel.MEDIUM, config) is bool(config.supports_thinking)


# -- Item 4: a clean Continue clears the stale notice -------------------------------

def _roles(entries):
    return [e.get("role") for e in entries[1:]]


def test_a_clean_continue_after_a_failed_one_leaves_no_notice(relay, monkeypatch):
    _paused(relay, 1)
    assert _roles(_real_continue(relay, monkeypatch, [_bad()])) == ["assistant", "error"]
    entries = _real_continue(relay, monkeypatch, [TextDelta(text=" Done.")])
    assert _roles(entries) == ["assistant"]
    assert "stop_reason" not in _reply(entries)


def test_three_failed_presses_then_a_clean_one_leave_no_notice(relay, monkeypatch):
    _paused(relay, 1)
    for attempt in range(3):
        assert _roles(_real_continue(relay, monkeypatch, [_bad(attempt)])) == ["assistant", "error"]
    assert _roles(_real_continue(relay, monkeypatch, [TextDelta(text=" Done.")])) == ["assistant"]


def test_negative_a_continue_that_wrote_nothing_keeps_the_notice(relay, monkeypatch):
    """Put back paused, exactly as it was: the last press's notice still
    says what happened."""
    _paused(relay, 1)
    _real_continue(relay, monkeypatch, [_bad()])
    entries = _real_continue(relay, monkeypatch, [])
    assert _roles(entries) == ["assistant", "error"]
    assert _reply(entries)["stop_reason"] == "pool_paused"


def test_negative_a_continue_that_wrote_then_paused_again_keeps_the_notice(relay, monkeypatch):
    """New text, then every key rests again: the reply is paused, not
    finished, so the last failure's notice still stands beside its card."""
    _paused(relay, 1)
    _real_continue(relay, monkeypatch, [_bad()])
    paused = PoolPaused("pool_w", "Work", "Every key in Work is paused.")
    entries = _real_continue(relay, monkeypatch, [TextDelta(text=" More."), paused])
    assert _roles(entries) == ["assistant", "error"]
    assert _reply(entries)["stop_reason"] == "pool_paused"
    assert _reply(entries)["content"][-1]["type"] == stream_parts.POOL_CARD


def test_negative_a_continue_whose_page_went_away_keeps_the_notice(relay, monkeypatch):
    """The page closed mid-Continue, after new text reached it: not a clean
    finish, so the notice is kept (the person never saw the end)."""
    from server.engine_rebuild import agent_runner
    from server.routes import engine_rebuild_stream as route
    _paused(relay, 1)
    _real_continue(relay, monkeypatch, [_bad()])
    chat = relay / "chat.json"
    config, _key, err = _parse(monkeypatch, model="gemini-2.5-flash")
    assert err is None, err

    async def model_call(_config):
        for event in (TextDelta(text=" Done."), TextDelta(text=" More.")):
            yield event
    monkeypatch.setattr(agent_runner, "run_agent_loop", model_call)
    writes = {"n": 0}

    def write(_data):
        writes["n"] += 1
        if writes["n"] > 1:
            raise BrokenPipeError()
    handler = MagicMock()
    handler.wfile.write.side_effect = write
    claim, refusal = stream_parts.claim_continue(chat, PAUSED_ID, AGENT, config.key_pool)
    assert refusal is None, refusal
    tool_ctx = MagicMock()
    tool_ctx.session_id = SESSION
    try:
        parts, entry_id, gone, stopped = route.run_sse_loop(
            handler, config, tool_ctx, MagicMock(), chat_path=chat, agent_name="Gemini",
            agent_id=AGENT, resume=claim["entry"])
        stream_parts.save_reply(chat, entry_id, "Gemini", AGENT, parts, gone or stopped)
    finally:
        stream_parts.release_continue(chat, claim["entry"]["id"])
    assert gone is True
    assert _roles(load_chat_messages(chat)[1]) == ["assistant", "error"]


def test_negative_another_agents_notice_is_never_cleared(relay, monkeypatch):
    chat = _paused(relay, 1)
    _real_continue(relay, monkeypatch, [_bad()])
    writer._persist_error_entry(chat, "Other", "other-agent", {"message": "theirs"})
    entries = _real_continue(relay, monkeypatch, [TextDelta(text=" Done.")])
    assert [(e.get("role"), e.get("target")) for e in entries[1:]] == [
        ("assistant", AGENT), ("error", "other-agent")]


def test_negative_a_continue_ending_on_the_tool_limit_keeps_its_own_notice(relay, monkeypatch):
    _ceiling(relay, 1)
    _paused(relay, 1)
    entries = _real_continue(relay, monkeypatch, _calls_then(1, "complete"))
    assert _roles(entries) == ["assistant", "error"]
    assert "stop_reason" not in _reply(entries)


def test_negative_a_new_replys_error_notice_is_kept(relay, monkeypatch):
    """Only a Continue clears: a new reply that failed keeps its notice."""
    from server.routes import engine_rebuild_stream as route
    chat = _chat(relay, [])
    calls = [[TextDelta(text="Half"), _bad()]]

    async def model_call(_config):
        for event in calls.pop(0):
            yield event
    from server.engine_rebuild import agent_runner
    monkeypatch.setattr(agent_runner, "run_agent_loop", model_call)
    config, _key, err = _parse(monkeypatch, body={"continue_of": None, "message": "again"})
    assert err is None, err
    tool_ctx = MagicMock()
    tool_ctx.session_id = SESSION
    parts, entry_id, gone, stopped = route.run_sse_loop(
        MagicMock(), config, tool_ctx, MagicMock(), chat_path=chat, agent_name="Gemini",
        agent_id=AGENT)
    stream_parts.save_reply(chat, entry_id, "Gemini", AGENT, parts, gone or stopped)
    assert _roles(load_chat_messages(chat)[1])[-2:] == ["assistant", "error"]


# -- Item 5: Gemini's signature moves with the record --------------------------------

def _gemini_batch(answered, *, second_meta=None):
    """One Gemini model call of two parallel calls -- only the first signed,
    as Gemini signs them -- answered by ``answered`` only; then the pause."""
    first = ToolUseBlock(tool_use_id="a", name="file_read", input={"path": "a.txt"},
                         provider_metadata={"gemini_thought_signature": SIG_B64})
    second = ToolUseBlock(tool_use_id="b", name="file_read", input={"path": "b.txt"},
                          provider_metadata=second_meta)
    result = TurnResult("Let me look.", "", (first, second), 1, 1, "tool_use",
                        WorkloadKind.INTERACTIVE)
    events = [TextDelta(text="Let me look."), first, second, TurnComplete(result=result)]
    events += [ToolResultBlock(tool_use_id=i, content="file body", is_error=False) for i in answered]
    return _saved_parts(Provider.GOOGLE, events, tail=(),
                        config=_thinking("gemini-2.5-flash", True))


def test_out_of_order_answers_move_the_first_calls_signature_to_the_kept_call():
    parts = drop_unanswered_calls(_gemini_batch(["b"]))
    calls = [p for p in parts if p["type"] == "tool_use"]
    assert [c["id"] for c in calls] == ["b"]
    assert calls[0]["provider_metadata"] == {"gemini_thought_signature": SIG_B64}
    assert calls[0][STEP_KEY]["thinking"] is True
    exchange, steps, reason = tool_exchange(parts, Provider.GOOGLE, needs_signed=True)
    assert (steps, reason) == (1, "")
    assert _google(exchange) == ["model", "user"]             # the signature on the wire's call


def test_negative_in_order_answers_move_nothing():
    parts = drop_unanswered_calls(_gemini_batch(["a"]))
    calls = [p for p in parts if p["type"] == "tool_use"]
    assert [c["id"] for c in calls] == ["a"]
    assert calls[0]["provider_metadata"] == {"gemini_thought_signature": SIG_B64}


def test_a_kept_calls_own_metadata_wins_over_the_moved_one():
    parts = drop_unanswered_calls(_gemini_batch(["b"], second_meta={"gemini_thought_signature": "own"}))
    call = next(p for p in parts if p["type"] == "tool_use")
    assert call["provider_metadata"] == {"gemini_thought_signature": "own"}


def test_the_move_leaves_the_saved_parts_unchanged():
    saved = _gemini_batch(["b"])
    before = json.dumps(saved, sort_keys=True)
    drop_unanswered_calls(saved)
    assert json.dumps(saved, sort_keys=True) == before
