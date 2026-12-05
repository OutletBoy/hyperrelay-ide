"""
Rebuild Prompt Engine -- Workload Classification
=================================================
Classifies the session workload type based on how the session was initiated.
Used by attribution headers and model routing in later sprints.

Pure logic module -- no I/O, no env vars, no external dependencies.
"""

from __future__ import annotations

from enum import Enum


class WorkloadKind(Enum):
    """Session workload categories."""

    INTERACTIVE = "interactive"          # User-facing IDE session
    BACKGROUND = "background"            # Background task (auto-indexing, etc.)
    NONINTERACTIVE = "noninteractive"    # Headless / CI pipeline session


def classify_workload(
    is_interactive: bool = True,
    is_background: bool = False,
) -> WorkloadKind:
    """Classify the session workload.

    Priority order: background > interactive > noninteractive.
    If *is_background* is ``True``, always returns ``BACKGROUND`` regardless
    of the *is_interactive* flag.
    """
    if is_background:
        return WorkloadKind.BACKGROUND
    if is_interactive:
        return WorkloadKind.INTERACTIVE
    return WorkloadKind.NONINTERACTIVE
