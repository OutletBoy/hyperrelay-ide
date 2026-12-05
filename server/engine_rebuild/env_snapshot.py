"""
Rebuild Prompt Engine -- Environment Snapshot
==============================================
Captures runtime environment details and renders them as a formatted text
block for injection into the system prompt.

Design: data gathering (I/O) is separated from text formatting (pure).
``gather_environment`` is the sole I/O entry point; ``format_environment_block``
is a pure function over the resulting ``EnvironmentFacts`` descriptor.

MEMOIZATION (C1-R, clause C4 of the 07-07 cache-aware contract) -- memoized BY
DRIVER, never as a whole struct.  Each field of :class:`EnvironmentFacts` is
classified by what actually changes it, and the cache key IS that driver, so
invalidation happens by construction and there is no event list to maintain:

===============================  ==========================  ==================
Field                            Driver                      Handling
===============================  ==========================  ==================
working_dir                      the project_root argument   pure, per call
additional_dirs                  the argument (session ctx)  pure, per call
is_git_repo                      the workspace root          MEMOIZED, keyed
                                 (the git probe subprocess)  by project_root
platform_name / os_version       nothing, in-process         memoized forever
shell_name                       nothing, in-process         memoized forever
model_marketing_name / model_id  the model argument          NEVER memoized
knowledge_cutoff / is_fast_mode  (mid-session model switch
                                 and fast-mode toggle are
                                 one-click actions here)
===============================  ==========================  ==================

``gather_environment`` itself is deliberately NOT memoized.  A session-keyed
whole-struct memo would freeze the model-identity fields at session start, and
after a mid-session model upgrade the prompt would tell the model it is the old
one -- an identity-confusion defect arriving through a caching optimisation.
C4 is the one clause in the six whose failure mode is correctness, not cost.

KNOWN TRADE-OFF (deliberate, per the 07-07 spec Sec 2.4, which names the
unmemoized probe as the drift risk): running ``git init`` inside an already-open
workspace will not be reflected until the process restarts.  The alternative --
re-probing every turn -- makes ``is_git_repo`` a per-turn value inside the
cached prefix, which is the churn this clause exists to remove.  The caches are
process-lifetime and expose ``cache_clear()`` if a future workspace-lifecycle
event ever needs to invalidate them explicitly.

Dependencies: catalog (get_marketing_name, get_knowledge_cutoff), stdlib only.
"""

from __future__ import annotations

import os
import platform
import subprocess
from dataclasses import dataclass
from functools import lru_cache

from server.engine_rebuild.catalog import get_knowledge_cutoff, get_marketing_name


# ---------------------------------------------------------------------------
# Data descriptor
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class EnvironmentFacts:
    """Immutable snapshot of the runtime environment."""

    working_dir: str
    is_git_repo: bool
    additional_dirs: tuple[str, ...]
    platform_name: str
    shell_name: str
    os_version: str
    model_marketing_name: str
    model_id: str
    knowledge_cutoff: str | None
    is_fast_mode: bool


# ---------------------------------------------------------------------------
# Data gathering (I/O)
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _detect_shell() -> str:
    """Identify the active shell from environment variables.

    Cached for the process's lifetime: nothing in the engine rewrites ``SHELL``
    or ``COMSPEC`` mid-run, so this has no in-process driver.  Call
    ``_detect_shell.cache_clear()`` to re-read (tests do).
    """
    # Unix-like: SHELL env var
    shell_path = os.environ.get("SHELL", "")
    if shell_path:
        return os.path.basename(shell_path)

    # Windows: COMSPEC env var
    comspec = os.environ.get("COMSPEC", "")
    if comspec:
        return os.path.basename(comspec).removesuffix(".exe").removesuffix(".EXE")

    return "unknown"


@lru_cache(maxsize=1)
def _process_platform() -> tuple[str, str]:
    """``(platform_name, os_version)`` -- immutable for the process's lifetime.

    Both are pure ``platform`` module reads with no driver inside a running
    process, so they resolve once rather than once per turn.
    """
    return platform.system().lower(), platform.version()


@lru_cache(maxsize=32)
def _check_git_repo(project_root: str) -> bool:
    """Return True if *project_root* is inside a git work tree.

    Memoized on *project_root* -- the key IS the driver, so a workspace switch
    invalidates by construction rather than by remembering to fire an event.
    This is the expensive call in the whole snapshot (a git subprocess) and the
    only one worth a cache; ``assemble()`` runs once per agent-loop iteration,
    so unmemoized it is one subprocess per iteration for a value that changes
    on workspace switch at most.

    ``maxsize`` bounds the entry count across workspace switches; an eviction
    costs one re-probe and is always correct.
    """
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.returncode == 0 and result.stdout.strip().lower() == "true"
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return False


def gather_environment(
    project_root: str,
    model: str,
    provider: str,  # noqa: ARG001 -- reserved for future provider-specific notes
    is_fast_mode: bool = False,
    additional_dirs: list[str] | None = None,
) -> EnvironmentFacts:
    """Collect runtime environment facts.

    This is the ONLY function in the rebuild engine that performs I/O
    (subprocess call for git check, os/platform queries).  It is called
    by the route handler BEFORE ``compile_prompt()``.

    NOT memoized -- deliberately.  See the module docstring's driver table:
    the per-call arguments (model identity, fast mode, additional dirs) must
    flow through on every call, and only the driver-keyed helpers below cache.
    """
    platform_name, os_version = _process_platform()
    return EnvironmentFacts(
        working_dir=project_root or os.getcwd(),
        is_git_repo=_check_git_repo(project_root),
        additional_dirs=tuple(additional_dirs) if additional_dirs else (),
        platform_name=platform_name,
        shell_name=_detect_shell(),
        os_version=os_version,
        model_marketing_name=get_marketing_name(model),
        model_id=model,
        knowledge_cutoff=get_knowledge_cutoff(model),
        is_fast_mode=is_fast_mode,
    )


# ---------------------------------------------------------------------------
# Text formatting (pure)
# ---------------------------------------------------------------------------

def format_environment_block(facts: EnvironmentFacts) -> str:
    """Render *facts* into a prompt-ready text block.

    Pure function -- no I/O, no side effects.
    """
    lines: list[str] = []

    lines.append(f"Primary working directory: {facts.working_dir}")
    lines.append(f"  Git repository: {'yes' if facts.is_git_repo else 'no'}")

    if facts.additional_dirs:
        lines.append("Additional working directories:")
        for d in facts.additional_dirs:
            lines.append(f"  - {d}")

    lines.append(f"Platform: {facts.platform_name} | Shell: {facts.shell_name}")

    # Windows users need a reminder about shell syntax conventions
    if facts.platform_name == "windows":
        lines.append(
            "  Note: use Unix shell syntax, not Windows "
            "(e.g. forward slashes in paths, /dev/null not NUL)"
        )

    if facts.os_version:
        lines.append(f"OS version: {facts.os_version}")

    lines.append(
        f"Model: {facts.model_marketing_name} ({facts.model_id})"
    )

    if facts.knowledge_cutoff:
        lines.append(f"Knowledge cutoff: {facts.knowledge_cutoff}")

    if facts.is_fast_mode:
        lines.append(
            "Fast mode is active. Output is accelerated but the underlying "
            "model remains the same -- fast mode does not downgrade to a "
            "different or less capable model."
        )

    return "\n".join(lines)
