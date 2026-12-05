from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import yaml

from server.core.locks import FileLockManager

from .documents import sha256_text
from .frontmatter import build_identity_header, normalize_text, split_frontmatter

PROFILE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
PROFILE_CATEGORIES = ("soul", "identity", "memory")
PROFILE_TITLES = {
    "soul": "Soul",
    "identity": "Identity",
    "memory": "Memory",
}


class IdentityConflictError(RuntimeError):
    def __init__(self, current_hash: str) -> None:
        super().__init__("Identity document was modified by another session. Reload and retry.")
        self.current_hash = current_hash


class IdentityValidationError(ValueError):
    pass


class IdentityMutationForbiddenError(PermissionError):
    pass



def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")



def ensure_profile_id(profile_id: Any) -> str:
    normalized = str(profile_id or "").strip().lower()
    if not normalized:
        raise IdentityValidationError("profile_id is required.")
    if not PROFILE_ID_PATTERN.match(normalized):
        raise IdentityValidationError(
            "profile_id must be lowercase alphanumeric and may include hyphens or underscores."
        )
    return normalized



def coerce_text(value: Any) -> str:
    return str(value or "").strip()



def coerce_string_list(value: Any) -> list[str]:
    if isinstance(value, str):
        item = value.strip()
        return [item] if item else []
    if not isinstance(value, (list, tuple)):
        return []
    items: list[str] = []
    for raw_item in value:
        item = str(raw_item or "").strip()
        if item:
            items.append(item)
    return items



def render_markdown_document(frontmatter: Mapping[str, Any], body_text: str) -> str:
    rendered_frontmatter = yaml.safe_dump(dict(frontmatter), sort_keys=False, allow_unicode=True).strip()
    normalized_body = normalize_text(body_text or "").strip()
    return f"---\n{rendered_frontmatter}\n---\n\n{normalized_body}\n"



def build_default_profile_markdown(profile_id: str, category: str) -> str:
    title = PROFILE_TITLES.get(category, category.title())
    body = f"# {title}\n\nDefine the {title.lower()} for `{profile_id}` here."
    return render_markdown_document(
        {
            "version": 1,
            "last_updated": utc_now_iso(),
            "schema": "identity-doc@1",
            "profile_id": profile_id,
            "contributors": ["user"],
        },
        body,
    )



def normalize_profile_document_markdown(
    markdown_text: str,
    *,
    profile_id: str,
    category: str,
) -> str:
    try:
        frontmatter, body_text = split_frontmatter(markdown_text or "")
    except Exception as exc:
        raise IdentityValidationError(str(exc)) from exc

    normalized_frontmatter = dict(frontmatter or {})
    version = normalized_frontmatter.get("version", 1)
    try:
        version = int(version)
    except (TypeError, ValueError):
        version = 1

    contributors = normalized_frontmatter.get("contributors") or ["user"]
    if isinstance(contributors, str):
        contributors = [contributors]
    elif not isinstance(contributors, (list, tuple)):
        contributors = ["user"]
    contributors = [str(item or "").strip() for item in contributors if str(item or "").strip()] or ["user"]

    normalized_frontmatter.update(
        {
            "version": version,
            "last_updated": utc_now_iso(),
            "schema": str(normalized_frontmatter.get("schema") or "identity-doc@1"),
            "profile_id": profile_id,
            "contributors": contributors,
        }
    )

    normalized_body = normalize_text(body_text or "").strip()
    if not normalized_body:
        title = PROFILE_TITLES.get(category, category.title())
        normalized_body = f"# {title}\n\nDefine the {title.lower()} for `{profile_id}` here."

    return render_markdown_document(normalized_frontmatter, normalized_body)



def load_document_payload(path: Path, *, category: str) -> dict:
    markdown_text = path.read_text(encoding="utf-8")
    frontmatter, _ = split_frontmatter(markdown_text)
    header = build_identity_header(frontmatter)
    return {
        "category": category,
        "storage_path": str(path.resolve()),
        "markdown_text": normalize_text(markdown_text).rstrip() + "\n",
        "hash": sha256_text(normalize_text(markdown_text).rstrip() + "\n"),
        "header": {
            "version": header.version,
            "last_updated": header.last_updated,
            "schema": header.schema,
            "profile_id": header.profile_id,
            "contributors": list(header.contributors),
            "metadata": dict(header.metadata),
        },
    }



def write_atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    text = json.dumps(payload, indent=2) + "\n"
    write_atomic_text(path, text)



def write_atomic_text(path: Path, text: str) -> None:
    normalized_text = normalize_text(text or "")
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLockManager.lock(str(path)):
        fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=f"{path.stem}_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(normalized_text)
            Path(tmp_path).replace(path)
        except Exception:
            try:
                Path(tmp_path).unlink(missing_ok=True)
            except Exception:
                pass
            raise



def snapshot_hash(payload: Mapping[str, Any]) -> str:
    return sha256_text(json.dumps(dict(payload), sort_keys=True, separators=(",", ":")))
