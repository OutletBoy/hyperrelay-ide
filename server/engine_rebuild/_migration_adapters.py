"""
Rebuild Prompt Engine -- Per-Surface Migration Adapters
========================================================
Sibling to ``customization_migration.py``. Each adapter resolves one
surface's legacy source path, reads it, and translates the payload into
a markdown body string that the migrator appends beneath the target
.md stub's frontmatter.

Adapters return None when no legacy source is present; the caller
converts that into a ``source_absent`` skip. Adapters never touch the
target .pinpals/ tree and never write to disk -- they are pure
JSON-to-markdown translators.

Scope (Sprint 1L-gamma):
  Covered: rules, identity, soul, memories. Heartbeat is deferred to
  Sprint 7D (shape requires the pending parser). Learning is migrated
  by a dedicated path at the user tier.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable


# ---------------------------------------------------------------------------
# Adapter result
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AdapterResult:
    """Payload returned by a legacy-source reader.

    ``body`` is the markdown text to append below the stub frontmatter.
    ``source_path`` names the file the data was drawn from -- used in
    skip details and receipts, never re-read.
    """

    body: str
    source_path: Path


# ---------------------------------------------------------------------------
# Common helpers
# ---------------------------------------------------------------------------

def _load_json(path: Path) -> dict | list | None:
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            return json.load(handle)
    except (FileNotFoundError, PermissionError, OSError,
            json.JSONDecodeError, UnicodeDecodeError):
        return None


def _sanitize(text: str) -> str:
    """Collapse whitespace runs and trim; leave newlines alone."""
    if not isinstance(text, str):
        return ""
    lines = [re.sub(r"[ \t]+", " ", line).rstrip() for line in text.splitlines()]
    return "\n".join(lines).strip()


def _bullet_list(items: Iterable[str]) -> str:
    out: list[str] = []
    for item in items:
        s = _sanitize(str(item))
        if s:
            out.append(f"- {s}")
    return "\n".join(out)


def _slugify(text: str, fallback: str) -> str:
    """Lowercase, underscore-separated, filesystem-safe slug."""
    if not isinstance(text, str) or not text.strip():
        return fallback
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower()).strip("_")
    return cleaned[:60] if cleaned else fallback


# ---------------------------------------------------------------------------
# Rules adapter
# ---------------------------------------------------------------------------

def resolve_rules(workspace_root: Path,
                  relay_dir: Path,
                  override: Path | None) -> AdapterResult | None:
    """Read ``relay/user_rules_presets.json`` and render each preset.

    Precedence: explicit override > relay/user_rules_presets.json.
    Customizations.json and relay/config.json are intentionally not read
    here -- the former is the deprecated stub, the latter is the secrets
    file that migration may never touch.
    """
    path = override if override is not None else relay_dir / "user_rules_presets.json"
    if not path.is_file():
        return None
    payload = _load_json(path)
    if not isinstance(payload, list) or not payload:
        return None

    sections: list[str] = []
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        name = _sanitize(str(entry.get("name", "")))
        text = _sanitize(str(entry.get("text", "")))
        if not text:
            continue
        heading = f"## {name}" if name else "## Preset"
        sections.append(f"{heading}\n\n{text}")

    if not sections:
        return None
    return AdapterResult(body="\n\n".join(sections), source_path=path)


# ---------------------------------------------------------------------------
# Identity adapter
# ---------------------------------------------------------------------------

def resolve_identity(workspace_root: Path,
                     override: Path | None) -> AdapterResult | None:
    """Pull identity body from ``.pinpals/identity/PROJECT.md`` (governed).

    This file already carries frontmatter + markdown body; we keep only
    the body portion because the target stub already supplies its own
    frontmatter. Customizations.json.soul.data is ignored when the
    governed markdown file is present (governed-engine-wins precedence).
    """
    path = override if override is not None else workspace_root / ".pinpals" / "identity" / "PROJECT.md"
    if not path.is_file():
        return None
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None

    body = _strip_leading_frontmatter(raw).strip()
    if not body:
        return None
    return AdapterResult(body=body, source_path=path)


def _strip_leading_frontmatter(text: str) -> str:
    """Discard a leading ``---``-fenced YAML block. Safe on absence."""
    lines = text.splitlines()
    idx = 0
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    if idx >= len(lines) or lines[idx].strip() != "---":
        return text.lstrip("\n")
    for end in range(idx + 1, len(lines)):
        if lines[end].strip() == "---":
            return "\n".join(lines[end + 1:]).lstrip("\n")
    return text.lstrip("\n")


# ---------------------------------------------------------------------------
# SOUL adapter
# ---------------------------------------------------------------------------

def resolve_soul(workspace_root: Path,
                 override: Path | None) -> AdapterResult | None:
    """Translate ``.pinpals/soul.json`` into narrative markdown.

    Governed schema (from soul.py): version, project{name,type,...},
    facts[], do_not_repeat[], preferences{}. The stub for 'soul' is the
    SOUL.md file in the β scaffold; identity/PROJECT.md covers the
    project-name surface separately, so soul output focuses on facts,
    preferences, and don't-repeat entries.
    """
    path = override if override is not None else workspace_root / ".pinpals" / "soul.json"
    if not path.is_file():
        return None
    payload = _load_json(path)
    if not isinstance(payload, dict):
        return None

    chunks: list[str] = []

    project = payload.get("project", {}) if isinstance(payload.get("project"), dict) else {}
    summary_bits: list[str] = []
    for key in ("name", "type", "primary_language", "creation_note"):
        value = project.get(key)
        if isinstance(value, str) and value.strip():
            summary_bits.append(f"{key.replace('_', ' ').title()}: {_sanitize(value)}")
    if summary_bits:
        chunks.append("## Project Summary\n\n" + _bullet_list(summary_bits))

    facts = payload.get("facts", [])
    if isinstance(facts, list):
        rendered = _bullet_list(str(f) for f in facts)
        if rendered:
            chunks.append("## Facts\n\n" + rendered)

    dnr = payload.get("do_not_repeat", [])
    if isinstance(dnr, list):
        rendered = _bullet_list(str(f) for f in dnr)
        if rendered:
            chunks.append("## Do Not Repeat\n\n" + rendered)

    prefs = payload.get("preferences", {})
    if isinstance(prefs, dict) and prefs:
        pref_lines = []
        for k, v in prefs.items():
            pref_lines.append(f"{_sanitize(str(k))}: {_sanitize(str(v))}")
        rendered = _bullet_list(pref_lines)
        if rendered:
            chunks.append("## Preferences\n\n" + rendered)

    if not chunks:
        return None
    return AdapterResult(body="\n\n".join(chunks), source_path=path)


# ---------------------------------------------------------------------------
# Memories adapter
# ---------------------------------------------------------------------------

def resolve_memories(workspace_root: Path,
                     override: Path | None) -> AdapterResult | None:
    """Render each governed memory item as a labeled bullet.

    Schema (persistent_memory.py): items[] of {id, text, category,
    source, ...}. We format as:
        - [category] text (id)
    so rollback-reference ids remain greppable.
    """
    path = override if override is not None else workspace_root / ".pinpals" / "memories.json"
    if not path.is_file():
        return None
    payload = _load_json(path)
    if not isinstance(payload, dict):
        return None
    items = payload.get("items", [])
    if not isinstance(items, list) or not items:
        return None

    lines: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        text = _sanitize(str(item.get("text", "")))
        if not text:
            continue
        category = _sanitize(str(item.get("category", ""))) or "uncategorized"
        ident = _sanitize(str(item.get("id", "")))
        suffix = f" ({ident})" if ident else ""
        lines.append(f"- [{category}] {text}{suffix}")

    if not lines:
        return None
    return AdapterResult(body="\n".join(lines), source_path=path)


# ---------------------------------------------------------------------------
# Learning adapter (user-tier only; emits per-item files)
# ---------------------------------------------------------------------------

_LEARNING_SUBDIRS = ("corrections", "patterns", "discoveries")
_DEFAULT_SUBDIR = "discoveries"


@dataclass(frozen=True)
class LearningFile:
    subdir: str            # one of _LEARNING_SUBDIRS
    filename: str          # <iso>_<slug>.md
    body: str              # full file text (frontmatter + content)


@dataclass(frozen=True)
class LearningPlan:
    files: tuple[LearningFile, ...]
    source_path: Path


def resolve_learning(override: Path | None) -> LearningPlan | None:
    """Build a per-item file plan from a legacy ``learning.json``.

    Each item becomes one markdown file under the subdir matching its
    tags or explicit subcategory field. Items with no recognisable
    classifier fall into the 'discoveries' bucket -- learnings with
    unknown origin are still worth keeping, just without a precise
    bucket.
    """
    if override is None:
        return None
    path = override
    if not path.is_file():
        return None
    payload = _load_json(path)
    if not isinstance(payload, dict):
        return None
    items = payload.get("items", [])
    if not isinstance(items, list) or not items:
        return None

    used_names: set[str] = set()
    plan: list[LearningFile] = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        subdir = _classify_learning(item)
        title = _sanitize(str(item.get("title", ""))) or f"item_{idx}"
        text = _sanitize(str(item.get("text", "")))
        if not text:
            continue
        ts = _extract_timestamp(item)
        slug = _slugify(title, fallback=_sanitize(str(item.get("id", ""))) or f"item_{idx}")
        name = _unique_name(f"{ts}_{slug}.md", used_names)
        used_names.add(name)

        tags = item.get("tags", [])
        tag_line = ""
        if isinstance(tags, list) and tags:
            tag_line = "tags: [" + ", ".join(
                _sanitize(str(t)) for t in tags if _sanitize(str(t))
            ) + "]\n"

        body = (
            "---\n"
            f"source_id: {_sanitize(str(item.get('id', '')))}\n"
            f"original_timestamp: {ts}\n"
            f"{tag_line}"
            "schema_version: 1\n"
            "---\n\n"
            f"# {title}\n\n"
            f"{text}\n"
        )
        plan.append(LearningFile(subdir=subdir, filename=name, body=body))

    if not plan:
        return None
    return LearningPlan(files=tuple(plan), source_path=path)


def _classify_learning(item: dict) -> str:
    """Map an item to one of corrections/patterns/discoveries.

    Priority: explicit ``subcategory`` field > tag membership >
    heuristic keyword scan on title > default discoveries bucket.
    """
    explicit = str(item.get("subcategory", "")).strip().lower()
    if explicit in _LEARNING_SUBDIRS:
        return explicit

    tags = item.get("tags", [])
    if isinstance(tags, list):
        tag_set = {str(t).strip().lower() for t in tags if isinstance(t, str)}
        for candidate in _LEARNING_SUBDIRS:
            if candidate in tag_set or candidate[:-1] in tag_set:
                return candidate

    title = str(item.get("title", "")).lower()
    if "correction" in title or "fix" in title or "mistake" in title:
        return "corrections"
    if "pattern" in title or "convention" in title:
        return "patterns"
    return _DEFAULT_SUBDIR


def _extract_timestamp(item: dict) -> str:
    """Return an ISO-8601-safe timestamp for filename + frontmatter.

    Honors created_at / updated_at / timestamp fields. Falls back to
    the current UTC time. The format is filesystem-safe (colons
    replaced with hyphens).
    """
    for key in ("created_at", "created", "timestamp", "updated_at", "updated"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return _fs_safe_ts(value.strip())
    return _fs_safe_ts(datetime.utcnow().isoformat(timespec="seconds") + "Z")


def _fs_safe_ts(raw: str) -> str:
    return re.sub(r"[^0-9A-Za-z_-]", "-", raw)


def _unique_name(candidate: str, taken: set[str]) -> str:
    if candidate not in taken:
        return candidate
    stem, _, ext = candidate.rpartition(".")
    counter = 2
    while True:
        probe = f"{stem}-{counter}.{ext}" if ext else f"{candidate}-{counter}"
        if probe not in taken:
            return probe
        counter += 1


__all__ = [
    "AdapterResult",
    "LearningFile",
    "LearningPlan",
    "resolve_rules",
    "resolve_identity",
    "resolve_soul",
    "resolve_memories",
    "resolve_learning",
]
