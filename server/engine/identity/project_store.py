from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Mapping, Optional

from server.engine.soul import SoulLoader
from server.engine.soul_audit import (
    append_soul_audit_entry,
    create_soul_audit_entry,
    rotate_soul_audit_log,
)

from .paths import get_project_document_path
from .store_utils import (
    IdentityConflictError,
    IdentityMutationForbiddenError,
    IdentityValidationError,
    coerce_string_list,
    coerce_text,
    render_markdown_document,
    snapshot_hash,
    split_frontmatter,
    utc_now_iso,
    write_atomic_text,
)


PROJECT_SCHEMA = "identity-doc@1"



def load_or_init_project_document(project_root: str) -> dict[str, Any]:
    path = get_project_document_path(project_root)
    if path.exists() and path.read_text(encoding="utf-8").strip():
        markdown_text = path.read_text(encoding="utf-8")
    else:
        soul_loader = SoulLoader(project_root)
        soul_payload = soul_loader.load()
        markdown_text = render_project_markdown(_project_from_soul(soul_payload))
        write_atomic_text(path, markdown_text)
    return _project_payload_from_markdown(path, markdown_text)



def save_project_document(
    project_root: str,
    project_payload: Mapping[str, Any],
    *,
    expected_hash: Optional[str] = None,
    actor: str = "user",
) -> dict[str, Any]:
    if actor != "user":
        raise IdentityMutationForbiddenError(
            "AI must use the approval-gated identity mutation path. Direct project identity API writes are blocked."
        )

    current_payload = load_or_init_project_document(project_root)
    current_hash = str(current_payload.get("hash") or "")
    if expected_hash is not None and expected_hash != current_hash:
        raise IdentityConflictError(current_hash)

    normalized_project = normalize_project_payload(project_payload)
    markdown_text = render_project_markdown(normalized_project)
    path = get_project_document_path(project_root)
    write_atomic_text(path, markdown_text)
    _sync_legacy_soul(project_root, normalized_project)
    return _project_payload_from_markdown(path, markdown_text)



def normalize_project_payload(project_payload: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(project_payload, Mapping):
        raise IdentityValidationError("project payload must be an object.")
    name = coerce_text(project_payload.get("name"))
    project_type = coerce_text(project_payload.get("type"))
    primary_language = coerce_text(project_payload.get("primary_language"))
    frameworks = coerce_string_list(project_payload.get("frameworks"))
    facts = coerce_string_list(project_payload.get("facts"))
    if not name:
        raise IdentityValidationError("project.name is required.")
    if not project_type:
        raise IdentityValidationError("project.type is required.")
    return {
        "name": name,
        "type": project_type,
        "primary_language": primary_language,
        "frameworks": frameworks,
        "facts": facts,
    }



def render_project_markdown(project_payload: Mapping[str, Any]) -> str:
    normalized = normalize_project_payload(project_payload)
    body_lines = [
        "# Project Context",
        "",
        "## Overview",
        f"- Name: {normalized['name']}",
        f"- Type: {normalized['type']}",
    ]
    if normalized.get("primary_language"):
        body_lines.append(f"- Primary Language: {normalized['primary_language']}")
    frameworks = normalized.get("frameworks") or []
    if frameworks:
        body_lines.append(f"- Frameworks: {', '.join(frameworks)}")
    body_lines.extend(["", "## Facts"])
    facts = normalized.get("facts") or []
    if facts:
        body_lines.extend(f"- {fact}" for fact in facts)
    else:
        body_lines.append("- No project facts defined yet.")
    return render_markdown_document(
        {
            "version": 1,
            "last_updated": utc_now_iso(),
            "schema": PROJECT_SCHEMA,
            "project_name": normalized["name"],
            "project_type": normalized["type"],
            "primary_language": normalized["primary_language"],
            "frameworks": normalized["frameworks"],
        },
        "\n".join(body_lines),
    )



def parse_project_markdown(markdown_text: str) -> dict[str, Any]:
    try:
        frontmatter, body_text = split_frontmatter(markdown_text or "")
    except Exception as exc:
        raise IdentityValidationError(str(exc)) from exc

    frameworks = frontmatter.get("frameworks") or []
    if isinstance(frameworks, str):
        frameworks = [frameworks]
    elif not isinstance(frameworks, (list, tuple)):
        frameworks = []
    frameworks = [str(item or "").strip() for item in frameworks if str(item or "").strip()]

    name = coerce_text(frontmatter.get("project_name") or frontmatter.get("name"))
    project_type = coerce_text(frontmatter.get("project_type") or frontmatter.get("type"))
    primary_language = coerce_text(frontmatter.get("primary_language"))
    facts: list[str] = []
    in_facts = False
    for raw_line in (body_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("## "):
            in_facts = line.lower() == "## facts"
            continue
        if line.startswith("- Name:") and not name:
            name = coerce_text(line.split(":", 1)[1])
            continue
        if line.startswith("- Type:") and not project_type:
            project_type = coerce_text(line.split(":", 1)[1])
            continue
        if line.startswith("- Primary Language:") and not primary_language:
            primary_language = coerce_text(line.split(":", 1)[1])
            continue
        if line.startswith("- Frameworks:") and not frameworks:
            frameworks = coerce_string_list(line.split(":", 1)[1].split(","))
            continue
        if in_facts and line.startswith("- "):
            fact = line[2:].strip()
            if fact and fact != "No project facts defined yet.":
                facts.append(fact)

    return normalize_project_payload(
        {
            "name": name,
            "type": project_type,
            "primary_language": primary_language,
            "frameworks": frameworks,
            "facts": facts,
        }
    )



def _project_from_soul(soul_payload: Mapping[str, Any]) -> dict[str, Any]:
    project = soul_payload.get("project") if isinstance(soul_payload, Mapping) else {}
    if not isinstance(project, Mapping):
        project = {}
    return {
        "name": coerce_text(project.get("name")) or "Uninitialized Project",
        "type": coerce_text(project.get("type")) or "Project",
        "primary_language": coerce_text(project.get("primary_language")),
        "frameworks": coerce_string_list(project.get("frameworks")),
        "facts": coerce_string_list(soul_payload.get("facts")) if isinstance(soul_payload, Mapping) else [],
    }



def _project_payload_from_markdown(path: Path, markdown_text: str) -> dict[str, Any]:
    normalized_markdown = markdown_text.rstrip() + "\n"
    return {
        "project": parse_project_markdown(normalized_markdown),
        "markdown_text": normalized_markdown,
        "hash": snapshot_hash({"markdown_text": normalized_markdown}),
        "storage_path": str(path.resolve()),
    }



def _sync_legacy_soul(project_root: str, project_payload: Mapping[str, Any]) -> None:
    loader = SoulLoader(project_root)
    before = loader.load()
    after = copy.deepcopy(before)
    after.setdefault("project", {})
    after["project"]["name"] = project_payload["name"]
    after["project"]["type"] = project_payload["type"]
    if project_payload.get("primary_language"):
        after["project"]["primary_language"] = project_payload["primary_language"]
    else:
        after["project"].pop("primary_language", None)
    after["project"]["frameworks"] = list(project_payload.get("frameworks") or [])
    after["facts"] = list(project_payload.get("facts") or [])
    loader.save(after)
    audit_entry = create_soul_audit_entry(
        project_root=project_root,
        actor="user",
        action="identity_project_sync",
        before=before,
        after=after,
        detail="Project identity updated via /api/identity/project",
    )
    append_soul_audit_entry(project_root, audit_entry)
    rotate_soul_audit_log(project_root)
