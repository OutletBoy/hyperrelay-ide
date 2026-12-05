from __future__ import annotations

from datetime import date, datetime
from typing import Any, Mapping, Tuple

import yaml

from .models import IdentityDocumentHeader


class IdentityFrontmatterError(ValueError):
    pass


_KNOWN_HEADER_FIELDS = {
    "version",
    "last_updated",
    "schema",
    "profile_id",
    "model",
    "contributors",
}


def normalize_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def split_frontmatter(text: str) -> Tuple[Mapping[str, Any], str]:
    normalized = normalize_text(text.lstrip("\ufeff"))
    if not normalized.startswith("---"):
        return {}, normalized.strip()

    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, normalized.strip()

    closing_index = None
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            closing_index = index
            break
    if closing_index is None:
        raise IdentityFrontmatterError("Missing closing YAML frontmatter delimiter")

    frontmatter_text = "\n".join(lines[1:closing_index])
    body_text = "\n".join(lines[closing_index + 1 :]).strip()
    if not frontmatter_text.strip():
        return {}, body_text

    try:
        parsed = yaml.safe_load(frontmatter_text) or {}
    except yaml.YAMLError as exc:
        raise IdentityFrontmatterError(f"Invalid YAML frontmatter: {exc}") from exc

    if not isinstance(parsed, dict):
        raise IdentityFrontmatterError("Identity frontmatter must deserialize to a mapping")
    return parsed, body_text


def build_identity_header(frontmatter: Mapping[str, Any]) -> IdentityDocumentHeader:
    contributors = frontmatter.get("contributors") or ()
    if isinstance(contributors, str):
        contributors = (contributors,)
    elif isinstance(contributors, (list, tuple)):
        contributors = tuple(str(item) for item in contributors)
    else:
        contributors = ()

    metadata = {
        key: value
        for key, value in frontmatter.items()
        if key not in _KNOWN_HEADER_FIELDS
    }
    version = frontmatter.get("version", 0)
    try:
        version = int(version)
    except (TypeError, ValueError):
        version = 0

    last_updated = frontmatter.get("last_updated", "") or ""
    if isinstance(last_updated, datetime):
        last_updated = last_updated.isoformat().replace("+00:00", "Z")
    elif isinstance(last_updated, date):
        last_updated = last_updated.isoformat()

    return IdentityDocumentHeader(
        version=version,
        last_updated=str(last_updated),
        schema=str(frontmatter.get("schema", "") or ""),
        profile_id=str(frontmatter.get("profile_id")) if frontmatter.get("profile_id") is not None else None,
        model=str(frontmatter.get("model")) if frontmatter.get("model") is not None else None,
        contributors=contributors,
        metadata=metadata,
    )
