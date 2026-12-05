"""
T3.3.4 Relay Orchestra — Mission Parser
=========================================
Loads a mission markdown document and extracts structured metadata
into a ``MissionBinding`` object.

Parsing strategy:
  1. Read the file (or accept raw markdown).
  2. Extract ``## Goal`` / ``## Objective`` section as the goal.
  3. Extract ``## Success Criteria`` as a bullet list.
  4. Extract ``## Constraints`` / ``## Scope`` as a bullet list.
  5. Extract ``## Roles`` / ``## Role Hints`` as a bullet list.
  6. Fall back to the first heading + first paragraph if no structured
     sections are found (plain markdown tolerance per the plan).

Public API::

    load_mission(file_path) -> MissionBinding
    parse_mission(markdown, path="") -> MissionBinding

Created: T3.3.4 Slice 01 — 2026-03-21
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import List, Tuple

from server.engine.orchestra.contracts import MissionBinding


# ════════════════════════════════════════════════════════════════════════════
# Regex Patterns
# ════════════════════════════════════════════════════════════════════════════

# Matches ## heading lines (H2)
_RE_H2 = re.compile(r"^##\s+(.+)$", re.MULTILINE)

# Matches bullet list items (- item or * item)
_RE_BULLET = re.compile(r"^\s*[-*]\s+(.+)$", re.MULTILINE)

# Section name aliases (lowercase) → target field
_GOAL_ALIASES = {"goal", "objective", "mission", "purpose"}
_CRITERIA_ALIASES = {"success criteria", "acceptance criteria", "done when", "criteria"}
_CONSTRAINT_ALIASES = {"constraints", "scope", "boundaries", "scope boundaries", "rules"}
_ROLE_ALIASES = {"roles", "role hints", "agents", "team", "worker roles"}


# ════════════════════════════════════════════════════════════════════════════
# Public API
# ════════════════════════════════════════════════════════════════════════════


def load_mission(file_path: str) -> MissionBinding:
    """Load and parse a mission markdown file.

    Returns a MissionBinding with ``is_loaded == False`` if the file
    doesn't exist or can't be read (no exceptions raised).
    """
    path = Path(file_path)
    if not path.exists():
        return MissionBinding(path=file_path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return MissionBinding(path=file_path)
    return parse_mission(text, path=str(path))


def parse_mission(markdown: str, path: str = "") -> MissionBinding:
    """Parse raw mission markdown into a MissionBinding."""
    if not markdown or not markdown.strip():
        return MissionBinding(path=path)

    sections = _extract_sections(markdown)

    goal = _find_section_text(sections, _GOAL_ALIASES)
    criteria = _find_section_bullets(sections, _CRITERIA_ALIASES)
    constraints = _find_section_bullets(sections, _CONSTRAINT_ALIASES)
    role_hints = _find_section_bullets(sections, _ROLE_ALIASES)

    # Fallback: if no structured goal found, use first heading + first paragraph
    if not goal:
        goal = _fallback_goal(markdown)

    return MissionBinding(
        path=path,
        raw_markdown=markdown,
        goal=goal,
        success_criteria=criteria,
        constraints=constraints,
        role_hints=role_hints,
        loaded_at=time.time(),
    )


# ════════════════════════════════════════════════════════════════════════════
# Internal — Section Extraction
# ════════════════════════════════════════════════════════════════════════════


def _extract_sections(text: str) -> List[Tuple[str, str]]:
    """Extract (heading, body) pairs from H2 sections."""
    headings = list(_RE_H2.finditer(text))
    if not headings:
        return []

    sections: List[Tuple[str, str]] = []
    for i, m in enumerate(headings):
        name = m.group(1).strip()
        start = m.end()
        end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
        body = text[start:end].strip()
        sections.append((name, body))

    return sections


def _find_section_text(sections: List[Tuple[str, str]], aliases: set) -> str:
    """Find a section by heading alias and return its full text."""
    for name, body in sections:
        if name.lower().strip().rstrip(":") in aliases:
            # Strip bullet formatting if the body is just bullets
            lines = []
            for line in body.splitlines():
                stripped = line.strip()
                if stripped.startswith(("- ", "* ")):
                    lines.append(stripped[2:])
                elif stripped:
                    lines.append(stripped)
            return "\n".join(lines).strip()
    return ""


def _find_section_bullets(sections: List[Tuple[str, str]], aliases: set) -> List[str]:
    """Find a section by heading alias and extract bullet items."""
    for name, body in sections:
        if name.lower().strip().rstrip(":") in aliases:
            items = []
            for m in _RE_BULLET.finditer(body):
                item = m.group(1).strip()
                if item:
                    items.append(item)
            return items
    return []


def _fallback_goal(text: str) -> str:
    """Extract a goal from the first H1/H2 heading + first paragraph."""
    # Try H1 first
    h1 = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
    if h1:
        return h1.group(1).strip()
    # Try first non-empty paragraph
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith(("#", "-", "*", ">", "|", "```")):
            return stripped
    return ""
