"""
Rebuild Engine -- OpenAI-Compatible History Translator
======================================================
The in-memory ledger uses the Anthropic-shaped typed-block format
(``{"role": "assistant", "content": [{"type": "tool_use", ...}]}``).
The OpenAI Chat Completions wire format is a different shape: assistant
turns carrying tool calls must surface those calls as a ``tool_calls``
array with JSON-serialized ``arguments``, and tool results must appear
as separate ``role="tool"`` messages correlated by ``tool_call_id``.

This module is the single projection layer between the canonical ledger
and the OpenAI-compatible transports (OpenAI, xAI, DeepSeek). Keeping
it here lets the three providers share one behaviour and eliminates the
drift risk of three duplicated translators.

The translator is transport-agnostic -- it performs no HTTP work and
takes no state beyond its input arguments.
"""

from __future__ import annotations

import json
from typing import Any

__all__ = ("translate_messages",)


def _stringify(value: Any) -> str:
    """Coerce tool-result payloads into the string shape OpenAI wants.

    The ledger permits structured ``content`` on tool_result blocks for
    providers that preserve shape (Anthropic, Gemini). OpenAI's tool
    role accepts only a string body, so anything non-string is serialized
    to JSON before dispatch.

    ``sort_keys=True`` is the C1-R clause-C5 byte-stability guarantee (07-07
    spec Sec 3 C5; this is Sec 2.4 site 1).  Python dicts preserve INSERTION
    order, so the same tool result reached by a different code path -- or read
    back from a differently-ordered persisted record -- would otherwise
    serialize to different bytes and break the provider's prefix cache on a
    turn whose meaning never changed.  Key order carries no JSON semantics, so
    normalizing it is byte-only: no field is added, removed, or retyped.
    """
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return str(value)


def _project_assistant_with_blocks(
    blocks: list[dict[str, Any]],
) -> dict[str, Any]:
    """Collapse a typed-block assistant turn into the OpenAI envelope.

    All ``text`` blocks are concatenated into the ``content`` string; all
    ``tool_use`` blocks are projected into the ``tool_calls`` array with
    their inputs JSON-encoded. When no text blocks exist the content
    defaults to the empty string -- OpenAI rejects ``None`` on assistant
    turns that carry tool_calls in some deployments.
    """
    text_parts: list[str] = []
    tool_calls: list[dict[str, Any]] = []

    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            text_value = block.get("text", "")
            if isinstance(text_value, str) and text_value:
                text_parts.append(text_value)
        elif btype == "tool_use":
            call_id = block.get("id") or ""
            name = block.get("name") or ""
            raw_input = block.get("input", {})
            try:
                # sort_keys: C1-R clause C5, Sec 2.4 site 2. Every replay of an
                # earlier tool call re-serializes this input; a stable key order
                # keeps the replayed bytes identical turn over turn.
                arguments = json.dumps(
                    raw_input, ensure_ascii=False, sort_keys=True
                )
            except (TypeError, ValueError):
                arguments = "{}"
            tool_calls.append({
                "id": call_id,
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": arguments,
                },
            })

    record: dict[str, Any] = {
        "role": "assistant",
        "content": "".join(text_parts),
    }
    if tool_calls:
        record["tool_calls"] = tool_calls
    return record


def _project_user_blocks(
    blocks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Project a typed-block user turn into OpenAI wire messages.

    ``tool_result`` blocks become separate ``role="tool"`` rows.
    ``image`` blocks become ``image_url`` content parts and ``text``
    blocks become ``text`` content parts; when any are present they
    are emitted as a single ``role="user"`` message with a multimodal
    content-parts array AFTER the tool rows: the tool rows must follow
    the assistant's ``tool_calls`` directly, so a user row placed first
    would orphan them. A user turn carries both when the person's words
    join the tool results of a step (phonesend-3 steer messages).
    """
    out: list[dict[str, Any]] = []
    content_parts: list[dict[str, Any]] = []

    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "tool_result":
            out.append({
                "role": "tool",
                "tool_call_id": block.get("tool_use_id", "") or "",
                "content": _stringify(block.get("content", "")),
            })
        elif btype == "image":
            source = block.get("source", {})
            mime = source.get("media_type", "image/png")
            b64 = source.get("data", "")
            content_parts.append({
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{b64}"},
            })
        elif btype == "text":
            text_value = block.get("text", "")
            if isinstance(text_value, str) and text_value:
                content_parts.append({"type": "text", "text": text_value})

    if content_parts:
        out.append({"role": "user", "content": content_parts})

    return out


def translate_messages(
    system_blocks: tuple[str, ...],
    messages: tuple[dict[str, Any], ...],
) -> list[dict[str, Any]]:
    """Project the canonical ledger onto the OpenAI wire format.

    The output array always begins with a ``role="system"`` row when any
    system segments are supplied. Each ledger message is emitted in
    order; assistant turns with typed-block content project into a
    single assistant row with optional ``tool_calls``, and user turns
    whose content is a list of ``tool_result`` blocks expand into one
    ``role="tool"`` row per block.
    """
    out: list[dict[str, Any]] = []

    if system_blocks:
        out.append({
            "role": "system",
            "content": "\n\n".join(system_blocks),
        })

    for msg in messages:
        role = msg.get("role", "user")
        if role == "system":
            continue

        content = msg.get("content", "")

        if isinstance(content, list):
            if role == "assistant":
                out.append(_project_assistant_with_blocks(content))
            elif role == "user":
                out.extend(_project_user_blocks(content))
            continue

        record: dict[str, Any] = {"role": role, "content": content}
        correlated = msg.get("tool_call_id")
        if correlated:
            record["tool_call_id"] = correlated
        out.append(record)

    return out
