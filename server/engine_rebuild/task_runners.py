"""task_runners.py -- what runs a task: the agent-task stub, a background shell run.

toolsfirst S3 (bgrun). Plan: docs/PLANS/ide-product/2026-12-02-toolsfirst-the-ides-tools-work-like-claude-codes.md
("S3 bgrun"). Guide: docs/Master-Project-Guide/rebuild/backend/bg-tasks.md.

- ``stub_agent_runner`` -- the SB-2.4 agent-task runner slot, moved here
  unchanged from ``server/routes/engine_rebuild_stream.py`` (that file sits at
  its size limit). ``task_create`` stays hidden until the real runner ships.
- ``wire_session`` -- what the stream route does once per answer:
  the session's agent-task runner, and the todo reminder (``work_store``).
- ``start_shell_task`` -- ``bash`` / ``powershell`` with ``run_in_background``:
  the chat the answer is bound to, the start (``bg_tasks``), the words.
"""
from __future__ import annotations

import logging

from server.engine_rebuild import answer_chats, bg_tasks, task_manager
from server.engine_rebuild.tool_base import ToolContext, ToolResult

_log = logging.getLogger(__name__)

__all__ = ["background_sentence", "background_property", "scratch_sentence",
           "start_shell_task", "stub_agent_runner", "wire_session"]


def stub_agent_runner(prompt, model, agent_id, append_output, should_cancel):
    """SB-2.4 Slice B: the task runner slot, so ``task_create`` succeeds end to
    end. Full background agent-loop execution is its own sprint; until then
    this stub reports the honest gap (the handle is valid, the task goes to
    DONE, task_get / task_list / task_output / task_stop all work on it)."""
    del prompt, model, agent_id, should_cancel  # honest unused -- stub
    append_output(
        "Background task runner is wired but full agent-loop execution "
        "is not yet integrated. The task_create / task_get / task_list / "
        "task_stop surface is reachable end-to-end; the task body itself "
        "will be a no-op until the live agent-loop runner lands."
    )


def wire_session(session_id, chat_filename, chats_dir) -> None:
    """Once per answer: the session's agent-task runner, the chat the answer
    belongs to (``answer_chats``, sbsfix-a: an answer that takes no hold --
    Regenerate, Edit, Resume -- still has its chat for background runs), and
    one note naming the chat's open todo items when they changed since the
    last reminder. Never raises."""
    task_manager.get_session_registry(session_id).register_runner(stub_agent_runner)
    answer_chats.note(session_id, chats_dir, chat_filename)
    if chats_dir and chat_filename:
        from server.engine_rebuild import work_store
        work_store.remind_open_todos(chats_dir, chat_filename)


# ---------------------------------------------------------------- background shell runs

def background_property() -> dict:
    """The ``run_in_background`` input property bash and PowerShell declare."""
    return {
        "type": "boolean",
        "description": ("Start the command and return a task id at once, for a dev server, "
                        "a watcher or a long build. Default false."),
    }


def background_sentence() -> str:
    """The shell descriptions' sentence on background runs (ASCII, model-facing)."""
    return ("Set run_in_background to start a command that keeps running in the background "
            "(a dev server, a watcher, a long build): the call returns a task id at once, you "
            "are told when it ends, task_output reads its output (since, wait_sec, until), "
            "task_list lists this chat's tasks and task_stop ends it with every process it "
            "started. Say in its description that it keeps running in the background. Its "
            "changes to files are not recorded, so they cannot be undone from the chat.")


def scratch_sentence() -> str:
    """The shell descriptions' sentence on where output goes (sbsfix-a C;
    ASCII, model-facing). A write outside the project is asked about or
    refused, so a log written to /tmp stops a dev-server task that a log
    inside the project would not."""
    return ("Keep logs and scratch output inside the project, never /tmp or another folder "
            "outside it; output you do not need can go to the null device (/dev/null in "
            "bash, $null in PowerShell).")


def _no_chat() -> ToolResult:
    return ToolResult(content=("A background run belongs to this answer's chat, and no chat is "
                               "bound to it, so nothing was started. Run the command without "
                               "run_in_background instead."), is_error=True)


def start_shell_task(ctx: ToolContext, params: dict, argv: list, *, shell: str,
                     inside_kill=None, env=None) -> ToolResult:
    """Start *argv* (the shell's own argv for ``params['command']``) as a
    background task of the chat the answer is bound to; the result the AI
    reads. Same permission wall as the plain call: the dispatcher asked before
    ``execute`` ran. No shell undo is recorded (the plan's 12:2x ruling).

    *inside_kill* is bash's alone: bash on Windows runs inside WSL, whose
    Linux process ids the Windows tree kill cannot reach, so it passes the
    in-WSL group kill. PowerShell runs natively; ending its Windows process
    tree reaches every process it started, so it passes none, as its plain
    (foreground) path does."""
    ref = bg_tasks.chat_of_session(ctx.session_id)    # the chat's uuid + chats folder
    if ref is None:
        return _no_chat()
    reg = bg_tasks.instance()
    if reg is None:
        return ToolResult(content=("Background runs need the project's relay folder, which is "
                                   "not set, so nothing was started."), is_error=True)
    command = params["command"]
    try:
        tid, replayed = reg.start(chat=ref, argv=argv, command=command,
                                  cwd=ctx.working_dir, env=env, inside_kill=inside_kill,
                                  shell=shell, tool_use_id=ctx.tool_use_id or "",
                                  description=str(params.get("description") or ""))
    except bg_tasks.BgRefused as exc:
        return ToolResult(content=str(exc), is_error=True)
    again = (" This call was already started, so no second task was made."
             if replayed else "")
    return ToolResult(content=(
        f"Started background task {tid}: it keeps running after this call, and you are told "
        f"when it ends.{again} Read its output with task_output (task_id \"{tid}\"; since to "
        "read on from a cursor, wait_sec to wait for it to end, until to wait for a line). "
        "List this chat's tasks with task_list; end it and every process it started with "
        "task_stop. Its changes to files are not recorded, so they cannot be undone from the "
        "chat."))
