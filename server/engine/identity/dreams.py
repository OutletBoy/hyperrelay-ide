from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

from server.engine.token_counter import estimate_tokens

from .documents import sha256_text
from .frontmatter import build_identity_header, split_frontmatter


@dataclass(frozen=True)
class DreamsDocument:
    version: int
    last_updated: str
    contributors: Tuple[str, ...]
    mission: str
    technical_north_stars: Tuple[str, ...]
    quality_standards: Tuple[str, ...]
    product_vision: Tuple[str, ...]
    inspirations: Tuple[str, ...]
    schema: str = ""


@dataclass(frozen=True)
class DreamsPrioritySignal:
    category: str
    text: str
    weight: float
    tags: Tuple[str, ...]


@dataclass(frozen=True)
class DreamsCompileResult:
    document: DreamsDocument
    signals: Tuple[DreamsPrioritySignal, ...]
    source_hash: str
    token_estimate: int
    rendered_text: str


_HEADING_TO_FIELD = {
    "mission": "mission",
    "technical north stars": "technical_north_stars",
    "quality standards": "quality_standards",
    "product vision": "product_vision",
    "inspirations": "inspirations",
}

_CATEGORY_WEIGHTS = {
    "mission": 1.0,
    "technical": 0.9,
    "quality": 0.85,
    "vision": 0.75,
    "inspiration": 0.6,
}

_BULLET_RE = re.compile(r"^\s*[-*+]\s+(?P<item>.+?)\s*$")
_TAG_RE = re.compile(r"[a-z0-9][a-z0-9_-]{2,}")
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "into",
        "from",
        "that",
        "this",
        "your",
        "will",
        "should",
        "after",
        "before",
        "only",
        "keep",
        "build",
        "hyperrelay",
    }
)


def build_default_dreams_markdown(last_updated: Optional[str] = None) -> str:
    timestamp = last_updated or _utc_now_iso()
    return (
        f"---\n"
        f"version: 1\n"
        f"last_updated: {timestamp}\n"
        f"contributors:\n"
        f"  - user\n"
        f"schema: dreams_v1\n"
        f"---\n\n"
        f"# Dreams & Aspirations\n\n"
        f"## Mission\n"
        f"Build HyperRelay into a world-class AI IDE.\n\n"
        f"## Technical North Stars\n"
        f"- Industry-standard architecture only\n"
        f"- Revertable mutations and audit trails everywhere\n"
        f"- Fast, truthful context with low token waste\n\n"
        f"## Quality Standards\n"
        f"- Targeted tests before claiming success\n"
        f"- No dead paths or placeholder UX\n"
        f"- Keep docs in sync with live behavior\n\n"
        f"## Product Vision\n"
        f"- The AI should feel like a team, not a chatbot\n"
        f"- Background work should stay safe, reversible, and legible\n\n"
        f"## Inspirations\n"
        f"- Windsurf-class streaming feel\n"
        f"- Cursor-class editing ergonomics\n"
    )


def parse_dreams_markdown(text: str) -> DreamsDocument:
    frontmatter, body_text = split_frontmatter(text)
    header = build_identity_header(frontmatter)
    sections = _extract_sections(body_text)
    return DreamsDocument(
        version=header.version,
        last_updated=header.last_updated,
        contributors=header.contributors,
        mission=_parse_text_section(sections.get("mission", "")),
        technical_north_stars=_parse_list_section(sections.get("technical_north_stars", "")),
        quality_standards=_parse_list_section(sections.get("quality_standards", "")),
        product_vision=_parse_list_section(sections.get("product_vision", "")),
        inspirations=_parse_list_section(sections.get("inspirations", "")),
        schema=header.schema,
    )


def render_dreams_prompt_block(document: DreamsDocument) -> str:
    lines: List[str] = ["[DREAMS]"]
    if document.mission:
        lines.append(f"Mission: {document.mission}")
    if document.technical_north_stars:
        lines.append("Technical North Stars:")
        lines.extend(f"- {item}" for item in document.technical_north_stars)
    if document.quality_standards:
        lines.append("Quality Standards:")
        lines.extend(f"- {item}" for item in document.quality_standards)
    if document.product_vision:
        lines.append("Product Vision:")
        lines.extend(f"- {item}" for item in document.product_vision)
    if document.inspirations:
        lines.append("Inspirations:")
        lines.extend(f"- {item}" for item in document.inspirations)
    return "\n".join(lines).strip()


def build_dreams_priority_signals(document: DreamsDocument) -> Tuple[DreamsPrioritySignal, ...]:
    signals: List[DreamsPrioritySignal] = []
    if document.mission:
        signals.append(
            DreamsPrioritySignal(
                category="mission",
                text=document.mission,
                weight=_CATEGORY_WEIGHTS["mission"],
                tags=_build_tags("mission", document.mission),
            )
        )
    signals.extend(
        _build_list_signals("technical", document.technical_north_stars)
    )
    signals.extend(
        _build_list_signals("quality", document.quality_standards)
    )
    signals.extend(
        _build_list_signals("vision", document.product_vision)
    )
    signals.extend(
        _build_list_signals("inspiration", document.inspirations)
    )
    return tuple(signals)


def compile_dreams_markdown(text: str) -> DreamsCompileResult:
    document = parse_dreams_markdown(text)
    rendered_text = render_dreams_prompt_block(document)
    return DreamsCompileResult(
        document=document,
        signals=build_dreams_priority_signals(document),
        source_hash=sha256_text(text),
        token_estimate=estimate_tokens(rendered_text),
        rendered_text=rendered_text,
    )


def is_default_dreams_document(document: DreamsDocument) -> bool:
    default_document = _get_default_dreams_document()
    return bool(
        document.mission == default_document.mission
        and document.technical_north_stars == default_document.technical_north_stars
        and document.quality_standards == default_document.quality_standards
        and document.product_vision == default_document.product_vision
        and document.inspirations == default_document.inspirations
    )


def _extract_sections(body_text: str) -> Dict[str, str]:
    sections: Dict[str, List[str]] = {
        "mission": [],
        "technical_north_stars": [],
        "quality_standards": [],
        "product_vision": [],
        "inspirations": [],
    }
    current_field: Optional[str] = None
    for line in body_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("##"):
            heading = stripped.lstrip("#").strip()
            current_field = _HEADING_TO_FIELD.get(_normalize_heading(heading))
            continue
        if current_field is None:
            continue
        sections[current_field].append(line)
    return {key: "\n".join(value).strip() for key, value in sections.items()}


def _normalize_heading(heading: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", heading.lower()).strip()


def _parse_text_section(section_text: str) -> str:
    parts: List[str] = []
    for line in section_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        match = _BULLET_RE.match(stripped)
        if match:
            stripped = match.group("item").strip()
        parts.append(stripped)
    return " ".join(parts).strip()


def _parse_list_section(section_text: str) -> Tuple[str, ...]:
    items: List[str] = []
    fallback_items: List[str] = []
    saw_bullet = False
    for line in section_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        match = _BULLET_RE.match(line)
        if match:
            saw_bullet = True
            item = match.group("item").strip()
            if item:
                items.append(item)
            continue
        if not saw_bullet:
            fallback_items.append(stripped)
    source_items = items if items else fallback_items
    return tuple(_dedupe_preserve_order(source_items))


def _dedupe_preserve_order(items: List[str]) -> List[str]:
    seen = set()
    ordered: List[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        ordered.append(item)
    return ordered


def _build_list_signals(category: str, items: Tuple[str, ...]) -> List[DreamsPrioritySignal]:
    weight = _CATEGORY_WEIGHTS[category]
    return [
        DreamsPrioritySignal(
            category=category,
            text=item,
            weight=weight,
            tags=_build_tags(category, item),
        )
        for item in items
    ]


def _build_tags(prefix: str, text: str) -> Tuple[str, ...]:
    parts = [prefix]
    parts.extend(match.group(0) for match in _TAG_RE.finditer(text.lower()))
    filtered = [part for part in parts if part not in _STOPWORDS]
    deduped: List[str] = []
    for token in filtered:
        if token not in deduped:
            deduped.append(token)
        if len(deduped) >= 6:
            break
    return tuple(deduped)


@lru_cache(maxsize=1)
def _get_default_dreams_document() -> DreamsDocument:
    return parse_dreams_markdown(build_default_dreams_markdown("1970-01-01T00:00:00Z"))


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
