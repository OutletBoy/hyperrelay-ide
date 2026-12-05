"""The compaction record: one structured message in the chat file (spec D-RECORD).

A compaction never rewrites or deletes a message. It appends ONE entry with
``role: "compaction"`` AFTER the range it replaces; the originals stay in the
file. Because the record sits after its range, a chat revert (a truncation
at any index inside or before the range) removes the record with the tail,
and the chat is its original self again with no special case (spec E12).

- ``build_record`` makes a validated record for a range of a chat's messages.
- ``write_record`` appends it with one atomic bytes write of the chat file
  (the ``chat_io`` chokepoint: temp file + ``os.replace``, C22), under the
  per-chat lock, refusing if the chat no longer holds the range.
- ``project`` is what the LLM-facing read sends: every message outside every
  active record's range, in order, with each record's summary (framed per
  Appendix C, C55) in place of its range. Pure: the same file gives the same
  bytes after a restart (B35).
- ``lift`` removes exactly one record (the card's Undo); the originals come
  back on the next request.

A record is recognized ONLY by its structured ``role`` on a top-level chat
entry that passes ``validate_record`` (C17). Text that looks like a record --
typed by the user, returned by a tool, or quoted by a model -- is ordinary
text and hides nothing. A structured record that fails validation, or whose
range is no longer in the chat, is inert: it is logged and the originals are
sent (sending more is recoverable; losing turns is not).
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple

from server.core.chat_io import load_chat_messages, save_chat_messages
from server.engine_rebuild.chat_file_lock import acquire as _acquire_chat_lock

_log = logging.getLogger(__name__)

RECORD_ROLE = "compaction"
# Marks the projected summary message (a user-role entry the stream parser
# classifies like any user message, per the Team Protocol).
SUMMARY_ENTRY_FLAG = "compaction_summary"
# The projected entry that carries a native Anthropic compaction block; only
# emitted when the caller says it can send one (``project(native=True)``).
NATIVE_ENTRY_ROLE = "compaction_native"
NATIVE_BETA = "compact-2026-09-04"
PROMPT_VERSION = "v2"

KINDS = ("auto", "manual", "from_here", "up_to_here")
PATHS = ("own_cache", "own_separate", "native_anthropic")
LENGTHS = ("standard", "short", "detailed")
NATIVE_PATH = "native_anthropic"

# Every top-level field of D-RECORD, in the order a record is written, plus
# ``tools_hash`` (parity row B21: reserved for discovered-tool state).
RECORD_FIELDS = (
    "role", "id", "kind", "replaced", "kept_from_id", "summary", "native",
    "path", "model", "chat_model", "instruction", "focus", "length", "tokens",
    "usage", "cost_usd", "cache_reused", "notes", "thinking_stripped",
    "created_at", "seq", "prompt_version", "tools_hash",
)
_TOKEN_FIELDS = ("before", "after", "summary")
_USAGE_FIELDS = ("input", "output", "cache_read", "cache_write")

DEFAULT_INSTRUCTION = {"id": "default", "name": "Default", "version": PROMPT_VERSION}

# Appendix C of the spec, byte for byte (C55). The prompt module of slice C-0
# carries the same two constants; ``test_framing_template_matches_spec_appendix_c``
# holds this copy to the spec, the source both are copied from.
CONTINUATION_FRAMING_TEMPLATE = """\
[Compaction] The earlier part of this conversation was replaced by the summary below (<automatic|manual>, <k> messages summarized). The turns after this message are the original recent turns, unchanged. To read any replaced turn in full, call the compaction_lookup tool with its message id; the ids are listed at the end of the summary.
<summary>"""
AUTO_CONTINUE_LINE = (
    "Continue the current task directly from CURRENT TASK; do not recap, "
    "and do not ask the user what to do next."
)
# Two sentences of the template that are only true some of the time: no turn
# may follow the summary (nothing kept), and the lookup tool (slice C-12) may
# not be declared. A sentence that is not true is left out, never sent.
_TURNS_AFTER_SENTENCE = " The turns after this message are the original recent turns, unchanged."
_LOOKUP_SENTENCE = (
    " To read any replaced turn in full, call the compaction_lookup tool with its "
    "message id; the ids are listed at the end of the summary."
)
for _sentence in (_TURNS_AFTER_SENTENCE, _LOOKUP_SENTENCE):
    if _sentence not in CONTINUATION_FRAMING_TEMPLATE:   # a template edit must keep them
        raise RuntimeError(f"compaction framing lost a sentence: {_sentence.strip()!r}")
_REPLACED_IDS_PREFIX = "Replaced message ids: "

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


class RecordError(ValueError):
    """A compaction record is malformed or does not fit the chat."""


class ActiveRecord(NamedTuple):
    """A valid record and the range it replaces, as indices into the chat."""

    index: int
    record: dict
    first: int
    last: int


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

def new_record_id() -> str:
    """``cmp_`` + a ULID: 48-bit millisecond time, 80 random bits, Crockford base32."""
    value = ((int(time.time() * 1000) & ((1 << 48) - 1)) << 80) | int.from_bytes(os.urandom(10), "big")
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 31])
        value >>= 5
    return "cmp_" + "".join(reversed(chars))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _opt_count(value: Any) -> bool:
    return value is None or (_is_int(value) and value >= 0)


def _opt_str(value: Any) -> bool:
    return value is None or isinstance(value, str)


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _replaced_ok(rep: Any) -> bool:
    if not isinstance(rep, dict):
        return False
    first, last, count = rep.get("first_index"), rep.get("last_index"), rep.get("count")
    return (
        _opt_str(rep.get("first_id")) and _opt_str(rep.get("last_id"))
        and _is_int(first) and _is_int(last) and _is_int(count)
        and 0 <= first <= last and count == last - first + 1
    )


def _native_ok(record: dict) -> bool:
    native = record["native"]
    if record["path"] == NATIVE_PATH:
        return (isinstance(native, dict) and isinstance(native.get("block"), dict)
                and native.get("beta") == NATIVE_BETA)
    return native is None


def _instruction_ok(ins: Any) -> bool:
    return (isinstance(ins, dict) and _text(ins.get("id")) and _opt_str(ins.get("name"))
            and _text(ins.get("version")))


def _tokens_ok(tokens: Any) -> bool:
    return isinstance(tokens, dict) and all(k in tokens and _opt_count(tokens[k]) for k in _TOKEN_FIELDS)


def _usage_ok(usage: Any) -> bool:
    return (isinstance(usage, dict)
            and all(k in usage and _opt_count(usage[k]) for k in _USAGE_FIELDS)
            and isinstance(usage.get("iterations"), list))


def validate_record(record: Any) -> None:
    """Raise ``RecordError`` naming the first field that is missing or wrong."""
    if not isinstance(record, dict):
        raise RecordError("a compaction record is a JSON object")
    missing = [f for f in RECORD_FIELDS if f not in record]
    if missing:
        raise RecordError(f"compaction record is missing: {', '.join(missing)}")
    cost = record["cost_usd"]
    checks = (
        ("role", record["role"] == RECORD_ROLE),
        ("id", isinstance(record["id"], str) and record["id"].startswith("cmp_") and len(record["id"]) > 4),
        ("kind", record["kind"] in KINDS),
        ("replaced", _replaced_ok(record["replaced"])),
        ("kept_from_id", _opt_str(record["kept_from_id"])),
        ("summary", _text(record["summary"])),
        ("path", record["path"] in PATHS),
        ("native", record["path"] in PATHS and _native_ok(record)),
        ("model", _text(record["model"])),
        ("chat_model", _text(record["chat_model"])),
        ("instruction", _instruction_ok(record["instruction"])),
        ("focus", _opt_str(record["focus"])),
        ("length", record["length"] in LENGTHS),
        ("tokens", _tokens_ok(record["tokens"])),
        ("usage", _usage_ok(record["usage"])),
        ("cost_usd", cost is None or (isinstance(cost, (int, float)) and not isinstance(cost, bool))),
        ("cache_reused", record["cache_reused"] in (None, True, False)
         and not _is_int(record["cache_reused"])),
        ("notes", isinstance(record["notes"], list) and all(isinstance(n, str) for n in record["notes"])),
        ("thinking_stripped", isinstance(record["thinking_stripped"], bool)),
        ("created_at", _text(record["created_at"])),
        ("seq", _opt_count(record["seq"])),
        ("prompt_version", _text(record["prompt_version"])),
        ("tools_hash", _opt_str(record["tools_hash"])),
    )
    for field, ok in checks:
        if not ok:
            raise RecordError(f"compaction record field {field!r} is not valid")


def _msg_id(message: Any) -> str | None:
    if isinstance(message, dict):
        value = message.get("id")
        if isinstance(value, str) and value:
            return value
    return None


def _is_record_entry(message: Any) -> bool:
    return isinstance(message, dict) and message.get("role") == RECORD_ROLE


def build_record(
    messages: list,
    *,
    first_index: int,
    last_index: int,
    kind: str,
    summary: str,
    model: str,
    chat_model: str,
    path: str = "own_cache",
    native: dict | None = None,
    instruction: dict | None = None,
    focus: str | None = None,
    length: str = "standard",
    tokens: dict | None = None,
    usage: dict | None = None,
    cost_usd: float | None = None,
    cache_reused: bool | None = None,
    notes: list | tuple = (),
    thinking_stripped: bool = False,
    seq: int | None = None,
    prompt_version: str = PROMPT_VERSION,
    tools_hash: str | None = None,
    created_at: str | None = None,
) -> dict:
    """Return a validated record replacing ``messages[first_index..last_index]``.

    The ids, the count and ``kept_from_id`` (the first message after the
    range, ``None`` when none follows) are read from ``messages``, so the
    record describes the chat as the compaction saw it.
    """
    if not (_is_int(first_index) and _is_int(last_index)
            and 0 <= first_index <= last_index < len(messages)):
        raise RecordError(
            f"compaction range {first_index}..{last_index} is not inside a chat of "
            f"{len(messages)} messages")
    after = last_index + 1
    record = {
        "role": RECORD_ROLE,
        "id": new_record_id(),
        "kind": kind,
        "replaced": {
            "first_id": _msg_id(messages[first_index]),
            "last_id": _msg_id(messages[last_index]),
            "first_index": first_index,
            "last_index": last_index,
            "count": last_index - first_index + 1,
        },
        "kept_from_id": _msg_id(messages[after]) if after < len(messages) else None,
        "summary": summary,
        "native": native,
        "path": path,
        "model": model,
        "chat_model": chat_model,
        "instruction": dict(instruction) if instruction else dict(DEFAULT_INSTRUCTION),
        "focus": focus,
        "length": length,
        "tokens": {**{k: None for k in _TOKEN_FIELDS}, **(tokens or {})},
        "usage": {**{k: None for k in _USAGE_FIELDS}, "iterations": [], **(usage or {})},
        "cost_usd": cost_usd,
        "cache_reused": cache_reused,
        "notes": list(notes),
        "thinking_stripped": thinking_stripped,
        "created_at": created_at or datetime.now(timezone.utc).isoformat(),
        "seq": seq,
        "prompt_version": prompt_version,
        "tools_hash": tools_hash,
    }
    validate_record(record)
    return record


# ---------------------------------------------------------------------------
# Writing and lifting
# ---------------------------------------------------------------------------

def _range_matches(messages: list, record: dict) -> bool:
    """True iff the chat still holds the recorded range at the recorded place."""
    rep = record["replaced"]
    first, last = rep["first_index"], rep["last_index"]
    if last >= len(messages):
        return False
    return (_msg_id(messages[first]) == rep["first_id"]
            and _msg_id(messages[last]) == rep["last_id"])


def write_record(chat_path: Path | str, record: dict) -> dict:
    """Append ``record`` to the chat with one atomic write; return the stored copy.

    Refuses (``RecordError``, chat untouched) when the record is malformed or
    the chat no longer holds its range where it was cut -- the chat changed
    while the compaction ran, and the caller decides whether to cut again.
    A missing chat raises ``FileNotFoundError``; a malformed one ``ValueError``
    (``chat_io`` strict mode), so a corrupt chat is never rewritten.
    """
    validate_record(record)
    stored = json.loads(json.dumps(record, ensure_ascii=False))   # serializable, unaliased
    path = Path(chat_path)
    if not path.exists():
        raise FileNotFoundError(f"compaction record: chat file not found: {path}")
    with _acquire_chat_lock(str(path)):
        chat_uuid, messages = load_chat_messages(path, strict=True)
        if not _range_matches(messages, stored):
            raise RecordError(
                "the chat no longer holds the range this compaction replaced; "
                "it changed while the compaction ran")
        messages.append(stored)
        save_chat_messages(path, chat_uuid, messages)
    _log.info("compaction record %s written to %s (%d messages replaced)",
              stored["id"], path.name, stored["replaced"]["count"])
    return stored


def lift(chat_path: Path | str, record_id: str) -> dict | None:
    """Remove exactly the record ``record_id`` (the card's Undo); return it.

    Every other entry stays byte-for-byte; the next request assembles from the
    originals. ``None`` (and no write) when no record has that id -- an
    ordinary message is never removed here.
    """
    path = Path(chat_path)
    if not path.exists():
        return None
    with _acquire_chat_lock(str(path)):
        chat_uuid, messages = load_chat_messages(path, strict=True)
        for i, message in enumerate(messages):
            if _is_record_entry(message) and message.get("id") == record_id:
                del messages[i]
                save_chat_messages(path, chat_uuid, messages)
                _log.info("compaction record %s lifted from %s", record_id, path.name)
                return message
    return None


# ---------------------------------------------------------------------------
# Reading: active records and the projection
# ---------------------------------------------------------------------------

def _resolve_range(record: dict, position: int, id_index: dict[str, int]) -> tuple[int, int] | None:
    """The record's range as indices in the chat as it is now, or ``None``.

    Ids locate the range when the messages carry them, so an index shift (a
    dismissed error card) moves nothing. Legacy messages without ids fall
    back to the recorded indices. The range must end before the record.
    """
    rep = record["replaced"]
    first_id, last_id = rep["first_id"], rep["last_id"]
    first = id_index.get(first_id) if first_id is not None else rep["first_index"]
    last = id_index.get(last_id) if last_id is not None else rep["last_index"]
    if first is None or last is None or not 0 <= first <= last < position:
        return None
    return first, last


def active_records(messages: list) -> list[ActiveRecord]:
    """Every valid top-level record whose range is still in the chat, in file order."""
    id_index: dict[str, int] = {}
    for i, message in enumerate(messages):
        mid = _msg_id(message)
        if mid is not None:
            id_index.setdefault(mid, i)
    found: list[ActiveRecord] = []
    for i, message in enumerate(messages):
        if not _is_record_entry(message):
            continue
        try:
            validate_record(message)
        except RecordError as exc:
            _log.warning("compaction record at position %d ignored, originals sent: %s", i, exc)
            continue
        span = _resolve_range(message, i, id_index)
        if span is None:
            _log.warning("compaction record %s ignored, originals sent: its range is "
                         "no longer in the chat", message["id"])
            continue
        found.append(ActiveRecord(i, message, span[0], span[1]))
    return found


def render_summary_text(
    record: dict,
    *,
    has_following: bool = True,
    lookup_available: bool = False,
    replaced_ids: list[str] | tuple[str, ...] = (),
) -> str:
    """The summary message the model reads on the own path (Appendix C, C55)."""
    head = (CONTINUATION_FRAMING_TEMPLATE
            .replace("<automatic|manual>", "automatic" if record["kind"] == "auto" else "manual")
            .replace("<k>", str(record["replaced"]["count"])))
    if not has_following:
        head = head.replace(_TURNS_AFTER_SENTENCE, "", 1)
    listed = lookup_available and bool(replaced_ids)
    if not listed:
        head = head.replace(_LOOKUP_SENTENCE, "", 1)
    text = head.replace("<summary>", record["summary"], 1)
    if listed:
        text += "\n\n" + _REPLACED_IDS_PREFIX + ", ".join(replaced_ids)
    if record["kind"] == "auto":
        text += "\n\n" + AUTO_CONTINUE_LINE
    return text


def _replaced_ids(messages: list, rec: ActiveRecord, by_index: dict[int, ActiveRecord]) -> list[str]:
    """Ids of the original messages a record replaces, through any record it folded."""
    out: list[str] = []
    stack = [rec]
    seen: set[int] = set()
    while stack:
        cur = stack.pop()
        if cur.index in seen:
            continue
        seen.add(cur.index)
        for i in range(cur.first, cur.last + 1):
            if i in by_index:
                stack.append(by_index[i])
            elif (mid := _msg_id(messages[i])) is not None:
                out.append(mid)
    return out


def project(messages: list, *, native: bool = False, lookup_available: bool = False) -> list:
    """The history the next request sends, from the raw chat entries.

    Every message outside every active record's range, in order; each visible
    record's summary message in place of its range. A later record whose
    range contains an earlier record folds it (E6): the earlier summary and
    its range are both covered by the later one. Record entries themselves are
    never sent. With ``native=True`` the latest native record's block is sent
    FIRST and everything up to the end of its range is dropped (the block must
    stand alone at the start); with ``native=False`` a native record projects
    as its own-path summary. Never mutates ``messages``.
    """
    records = active_records(messages)
    if not records:
        return [m for m in messages if not _is_record_entry(m)]
    by_index = {r.index: r for r in records}
    hidden: set[int] = set()
    visible: list[ActiveRecord] = []
    for rec in reversed(records):             # later records win
        folded = rec.index in hidden
        hidden.add(rec.index)
        hidden.update(range(rec.first, rec.last + 1))
        if not folded:
            visible.append(rec)

    head: ActiveRecord | None = None
    if native:
        natives = [r for r in visible if r.record["path"] == NATIVE_PATH]
        if natives:
            head = max(natives, key=lambda r: r.index)
            hidden.update(range(0, head.last + 1))
            visible = [r for r in visible if r.index > head.index]

    starts: dict[int, ActiveRecord] = {}
    for rec in visible:                        # later records first: they win a shared start
        starts.setdefault(rec.first, rec)

    out: list = []
    if head is not None:
        out.append({"role": NATIVE_ENTRY_ROLE, "id": head.record["id"],
                    "block": head.record["native"]["block"], "beta": head.record["native"]["beta"]})
    pending: list[tuple[int, ActiveRecord]] = []
    for i, message in enumerate(messages):
        rec = starts.get(i)
        if rec is not None:
            pending.append((len(out), rec))
            out.append(None)                   # filled below, once we know what follows
            continue
        if i in hidden or _is_record_entry(message):
            continue
        out.append(message)
    for pos, rec in pending:
        text = render_summary_text(
            rec.record,
            has_following=pos < len(out) - 1,
            lookup_available=lookup_available,
            replaced_ids=_replaced_ids(messages, rec, by_index) if lookup_available else (),
        )
        out[pos] = {"id": rec.record["id"], "sender": "User", "message": text,
                    SUMMARY_ENTRY_FLAG: True}
    return out
