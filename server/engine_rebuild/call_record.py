"""call_record.py -- one content-free row per tool call and per model call.

ideaudit part a1 (docs/PLANS/ide-product/2026-11-21-ideaudit-the-ide-records-
every-tool-call-and-is-measured.md, R1-R5). The runner hands every dispatched
call's ``DispatchLogEntry`` here; this module appends ONE JSON line to
``<folder>/tools-<YYYY-MM-DD>.jsonl`` (local date) carrying: time, session
(a 12-hex digest), mode, model, provider, tool, ms, is_error, size (result
characters) and the error reason. A call that never ran (``NOT_RUN_REASONS``)
writes no row; an approval card's pause (``ASKED_REASONS``) is a row the
summary counts as asked, never as a call or an error (fix1 F2).

Part a2 (R6a-R6d): ``turn_handler.stream_turn`` hands every provider call's
end here (``record_model_call``), and ONE line goes to
``<folder>/models-<YYYY-MM-DD>.jsonl``: time, session (the same digest),
mode, model, provider, prompt (chatsize-c's fill reading: the call's true
prompt size, cache included), input as sent, output, cache read, cache
write, stop reason and the names of the tools the call asked for (at most
``TOOL_NAMES_MAX``; a name is kept only when it was one of the tools OFFERED
to the model on that call, MCP tools included, else ``other`` -- fix1 F2).
A figure the call did not give is null,
never 0. No prompt, response or thinking text and no tool input, ever.

>>> A ROW NEVER HOLDS CONTENT. <<< No tool input, no result text, no message
text, no path the tool was given: the row is built from the log entry's
counts and codes and the config's model id, nothing else; ``tool`` and
``reason`` are kept only in a code's shape (``_CODE``), anything else is
written ``other`` (fix1 F3), so a row never carries a path or the person's
words. The code shape alone admits a short key, so a model call's tool
names pass a stricter allow-list: only a name offered on that call is kept
(fix1 F2), and that is what keeps a key out of a models row.

>>> RECORDING NEVER CHANGES A TURN. <<< Every failure (no disk, no folder,
a lock that will not come) is swallowed after ONE warning a process; the
turn goes on byte-identical.

The folder is set once by whoever runs the engine (``configure``): the IDE
server through ``server.workspace.configure`` (``<relay_dir>/records``), an
API seat through ``configure_for_repo(REPO)`` (``<repo>/relay/records``, the
IDE's own folder when it runs from the repo root; fix1 F1). No folder =
nothing is written.
Day files older than ``KEEP_DAYS`` are deleted when a new day's file is first
opened in a process (ADR-138); only ``tools-<date>.jsonl`` and
``models-<date>.jsonl`` names are touched.

Read side: ``py -m server.engine_rebuild.call_record summary --folder <f>
[--days N]`` prints calls, errors, error share, asked, median and
90th-percentile ms and median result size per tool; then per mode: model
calls, calls not read, median prompt, median output and cache share. Guide:
docs/Master-Project-Guide/rebuild/backend/call-record.md.
"""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import hashlib
import json
import logging
import math
import os
import re
import statistics
import sys
import threading
import time
from datetime import date, datetime

from server.engine_rebuild.turn_cancel import STOP_REASON

__all__ = ["configure", "configured_folder", "configure_for_repo", "record_tool_call",
           "build_row", "summarize", "main", "KEEP_DAYS", "NOT_RUN_REASONS",
           "ASKED_REASONS", "OTHER", "record_model_call", "build_model_row",
           "ended_by", "summarize_models", "TOOL_NAMES_MAX"]

_log = logging.getLogger(__name__)

NAME_LIMIT = 200        # the model id and provider stay short fields
KEEP_DAYS = 30          # a day file older than this is deleted (R4)
DAYS_MAX = 365          # the summary's --days range is 1..DAYS_MAX
_LOCK_TRIES = 20        # cross-process lock: never blocks, 20 x 5 ms at most (F6)
_LOCK_WAIT_S = 0.005
SESSION_DIGEST = 12     # hex characters of sha256(session id) a row keeps (F5)
TOOL_NAMES_MAX = 64     # tool names a model-call row keeps (R6a)

#: Reasons whose call never ran: no row is written (F2). Each member has its
#: own test; turn_cancel's Stop reason is imported, never re-spelled.
NOT_RUN_REASONS = frozenset({STOP_REASON})
#: Reasons that mark an approval card's pause: the row is kept (a declined
#: card has no other row) and the summary counts it as asked (F2). The
#: spelling is tool_dispatcher's ``reason="permission_ask_user"``; a test
#: holds the two equal.
ASKED_REASONS = frozenset({"permission_ask_user"})

#: The shape a ``tool`` or ``reason`` must have to be written as given (F3).
_CODE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
OTHER = "other"

#: Our day files -- the kind (tool calls, model calls) and the local date --
#: and the only names the clean-up ever deletes.
_DAY_FILE = re.compile(r"(tools|models)-([0-9]{4}-[0-9]{2}-[0-9]{2})\.jsonl")

_folder: str | None = None
_opened_day: dict[str, str] = {}   # folder -> the day whose file this process opened
_warned = False
_lock = threading.Lock()


def configure(folder) -> None:
    """Set (or clear, with None) the records folder for this process."""
    global _folder
    with _lock:
        _folder = os.fspath(folder) if folder else None


def configured_folder() -> str | None:
    return _folder


def configure_for_repo(repo) -> None:
    """An API seat's folder: ``<repo>/relay/records`` (ignored by git), the
    same folder the IDE writes when it runs from the repo root (F1). Never
    beside ``--out``, so no row lands in a docs folder."""
    configure(os.path.join(os.fspath(repo), "relay", "records"))


def _reset_for_tests() -> None:
    global _folder, _warned
    with _lock:
        _folder = None
        _warned = False
        _opened_day.clear()


# ----------------------------------------------------------------------
# the row (R1)
# ----------------------------------------------------------------------

def _ms(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(number) or number < 0:
        return 0
    return round(number, 2)


def _size(value) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number >= 0 else 0


def _text(value, limit: int) -> str:
    return "" if value is None else str(value)[:limit]


def _code(value) -> str:
    """A tool name or reason as written: empty when none, as given when it is
    a code's shape, else ``other`` -- shape, not trust (F3)."""
    if value is None or value == "":
        return ""
    text = str(value)
    return text if _CODE.fullmatch(text) else OTHER


def _session_digest(session: str) -> str:
    """The row's session: a digest that groups one session's rows while a
    chat title or any words in an id never reach disk (F5)."""
    if not session:
        return ""
    return hashlib.sha256(session.encode("utf-8", "surrogatepass")).hexdigest()[:SESSION_DIGEST]


def _provider(model_config) -> str:
    provider = getattr(model_config, "provider", None)
    if provider is None:
        return ""
    return str(getattr(provider, "value", provider))


def build_row(entry, ctx, config, now: datetime) -> dict:
    """The row for one dispatched call -- counts and codes only (R1).

    ``mode`` is the session's live mode as the permission engine reads it
    (``mode_state.get_mode``: ``code`` when nothing set one); ``model`` is the
    config's model id, else the tool context's; ``provider`` the config's.
    """
    from server.engine_rebuild import mode_state
    session = getattr(ctx, "session_id", "") or ""
    session = session if isinstance(session, str) else str(session)
    model_config = getattr(config, "model_config", None)
    model = getattr(model_config, "model_id", None) or getattr(ctx, "model", None)
    return {
        "time": now.isoformat(timespec="milliseconds"),
        "session": _session_digest(session),
        "mode": mode_state.get_mode(session) if session else "",
        "model": _text(model, NAME_LIMIT),
        "provider": _text(_provider(model_config), NAME_LIMIT),
        "tool": _code(getattr(entry, "tool_name", "")),
        "ms": _ms(getattr(entry, "duration_ms", 0)),
        "is_error": bool(getattr(entry, "is_error", False)),
        "size": _size(getattr(entry, "content_size", 0)),
        "reason": _code(getattr(entry, "error_reason", None)),
    }


# ----------------------------------------------------------------------
# the write (R2) and the clean-up (R4)
# ----------------------------------------------------------------------

@contextlib.contextmanager
def _file_locked(fd: int):
    """Hold a cross-process lock on byte 0 while one whole line goes in, so
    the IDE and an API seat on one folder never interleave a line. Never a
    blocking wait: at most _LOCK_TRIES non-blocking tries _LOCK_WAIT_S apart
    (100 ms), then OSError, which drops the row with the once-a-process
    warning -- a busy lock never stalls a turn (F6)."""
    if os.name == "nt":
        import msvcrt

        def _take():
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

        def _give():
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        def _take():
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def _give():
            fcntl.flock(fd, fcntl.LOCK_UN)
    for attempt in range(_LOCK_TRIES):
        try:
            _take()
            break
        except OSError:
            if attempt == _LOCK_TRIES - 1:
                raise
            time.sleep(_LOCK_WAIT_S)
    try:
        yield
    finally:
        _give()


def _append(folder: str, day: str, line: bytes, kind: str = "tools") -> None:
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "%s-%s.jsonl" % (kind, day))
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o644)
    try:
        with _file_locked(fd):
            view = memoryview(line)
            while view:   # O_APPEND: every write lands at the end
                view = view[os.write(fd, view):]
    finally:
        os.close(fd)


def _prune(folder: str, today: date) -> None:
    """Delete OUR day files older than KEEP_DAYS; a future-dated file (the
    clock moved back) and every other name are never touched."""
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        match = _DAY_FILE.fullmatch(name)
        if match is None:
            continue
        try:
            day = date.fromisoformat(match.group(2))
        except ValueError:
            continue
        if (today - day).days <= KEEP_DAYS:
            continue
        path = os.path.join(folder, name)
        try:
            if os.path.isfile(path) and not os.path.islink(path):
                os.remove(path)
        except OSError:
            pass  # in use or refused: tried again at the next day change


def _warn_once(folder: str, exc: BaseException) -> None:
    global _warned
    if _warned:
        return
    _warned = True
    _log.warning("call record: rows cannot be written to %s (%s: %s); "
                 "turns are unaffected, and this warning is shown once",
                 folder, type(exc).__name__, exc)


def record_tool_call(entry, ctx, config, *, now: datetime | None = None) -> None:
    """Append one row for one dispatched call. Never raises (R2)."""
    folder = _folder
    if folder is None:
        return
    try:
        if _code(getattr(entry, "error_reason", None)) in NOT_RUN_REASONS:
            return  # the call never ran: no row (F2)
        stamp = now or datetime.now().astimezone()
        _write(folder, "tools", stamp, build_row(entry, ctx, config, stamp))
    except Exception as exc:  # the turn never pays for its record (R2)
        _warn_once(folder, exc)


def _write(folder: str, kind: str, stamp: datetime, row: dict) -> None:
    """One whole ASCII line into the day's ``<kind>`` file; the first write of
    a new day in this process runs the clean-up (R4, R6c). It raises; every
    caller swallows."""
    line = json.dumps(row, ensure_ascii=True, allow_nan=False) + "\n"
    day = stamp.strftime("%Y-%m-%d")
    with _lock:
        _append(folder, day, line.encode("ascii"), kind)
        if _opened_day.get(folder) != day:
            _opened_day[folder] = day
            _prune(folder, stamp.date())


# ----------------------------------------------------------------------
# one row per model call (a2: R6a-R6c)
# ----------------------------------------------------------------------

def _count(value) -> int | None:
    """A token figure as written: a whole non-negative number, else null -- a
    figure the call did not give (or gave torn) is never written as 0."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def ended_by(exc: BaseException) -> str:
    """The stop reason of a call that ended on an exception other than a
    TurnError: a Stop cut the pull (GeneratorExit, CancelledError -- not an
    ``Exception``) is ``STOP_REASON``; anything else broke the call."""
    return "error" if isinstance(exc, Exception) else STOP_REASON


def _prompt_size(model_config, usage) -> int | None:
    """chatsize-c's one true reading of the call's prompt (context_fill:
    cache included, per provider); null when the call gave no usable size."""
    from server.engine_rebuild import context_fill
    try:
        reading = context_fill.read_fill(
            getattr(model_config, "provider", None), getattr(model_config, "model_id", ""),
            getattr(usage, "prompt", None), getattr(usage, "cache", None))
    except Exception:                   # noqa: BLE001 - no reading, the row stays
        return None
    return _count(getattr(reading, "tokens", None))


def build_model_row(context, usage, stop_reason, refusal, parts, now: datetime) -> dict:
    """The row for one provider call -- figures and codes only (R6a).

    *usage* is turn_handler's ``_CallUsage`` (the final request's prompt,
    cache receipt and output), *parts* its ``_ReplyParts`` (``carried``: the
    output of keys that carried the reply on; ``tools``: the tool calls the
    call asked for). A refusal stands over an error after it, never over a
    Stop."""
    from server.engine_rebuild import mode_state
    session = getattr(context, "session_id", "") or ""
    session = session if isinstance(session, str) else str(session)
    model_config = getattr(context, "model_config", None)
    cache = getattr(usage, "cache", None)
    output = _count(getattr(usage, "output", None))
    if output is not None:
        output += _count(getattr(parts, "carried", 0)) or 0
    if refusal is not None and stop_reason != STOP_REASON:
        stop_reason = "refusal"
    tools = list(getattr(parts, "tools", None) or ())[:TOOL_NAMES_MAX]
    offered = _offered_names(context)
    return {
        "time": now.isoformat(timespec="milliseconds"),
        "session": _session_digest(session),
        "mode": mode_state.get_mode(session) if session else "",
        "model": _text(getattr(model_config, "model_id", None), NAME_LIMIT),
        "provider": _code(_provider(model_config)),
        "prompt": _prompt_size(model_config, usage),
        "input": _count(getattr(usage, "prompt", None)),
        "output": output,
        "cache_read": _count(getattr(cache, "cache_read_tokens", None)),
        "cache_write": _count(getattr(cache, "cache_written_tokens", None)),
        "stop_reason": _code(stop_reason),
        "tools": [_asked_tool(getattr(tool, "name", None), offered) for tool in tools],
    }


def _offered_names(context) -> frozenset:
    """The tool names offered to the model on this call (MCP tools included:
    they are offered by name). A schema in either shape -- ``name`` or an
    OpenAI-style ``function.name``; anything else offers nothing."""
    names = set()
    for spec in getattr(context, "enabled_tools", None) or ():
        if not isinstance(spec, dict):
            continue
        name = spec.get("name")
        if name is None and isinstance(spec.get("function"), dict):
            name = spec["function"].get("name")
        if isinstance(name, str):
            names.add(name)
    return frozenset(names)


def _asked_tool(name, offered: frozenset) -> str:
    """A model-asked tool name as written: kept only when it was OFFERED on
    this call (and in a code's shape), else ``other`` -- an allow-list, so a
    key or a path the model made up never reaches the row (fix1 F2)."""
    if isinstance(name, str) and name in offered:
        return _code(name)
    return OTHER


def record_model_call(context, usage, stop_reason, refusal, parts, *,
                      now: datetime | None = None) -> None:
    """Append one row for one provider call that ended. Never raises (R6b)."""
    folder = _folder
    if folder is None:
        return
    try:
        stamp = now or datetime.now().astimezone()
        _write(folder, "models", stamp,
               build_model_row(context, usage, stop_reason, refusal, parts, stamp))
    except Exception as exc:  # the turn never pays for its record (R6b)
        _warn_once(folder, exc)


# ----------------------------------------------------------------------
# the summary (R5)
# ----------------------------------------------------------------------

@dataclasses.dataclass
class Summary:
    tools: list[dict]
    files: int
    rows: int
    unreadable: int


def _p90(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.9 * len(ordered)) - 1)]


def _day_files(folder: str, days: int | None, today: date,
               kind: str = "tools") -> list[str]:
    picked = []
    for name in sorted(os.listdir(folder)):
        match = _DAY_FILE.fullmatch(name)
        if match is None or match.group(1) != kind:
            continue
        try:
            day = date.fromisoformat(match.group(2))
        except ValueError:
            continue
        if days is not None and (today - day).days >= days:
            continue
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            picked.append(path)
    return picked


def _records(path: str, key: str):
    """Each line of one day file as a dict, or None for a torn or unparseable
    line (or one without a string *key*) -- streamed, never guessed at."""
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as fh:
        for line in fh:
            row = None
            if line.endswith("\n"):
                with contextlib.suppress(ValueError):
                    row = json.loads(line)
            ok = isinstance(row, dict) and isinstance(row.get(key), str)
            yield row if ok else None


def summarize(folder: str, days: int | None = None,
              today: date | None = None) -> Summary:
    """One streaming pass over the day files; whole lines only -- a torn or
    unparseable line is counted unreadable, never guessed at."""
    today = today or datetime.now().astimezone().date()
    per_tool: dict[str, dict] = {}
    rows = unreadable = 0
    files = _day_files(folder, days, today)
    for path in files:
        for row in _records(path, "tool"):
            if row is None:
                unreadable += 1
                continue
            rows += 1
            reason = row.get("reason") if isinstance(row.get("reason"), str) else ""
            if reason in NOT_RUN_REASONS:
                continue  # a row from before fix1: the call never ran
            slot = per_tool.setdefault(row["tool"], {"ms": [], "size": [], "errors": 0,
                                                     "asked": 0})
            if reason in ASKED_REASONS:
                slot["asked"] += 1  # a card's pause: never a call or an error (F2)
                continue
            slot["ms"].append(_ms(row.get("ms")))
            slot["size"].append(_size(row.get("size")))
            slot["errors"] += 1 if row.get("is_error") is True else 0
    tools = [{
        "tool": name,
        "calls": len(slot["ms"]),
        "errors": slot["errors"],
        "asked": slot["asked"],
        "median_ms": statistics.median(slot["ms"]) if slot["ms"] else None,
        "p90_ms": _p90(slot["ms"]) if slot["ms"] else None,
        "median_size": statistics.median(slot["size"]) if slot["size"] else None,
    } for name, slot in per_tool.items()]
    tools.sort(key=lambda t: (-t["calls"], -t["asked"], t["tool"]))
    return Summary(tools=tools, files=len(files), rows=rows, unreadable=unreadable)


def _table(summary: Summary) -> list[str]:
    width = max([len("tool")] + [len(t["tool"]) for t in summary.tools])
    head = "%-*s  %7s  %7s  %11s  %7s  %10s  %10s  %11s" % (
        width, "tool", "calls", "errors", "error share", "asked", "median ms",
        "p90 ms", "median size")
    lines = [head, "-" * len(head)]
    for t in summary.tools:
        ran = t["calls"] > 0   # a tool only ever asked about has no times yet
        share = "%d%%" % round(100.0 * t["errors"] / t["calls"]) if ran else "-"
        lines.append("%-*s  %7d  %7d  %11s  %7d  %10s  %10s  %11s" % (
            width, t["tool"], t["calls"], t["errors"], share, t["asked"],
            "%.2f" % t["median_ms"] if ran else "-",
            "%.2f" % t["p90_ms"] if ran else "-",
            "%d" % round(t["median_size"]) if ran else "-"))
    lines.append("%d row(s) from %d day file(s)" % (summary.rows, summary.files))
    return lines


@dataclasses.dataclass
class ModelSummary:
    modes: list[dict]
    files: int
    rows: int
    unreadable: int


def summarize_models(folder: str, days: int | None = None,
                     today: date | None = None) -> ModelSummary:
    """Per mode, one streaming pass over the models day files (R6d). A call
    whose prompt is null was "not read": counted, and left out of the medians
    and the cache share. The share is cache read over prompt, summed over the
    read calls that carried a cache receipt."""
    today = today or datetime.now().astimezone().date()
    per_mode: dict[str, dict] = {}
    rows = unreadable = 0
    files = _day_files(folder, days, today, "models")
    for path in files:
        for row in _records(path, "mode"):
            if row is None:
                unreadable += 1
                continue
            rows += 1
            slot = per_mode.setdefault(row["mode"], {
                "calls": 0, "not_read": 0, "prompt": [], "output": [],
                "share_prompt": 0, "share_read": 0})
            slot["calls"] += 1
            prompt = _count(row.get("prompt"))
            if prompt is None:
                slot["not_read"] += 1
                continue
            slot["prompt"].append(prompt)
            output, cached = _count(row.get("output")), _count(row.get("cache_read"))
            if output is not None:
                slot["output"].append(output)
            if cached is not None:
                slot["share_prompt"] += prompt
                slot["share_read"] += cached
    modes = [{
        "mode": mode,
        "calls": slot["calls"],
        "not_read": slot["not_read"],
        "median_prompt": statistics.median(slot["prompt"]) if slot["prompt"] else None,
        "median_output": statistics.median(slot["output"]) if slot["output"] else None,
        "cache_share": (slot["share_read"] / slot["share_prompt"]
                        if slot["share_prompt"] else None),
    } for mode, slot in per_mode.items()]
    modes.sort(key=lambda m: (-m["calls"], m["mode"]))
    return ModelSummary(modes=modes, files=len(files), rows=rows, unreadable=unreadable)


def _model_table(summary: ModelSummary) -> list[str]:
    names = [m["mode"] or "(none)" for m in summary.modes]
    width = max([len("mode")] + [len(n) for n in names])
    head = "%-*s  %7s  %8s  %13s  %13s  %11s" % (
        width, "mode", "calls", "not read", "median prompt", "median output",
        "cache share")
    lines = [head, "-" * len(head)]
    for name, m in zip(names, summary.modes):
        lines.append("%-*s  %7d  %8d  %13s  %13s  %11s" % (
            width, name, m["calls"], m["not_read"],
            "-" if m["median_prompt"] is None else "%d" % round(m["median_prompt"]),
            "-" if m["median_output"] is None else "%d" % round(m["median_output"]),
            "-" if m["cache_share"] is None else "%d%%" % round(100.0 * m["cache_share"])))
    lines.append("%d model call(s) from %d day file(s)" % (summary.rows, summary.files))
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="py -m server.engine_rebuild.call_record",
        description="Read the IDE's tool-call and model-call records.")
    sub = ap.add_subparsers(dest="command", required=True)
    summary = sub.add_parser(
        "summary", help="per tool: calls, errors, asked, ms, size; per mode: model calls")
    summary.add_argument("--folder", required=True,
                         help="the records folder (<relay folder>/records)")
    summary.add_argument("--days", type=int, default=None,
                         help="only the last N days, today included (1-%d)" % DAYS_MAX)
    args = ap.parse_args(argv)
    if args.days is not None and not 1 <= args.days <= DAYS_MAX:
        print("--days must be from 1 to %d (got %d)" % (DAYS_MAX, args.days))
        return 2
    if not os.path.isdir(args.folder):
        print("no such folder: %s" % args.folder)
        return 2
    result = summarize(args.folder, args.days)
    models = summarize_models(args.folder, args.days)
    unreadable = result.unreadable + models.unreadable
    if unreadable:
        note = "%d unreadable line%s skipped (torn or not a record)" % (
            unreadable, "" if unreadable == 1 else "s")
    else:
        note = ""
    if not result.tools and not models.modes:
        print("no records in %s" % args.folder)
    else:
        print("\n".join(_table(result)) if result.tools else "no tool calls recorded")
        print("")
        print("\n".join(_model_table(models)) if models.modes
              else "no model calls recorded")
    if note:
        print(note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
