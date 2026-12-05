from __future__ import annotations

from typing import Any, Dict, Mapping, Optional


def build_heartbeat_stream_context(task: Any, context: Any) -> Dict[str, Any]:
    return {
        "stream_source": "heartbeat",
        "heartbeat_runtime_session_id": str(getattr(context, "session_id", "") or ""),
        "heartbeat_task_id": str(getattr(task, "task_id", "") or ""),
        "heartbeat_chat_file": str(getattr(context, "chat_file", "") or ""),
    }


def extract_stream_context(data: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    raw_context = data.get("_heartbeat_stream_context")
    if not isinstance(raw_context, Mapping):
        return None

    stream_source = str(raw_context.get("stream_source") or "").strip()
    if not stream_source:
        return None

    context = {"stream_source": stream_source}
    for key, value in raw_context.items():
        if key == "stream_source" or not str(key).startswith("heartbeat_"):
            continue
        normalized = str(value or "").strip()
        if normalized:
            context[str(key)] = normalized
    return context


def merge_stream_context(payload: Mapping[str, Any], stream_context: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    merged = dict(payload or {})
    if not isinstance(stream_context, Mapping):
        return merged

    stream_source = stream_context.get("stream_source")
    if stream_source not in (None, ""):
        merged["stream_source"] = stream_source
    for key, value in stream_context.items():
        if key == "stream_source" or not str(key).startswith("heartbeat_"):
            continue
        if value not in (None, ""):
            merged[str(key)] = value
    return merged
