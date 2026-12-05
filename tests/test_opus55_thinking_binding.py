"""opus55bridge-c D4 -- replayed thinking blocks stay valid, and a mismatch drops instead of failing.

Plan: docs/PLANS/rebuild-engine/2026-09-22-opus55bridge-the-engine-meets-opus-5-5s-breaking-changes.md
Trace: docs/superpowers/handbacks/2026-09-23-opus55bridge-c-trace.md

Vendor facts (platform.claude.com/docs/en/build-with-claude/preserved-thinking,
fetched 2026-09-23):
- The checked prefix is "The top-level `system` prompt", "The set of `tools`",
  "Every `message` before the block"; `cache_control` markers are not part of it.
- "`"drop_block"`: the API drops each failing block and every thinking block
  after it, and the request succeeds."
- "Both the field and the `input_transformations` array require the
  `thinking-binding-controls-2026-08-01` beta header." Sending `block_binding`
  without it "returns a 400 error whose message ends `block_binding: Extra
  inputs are not permitted`".
- "`block_binding` is accepted alongside `thinking.type: "adaptive"` and
  `thinking.type: "enabled"`."
- "The API enforces the prefix check on Claude Fable 5.1 and Claude Opus 5.5
  for new accounts." "Claude Mythos 5.1 and models before Claude Fable 5.1
  don't run the prefix check."

The class is data: manifest axis ``thinking_block_binding``, declared on every
Anthropic row. The bridge reads the axis, never a model id.
"""
from __future__ import annotations

import asyncio
import copy
import dataclasses
import datetime as _dt_module
import json
from pathlib import Path

import pytest

from server.engine_rebuild.effort_system import EffortLevel
from server.engine_rebuild.model_router import (
    Provider,
    detect_provider,
    get_model_config,
)
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext
from server.engine_rebuild.workload import WorkloadKind

OPUS_55 = "claude-opus-5-5"
FABLE_51 = "claude-fable-5-1"
# Sonnet 5.5 binds too (vendor: its thinking blocks are tied to the model and the conversation).
BINDING_MODELS = (OPUS_55, FABLE_51, "claude-sonnet-5-5", "claude-fable-5-2")
# Vendor: models before Fable 5.1 do not run the prefix check.
NON_BINDING_MODELS = ("claude-opus-5", "claude-sonnet-5", "claude-fable-5",
                      "claude-opus-4-8", "claude-sonnet-4-6", "claude-opus-4.5")
BINDING_BETA = "thinking-binding-controls-2026-08-01"
AXIS = "thinking_block_binding"

_MANIFEST = (Path(__file__).resolve().parent.parent
             / "server" / "engine_rebuild" / "capabilities" / "manifest_data.json")

# A replayed Opus 5.5 assistant turn in the shape the API returns it at the
# default display ("omitted"): the thinking field is EMPTY and the signature
# carries the reasoning; a redacted block carries opaque `data`.
_SIGNED_THINKING = {"type": "thinking", "thinking": "",
                    "signature": "EqQBCkgIBxABGAIiQL1sig-opus55-fixture"}
_REDACTED = {"type": "redacted_thinking", "data": "EmwKAhgBEgy3redacted-fixture"}
_TOOL_USE = {"type": "tool_use", "id": "toolu_01", "name": "read_file",
             "input": {"path": "a.py"}}


def _anthropic_rows() -> dict[str, dict]:
    entries = json.loads(_MANIFEST.read_text(encoding="utf-8"))["entries"]
    return {k: v for k, v in entries.items()
            if detect_provider(k) is Provider.ANTHROPIC}


def _ctx(model_id: str, *, model_config=None, messages=None,
         system=("system",), mode: ThinkingMode = ThinkingMode.ADAPTIVE,
         level: EffortLevel | None = EffortLevel.HIGH) -> TurnContext:
    return TurnContext(
        messages=messages or ({"role": "user", "content": "hello"},),
        system_blocks=system,
        enabled_tools=(),
        model_config=model_config or get_model_config(model_id),
        thinking_spec=ThinkingSpec(
            mode=mode, budget_tokens=2048 if mode is ThinkingMode.ENABLED else None),
        effort_level=level,
        workload_kind=WorkloadKind.INTERACTIVE,
        session_id="opus55-binding",
        api_key="test-key",
        cache_breakpoints=(),
    )


def _params(model_id: str, **kw) -> dict:
    from server.engine_rebuild.anthropic_stream import _build_request_params
    return _build_request_params(_ctx(model_id, **kw))


def _betas(params: dict) -> list[str]:
    raw = params.get("extra_headers", {}).get("anthropic-beta", "")
    return [h.strip() for h in raw.split(",") if h.strip()]


def _binding(params: dict):
    thinking = params.get("thinking")
    return thinking.get("block_binding") if isinstance(thinking, dict) else None


def _tool_loop_history(team_text: str) -> tuple[dict, ...]:
    """A Team Protocol history, then a replayed Opus 5.5 tool-use turn."""
    return (
        {"role": "user", "content": team_text},
        {"role": "assistant", "content": [
            copy.deepcopy(_SIGNED_THINKING), copy.deepcopy(_REDACTED),
            {"type": "text", "text": "Reading the file."},
            copy.deepcopy(_TOOL_USE)]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_01", "content": "x = 1"}]},
    )


def _strip_markers(node):
    """Vendor: cache_control markers are not part of the checked prefix."""
    if isinstance(node, dict):
        return {k: _strip_markers(v) for k, v in node.items() if k != "cache_control"}
    if isinstance(node, list):
        return [_strip_markers(v) for v in node]
    return node


# ---------------------------------------------------------------------------
# The axis: declared on every Anthropic row, true only where the vendor says
# ---------------------------------------------------------------------------

def test_every_anthropic_manifest_row_declares_the_binding_axis():
    rows = _anthropic_rows()
    assert rows, "positive control: the manifest must have Anthropic rows"
    missing = sorted(k for k, v in rows.items() if AXIS not in v.get("axes", {}))
    assert missing == [], f"Anthropic rows without {AXIS}: {missing}"


def test_only_the_vendor_named_models_bind():
    rows = _anthropic_rows()
    binding = sorted(k for k, v in rows.items() if v.get("axes", {}).get(AXIS) is True)
    assert binding == sorted(BINDING_MODELS)


@pytest.mark.parametrize("model_id", BINDING_MODELS)
def test_binding_models_resolve_the_axis_true(model_id):
    assert getattr(get_model_config(model_id), AXIS, None) is True


@pytest.mark.parametrize("model_id", NON_BINDING_MODELS)
def test_negative_non_binding_models_resolve_the_axis_false(model_id):
    assert getattr(get_model_config(model_id), AXIS, None) is False


# ---------------------------------------------------------------------------
# The safety net: header + drop_block, derived from the axis
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("model_id", BINDING_MODELS)
def test_binding_model_request_carries_header_and_drop_block(model_id, monkeypatch):
    monkeypatch.delenv("HYPERRELAY_EFFORT_LEVEL", raising=False)
    params = _params(model_id)
    assert BINDING_BETA in _betas(params)
    assert _binding(params) == {"prefix_mismatch_behavior": "drop_block"}
    assert params["thinking"]["type"] == "adaptive"


def test_opus_55_keeps_its_progress_display_beside_the_binding():
    params = _params(OPUS_55)
    assert params["thinking"]["display"] == "updates"
    assert "thinking-display-updates-2026-08-18" in _betas(params)


@pytest.mark.parametrize("model_id", NON_BINDING_MODELS)
def test_negative_non_binding_model_gets_neither(model_id):
    params = _params(model_id)
    assert BINDING_BETA not in _betas(params)
    assert _binding(params) is None


@pytest.mark.parametrize("model_id", sorted(_anthropic_rows()))
def test_header_present_if_and_only_if_the_row_binds(model_id):
    row_binds = _anthropic_rows()[model_id].get("axes", {}).get(AXIS) is True
    assert (BINDING_BETA in _betas(_params(model_id))) is row_binds


@pytest.mark.parametrize("mode", list(ThinkingMode))
@pytest.mark.parametrize("model_id", BINDING_MODELS + NON_BINDING_MODELS)
def test_block_binding_never_rides_without_its_header(model_id, mode):
    params = _params(model_id, mode=mode)
    if _binding(params) is not None:
        assert BINDING_BETA in _betas(params)


def test_derived_from_the_axis_not_the_model_id():
    """Flip the axis on the SAME ids: the wire follows the axis."""
    on = dataclasses.replace(get_model_config("claude-opus-5"), **{AXIS: True})
    off = dataclasses.replace(get_model_config(OPUS_55), **{AXIS: False})
    p_on = _params("claude-opus-5", model_config=on)
    p_off = _params(OPUS_55, model_config=off)
    assert BINDING_BETA in _betas(p_on) and _binding(p_on) is not None
    assert BINDING_BETA not in _betas(p_off) and _binding(p_off) is None


# ---------------------------------------------------------------------------
# An edited prefix: the request is still well-formed, the blocks go back as is
# ---------------------------------------------------------------------------

def test_edited_prefix_request_is_well_formed_with_drop_block():
    """Request N+1 changes system AND the Team Protocol turn before a replayed block."""
    before = _params(OPUS_55, system=("system v1",),
                     messages=_tool_loop_history("[Team -- Fable]:\nfirst view\n\nfix it"))
    after = _params(OPUS_55, system=("system v2",),
                    messages=_tool_loop_history("[Team -- Fable]:\nEDITED view\n\nfix it"))
    assert before["system"] != after["system"], "positive control: the prefix did change"
    assert after["messages"][0] != before["messages"][0], "positive control: Team turn changed"
    # The API drops (cascading to every later thinking block) instead of a 400:
    assert BINDING_BETA in _betas(after)
    assert _binding(after) == {"prefix_mismatch_behavior": "drop_block"}
    # Same shape and order on both sides; nothing re-shaped by the bridge.
    assert [m["role"] for m in after["messages"]] == ["user", "assistant", "user"]
    kinds = [b["type"] for b in after["messages"][1]["content"]]
    assert kinds == ["thinking", "redacted_thinking", "text", "tool_use"]


def test_signed_empty_thinking_block_passes_through_untouched():
    params = _params(OPUS_55, messages=_tool_loop_history("fix it"))
    sent = _strip_markers(params["messages"][1]["content"][0])
    assert sent == _SIGNED_THINKING


def test_redacted_thinking_passes_through_untouched():
    params = _params(OPUS_55, messages=_tool_loop_history("fix it"))
    sent = _strip_markers(params["messages"][1]["content"][1])
    assert sent == _REDACTED


def test_the_bridge_does_not_mutate_the_callers_history():
    history = _tool_loop_history("fix it")
    snapshot = copy.deepcopy(history)
    _params(OPUS_55, messages=history)
    assert history == snapshot


# ---------------------------------------------------------------------------
# Across user turns the engine replays no thinking (vendor: removing all is valid)
# ---------------------------------------------------------------------------

def test_reloaded_history_carries_no_thinking_class_part(tmp_path, monkeypatch):
    from server.routes import stream_request_parser as srp
    from server.routes.shared_state import state
    stored = [
        {"sender": "User", "message": "first question"},
        {"role": "assistant", "sender": "Opus", "author": "Opus", "agent_id": "a-opus",
         "content": [{"type": "thought", "text": "summary"},
                     {"type": "progress", "text": "Reading the file"},
                     {"type": "text", "text": "Answer one"},
                     copy.deepcopy(_SIGNED_THINKING), copy.deepcopy(_REDACTED)]},
        {"role": "assistant", "sender": "Fable", "author": "Fable", "agent_id": "a-fable",
         "content": [{"type": "text", "text": "fable view"}]},
        {"sender": "User", "message": "second question"},
    ]
    chats = tmp_path / "chats"
    chats.mkdir()
    (chats / "c.json").write_text(json.dumps({"chat_uuid": "u1", "messages": stored}),
                                  encoding="utf-8")
    monkeypatch.setattr(state, "chats_dir", str(chats), raising=False)
    loaded = srp._load_chat_history("c.json", "a-opus")
    # Positive control: the fixture DID hold thinking-class parts.
    assert any(p.get("type") in ("thinking", "redacted_thinking")
               for p in stored[1]["content"])
    assert all(isinstance(m["content"], str) for m in loaded)
    assert [m["role"] for m in loaded] == ["user", "assistant", "user"]
    assert loaded[2]["content"].startswith("[Team -- Fable]:")
    assert "EqQB" not in json.dumps(loaded) and "Emw" not in json.dumps(loaded)


# ---------------------------------------------------------------------------
# The fix: one request renders ONE system prompt, however long its tool loop
# ---------------------------------------------------------------------------

def _loop_config(tmp_path):
    from server.engine_rebuild.agent_loop import AgentLoopConfig
    from server.engine_rebuild.assembler import PromptCompilationConfig
    cc = PromptCompilationConfig(
        agent_name="a", agent_id="a-opus", provider="anthropic", model=OPUS_55,
        project_root=str(tmp_path), relay_dir=str(tmp_path),
        enabled_tools=(), session_context={},
    )
    return AgentLoopConfig(
        compilation_config=cc, model_config=get_model_config(OPUS_55),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.ADAPTIVE),
        effort_level=EffortLevel.HIGH, workload_kind=WorkloadKind.INTERACTIVE,
        messages=({"role": "user", "content": "read a.py twice"},),
        enabled_tools=(), session_id="opus55-binding-loop", api_key="test-key",
    )


def test_tool_loop_sends_the_same_system_across_a_minute_tick(tmp_path, monkeypatch):
    from server.engine_rebuild import agent_runner
    from server.engine_rebuild.agent_loop import run_agent_loop as real_loop
    from server.engine_rebuild.stream_events import TextDelta, ToolUseBlock
    from server.engine_rebuild.tool_base import ToolContext
    from server.engine_rebuild.tool_dispatcher import DispatchLogEntry, ToolResultBlock

    real_datetime = _dt_module.datetime
    clock = {"minute": 30}

    class _TickingClock(real_datetime):
        @classmethod
        def now(cls, tz=None):
            t = real_datetime(2026, 9, 23, 12, clock["minute"], tzinfo=_dt_module.timezone.utc)
            return t.astimezone(tz) if tz else t

    monkeypatch.setattr(_dt_module, "datetime", _TickingClock)
    systems: list[tuple[str, ...]] = []

    async def _fake_stream(ctx):
        systems.append(tuple(ctx.system_blocks))
        clock["minute"] += 1  # the next loop call happens a minute later
        if len(systems) < 3:
            yield ToolUseBlock(tool_use_id=f"toolu_{len(systems)}", name="read_file",
                               input={"path": "a.py"})
        else:
            yield TextDelta(text="done")

    def _loop(cfg):
        return real_loop(cfg, stream_fn=_fake_stream)

    async def _dispatch(tu, _ctx, *, approved_ids=None):
        return (ToolResultBlock(tool_use_id=tu.tool_use_id, content="x = 1", is_error=False),
                DispatchLogEntry(tool_name=tu.name, duration_ms=1.0, is_error=False,
                                 content_size=5))

    monkeypatch.setattr(agent_runner, "run_agent_loop", _loop)
    tool_ctx = ToolContext(session_id="opus55-binding-loop", agent_id="a-opus",
                           working_dir=str(tmp_path), staging_area=None)

    async def _drain():
        async for _ in agent_runner.run_agent_session(_loop_config(tmp_path), tool_ctx, _dispatch):
            pass

    asyncio.run(_drain())
    assert len(systems) == 3, "positive control: three loop calls, three minutes apart"
    assert systems[0] == systems[1] == systems[2]


def test_negative_a_new_request_reads_the_clock_again(tmp_path, monkeypatch):
    """The clock is frozen per REQUEST, not forever: two requests, two minutes."""
    from server.engine_rebuild.agent_loop import freeze_request_clock
    from server.engine_rebuild.assembler import assemble

    real_datetime = _dt_module.datetime
    clock = {"minute": 10}

    class _Clock(real_datetime):
        @classmethod
        def now(cls, tz=None):
            t = real_datetime(2026, 9, 23, 12, clock["minute"], tzinfo=_dt_module.timezone.utc)
            return t.astimezone(tz) if tz else t

    monkeypatch.setattr(_dt_module, "datetime", _Clock)
    base = _loop_config(tmp_path)
    first = freeze_request_clock(base)
    clock["minute"] = 11
    second = freeze_request_clock(base)
    # toolsfirst S1: the clock left the system prompt (each saved message
    # carries its own note), so the request clock still differs per request
    # but the last system segment is now the SAME -- the cache holds.
    assert first.compilation_config.request_clock != \
        second.compilation_config.request_clock
    assert assemble(first.compilation_config).segments[-1] == \
        assemble(second.compilation_config).segments[-1]
    # And a config already frozen keeps its clock when frozen again.
    assert freeze_request_clock(first) is first


def test_freeze_leaves_a_config_without_a_prompt_untouched():
    """Runner suites drive the loop with a stub config that has no prompt."""
    from server.engine_rebuild.agent_loop import freeze_request_clock

    @dataclasses.dataclass(frozen=True)
    class _Stub:
        messages: tuple = ()

    stub = _Stub()
    assert freeze_request_clock(stub) is stub
