"""Rebuild Engine -- wire-catalog entries for the user-channel notice events.

``SafetyNoticeEvent`` (safety_notice) and ``ModelNotice`` (model_notice), moved
out of ``sse_event_catalog`` by opus55bridge D7 (modelsense, sec-9 size limit);
the key pool events (keypool-a2) and ``StreamContinued`` (keypool-c1b, built
from its own ``WIRE`` attribute).
``WireEventCatalog._build_typed_map`` merges them in; the catalog stays the
single registry.
"""
from __future__ import annotations

from typing import Any


def notice_entries(entry_cls: Any) -> dict[type, Any]:
    """The notice entries, built with the catalog's own entry class."""
    from server.engine_rebuild.stream_events_notices import (
        ModelNotice,
        ReplyModel,
        ProviderWaiting,
        SafetyNoticeEvent,
        StreamContinued,
    )
    return {**_key_pool_entries(entry_cls),
        StreamContinued: entry_cls(**StreamContinued.WIRE),   # keypool-c1b
        ReplyModel: entry_cls(**ReplyModel.WIRE),             # modelname-b
        ProviderWaiting: entry_cls(**ProviderWaiting.WIRE),   # slowwait
        SafetyNoticeEvent: entry_cls(
            wire_name="safety_notice",
            payload_schema={
                "type": "object",
                "properties": {
                    "session_id": {"type": "string"},
                    "feature_id": {"type": "string"},
                    "feature_name": {"type": "string"},
                    "toggleable": {"type": "boolean"},
                    "settings_anchor": {"type": "string"},
                    "floor_text": {"type": "string"},
                    "summary": {"type": "string"},
                    "ts": {"type": "string"},
                },
                "required": ["session_id", "feature_id", "feature_name"],
            },
            description=(
                "A small USER-ONLY note that a safety measure stopped, held, "
                "or reversed an action (e2-s2a; design sec-2.3). Composed "
                "server-side by confinement.safety_notice from its registry: "
                "`feature_name` is what the user sees the protection called, "
                "and the two-case honesty contract lives in the payload -- "
                "`settings_anchor` deep-links the exact Settings control and "
                "is non-empty IF AND ONLY IF `toggleable`, while a hard-floor "
                "notice carries `floor_text` instead and no pointer at all. "
                "USER CHANNEL ONLY: this frame is never persisted as a "
                "content part and never echoed into a tool result, because "
                "history is model-readable on the next turn and a "
                "model-readable 'switch X off to continue' is a "
                "social-engineering script (census C4). `(session_id, ts)` is "
                "the correlation key the Audit Log Viewer clicks through on."
            ),
        ),
        ModelNotice: entry_cls(
            wire_name="model_notice",
            payload_schema={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
            description=(
                "One plain line that HyperRelay adjusted the request for "
                "this model (opus55bridge D7: a setting the provider "
                "rejected by name was left off and the message sent "
                "again). The page shows it as a short notice. USER "
                "CHANNEL ONLY: never saved into the chat, never read by "
                "the model."
            ),
        ),
    }


_POOL = {"pool_id": {"type": "string"}, "pool_name": {"type": "string"},
         "message": {"type": "string"}}


def _key_pool_entries(entry_cls: Any) -> dict[type, Any]:
    """keypool-a2: the three key pool events (plan decision 6). USER CHANNEL
    ONLY; names of the pool and its keys, never a key value."""
    from server.engine_rebuild.stream_events_notices import KeyRotated, KeyWaiting, PoolPaused
    return {
        KeyRotated: entry_cls(
            wire_name="key_rotated",
            payload_schema={
                "type": "object",
                "properties": {**_POOL, "from_key": {"type": "string"},
                               "to_key": {"type": "string"}, "reason": {"type": "string"}},
                "required": ["pool_id", "pool_name", "from_key", "to_key", "reason", "message"],
            },
            description=(
                "A key of the reply's key pool hit its own limit (rate, quota, "
                "credit, refused, cannot reach the model) before anything was "
                "shown, and the reply goes on with the pool's next key. Names "
                "only, never a key. Shown, never saved, never read by the model."
            ),
        ),
        KeyWaiting: entry_cls(
            wire_name="key_waiting",
            payload_schema={
                "type": "object",
                "properties": {**_POOL, "next_try_s": {"type": "number"}},
                "required": ["pool_id", "pool_name", "next_try_s", "message"],
            },
            description=(
                "Every key of the reply's pool is resting; the reply waits for "
                "the first one back. Sent at least once a second while it "
                "waits, so a Stop is seen within a second."
            ),
        ),
        PoolPaused: entry_cls(
            wire_name="pool_paused",
            payload_schema={
                "type": "object",
                "properties": {**_POOL, "reasons": {"type": "array"},
                               "first_back_at": {"type": ["number", "null"]}},
                "required": ["pool_id", "pool_name", "message", "reasons"],
            },
            description=(
                "Every key of the reply's pool is on its hour wait, so the reply "
                "ends: one reason per key and the time the first key is tried "
                "again (brief point 39). Names only, never a key."
            ),
        ),
    }
