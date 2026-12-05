"""Steer delivery -- the person's words, sent mid-answer, read at the next step.

phonesend-3. ``run_agent_loop`` calls ``deliver_pending`` at the top of every
step, before the prompt is compiled. Messages the person sent while the
answer was arriving (held by ``server/chatsync_steer.py`` for the chat this
session is bound to) join the history as the person's words, and the model's
next request carries them. The live stream is never interrupted or restarted.

History stays strictly alternating on every provider (the Team Protocol
merge rule): when the last message is already the person's -- the tool
results of the step just run, or the question that opened the turn -- the
text joins that message; tool results stay first, which is the order every
bridge needs (Anthropic: tool_result blocks lead the user content; OpenAI
shape: the tool rows follow the tool call, then the user row; Gemini: the
function responses, then the text part). After an assistant message it is a
new user message.

``SteerDelivered`` is internal, never a wire frame: the runner takes the new
history from it (``absorb``) so the next tool batch builds on it, and passes
it on, so the stream route (``run_sse_loop``) closes the saved answer there
and continues it in a new entry after the person's words -- the saved chat
then matches what the model saw. The pages learn of the delivery from the
chatsync ``steer_delivered`` event.

toolsfirst S1: ``deliver_notes`` runs at the same boundary, right after the
steer messages, for what the IDE tells the model (``model_notes``). It merges
by the same rule and yields ``NotesDelivered`` -- never a ``SteerDelivered``,
because a note is not the person's words.
"""
from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass
from typing import Any

_log = logging.getLogger(__name__)

STEER_SEPARATOR = "\n\n"


@dataclass(frozen=True)
class SteerDelivered:
    """The history after this step's steer messages joined it."""
    messages: tuple[dict, ...]
    count: int


def merge_steer(messages: tuple[dict, ...], texts: list[str]) -> tuple[dict, ...]:
    """*messages* with *texts* (oldest first) joined as the person's words.

    Returns *messages* itself when there is nothing to add; never mutates it.
    """
    words = STEER_SEPARATOR.join(t for t in texts if isinstance(t, str) and t.strip())
    if not words:
        return messages
    history = list(messages)
    last = history[-1] if history else None
    if last is None or last.get("role") != "user":
        history.append({"role": "user", "content": words})
        return tuple(history)
    content = last.get("content")
    if isinstance(content, list):
        merged: Any = list(content) + [{"type": "text", "text": words}]
    elif isinstance(content, str) and content:
        merged = content + STEER_SEPARATOR + words
    else:
        merged = words
    history[-1] = {**last, "content": merged}
    return tuple(history)


def _take(session_id) -> list[str]:
    """The texts pending for *session_id*, each behind its saved entry's clock
    note (toolsfirst S1: the next request replays the same bytes). Never
    raises: a steer surface that is unavailable costs the person a follow-up
    turn, never this turn."""
    if not session_id:
        return []
    try:
        from server.chatsync_steer import take_noted_for_session
        return take_noted_for_session(session_id)
    except Exception:  # noqa: BLE001
        _log.warning("steer messages unavailable for this step", exc_info=True)
        return []


def deliver_pending(config: Any) -> tuple[Any, SteerDelivered | None]:
    """*config* with this step's steer messages in its history, and the event
    that carries the new history to the runner (None when nothing waited)."""
    texts = _take(getattr(config, "session_id", None))
    if not texts:
        return config, None
    messages = merge_steer(tuple(config.messages), texts)
    return (dataclasses.replace(config, messages=messages),
            SteerDelivered(messages=messages, count=len(texts)))


@dataclass(frozen=True)
class NotesDelivered:
    """The history after this step's model notes joined it (toolsfirst S1,
    ``model_notes``). Deliberately NOT a ``SteerDelivered``: what the person
    asked is read from steer events (``auto_walls.extract_steer_text``), and
    a note is never the person's words. Like a steer, it is a seal for the
    saved answer and never a wire frame (``stream_parts.StreamParts.take``)."""
    messages: tuple[dict, ...]
    count: int


def deliver_notes(config: Any) -> tuple[Any, NotesDelivered | None]:
    """*config* with this step's model notes in its history, joined by the
    same alternation rules as the person's words, and the event that carries
    the new history to the runner (None when no note waited)."""
    from server.engine_rebuild import model_notes
    taken = model_notes.take_for_session(getattr(config, "session_id", None))
    if taken is None:
        return config, None
    words, count = taken
    messages = merge_steer(tuple(config.messages), [words])
    return (dataclasses.replace(config, messages=messages),
            NotesDelivered(messages=messages, count=count))


def absorb(config: Any, event: Any) -> Any:
    """The runner's *config* after *event*: a ``SteerDelivered`` or a
    ``NotesDelivered`` carries the history the next tool batch builds on;
    any other event changes nothing."""
    if isinstance(event, (SteerDelivered, NotesDelivered)):
        return dataclasses.replace(config, messages=event.messages)
    return config
