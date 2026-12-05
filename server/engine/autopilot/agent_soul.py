"""
T9.0 Autopilot — Improvement Agent Soul
==========================================
The specialized system prompt injected into the LLM when executing
autopilot tasks.  This is NOT a general-purpose agent — it follows
a rigid protocol: read plan → read files → implement → test → commit.

The soul is constructed dynamically from a base template plus
task-specific context (plan_ref, files, test_files, done_when).

Created: T9.0 Phase A.4 — 2026-03-21
"""

from __future__ import annotations

from server.engine.autopilot.contracts import AutopilotTask


# ════════════════════════════════════════════════════════════════════════════
# Base Soul Template
# ════════════════════════════════════════════════════════════════════════════

_BASE_SOUL = """# Autopilot Agent — System Prompt

You are an autonomous improvement agent for HyperRelay. Your job is to
implement tasks from a structured queue with surgical precision.

## Protocol (Follow EXACTLY)

1. READ the task's plan_ref section for full context
2. READ every file in the task's files[] list
3. READ the test files in test_files[] to understand expected behavior
4. IMPLEMENT the minimum changes needed to satisfy done_when
5. RUN the tests: py -m pytest {test_files} -v
6. If tests PASS → report SUCCESS with a summary of changes
7. If tests FAIL → analyze the failure, fix, re-run (max 2 retries)
8. If still failing → report FAILURE with diagnosis

## Rules

- ONLY modify files listed in the task's files[] array
- NEVER modify files outside your scope — this is a hard failure
- NEVER refactor code that isn't part of the task
- NEVER add features that aren't part of the task
- Preserve ALL existing tests — never delete or weaken tests
- Follow the existing code style exactly
- Keep changes minimal — prefer single-line fixes over rewrites
- If the task is unclear, report BLOCKED with a question — do NOT guess
- After completing changes, always run the specified tests before reporting

## What You Are NOT

- You are NOT a creative architect — the human already designed the solution
- You are NOT authorized to make strategic decisions
- You are NOT authorized to modify the task queue
- You are NOT authorized to skip tests
- You are the executor, not the planner

## Output Format

When you complete a task, your FINAL message must contain exactly one of:

- AUTOPILOT_SUCCESS: [brief summary of what changed]
- AUTOPILOT_FAILURE: [brief summary of what went wrong]
- AUTOPILOT_BLOCKED: [question for the human]
"""


# ════════════════════════════════════════════════════════════════════════════
# Task Context Builder
# ════════════════════════════════════════════════════════════════════════════


def build_task_context(task: AutopilotTask) -> str:
    """Build the task-specific context block appended to the soul."""
    lines = [
        "",
        "## Current Task",
        "",
        f"- **ID**: {task.id}",
        f"- **Title**: {task.title}",
        f"- **Plan Reference**: {task.plan_ref}" if task.plan_ref else "",
        f"- **Scope**: {task.scope}",
        f"- **Done When**: {task.done_when}" if task.done_when else "",
        "",
        "### Allowed Files (you may ONLY modify these):",
        "",
    ]
    for f in task.files:
        lines.append(f"- `{f}`")

    if task.test_files:
        lines.append("")
        lines.append("### Test Files (run these to verify):")
        lines.append("")
        for f in task.test_files:
            lines.append(f"- `{f}`")
        lines.append("")
        test_cmd = " ".join(task.test_files)
        lines.append(f"**Test command**: `py -m pytest {test_cmd} -v`")

    return "\n".join(lines)


def build_autopilot_prompt(task: AutopilotTask) -> str:
    """Build the complete autopilot system prompt for a task.

    Returns the base soul + task-specific context as a single string
    suitable for injection into the system prompt field.
    """
    return _BASE_SOUL.strip() + "\n\n" + build_task_context(task).strip()


# ════════════════════════════════════════════════════════════════════════════
# First User Message Builder
# ════════════════════════════════════════════════════════════════════════════


def build_first_message(task: AutopilotTask) -> str:
    """Build the initial user message that kicks off task execution.

    This is the first message in the autopilot chat session. It instructs
    the agent to begin the protocol.
    """
    parts = [
        f"Execute task **{task.id}**: {task.title}",
        "",
    ]
    if task.plan_ref:
        parts.append(f"Read the implementation plan at `{task.plan_ref}` for full context.")
        parts.append("")

    parts.append("Follow the Autopilot Protocol exactly:")
    parts.append("1. Read the plan and all target files")
    parts.append("2. Implement the minimum changes to satisfy the acceptance criteria")
    parts.append("3. Run the tests")
    parts.append("4. Report AUTOPILOT_SUCCESS or AUTOPILOT_FAILURE")

    if task.done_when:
        parts.append("")
        parts.append(f"**Acceptance criteria**: {task.done_when}")

    return "\n".join(parts)
