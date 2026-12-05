from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import yaml

from server.core.locks import FileLockManager
from server.engine.learning_store import resolve_learning_path
from server.engine.persistent_memory import resolve_memories_path
from server.engine.soul import SoulLoader
from server.engine.storage_paths import pinpals_dir

from .frontmatter import normalize_text
from .paths import resolve_user_home
from .profile_binding import DEFAULT_IDENTITY_PROFILE_ID
from .registry import load_profile_registry

_MEMORY_SECTION_TITLES: Mapping[str, str] = {
    "user_preference": "User Preferences",
    "project_fact": "Project Facts",
    "workflow": "Workflows",
    "constraint": "Constraints",
}
_LEARNING_INDEX_FILENAME = "LEARNING-INDEX.md"
_DEFAULT_LEARNING_TOPIC = "general"


@dataclass(frozen=True)
class LegacySourcePreview:
    source_name: str
    storage_path: str
    backup_path: str
    exists: bool
    status: str
    location_type: str
    item_count: int
    error: Optional[str] = None


@dataclass(frozen=True)
class MigrationTargetPreview:
    target_name: str
    absolute_path: str
    relative_path: str
    source_names: Tuple[str, ...]
    markdown_text: str


@dataclass(frozen=True)
class LegacyMigrationPreview:
    project_root: str
    relay_dir: str
    profile_id: str
    sources: Tuple[LegacySourcePreview, ...]
    targets: Tuple[MigrationTargetPreview, ...]
    warnings: Tuple[str, ...]

    def to_report(self) -> Dict[str, Any]:
        return {
            "project_root": self.project_root,
            "relay_dir": self.relay_dir,
            "profile_id": self.profile_id,
            "sources": [
                {
                    "source_name": source.source_name,
                    "storage_path": source.storage_path,
                    "backup_path": source.backup_path,
                    "exists": source.exists,
                    "status": source.status,
                    "location_type": source.location_type,
                    "item_count": source.item_count,
                    "error": source.error,
                }
                for source in self.sources
            ],
            "targets": [
                {
                    "target_name": target.target_name,
                    "absolute_path": target.absolute_path,
                    "relative_path": target.relative_path,
                    "source_names": list(target.source_names),
                    "markdown_text": target.markdown_text,
                }
                for target in self.targets
            ],
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class LegacyMigrationApplyResult:
    backups_created: Tuple[str, ...]
    targets_written: Tuple[str, ...]


def build_legacy_migration_preview(
    *,
    project_root: str,
    relay_dir: str,
    profile_id: str = DEFAULT_IDENTITY_PROFILE_ID,
    user_home: Optional[str] = None,
    project_id: Optional[str] = None,
    preview_timestamp: Optional[str] = None,
) -> LegacyMigrationPreview:
    resolved_project_root = str(Path(project_root).resolve())
    resolved_relay_dir = str(Path(relay_dir).resolve())
    resolved_user_home = resolve_user_home(user_home)
    fallback_timestamp = preview_timestamp or _utc_now_iso()

    soul_loader = SoulLoader(resolved_project_root)
    memories_path, memories_location = resolve_memories_path(
        resolved_project_root,
        resolved_relay_dir,
        project_id,
    )
    learning_path, learning_location = resolve_learning_path(
        resolved_project_root,
        resolved_relay_dir,
        project_id,
    )

    source_states = {
        "soul": _load_json_source(
            source_name="soul",
            storage_path=soul_loader.soul_path,
            location_type=_classify_soul_location(soul_loader.soul_path),
        ),
        "memories": _load_json_source(
            source_name="memories",
            storage_path=Path(memories_path),
            location_type=memories_location,
        ),
        "learning": _load_json_source(
            source_name="learning",
            storage_path=Path(learning_path),
            location_type=learning_location,
        ),
    }

    warnings = _build_warnings(source_states)
    sources = tuple(source_states[name]["preview"] for name in ("soul", "memories", "learning"))
    source_timestamps = {
        name: _resolve_source_timestamp(
            source_states[name].get("payload"),
            Path(source_states[name]["preview"].storage_path),
            fallback_timestamp,
        )
        for name in ("soul", "memories", "learning")
    }

    project_targets = _build_project_targets(
        project_root=resolved_project_root,
        user_home=resolved_user_home,
        soul_payload=source_states["soul"].get("payload"),
        timestamp=source_timestamps["soul"],
    )
    profile_targets = _build_profile_targets(
        project_root=resolved_project_root,
        user_home=resolved_user_home,
        profile_id=profile_id,
        soul_payload=source_states["soul"].get("payload"),
        memories_payload=source_states["memories"].get("payload"),
        soul_timestamp=source_timestamps["soul"],
        memory_timestamp=source_timestamps["memories"],
    )
    learning_targets = _build_learning_targets(
        project_root=resolved_project_root,
        user_home=resolved_user_home,
        learning_payload=source_states["learning"].get("payload"),
        timestamp=source_timestamps["learning"],
    )

    targets = tuple(project_targets + profile_targets + learning_targets)
    return LegacyMigrationPreview(
        project_root=resolved_project_root,
        relay_dir=resolved_relay_dir,
        profile_id=profile_id,
        sources=sources,
        targets=targets,
        warnings=tuple(warnings),
    )


def apply_legacy_migration_preview(preview: LegacyMigrationPreview) -> LegacyMigrationApplyResult:
    backups_created: List[str] = []
    targets_written: List[str] = []

    for source in preview.sources:
        if not source.exists:
            continue
        backup_path = Path(source.backup_path)
        source_path = Path(source.storage_path)
        if backup_path.exists():
            continue
        with FileLockManager.lock(str(source_path)):
            if not backup_path.exists() and source_path.exists():
                backup_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(source_path), str(backup_path))
                backups_created.append(str(backup_path.resolve()))

    for target in preview.targets:
        target_path = Path(target.absolute_path)
        _atomic_write_text(target_path, target.markdown_text)
        targets_written.append(str(target_path.resolve()))

    return LegacyMigrationApplyResult(
        backups_created=tuple(backups_created),
        targets_written=tuple(targets_written),
    )


def format_migration_preview(preview: LegacyMigrationPreview) -> str:
    lines = [
        "Legacy Migration Preview",
        f"Project Root: {preview.project_root}",
        f"Relay Dir: {preview.relay_dir}",
        f"Profile ID: {preview.profile_id}",
        "",
        "Sources:",
    ]
    for source in preview.sources:
        lines.append(
            f"- {source.source_name}: status={source.status} exists={source.exists} items={source.item_count}"
        )
        lines.append(f"  source: {source.storage_path}")
        lines.append(f"  backup: {source.backup_path}")
        if source.error:
            lines.append(f"  error: {source.error}")
    if preview.warnings:
        lines.append("")
        lines.append("Warnings:")
        for warning in preview.warnings:
            lines.append(f"- {warning}")
    lines.append("")
    lines.append("Targets:")
    for target in preview.targets:
        lines.append(f"- {target.target_name}: {target.relative_path}")
        lines.append("```markdown")
        lines.append(target.markdown_text.rstrip())
        lines.append("```")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _build_project_targets(
    *,
    project_root: str,
    user_home: Path,
    soul_payload: Optional[Mapping[str, Any]],
    timestamp: str,
) -> List[MigrationTargetPreview]:
    identity_root = _canonical_project_identity_root(project_root)
    target_path = identity_root / "PROJECT.md"
    project_payload = soul_payload.get("project") if isinstance(soul_payload, Mapping) else {}
    project_payload = project_payload if isinstance(project_payload, Mapping) else {}
    facts = _coerce_string_list(soul_payload.get("facts") if isinstance(soul_payload, Mapping) else ())

    lines = ["# Project Context", ""]
    if project_payload:
        lines.append("## Overview")
        name = str(project_payload.get("name") or "Unknown Project").strip()
        project_type = str(project_payload.get("type") or "Unknown Type").strip()
        lines.append(f"- Name: {name}")
        lines.append(f"- Type: {project_type}")
        primary_language = str(project_payload.get("primary_language") or "").strip()
        if primary_language:
            lines.append(f"- Primary Language: {primary_language}")
        frameworks = _coerce_string_list(project_payload.get("frameworks") or ())
        if frameworks:
            lines.append(f"- Frameworks: {', '.join(frameworks)}")
        lines.append("")
    if facts:
        lines.append("## Legacy Facts")
        lines.extend(f"- {fact}" for fact in facts)
        lines.append("")
    if not project_payload and not facts:
        lines.append("## Overview")
        lines.append("No project-specific legacy data was available for migration.")
        lines.append("")

    markdown_text = _render_markdown_document(
        {
            "version": 1,
            "last_updated": timestamp,
            "schema": "identity-doc@1",
            "auto_generated": True,
            "migrated_from": ["soul.json"],
        },
        "\n".join(lines).strip(),
    )
    return [
        MigrationTargetPreview(
            target_name="PROJECT.md",
            absolute_path=str(target_path.resolve()),
            relative_path=_display_path(target_path, project_root=project_root, user_home=user_home),
            source_names=("soul",),
            markdown_text=markdown_text,
        )
    ]


def _build_profile_targets(
    *,
    project_root: str,
    user_home: Path,
    profile_id: str,
    soul_payload: Optional[Mapping[str, Any]],
    memories_payload: Optional[Mapping[str, Any]],
    soul_timestamp: str,
    memory_timestamp: str,
) -> List[MigrationTargetPreview]:
    soul_target = _resolve_profile_target_path("soul", profile_id, user_home=user_home)
    memory_target = _resolve_profile_target_path("memory", profile_id, user_home=user_home)

    soul_rules = _coerce_string_list(soul_payload.get("do_not_repeat") if isinstance(soul_payload, Mapping) else ())
    soul_preferences = _coerce_mapping(soul_payload.get("preferences") if isinstance(soul_payload, Mapping) else None)
    soul_lines = ["# Soul", "", "## Core Principles"]
    if soul_rules:
        soul_lines.extend(f"- {rule}" for rule in soul_rules)
    soul_lines.append("")
    soul_lines.append("## Learned Behaviors")
    if soul_preferences:
        soul_lines.extend(f"- {key}: {value}" for key, value in soul_preferences.items())
    soul_markdown = _render_markdown_document(
        {
            "version": 1,
            "last_updated": soul_timestamp,
            "schema": "identity-doc@1",
            "profile_id": profile_id,
            "migrated_from": ["soul.json"],
        },
        "\n".join(soul_lines).strip(),
    )

    memory_items = _coerce_item_list(memories_payload.get("items") if isinstance(memories_payload, Mapping) else ())
    memory_lines = ["# Memories", ""]
    grouped: Dict[str, List[Mapping[str, Any]]] = {category: [] for category in _MEMORY_SECTION_TITLES}
    for item in memory_items:
        category = str(item.get("category") or "").strip()
        if category in grouped:
            grouped[category].append(item)
    for category, title in _MEMORY_SECTION_TITLES.items():
        memory_lines.append(f"## {title}")
        items = grouped.get(category) or []
        for item in items:
            bullet = _render_memory_bullet(item)
            if bullet:
                memory_lines.append(bullet)
        memory_lines.append("")
    memory_markdown = _render_markdown_document(
        {
            "version": 1,
            "last_updated": memory_timestamp,
            "schema": "identity-doc@1",
            "profile_id": profile_id,
            "entries": len(memory_items),
            "migrated_from": ["memories.json"],
        },
        "\n".join(memory_lines).strip(),
    )

    return [
        MigrationTargetPreview(
            target_name="SOUL.md",
            absolute_path=str(soul_target.resolve()),
            relative_path=_display_path(soul_target, project_root=project_root, user_home=user_home),
            source_names=("soul",),
            markdown_text=soul_markdown,
        ),
        MigrationTargetPreview(
            target_name="MEMORY.md",
            absolute_path=str(memory_target.resolve()),
            relative_path=_display_path(memory_target, project_root=project_root, user_home=user_home),
            source_names=("memories",),
            markdown_text=memory_markdown,
        ),
    ]


def _build_learning_targets(
    *,
    project_root: str,
    user_home: Path,
    learning_payload: Optional[Mapping[str, Any]],
    timestamp: str,
) -> List[MigrationTargetPreview]:
    identity_root = _canonical_project_identity_root(project_root)
    items = _coerce_item_list(learning_payload.get("items") if isinstance(learning_payload, Mapping) else ())
    grouped = _group_learning_items(items)
    targets: List[MigrationTargetPreview] = []

    for topic in sorted(grouped):
        topic_items = grouped[topic]
        topic_path = identity_root / f"LEARNING-{topic}.md"
        frontmatter = {
            "topic": topic,
            "tags": sorted(_collect_tags(topic_items)),
            "entries": len(topic_items),
            "last_updated": timestamp,
            "schema": "learning-doc@1",
            "migrated_from": ["learning.json"],
        }
        body_lines = [f"# {_titleize_topic(topic)}", "", "## Active Entries"]
        active_entries = [item for item in topic_items if item.get("enabled", True) is not False]
        disabled_entries = [item for item in topic_items if item.get("enabled", True) is False]
        for item in active_entries:
            body_lines.append(_render_learning_bullet(item))
        body_lines.append("")
        body_lines.append("## Disabled Entries")
        for item in disabled_entries:
            body_lines.append(_render_learning_bullet(item))
        markdown_text = _render_markdown_document(frontmatter, "\n".join(body_lines).strip())
        targets.append(
            MigrationTargetPreview(
                target_name=f"LEARNING-{topic}.md",
                absolute_path=str(topic_path.resolve()),
                relative_path=_display_path(topic_path, project_root=project_root, user_home=user_home),
                source_names=("learning",),
                markdown_text=markdown_text,
            )
        )

    index_path = identity_root / _LEARNING_INDEX_FILENAME
    index_lines = ["# Learning Index", ""]
    if targets:
        index_lines.append("| File | Tags | Entries |")
        index_lines.append("|------|------|---------|")
        for topic in sorted(grouped):
            topic_items = grouped[topic]
            filename = f"LEARNING-{topic}.md"
            tags = ", ".join(sorted(_collect_tags(topic_items)))
            index_lines.append(f"| {filename} | {tags} | {len(topic_items)} |")
    else:
        index_lines.append("No legacy learning entries were found.")
    index_markdown = _render_markdown_document(
        {
            "total_files": len(targets),
            "total_entries": len(items),
            "last_updated": timestamp,
            "schema": "learning-index@1",
            "migrated_from": ["learning.json"],
        },
        "\n".join(index_lines).strip(),
    )
    targets.insert(
        0,
        MigrationTargetPreview(
            target_name=_LEARNING_INDEX_FILENAME,
            absolute_path=str(index_path.resolve()),
            relative_path=_display_path(index_path, project_root=project_root, user_home=user_home),
            source_names=("learning",),
            markdown_text=index_markdown,
        ),
    )
    return targets


def _load_json_source(*, source_name: str, storage_path: Path, location_type: str) -> Dict[str, Any]:
    exists = storage_path.exists()
    backup_path = storage_path.with_name(storage_path.name + ".bak")
    payload: Optional[Mapping[str, Any]] = None
    status = "missing"
    error = None
    item_count = 0

    if exists:
        try:
            raw_text = storage_path.read_text(encoding="utf-8")
            if not raw_text.strip():
                status = "empty"
            else:
                parsed = json.loads(raw_text)
                if isinstance(parsed, Mapping):
                    payload = dict(parsed)
                    status = "ok"
                    item_count = _count_payload_items(source_name, payload)
                else:
                    status = "malformed"
                    error = "Legacy JSON root must be an object."
        except (OSError, json.JSONDecodeError) as exc:
            status = "malformed"
            error = str(exc)

    preview = LegacySourcePreview(
        source_name=source_name,
        storage_path=str(storage_path.resolve()),
        backup_path=str(backup_path.resolve()),
        exists=exists,
        status=status,
        location_type=location_type,
        item_count=item_count,
        error=error,
    )
    return {
        "preview": preview,
        "payload": payload,
    }


def _count_payload_items(source_name: str, payload: Mapping[str, Any]) -> int:
    if source_name == "soul":
        return sum(
            len(_coerce_string_list(payload.get(key) or ()))
            for key in ("facts", "do_not_repeat")
        ) + len(_coerce_mapping(payload.get("preferences") or {}).keys())
    return len(_coerce_item_list(payload.get("items") or ()))


def _build_warnings(source_states: Mapping[str, Mapping[str, Any]]) -> List[str]:
    warnings: List[str] = []
    for name, state in source_states.items():
        preview = state["preview"]
        if preview.status == "missing":
            warnings.append(f"{name}.json is missing; the preview renders only scaffold Markdown for that source.")
        elif preview.status == "empty":
            warnings.append(f"{name}.json is empty; apply should back it up before writing scaffold Markdown.")
        elif preview.status == "malformed":
            warnings.append(f"{name}.json is malformed; apply should preserve a .bak before any repair action.")
    return warnings


def _resolve_source_timestamp(
    payload: Optional[Mapping[str, Any]],
    storage_path: Path,
    fallback_timestamp: str,
) -> str:
    if isinstance(payload, Mapping):
        updated_at = str(payload.get("updated_at") or "").strip()
        if updated_at:
            return updated_at
    if storage_path.exists():
        try:
            stat_result = storage_path.stat()
            return datetime.fromtimestamp(stat_result.st_mtime, timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        except OSError:
            pass
    return fallback_timestamp


def _render_markdown_document(frontmatter: Mapping[str, Any], body_text: str) -> str:
    serialized = yaml.safe_dump(dict(frontmatter), sort_keys=False, allow_unicode=True).strip()
    normalized_body = normalize_text(body_text).strip()
    return f"---\n{serialized}\n---\n\n{normalized_body}\n"


def _render_memory_bullet(item: Mapping[str, Any]) -> str:
    text = str(item.get("text") or "").strip()
    if not text:
        return ""
    prefix = "[disabled] " if item.get("enabled", True) is False else ""
    created_at = _short_date(item.get("created_at"))
    if created_at:
        return f"- {prefix}{text} ({created_at})"
    return f"- {prefix}{text}"


def _render_learning_bullet(item: Mapping[str, Any]) -> str:
    title = str(item.get("title") or "Untitled").strip()
    text = str(item.get("text") or "").strip()
    if text:
        return f"- **{title}** — {text}"
    return f"- **{title}**"


def _group_learning_items(items: Sequence[Mapping[str, Any]]) -> Dict[str, List[Mapping[str, Any]]]:
    grouped: Dict[str, List[Mapping[str, Any]]] = {}
    for item in items:
        tags = _coerce_string_list(item.get("tags") or ())
        topic = _slugify_topic(tags[0] if tags else _DEFAULT_LEARNING_TOPIC)
        grouped.setdefault(topic, []).append(item)
    return grouped


def _collect_tags(items: Sequence[Mapping[str, Any]]) -> Tuple[str, ...]:
    tags: List[str] = []
    for item in items:
        for tag in _coerce_string_list(item.get("tags") or ()):
            normalized = _slugify_topic(tag)
            if normalized not in tags:
                tags.append(normalized)
    return tuple(tags)


def _resolve_profile_target_path(category: str, profile_id: str, *, user_home: Path) -> Path:
    registry = _load_profile_registry_safe(str(user_home))
    if registry is not None:
        profile = registry.get_profile(profile_id)
        if profile is not None:
            raw_path = str(profile.paths.get(category) or "").strip()
            if raw_path:
                expanded = Path(os.path.expandvars(raw_path)).expanduser()
                if expanded.is_absolute():
                    return expanded.resolve()
                return (_canonical_global_identity_root(user_home) / expanded).resolve()
    filename = "SOUL.md" if category == "soul" else "MEMORY.md"
    return (_canonical_global_identity_root(user_home) / "profiles" / profile_id / filename).resolve()


def _load_profile_registry_safe(user_home: str) -> Optional[Any]:
    try:
        return load_profile_registry(user_home=user_home)
    except Exception:
        return None


def _canonical_global_identity_root(user_home: Path) -> Path:
    return pinpals_dir(str(user_home)) / "identity"


def _canonical_project_identity_root(project_root: str) -> Path:
    return pinpals_dir(str(Path(project_root).resolve())) / "identity"


def _display_path(path: Path, *, project_root: str, user_home: Path) -> str:
    resolved = path.resolve()
    try:
        return str(resolved.relative_to(Path(project_root).resolve()))
    except ValueError:
        pass
    try:
        return "~/" + str(resolved.relative_to(user_home)).replace("\\", "/")
    except ValueError:
        return str(resolved)


def _classify_soul_location(path: Path) -> str:
    lowered = str(path).lower()
    if "\\.hyperrelay\\" in lowered or "/.hyperrelay/" in lowered:
        return "legacy_fallback"
    return "project"


def _coerce_item_list(value: Any) -> List[Mapping[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _coerce_string_list(value: Any) -> Tuple[str, ...]:
    if isinstance(value, str):
        stripped = value.strip()
        return (stripped,) if stripped else ()
    if not isinstance(value, Iterable):
        return ()
    values: List[str] = []
    for item in value:
        text = str(item).strip()
        if text:
            values.append(text)
    return tuple(values)


def _coerce_mapping(value: Any) -> Dict[str, str]:
    if not isinstance(value, Mapping):
        return {}
    coerced: Dict[str, str] = {}
    for key in sorted(value):
        text = str(value[key]).strip()
        if text:
            coerced[str(key)] = text
    return coerced


def _slugify_topic(raw: str) -> str:
    lowered = str(raw or _DEFAULT_LEARNING_TOPIC).strip().lower()
    slug = []
    previous_dash = False
    for char in lowered:
        if char.isalnum():
            slug.append(char)
            previous_dash = False
        elif not previous_dash:
            slug.append("-")
            previous_dash = True
    normalized = "".join(slug).strip("-")
    return normalized or _DEFAULT_LEARNING_TOPIC


def _titleize_topic(topic: str) -> str:
    return " ".join(part.capitalize() for part in topic.split("-") if part)


def _short_date(raw_value: Any) -> str:
    text = str(raw_value or "").strip()
    if not text:
        return ""
    if "T" in text:
        return text.split("T", 1)[0]
    return text


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _atomic_write_text(path: Path, text: str) -> None:
    normalized_text = normalize_text(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLockManager.lock(str(path)):
        fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=f"{path.stem}_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(normalized_text)
            os.replace(tmp_path, str(path))
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
