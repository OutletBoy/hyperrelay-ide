from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from server.core.state_schema import ToolResult
from server.engine.context_engine.freshness_sources import read_disk_snapshot, slice_snapshot
from server.engine.context_engine.models import MAX_PATHS, ToolRecallPayload
from server.engine.context_engine.tool_recall_support import (
    cap_text,
    classify_terminal_command,
    collect_paths,
    diff_stats,
    extract_search_paths,
    extract_symbol_hints,
    finalize_payload,
    first_meaningful_text,
    line_range_label,
    normalize_path,
    past_tense,
    search_match_count,
    signal_tags,
    terminal_highlights,
    terminal_importance,
    text_param_candidates,
    write_importance,
    write_op,
)

READ_TOOLS = {"read_file", "read_multiple_files", "read_files"}
LIST_TOOLS = {"read_dir", "list_directory"}
WRITE_TOOLS = {"write_file", "create_file", "append_file"}
PATCH_TOOLS = {"patch_file"}
DELETE_TOOLS = {"delete_file", "delete"}
TERMINAL_TOOLS = {"run_terminal", "shell", "exec"}
SEARCH_TOOLS = {"search", "codebase_search", "find_by_name", "grep_search"}


def build_payload_by_tool(
    *,
    tool_name: str,
    params: Dict[str, Any],
    result: ToolResult,
    project_root: Path,
    call_id: str,
    status: Optional[str],
) -> ToolRecallPayload:
    status_value = status or ("success" if bool(result.success) else "error")
    paths = collect_paths(tool_name=tool_name, params=params, result=result, project_root=project_root)
    primary_path = paths[0] if paths else ""

    if status_value == "skipped":
        return finalize_payload(*build_skipped_payload(tool_name, params, primary_path, paths, call_id))
    if status_value == "rejected":
        return finalize_payload(*build_rejected_payload(tool_name, params, primary_path, paths, call_id))
    if tool_name in READ_TOOLS:
        return finalize_payload(*build_read_payload(tool_name, params, result, primary_path, paths, call_id, project_root))
    if tool_name in LIST_TOOLS:
        return finalize_payload(*build_list_payload(tool_name, params, result, primary_path, paths, call_id))
    if tool_name in WRITE_TOOLS | PATCH_TOOLS | DELETE_TOOLS:
        return finalize_payload(*build_write_payload(tool_name, params, result, primary_path, paths, call_id, status_value, project_root))
    if tool_name in TERMINAL_TOOLS:
        return finalize_payload(*build_terminal_payload(tool_name, params, result, primary_path, paths, call_id, status_value))
    if tool_name in SEARCH_TOOLS:
        return finalize_payload(*build_search_payload(tool_name, params, result, primary_path, paths, call_id, status_value))
    return finalize_payload(*build_generic_payload(tool_name, params, result, primary_path, paths, call_id, status_value))


def build_skipped_payload(
    tool_name: str,
    params: Dict[str, Any],
    primary_path: str,
    paths: List[str],
    call_id: str,
) -> Tuple[str, str, str, Dict[str, Any]]:
    reason = str(params.get("skip_reason") or "duplicate_operation")
    target = primary_path or str(params.get("query") or tool_name)
    if reason == "loop_detection":
        summary = f"↩️ {tool_name} skipped — loop detection guard"
        retrieval = f"Skipped {tool_name} because loop detection triggered after repeated proposals. Target: {target}."
        intent = "loop_detection"
    else:
        summary = f"↩️ {tool_name} skipped — duplicate operation ({target})"
        retrieval = (
            f"Skipped duplicate {tool_name} call because the same parameters were already executed earlier in this session. "
            f"Target: {target}."
        )
        intent = "duplicate_prevention"
    summary_struct = {
        "tool_name": tool_name,
        "op": "skip",
        "status": "skipped",
        "success": True,
        "intent": intent,
        "primary_path": primary_path,
        "paths": paths,
        "freshness": "stable_session_fact",
        "skip_reason": reason,
        "signal_tags": signal_tags(tool_name, primary_path, params.get("query", ""), reason, "skip"),
        "call_id": call_id,
    }
    return summary, retrieval, "low", summary_struct


def build_rejected_payload(
    tool_name: str,
    params: Dict[str, Any],
    primary_path: str,
    paths: List[str],
    call_id: str,
) -> Tuple[str, str, str, Dict[str, Any]]:
    target = primary_path or str(params.get("query") or tool_name)
    summary = f"🚫 {tool_name} rejected — {target}"
    retrieval = f"User rejected tool call {tool_name}. Target: {target}. This is a stable session fact and should not be retried automatically."
    summary_struct = {
        "tool_name": tool_name,
        "op": "rejected",
        "status": "rejected",
        "success": False,
        "intent": "tool_rejection",
        "primary_path": primary_path,
        "paths": paths,
        "freshness": "stable_session_fact",
        "signal_tags": signal_tags(tool_name, primary_path, params.get("query", ""), "rejected"),
        "call_id": call_id,
    }
    return summary, retrieval, "medium", summary_struct


def build_read_payload(
    tool_name: str,
    params: Dict[str, Any],
    result: ToolResult,
    primary_path: str,
    paths: List[str],
    call_id: str,
    project_root: Path,
) -> Tuple[str, str, str, Dict[str, Any]]:
    line_label, line_start, line_end = line_range_label(params)
    symbols = extract_symbol_hints(result.output)
    target = primary_path or "unknown"
    symbol_text = f" — symbols: {', '.join(symbols[:3])}" if symbols else ""
    summary = f"📖 {tool_name}({target}{line_label}){symbol_text}"
    retrieval = f"Read {target}{line_label or ' (full file)'}."
    if symbols:
        retrieval += f" Symbol hints: {', '.join(symbols)}."
    retrieval += " Revalidate before acting because read results can go stale."
    summary_struct = {
        "tool_name": tool_name,
        "op": "read",
        "status": "success" if result.success else "error",
        "success": bool(result.success),
        "intent": "file_read",
        "primary_path": target,
        "paths": paths,
        "freshness": "revalidate_before_acting",
        "signal_tags": signal_tags(tool_name, target, *symbols),
        "symbol_hints": symbols,
        "line_start": line_start,
        "line_end": line_end,
        "call_id": call_id,
    }
    summary_struct.update(
        _build_read_observation_fields(
            project_root=project_root,
            target=target,
            content=result.output,
            line_start=line_start,
            line_end=line_end,
        )
    )
    return summary, retrieval, "medium", summary_struct


def build_list_payload(
    tool_name: str,
    params: Dict[str, Any],
    result: ToolResult,
    primary_path: str,
    paths: List[str],
    call_id: str,
) -> Tuple[str, str, str, Dict[str, Any]]:
    entries = [line.strip() for line in result.output.splitlines()[1:] if line.strip()]
    preview_entries = [item.split()[-1] if item.split() else item for item in entries[:4]]
    target = primary_path or normalize_path(str(params.get("directory") or params.get("path") or "."), Path.cwd())
    summary = f"📁 {tool_name}({target}) — {len(entries)} entries"
    retrieval = f"Listed directory {target}. Entry count: {len(entries)}."
    if preview_entries:
        retrieval += f" Top entries: {', '.join(preview_entries)}."
    retrieval += " Revalidate before acting because directory contents can change."
    summary_struct = {
        "tool_name": tool_name,
        "op": "list",
        "status": "success" if result.success else "error",
        "success": bool(result.success),
        "intent": "directory_listing",
        "primary_path": target,
        "paths": paths or ([target] if target else []),
        "freshness": "revalidate_before_acting",
        "signal_tags": signal_tags(tool_name, target, *preview_entries),
        "entry_count": len(entries),
        "call_id": call_id,
    }
    return summary, retrieval, "low", summary_struct


def build_write_payload(
    tool_name: str,
    params: Dict[str, Any],
    result: ToolResult,
    primary_path: str,
    paths: List[str],
    call_id: str,
    status_value: str,
    project_root: Path,
) -> Tuple[str, str, str, Dict[str, Any]]:
    target = primary_path or "unknown"
    additions, deletions = diff_stats(result)
    symbols = extract_symbol_hints(text_param_candidates(params))
    status_icon = "✅" if result.success else "❌"
    op = write_op(tool_name)
    summary_tail = f" — +{additions}/-{deletions} lines" if additions or deletions else ""
    summary = f"{status_icon} {tool_name}({target}){summary_tail}"
    retrieval = f"{past_tense(op)} {target}."
    if additions or deletions:
        retrieval += f" Diff +{additions}/-{deletions}."
    if symbols:
        retrieval += f" Symbol hints: {', '.join(symbols)}."
    if result.success:
        retrieval += " This remains valid until the file changes again."
    else:
        retrieval += f" Operation failed with error evidence: {first_meaningful_text(result.error or result.output)}."
    freshness = "stable_until_file_changes" if result.success else "stable_session_fact"
    summary_struct = {
        "tool_name": tool_name,
        "op": op,
        "status": status_value,
        "success": bool(result.success),
        "intent": "code_modification" if tool_name not in DELETE_TOOLS else "file_deletion",
        "primary_path": target,
        "paths": paths,
        "freshness": freshness,
        "signal_tags": signal_tags(tool_name, target, *symbols, op),
        "symbol_hints": symbols,
        "additions": additions,
        "deletions": deletions,
        "call_id": call_id,
    }
    summary_struct.update(
        _build_write_observation_fields(
            project_root=project_root,
            target=target,
            params=params,
            result=result,
            op=op,
        )
    )
    return summary, retrieval, write_importance(tool_name, result.success), summary_struct


def build_terminal_payload(
    tool_name: str,
    params: Dict[str, Any],
    result: ToolResult,
    primary_path: str,
    paths: List[str],
    call_id: str,
    status_value: str,
) -> Tuple[str, str, str, Dict[str, Any]]:
    command = str(params.get("command") or params.get("cmd") or "").strip()
    command_type = classify_terminal_command(command)
    highlights = terminal_highlights(result.output or result.error or "", command_type)
    command_preview = cap_text(command, 72)
    summary = f"{'❌' if not result.success else '✅'} {tool_name}({command_type}) — {command_preview}"
    retrieval = f"Ran terminal command ({command_type})."
    if not result.success:
        retrieval += " Command failed."
    if highlights:
        retrieval += f" Key output: {'; '.join(highlights)}."
    summary_struct = {
        "tool_name": tool_name,
        "op": "terminal",
        "status": status_value,
        "success": bool(result.success),
        "intent": "terminal_execution",
        "primary_path": primary_path,
        "paths": paths,
        "freshness": "stable_session_fact",
        "signal_tags": signal_tags(tool_name, command_type, command_preview, *highlights),
        "command_type": command_type,
        "command_preview": command_preview,
        "highlights": highlights,
        "call_id": call_id,
    }
    return summary, retrieval, terminal_importance(command_type, result.success), summary_struct


def build_search_payload(
    tool_name: str,
    params: Dict[str, Any],
    result: ToolResult,
    primary_path: str,
    paths: List[str],
    call_id: str,
    status_value: str,
) -> Tuple[str, str, str, Dict[str, Any]]:
    query = str(params.get("query") or params.get("q") or "").strip()
    matched_paths = extract_search_paths(result.output)
    path_list = matched_paths or paths
    primary = path_list[0] if path_list else primary_path
    match_count = search_match_count(result.output, len(matched_paths))
    summary = f"🔎 {tool_name}({query or 'query'}) — {match_count} match{'es' if match_count != 1 else ''}"
    retrieval = f"Searched for {query!r}."
    if match_count:
        retrieval += f" Found {match_count} matches."
    if path_list:
        retrieval += f" Top paths: {', '.join(path_list[:MAX_PATHS])}."
    retrieval += " Revalidate before acting because search results can become stale."
    summary_struct = {
        "tool_name": tool_name,
        "op": "search",
        "status": status_value,
        "success": bool(result.success),
        "intent": "code_search",
        "primary_path": primary,
        "paths": path_list[:MAX_PATHS],
        "freshness": "revalidate_before_acting",
        "signal_tags": signal_tags(tool_name, query, *path_list[:4]),
        "query": cap_text(query, 120),
        "match_count": match_count,
        "call_id": call_id,
    }
    importance = "medium" if match_count > 0 else "low"
    if not result.success:
        importance = "high"
        summary_struct["freshness"] = "stable_session_fact"
    return summary, retrieval, importance, summary_struct


def build_generic_payload(
    tool_name: str,
    params: Dict[str, Any],
    result: ToolResult,
    primary_path: str,
    paths: List[str],
    call_id: str,
    status_value: str,
) -> Tuple[str, str, str, Dict[str, Any]]:
    target = primary_path or str(params.get("query") or tool_name)
    summary = f"{'✅' if result.success else '❌'} {tool_name} — {target}"
    retrieval = f"Tool {tool_name} {'succeeded' if result.success else 'failed'} for target {target}."
    detail = first_meaningful_text(result.output if result.success else result.error or result.output)
    if detail:
        retrieval += f" Detail: {detail}."
    summary_struct = {
        "tool_name": tool_name,
        "op": "generic",
        "status": status_value,
        "success": bool(result.success),
        "intent": "generic_tool",
        "primary_path": primary_path,
        "paths": paths,
        "freshness": "stable_session_fact",
        "signal_tags": signal_tags(tool_name, target),
        "call_id": call_id,
    }
    importance = "medium" if result.success else "high"
    return summary, retrieval, importance, summary_struct


def _build_read_observation_fields(
    *,
    project_root: Path,
    target: str,
    content: str,
    line_start: Optional[int],
    line_end: Optional[int],
) -> Dict[str, Any]:
    if not target or not content:
        return {}
    disk_snapshot = read_disk_snapshot(project_root=str(project_root), path=target)
    comparison_snapshot = slice_snapshot(disk_snapshot, line_start=line_start, line_end=line_end)
    observed_hash = _hash_text(content)
    observed_source = "disk" if comparison_snapshot.exists and comparison_snapshot.content_hash == observed_hash else "staged"
    return {
        "observed_hash": observed_hash,
        "observed_mtime_ns": disk_snapshot.mtime_ns,
        "observed_size": len(content.encode("utf-8")),
        "observed_source": observed_source,
    }


def _build_write_observation_fields(
    *,
    project_root: Path,
    target: str,
    params: Dict[str, Any],
    result: ToolResult,
    op: str,
) -> Dict[str, Any]:
    if not target or not result.success:
        return {}
    metadata = result.metadata if isinstance(result.metadata, dict) else {}
    if not bool(metadata.get("staged")):
        disk_snapshot = read_disk_snapshot(project_root=str(project_root), path=target)
        if op == "delete" or disk_snapshot.exists:
            return {
                "observed_hash": disk_snapshot.content_hash,
                "observed_mtime_ns": disk_snapshot.mtime_ns,
                "observed_size": disk_snapshot.size,
                "observed_source": "disk",
            }
        return {}
    if op in {"write", "create"}:
        content = str(params.get("content") or "")
        if content:
            return {
                "observed_hash": _hash_text(content),
                "observed_mtime_ns": 0,
                "observed_size": len(content.encode("utf-8")),
                "observed_source": "staged",
            }
    return {}


def _hash_text(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()
