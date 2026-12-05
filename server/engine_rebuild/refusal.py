"""
Rebuild Engine -- Provider Refusals, One Event, One Set of Plain Words
======================================================================
opus55bridge-d (D5). Every provider has its own way of saying "I will not
answer this": a stop reason, a finish reason, a refusal field. Each bridge
reads ITS provider's native channel and calls one of the readers below, so
the person always sees the same card in the same words, naming the policy
area when the provider names one.

Native channels (vendor docs read 2026-09-23; table in the bridge guide
``docs/Master-Project-Guide/rebuild/backend/providers/refusals.md``):

- Anthropic: ``stop_reason == "refusal"`` with ``stop_details.category`` /
  ``.explanation`` (both may be null) on ``message_delta``.
- Google Gemini API and Vertex AI: ``Candidate.finishReason`` in the safety
  set below; ``promptFeedback.blockReason`` (prompt blocked, no candidates).
- OpenAI: ``refusal`` content (Chat ``delta.refusal``; Responses
  ``response.refusal.done``); Chat ``finish_reason == "content_filter"``.
- DeepSeek: ``finish_reason == "content_filter"``.
- xAI: ``refusal`` string on the message delta.

A reader returns ``None`` for anything that is not a refusal: an ordinary end
of turn never becomes one. This module never retries and never switches
model; the person decides what happens next. ``finish_refusal`` (called by
the turn handler, refusalnotice RN-1) adds the model id, the stage, the
unfinished text and the billing line (``refusal_billing``).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from server.engine_rebuild.refusal_billing import billing_for
from server.engine_rebuild.stream_events import ModelRefusal

# Normalized policy area -> the words the person reads. Anthropic's category
# codes are used as-is; other providers' codes are mapped onto keys here.
_AREA_WORDS: dict[str, str] = {
    # Anthropic stop_details.category (refusals-and-fallback, 2026-09-23)
    "cyber": "computer security",
    "bio": "biology and lab safety",
    "frontier_llm": "building competing AI models",
    "reasoning_extraction": "revealing the model's private reasoning",
    "general_harms": "general safety",
    # Google Gemini API / Vertex AI finishReason and blockReason
    "safety": "general safety",
    "prohibited_content": "content the provider does not allow",
    "blocklist": "a blocked word or phrase",
    "personal_info": "private personal information",
    "recitation": "copying protected text word for word",
    "image_safety": "image safety",
    "model_armor": "a safety filter set on the Google Cloud account",
    "jailbreak": "getting around the model's safety rules",
    "escalation": "a stricter safety rule",
    # OpenAI and DeepSeek finish_reason
    "content_filter": "the provider's content filter",
}

# Gemini API + Vertex AI enum values that mean "stopped for policy" -> key.
# Closed set, read from both vendors' FinishReason / BlockedReason enums
# (2026-09-23). Deliberately absent: STOP, MAX_TOKENS, LANGUAGE, OTHER (as a
# finish reason), MALFORMED_FUNCTION_CALL, UNEXPECTED_TOOL_CALL,
# TOO_MANY_TOOL_CALLS, NO_IMAGE, IMAGE_OTHER, MISSING_THOUGHT_SIGNATURE,
# MALFORMED_RESPONSE -- none of them is a policy decision.
_GEMINI_FINISH: dict[str, str] = {
    "SAFETY": "safety",
    "PROHIBITED_CONTENT": "prohibited_content",
    "BLOCKLIST": "blocklist",
    "SPII": "personal_info",
    "RECITATION": "recitation",
    "IMAGE_SAFETY": "image_safety",
    "IMAGE_PROHIBITED_CONTENT": "image_safety",
    "IMAGE_RECITATION": "recitation",
    "MODEL_ARMOR": "model_armor",
    "ESCALATION": "escalation",
}
# Any blockReason other than the unspecified default means the prompt was
# blocked; OTHER carries no area, so it reads as the generic line.
_GEMINI_BLOCK: dict[str, str] = {
    "SAFETY": "safety",
    "PROHIBITED_CONTENT": "prohibited_content",
    "BLOCKLIST": "blocklist",
    "IMAGE_SAFETY": "image_safety",
    "MODEL_ARMOR": "model_armor",
    "JAILBREAK": "jailbreak",
    "OTHER": "",
}
_GEMINI_UNSPECIFIED = {"", "BLOCK_REASON_UNSPECIFIED", "BLOCKED_REASON_UNSPECIFIED",
                       "FINISH_REASON_UNSPECIFIED"}

# refusalnotice RN-1: true on every path -- the unfinished text of a
# mid-stream refusal IS kept (marked), and the person is offered the same
# model again, never pointed at another one.
_TAIL = "Your message is still in the chat; you can reword it or send it again."


# refusalnotice F5: a category code this table does not know yet (a vendor
# adds areas over time) is never the headline; the raw code stays in
# ``ModelRefusal.category`` for a small secondary detail on the card.
UNNAMED_AREA = "a safety area the provider did not name"


def area_words(category: str) -> str:
    """Plain words for a policy-area key; an unknown key reads as UNNAMED_AREA."""
    if not category:
        return ""
    return _AREA_WORDS.get(category, UNNAMED_AREA)


def make_refusal(
    provider: str,
    category: str | None,
    explanation: str | None,
    vendor_signal: str,
) -> ModelRefusal:
    """Build the one normalized refusal event, plain words included."""
    cat = (category or "").strip()
    area = area_words(cat)
    # kept exactly as sent: pieces of a streamed refusal are joined by
    # merge_refusals, and trimming here would eat their spaces
    text = explanation if isinstance(explanation, str) else ""
    return ModelRefusal(
        provider=provider,
        category=cat,
        area=area,
        explanation=text,
        message=_message(area, text, "", "", False),
        vendor_signal=vendor_signal,
    )


def _message(area: str, explanation: str, stage: str, partial_text: str,
             after_tool_call: bool) -> str:
    """The plain-words line: what stopped it, when, and what the person can do."""
    if area == UNNAMED_AREA:
        words = [f"The provider's safety check stopped this request, in {area}."]
    elif area:
        words = [f"The provider's safety check stopped this request (policy area: {area})."]
    elif explanation.strip():
        words = ["The model declined this request and gave its own reason."]
    else:
        words = ["The provider's safety check stopped this request without naming a reason."]
    if stage == "before_output":
        words.append("It stopped before it wrote anything.")
    elif stage == "mid_stream":
        words.append("It stopped part-way through its reply.")
        if partial_text:
            words.append("What it had written is saved with this chat, marked "
                         "unfinished, and is not sent to the model again.")
        if after_tool_call:
            words.append("The tool step it had started did not run.")
    words.append(_TAIL)
    return " ".join(words)


def finish_refusal(
    refusal: ModelRefusal,
    *,
    platform: str,
    model: str,
    stage: str,
    after_tool_call: bool,
    partial_text: str,
    input_tokens: int,
    output_tokens: int,
) -> ModelRefusal:
    """Fill in what only the request knows (refusalnotice RN-1).

    ``platform`` is the provider the request went to; it names the notice
    unless it is unknown, in which case the bridge's own name stays. The
    model id is recorded as it ran: nothing here chooses another model.
    """
    named = platform if platform and platform != "unknown" else refusal.provider
    rule, line = billing_for(refusal.provider, platform, refusal.category, stage,
                             input_tokens, output_tokens)
    return replace(
        refusal,
        provider=named,
        model=model,
        stage=stage,
        after_tool_call=after_tool_call,
        partial_text=partial_text,
        billing=line,
        billing_rule=rule,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        message=_message(refusal.area, refusal.explanation, stage, partial_text,
                         after_tool_call),
    )


def merge_refusals(first: ModelRefusal, later: ModelRefusal) -> ModelRefusal:
    """Join a refusal streamed in pieces (OpenAI-shaped ``delta.refusal``)."""
    return make_refusal(
        first.provider,
        first.category or later.category,
        (first.explanation + later.explanation) if later.explanation else first.explanation,
        first.vendor_signal,
    )


def _field(obj: Any, name: str) -> Any:
    """Read a field from an SDK object or a plain dict (the SDK keeps fields
    it does not know yet, such as ``stop_details``, as raw dicts)."""
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _enum_name(value: Any) -> str:
    """``FinishReason.SAFETY`` / ``"SAFETY"`` / None -> ``"SAFETY"`` / ``""``."""
    if value is None:
        return ""
    name = getattr(value, "name", None)
    text = name if isinstance(name, str) else str(value)
    return text.rsplit(".", 1)[-1].strip().upper()


def refusal_from_anthropic(stop_reason: Any, stop_details: Any) -> ModelRefusal | None:
    """Anthropic: branch on ``stop_reason`` (vendor), read the detail if any."""
    if stop_reason != "refusal":
        return None
    return make_refusal(
        "anthropic",
        _field(stop_details, "category"),
        _field(stop_details, "explanation"),
        "stop_reason=refusal",
    )


def refusal_from_gemini(
    provider: str,
    finish_reason: Any = None,
    block_reason: Any = None,
) -> ModelRefusal | None:
    """Google Gemini API / Vertex AI: a blocked prompt or a policy finish."""
    block = _enum_name(block_reason)
    if block and block not in _GEMINI_UNSPECIFIED:
        return make_refusal(provider, _GEMINI_BLOCK.get(block, ""), None,
                            f"blockReason={block}")
    finish = _enum_name(finish_reason)
    if finish in _GEMINI_FINISH:
        return make_refusal(provider, _GEMINI_FINISH[finish], None,
                            f"finishReason={finish}")
    return None


def refusal_from_chat_completions(
    provider: str,
    *,
    refusal_text: Any = None,
    finish_reason: Any = None,
) -> ModelRefusal | None:
    """OpenAI-shaped chunks. Each bridge passes ONLY the signals its own
    provider documents: xAI the refusal text, DeepSeek the finish reason,
    OpenAI-compatible both."""
    if isinstance(refusal_text, str) and refusal_text:
        return make_refusal(provider, None, refusal_text, "delta.refusal")
    if finish_reason == "content_filter":
        return make_refusal(provider, "content_filter", None,
                            "finish_reason=content_filter")
    return None


def refusal_from_gemini_chunk(chunk: Any) -> ModelRefusal | None:
    """Gemini API refusal signals on one streamed SDK chunk (its prompt
    feedback, then each candidate's finish reason), or None. Moved here from
    google_stream (aimakeup-d, sec-9)."""
    feedback = getattr(chunk, "prompt_feedback", None)
    refusal = refusal_from_gemini("google", block_reason=getattr(feedback, "block_reason", None))
    if refusal is not None:
        return refusal
    for candidate in getattr(chunk, "candidates", None) or ():
        refusal = refusal_from_gemini(
            "google", finish_reason=getattr(candidate, "finish_reason", None))
        if refusal is not None:
            return refusal
    return None
