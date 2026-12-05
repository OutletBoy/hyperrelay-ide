"""Rebuild Engine -- user-channel notice events.

Events the PERSON sees and the model never reads: they are written to the SSE
wire and nowhere else (never a content part, never a tool result). Moved out of
``stream_events`` by opus55bridge D7 (modelsense, sec-9 size limit) and
re-exported there; ``stream_events.StreamEvent`` still names both.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar


@dataclass(frozen=True)
class SafetyNoticeEvent:
    """A small user-only note that a safety measure stopped, held, or reversed
    something (e2 design sec-2.3; census C4/E4).

    USER CHANNEL ONLY, and that is the whole reason this is its own event rather
    than a field on an existing one. It is written to the SSE wire and NOWHERE
    else: it is not a content part, so it never enters the chat file, and it is
    not a tool result, so the model never reads it. The model receives the terse
    rule-blind refusal that already ships. A note that told the model which guard
    fired and where its switch lives would be a social-engineering script, not a
    help message -- and history is model-readable on the very next turn.

    Every field is composed server-side by ``confinement.safety_notice`` from its
    registry; the enforcement point supplies only a stable feature id and a short
    summary. That split is what keeps a second source of feature names from
    existing (plan rider 1).

    Fields:
        session_id      -- session the notice belongs to; with ``ts`` it is the
                           correlation key the Audit Log Viewer clicks through on
        feature_id      -- the registry's stable id for the protection that fired
        feature_name    -- what the user sees that protection called
        toggleable      -- True when the user can switch this protection off
        settings_anchor -- the exact Settings control to deep-link, non-empty IFF
                           ``toggleable``; never a generic pointer at the page
        floor_text      -- the "there is no switch for this one" sentence, present
                           only on a hard-floor notice
        summary         -- the enforcement point's short sentence about what was
                           stopped
        ts              -- ISO-8601 UTC, in the audit stream's own shape so the
                           viewer compares two readings of one clock
    """
    session_id: str
    feature_id: str
    feature_name: str
    toggleable: bool = False
    settings_anchor: str = ""
    floor_text: str = ""
    summary: str = ""
    ts: str = ""


@dataclass(frozen=True)
class ModelNotice:
    """One plain line telling the person HyperRelay adjusted a request for
    their model (opus55bridge D7): today, that a setting the provider
    rejected by name was left off and the message sent again
    (``request_self_heal``). USER CHANNEL ONLY -- shown, never saved into the
    chat and never read by the model, like ``SafetyNoticeEvent``.

    Fields:
        text -- the ASCII line the person reads
    """
    text: str


# ---------------------------------------------------------------------------
# Key pool events (keypool-a2; plan decision 6). USER CHANNEL ONLY, like the
# notices above: shown, never saved into the chat, never read by the model.
# They carry the pool's and the keys' NAMES, never a key value. keypool-c
# renders them; until then the page passes them on.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class KeyRotated:
    """The pool moved this reply to its next key after a key's own limit.

    Fields:
        pool_id   -- the pool's id
        pool_name -- the pool's name, as the person wrote it
        from_key  -- the name of the key that hit its limit
        to_key    -- the name of the key the reply goes on with
        reason    -- the limit (``key_pool_errors``: rate, quota, credit,
                     refused, cannot_reach_model)
        message   -- the ASCII line the person reads
    """
    pool_id: str
    pool_name: str
    from_key: str
    to_key: str
    reason: str
    message: str


@dataclass(frozen=True)
class KeyWaiting:
    """Every key of the pool is resting; the reply waits for the first one
    back. Sent at least once a second while it waits, so Stop is seen.

    Fields:
        pool_id, pool_name -- as on ``KeyRotated``
        next_try_s         -- seconds until the next key may be tried
        message            -- the ASCII line the person reads
    """
    pool_id: str
    pool_name: str
    next_try_s: float
    message: str


@dataclass(frozen=True)
class ProviderWaiting:
    """The provider has not started answering yet (slowwait): sent each tick
    of ``first_word_watch`` once the attempt has been silent for its notice
    time, so the page shows the truth instead of a blank bubble and the pump
    sees a Stop between frames. Ended by the first event of the attempt. Shown,
    never saved, never read by the model; not a key event (any send has it).

    Fields:
        provider_label -- the plain provider name ("Google"), or "the model"
        waited_s       -- seconds this attempt has waited (monotonic clock)
        message        -- the ASCII line a screen reader hears (no count in it)
    """
    provider_label: str
    waited_s: float
    message: str

    #: The catalog entry's fields (``sse_event_catalog_notices``).
    WIRE: ClassVar[dict[str, Any]] = {
        "wire_name": "provider_waiting",
        "payload_schema": {"type": "object", "properties": {
            "provider_label": {"type": "string"}, "waited_s": {"type": "number"},
            "message": {"type": "string"}},
            "required": ["provider_label", "waited_s", "message"]},
        "description": ("slowwait: the provider has not started this reply yet; show "
                        "'Waiting for <provider_label> to start' with waited_s counting "
                        "up, cleared by the first word, a Stop or an error. Never saved."),
    }


@dataclass(frozen=True)
class PoolPaused:
    """Every key of the pool is on its hour wait: the reply ends here.

    Fields:
        pool_id, pool_name -- as on ``KeyRotated``
        message            -- the ASCII line the person reads (brief point 39)
        reasons            -- one ``{"key", "kind", "back_at"}`` per key, in
                              the person's order (``back_at``: epoch seconds)
        first_back_at      -- epoch seconds the first key is tried again, or None
    """
    pool_id: str
    pool_name: str
    message: str
    reasons: tuple = ()
    first_back_at: float | None = None


@dataclass(frozen=True)
class StreamContinued:
    """Another key of the pool carries this reply on from what it kept
    (keypool-c1b; parent keypool-c fold 2): the reply is NOT started again --
    its text and finished steps stay, the next key's repeat of the end is
    already trimmed (``key_pool_continue``), and only reasoning that was cut
    part-way is dropped. ``AttemptDropped`` is the other case: the attempt is
    thrown away. Shown, never saved, never read by the model.

    Fields:
        attempt          -- the number of the send about to start (2 = the first)
        kept_chars       -- characters of reply text this model call keeps so
                            far, across every key
        dropped_thinking -- the reasoning streamed after the last kept text was
                            cut part-way and is cleared
        message          -- the ASCII line the person reads
    """
    attempt: int
    kept_chars: int = 0
    dropped_thinking: bool = False
    message: str = "Another key carries the reply on from where it was cut."

    #: The catalog entry's fields (``sse_event_catalog_notices``).
    WIRE: ClassVar[dict[str, Any]] = {
        "wire_name": "stream_continued",
        "payload_schema": {"type": "object", "properties": {
            "attempt": {"type": "integer"}, "kept_chars": {"type": "integer"},
            "dropped_thinking": {"type": "boolean"}, "message": {"type": "string"}},
            "required": ["attempt", "kept_chars", "dropped_thinking", "message"]},
        "description": ("keypool-c1b: another key of the reply's pool carries the reply "
                        "on from what it kept; keep what is shown (clear only the cut "
                        "reasoning when dropped_thinking) and mark the seam. Never saved."),
    }


@dataclass(frozen=True)
class ReplyModel:
    """modelname-b: the model answering this reply, sent once as the stream's
    first frame so the live bubble names it from the start (the per-chat pick
    already applied; ``model_name`` the capability layer's friendly name, else
    the id -- ``stream_parts.reply_model_tag``). Not sent on a Continue (the
    reply keeps its saved model) nor when the send names no model. Shown,
    never read by the model; the saved entry carries the same two fields.
    """
    model: str
    model_name: str

    #: The catalog entry's fields (``sse_event_catalog_notices``).
    WIRE: ClassVar[dict[str, Any]] = {
        "wire_name": "reply_model",
        "payload_schema": {"type": "object", "properties": {
            "model": {"type": "string"}, "model_name": {"type": "string"}},
            "required": ["model", "model_name"]},
        "description": ("modelname-b: the model answering this reply (id and friendly "
                        "name), the stream's first frame; the page names it on the "
                        "live bubble's header. Never sent on a Continue."),
    }
