"""
Engine Rebuild Route -- the reply's saved parts
===============================================
keypool-c1a (plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c1a-
the-stream-split-and-the-dropped-attempt.md, item 1). Moved out of
``engine_rebuild_stream.run_sse_loop`` (sec-9): the pump hands every event to
``StreamParts.take``, which turns it into the chat JSON content parts the reply
is saved as, and keeps a draft of them on disk while the reply streams
(HOTFIX-tau: a kill -9 mid-stream is recoverable from the draft).

A dropped attempt (item 2, plan fold 4): when the retry wrapper sends a model
call again from the start, the turn handler sends ``AttemptDropped`` and the
parts cut back to where that model call began -- the start point, recorded at
the turn's start, at the end of each model call (``TurnComplete``), after each
tool result, at a steer seal and after each drop. Tools
run only after a model call finishes, so a dropped attempt never holds a tool
that ran; its own tool request goes with it. The draft is rewritten, or
removed when nothing is left (fold 3), so a reload never shows dropped text.

Another key carrying the reply on (keypool-c1b, ``StreamContinued``): the
shown parts stay -- the seam is already trimmed upstream (key_pool_stream), so
nothing is trimmed here -- the reasoning cut part-way after the last text is
dropped, the kept text is reopened so the next key's words extend the same
text part (a reload reads as one reply), the draft is rewritten when anything
was dropped, and the start point moves to the continue (plan check fold 5): a
later drop cuts back to it, and a refusal by the next key refuses only its
own part (fold 12).

Every key resting (keypool-c1c, plan items 1-2): ``PoolPaused`` ends the reply
FINISHED, with the keys-paused card saved as the reply's last part; a Stop
while the reply waits for a key does the same, the card marked stopped by you.
The card is added and drafted before the save, so a reply with no text yet is
still saved. The saved entry's ``stop_reason`` is ``"pool_paused"``
(``reply_stop_reason``); a Stop at any other moment is today's interrupt.
The interrupt helpers and the final save moved here from the route (sec-9).

Continue (keypool-c1d): ``claim_continue`` claims the paused entry (one locked
step, the card moved into ``paused_card``) and hands its saved text to the
pool. ``StreamParts(resume=...)`` starts from the saved parts -- the start
point and the draft count them, the last text part is reopened so the
continuation extends it, and a dropped attempt never removes the entry. A
Continue that wrote nothing new, or showed nothing, puts the reply back as it
was, card and all (``end_continue``); once it wrote new text it ends like any
reply. The final save always writes the stop reason, so the claim ends there.
keypool-c1f-fix: a Continue starts from the saved parts less any call that
never ran (``drop_unanswered_calls``), so a reply saved in that state heals; a
Continue that ends on an error drops the calls it made that never ran; one
that hits the tool limit ends finished, as a new reply does.

Each part is a dict in the chat JSON content-part schema:
  {"type": "thought", "text": ...}       reasoning
  {"type": "text", "text": ...}          visible output
  {"type": "progress", "text": ...}      a note between tool calls (display only)
  {"type": "tool_use", "id", "name", "input"}
  {"type": "tool_result", "tool_use_id", "content", "is_error"}
  {"type": "web_search", "query"} / {"type": "citations", "citations": {...}}
  the refusal card part (``stream_refusal.refusal_part``)
  the keys-paused card part (``pool_card_part``)
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

from server.engine_rebuild.agent_runner import COMMIT_FAILURE_CODES, _compose_interrupted
from server.engine_rebuild.catalog import get_marketing_name
from server.engine_rebuild.sse_format import format_sse_event
from server.engine_rebuild.stream_events_notices import ReplyModel
from server.engine_rebuild.key_pool_continue import drop_unanswered_calls, kept_text_of
from server.engine_rebuild.tool_turn_history import STEP_KEY, step_record, thinking_on
from server.engine_rebuild.key_pool_stream import KeyPoolHandle
from server.engine_rebuild.steer_delivery import NotesDelivered, SteerDelivered
from server.engine_rebuild.stream_events import (
    AttemptDropped,
    Citations,
    KeyWaiting,
    ModelRefusal,
    PoolPaused,
    ProgressDelta,
    StreamContinued,
    TextDelta,
    ThinkingDelta,
    ToolResultBlock,
    ToolUseBlock,
    TurnComplete,
    TurnError,
    UserQuestionEvent,
    WebSearchEnd,
)
from server.routes.chat_history_writer import (
    INTERRUPTED_MARKER,
    PAUSED_CARD,
    POOL_CARD,
    POOL_PAUSED,
    _claim_paused_reply,
    _drop_unfinished_entry,
    _release_paused_claim,
    _seal_answer_part,
    _upsert_assistant_entry,
    continue_refusal,
)
from server.routes.stream_refusal import (
    mark_refused_exchange,
    refusal_part,
    trim_refused_output,
)

_log = logging.getLogger(__name__)


class StreamParts:
    """One reply's parts, in stream order, and its draft on disk.

    ``entry_id`` is the chat entry the parts are saved under; it changes only
    where the answer read a steer message (phonesend-3). ``chat_path`` None
    means no draft is written. ``resume`` is a Continue's claimed entry
    (``claim_continue``): the parts start from its saved ones.
    """

    def __init__(self, *, chat_path: "Path | None", entry_id: str, sender: str,
                 target: str, config: Any, resume: "dict | None" = None) -> None:
        self.chat_path = chat_path
        self.entry_id = entry_id
        self.sender = sender
        self.target = target
        self.config = config
        self.model_tag = reply_model_tag(config)  # modelname: saved on the entry's first write
        self.parts: list[dict] = []
        self._thinking: list[str] = []
        self._text: list[str] = []
        self._last_kind = ""  # "thinking", "text", "progress" or ""
        self._drafted = False  # a draft of entry_id was written by this reply
        self._changed = False  # something was added since the start point
        self._continued = False  # the start point is a StreamContinued
        self._error = ""  # the code of the error the reply ended on (keypool-c1f item 4)
        # keypool-c1d: the paused entry a Continue writes on -- its saved
        # parts (the card taken off, calls that never ran too) and the card.
        self.reused = resume is not None
        self._seed = drop_unanswered_calls((resume or {}).get("content") or [])
        self._card = (resume or {}).get(PAUSED_CARD)
        if self.reused:
            self.parts = [dict(p) for p in self._seed]
            self._drafted = True     # the entry is on disk already
            if self.parts and self.parts[-1].get("type") == "text":
                self._text = [self.parts.pop()["text"]]   # the continuation extends it
                self._last_kind = "text"
        self._mark_attempt_start()

    # -- the dropped attempt (keypool-c1a) ------------------------------------

    def _mark_attempt_start(self) -> None:
        """Record where the next model call's parts begin. A block still being
        streamed (a reply the loop continued with another call) is carried:
        the next call may extend it, and a drop gives it back unextended."""
        note = None
        if self._last_kind == "progress" and self.parts and self.parts[-1].get("type") == "progress":
            note = self.parts[-1]["text"]
        self._start = (len(self.parts), self._last_kind, list(self._text),
                       list(self._thinking), note)
        self._changed = False
        self._continued = False

    def _back_to_start(self) -> bool:
        """Restore the start point; True when anything was added since it."""
        count, kind, text, thinking, note = self._start
        count = min(count, len(self.parts))
        changed = self._changed
        del self.parts[count:]
        if note is not None and count and self.parts[count - 1].get("type") == "progress":
            self.parts[count - 1] = dict(self.parts[count - 1], text=note)
        self._last_kind, self._text, self._thinking = kind, list(text), list(thinking)
        return changed

    def drop_attempt(self) -> None:
        """Cut the parts back to the start point and rewrite the draft."""
        continued = self._continued
        changed = self._back_to_start()
        self._mark_attempt_start()
        self._continued = continued   # still the continue's start point
        if changed:
            self._rewrite_draft()

    def carry_on(self) -> None:
        """Another key carries the reply on (``StreamContinued``): keep the
        shown parts, drop the reasoning cut part-way after the last text,
        reopen the kept text, and start the next attempt here."""
        dropped = False
        if self._last_kind == "thinking" and self._thinking:
            self._thinking = []
            self._last_kind = ""
            dropped = True
        if not self._text:
            # The engine drops ALL reasoning after the last text
            # (turn_handler._ReplyParts.carry_on), so walk back past the
            # display-only progress notes too; the notes were shown and stay.
            # Never past the start point (fix round 1, CQ 2).
            i = len(self.parts)
            while i > self._start[0] and self.parts[i - 1].get("type") in ("thought", "progress"):
                i -= 1
            tail = [p for p in self.parts[i:] if p.get("type") != "thought"]
            dropped = dropped or len(tail) < len(self.parts) - i
            self.parts[i:] = tail
        if not self._text and self.parts and self.parts[-1].get("type") == "text" and (
                self._last_kind in ("", "text")):
            self._text = [self.parts.pop()["text"]]
        if self._text:
            self._last_kind = "text"
        self._mark_attempt_start()
        self._continued = True
        if dropped:
            self._rewrite_draft()

    def _rewrite_draft(self) -> None:
        if self.parts or self._text or self._thinking:
            self.save_draft()
        elif self._drafted and self.chat_path is not None and not self.reused:
            # Only an entry this request created is ever removed (keypool-c1d).
            try:
                _drop_unfinished_entry(self.chat_path, self.entry_id)
                self._drafted = False
            except Exception:  # kept marked: the next drop or finish() tries again
                _log.debug("Dropping the emptied draft skipped (non-fatal)", exc_info=True)

    # -- the draft ----------------------------------------------------------

    def save_draft(self) -> None:
        """Write the current parts to disk as the unfinished entry.

        HOTFIX 2026-05-22 (tau): text or reasoning still being streamed is
        written as a tentative last part, so a pure-text stream (which never
        changes kind, so never flushes) is still on disk mid-stream. The next
        write -- or the final save -- replaces it; the write is an upsert by
        entry id, so it is idempotent.
        """
        if self.chat_path is None:
            return
        tentative = list(self.parts)
        if self._text:
            tentative.append({"type": "text", "text": "".join(self._text)})
        elif self._thinking:
            tentative.append({"type": "thought", "text": "".join(self._thinking)})
        if not tentative:
            return
        try:
            _upsert_assistant_entry(
                chat_path=self.chat_path,
                entry_id=self.entry_id,
                sender=self.sender,
                target=self.target,
                content=tentative,
                completed=False,
                model_tag=self.model_tag,
            )
            self._drafted = True
        except Exception:
            _log.debug("Incremental upsert skipped (non-fatal)", exc_info=True)

    def _flush(self, kind: str) -> None:
        """Finish the block being streamed when the event kind changes."""
        if kind == self._last_kind:
            return
        if self._last_kind == "thinking" and self._thinking:
            self.parts.append({"type": "thought", "text": "".join(self._thinking)})
            self._thinking.clear()
            self.save_draft()
        elif self._last_kind == "text" and self._text:
            self.parts.append({"type": "text", "text": "".join(self._text)})
            self._text.clear()
            self.save_draft()
        self._last_kind = kind

    def finish(self) -> None:
        """Finish the last block (the stream ended). An emptied draft whose
        removal failed earlier is removed now, so none is left behind."""
        self._flush("")
        if not self.parts:
            self._rewrite_draft()

    # -- the events ---------------------------------------------------------

    def take(self, event: Any) -> bool:
        """Fold ``event`` into the parts. False: the event is not sent to the
        page (a steer seal); True for every other event."""
        self._changed = self._changed or isinstance(event, _ADDS)
        if isinstance(event, TurnError) and not self._error:
            self._error = event.code or "error"
        if isinstance(event, ThinkingDelta):
            self._flush("thinking")
            self._thinking.append(event.thinking)
            self.save_draft()  # HOTFIX-tau: per-chunk persistence
        elif isinstance(event, ProgressDelta):
            # opus55bridge-b: a note the model wrote between tool calls. Saved
            # as its own DISPLAY-ONLY part so the re-render keeps it in place;
            # the model-history builder reads `text` parts only, so it is never
            # replayed as the model's words. Chunks of one note extend one part.
            if (self._last_kind == "progress" and self.parts
                    and self.parts[-1].get("type") == "progress"):
                self.parts[-1]["text"] += event.text
            else:
                self._flush("progress")
                self.parts.append({"type": "progress", "text": event.text})
            self.save_draft()
        elif isinstance(event, TextDelta):
            self._flush("text")
            self._text.append(event.text)
            self.save_draft()  # HOTFIX-tau: per-chunk persistence
        elif isinstance(event, ToolUseBlock):
            self._flush("")
            part = {"type": "tool_use", "id": event.tool_use_id, "name": event.name,
                    "input": event.input}
            if event.provider_metadata is not None:   # Gemini's thought signature (c1f fold 1)
                part["provider_metadata"] = event.provider_metadata
            self.parts.append(part)
            self.save_draft()
        elif isinstance(event, ToolResultBlock):
            self._flush("")
            self.parts.append({"type": "tool_result", "tool_use_id": event.tool_use_id,
                               "content": event.content, "is_error": event.is_error})
            self.save_draft()
            self._mark_attempt_start()
        elif isinstance(event, TurnComplete):
            self._record_step(event.result)
            self._mark_attempt_start()  # the model call finished: its parts stand
        elif isinstance(event, AttemptDropped):
            self.drop_attempt()
        elif isinstance(event, StreamContinued):
            self.carry_on()
        elif isinstance(event, UserQuestionEvent):
            self._flush("")
        elif isinstance(event, (SteerDelivered, NotesDelivered)):
            # phonesend-3: the person's words (toolsfirst S1: or the model's
            # notes) were read here and saved after this entry; the answer
            # goes on in a new entry after them (_seal_answer_part). Not wire.
            self._flush("")
            sealed = self.entry_id
            self.entry_id = _seal_answer_part(self.chat_path, self.entry_id, self.parts,
                                              self.sender, self.target)
            self._drafted = self._drafted and self.entry_id == sealed
            if self.entry_id != sealed:
                self.reused = False   # the Continue's entry is closed finished (c1d fold 5)
            self.parts = []
            self._mark_attempt_start()
            return False
        elif isinstance(event, WebSearchEnd):
            # 1b-render-persistence: the durable mirror of the live search
            # card, saved on End (it carries the finished query).
            self._flush("")
            self.parts.append({"type": "web_search", "query": event.query})
            self.save_draft()
        elif isinstance(event, Citations):
            # 1b-render-persistence: the deduped Sources footer, saved verbatim
            # (already deduped by url and 1-based indexed upstream).
            self._flush("")
            self.parts.append({"type": "citations", "citations": {"sources": list(event.sources)}})
            self.save_draft()
        elif isinstance(event, ModelRefusal):
            # opus55bridge-d: the refused step's partial output is discarded
            # (vendor), the card is saved in its place, and the refused
            # exchange is flagged out of future model context.
            if self._continued:
                # keypool-c1b: the key carrying the reply on refused; only
                # its own part goes, what earlier keys kept stays (fold 12).
                self._back_to_start()
                self._flush("")
            else:
                self._text.clear()
                self._thinking.clear()
                self._last_kind = ""
                # The attempt start is not marked again here: a refusal ends the
                # model call, and drop_attempt clamps a start past the trimmed end.
                self.parts[:] = trim_refused_output(self.parts)
            part, refused_ask_id = refusal_part(event, self.chat_path, agent_id=self.target,
                                                config=self.config)
            self.parts.append(part)
            self.save_draft()
            mark_refused_exchange(self.chat_path, self.entry_id, refused_ask_id)
        elif isinstance(event, PoolPaused):
            # keypool-c1c item 1: every key is on its hour wait -- the reply
            # ends finished, the card saved as its last part (drafted now, so
            # a reply with no text yet still has an entry to finish).
            self._add_card(pool_card_part(event))
        return True

    def _record_step(self, result: Any) -> None:
        """keypool-c1f fold 1: a model call that ended in tool calls keeps its
        step record (``step_record``: the provider and its captured blocks) on
        its first ``tool_use`` part, so a Continue can send the step again."""
        if result is None or not getattr(result, "tool_calls", ()):
            return
        calls = [p for p in self.parts[self._start[0]:] if p.get("type") == "tool_use"]
        if calls:
            cfg = self.config
            model_config = getattr(cfg, "model_config", None)
            thinking = thinking_on(getattr(cfg, "thinking_spec", None),
                                   getattr(cfg, "effort_level", None), model_config)
            calls[0][STEP_KEY] = step_record(getattr(model_config, "provider", None),
                                             getattr(result, "content_blocks", ()), thinking)
            self.save_draft()

    # -- every key resting (keypool-c1c) --------------------------------------

    @property
    def paused(self) -> bool:
        """The reply ended on the keys-paused card."""
        return reply_stop_reason(self.parts) is not None

    def stop_in_wait(self, pool: Any) -> bool:
        """The person pressed Stop: when the reply was waiting for a key of
        ``pool`` (a ``KeyPoolHandle``), add the card marked stopped by you and
        return True. Any other Stop (no pool, a key sending, the reply already
        paused) is today's interrupt: nothing is added."""
        if not isinstance(pool, KeyPoolHandle) or self.paused:
            return False
        try:
            waiting, paused = pool.waiting, pool.stopped_in_wait()
        except Exception:  # noqa: BLE001 -- an unreadable pool: today's interrupt, nothing lost
            _log.warning("key pool: could not read the pool at a Stop", exc_info=True)
            return False
        if waiting is None or paused is None:
            return False
        self._add_card(pool_card_part(paused, waiting=waiting))
        return True

    def end_continue(self, shown: bool) -> None:
        """keypool-c1d plan check folds 3-4: a Continue that wrote nothing new
        (no new text, tool call or card -- reasoning alone is not), or showed
        the page nothing, puts the reply back exactly as it was: the saved
        parts, the card last, paused (Continue can be tried again). One that
        paused again keeps its new card; one that wrote new text is left to
        end like any reply -- unless it ended on an error (keypool-c1f item
        4): then what it added is kept and the card goes back after it, so a
        failed Continue never takes the next Continue away. keypool-c1f-fix:
        the calls that error left unanswered go first (they never ran, so the
        provider would refuse them); a Continue stopped by the tool limit
        (``_TOOL_LIMIT``) ends finished, as a new reply does. Call after
        ``finish``."""
        if not self.reused or self.paused or not isinstance(self._card, dict):
            return
        if shown and self._error == _TOOL_LIMIT:
            return
        if self._error:
            self.parts = drop_unanswered_calls(self.parts)
        if shown and _visible(self.parts) != _visible(self._seed):
            if self._error:
                self.parts.append(dict(self._card))
            return
        self.parts = [dict(p) for p in self._seed] + [dict(self._card)]
        self._text, self._thinking, self._last_kind = [], [], ""

    def _add_card(self, part: dict) -> None:
        self._flush("")
        self.parts.append(part)
        self._changed = True
        self.save_draft()


# ---------------------------------------------------------------------------
# The keys-paused card and the reply's end (keypool-c1c)
# ---------------------------------------------------------------------------

# POOL_CARD (the saved part type of the keys-paused card) and POOL_PAUSED
# (the saved entry's stop reason) are chat_history_writer's, re-exported.

#: The tool loop's error code at its ceiling (agent_runner). Its enforcer is
#: the done-test that runs the REAL agent_runner to the limit.
_TOOL_LIMIT = "max_tool_iterations"


def _visible(parts: list) -> list:
    """The parts a person reads: everything but reasoning."""
    return [p for p in parts if isinstance(p, dict) and p.get("type") != "thought"]


def pool_card_part(paused: PoolPaused, *, waiting: Optional[KeyWaiting] = None) -> dict:
    """The keys-paused card as a saved part: names, kinds and times, never a
    key. ``waiting`` (a Stop during the wait) adds what the waiting notice
    carried and marks the card stopped by you. The words are in ``message``
    (never ``text``), so no history builder reads the card to the model."""
    part = {
        "type": POOL_CARD,
        "pool_id": paused.pool_id,
        "pool_name": paused.pool_name,
        "message": paused.message,
        "reasons": [dict(r) for r in paused.reasons],
        "first_back_at": paused.first_back_at,
        "stopped_by_you": waiting is not None,
    }
    if waiting is not None:
        part["next_try_s"] = waiting.next_try_s
        part["waiting_message"] = waiting.message
    return part


def reply_stop_reason(parts: list) -> Optional[str]:
    """``"pool_paused"`` when the reply ended on the keys-paused card (its
    last part), else None: the entry's stop reason is left as it is."""
    last = parts[-1] if parts else None
    return POOL_PAUSED if isinstance(last, dict) and last.get("type") == POOL_CARD else None


def reply_model_tag(config: Any) -> dict:
    """modelname: the model answering this reply, as its entry saves it --
    ``model`` (the id the send runs, after the per-chat pick) and
    ``model_name`` (the capability layer's friendly name, else the id; never
    a guess). ``{}`` when the config names no model: nothing is saved."""
    model_id = getattr(getattr(config, "model_config", None), "model_id", "")
    if not isinstance(model_id, str) or not model_id.strip():
        return {}
    try:
        name = get_marketing_name(model_id)
    except Exception:  # noqa: BLE001 -- an unreadable manifest names the model by its id
        _log.warning("model name: could not resolve %r", model_id, exc_info=True)
        name = ""
    return {"model": model_id, "model_name": (name or "").strip() or model_id}


def reply_model_frame(config: Any) -> str:
    """modelname-b: the stream's first frame naming the answering model
    (``reply_model``, the same two fields the entry saves), or ``""`` when
    the config names no model -- the page then keeps its own label."""
    tag = reply_model_tag(config)
    return format_sse_event(ReplyModel(**tag)) if tag else ""


def save_reply(chat_path: "Path | None", entry_id: str, sender: str, target: str,
               parts: list, interrupted: bool) -> "dict | None":
    """Seal the reply's entry (the route's final save). A reply that ended on
    the keys-paused card is finished, never interrupted, and records
    ``stop_reason: "pool_paused"``; every other reply records none (``""``:
    a continued reply's old reason and saved card go, keypool-c1d fold 2).
    ``allow_create=False``: an entry a concurrent revert removed is never
    re-appended (an orphaned answer). The entry, or None when nothing was
    saved."""
    if not parts or chat_path is None:
        return None
    stop_reason = reply_stop_reason(parts) or ""
    interrupted = bool(interrupted) and not stop_reason
    try:
        return _upsert_assistant_entry(
            chat_path=chat_path, entry_id=entry_id, sender=sender, target=target,
            content=parts, completed=not interrupted, interrupted=interrupted,
            allow_create=False, stop_reason=stop_reason,
        )
    except Exception as exc:  # noqa: BLE001 -- the stream already reached the page
        _log.error("Post-stream persistence failed: %s", exc)
        return None


def claim_continue(chat_path: "Path | None", entry_id: Any, agent_id: str,
                   pool: Any) -> "tuple[dict | None, dict | None]":
    """keypool-c1d: claim the paused reply ``entry_id`` for a Continue (one
    locked step on the chat file, ``_claim_paused_reply``) and hand its saved
    text to ``pool`` (a ``KeyPoolHandle``). ``(claim, None)`` -- the claimed
    entry and the person's question it answers -- or ``(None, refusal)``."""
    if chat_path is None:
        return None, continue_refusal("not_found")
    claim, reason = _claim_paused_reply(chat_path, entry_id, agent_id)
    if reason:
        return None, continue_refusal(reason)
    if isinstance(pool, KeyPoolHandle):
        pool.resume(kept_text_of(claim["entry"]["content"]))
    return claim, None


def release_continue(chat_path: "Path | None", entry_id: str) -> bool:
    """A Continue ended before its final save landed: its entry goes back to
    paused (``_release_paused_claim``). Idempotent; a saved entry is left."""
    try:
        return _release_paused_claim(chat_path, entry_id)
    except Exception:  # noqa: BLE001 -- the boot scan restores it next time
        _log.warning("Could not put the continued reply back to paused", exc_info=True)
        return False


# ===================================================================
# Interrupt-path-fix helpers (Epic A)
# ===================================================================
# The interrupt OUTCOME -- captured as the persisted `interrupted` flag -- is the
# single source of truth. These two helpers shape the finalized `parts` so the
# rendering (the [interrupted] indicator) and the next-turn history (a paired
# tool_result) match the flag. Text presence is NOT the signal; the flag is.


def _apply_interrupt_marker(parts: list[dict]) -> list[dict]:
    """Append the [interrupted] indicator to the assistant parts.

    The marker is RENDERING; the persisted ``interrupted`` flag is the source of
    truth. When a text part exists, the marker is appended to the LAST one.
    When NONE exists (a no-text / mid-tool interrupt), a synthetic minimal
    ``[interrupted]`` text part is appended so (a) the UI has something to render
    and (b) the LLM's next-turn history shows the interruption.

    This intentionally SUPERSEDES the prior text-conditional "Critical
    Pre-Condition (3)" skip (no marker on a no-text turn): under the
    interrupt-path-fix a no-text interrupted turn MUST still surface an
    indicator, because the flag -- not the text -- decides whether the turn
    was interrupted.

    Idempotent: a marker already present anywhere is not doubled.
    """
    for p in parts:
        if (
            isinstance(p, dict)
            and p.get("type") == "text"
            and "[interrupted]" in p.get("text", "")
        ):
            return parts  # already marked

    last_text_idx = None
    for i in range(len(parts) - 1, -1, -1):
        if isinstance(parts[i], dict) and parts[i].get("type") == "text":
            last_text_idx = i
            break

    if last_text_idx is not None:
        parts[last_text_idx] = dict(parts[last_text_idx])
        parts[last_text_idx]["text"] += INTERRUPTED_MARKER
    else:
        # No text part: synthesize a minimal indicator (no leading newlines so a
        # lone part reads clean).
        parts.append({"type": "text", "text": INTERRUPTED_MARKER.lstrip("\n")})
    return parts


def error_answer(error: Any) -> str:
    """What a call the turn's error (a ``TurnError``, or a raise) left
    unanswered is saved with (stopall-d-fix item 1): what happened to it, then
    the error's own words -- never the Stop's "interrupted before it ran",
    untrue for a call that ran. A raise's words are internal: not kept."""
    code = getattr(error, "code", "")
    if code in COMMIT_FAILURE_CODES:
        head = "Not applied: this step's file changes could not be written, and the turn ended."
    elif code == "max_tool_iterations":
        head = "Not run: the turn reached its tool-step limit before this call ran."
    else:
        head = "No result: the turn ended on an error before this call was answered."
    return f"{head} {error.message}" if isinstance(error, TurnError) else head


def _pair_dangling_tool_use(parts: list[dict], answer: Optional[str] = None) -> list[dict]:
    """Synthesize a "not run -- interrupted" tool_result (or *answer*, the
    turn's ``error_answer``) for any tool_use part
    that lacks a matching tool_result (Task 3 backstop for the ungraceful
    GeneratorExit drop, where agent_runner's graceful ("cancel","stop") branch
    never ran).

    A dangling tool_use is a malformed turn: every provider (Anthropic, Gemini,
    OpenAI) rejects an unanswered tool_use in next-turn history. FAIL-SAFE: this
    pairs the persisted content regardless of whether a given history builder
    currently forwards tool parts, so the on-disk turn is well-formed for every
    present and future consumer. Reuses agent_runner._compose_interrupted so the
    wording matches the graceful-cancel branch.

    A tool_use answered by a tool_result ANYWHERE in the list is left untouched
    (normal completed tool calls are unaffected). The synthesized result is
    inserted immediately after its tool_use to keep history ordering valid.
    """
    answered: set = set()
    for p in parts:
        if isinstance(p, dict) and p.get("type") == "tool_result":
            tid = p.get("tool_use_id")
            if tid is not None:
                answered.add(tid)

    rebuilt: list[dict] = []
    for p in parts:
        rebuilt.append(p)
        if (
            isinstance(p, dict)
            and p.get("type") == "tool_use"
            and p.get("id") not in answered
        ):
            rebuilt.append({
                "type": "tool_result",
                "tool_use_id": p.get("id"),
                "content": answer or _compose_interrupted(),
                "is_error": True,
            })
            answered.add(p.get("id"))  # guard against a duplicate tool_use id
    return rebuilt



#: The events that add to the parts (a drop with none since the start point
#: leaves the draft alone).
_ADDS = (ThinkingDelta, ProgressDelta, TextDelta, ToolUseBlock, ToolResultBlock,
         WebSearchEnd, Citations, ModelRefusal, PoolPaused)


__all__ = ["POOL_CARD", "POOL_PAUSED", "StreamParts", "claim_continue", "error_answer",
           "pool_card_part", "release_continue", "reply_stop_reason", "save_reply"]
