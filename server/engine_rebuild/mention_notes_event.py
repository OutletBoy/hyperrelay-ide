"""The ``mention_notes`` stream event: one @-mention slice's whole wire contract.

Plan: docs/PLANS/rebuild-engine/2026-09-23-mentionexpand-an-at-mention-reaches-the-model-as-its-file.md

It lives in its own module so the event list (``stream_events``) and the wire
catalog (``sse_event_catalog``), both past the section-9 size line, do not grow:
``stream_events`` re-exports the class and lists it in ``StreamEvent``; the
catalog builds its entry from ``MentionNotesEvent.WIRE``. Imports nothing from
``engine_rebuild``, so neither of those modules can import it in a cycle.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar


@dataclass(frozen=True)
class MentionNotesEvent:
    """What happened to the @-mentioned files the model did not get whole
    (``mention_expand.expand_mentions``).

    Each note is one plain sentence -- "HyperRelay did not send .env: it may
    hold secrets." -- and the model received the SAME sentences as a part of
    the turn, so, unlike a safety notice, nothing here is hidden from it. The
    frame is written once, before the model's first token, and is not stored:
    the next turn's history is built from the person's own words.

    Fields:
        notes -- the sentences, in the order the mentions appear
    """
    notes: tuple[str, ...]

    #: The catalog entry's fields (``sse_event_catalog._CatalogEntry(**WIRE)``).
    WIRE: ClassVar[dict[str, Any]] = {
        "wire_name": "mention_notes",
        "payload_schema": {
            "type": "object",
            "properties": {
                "notes": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["notes"],
        },
        "description": (
            "mentionexpand: one plain sentence per @-mentioned file the model "
            "did not get whole -- refused (a secret, an ignored file, not text, "
            "outside the project, over the size budget) or sent cut. The model "
            "got the same sentences as a part of the turn; the frontend shows "
            "each one to the person. Written once, before the model's first "
            "token; never stored."
        ),
    }
