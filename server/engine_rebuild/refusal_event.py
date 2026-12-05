"""
Rebuild Engine -- The Refusal Event and Its Wire Schema
=======================================================
``ModelRefusal`` moved here from ``stream_events.py`` by refusalnotice RN-1
(the anti-monolith limit: that file was over its soft ceiling and the slice
added eight fields). ``stream_events`` re-exports it, so every existing
``from server.engine_rebuild.stream_events import ModelRefusal`` still works.
``MODEL_REFUSAL_SCHEMA`` is the ``model_refusal`` wire payload schema the SSE
catalog registers; ``tests/test_refusalnotice.py`` pins it against the
serialized payload so the two cannot drift.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ModelRefusal:
    """The provider declined the request (opus55bridge-d, D5).

    ONE normalized event for every provider's refusal or safety stop:
    Anthropic ``stop_reason: "refusal"`` + ``stop_details``, Gemini / Vertex
    safety ``finishReason`` and ``promptFeedback.blockReason``, OpenAI
    ``refusal`` content and ``content_filter``, DeepSeek ``content_filter``,
    xAI ``refusal``. Build it with ``refusal.make_refusal`` so the plain
    words are the same whichever provider refused.

    Fields:
        provider      -- the provider that refused ("anthropic", "google", ...)
        category      -- normalized policy-area key, "" when none was given
        area          -- the policy area in plain words, "" when none
        explanation   -- the provider's own human-readable text, "" when none
                         (vendor: display it, never parse it)
        message       -- the plain-words line the person reads
        vendor_signal -- the wire field that carried it, for audit

    Filled by the turn handler (refusalnotice RN-1) through
    ``refusal.finish_refusal``, which knows the request; a bridge leaves them
    at their defaults:
        model         -- the model id the request actually ran on (unchanged;
                         nothing reroutes a refused request)
        stage         -- "before_output" or "mid_stream"; "" before filling
        after_tool_call -- a tool call was streamed before the refusal (it
                         never runs)
        partial_text  -- the reply text streamed before a mid-stream refusal;
                         unfinished, kept only inside the refusal record
        billing       -- the plain-words billing line for this provider
        billing_rule  -- its key: not_billed / billed / billed_so_far /
                         input_only / tokens_reported / local / unknown
        input_tokens, output_tokens -- the provider's own counts, 0 if none
    """
    provider: str
    category: str
    area: str
    explanation: str
    message: str
    vendor_signal: str
    model: str = ""
    stage: str = ""
    after_tool_call: bool = False
    partial_text: str = ""
    billing: str = ""
    billing_rule: str = ""
    input_tokens: int = 0
    output_tokens: int = 0


MODEL_REFUSAL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "provider": {"type": "string"},
        "category": {"type": "string"},
        "area": {"type": "string"},
        "explanation": {"type": "string"},
        "message": {"type": "string"},
        "vendor_signal": {"type": "string"},
        "model": {"type": "string"},
        "stage": {"type": "string",
                  "enum": ["before_output", "mid_stream", ""]},
        "after_tool_call": {"type": "boolean"},
        "partial_text": {"type": "string"},
        "billing": {"type": "string"},
        "billing_rule": {"type": "string"},
        "input_tokens": {"type": "integer"},
        "output_tokens": {"type": "integer"},
    },
    "required": [
        "provider", "category", "area", "explanation",
        "message", "vendor_signal", "model", "stage",
        "after_tool_call", "partial_text", "billing",
        "billing_rule", "input_tokens", "output_tokens",
    ],
}
