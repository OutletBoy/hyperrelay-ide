"""C1-R -- clause C4 (session-stable environment) + clause C5 (serialization
determinism), the two non-history halves of the 07-07 cache-aware contract.

Oracle (ADR-022 -- the code is NEVER its own oracle):
  * docs/superpowers/specs/2026-07-07-prompt-caching-design.md
    -- Sec 3 clause C4 ("session-stable environment"), clause C5
       ("serialization determinism ... on the wire-adjacent json.dumps sites
       named in Sec 2.4"), and Sec 2.4 which NAMES those sites.
  * docs/superpowers/specs/2026-07-27-unified-caching-chain.md
    -- Sec 3 P-1 (runtime-verified, never build-time declared) and the C1-R row
       of Sec 5.
  * CLAUDE.md Sec 24.0 model roster -- the model-identity fields are per-call
    because a mid-session model switch is a routine one-click action here.

Why these two clauses share a file: both are "the prompt's own bytes must not
move unless something real moved".  C4 is the SOURCE half (do not freeze what
churns, do not re-run what does not); C5 is the WIRE half (identical logical
payload must serialize to identical bytes).  The history half lives in the
sibling ``test_c1r_history_byte_stability.py``.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import patch

import pytest


# ===========================================================================
# CLAUSE C5 -- serialization determinism at the four wire-adjacent sites
# ===========================================================================
#
# THE DISCRIMINATOR.  Every C5 test below feeds the SAME logical mapping twice
# with DIFFERENT key insertion orders.  Python preserves insertion order, so
# ``json.dumps`` without ``sort_keys`` emits different bytes for the two --
# which is exactly the drift that makes a provider's prefix cache miss on a
# request whose meaning never changed.  The assertion is therefore only
# satisfiable by a key-order-stable serializer; it is not a tautology.
#
# The two variants are built by literal, hand-written orderings rather than by
# ``reversed()`` over one dict, so the fixture cannot silently degenerate into
# comparing an object with itself.

_PAYLOAD_ORDER_A: dict[str, Any] = {
    "zeta": 1,
    "alpha": {"inner_z": True, "inner_a": [3, 1, 2]},
    "middle": "value",
}

_PAYLOAD_ORDER_B: dict[str, Any] = {
    "middle": "value",
    "alpha": {"inner_a": [3, 1, 2], "inner_z": True},
    "zeta": 1,
}


def test_c5_fixture_orderings_really_differ_before_serialization():
    """Guard on the guard: if the two fixtures ever serialize identically under
    a NAIVE dump, every C5 assertion below becomes vacuous."""
    assert _PAYLOAD_ORDER_A == _PAYLOAD_ORDER_B, (
        "the two fixtures must be the same MAPPING -- only the key order differs"
    )
    assert json.dumps(_PAYLOAD_ORDER_A) != json.dumps(_PAYLOAD_ORDER_B), (
        "the fixtures no longer differ under a naive dump; the C5 tests below "
        "would pass without any key-order guarantee and prove nothing"
    )


# --- site 1: openai_compat_history.py `_stringify` (tool_result content) -----

def test_c5_openai_tool_result_body_is_key_order_stable():
    """Spec Sec 2.4 site 1 (openai_compat_history.py:41).

    A tool_result whose content is a structured mapping is stringified into the
    OpenAI ``role=tool`` body.  Two logically identical results must produce the
    same bytes, or every replay of that turn is a fresh cache prefix.
    """
    from server.engine_rebuild.openai_compat_history import translate_messages

    def _out(payload):
        return translate_messages(
            (),
            ({
                "role": "user",
                "content": [{
                    "type": "tool_result",
                    "tool_use_id": "call_1",
                    "content": payload,
                }],
            },),
        )

    a = _out(_PAYLOAD_ORDER_A)
    b = _out(_PAYLOAD_ORDER_B)
    assert a == b, (
        "tool_result serialization is key-order dependent -- the same tool "
        f"result replays as different bytes:\n  A={a}\n  B={b}"
    )


# --- site 2: openai_compat_history.py tool_use input -> `arguments` ----------

def test_c5_openai_tool_call_arguments_are_key_order_stable():
    """Spec Sec 2.4 site 2 (openai_compat_history.py:73).

    The assistant's own prior tool call is re-serialized on every replay.  Key
    order in ``arguments`` is not semantic to any provider, but it IS bytes --
    so it must be pinned.
    """
    from server.engine_rebuild.openai_compat_history import translate_messages

    def _args(payload):
        out = translate_messages(
            (),
            ({
                "role": "assistant",
                "content": [{
                    "type": "tool_use",
                    "id": "call_1",
                    "name": "file_read",
                    "input": payload,
                }],
            },),
        )
        return out[0]["tool_calls"][0]["function"]["arguments"]

    a, b = _args(_PAYLOAD_ORDER_A), _args(_PAYLOAD_ORDER_B)
    assert a == b, (
        f"tool_call arguments are key-order dependent:\n  A={a}\n  B={b}"
    )


# --- site 3: responses_stream.py function_call_output.output ----------------

def test_c5_responses_function_call_output_is_key_order_stable():
    """Spec Sec 2.4 site 3 (responses_stream.py:255 at authoring time; :274 at
    HEAD -- re-verified by C1-R, the drift is line movement only)."""
    from server.engine_rebuild import responses_stream as rs

    def _output(payload):
        _instructions, items = rs._cc_messages_to_responses_input([
            {"role": "tool", "tool_call_id": "call_1", "content": payload},
        ])
        return items[0]["output"]

    a, b = _output(_PAYLOAD_ORDER_A), _output(_PAYLOAD_ORDER_B)
    assert a == b, (
        f"Responses function_call_output is key-order dependent:\n  A={a}\n  B={b}"
    )


# --- site 4: vertex_stream.py -- the whole REST request body ----------------

@dataclass
class _VertexModelConfig:
    model_id: str = "gemini-3-flash-preview"
    max_output_tokens: int = 4096


@dataclass
class _VertexCtx:
    """Minimal TurnContext stand-in carrying only the fields
    ``_build_request_body`` reads (mirrors the shim in
    tests/sprint12.8/test_vertex_parity_hotfix.py)."""
    messages: tuple[dict[str, Any], ...] = ()
    system_blocks: tuple[str, ...] = ()
    enabled_tools: tuple[dict[str, Any], ...] = ()
    model_config: _VertexModelConfig = field(default_factory=_VertexModelConfig)
    thinking_spec: Any = None
    effort_level: str | None = None
    api_key: str = "test-key"

    def __post_init__(self):
        if self.thinking_spec is None:
            from server.engine_rebuild.thinking_config import (
                ThinkingMode,
                ThinkingSpec,
            )
            self.thinking_spec = ThinkingSpec(
                mode=ThinkingMode.DISABLED, budget_tokens=None
            )


def _vertex_ctx(tool_input: dict[str, Any]) -> _VertexCtx:
    return _VertexCtx(
        messages=(
            {"role": "user", "content": "run it"},
            {
                "role": "assistant",
                "content": [{
                    "type": "tool_use",
                    "id": "call_1",
                    "name": "file_read",
                    "input": tool_input,
                }],
            },
        ),
        system_blocks=("system prefix",),
    )


def test_c5_vertex_request_body_bytes_are_key_order_stable():
    """Spec Sec 2.4 site 4 (vertex_stream.py:578 at authoring time; :579 at
    HEAD).  The serialized body is what goes on the wire, so its bytes are the
    unit of comparison -- not the dict, which compares equal under any key
    order and would make this assertion vacuous."""
    from server.engine_rebuild.vertex_stream import serialize_request_body

    a = serialize_request_body(_vertex_ctx(_PAYLOAD_ORDER_A))
    b = serialize_request_body(_vertex_ctx(_PAYLOAD_ORDER_B))
    assert isinstance(a, bytes) and isinstance(b, bytes)
    assert a == b, (
        "the Vertex request body is key-order dependent -- an identical turn "
        f"serializes to different bytes:\n  A={a!r}\n  B={b!r}"
    )


def test_c5_vertex_serializer_is_the_one_the_stream_path_uses():
    """The helper must not become a test-only parallel path.  Pinning the call
    keeps the tested serializer and the shipped serializer the same object --
    otherwise the test above proves a byte-stability nobody's request enjoys."""
    import inspect

    from server.engine_rebuild import vertex_stream

    # newmodels N3: stream_vertex sends each attempt through _stream_vertex_once
    assert "_stream_vertex_once" in inspect.getsource(vertex_stream.stream_vertex)
    source = inspect.getsource(vertex_stream._stream_vertex_once)
    assert "serialize_request_body(context)" in source, (
        "stream_vertex no longer routes its body through "
        "serialize_request_body -- the C5 guarantee is bypassed on the wire"
    )
    assert "json.dumps(_build_request_body" not in source, (
        "stream_vertex re-inlined an unguarded json.dumps of the body"
    )


# ===========================================================================
# CLAUSE C4 -- session-stable environment, MEMOIZED BY DRIVER
# ===========================================================================
#
# C4 is the one clause in the six whose failure mode is CORRECTNESS, not cost.
# The naive reading of "memoize gather_environment() per session" freezes the
# MODEL-IDENTITY fields at session start -- after which a mid-session model
# switch (a routine one-click action in this IDE, CLAUDE.md Sec 24.0) leaves the
# prompt telling the model it is the previous one.  So the tests below assert
# BOTH directions:
#
#   * the EXPENSIVE, root-driven piece (the git subprocess) is memoized, keyed
#     by the thing that actually drives it; and
#   * every PER-CALL argument still flows through on every call.
#
# The invalidation set is derived from the struct field by field, never listed
# by example -- keying the cache ON the driver means there is no event list to
# forget to maintain.

@pytest.fixture(autouse=True)
def _clear_env_caches():
    """Process-lifetime caches must not leak between tests (or from whatever
    ran before this module)."""
    from server.engine_rebuild import env_snapshot as es

    def _clear():
        # getattr-guarded so a MISSING cache surfaces as the failing behavioural
        # assertion in each test, not as a fixture setup error that hides it.
        for name in ("_check_git_repo", "_detect_shell", "_process_platform"):
            fn = getattr(es, name, None)
            clear = getattr(fn, "cache_clear", None)
            if clear is not None:
                clear()

    _clear()
    yield
    _clear()


def _gather(**overrides):
    from server.engine_rebuild.env_snapshot import gather_environment

    kwargs = dict(
        project_root="/tmp/c1r_root",
        model="claude-opus-5",
        provider="anthropic",
    )
    kwargs.update(overrides)
    return gather_environment(**kwargs)


def test_c4_repeated_gathers_on_one_root_run_the_git_probe_once():
    """The expensive piece.  At HEAD ``assemble()`` is called once per
    agent-loop ITERATION (agent_loop.py:198), so an unmemoized probe is a git
    subprocess per iteration, per turn, forever.

    THE CALLS DELIBERATELY VARY THE MODEL (Helper discriminator, adopted at
    adjudication): two implementation shapes report "memoized" and pass a
    same-args count -- (A) a memo whose effective key INCLUDES the model,
    which re-probes on every mid-session model switch and silently defeats
    the clause exactly when the LA switches models (routine); (B) the probe
    keyed by root alone, which survives them.  Varying the model here makes
    the count discriminate A from B BEHAVIORALLY -- the structural
    ``cache_clear`` guard below only catches functools shapes, not a
    hand-rolled dict memo."""
    from server.engine_rebuild import env_snapshot as es

    with patch.object(es.subprocess, "run", wraps=es.subprocess.run) as spy:
        _gather(model="claude-opus-5")
        _gather(model="claude-sonnet-5", is_fast_mode=True)
        _gather(model="claude-fable-5")

    assert spy.call_count == 1, (
        f"the git work-tree probe ran {spy.call_count} times for one project "
        f"root across model-varying calls -- its cache key must be the root "
        f"ALONE (a key containing the model re-probes on every model switch)"
    )


def test_c4_a_different_root_re_probes():
    """The key IS the driver: a workspace switch invalidates BY CONSTRUCTION,
    with no event list to maintain and nothing to forget to call."""
    from server.engine_rebuild import env_snapshot as es

    with patch.object(es.subprocess, "run", wraps=es.subprocess.run) as spy:
        _gather(project_root="/tmp/c1r_root_a")
        _gather(project_root="/tmp/c1r_root_b")
        _gather(project_root="/tmp/c1r_root_a")

    assert spy.call_count == 2, (
        f"expected one probe per distinct root (2), got {spy.call_count} -- "
        f"either the cache is not keyed by root, or it is not a cache"
    )


def test_c4_model_identity_fields_are_never_frozen_by_the_cache():
    """THE correctness guard.  A whole-struct session memo would make this
    assertion fail, and the prompt would tell the model it is the OLD one after
    a mid-session switch."""
    first = _gather(model="claude-opus-5")
    second = _gather(model="claude-sonnet-5")

    assert first.model_id != second.model_id, (
        "model_id was frozen across calls -- the environment block would "
        "misidentify the model after a mid-session switch"
    )
    assert first.model_marketing_name != second.model_marketing_name, (
        "model_marketing_name was frozen across calls"
    )


def test_c4_fast_mode_flag_is_never_frozen_by_the_cache():
    """The fast-mode toggle is mid-session and one click; the rendered block
    changes with it (env_snapshot.format_environment_block)."""
    assert _gather(is_fast_mode=False).is_fast_mode is False
    assert _gather(is_fast_mode=True).is_fast_mode is True


def test_c4_additional_dirs_are_per_call_not_keyed_by_root():
    """C1-R FINDING vs the dispatch's driver table: ``additional_dirs`` arrives
    as a PER-CALL argument (assembler.py reads it out of session_context), not
    as a function of ``project_root``.  Caching it under the root key would
    serve a stale directory list to a second caller on the same root, so it is
    grouped with the per-call fields, not with is_git_repo."""
    same_root = "/tmp/c1r_shared_root"
    a = _gather(project_root=same_root, additional_dirs=["/one"])
    b = _gather(project_root=same_root, additional_dirs=["/one", "/two"])

    assert a.additional_dirs == ("/one",)
    assert b.additional_dirs == ("/one", "/two"), (
        "additional_dirs was served from a root-keyed cache -- a second caller "
        "on the same root would see the first caller's directory list"
    )


def test_c4_gather_environment_itself_is_not_memoized():
    """Structural guard against the naive optimisation this clause exists to
    forbid.  ``functools`` caches advertise themselves via ``cache_clear``; a
    wrapped ``gather_environment`` is exactly the whole-struct memo that
    freezes the model-identity fields."""
    from server.engine_rebuild.env_snapshot import gather_environment

    assert not hasattr(gather_environment, "cache_clear"), (
        "gather_environment is memoized as a whole struct -- clause C4 "
        "forbids this: it freezes model_id / model_marketing_name / "
        "knowledge_cutoff / is_fast_mode, which are per-call by driver"
    )


def test_c4_process_immutable_fields_are_computed_once():
    """platform / shell / os-version have no in-process driver at all, so they
    resolve once per process rather than once per turn."""
    from server.engine_rebuild import env_snapshot as es

    with patch.object(es.platform, "version", wraps=es.platform.version) as spy:
        _gather()
        _gather()

    assert spy.call_count == 1, (
        f"platform.version() ran {spy.call_count} times -- it is "
        f"process-immutable and must resolve once"
    )


def test_c4_date_block_is_not_part_of_the_environment_snapshot():
    """The date/time block stays dynamic and post-boundary (07-07 spec Sec 3
    C4's closing sentence).  If it ever migrated into EnvironmentFacts it would
    inherit the memoization and freeze the clock."""
    from server.engine_rebuild.env_snapshot import EnvironmentFacts

    field_names = set(EnvironmentFacts.__dataclass_fields__)
    assert not (field_names & {"date", "today", "now", "timestamp", "time"}), (
        f"a time-valued field entered EnvironmentFacts: {sorted(field_names)}"
    )
