"""tool_batch.py -- parallel-batch partitioning + bounded gather for tool dispatch.

Spec: docs/superpowers/specs/2026-07-04-tool-loop-mechanics-design.md (R1a).
Pure planning + execution helpers; the agent_runner owns event ordering,
approval pauses, and history construction. Nothing here yields stream events.

INV-1 (BINDING -- do not "simplify" this gate): parallel admission requires
is_concurrency_safe(params) AND is_read_only(params) BOTH True. The second
flag is load-bearing, not belt-and-suspenders: the task-write family
(task_create / task_update / task_stop) declares is_concurrency_safe=True
with is_read_only=False and MUTATES the shared per-session TaskRegistry --
admitting on concurrency-safety alone would let task_create co-run with a
task_get and race the registry, and would let StagingArea writers co-run.
Read-only co-runners cannot stage or mutate shared engine state, so the
double gate removes both race classes by construction.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable

from server.engine_rebuild.stream_events import ToolUseBlock
from server.engine_rebuild.tool_base import BaseTool

__all__ = [
    "PARALLEL_TOOL_CAP_DEFAULT",
    "get_parallel_cap",
    "partition_tool_batches",
    "execute_batch_parallel",
]

_log = logging.getLogger(__name__)

# Default maximum number of tool dispatches awaited concurrently inside one
# parallel batch. Dispatches run their synchronous execute() bodies on the
# asyncio default thread executor, so the cap also bounds worker-thread burst.
PARALLEL_TOOL_CAP_DEFAULT = 8
_CAP_ENV_VAR = "HYPERRELAY_PARALLEL_TOOL_CAP"
_CAP_MIN = 1
_CAP_MAX = 16

# Opt-in console visibility for the batch observability lines emitted by
# execute_batch_parallel (Helper-endorsed 2026-07-04). Parallel execution is
# deliberately byte-identical to serial on every model-visible surface (INV-3),
# so a server-side log line is the ONLY place "the parallel path fired" can be
# observed live. The server process configures no logging handlers (INFO is
# invisible by default); setting HYPERRELAY_PARALLEL_TOOL_LOG=1 before server
# start attaches a stderr handler to THIS module only. Zero effect when unset.
_LOG_ENV_VAR = "HYPERRELAY_PARALLEL_TOOL_LOG"
if os.environ.get(_LOG_ENV_VAR, "").strip().lower() in ("1", "true", "yes", "on"):
    _console_handler = logging.StreamHandler()
    _console_handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    _log.addHandler(_console_handler)
    _log.setLevel(logging.INFO)


def get_parallel_cap() -> int:
    """Resolve the parallel-dispatch cap: env override clamped to [1, 16]."""
    raw = os.environ.get(_CAP_ENV_VAR)
    if raw is None:
        return PARALLEL_TOOL_CAP_DEFAULT
    try:
        value = int(raw)
    except ValueError:
        _log.warning("tool_batch: ignoring non-integer %s=%r", _CAP_ENV_VAR, raw)
        return PARALLEL_TOOL_CAP_DEFAULT
    return max(_CAP_MIN, min(_CAP_MAX, value))


def _is_parallel_admissible(
    tu: ToolUseBlock, registry: dict[str, BaseTool]
) -> bool:
    """INV-1 double gate; any failure or anomaly is conservatively UNSAFE."""
    tool = registry.get(tu.name)
    if tool is None:
        return False  # registry miss -> solo; the dispatcher will surface it
    params = tu.input
    if not isinstance(params, dict):
        return False  # malformed input never co-runs
    try:
        return bool(tool.is_concurrency_safe(params)) and bool(
            tool.is_read_only(params)
        )
    except Exception:
        # A crashing capability flag is an unknown -- treat as unsafe rather
        # than letting a defect widen into a concurrency hazard.
        _log.warning(
            "tool_batch: capability flag raised for tool=%s; treating unsafe",
            tu.name, exc_info=True,
        )
        return False


def partition_tool_batches(
    collected: list[ToolUseBlock], registry: dict[str, BaseTool]
) -> list[list[ToolUseBlock]]:
    """Fold tool_use blocks, in canonical order, into execution batches.

    Maximal runs of ADJACENT parallel-admissible blocks (INV-1) coalesce into
    one batch; every other block becomes a solo batch. Canonical order is
    preserved across and within batches (INV-2 depends on this).
    """
    batches: list[list[ToolUseBlock]] = []
    run: list[ToolUseBlock] = []
    for tu in collected:
        if _is_parallel_admissible(tu, registry):
            run.append(tu)
            continue
        if run:
            batches.append(run)
            run = []
        batches.append([tu])
    if run:
        batches.append(run)
    return batches


async def execute_batch_parallel(
    batch: list[ToolUseBlock],
    dispatch: Callable[[ToolUseBlock], Awaitable[tuple]],
    *,
    cap: int,
) -> list[tuple]:
    """Dispatch every block in *batch* concurrently (bounded by *cap*).

    Returns ``[(tool_use, result_block, log_entry), ...]`` in CANONICAL batch
    order regardless of completion order (INV-2). A dispatcher exception
    propagates -- dispatch_tool_use documents a never-raises contract, so a
    raise here is a contract break the runner converts to its existing
    ``dispatcher_exception`` TurnError.

    Cancellation (user interrupt / generator close) cancels not-yet-started
    dispatches; already-running to_thread bodies finish on their worker
    threads and their results are dropped with the closing generator -- the
    persistence-side dangling-pair backstop composes the "did not run"
    results (spec S5 honest-interrupt semantics).
    """
    semaphore = asyncio.Semaphore(max(_CAP_MIN, cap))
    elapsed_ms: list[int] = []

    async def _bounded(tu: ToolUseBlock) -> tuple:
        async with semaphore:
            started = time.perf_counter()
            block, log = await dispatch(tu)
            elapsed_ms.append(int((time.perf_counter() - started) * 1000))
            return (tu, block, log)

    # Observability (log-only -- INV-3 forbids any SSE/persistence signal):
    # one line when a genuine multi-tool batch starts, one with wall-vs-
    # serial-sum timing when it completes, so "the parallel path fired" (and
    # roughly how much it saved) is confirmable from the server log alone.
    observable = len(batch) > 1
    if observable:
        _log.info(
            "parallel batch: %d concurrency-safe tools [%s] cap=%d",
            len(batch), ", ".join(tu.name for tu in batch), cap,
        )
    wall_started = time.perf_counter()
    # gather preserves input order in its result list, which IS the batch's
    # canonical order; return_exceptions stays False so the first contract
    # break cancels siblings and propagates.
    results = list(await asyncio.gather(*(_bounded(tu) for tu in batch)))
    if observable:
        _log.info(
            "parallel batch done: %d tools wall=%dms serial-sum=%dms",
            len(batch),
            int((time.perf_counter() - wall_started) * 1000),
            sum(elapsed_ms),
        )
    return results
