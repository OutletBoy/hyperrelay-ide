"""turn_budget.py -- per-turn aggregate tool-result budget (incremental spillover).

Spec: docs/superpowers/specs/2026-07-04-tool-loop-mechanics-design.md sec-3 (INV-4),
as amended by the CQ-N1 finding (2026-07-04 reviews).

Enforcement point: the agent_runner's PROCESS phase, in CANONICAL block order,
via apply_turn_budget() -- one call per result, immediately before the result
is yielded/persisted. It must NOT live inside the dispatch coroutine: gathered
parallel dispatches complete in COMPLETION order, so accounting there makes
WHICH member of a parallel batch spills nondeterministic and breaks the
flag-on/flag-off byte-identity contract (the CQ-N1 defect). The dispatcher
keeps only the deterministic per-result threshold offload.

Enforcement is INCREMENTAL by design: results persist to the ledger the moment
they are yielded, so retroactive replacement (the reference's largest-first
selection) would desynchronize the persisted chat ledger from model-visible
history and break on session resume. Spillover keeps yielded == persisted ==
history by construction. The PROCESS phase is strictly sequential, so the
would_exceed/add pair needs no lock.
"""
from __future__ import annotations

import dataclasses
import logging
import os

from server.engine_rebuild.session_read_tracker import get_default_tracker
# The placeholder's words live with the one result stage (resultorder O4);
# _bucket_size / _offload_placeholder are re-exported for their import sites.
from server.engine_rebuild.result_show import (  # noqa: F401  (re-exports)
    _bucket_size,
    _offload_placeholder,
    placeholder_for,
)

__all__ = [
    "READ_REFUSED",
    "TURN_RESULT_BUDGET_DEFAULT",
    "TurnBudget",
    "apply_turn_budget",
    "get_turn_budget_limit",
]

_log = logging.getLogger(__name__)

# Default per-turn inline character budget across ALL tool results of one
# tool iteration. Sized so a burst of medium results cannot flood a turn
# while any single well-behaved result still fits comfortably.
TURN_RESULT_BUDGET_DEFAULT = 200_000
_BUDGET_ENV_VAR = "HYPERRELAY_TURN_RESULT_BUDGET"

# What the AI sees in place of a read that would push the turn over its limit.
READ_REFUSED = (
    "Not shown and not read: this turn's reads are over the size limit -- "
    "read fewer files or a smaller window."
)


def get_turn_budget_limit() -> int:
    """Resolve the per-turn budget: env override; 0 (or negative) disables."""
    raw = os.environ.get(_BUDGET_ENV_VAR)
    if raw is None:
        return TURN_RESULT_BUDGET_DEFAULT
    try:
        value = int(raw)
    except ValueError:
        _log.warning(
            "turn_budget: ignoring non-integer %s=%r", _BUDGET_ENV_VAR, raw
        )
        return TURN_RESULT_BUDGET_DEFAULT
    return max(0, value)


class TurnBudget:
    """Mutable inline-character accumulator for one tool iteration.

    ``limit_chars <= 0`` disables enforcement (would_exceed is always False)
    while ``add`` keeps counting so telemetry stays truthful either way.
    """

    __slots__ = ("_limit", "_used")

    def __init__(self, limit_chars: int) -> None:
        self._limit = limit_chars
        self._used = 0

    @property
    def used(self) -> int:
        return self._used

    @property
    def limit(self) -> int:
        return self._limit

    def would_exceed(self, n: int) -> bool:
        """True when adding *n* inline chars would push the turn over budget."""
        if self._limit <= 0:
            return False
        return self._used + n > self._limit

    def add(self, n: int) -> None:
        """Record *n* chars as landed inline this turn."""
        self._used += n


def apply_turn_budget(
    block,
    *,
    session_id: str,
    tool,
    storage,
    budget: TurnBudget,
    offload_ok: bool = True,
):
    """Canonical-order aggregate enforcement (the CQ-N1 fix).

    Called by the runner's PROCESS phase once per result, in canonical block
    order, immediately before the block is yielded/persisted -- the SAME code
    point for serial and parallel execution, so which member of a turn spills
    is identical flag-on vs flag-off by construction.

    A result is offload-eligible only when a store and the tool handle exist,
    the tool permits offload, the result is not an error, it was not already
    offloaded by the dispatcher's per-result threshold (storage_ref is None),
    and the caller marked it offload_ok (the runner passes False for
    synthesized bodies -- user answers, deny/steer/interrupt compositions --
    which are instructions to the model, never bulk tool output). Ineligible
    or under-budget results pass through unchanged -- except a read (a call
    that recorded a file read, which is never offloaded): over the budget it
    becomes the plain READ_REFUSED error and its read is forgotten (readfresh
    R2). Either way the block's FINAL inline length is added to the budget
    (truthful telemetry).
    """
    content = block.content
    eligible = (
        offload_ok
        and storage is not None
        and tool is not None
        and getattr(tool, "allow_offload", False)
        and not block.is_error
        and block.storage_ref is None
    )
    if (
        not eligible
        and not block.is_error
        and budget.would_exceed(len(content))
        and get_default_tracker().forget_call(session_id or "", block.tool_use_id)
    ):
        # readfresh R2: a read that stays out of the offload (it counts as
        # seen only when shown whole) but would push the turn over its limit
        # is not shown, and the read it recorded is forgotten (forget_call
        # answers True only for a call that recorded a read, so the rule
        # follows what the call did, never the tool's name).
        block = dataclasses.replace(block, content=READ_REFUSED, is_error=True)
    elif eligible and budget.would_exceed(len(content)):
        try:
            ref = storage.store_result(
                session_id=session_id,
                tool_use_id=block.tool_use_id,
                content=content,
            )
            block = dataclasses.replace(
                block,
                content=placeholder_for(ref, content),  # the same handle and true words
                storage_ref=ref,
            )
        except Exception as exc:
            _log.warning(
                "turn_budget: aggregate offload failed tool_use=%s err=%r",
                block.tool_use_id, exc,
            )
            # Fall through with the inline content; it still counts below.
    budget.add(len(block.content))
    return block
