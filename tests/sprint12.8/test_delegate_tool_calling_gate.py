"""S2.5-b Slice A DEFECT-2 -- honest gate: a delegate-backed web_search must
NOT be offered to an active model that cannot emit tool calls.

Root cause (code + DeepSeek-docs verified 2026-06-06): the delegate mechanism
rides on the ACTIVE model issuing a web_search tool CALL that WebSearchTool
reroutes to the delegate. deepseek-reasoner / deepseek-r1 cannot make ANY tool
call (DeepSeek API rejects the `tools` param for the reasoner surface), so
deepseek_stream._build_payload already DROPS tool schemas for it. Offering the
delegate-backed tool to a reasoner active is therefore a false promise. The gate
mirrors the wire-side drop on the OFFERING side, from one shared source.
"""
import inspect

from server.engine_rebuild import agent_capabilities
from server.engine_rebuild.agent_capabilities import model_supports_tool_calling
from server.engine_rebuild import deepseek_stream
from server.routes import stream_request_parser


def test_reasoner_models_cannot_tool_call():
    assert model_supports_tool_calling("deepseek-reasoner") is False
    assert model_supports_tool_calling("deepseek-r1") is False
    assert model_supports_tool_calling("DeepSeek-Reasoner") is False  # case-insensitive


def test_tool_calling_models_supported():
    assert model_supports_tool_calling("deepseek-chat") is True
    assert model_supports_tool_calling("claude-opus-4-8") is True
    assert model_supports_tool_calling("gpt-4o") is True
    # Vertex-pathed Gemini: bared before the prefix check (mirrors web-search gate)
    assert model_supports_tool_calling("publishers/google/models/gemini-3.5-flash") is True
    # Section 14 false-negative guard: cross-provider REASONER analogs that DO
    # tool-call MUST stay True. A row wrongly stating tool_calling false
    # (o3 / gemini / grok) would FAIL here, not silently strip their offering.
    assert model_supports_tool_calling("o3") is True                       # OpenAI o-series: reasons AND tool-calls (Responses)
    assert model_supports_tool_calling("gemini-2.5-pro") is True           # Gemini thinking still tool-calls
    assert model_supports_tool_calling("grok-4-1-fast-reasoning") is True  # grok reasoning still tool-calls


def test_empty_or_none_model_is_not_tool_capable():
    assert model_supports_tool_calling("") is False
    assert model_supports_tool_calling(None) is False


def test_single_source_drop_matches_offer():
    # ADR-026: the wire-side tool-DROP (deepseek_stream._drops_tools) and the
    # offering-side tool-calling gate MUST agree on the reasoner family. If they
    # drift, the parser offers a delegate the wire then silently drops -- the
    # exact divergence this consolidation prevents.
    for m in ("deepseek-reasoner", "deepseek-r1", "deepseek-chat"):
        assert deepseek_stream._drops_tools(m) == (not model_supports_tool_calling(m))


def test_deepseek_stream_uses_the_shared_gate():
    # Structural single-source (reasonday-d2): the wire drop IS the offering
    # gate (identity), reading the profile -- no name tuple left to drift.
    assert deepseek_stream.model_supports_tool_calling is model_supports_tool_calling
    assert not hasattr(agent_capabilities, "REASONER_TOOL_GAP_PREFIXES")
    assert not hasattr(deepseek_stream, "_REASONER_MODEL_PREFIXES")


def test_delegate_gate_consults_tool_calling_predicate():
    # Structural tripwire: the stream parser's delegate-present computation MUST
    # consult model_supports_tool_calling, else a non-tool-calling active (R1) is
    # offered a delegate it can never reach (DEFECT-2 regression).
    src = inspect.getsource(stream_request_parser)
    assert "model_supports_tool_calling(" in src, (
        "stream_request_parser MUST gate _delegate_present on "
        "model_supports_tool_calling, else a reasoner active is falsely offered "
        "a delegate-backed web_search it cannot invoke")
