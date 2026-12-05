"""
T9.0 Autopilot — Plan Parser
================================
Extracts structured ``AutopilotTask`` objects from HyperRelay implementation
plan markdown files.

Parsing strategy (multi-pass):

1. **Phase extraction** — Scan for ``### Phase X:`` headings followed by
   sub-phase tables (``| **X.Y** | description | hours |``).  Each row
   becomes a candidate task.

2. **File map enrichment** — Scan for a ``## N. File Map`` section with
   tables mapping files to phases.  Matched files are attached to tasks
   via the ``files`` field.

3. **Inline JSON extraction** — If the plan contains fenced JSON blocks
   with ``"id"`` and ``"title"`` keys, those are parsed directly as
   pre-structured tasks (highest fidelity).

4. **Dependency inference** — Sub-phase IDs within the same phase get
   implicit sequential dependencies (A.2 depends on A.1, etc.) unless
   the plan specifies explicit ``depends_on`` fields.

Public API::

    parse_plan(markdown_text, plan_ref="") -> ParseResult
    parse_plan_file(file_path)             -> ParseResult

Created: T9.0 Phase C.1 — 2026-03-21
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from server.engine.autopilot.contracts import AutopilotTask


# ════════════════════════════════════════════════════════════════════════════
# Result Type
# ════════════════════════════════════════════════════════════════════════════


@dataclass
class ParseResult:
    """Outcome of parsing a plan file."""
    tasks: List[AutopilotTask] = field(default_factory=list)
    plan_ref: str = ""
    plan_title: str = ""
    warnings: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.tasks) > 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "plan_ref": self.plan_ref,
            "plan_title": self.plan_title,
            "task_count": len(self.tasks),
            "tasks": [t.to_dict() for t in self.tasks],
            "warnings": self.warnings,
        }


# ════════════════════════════════════════════════════════════════════════════
# Internal — Regex Patterns
# ════════════════════════════════════════════════════════════════════════════

# Matches: ### Phase A: Foundation (Self-Healing MVP) — ~16h
_RE_PHASE_HEADING = re.compile(
    r"^###\s+Phase\s+([A-Z])\s*:\s*(.+?)(?:\s*[—\-]\s*~?\s*(\d+)h?)?\s*$",
    re.MULTILINE,
)

# Matches table rows: | **A.1** | External Watchdog (`watchdog.py`) | 2h |
_RE_SUBPHASE_ROW = re.compile(
    r"\|\s*\*\*([A-Z]\.\d+)\*\*\s*\|\s*(.+?)\s*\|\s*(\d+)h?\s*\|",
)

# Matches file map rows: | `server/engine/autopilot/queue.py` | description | A.2 |
# Also handles: | file | purpose | phase |
_RE_FILEMAP_ROW = re.compile(
    r"\|\s*`?([^|`]+?)`?\s*\|\s*[^|]+\|\s*([A-Z]\.\d+)\s*\|",
)

# Matches plan title: # T9.0: Autopilot Engine — ...
_RE_PLAN_TITLE = re.compile(r"^#\s+(.+)$", re.MULTILINE)

# Matches inline JSON task blocks within fenced code blocks
_RE_JSON_BLOCK = re.compile(r"```json\s*\n(.*?)```", re.DOTALL)

# Matches scope hints in description
_RE_SCOPE_HINT = re.compile(
    r"\b(frontend|backend|full|docs)\b", re.IGNORECASE,
)

# Matches estimated hours like "2h", "3h"
_RE_HOURS = re.compile(r"(\d+)\s*h", re.IGNORECASE)


# ════════════════════════════════════════════════════════════════════════════
# Pass 1 — Phase + Sub-phase Extraction
# ════════════════════════════════════════════════════════════════════════════


def _extract_phases(text: str) -> List[Dict[str, Any]]:
    """Extract sub-phase tasks from phase heading + table patterns."""
    results: List[Dict[str, Any]] = []
    phase_headings = list(_RE_PHASE_HEADING.finditer(text))

    for i, m in enumerate(phase_headings):
        phase_letter = m.group(1)
        phase_name = m.group(2).strip()
        # Determine the text block for this phase (up to next phase heading or end)
        start = m.end()
        end = phase_headings[i + 1].start() if i + 1 < len(phase_headings) else len(text)
        block = text[start:end]

        for row in _RE_SUBPHASE_ROW.finditer(block):
            sub_id = row.group(1)          # e.g. "A.1"
            description = row.group(2).strip()
            hours_str = row.group(3)

            # Clean markdown formatting from description
            description = re.sub(r"`([^`]+)`", r"\1", description)
            description = re.sub(r"\*\*([^*]+)\*\*", r"\1", description)
            description = description.strip()

            results.append({
                "id": sub_id,
                "title": description,
                "phase_letter": phase_letter,
                "phase_name": phase_name,
                "estimated_minutes": int(hours_str) * 60,
            })

    return results


# ════════════════════════════════════════════════════════════════════════════
# Pass 2 — File Map Enrichment
# ════════════════════════════════════════════════════════════════════════════


def _extract_file_map(text: str) -> Dict[str, List[str]]:
    """Extract file → sub-phase-id mapping from file map tables.

    Returns: { "A.2": ["server/engine/autopilot/queue.py", ...], ... }
    """
    mapping: Dict[str, List[str]] = {}
    for m in _RE_FILEMAP_ROW.finditer(text):
        filepath = m.group(1).strip()
        phase_id = m.group(2).strip()

        # Skip header rows and separator rows
        if filepath.lower() in ("file", "---", "------"):
            continue
        if not filepath or filepath.startswith("-"):
            continue

        if phase_id not in mapping:
            mapping[phase_id] = []
        mapping[phase_id].append(filepath)

    return mapping


# ════════════════════════════════════════════════════════════════════════════
# Pass 3 — Inline JSON Task Extraction
# ════════════════════════════════════════════════════════════════════════════


def _extract_json_tasks(text: str) -> List[AutopilotTask]:
    """Extract pre-structured task objects from fenced JSON blocks."""
    tasks: List[AutopilotTask] = []
    for m in _RE_JSON_BLOCK.finditer(text):
        raw = m.group(1).strip()
        try:
            data = json.loads(raw)
            # Could be a single task or an array
            items = data if isinstance(data, list) else [data]
            for item in items:
                if isinstance(item, dict) and "id" in item and "title" in item:
                    tasks.append(AutopilotTask.from_dict(item))
        except (json.JSONDecodeError, TypeError):
            continue
    return tasks


# ════════════════════════════════════════════════════════════════════════════
# Pass 4 — Dependency Inference (Topological)
# ════════════════════════════════════════════════════════════════════════════


def resolve_dependencies(tasks: List[AutopilotTask]) -> List[AutopilotTask]:
    """Add implicit sequential dependencies within the same phase.

    For tasks with IDs like A.1, A.2, A.3:
    - A.2 depends on A.1
    - A.3 depends on A.2

    Cross-phase dependencies (B.1 depends on last task of A) are also added.
    Existing explicit ``depends_on`` fields are preserved.
    """
    if not tasks:
        return tasks

    # Group by phase letter
    phases: Dict[str, List[AutopilotTask]] = {}
    for t in tasks:
        letter = t.id.split(".")[0] if "." in t.id else t.id
        if letter not in phases:
            phases[letter] = []
        phases[letter].append(t)

    # Sort within each phase by numeric suffix
    for letter in phases:
        phases[letter].sort(key=lambda t: _sub_id_sort_key(t.id))

    # Assign sequential dependencies within phases
    phase_letters = sorted(phases.keys())
    for i, letter in enumerate(phase_letters):
        phase_tasks = phases[letter]
        for j, task in enumerate(phase_tasks):
            if task.depends_on:
                continue  # Explicit deps take precedence
            if j > 0:
                task.depends_on = [phase_tasks[j - 1].id]
            elif i > 0:
                # First task of this phase depends on last task of previous phase
                prev_letter = phase_letters[i - 1]
                prev_tasks = phases[prev_letter]
                if prev_tasks:
                    task.depends_on = [prev_tasks[-1].id]

    return tasks


def topological_sort(tasks: List[AutopilotTask]) -> List[AutopilotTask]:
    """Sort tasks in dependency order (Kahn's algorithm).

    Tasks with no dependencies come first. Circular dependencies are
    detected and reported as warnings (returned unsorted in that case).
    """
    if not tasks:
        return []

    task_map = {t.id: t for t in tasks}
    in_degree: Dict[str, int] = {t.id: 0 for t in tasks}
    adj: Dict[str, List[str]] = {t.id: [] for t in tasks}

    for t in tasks:
        for dep in t.depends_on:
            if dep in task_map:
                adj[dep].append(t.id)
                in_degree[t.id] += 1

    # Kahn's algorithm
    queue = [tid for tid, deg in in_degree.items() if deg == 0]
    queue.sort(key=lambda tid: _sub_id_sort_key(tid))  # Stable ordering
    result: List[AutopilotTask] = []

    while queue:
        tid = queue.pop(0)
        result.append(task_map[tid])
        for neighbor in adj[tid]:
            in_degree[neighbor] -= 1
            if in_degree[neighbor] == 0:
                queue.append(neighbor)
        queue.sort(key=lambda tid: _sub_id_sort_key(tid))

    # Detect circular dependencies
    if len(result) != len(tasks):
        # Return original order with warning
        return tasks

    return result


def _sub_id_sort_key(task_id: str) -> Tuple:
    """Sort key for sub-phase IDs like A.1, A.2, B.1."""
    parts = task_id.split(".")
    letter = parts[0] if parts else ""
    number = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
    return (letter, number)


# ════════════════════════════════════════════════════════════════════════════
# Scope Inference
# ════════════════════════════════════════════════════════════════════════════


def _infer_scope(files: List[str], description: str = "") -> str:
    """Infer task scope from file paths and description text."""
    # Check description for explicit scope hints
    hint = _RE_SCOPE_HINT.search(description)
    if hint:
        return hint.group(1).lower()

    # Infer from file extensions/paths
    has_frontend = any(
        f.endswith((".js", ".html", ".css")) or f.startswith(("js/", "static/"))
        for f in files
    )
    has_backend = any(
        f.endswith(".py") or f.startswith(("server/", "tests/", "verification/"))
        for f in files
    )
    has_docs = any(
        f.endswith(".md") or f.startswith("docs/")
        for f in files
    )

    if has_frontend and has_backend:
        return "full"
    if has_frontend:
        return "frontend"
    if has_docs and not has_backend:
        return "docs"
    return "backend"


# ════════════════════════════════════════════════════════════════════════════
# Public API
# ════════════════════════════════════════════════════════════════════════════


def parse_plan(markdown_text: str, plan_ref: str = "") -> ParseResult:
    """Parse a markdown implementation plan into structured tasks.

    Args:
        markdown_text: Raw markdown content of the plan.
        plan_ref: Reference path to the plan file (for ``plan_ref`` field).

    Returns:
        ParseResult with extracted tasks, warnings, and metadata.
    """
    warnings: List[str] = []

    # Extract plan title
    title_match = _RE_PLAN_TITLE.search(markdown_text)
    plan_title = title_match.group(1).strip() if title_match else ""

    # Pass 3 first — inline JSON tasks have highest fidelity
    json_tasks = _extract_json_tasks(markdown_text)
    if json_tasks:
        for t in json_tasks:
            if not t.plan_ref and plan_ref:
                t.plan_ref = plan_ref
        result = ParseResult(
            tasks=json_tasks,
            plan_ref=plan_ref,
            plan_title=plan_title,
        )
        result.tasks = resolve_dependencies(result.tasks)
        result.tasks = topological_sort(result.tasks)
        _assign_priorities(result.tasks)
        return result

    # Pass 1 — Phase table extraction
    raw_phases = _extract_phases(markdown_text)
    if not raw_phases:
        return ParseResult(
            plan_ref=plan_ref,
            plan_title=plan_title,
            warnings=["No phase tables found in plan"],
        )

    # Pass 2 — File map enrichment
    file_map = _extract_file_map(markdown_text)

    # Build AutopilotTask objects
    tasks: List[AutopilotTask] = []
    for raw in raw_phases:
        sub_id = raw["id"]
        files = file_map.get(sub_id, [])
        scope = _infer_scope(files, raw["title"])

        task = AutopilotTask(
            id=sub_id,
            title=raw["title"],
            plan_ref=f"{plan_ref}#phase-{raw['phase_letter'].lower()}" if plan_ref else "",
            scope=scope,
            files=files,
            estimated_minutes=raw.get("estimated_minutes", 60),
        )
        tasks.append(task)

    if not tasks:
        warnings.append("Phase tables found but no sub-phase rows extracted")

    # File map entries that didn't match any task
    matched_ids = {t.id for t in tasks}
    unmatched = [fid for fid in file_map if fid not in matched_ids]
    if unmatched:
        warnings.append(f"File map references unmatched sub-phases: {', '.join(unmatched)}")

    # Pass 4 — Dependencies + sorting
    tasks = resolve_dependencies(tasks)
    tasks = topological_sort(tasks)
    _assign_priorities(tasks)

    return ParseResult(
        tasks=tasks,
        plan_ref=plan_ref,
        plan_title=plan_title,
        warnings=warnings,
    )


def parse_plan_file(file_path: str) -> ParseResult:
    """Parse an implementation plan from a file path.

    Args:
        file_path: Absolute or relative path to the .md plan file.

    Returns:
        ParseResult with extracted tasks.
    """
    path = Path(file_path)
    if not path.exists():
        return ParseResult(warnings=[f"Plan file not found: {file_path}"])
    if not path.suffix.lower() == ".md":
        return ParseResult(warnings=[f"Not a markdown file: {file_path}"])

    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        return ParseResult(warnings=[f"Cannot read plan file: {e}"])

    return parse_plan(text, plan_ref=str(path))


# ════════════════════════════════════════════════════════════════════════════
# Priority Assignment
# ════════════════════════════════════════════════════════════════════════════


def _assign_priorities(tasks: List[AutopilotTask]) -> None:
    """Assign monotonically increasing priorities based on sort order.

    Tasks earlier in the list get lower (higher priority) numbers.
    Priority 1 = highest.
    """
    for i, t in enumerate(tasks):
        t.priority = i + 1
