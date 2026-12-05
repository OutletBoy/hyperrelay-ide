"""Sprint 12.8a Vertex Parity HOTFIX (2026-05-22) -- §14 multi-provider audit.

Sprint 12.8a shipped Vertex with INBOUND parsing only. Every OUTBOUND
capability (tools array, tool_use/tool_result in conversation history,
thoughtSignature round-trip, thinkingConfig, effort resolution,
functionCallingConfig) was unwired. These tripwires lock the post-hotfix
parity contract against google_stream.py + prevent regression on the
specific gaps the hotfix closed.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any

import pytest

from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec


# ---------------------------------------------------------------------------
# Minimal TurnContext shim for request-body assembly tests.
# Mirrors the real TurnContext shape; only the fields _build_request_body
# reads need to be present.
# ---------------------------------------------------------------------------

@dataclass
class _ModelConfig:
    model_id: str
    max_output_tokens: int = 4096
    # argonrow fold 1: the bridge reads level-vs-budget from these resolved
    # axes, never from the model id; a shim without them has no knob.
    thinking_levels: tuple = ()
    thinking_budget_control: bool = False


@dataclass
class _Ctx:
    """Test fixture mirroring TurnContext for request-body assertions."""
    messages: "tuple[dict[str, Any], ...]"
    system_blocks: "tuple[str, ...]" = ()
    enabled_tools: "tuple[dict[str, Any], ...]" = ()
    model_config: _ModelConfig = None  # populated in __post_init__
    thinking_spec: ThinkingSpec = None
    effort_level: "str | None" = None
    api_key: str = "test-key"

    def __post_init__(self):
        if self.model_config is None:
            self.model_config = _ModelConfig(model_id="gemini-3-flash-preview")
        if self.thinking_spec is None:
            self.thinking_spec = ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None)


# ===========================================================================
# Gap 1+2: tool_use AND tool_result in outbound conversation history
# ===========================================================================

def test_vertex_translates_tool_use_blocks_in_assistant_history():
    """HOTFIX-VertexParity: prior assistant turns containing tool_use blocks
    MUST be translated to functionCall parts in Vertex contents[]. Pre-hotfix
    behavior dropped these silently, breaking multi-turn tool work.

    HOTFIX-beta2 2026-05-22: also locks the no-`id` invariant -- Vertex REST
    rejects an `id` field on functionCall with HTTP 400; the outbound
    functionCall must carry {name, args} only. The user-reported error was
    "Unknown name 'id' at 'contents[N].parts[M].function_call'". Gemini
    matches functionResponse->functionCall by name, not id, so dropping it
    is correctness-preserving.
    """
    from server.engine_rebuild.vertex_stream import _translate_messages

    messages = (
        {"role": "user", "content": "Read foo.py"},
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "Reading the file"},
                {"type": "tool_use", "id": "call_abc", "name": "read_file",
                 "input": {"path": "foo.py"}},
            ],
        },
    )
    contents = _translate_messages(messages)

    # 2 contents expected: user msg + assistant msg (NOT 1, which would be
    # the pre-hotfix bug where assistant got dropped entirely)
    assert len(contents) == 2
    assistant = contents[1]
    assert assistant["role"] == "model"
    fc_parts = [p for p in assistant["parts"] if "functionCall" in p]
    assert len(fc_parts) == 1, (
        f"expected 1 functionCall part; got parts={assistant['parts']!r}"
    )
    fc = fc_parts[0]["functionCall"]
    assert fc["name"] == "read_file"
    assert fc["args"] == {"path": "foo.py"}
    # HOTFIX-beta2: id MUST NOT appear on the outbound functionCall. Vertex
    # REST API rejects it with HTTP 400.
    assert "id" not in fc, (
        f"functionCall outbound MUST NOT include 'id' field (Vertex REST "
        f"rejects it); got fc={fc!r}"
    )


def test_vertex_translates_tool_result_blocks_in_user_history():
    """HOTFIX-VertexParity: prior user turns containing tool_result blocks
    MUST be translated to functionResponse parts. Pre-hotfix behavior
    dropped these silently, so Gemini never saw the result of its tool
    calls on subsequent turns.
    """
    from server.engine_rebuild.vertex_stream import _translate_messages

    messages = (
        {"role": "user", "content": "Read foo.py"},
        {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "call_abc", "name": "read_file",
                 "input": {"path": "foo.py"}},
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "call_abc",
                 "content": "file contents here", "is_error": False},
            ],
        },
    )
    contents = _translate_messages(messages)

    assert len(contents) == 3
    tool_response_turn = contents[2]
    assert tool_response_turn["role"] == "user"
    fr_parts = [p for p in tool_response_turn["parts"] if "functionResponse" in p]
    assert len(fr_parts) == 1
    fr = fr_parts[0]["functionResponse"]
    assert fr["name"] == "read_file"
    assert fr["response"]["content"] == "file contents here"
    assert fr["response"]["is_error"] is False


def test_vertex_drops_orphan_tool_result_without_matching_tool_use():
    """A tool_result whose tool_use_id has no preceding tool_use is dropped
    rather than fabricating a placeholder name (Vertex rejects orphan
    functionResponses; fabricating would hide upstream bugs).
    """
    from server.engine_rebuild.vertex_stream import _translate_messages

    messages = (
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "orphan_id",
                 "content": "result", "is_error": False},
            ],
        },
    )
    contents = _translate_messages(messages)
    # The orphan tool_result is dropped; the empty user turn is also dropped
    # (no parts after filtering).
    assert contents == []


# ===========================================================================
# Gap 3: thoughtSignature round-trip on outbound assistant turns
# ===========================================================================

def test_vertex_outbound_thought_signature_round_trip():
    """HOTFIX-VertexParity: assistant tool_use blocks carrying
    provider_metadata.gemini_thought_signature MUST emit the
    base64-encoded continuation token as a sibling thoughtSignature field
    on the functionCall part. Pre-hotfix the metadata was silently lost,
    breaking Gemini's thinking continuation across tool-call turns.
    """
    from server.engine_rebuild.vertex_stream import _translate_messages

    sig_b64 = base64.b64encode(b"continuation-token").decode("ascii")
    messages = (
        {"role": "user", "content": "Do work"},
        {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "c1", "name": "do_thing",
                 "input": {"x": 1},
                 "provider_metadata": {"gemini_thought_signature": sig_b64}},
            ],
        },
    )
    contents = _translate_messages(messages)
    assistant_part = contents[1]["parts"][0]
    assert assistant_part["functionCall"]["name"] == "do_thing"
    assert assistant_part["thoughtSignature"] == sig_b64


# ===========================================================================
# Gap 4: outbound tools array
# ===========================================================================

def test_vertex_request_body_includes_tools_when_enabled_tools_set():
    """HOTFIX-VertexParity: when context.enabled_tools is non-empty, the
    Vertex request body MUST include a tools[] array with translated
    functionDeclarations. Pre-hotfix the tools key was absent entirely,
    so Gemini never knew which tools existed.
    """
    from server.engine_rebuild.vertex_stream import _build_request_body

    ctx = _Ctx(
        messages=({"role": "user", "content": "Hi"},),
        enabled_tools=(
            {
                "name": "read_file",
                "description": "Read a file from disk",
                "input_schema": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
        ),
    )
    body = _build_request_body(ctx)
    assert "tools" in body, "tools key MUST be present when enabled_tools non-empty"
    assert isinstance(body["tools"], list) and len(body["tools"]) == 1
    decls = body["tools"][0]["functionDeclarations"]
    assert len(decls) == 1
    assert decls[0]["name"] == "read_file"
    assert decls[0]["description"] == "Read a file from disk"
    assert decls[0]["parameters"]["type"] == "object"


def test_vertex_request_body_omits_tools_when_no_enabled_tools():
    """When enabled_tools is empty, the tools key MUST be absent entirely
    (omission, not empty list) so Gemini does not get confused by an
    explicit zero-tool declaration.
    """
    from server.engine_rebuild.vertex_stream import _build_request_body
    ctx = _Ctx(messages=({"role": "user", "content": "Hi"},))
    body = _build_request_body(ctx)
    assert "tools" not in body


def test_vertex_uses_camelCase_function_declarations_not_snake_case():
    """The REST shape is camelCase functionDeclarations. SDK objects use
    snake_case (function_declarations). The Vertex translator emits REST
    shape so httpx can serialize directly without an SDK marshalling step.
    """
    from server.engine_rebuild.vertex_stream import _translate_tools_rest
    out = _translate_tools_rest((
        {"name": "t", "description": "d", "input_schema": {"type": "object"}},
    ))
    assert out is not None
    assert "functionDeclarations" in out[0]
    assert "function_declarations" not in out[0]


# ===========================================================================
# Gap 5: toolConfig.functionCallingConfig (both Google and Vertex)
# ===========================================================================

def test_vertex_request_body_sets_function_calling_config_mode_auto_when_tools_present():
    """HOTFIX-VertexParity: explicit AUTO mode declaration improves tool-use
    reliability vs absent config. When tools are present, toolConfig MUST
    be set; when absent, the toolConfig key MUST also be absent.
    """
    from server.engine_rebuild.vertex_stream import _build_request_body
    ctx = _Ctx(
        messages=({"role": "user", "content": "Hi"},),
        enabled_tools=({"name": "t", "description": "d", "input_schema": {"type": "object"}},),
    )
    body = _build_request_body(ctx)
    assert "toolConfig" in body
    fcc = body["toolConfig"]["functionCallingConfig"]
    assert fcc["mode"] == "AUTO"


def test_vertex_omits_tool_config_when_no_tools():
    from server.engine_rebuild.vertex_stream import _build_request_body
    ctx = _Ctx(messages=({"role": "user", "content": "Hi"},))
    body = _build_request_body(ctx)
    assert "toolConfig" not in body


# ===========================================================================
# Gap 6: schema pruning applied to vertex tool params
# ===========================================================================

def test_vertex_tool_schema_strips_gemini_unsupported_keywords():
    """HOTFIX-VertexParity: _translate_tools_rest must reuse the
    _gemini_safe_schema pruner so Gemini-unsupported JSON Schema keywords
    (additionalProperties, $ref, patternProperties, etc.) are stripped from
    tool parameter schemas. Otherwise Vertex rejects the tool with a 400.
    """
    from server.engine_rebuild.vertex_stream import _translate_tools_rest
    out = _translate_tools_rest((
        {
            "name": "t",
            "description": "d",
            "input_schema": {
                "type": "object",
                "additionalProperties": False,  # Gemini-unsupported
                "$schema": "http://json-schema.org/draft-07/schema#",  # Gemini-unsupported
                "properties": {
                    "x": {
                        "type": "string",
                        "patternProperties": {"^a": {}},  # Gemini-unsupported nested
                    },
                },
            },
        },
    ))
    params = out[0]["functionDeclarations"][0]["parameters"]
    assert "additionalProperties" not in params
    assert "$schema" not in params
    assert "patternProperties" not in params["properties"]["x"]
    # Non-stripped keys preserved
    assert params["type"] == "object"
    assert params["properties"]["x"]["type"] == "string"


# ===========================================================================
# Gap 7: thinking config in request body
# ===========================================================================

def test_vertex_request_body_includes_thinking_config_when_enabled_gemini_3x():
    """HOTFIX-VertexParity: ThinkingMode.ENABLED + a Gemini 3.x model MUST
    emit thinkingConfig with thinkingLevel (3.x uses discrete levels) plus
    includeThoughts=True. Pre-hotfix Gemini was never told to emit thinking.
    """
    from server.engine_rebuild.vertex_stream import _build_request_body

    ctx = _Ctx(
        messages=({"role": "user", "content": "Hi"},),
        # the real gemini-3-flash-preview row's axes (manifest_data.json)
        model_config=_ModelConfig(
            model_id="gemini-3-flash-preview",
            thinking_levels=("minimal", "low", "medium", "high")),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=10_000),
    )
    body = _build_request_body(ctx)
    cfg = body["generationConfig"]["thinkingConfig"]
    assert cfg["includeThoughts"] is True
    assert cfg["thinkingLevel"] == "MEDIUM"  # 10_000 -> MEDIUM
    assert "thinkingBudget" not in cfg  # 3.x uses level, not budget


def test_vertex_request_body_includes_thinking_config_when_enabled_gemini_2x():
    """ThinkingMode.ENABLED + a Gemini 2.x model MUST emit thinkingConfig
    with thinkingBudget (2.x uses numeric budget) plus includeThoughts.
    """
    from server.engine_rebuild.vertex_stream import _build_request_body

    ctx = _Ctx(
        messages=({"role": "user", "content": "Hi"},),
        # the real gemini-2.5-pro row's axes (manifest_data.json)
        model_config=_ModelConfig(model_id="gemini-2.5-pro",
                                  thinking_budget_control=True),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=7_500),
    )
    body = _build_request_body(ctx)
    cfg = body["generationConfig"]["thinkingConfig"]
    assert cfg["includeThoughts"] is True
    assert cfg["thinkingBudget"] == 7_500
    assert "thinkingLevel" not in cfg


def test_vertex_request_body_omits_thinking_config_when_disabled_no_effort():
    """ThinkingMode.DISABLED + no effort_level: thinkingConfig is omitted."""
    from server.engine_rebuild.vertex_stream import _build_request_body
    ctx = _Ctx(messages=({"role": "user", "content": "Hi"},))
    body = _build_request_body(ctx)
    assert "thinkingConfig" not in body["generationConfig"]
