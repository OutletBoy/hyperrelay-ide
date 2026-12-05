"""
Rebuild Engine -- the tool loop's assistant turn
================================================
Builds the assistant message that authored a batch of tool calls, appended to
history before the matching tool results. Every provider this engine drives
(Anthropic natively, Gemini via function_call Parts, OpenAI-compatible via
tool_calls) refuses a tool result whose originating assistant turn is absent.

Two shapes (extracted from ``agent_runner`` at opus55bridge-e, plan D9):

* **Anthropic, with captured blocks** -- the model's own content array, in
  the order it streamed: signed ``thinking`` and ``redacted_thinking`` blocks
  exactly as received (empty thinking text included -- the ``omitted``
  display), text blocks where the model wrote them, and each tool call at its
  own position. The provider requires this within a tool-use turn: thinking
  blocks go back "complete and unmodified", and the blocks of that message
  cannot be "rearrange[d], edit[ed], or partially drop[ped]"
  (build-with-claude/thinking, fetched 2026-09-23).
* **Every other provider** (and an Anthropic turn with nothing captured) --
  the reply text first, then the tool calls, as before.

In both shapes an empty text block is left out (Anthropic rejects one) and a
tool call is sent exactly as the loop dispatched it, so each one sent has its
tool result in the next message.

Continue across tool calls (keypool-c1f): a paused reply's finished tool
steps go back as the turn's own exchange (``tool_exchange``), each step's
assistant turn built by ``build_tool_turn`` -- this same code, for every
provider -- from what the step saved (``step_record``: the provider that
wrote its call ids and the model call's captured blocks; Gemini's thought
signature rides each saved call's ``provider_metadata``).

keypool-c1f-fix (item 4): the record also says whether that send's thinking
was on (``thinking_on``), and each step is checked against THIS send's
thinking through ``SIGNED_REASONING`` -- each wire's own way of carrying the
model's signed reasoning back (Claude: a thinking block among the step's
blocks; Gemini: the thought signature on the step's calls). A wire in
``NO_SIGNED_REASONING`` replays nothing signed and is never refused for it.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from server.engine_rebuild.anthropic_thinking import sends_thinking
from server.engine_rebuild.key_pool_continue import STEP_KEY, tool_steps_of
from server.engine_rebuild.model_router import Provider
from server.engine_rebuild.stream_events import ToolUseBlock, TurnResult
from server.engine_rebuild.thinking_config import ThinkingMode
from server.engine_rebuild.workload import WorkloadKind

__all__ = ["NO_SIGNED_REASONING", "SENDS_THINKING", "SIGNED_REASONING", "STEP_KEY",
           "build_tool_turn", "step_record", "thinking_on", "tool_exchange"]

#: The block types replayed verbatim. Everything else in a captured array is
#: either a tool call (sent from the dispatched call) or not replayed.
_SIGNED_TYPES = frozenset({"thinking", "redacted_thinking"})
_TOOL_TYPES = frozenset({"tool_use", "server_tool_use"})


def build_tool_turn(
    result: TurnResult | None,
    collected_tools: list[ToolUseBlock],
    provider: Provider,
) -> dict[str, Any]:
    """The assistant message for this tool batch, ready to append to history."""
    blocks = result.content_blocks if result is not None else ()
    if provider is Provider.ANTHROPIC and blocks:
        content = _replay_in_order(blocks, collected_tools)
    else:
        text = (result.response_text or "") if result is not None else ""
        content = _text_then_tools(text, collected_tools)
    return {"role": "assistant", "content": content}


def _tool_use_dict(tu: ToolUseBlock) -> dict[str, Any]:
    block: dict[str, Any] = {
        "type": "tool_use",
        "id": tu.tool_use_id,
        "name": tu.name,
        "input": tu.input,
    }
    if tu.provider_metadata is not None:
        block["provider_metadata"] = tu.provider_metadata
    return block


def _text_then_tools(text: str, tools: list[ToolUseBlock]) -> list[dict[str, Any]]:
    content: list[dict[str, Any]] = []
    if text:
        content.append({"type": "text", "text": text})
    content.extend(_tool_use_dict(tu) for tu in tools)
    return content


def _replay_in_order(
    blocks: tuple[dict[str, Any], ...],
    tools: list[ToolUseBlock],
) -> list[dict[str, Any]]:
    """The captured array with each tool call resolved to the dispatched call.

    A captured tool call the loop did not dispatch (the advisor server tool,
    which never becomes a tool call) is left out, as before -- sending it
    would leave a tool call with no result. A dispatched call missing from
    the capture (only possible when a retried stream gave it a new id) goes
    at the end, so every dispatched call is still answered.
    """
    by_id = {tu.tool_use_id: tu for tu in tools}
    placed: set[str] = set()
    content: list[dict[str, Any]] = []
    for block in blocks:
        kind = block.get("type")
        if kind in _SIGNED_TYPES:
            content.append(dict(block))
        elif kind == "text":
            if block.get("text"):
                content.append(dict(block))
        elif kind in _TOOL_TYPES:
            tu = by_id.get(block.get("id"))
            if tu is not None and tu.tool_use_id not in placed:
                placed.add(tu.tool_use_id)
                content.append(_tool_use_dict(tu))
    content.extend(_tool_use_dict(tu) for tu in tools if tu.tool_use_id not in placed)
    return content


# ---------------------------------------------------------------------------
# Continue across tool calls (keypool-c1f)
# ---------------------------------------------------------------------------

# ``STEP_KEY`` (the ``tool_use`` part key a step's record is saved under)
# lives in key_pool_continue, which moves the record when a call never ran.


def step_record(provider: Any, blocks: Iterable[Any],
                thinking: Optional[bool] = None) -> dict[str, Any]:
    """What a saved tool step keeps to be sent again (plan check fold 1): the
    provider that wrote its call ids, and the model call's own captured
    blocks in stream order (Claude's signed thinking among them). Saved on
    the step's first ``tool_use`` part as ``STEP_KEY``; Gemini's thought
    signature rides each ``tool_use`` part's ``provider_metadata``.
    ``thinking`` (keypool-c1f-fix): whether that send's thinking was on
    (``thinking_on``); left out when the send did not say."""
    name = getattr(provider, "value", provider)
    record = {"provider": name if isinstance(name, str) else "",
              "blocks": [dict(b) for b in blocks if isinstance(b, dict)]}
    if thinking is not None:
        record["thinking"] = bool(thinking)
    return record


#: keypool-c1g item 3: a wire whose bridge reports the thinking a send carries
#: -- its own resolver's answer, so this check and the send cannot disagree.
#: A wire not here reads the resolved profile (below).
SENDS_THINKING = {Provider.ANTHROPIC.value: sends_thinking}


def thinking_on(thinking_spec: Any, effort_level: Any, model_config: Any) -> Optional[bool]:
    """Whether a send asks the model to reason (keypool-c1f-fix), read from
    what the request resolved -- its thinking spec, its effort level and the
    model's resolved profile, never a model name. A wire in
    ``SENDS_THINKING`` answers with its bridge's own resolver (Claude:
    ``anthropic_thinking.sends_thinking``). Elsewhere: on when the spec is
    not off; when the profile cannot turn it off (adaptive-only with the
    between-call notes, sent adaptive regardless); or when an effort level
    is set on a model that reasons. None when the send does not say."""
    if thinking_spec is None or model_config is None:
        return None
    reader = SENDS_THINKING.get(getattr(getattr(model_config, "provider", None), "value", None))
    if reader is not None:
        return bool(reader(thinking_spec, model_config, effort_level))
    if getattr(thinking_spec, "mode", None) is not ThinkingMode.DISABLED:
        return True
    if (getattr(model_config, "thinking_progress_updates", False)
            and not getattr(model_config, "thinking_budget_control", False)):
        return True
    return effort_level is not None and bool(getattr(model_config, "supports_thinking", False))


def _signed_blocks(step: dict[str, Any], record: dict[str, Any]) -> bool:
    return any(isinstance(b, dict) and b.get("type") in _SIGNED_TYPES
               for b in record.get("blocks") or ())


def _signed_calls(step: dict[str, Any], record: dict[str, Any]) -> bool:
    """Gemini signs only the first call of a parallel batch, so one is enough."""
    return any(isinstance(c.get("provider_metadata"), dict)
               and c["provider_metadata"].get("gemini_thought_signature")
               for c in step["calls"])


#: How each wire carries a step's signed reasoning back (what the bridges'
#: history translators replay from a step built by ``build_tool_turn``).
SIGNED_REASONING = {
    Provider.ANTHROPIC.value: _signed_blocks,
    Provider.GOOGLE.value: _signed_calls,
    Provider.VERTEX.value: _signed_calls,
}
#: Wires that replay nothing signed (tool calls go back as plain calls). Every
#: wire a key pool serves is in exactly one of the two (a test holds it closed).
NO_SIGNED_REASONING = frozenset({Provider.OPENAI.value, Provider.XAI.value,
                                 Provider.DEEPSEEK.value})


def tool_exchange(parts: Iterable[Any], provider: Any, *, needs_signed: bool,
                  offered: Optional[set] = None) -> tuple[tuple[dict[str, Any], ...], int, str]:
    """A paused reply's tool steps as the turn's own exchange (plan item 1):
    each step's assistant turn built by ``build_tool_turn`` -- the code the
    tool loop uses mid-turn, for every provider -- then its results as one
    user turn, in saved order. ``(messages, steps, "")`` or ``((), 0, reason)``.
    ``needs_signed``: this send's thinking is on (``thinking_on``), so a wire
    in ``SIGNED_REASONING`` wants each step's signed reasoning back.

    * ``old_reply`` -- a step cannot be rebuilt (``tool_steps_of``); or, with
      ``needs_signed`` on a signing wire, it was saved before steps kept their
      record (fold 1), or its record lacks the signed reasoning and does not
      say whether thinking was on (a keypool-c1f record).
    * ``settings_changed`` -- with ``needs_signed`` on a signing wire, a step
      lacks its signed reasoning because thinking was off when it was saved
      (keypool-c1f-fix item 4). Saved with thinking on, a step the model did
      not reason on goes back as it was.
    * ``tools_changed`` -- a saved call names a tool not in ``offered``, or a
      step was written by another provider (its ids are that provider's):
      fold 7. A model change within one provider, same tools, runs.
    """
    steps, reason = tool_steps_of(parts)
    if reason:
        return (), 0, reason
    name = getattr(provider, "value", provider)
    signed = SIGNED_REASONING.get(name) if needs_signed else None
    messages: list[dict[str, Any]] = []
    for step in steps:
        record = step["calls"][0].get(STEP_KEY)
        if not isinstance(record, dict):
            if signed is not None:
                return (), 0, "old_reply"
            record = {}
        if record.get("provider") and record.get("provider") != name:
            return (), 0, "tools_changed"
        if offered is not None and any(c.get("name") not in offered for c in step["calls"]):
            return (), 0, "tools_changed"
        if signed is not None and not signed(step, record) and record.get("thinking") is not True:
            return (), 0, "settings_changed" if record.get("thinking") is False else "old_reply"
        tools = [ToolUseBlock(tool_use_id=c["id"], name=c["name"], input=c.get("input") or {},
                              provider_metadata=c.get("provider_metadata")) for c in step["calls"]]
        blocks = tuple(b for b in record.get("blocks") or () if isinstance(b, dict))
        result = TurnResult(response_text=step["text"], thinking_text="", tool_calls=tuple(tools),
                            input_tokens=0, output_tokens=0, stop_reason="tool_use",
                            workload_kind=WorkloadKind.INTERACTIVE, content_blocks=blocks)
        messages.append(build_tool_turn(result, tools, provider))
        messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": r["tool_use_id"], "content": r.get("content"),
             "is_error": bool(r.get("is_error"))} for r in step["results"]]})
    return tuple(messages), len(steps), ""
