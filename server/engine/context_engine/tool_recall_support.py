from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from server.core.state_schema import ToolResult
from server.engine.context_engine.models import (
    MAX_PATHS,
    MAX_RETRIEVAL_TEXT_CHARS,
    MAX_SIGNAL_TAGS,
    MAX_SUMMARY_CHARS,
    MAX_SYMBOL_HINTS,
    MAX_TOTAL_RECALL_CHARS,
    ToolRecallPayload,
)

_SYMBOL_RE = re.compile(r"^\s*(?:async\s+def|def|class)\s+([A-Za-z_][A-Za-z0-9_]*)", re.MULTILINE)
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.{1,80})$", re.MULTILINE)
_SEARCH_PATH_RE = re.compile(r"^(?P<path>[^:\n]+?\.[A-Za-z0-9_./\\-]+):\d+:", re.MULTILINE)
_TEST_FAILURE_RE = re.compile(r"^(?:FAILED|ERROR)\s+([^\s].+)$", re.MULTILINE)
_SUMMARY_RE = re.compile(r"(?P<failed>\d+)\s+failed(?:,\s*(?P<passed>\d+)\s+passed)?", re.IGNORECASE)
_SIGNAL_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{1,40}")

_STOP_TAGS = {
    "the",
    "and",
    "with",
    "from",
    "that",
    "this",
    "tool",
    "file",
    "path",
    "line",
    "lines",
    "result",
    "results",
    "server",
    "engine",
    "tests",
    "test",
    "call",
}


def collect_paths(
    *,
    tool_name: str,
    params: Dict[str, Any],
    result: ToolResult,
    project_root: Path,
    max_paths: int = MAX_PATHS,
) -> List[str]:
    raw_paths: List[str] = []
    for key in ("path", "file", "directory", "filepath", "staged_filepath"):
        value = params.get(key)
        if isinstance(value, str) and value.strip():
            raw_paths.append(value)
    for key in ("paths", "files"):
        value = params.get(key)
        if isinstance(value, list):
            raw_paths.extend(str(item) for item in value if isinstance(item, str) and item.strip())
    raw_paths.extend(str(item) for item in list(getattr(result, "artifacts", []) or []) if str(item).strip())
    metadata = getattr(result, "metadata", None)
    if isinstance(metadata, dict):
        for key in ("filepath", "resolved_path"):
            value = metadata.get(key)
            if isinstance(value, str) and value.strip():
                raw_paths.append(value)
        diff = metadata.get("diff")
        if isinstance(diff, dict):
            for key in ("filepath", "resolved_path"):
                value = diff.get(key)
                if isinstance(value, str) and value.strip():
                    raw_paths.append(value)
    normalized: List[str] = []
    seen = set()
    for path in raw_paths:
        clean = normalize_path(path, project_root)
        if clean and clean not in seen:
            seen.add(clean)
            normalized.append(clean)
        if len(normalized) >= max_paths:
            break
    if not normalized and tool_name in {"read_dir", "list_directory"}:
        clean = normalize_path(str(params.get("directory") or params.get("path") or "."), project_root)
        if clean:
            normalized.append(clean)
    return normalized


def normalize_path(path_value: str, project_root: Path) -> str:
    if not path_value:
        return ""
    raw = str(path_value).strip().replace("\\", "/")
    try:
        path = Path(raw)
        root = project_root.resolve()
        if path.is_absolute():
            try:
                return path.resolve().relative_to(root).as_posix()
            except Exception:
                return path.as_posix()
        joined = (root / path).resolve()
        try:
            return joined.relative_to(root).as_posix()
        except Exception:
            return path.as_posix().lstrip("./")
    except Exception:
        return raw.lstrip("./")


def line_range_label(params: Dict[str, Any]) -> Tuple[str, Optional[int], Optional[int]]:
    start = params.get("start_line", params.get("offset"))
    end = params.get("end_line", params.get("limit"))
    try:
        start_i = int(start) if start is not None else None
    except Exception:
        start_i = None
    try:
        end_i = int(end) if end is not None else None
    except Exception:
        end_i = None
    if start_i is None and end_i is None:
        return "", None, None
    if start_i is not None and end_i is not None:
        return f":{start_i}-{end_i}", start_i, end_i
    if start_i is not None:
        return f":{start_i}-EOF", start_i, None
    return f":1-{end_i}", 1, end_i


def extract_symbol_hints(text: str, max_symbols: int = MAX_SYMBOL_HINTS) -> List[str]:
    if not text:
        return []
    hints: List[str] = []
    seen = set()
    for match in _SYMBOL_RE.findall(text):
        if match not in seen:
            seen.add(match)
            hints.append(match)
        if len(hints) >= max_symbols:
            return hints
    for heading in _HEADING_RE.findall(text):
        cleaned = cap_text(heading.strip(), 60)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            hints.append(cleaned)
        if len(hints) >= max_symbols:
            break
    return hints


def text_param_candidates(params: Dict[str, Any]) -> str:
    parts = []
    for key in ("search", "replace", "content", "old_string", "new_string"):
        value = params.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value)
    return "\n".join(parts)


def diff_stats(result: ToolResult) -> Tuple[int, int]:
    metadata = getattr(result, "metadata", None)
    if not isinstance(metadata, dict):
        return 0, 0
    diff = metadata.get("diff") if isinstance(metadata.get("diff"), dict) else metadata
    stats = diff.get("stats") if isinstance(diff, dict) else None
    if not isinstance(stats, dict):
        return 0, 0
    try:
        additions = int(stats.get("additions", 0) or 0)
    except Exception:
        additions = 0
    try:
        deletions = int(stats.get("deletions", 0) or 0)
    except Exception:
        deletions = 0
    return additions, deletions


def write_op(tool_name: str) -> str:
    if tool_name == "patch_file":
        return "patch"
    if tool_name in {"delete_file", "delete"}:
        return "delete"
    if tool_name == "append_file":
        return "append"
    if tool_name == "create_file":
        return "create"
    return "write"


def past_tense(op: str) -> str:
    return {
        "patch": "Patched",
        "delete": "Deleted",
        "append": "Appended to",
        "create": "Created",
        "write": "Wrote",
    }.get(op, "Updated")


def write_importance(tool_name: str, success: bool) -> str:
    if not success:
        return "critical"
    if tool_name in {"delete_file", "delete"}:
        return "critical"
    return "high"


def classify_terminal_command(command: str) -> str:
    lower = command.lower()
    if any(token in lower for token in ("pytest", "unittest", "nosetests", "vitest", "jest", "npm test", "pnpm test", "cargo test")):
        return "test"
    if any(token in lower for token in ("build", "tsc", "webpack", "vite build", "cargo build")):
        return "build"
    if any(token in lower for token in ("ruff", "flake8", "eslint", "mypy", "pylint", "black --check", "isort")):
        return "lint"
    if lower.startswith("git ") or " git " in lower:
        return "git"
    if any(token in lower for token in ("uvicorn", "flask run", "npm run dev", "serve", "python server.py", "py server.py")):
        return "server"
    return "other"


def terminal_highlights(output: str, command_type: str) -> List[str]:
    if not output:
        return []
    highlights: List[str] = []
    seen = set()
    if command_type == "test":
        for match in _TEST_FAILURE_RE.findall(output):
            if match not in seen:
                seen.add(match)
                highlights.append(cap_text(match, 120))
            if len(highlights) >= 4:
                return highlights
        summary_match = _SUMMARY_RE.search(output)
        if summary_match:
            summary = summary_match.group(0)
            if summary not in seen:
                highlights.append(cap_text(summary, 120))
        return highlights
    for line in output.splitlines():
        clean = line.strip()
        if not clean:
            continue
        lower = clean.lower()
        if any(token in lower for token in ("error", "failed", "exception", "traceback", "warning")):
            if clean not in seen:
                seen.add(clean)
                highlights.append(cap_text(clean, 120))
        if len(highlights) >= 4:
            break
    if not highlights:
        highlights.append(cap_text(first_meaningful_text(output), 120))
    return highlights


def terminal_importance(command_type: str, success: bool) -> str:
    if not success and command_type in {"test", "build", "lint", "server"}:
        return "critical"
    if not success:
        return "high"
    if command_type in {"test", "build", "lint", "git", "server"}:
        return "high"
    return "medium"


def extract_search_paths(output: str, max_paths: int = MAX_PATHS) -> List[str]:
    matches = []
    seen = set()
    for path_text in _SEARCH_PATH_RE.findall(output or ""):
        normalized = path_text.replace("\\", "/")
        if normalized not in seen:
            seen.add(normalized)
            matches.append(normalized)
        if len(matches) >= max_paths:
            break
    return matches


def search_match_count(output: str, fallback_count: int) -> int:
    if not output:
        return fallback_count
    match = re.search(r"Found\s+(\d+)\s+matches", output)
    if match:
        try:
            return int(match.group(1))
        except Exception:
            return fallback_count
    if "No matches found" in output:
        return 0
    return fallback_count


def signal_tags(*values: Any, max_tags: int = MAX_SIGNAL_TAGS) -> List[str]:
    tags: List[str] = []
    seen = set()
    for value in values:
        if not value:
            continue
        if isinstance(value, (list, tuple, set)):
            iterable: Iterable[Any] = value
        else:
            iterable = [value]
        for item in iterable:
            text = str(item)
            for token in _SIGNAL_TOKEN_RE.findall(text.replace("/", " ").replace("\\", " ")):
                normalized = token.lower().strip("_")
                if normalized in _STOP_TAGS or len(normalized) < 3:
                    continue
                if normalized not in seen:
                    seen.add(normalized)
                    tags.append(normalized)
                if len(tags) >= max_tags:
                    return tags
    return tags


def first_meaningful_text(text: str) -> str:
    if not text:
        return ""
    for line in text.splitlines():
        clean = line.strip()
        if clean:
            return cap_text(clean, 180)
    return ""


def cap_text(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    return text[: max(1, limit - 1)].rstrip() + "…"


def sanitize_summary_struct(summary_struct: Dict[str, Any]) -> Dict[str, Any]:
    cleaned: Dict[str, Any] = {}
    for key, value in summary_struct.items():
        if value in (None, "", [], {}):
            continue
        if key == "paths" and isinstance(value, list):
            cleaned[key] = [cap_text(str(item).replace("\\", "/"), 120) for item in value[:MAX_PATHS] if str(item).strip()]
            continue
        if key == "signal_tags" and isinstance(value, list):
            cleaned[key] = [cap_text(str(item).lower(), 40) for item in value[:MAX_SIGNAL_TAGS] if str(item).strip()]
            continue
        if key == "symbol_hints" and isinstance(value, list):
            cleaned[key] = [cap_text(str(item), 60) for item in value[:MAX_SYMBOL_HINTS] if str(item).strip()]
            continue
        if key == "highlights" and isinstance(value, list):
            cleaned[key] = [cap_text(str(item), 120) for item in value[:4] if str(item).strip()]
            continue
        if isinstance(value, str):
            cleaned[key] = cap_text(value, 160)
            continue
        cleaned[key] = value
    if "primary_path" in cleaned and "paths" in cleaned and cleaned["paths"] and cleaned["primary_path"] not in cleaned["paths"]:
        cleaned["paths"] = [cleaned["primary_path"], *cleaned["paths"][: MAX_PATHS - 1]]
    return cleaned


def payload_size(summary: str, retrieval_text: str, summary_struct: Dict[str, Any]) -> int:
    return len(summary) + len(retrieval_text) + len(json.dumps(summary_struct, sort_keys=True))


def finalize_payload(
    summary: str,
    retrieval_text: str,
    importance: str,
    summary_struct: Dict[str, Any],
) -> ToolRecallPayload:
    summary = cap_text(summary, MAX_SUMMARY_CHARS)
    retrieval_text = cap_text(retrieval_text, MAX_RETRIEVAL_TEXT_CHARS)
    summary_struct = sanitize_summary_struct(summary_struct)

    total = payload_size(summary, retrieval_text, summary_struct)
    if total > MAX_TOTAL_RECALL_CHARS:
        struct_size = len(json.dumps(summary_struct, sort_keys=True))
        remaining = MAX_TOTAL_RECALL_CHARS - len(summary) - struct_size
        retrieval_text = cap_text(retrieval_text, max(60, min(MAX_RETRIEVAL_TEXT_CHARS, remaining)))
        total = payload_size(summary, retrieval_text, summary_struct)

    for key in ("highlights", "symbol_hints", "signal_tags", "paths"):
        while total > MAX_TOTAL_RECALL_CHARS and isinstance(summary_struct.get(key), list) and summary_struct[key]:
            summary_struct[key] = summary_struct[key][:-1]
            if key == "paths" and summary_struct.get("paths"):
                summary_struct["primary_path"] = summary_struct["paths"][0]
            total = payload_size(summary, retrieval_text, summary_struct)

    if total > MAX_TOTAL_RECALL_CHARS:
        overflow = total - MAX_TOTAL_RECALL_CHARS
        retrieval_text = cap_text(retrieval_text, max(40, len(retrieval_text) - overflow))
        total = payload_size(summary, retrieval_text, summary_struct)

    if total > MAX_TOTAL_RECALL_CHARS:
        overflow = total - MAX_TOTAL_RECALL_CHARS
        summary = cap_text(summary, max(40, len(summary) - overflow))

    return ToolRecallPayload(
        summary=summary,
        retrieval_text=retrieval_text,
        importance=importance,
        summary_struct=summary_struct,
    )
