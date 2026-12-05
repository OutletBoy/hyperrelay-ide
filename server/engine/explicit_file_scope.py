import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set

_TARGET_PATTERN = re.compile(r"(?<![\w/\\])@([A-Za-z0-9_./\\-]+)")


def _normalize_path(value: Optional[str]) -> str:
    text = str(value or "").strip().lstrip("@").replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text.lower()


def _dedupe_targets(targets: Iterable[str]) -> List[str]:
    seen: Set[str] = set()
    ordered: List[str] = []
    for target in targets:
        normalized = _normalize_path(target)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        ordered.append(target)
    return ordered


def extract_explicit_file_targets(user_message: Optional[str]) -> List[str]:
    message = str(user_message or "")
    matches = []
    for raw in _TARGET_PATTERN.findall(message):
        cleaned = raw.replace("\\", "/")
        while cleaned.startswith("./"):
            cleaned = cleaned[2:]
        matches.append(cleaned)
    return _dedupe_targets(matches)


def _path_matches_targets(candidate: Optional[str], normalized_targets: Set[str]) -> bool:
    normalized_candidate = _normalize_path(candidate)
    if not normalized_candidate:
        return False
    if normalized_candidate in normalized_targets:
        return True
    for target in normalized_targets:
        if normalized_candidate.endswith("/" + target):
            return True
        if target.endswith("/" + normalized_candidate):
            return True
    return False


def _build_scope_notice(targets: Sequence[str]) -> str:
    if not targets:
        return ""
    if len(targets) == 1:
        return (
            f"EXPLICIT FILE SCOPE: The user explicitly named {targets[0]}. "
            f"Treat it as the authoritative file target for this request. "
            f"Do not infer sibling files from ambiguous words like 'both'. "
            f"Ask for clarification before touching any non-target file."
        )
    joined = ", ".join(targets)
    return (
        f"EXPLICIT FILE SCOPE: The user explicitly named these files: {joined}. "
        f"Restrict reads and edits to this set unless the user explicitly broadens scope."
    )


def render_scoped_code_interaction_history(code_tracker: Any, targets: Sequence[str]) -> str:
    if not code_tracker:
        return ""
    if not targets:
        return code_tracker.to_xml()

    normalized_targets = {_normalize_path(target) for target in targets if _normalize_path(target)}
    if not normalized_targets:
        return code_tracker.to_xml()

    lines: List[str] = ["<CODE_INTERACTION_SUMMARY>"]
    has_entries = False

    edited_files = getattr(code_tracker, "edited_files", {}) or {}
    for path in reversed(list(getattr(code_tracker, "_edit_order", []) or [])):
        info = edited_files.get(path)
        if not info or not _path_matches_targets(getattr(info, "path", path), normalized_targets):
            continue
        has_entries = True
        lines.append("<edited_file>")
        lines.append(f"  <target_file>{info.path}</target_file>")
        if getattr(info, "lines_modified", ""):
            lines.append(f"  <lines_modified>{info.lines_modified}</lines_modified>")
        lines.append(f"  <edit_summary>{info.edit_summary}</edit_summary>")
        lines.append("</edited_file>")

    viewed_files = getattr(code_tracker, "viewed_files", {}) or {}
    for path in reversed(list(getattr(code_tracker, "_view_order", []) or [])):
        info = viewed_files.get(path)
        if not info or not _path_matches_targets(getattr(info, "path", path), normalized_targets):
            continue
        has_entries = True
        lines.append("<viewed_file>")
        lines.append(f"  <absolute_path>{info.path}</absolute_path>")
        lines.append(f"  <lines_viewed>{info.lines_viewed}</lines_viewed>")
        if getattr(info, "learnings", ""):
            lines.append(f"  <learnings>{info.learnings}</learnings>")
        lines.append("</viewed_file>")

    if not has_entries:
        return ""

    lines.append("</CODE_INTERACTION_SUMMARY>")
    return "\n".join(lines)


def filter_tool_results_history(parts: Sequence[Dict[str, Any]], targets: Sequence[str]) -> List[Dict[str, Any]]:
    if not targets:
        return list(parts)

    normalized_targets = {_normalize_path(target) for target in targets if _normalize_path(target)}
    if not normalized_targets:
        return list(parts)

    filtered: List[Dict[str, Any]] = []
    for part in parts:
        candidate_paths: List[str] = []
        staged_filepath = part.get("staged_filepath")
        if staged_filepath:
            candidate_paths.append(staged_filepath)
        diff_data = part.get("diff_data") or part.get("diff") or {}
        if isinstance(diff_data, dict):
            for key in ("filepath", "resolved_path"):
                value = diff_data.get(key)
                if value:
                    candidate_paths.append(value)
        artifacts = part.get("artifacts")
        if isinstance(artifacts, list):
            candidate_paths.extend(str(item) for item in artifacts if item)
        if not candidate_paths or any(_path_matches_targets(path, normalized_targets) for path in candidate_paths):
            filtered.append(part)
    return filtered


def apply_explicit_file_scope(
    context: Dict[str, Any],
    active_file: Optional[str],
    read_active_file_content: Callable[[Optional[str]], Optional[str]],
    code_tracker: Any,
) -> Dict[str, Any]:
    scoped_context = dict(context or {})
    explicit_targets = extract_explicit_file_targets(scoped_context.get("user_message"))

    code_interaction_history = render_scoped_code_interaction_history(code_tracker, explicit_targets)
    if code_interaction_history:
        scoped_context["code_interaction_history"] = code_interaction_history

    if not explicit_targets:
        return scoped_context

    scoped_context["explicit_file_targets"] = explicit_targets
    notice = _build_scope_notice(explicit_targets)
    if notice:
        existing_notice = str(scoped_context.get("notice_context") or "").strip()
        scoped_context["notice_context"] = f"{existing_notice}\n{notice}".strip() if existing_notice else notice

    if len(explicit_targets) == 1:
        target = explicit_targets[0]
        if _normalize_path(active_file or scoped_context.get("active_file")) != _normalize_path(target):
            scoped_context["active_file"] = target
            scoped_context["active_file_content"] = read_active_file_content(target)
        elif not scoped_context.get("active_file_content"):
            scoped_context["active_file_content"] = read_active_file_content(target)

    return scoped_context
