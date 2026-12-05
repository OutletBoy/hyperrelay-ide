"""B6 live-smoke catch (2026-07-14): a local reasoning model's THINKING tokens
count against the same output budget, so the conservative 4096 floor for local
models (no manifest entry) is EXHAUSTED by reasoning and the answer is dropped
(finish_reason=length before any content). Fix (LA-approved Option A): a
thinking-capable model gets a reasoning-sized output budget instead of the floor.

Oracle: the observed smoke failure (qwen3 renders the bubble, drops the answer)
+ the LA ruling. The assembler + renderer were PROVEN innocent (two reproductions);
the real cause is the payload's max_tokens cap.

modelsense-floor attempt 3, item 9: the floor is model_router.REASONING_OUTPUT_FLOOR,
applied by request_output_cap to an UNKNOWN limit a local server needs; a KNOWN
limit goes verbatim (openai_stream no longer keeps its own copy or bump). The
contexts below are production-shaped: a model with no manifest row has
max_output_known=False.
"""
from __future__ import annotations

from server.engine_rebuild.model_router import REASONING_OUTPUT_FLOOR, ModelConfig, Provider
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext
from server.engine_rebuild.openai_stream import _build_payload

_REASONING_OUTPUT_FLOOR = REASONING_OUTPUT_FLOOR


def _ctx(model_id, provider, max_out, supports_thinking, known=True):
    mc = ModelConfig(
        model_id=model_id, provider=Provider(provider),
        max_output_tokens=max_out, supports_thinking=supports_thinking,
        supports_vision=False, supports_effort=False, context_window=32_000,
        max_output_known=known,
    )
    return TurnContext(
        messages=({"role": "user", "content": "17+8?"},),
        system_blocks=(), enabled_tools=(), model_config=mc,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
        effort_level=None, api_key="",
    )


def test_local_thinking_model_gets_reasoning_budget_not_the_floor():
    """qwen-class: supports_thinking + the 4096 local floor -> the budget is
    bumped to the reasoning floor so thinking doesn't starve the answer.
    Local (ollama) is NON-reasoning by _is_reasoning_model (only o1/o3/o4/gpt-5),
    so the cap lands on max_tokens."""
    body = _build_payload(_ctx("qwen3:0.6b", "ollama", 4096, True, known=False))
    assert body["max_tokens"] == _REASONING_OUTPUT_FLOOR, (
        "a thinking-capable model at the floor must get the reasoning budget")
    assert _REASONING_OUTPUT_FLOOR > 4096, "the reasoning floor must exceed the base floor"


def test_local_model_with_a_known_limit_keeps_it():
    """A local model whose limit IS known is sent that limit verbatim, thinking or
    not (attempt 3, item 9: the floor is for an unknown limit only)."""
    assert _build_payload(_ctx("llama3.2:1b", "ollama", 4096, False))["max_tokens"] == 4096
    assert _build_payload(_ctx("qwen3:0.6b", "ollama", 8192, True))["max_tokens"] == 8192


def test_cloud_reasoning_model_below_floor_is_NOT_bumped():
    """THE sec-14 mutant: a CLOUD reasoning model that resolves BELOW the reasoning
    floor (gpt-5.x actually resolves 16384 on this exact openai_stream path) must
    keep its DELIBERATE manifest budget VERBATIM -- the bump is local-scoped, so an
    unconditional version would raise gpt-5 to 32768 and risk an over-limit 400.
    Mutant: drop the keyless/local scoping and this fails."""
    body = _build_payload(_ctx("gpt-5.6-luna", "openai", 16384, True))
    # gpt-5 is _is_reasoning_model True -> max_completion_tokens branch
    assert body["max_completion_tokens"] == 16384, (
        "a cloud reasoning model's manifest budget must NOT be bumped")


def test_thinking_model_already_above_floor_not_lowered():
    """The bump only raises to the floor; a thinking model whose cap already
    exceeds it keeps its larger cap."""
    big = _REASONING_OUTPUT_FLOOR + 5000
    body = _build_payload(_ctx("qwen3:0.6b", "ollama", big, True))
    assert body["max_tokens"] == big
