"""staging_flush.py -- flush staged file writes before any tool that can observe disk.

Plan: docs/PLANS/ide-product/2026-11-18-editchain-b-a-file-written-is-there-for-the-next-command.md

Holds ``_commit_staged`` (moved from ``agent_runner.py`` and re-exported there
under its old name), ``is_flush_point(tool, params, next_tool, next_params)``,
``fresh_context(tool_ctx)`` and ``flush_staged(tool_ctx)``.

Why a capability on ``BaseTool`` instead of a list of tool names (F1 / F2):
    A consecutive run of file-staging tools (``file_write``, ``file_edit``,
    ``file_delete``) still commits together as one atomic batch; the moment the
    next tool in the reply does NOT declare ``stages_writes(params) == True``
    (or there is no next tool), staged ops flush before the current file tool's
    result is sent. Any new tool, add-on, subagent or MCP tool inherits the
    default ``False`` and sees what earlier file tools wrote by construction.
"""
from __future__ import annotations

import dataclasses
import logging
import os
from pathlib import Path
from typing import Any

from server.engine_rebuild.confinement.gate import ConfinementRefusal
from server.pathguard import is_within_lexical
from server.engine_rebuild.session_read_tracker import note_unwritten
from server.engine_rebuild.staging import StagingArea, StagingCommitError
from server.engine_rebuild.stream_events import TurnError
from server.engine_rebuild.tool_base import BaseTool, ToolContext

__all__ = [
    "COMMIT_FAILURE_CODES",
    "_commit_staged",
    "_compose_confinement_refusal",
    "_compose_staging_commit_failure",
    "default_tool_lookup",
    "flush_staged",
    "fresh_context",
    "is_flush_point",
]

_log = logging.getLogger(__name__)

#: The codes of the TurnErrors ``_commit_staged`` returns (stream_parts.error_answer).
COMMIT_FAILURE_CODES = ("confinement_refused", "staging_commit_failed")

_DEFAULT_TOOLS: dict[str, BaseTool] | None = None


def _compose_staging_commit_failure(exc: StagingCommitError) -> str:
    """Compose the staging_commit_failed TurnError message.

    Behavioral intent: inform the model that the batch of file changes could
    not be atomically applied, surface the specific path that broke the
    commit and the underlying exception for diagnosis or retry, and state
    whether on-disk state was rolled back so the model knows what it is
    recovering from.
    """
    rollback_note = (
        "Rollback succeeded; on-disk contents now match the state observed "
        "at the start of this tool batch."
        if exc.rolled_back
        else "The on-disk file state may be partially mutated relative to "
             "what was visible before this batch began. Because rollback "
             "did not complete, any file referenced by subsequent tool "
             "calls should be re-read so the model has an accurate view "
             "before issuing additional writes."
    )
    return (
        f"The atomic commit phase of this tool batch could not finalize "
        f"the change to {exc.failed_path}; the underlying error was "
        f"{exc.cause!r}. {rollback_note}"
    )


def _compose_confinement_refusal(exc: ConfinementRefusal) -> str:
    """Compose the confinement_refused TurnError message (T1-c do-time gate).

    Behavioral intent: tell the model that the batch was refused by the
    confinement floor at the pre-syscall seam, name the offending path and the
    reason, and make clear that NOTHING was written -- the refusal aborts before
    any target is mutated, so there is no partial state to recover from.
    """
    return (
        f"This tool batch was refused by the confinement floor before any file "
        f"was written: {exc.reason} (path: {exc.path}). No on-disk state was "
        f"changed. A secret/credential path cannot be written; adjust the batch "
        f"to target a non-secret location."
    )


def _shown_name(path: Path, working_dir: Any) -> str:
    """*path* as the person knows it: relative inside the working folder, else in full."""
    if working_dir is None or not is_within_lexical(working_dir, path):
        return str(path)  # outside the working folder, another drive, or none
    try:
        return os.path.relpath(path, str(working_dir))
    except (ValueError, TypeError):
        return str(path)


def _compose_base_changed(dropped: tuple, working_dir: Any, others_written: bool = False) -> str:
    """Compose the words the AI and the person get for files the commit left alone.

    commitfresh C3: one plain line per file -- the person saved (or removed)
    it while the AI was working, so the AI's change was not written and the
    AI must read the file again before changing it. When other files of the
    same commit landed, a last line says so (the turn-end head reads as if
    nothing was written).
    """
    lines = []
    for path in dropped:
        how = ("was changed while I was working (you saved it)" if os.path.lexists(path)
               else "was deleted while I was working (you removed it)")
        lines.append(f"{_shown_name(Path(path), working_dir)} {how} -- "
                     f"I did not write my change; read it again first.")
    if others_written:
        lines.append("My other file changes were written.")
    return "\n".join(lines)


def _commit_staged(tool_ctx: ToolContext) -> TurnError | None:
    """Write the batch's staged file operations to disk (atomically); the
    ``TurnError`` that ends the turn when the commit is refused or fails, or
    when it left a file alone because the person changed it meanwhile
    (commitfresh: the other files landed)."""
    staging = getattr(tool_ctx, "staging_area", None)
    if staging is None or len(staging) == 0:
        return None
    try:
        written = staging.commit()
    except ConfinementRefusal as exc:
        # T1-c do-time gate: a secret-path op was refused pre-syscall. Nothing
        # was written; a non-retriable turn error, never a runner crash.
        return TurnError(code="confinement_refused",
                         message=_compose_confinement_refusal(exc), retriable=False)
    except StagingCommitError as exc:
        return TurnError(code="staging_commit_failed",
                         message=_compose_staging_commit_failure(exc), retriable=False)
    dropped = tuple(getattr(staging, "dropped_paths", ()) or ())
    if not dropped:
        return None
    reads = getattr(tool_ctx, "recently_read_paths", None)
    for path in dropped:
        note_unwritten(reads, str(path))
    return TurnError(code="staging_commit_failed",
                     message=_compose_base_changed(dropped, tool_ctx.working_dir, bool(written)),
                     retriable=False)


def _stages_writes(tool: BaseTool | None, params: Any) -> bool:
    """Safe capability read: unknown tool, non-dict params, or raising hook -> False."""
    if tool is None or not isinstance(params, dict):
        return False
    try:
        return bool(tool.stages_writes(params))
    except Exception:
        _log.warning(
            "staging_flush: stages_writes raised for tool=%s; treating as disk observer",
            getattr(tool, "name", tool), exc_info=True,
        )
        return False


def is_flush_point(
    tool: BaseTool | None,
    params: Any,
    next_tool: BaseTool | None,
    next_params: Any = None,
) -> bool:
    """True when *tool* stages writes and the next step may observe the disk.

    When *next_tool* is None (either the last tool of the reply or an unknown /
    add-on tool absent from the registry), ``_stages_writes`` answers False, so
    *tool*'s staged writes flush before its result is sent.
    """
    return _stages_writes(tool, params) and not _stages_writes(next_tool, next_params)


def fresh_context(tool_ctx: ToolContext) -> ToolContext:
    """Return *tool_ctx* with a fresh ``StagingArea`` rooted at ``working_dir``.

    ``StagingArea`` seals after ``commit()``, so subsequent tools in the same
    reply (via late-bound ``_dispatch_one``) and subsequent model turns need a
    new unsealed instance. When no ``staging_area`` is attached, returns
    *tool_ctx* unchanged.
    """
    staging = getattr(tool_ctx, "staging_area", None)
    if staging is None:
        return tool_ctx
    return dataclasses.replace(
        tool_ctx,
        staging_area=StagingArea(tool_ctx.working_dir),
    )


def flush_staged(
    tool_ctx: ToolContext,
    commit_fn: Any = None,
) -> tuple[ToolContext, TurnError | None]:
    """Commit staged ops if any; return ``(next_tool_ctx, error)``.

    A sealed area is replaced by a fresh one (nothing is written).
    An empty or missing staging area writes nothing and allocates no new area.
    A successful non-empty commit seals the current area and returns a
    ``fresh_context(tool_ctx)`` carrying a new unsealed ``StagingArea``.
    """
    staging = getattr(tool_ctx, "staging_area", None)
    if staging is not None and staging.is_sealed():
        # Sealed elsewhere (a rollback, or a shared area another runner committed):
        # heal here, as the old reply-end swap did, so later writes never hit a sealed area.
        return fresh_context(tool_ctx), None
    if staging is None or len(staging) == 0:
        return tool_ctx, None
    run_commit = _commit_staged if commit_fn is None else commit_fn
    err = run_commit(tool_ctx)
    if err is not None:
        return tool_ctx, err
    return fresh_context(tool_ctx), None


def default_tool_lookup() -> dict[str, BaseTool]:
    """Fallback tool lookup when ``run_agent_session`` is called with ``registry=None``.

    Production routes pass the session ``registry`` explicitly; callers and unit
    harnesses that omit ``registry`` still get accurate ``stages_writes`` reads
    for built-in tools so consecutive file writes stay one batch.
    """
    global _DEFAULT_TOOLS
    if _DEFAULT_TOOLS is None:
        from server.engine_rebuild import tools as _tools_pkg

        built: dict[str, BaseTool] = {}
        for cls_name in _tools_pkg.__all__:
            if cls_name == "StructuredOutputTool":
                continue
            inst = getattr(_tools_pkg, cls_name)()
            built[inst.name] = inst
        _DEFAULT_TOOLS = built
    return _DEFAULT_TOOLS
