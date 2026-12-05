"""result_show.py -- the one stage that decides what of a tool result the model reads.

Plan: docs/PLANS/ide-product/2026-11-19-resultorder-a-long-result-is-kept-whole-and-a-cut-says-so.md
Guide: docs/Master-Project-Guide/rebuild/backend/tools/tool-dispatcher.md ("Stages 6-7").

One rule, one place: what the model reads is either the WHOLE result, or a
text that says plainly what is missing and how to read the rest.

  * Store first, then show (O1). A success result over the inline threshold
    (or over the tool's own limit) is stored WHOLE before anything is cut,
    when a store exists and the tool allows it; the model reads a placeholder
    naming the result's handle ("r1").
  * A cut keeps both ends and says so (O2). ``cut_middle`` keeps the head and
    the tail around ONE marker line counting what was cut; the whole text
    still fits the limit.
  * An error is kept too (O3). An error over the limit is shown head-and-tail
    (a command's STDERR and EXIT CODE come last) and, when a store exists,
    also stored whole -- its marker line names the handle. An error is never
    replaced by a placeholder: the model must see it.

The tools hand back what they got; this stage is the only cut. The words of
the placeholder live here too (``_offload_placeholder``), so the dispatcher's
per-result store and the turn budget's aggregate store (turn_budget.py) say
the same true thing.

A leaf module: it imports nothing from the engine, so tool_base.py,
tool_result_storage.py and turn_budget.py can all use it.
"""
from __future__ import annotations

import logging
import re

__all__ = [
    "STORE_CEILING",
    "cap_for_store",
    "carries_cut_marker",
    "cut_middle",
    "marker_line",
    "placeholder_for",
    "show_result",
]

_log = logging.getLogger(__name__)

#: The most of one result the store keeps. Past it the store keeps the first
#: and the last half with one marker line between (tool_result_storage.py).
STORE_CEILING = 2_000_000

#: How far a cut may move to land on a line break, so the kept ends are whole
#: lines when a break is near.
_SNAP = 2_000

# Our own cut lines: the middle cut below and the output reader's byte drop
# (tools/stoppable.py). A look-alike in real output only makes the words of a
# placeholder more careful ("already shortened"), never less.
_CUT_LINE_RE = re.compile(
    r"^\[\.\.\. \d+ (?:characters cut from the middle|bytes of output were dropped "
    r"from the middle)", re.MULTILINE)


def marker_line(cut: int, note: str = "") -> str:
    """The one line standing where *cut* characters were taken out."""
    return f"[... {cut} characters cut from the middle{note} ...]"


def _handle_note(handle: str, whole: bool = True) -> str:
    if not handle:
        return "; the whole result was not stored"
    kept = "the whole result is stored" if whole else "its first and last parts are stored"
    return f'; {kept}: call the result_fetch tool with handle "{handle}" to read it'


def cut_middle(text: str, limit, handle: str = "", whole: bool = True) -> str:
    """*text* unchanged when it fits *limit*; else its head and tail around one
    marker line, the whole within *limit*. *handle* names where the whole
    result is stored ("" = it is not stored)."""
    if len(text) <= limit:
        return text
    note = _handle_note(handle, whole)
    # The marker's count is at most len(text), so sizing it with that count
    # leaves room for the true one.
    keep = max(0, int(limit) - len(marker_line(len(text), note)) - 2)
    head_end = keep // 2
    tail_start = len(text) - (keep - head_end)
    if keep > 4 * _SNAP:
        brk = text.rfind("\n", head_end - _SNAP, head_end)
        if brk != -1:
            head_end = brk + 1
        brk = text.find("\n", tail_start, tail_start + _SNAP)
        if brk != -1:
            tail_start = brk + 1
    line = marker_line(tail_start - head_end, note)
    return f"{text[:head_end]}\n{line}\n{text[tail_start:]}"


def carries_cut_marker(text: str) -> bool:
    """True when *text* holds one of our own cut lines (it was shortened)."""
    return bool(_CUT_LINE_RE.search(text))


def cap_for_store(text: str) -> tuple[str, int]:
    """The body the store keeps for *text*, and how many characters it dropped:
    the whole text up to ``STORE_CEILING``; past it the first and last half
    around one marker line."""
    if len(text) <= STORE_CEILING:
        return text, 0
    half = STORE_CEILING // 2
    dropped = len(text) - 2 * half
    note = f"; the store keeps the first and last {half} characters of one result"
    return f"{text[:half]}\n{marker_line(dropped, note)}\n{text[-half:]}", dropped


# -- The placeholder's words -----------------------------------------------------

def _bucket_size(char_count: int) -> int:
    """Collapse an exact char count to one leading non-zero digit.

    The visible body of an offload placeholder needs an order-of-magnitude
    size cue without revealing the precise length (which would itself be a
    weak side-channel under repeated dispatch). Rounding *down* to a single
    leading digit (12_345 -> 10_000; 87_654 -> 80_000) gives the model a
    coarse but truthful magnitude. Counts below ten are returned unchanged.
    """
    if char_count < 10:
        return char_count
    magnitude = 10 ** (len(str(char_count)) - 1)
    return (char_count // magnitude) * magnitude


_KEEP_GOING = "Continue from this point without re-issuing the same call."


def _offload_placeholder(char_count: int, handle: str = "", dropped: int = 0,
                         pre_cut: bool = False) -> str:
    """The text the model reads in place of a stored result.

    It says the call ran to its end, where the body is held and how to read it
    back (the HANDLE, plain text every model on every wire can name), and that
    the next move is to keep working. "Nothing was lost" is said only when it
    is true: the whole body was stored (*dropped* == 0) and it was not already
    shortened before the store (*pre_cut*). No session id, tool_use_id value,
    path or exact length appears in the text.
    """
    bucket = _bucket_size(char_count)
    if not handle and (dropped or pre_cut):  # no handle, and the body is not whole (review nit 2)
        return (
            f"The tool finished and produced output of roughly {bucket} characters, which "
            "exceeded the inline size budget for this turn. It is held in the session's external "
            "result store, but not whole: part of it was cut before or while it was stored, and a "
            "marked line in the stored body says where. " + _KEEP_GOING + " If you need the stored "
            "body, call the result_fetch tool with this call's tool_use_id to read it back in pages."
        )
    if not handle:  # a store that gives no handle (a test double): the old words
        return (
            f"The tool finished and produced output of roughly {bucket} "
            "characters, which exceeded the inline size budget for this turn. "
            "The body is intact and held in the session's external result "
            "store; nothing was lost or truncated. " + _KEEP_GOING + " If you "
            "need the stored body, call the result_fetch tool with this call's "
            "tool_use_id to read it back in pages."
        )
    fetch = (f'If you need the stored body, call the result_fetch tool with handle "{handle}" '
             "(this call's tool_use_id also works) to read it back in pages.")
    if dropped:
        half = STORE_CEILING // 2
        return (
            f"The tool finished and produced output of roughly {bucket} characters, more "
            f"than the external result store keeps for one result. Its first and last {half} "
            f"characters are intact and held in the session's external result store under "
            f'handle "{handle}"; the {dropped} characters between them were not kept, and a '
            f"marked line in the stored body shows where. {_KEEP_GOING} {fetch}"
        )
    if pre_cut:
        return (
            f"The tool finished and produced output of roughly {bucket} characters, which "
            "exceeded the inline size budget for this turn. It is held intact, exactly as it "
            f'reached the store, in the session\'s external result store under handle "{handle}"; '
            "it was already shortened before it was stored, and a marked line in it says what "
            f"was cut. {_KEEP_GOING} {fetch}"
        )
    return (
        f"The tool finished and produced output of roughly {bucket} characters, which "
        "exceeded the inline size budget for this turn. The whole body is intact and held "
        f'in the session\'s external result store under handle "{handle}"; nothing was lost '
        f"or truncated. {_KEEP_GOING} {fetch}"
    )


def placeholder_for(ref, content: str) -> str:
    """The placeholder for *content* just stored as *ref* (StoredResultRef)."""
    dropped = int(getattr(ref, "dropped_chars", 0) or 0)
    return _offload_placeholder(len(content), handle=getattr(ref, "handle", "") or "",
                                dropped=dropped,
                                pre_cut=not dropped and carries_cut_marker(content))


# -- The stage ---------------------------------------------------------------------

def _store(storage, session_id: str, tool_use_id: str, content: str, tool_name: str):
    try:
        return storage.store_result(session_id=session_id, tool_use_id=tool_use_id,
                                    content=content)
    except Exception as exc:  # a store defect never costs the result
        _log.warning("result_show: storing the result failed tool=%s err=%r", tool_name, exc)
        return None


def show_result(tool, raw, *, storage, session_id: str, tool_use_id: str,
                threshold: int) -> tuple[str, bool, object]:
    """What the model reads of *raw* (the tool's ToolResult): (content,
    is_error, storage_ref). Never raises on a store failure."""
    content, is_error = raw.content, raw.is_error
    limit = tool.max_result_chars
    over = len(content) > limit
    may_store = storage is not None and bool(getattr(tool, "allow_offload", False))
    name = getattr(tool, "name", "?")
    if not is_error and may_store and (len(content) >= threshold or over):
        ref = _store(storage, session_id, tool_use_id, content, name)
        if ref is not None:
            return placeholder_for(ref, content), False, ref
    if not over:
        return content, is_error, None
    ref = _store(storage, session_id, tool_use_id, content, name) if (
        is_error and may_store) else None
    handle = ""
    if ref is not None:  # a store with no handle still reads by the call's own id
        handle = getattr(ref, "handle", "") or getattr(ref, "tool_use_id", "") or ""
    whole = not getattr(ref, "dropped_chars", 0)
    return cut_middle(content, limit, handle=handle, whole=whole), is_error, ref
