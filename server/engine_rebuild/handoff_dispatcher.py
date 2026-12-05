"""
Rebuild Engine -- In-Process Handoff Dispatcher
================================================
Detects handoff directives ([!slug] tags) in assistant output and produces
an immutable decision record describing whether the relay may proceed.

This module is the single point of truth for handoff admission control in
the Rebuild engine.  It fires four independent guards in a fixed priority
order and never mutates session state on a blocked event.  On an admitted
event it records the transition on the session metadata so downstream
slices can observe the new chain state.

Pure in-process logic.  Zero I/O, zero network calls, zero SSE concerns.
The route/stream layer is responsible for actually switching agents; this
module only decides whether that switch is legal.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from server.core.state_schema import MAX_CHAIN_DEPTH, SessionSnapshot
from server.engine_rebuild.stream_events import HandoffEvent


# ---------------------------------------------------------------------------
# Public data type
# ---------------------------------------------------------------------------

# Block reason tags.  Kept as plain strings for trivial serialization.
BLOCK_SELF_HANDOFF = "self_handoff"
BLOCK_CHAIN_DEPTH = "chain_depth"
BLOCK_SUMMARIZER = "summarizer"
BLOCK_BATON_LOCKED = "baton_locked"
BLOCK_UNKNOWN_TARGET = "unknown_target"


# HandoffEvent is imported from stream_events -- it is the canonical
# stream event the agent loop yields and the SSE formatter serializes.
# Keeping a second local dataclass here would split identity across two
# classes with the same name, causing format_sse_event to mismatch.


# ---------------------------------------------------------------------------
# Tag detection
# ---------------------------------------------------------------------------

# Matches [!slug] where slug is alphanumeric plus underscore/hyphen.  The
# negative lookahead rejects the literal placeholder strings the prompt
# shows the model as format examples ([!slug], [!agent], [!name]).
_HANDOFF_TAG_PATTERN = re.compile(
    r"\[!(?!slug\]|agent\]|name\])([a-zA-Z0-9_-]+)\]"
)

# Strips reasoning blocks before tag detection.  A model that merely
# *considers* a handoff inside a private thought must not trigger one.
_REASONING_BLOCK_PATTERN = re.compile(
    r"<thought>.*?</thought>",
    flags=re.DOTALL | re.IGNORECASE,
)


def _extract_target_slug(assistant_text: str) -> Optional[str]:
    """Return the first handoff target mentioned in *assistant_text*.

    Reasoning blocks are stripped before matching so that exploratory
    thoughts never escalate into a real relay.  Returns ``None`` when no
    directive is present in the visible payload.
    """
    if not assistant_text:
        return None
    visible = _REASONING_BLOCK_PATTERN.sub("", assistant_text)
    match = _HANDOFF_TAG_PATTERN.search(visible)
    if match is None:
        return None
    return match.group(1)


def _normalize_slug(value: Optional[str]) -> str:
    """Lower-cased alphanumeric form used for slug equality checks."""
    if not value:
        return ""
    return "".join(ch.lower() for ch in value if ch.isalnum())


# ---------------------------------------------------------------------------
# Guard evaluation
# ---------------------------------------------------------------------------

def _existing_chain(session: SessionSnapshot) -> list[str]:
    """Snapshot of the chain currently recorded on *session* (never None)."""
    if not getattr(session, "metadata", None):
        return []
    raw = session.metadata.get("handoff_chain") or []
    if not isinstance(raw, list):
        return []
    return [str(item) for item in raw]


def _resolve_agent(agent_manager: Any, target_slug: str) -> Optional[dict]:
    """Best-effort lookup of the target agent dict from *agent_manager*."""
    if agent_manager is None:
        return None
    lookup = getattr(agent_manager, "get_agent_by_slug", None)
    if not callable(lookup):
        return None
    return lookup(target_slug)


def _target_requires_v2(agent_record: Optional[dict]) -> bool:
    """True when the target agent pins the v2 prompt compilation path.

    The Rebuild engine defaults every handoff target to v2 because every
    Rebuild-served agent runs through the v2 assembler.  A target that
    explicitly carries a non-v2 hint may opt out, but no current agent
    shape does so -- this flag exists as a future-proofing hook.
    """
    if not isinstance(agent_record, dict):
        return True
    hint = agent_record.get("prompt_version")
    if isinstance(hint, str) and hint and hint != "v2":
        return False
    return True


# ---------------------------------------------------------------------------
# Guard chain -- order is load-bearing
# ---------------------------------------------------------------------------

def _evaluate(
    source_slug: str,
    target_slug: str,
    session: SessionSnapshot,
    agent_manager: Any,
) -> HandoffEvent:
    """Run all guards and return the resulting :class:`HandoffEvent`."""

    source_key = _normalize_slug(source_slug)
    target_key = _normalize_slug(target_slug)
    chain_before = _existing_chain(session)
    target_record = _resolve_agent(agent_manager, target_slug)
    resolved_agent_id = ""
    if isinstance(target_record, dict):
        resolved_agent_id = str(target_record.get("id") or "")

    diagnostic_chain = chain_before + [target_slug]

    def blocked(reason: str) -> HandoffEvent:
        return HandoffEvent(
            source_slug=source_slug,
            target_slug=target_slug,
            target_agent_id=resolved_agent_id,
            chain=diagnostic_chain,
            reason=None,
            blocked=True,
            block_reason=reason,
        )

    # Guard 1 -- self-handoff.
    if source_key and target_key and source_key == target_key:
        return blocked(BLOCK_SELF_HANDOFF)

    # Guard 2 -- chain depth cap.  The ledger records *completed* relays,
    # so admitting another requires strict headroom below MAX_CHAIN_DEPTH.
    if len(chain_before) >= MAX_CHAIN_DEPTH:
        return blocked(BLOCK_CHAIN_DEPTH)

    # Guard 3 -- summarizer targets are never chat-reachable.
    if isinstance(target_record, dict) and target_record.get("is_summarizer"):
        return blocked(BLOCK_SUMMARIZER)

    # Guard 4 -- an in-flight baton means another turn is already mid-relay.
    metadata = getattr(session, "metadata", None) or {}
    if metadata.get("handoff_in_flight"):
        return blocked(BLOCK_BATON_LOCKED)

    # Guard 5 -- target must resolve to a real agent in the roster.
    # Without this, an unknown slug is silently admitted with an empty
    # agent_id, pushing the failure downstream where it surfaces as a
    # routing error rather than a clean admission denial.
    if not resolved_agent_id:
        return blocked(BLOCK_UNKNOWN_TARGET)

    # Admitted.  The chain in the event is the post-admission view.
    admitted_chain = chain_before + [target_slug]
    return HandoffEvent(
        source_slug=source_slug,
        target_slug=target_slug,
        target_agent_id=resolved_agent_id,
        chain=admitted_chain,
        reason=None,
        blocked=False,
        block_reason=None,
    )


# ---------------------------------------------------------------------------
# Session mutation (admitted events only)
# ---------------------------------------------------------------------------

def _apply_admission(
    session: SessionSnapshot,
    event: HandoffEvent,
    target_record: Optional[dict],
) -> None:
    """Commit *event* to *session.metadata*.  Caller guarantees not blocked."""
    if not hasattr(session, "metadata") or session.metadata is None:
        session.metadata = {}

    session.metadata["last_handoff_source"] = event.source_slug
    session.metadata["handoff_chain"] = list(event.chain)

    if _target_requires_v2(target_record):
        session.metadata["prompt_version"] = "v2"


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def process(
    assistant_text: str,
    session: SessionSnapshot,
    source_slug: str,
    agent_manager: Any = None,
) -> Optional[HandoffEvent]:
    """Inspect *assistant_text* for a handoff directive and admit-or-deny it.

    Args:
        assistant_text: Raw visible-text payload from the assistant turn.
        session:        Session snapshot whose ``metadata`` is mutated only
                        when a handoff is admitted.
        source_slug:    Slug of the agent that produced *assistant_text*.
        agent_manager:  Optional agent registry.  When omitted the shared
                        singleton is resolved lazily so existing callers do
                        not need to thread it through.

    Returns:
        ``None`` when no ``[!slug]`` tag is present in the visible text.
        Otherwise a :class:`HandoffEvent` describing the decision.  Blocked
        events never mutate *session*; admitted events update
        ``last_handoff_source``, ``handoff_chain``, and ``prompt_version``.
    """

    import logging as _logging
    _dlog = _logging.getLogger(__name__)
    # PII scrub (Cluster 8 V2): all HANDOFF_TRACE diagnostics demoted
    # WARNING->DEBUG.  text_head, target_slug, source_slug, block_reason,
    # event repr, and exception repr can each carry user-text or
    # configuration-derived identifiers; ops channels must not aggregate
    # these.  DEBUG remains available for handoff-flow tracing in dev.
    _dlog.debug(
        "[HANDOFF_TRACE dispatcher] process() entry: source_slug=%r "
        "agent_manager_is_none=%s text_head=%r",
        source_slug,
        agent_manager is None,
        (assistant_text or "")[:300],
    )

    target_slug = _extract_target_slug(assistant_text)
    if target_slug is None:
        _dlog.debug("[HANDOFF_TRACE dispatcher] process() exit: None -- no [!slug] tag found")
        return None
    _dlog.debug("[HANDOFF_TRACE dispatcher] extracted target_slug=%r", target_slug)

    resolver = agent_manager
    if resolver is None:
        try:
            from server.agent_manager import get_agent_manager
            resolver = get_agent_manager()
            _dlog.debug("[HANDOFF_TRACE dispatcher] lazy-resolved agent_manager=%r", resolver is not None)
        except Exception as _exc:
            _dlog.debug("[HANDOFF_TRACE dispatcher] lazy agent_manager import failed: %r", _exc)
            resolver = None

    event = _evaluate(source_slug, target_slug, session, resolver)
    _dlog.debug(
        "[HANDOFF_TRACE dispatcher] _evaluate -> blocked=%s block_reason=%r "
        "target_agent_id=%r chain=%r",
        event.blocked, event.block_reason, event.target_agent_id, event.chain,
    )

    if not event.blocked:
        target_record = _resolve_agent(resolver, target_slug)
        _apply_admission(session, event, target_record)
        _dlog.debug("[HANDOFF_TRACE dispatcher] admission committed to session.metadata")

    _dlog.debug("[HANDOFF_TRACE dispatcher] process() exit: %r", event)
    return event


__all__ = [
    "HandoffEvent",
    "process",
    "BLOCK_SELF_HANDOFF",
    "BLOCK_CHAIN_DEPTH",
    "BLOCK_SUMMARIZER",
    "BLOCK_BATON_LOCKED",
    "BLOCK_UNKNOWN_TARGET",
]
