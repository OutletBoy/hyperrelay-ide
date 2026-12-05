"""bg_words.py -- the words a background task's reader is given.

toolsfirst S3 (bgrun). Moved out of ``bg_tasks.py`` in the review round
(fix-1) so the registry stays under its size limit; behaviour unchanged except
where the fix-1 findings say. Guide: docs/Master-Project-Guide/rebuild/backend/bg-tasks.md.

- ``ReadOut`` -- one ``task_output`` read; ``.words`` is the model's text.
- ``note_words`` -- the end (or lost) note a task leaves in its chat.
- ``state_phrase`` -- "running for 4s", "exited with exit code 0 after 9s", ...
"""
from __future__ import annotations

import dataclasses
from typing import Any, Optional

__all__ = ["ReadOut", "WHO", "note_words", "short", "state_phrase"]


WHO = {"ai": "You stopped it with task_stop.", "person": "The person stopped it.",
       "server shutdown": "It was stopped because the server shut down.",
       "chat deleted": "It was stopped because its chat was deleted."}


def short(command: str, limit: int = 200) -> str:
    one = " ".join(str(command).split())
    return one if len(one) <= limit else one[:limit] + "..."


def state_phrase(state: str, code: Any, by: Optional[str], secs: int) -> str:
    if state == "running":
        return f"running for {secs}s"
    if state == "checking":
        return ("being checked: the server restarted and has not yet found out whether it "
                "still runs; read or stop it again in a moment")
    if state == "exited":
        return f"exited with exit code {code} after {secs}s"
    if state == "stopped":
        who = {"ai": "you", "person": "the person"}.get(by or "", by or "a stop")
        return f"stopped by {who} after {secs}s"
    return "lost when the server restarted"


@dataclasses.dataclass
class ReadOut:
    """One task_output read (``BgTasks.read``); ``words`` is the model's text."""

    task_id: str
    command: str
    text: str = ""
    start: int = 0
    next: int = 0
    skipped: Optional[tuple] = None
    past_end: bool = False
    gone: bool = False
    lost_from: Optional[int] = None
    more: bool = False
    state: str = "running"
    exit_code: Optional[int] = None
    stopped_by: Optional[str] = None
    run_seconds: int = 0
    total: int = 0
    matched: bool = False
    capped: bool = False
    stopped_wait: bool = False
    until: Optional[str] = None
    asked_since: Optional[int] = None
    passed_over: Optional[tuple] = None    # (from, to): bytes skipped to reach the match
    wait_cap: float = 0

    @property
    def words(self) -> str:
        lines = [f"Task {self.task_id}: "
                 f"{state_phrase(self.state, self.exit_code, self.stopped_by, self.run_seconds)}. "
                 f"Command: {short(self.command)}"]
        if self.past_end:
            lines.append(f"since={self.asked_since} was past the end of the output ({self.total} "
                         f"bytes so far); reading from byte {self.total}.")
        if self.skipped:
            a, b = self.skipped
            lines.append(f"Bytes {a} to {b} of the output were dropped (only the first and last "
                         f"part of a long output is kept); reading from byte {b}.")
        if self.passed_over:
            a, b = self.passed_over
            lines.append(f"The pattern {self.until!r} first matched past byte {b}, so this read "
                         f"starts there; bytes {a} to {b} were passed over (read them with "
                         f"since={a}).")
        if self.gone:
            lines.append("The output of this task is gone: its file was deleted. The task "
                         "itself is not affected.")
        if self.lost_from is not None:
            lines.append(f"Output after byte {self.lost_from} could not be saved (the disk is "
                         "full, the file is locked, or it is not writable) and is lost; the task "
                         "runs on.")
        if self.capped:
            lines.append(f"wait_sec was capped at {self.wait_cap:g}s.")
        if self.stopped_wait:
            lines.append("The wait ended early because the person pressed Stop.")
        if self.until and not self.matched:
            where = "so far" if self.state in ("running", "checking") else "in the whole output"
            lines.append(f"The pattern {self.until!r} did not appear after byte "
                         f"{self.asked_since} {where}.")
        lines.append("OUTPUT:\n" + (self.text if self.text else "(no new output)"))
        more = " More output is waiting: read again from there." if self.more else ""
        lines.append(f"Next read: since={self.next}.{more}")
        return "\n".join(lines)


def note_words(task: Any, secs: int, tail_lines: int, tail_chars: int) -> str:
    """The end (or lost) note of *task*; everything the program or the AI
    wrote passes ``model_notes.escape_labels``."""
    from server.engine_rebuild.model_notes import escape_labels
    cmd = escape_labels(short(task.command))
    if task.state == "lost":
        head = (f"Background task {task.id} was lost: the server restarted while it was "
                f"running ({cmd}). " + ("It was still running and has been ended."
                                        if task.orphan_ended else
                                        "It is no longer running; its exit code is unknown."))
    elif task.state == "stopped":
        head = (f"Background task {task.id} was stopped after {secs}s: {cmd}. "
                + WHO.get(task.stopped_by or "", "It was stopped."))
    else:
        head = (f"Background task {task.id} ended: {cmd} exited with exit code "
                f"{task.exit_code} after {secs}s.")
    extra = "".join(f" {n}" for n in task.notes)
    if task.spool is None or task.spool.gone:
        return f"{head}{extra} Its output file was deleted."
    tail = task.spool.last_lines(tail_lines, tail_chars, whole_lines=task.state == "lost")
    if not tail:
        return f"{head}{extra} It printed nothing."
    return f"{head}{extra} Its last lines:\n{escape_labels(tail)}"
