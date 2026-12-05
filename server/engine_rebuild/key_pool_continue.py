"""Rebuild Engine -- one reply carried on by another key of a pool.
=================================================================
keypool-c1b (plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c1b-
another-key-carries-on.md; parent keypool-c decision 2, folds 2-3). When a
pooled key hits its own limit after the reply has shown text, the next key
carries the same reply on instead of starting it again. This module holds the
rules for that; ``key_pool_stream`` applies them to the send:

* **What is kept.** Text, and finished tool calls. A tool call that was still
  streaming its input when the key failed never became a ``ToolUseBlock``, so
  it is discarded by construction and never runs; anything that streams after
  a finished tool call is held back and dropped with the cut (plan fold 6: the
  model call then ends as a ``tool_use`` with the finished calls). Reasoning
  that streams after the last kept text is partial and is dropped.
* **How the next key is asked.** Every model gets the same fixed continue
  instruction after its own kept text -- the safe floor: no provider's
  "partial reply as the model's last turn" behaviour is verified yet (c1a plan
  fold 6), so no capability field and no model or provider names decide
  anything here. The kept text goes in as the model's own turn and the
  instruction as the next user turn, with strict role alternation (the Team
  Protocol merge). Only text is sent: key 1's signed reasoning never reaches
  another key, which may be another account (plan fold 12).
* **The seam.** The next key may repeat the end of what it was shown. Its
  first text is held back -- up to ``SEAM_MAX_CHARS`` characters, or until the
  overlap is settled, whichever is first -- and the overlap with the kept tail
  is trimmed ONCE, here, upstream of the page, the turn result and the saved
  parts (plan fold 2). Only a clear restart is trimmed (fix round 3, the
  final rule): an overlap starting at a word boundary that holds whitespace
  and a letter or digit AND either a whole word, a line-start restart of 3+
  letters or digits, or a token end in the next key's text; or 3+ letters
  inside the cut word. A short repeat may show twice; a word the model goes
  on with is never eaten. Four residuals are accepted and named in
  ``seam_cut``.
* **Continue** (keypool-c1d). A reply saved paused is carried on the same
  way: ``kept_text_of`` is its saved text, and the pool starts the next
  send from it (``KeyPoolHandle.resume``), seam and all.
* **Continue across tool calls** (keypool-c1f). ``tool_steps_of`` reads a
  saved reply's finished tool steps (text, calls, results), or says it
  cannot be rebuilt; ``tool_turn_history.tool_exchange`` sends them again.
  Nothing here reads a provider: the steps are the saved parts' own. A call
  that never ran (the tool limit or an error came first) is not a step:
  ``drop_unanswered_calls`` removes it (keypool-c1f-fix).
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from server.engine_rebuild.stream_events import (
    ContentBlockCaptured,
    ModelRefusal,
    TextDelta,
    ThinkingDelta,
    ToolUseBlock,
)

#: The longest overlap the seam looks for, in characters (parent decision 2).
SEAM_MAX_CHARS = 200

#: The shortest restart trimmed inside one cut word, in letters (fix round 2).
SEAM_MIN_WORD = 3

#: Marks that join one token when a letter or digit follows them ("1,000",
#: "3.5", "v2.1", "don't", "snake_case", "x-ray") -- fix round 3, rule (a3).
TOKEN_JOINERS = ".,'_-"

#: What every model is asked after its kept text. Plain, fixed, ASCII.
CONTINUE_INSTRUCTION = (
    "Your previous reply was cut off before it finished. Continue it from "
    "exactly where it stopped. Do not repeat any of it, do not start it again, "
    "and do not mention that it was cut off. If it stopped in the middle of a "
    "word, a sentence or a code block, finish that first."
)

#: The words the person reads with ``StreamContinued``, true either way.
CONTINUED_WORDS = {
    False: "Another key carries the reply on from where it was cut.",
    True: "Another key carries the reply on from where it was cut; the reasoning "
          "that was cut is cleared.",
}

#: The words the person reads when Continue starts a paused reply again
#: (keypool-c1d): the same ``StreamContinued`` event, from the saved text.
RESUMED_WORDS = "The reply goes on from where it paused."

KEPT_TEXT = "text"
KEPT_TOOL = "tool"


def kept_text_of(parts: Iterable[Any]) -> str:
    """The text a saved reply has kept (keypool-c1d plan check fold 6): its
    text parts after its last tool result, in order, joined as they streamed.
    Reasoning, notes and cards are not the reply's words."""
    parts = [p for p in parts if isinstance(p, dict)]
    last = max((i for i, p in enumerate(parts) if p.get("type") == "tool_result"), default=-1)
    return "".join(str(p.get("text") or "") for p in parts[last + 1:] if p.get("type") == "text")


# ---------------------------------------------------------------------------
# The seam
# ---------------------------------------------------------------------------

def _starts_a_word(kept: str, k: int) -> bool:
    """The last ``k`` characters of ``kept`` begin at a word boundary, so a
    repeat of them is a restart of that word, never the word going on."""
    if k >= len(kept):
        return True
    return not (kept[-k - 1].isalnum() and kept[-k].isalnum())


def _whole_word_inside(piece: str) -> bool:
    """(a1) A letter or digit followed by whitespace inside the overlap: the
    word before that whitespace is repeated whole."""
    return any(a.isalnum() and b.isspace() for a, b in zip(piece, piece[1:]))


def _line_start_restart(kept: str, k: int) -> bool:
    """(a2) The overlap starts where a line of the kept text starts (the kept
    text's own start counts) and holds ``SEAM_MIN_WORD``+ letters or digits:
    a code line restarted, indentation and all."""
    start = len(kept) - k
    at_line_start = start == 0 or kept[start - 1] in "\r\n"
    return at_line_start and sum(c.isalnum() for c in kept[start:]) >= SEAM_MIN_WORD


def _token_ends(new: str, k: int) -> Optional[bool]:
    """(a3) The overlap ends where a token ends in the next key's text: the
    next character is not a letter or digit, and not a ``TOKEN_JOINERS`` mark
    followed by one ("1,000", "3.5", "v2.1" are one token). ``None`` while
    that character has not come yet."""
    if len(new) <= k:
        return None
    nxt = new[k]
    if nxt.isalnum():
        return False
    if nxt not in TOKEN_JOINERS:
        return True
    if len(new) <= k + 1:
        return None
    return not new[k + 1].isalnum()


def _clear_restart(kept: str, k: int, new: str) -> Optional[bool]:
    """The seam rule (fix round 3, final): is the overlap ``kept[-k:]`` clear
    evidence that the next key started again? ``None`` = not known yet.

    It must start at a word boundary of ``kept``. Then either
    (a) it holds whitespace and a letter or digit, AND (a1) it holds a whole
        word ("Hello wor" + "Hello world"), or (a2) it is a line-start restart
        of 3+ letters or digits, or (a3) it ends where a token ends in
        ``new`` (" the" + " the mat.", " f(x" + " f(x) now"); or
    (b) it has no whitespace, is letters only and ``SEAM_MIN_WORD``+ long
        ("wor" + "world").

    Anything else may be the reply going on -- the continue ask tells the
    model to finish a cut word -- so it is kept: "Go to" + " town", "costs 1"
    + " 100", "an a" + "ardvark", "x" + "x)", "v2" + " v2.1", "`" + "``".
    """
    if not _starts_a_word(kept, k):
        return False
    piece = kept[-k:]
    if not any(c.isspace() for c in piece):
        return len(piece) >= SEAM_MIN_WORD and piece.isalpha()
    if not any(c.isalnum() for c in piece):
        return False
    if _whole_word_inside(piece) or _line_start_restart(kept, k):
        return True
    return _token_ends(new, k)


def seam_cut(kept: str, new: str, *, final: bool = False) -> Optional[int]:
    """How many leading characters of ``new`` repeat the end of ``kept``.

    The longest overlap of up to ``SEAM_MAX_CHARS`` characters that is a
    clear restart (``_clear_restart``). The safe direction is a short repeat
    shown twice; a lost character or a changed number is worse. ``None``
    while a longer overlap, or the token end that decides one, is still to
    come (hold more text back); ``final`` -- the held text is all there will
    be -- always answers with a number, and trims an overlap whose token end
    never came. ``SEAM_MAX_CHARS`` held characters count as final.

    Residuals, accepted on purpose (each the safe or the rare direction):
    a number or mixed token restarted after a space shows twice ("costs 1"
    + " 1,000" reads "costs 1 1,000"); a cut half-word restarted after a space
    shows twice ("see the ca" + " cat sat" reads "ca cat"); a deliberately
    doubled word cut between its copies loses one ("is very" + " very good"
    reads "is very good"); a word that repeats its own 3+ letter start, cut
    exactly there, loses that start ("a mur" + "mur." reads "a mur.").
    """
    if not kept or not new:
        return 0
    final = final or len(new) >= SEAM_MAX_CHARS
    best = 0
    waiting = 0
    for k in range(1, min(SEAM_MAX_CHARS, len(kept)) + 1):
        piece = kept[-k:]
        if len(new) >= k:
            if not new.startswith(piece):
                continue
        elif not piece.startswith(new):
            continue
        verdict = _clear_restart(kept, k, new)
        if verdict is False:
            continue
        if len(new) >= k and (verdict or final):
            best = k
        else:
            waiting = k
    if waiting > best and not final:
        return None
    return best


# ---------------------------------------------------------------------------
# The next key's request
# ---------------------------------------------------------------------------

def _as_parts(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, list):
        return list(content)
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    return []


def continued_messages(messages: Iterable[dict[str, Any]], kept_text: str) -> tuple:
    """The model call's history with the reply so far and the continue ask.

    ``kept_text`` is everything this model call has kept, across every key
    (plan fold 8): the request is always built from the call's ORIGINAL
    history, never from an earlier continued one. Only text is added. A
    history that already ends in the model's own turn has the kept text merged
    into that turn, so the roles still alternate.
    """
    history = [dict(m) for m in messages]
    if not kept_text:
        return tuple(history)
    kept = {"type": "text", "text": kept_text}
    if history and history[-1].get("role") == "assistant":
        history[-1] = dict(history[-1], content=_as_parts(history[-1].get("content")) + [kept])
    else:
        history.append({"role": "assistant", "content": [kept]})
    history.append({"role": "user", "content": [{"type": "text", "text": CONTINUE_INSTRUCTION}]})
    return tuple(history)


# ---------------------------------------------------------------------------
# Continue across tool calls (keypool-c1f)
# ---------------------------------------------------------------------------

#: The ``tool_use`` part key a step's record is saved under
#: (``tool_turn_history.step_record``, which re-exports it).
STEP_KEY = "step"


def drop_unanswered_calls(parts: Iterable[Any]) -> list[dict[str, Any]]:
    """The saved parts without the calls of the reply's last step that never
    got a result (keypool-c1f-fix items 1-2, fold 4): a call the tool limit or
    an error stopped before it ran is not a step. The last step starts after
    the tool result that ends the step before it; a call there that no result
    there answers is removed, and the step's record (``STEP_KEY``, on its
    first call) moves to the next call kept in that step -- and with it the
    dropped calls' ``provider_metadata`` (keypool-c1g item 5: Gemini signs
    only a batch's first call, so its thought signature must ride the call
    that now comes first; a key the kept call has of its own wins). An
    unanswered call in an earlier step is left (``tool_steps_of`` refuses
    that reply). Returns copies; ``parts`` is never changed."""
    parts = [dict(p) for p in parts if isinstance(p, dict)]
    results = [i for i, p in enumerate(parts) if p.get("type") == "tool_result"]
    start = 0
    if results:
        j = results[-1]
        while j >= 0 and parts[j].get("type") != "tool_use":
            j -= 1
        while j >= 0 and parts[j].get("type") != "tool_result":
            j -= 1
        start = j + 1
    answered = {p.get("tool_use_id") for p in parts[start:] if p.get("type") == "tool_result"}
    kept: list[dict[str, Any]] = []
    record, meta, first = None, {}, True
    for i, part in enumerate(parts):
        kind = part.get("type")
        if kind == "tool_result":
            record = None
        elif i >= start and kind == "tool_use":
            if part.get("id") not in answered:
                record = part.get(STEP_KEY, record)
                if first and isinstance(part.get("provider_metadata"), dict):
                    meta = {**part["provider_metadata"], **meta}
                continue
            if record is not None and STEP_KEY not in part:
                part[STEP_KEY], record = record, None
            if first and meta:
                own = part.get("provider_metadata")
                part["provider_metadata"] = {**meta, **(own if isinstance(own, dict) else {})}
            first = False
        kept.append(part)
    return kept


def tool_steps_of(parts: Iterable[Any]) -> tuple[list[dict[str, Any]], str]:
    """The finished tool steps of a saved reply, in order: ``(steps, "")``,
    or ``([], "old_reply")`` when one cannot be rebuilt -- a call without an
    id or a name, a result without its call, a call left unanswered in an
    earlier step, an id used twice. A step is its text, its calls and their
    results; text after the last tool result is the kept text
    (``kept_text_of``), not a step. A call of the last step that never ran
    is skipped (``drop_unanswered_calls``, keypool-c1f-fix item 2): the
    guard for a reply saved before a Continue re-saved it clean."""
    parts = drop_unanswered_calls(parts)
    last = max((i for i, p in enumerate(parts) if p.get("type") == "tool_result"), default=-1)
    steps: list[dict[str, Any]] = []
    text: list[str] = []
    for part in parts[:last + 1]:
        kind = part.get("type")
        step = steps[-1] if steps and not steps[-1]["closed"] else None
        if kind == "text":
            if step is not None and step["results"]:
                step["closed"] = True
                step = None
            (step["text"] if step is not None else text).append(str(part.get("text") or ""))
        elif kind == "tool_use":
            if step is None or step["results"]:
                if step is not None:
                    step["closed"] = True
                steps.append({"text": text, "calls": [], "results": [], "closed": False})
                text = []
            steps[-1]["calls"].append(part)
        elif kind == "tool_result":
            if step is None or not step["calls"]:
                return [], "old_reply"
            step["results"].append(part)
    if any(not _answered(s) for s in steps) or any(p.get("type") == "tool_use" for p in parts[last + 1:]):
        return [], "old_reply"
    return [dict(s, text="".join(s["text"])) for s in steps], ""


def _answered(step: dict[str, Any]) -> bool:
    """Every call has an id and a name and exactly one result, and nothing
    else is answered -- the pairing every provider requires."""
    ids = [c.get("id") for c in step["calls"]]
    if any(not (isinstance(i, str) and i) for i in ids) or len(set(ids)) != len(ids):
        return False
    if any(not (isinstance(c.get("name"), str) and c.get("name")) for c in step["calls"]):
        return False
    answers = [r.get("tool_use_id") for r in step["results"]]
    return sorted(answers) == sorted(ids)


def steps_taken(parts: Iterable[Any]) -> int:
    """How many tool steps a saved reply already took (fold 8: they count
    toward the turn's tool ceiling when it is continued)."""
    return len(tool_steps_of(parts)[0])


# ---------------------------------------------------------------------------
# One key's attempt, as the pool sees it
# ---------------------------------------------------------------------------

class AttemptLog:
    """One send of the model call through one key: what it keeps, and the
    events it lets through now.

    ``kept_before`` is the text this model call kept from earlier keys ("" on
    a fresh reply). ``take`` returns the events to pass on now; ``settle``
    returns what is still held when the attempt ends well or fails on an error
    that is not the key's own; ``cut`` drops what the cut leaves partial.
    """

    def __init__(self, kept_before: str = "") -> None:
        self._kept_before = kept_before
        self._seam_open = bool(kept_before)
        self._held_text: list[str] = []     # the next key's first text, behind the seam
        self._after_tool: list[Any] = []    # everything since the last finished tool call
        self._trimmed = ""                  # the repeat cut off at the seam
        self._fix_capture = False           # the next captured text block starts with it
        self.text: list[str] = []           # this attempt's text that stands
        self.kept_kind = ""                 # KEPT_TEXT, KEPT_TOOL or ""
        self.thinking_after_kept = False    # reasoning streamed since the last kept text
        self.refused = False

    # -- the events -------------------------------------------------------

    def take(self, event: Any) -> list[Any]:
        if isinstance(event, ModelRefusal):
            self.refused = True     # held or not, the attempt's exits all settle it
        if self.kept_kind == KEPT_TOOL:
            if isinstance(event, ToolUseBlock):
                held, self._after_tool = self._after_tool, []
                return self._passed(held + [event])
            self._after_tool.append(event)
            return []
        if self._seam_open:
            if isinstance(event, TextDelta):
                if not event.text:
                    return []      # an empty piece says nothing; it must not settle the seam
                self._held_text.append(event.text)
                cut = seam_cut(self._kept_before, "".join(self._held_text))
                return [] if cut is None else self._passed(self._close_seam(cut))
            if self._held_text:
                return self._passed(self._close_seam(None) + [self._fixed(event)])
        return self._passed([self._fixed(event)])

    def settle(self) -> list[Any]:
        """The attempt ended (well, or on an error that is not the key's
        own): everything held is passed on, the seam settled on what came."""
        out = self._close_seam(None) if self._held_text else []
        out += self._after_tool
        self._after_tool = []
        return self._passed(out)

    def cut(self) -> list[Any]:
        """The key hit its own limit: anything after the last finished tool
        call is a partial and is dropped (plan fold 6), and so is text still
        held at the seam -- it is held only while it may still be a repeat of
        the kept tail, so it is a repeat cut part-way; the next key is asked
        from the same kept text. Nothing is passed on."""
        self._held_text = []
        self._after_tool = []
        return []

    # -- inside -------------------------------------------------------------

    def _close_seam(self, cut: Optional[int]) -> list[Any]:
        held = "".join(self._held_text)
        if cut is None:
            cut = seam_cut(self._kept_before, held, final=True) or 0
        self._held_text = []
        self._seam_open = False
        self._trimmed = held[:cut]
        self._fix_capture = bool(self._trimmed)
        rest = held[cut:]
        return [TextDelta(text=rest)] if rest else []

    def _fixed(self, event: Any) -> Any:
        """The next key's first captured text block (the provider's own copy
        of the text, kept for the tool loop's history) loses the same repeat."""
        if (self._fix_capture and isinstance(event, ContentBlockCaptured)
                and event.block.get("type") == "text"):
            self._fix_capture = False
            text = str(event.block.get("text") or "")
            if text.startswith(self._trimmed):
                return ContentBlockCaptured(index=event.index,
                                            block=dict(event.block, text=text[len(self._trimmed):]))
        return event

    def _passed(self, events: list[Any]) -> list[Any]:
        for event in events:
            if isinstance(event, TextDelta) and event.text:
                self.text.append(event.text)
                if self.kept_kind != KEPT_TOOL:
                    self.kept_kind = KEPT_TEXT
                self.thinking_after_kept = False
            elif isinstance(event, ThinkingDelta):
                self.thinking_after_kept = True
            elif isinstance(event, ToolUseBlock):
                self.kept_kind = KEPT_TOOL
                self.thinking_after_kept = False
        return events


__all__ = [
    "AttemptLog", "CONTINUE_INSTRUCTION", "CONTINUED_WORDS", "KEPT_TEXT", "KEPT_TOOL",
    "RESUMED_WORDS", "SEAM_MAX_CHARS", "SEAM_MIN_WORD", "STEP_KEY", "TOKEN_JOINERS",
    "continued_messages", "drop_unanswered_calls", "kept_text_of", "seam_cut", "steps_taken",
    "tool_steps_of",
]
