from __future__ import annotations

import html
from pathlib import Path
from typing import Any, Dict

import httpx


def build_heartbeat_status_block(status: Dict[str, Any], agent_id: str, chat_file: str) -> str:
    session = dict(status.get("session") or {})
    tasks = list(status.get("tasks") or [])
    if not session and not tasks:
        return ""

    safe_agent = html.escape(str(agent_id or "none"), quote=False)
    safe_chat = html.escape(str(Path(chat_file or "default.json").stem or "default"), quote=False)
    runtime_state = html.escape(str(session.get("runtime_state") or "idle"), quote=False)

    lines = [
        "",
        " <b>Heartbeat</b>",
        f"   Agent: <code>{safe_agent}</code>",
        f"   Chat: <code>{safe_chat}</code>",
        f"   State: <code>{runtime_state}</code>",
    ]

    active_task_id = str(session.get("active_task_id") or "").strip()
    if active_task_id:
        lines.append(f"   Active Task: <code>{html.escape(active_task_id, quote=False)}</code>")

    paused_reason = str(session.get("paused_reason") or "").strip()
    if paused_reason:
        lines.append(f"   Pause Reason: <code>{html.escape(paused_reason, quote=False)}</code>")

    active_task_count = sum(
        1
        for task in tasks
        if str(task.get("status") or "") in {"queued", "running", "waiting_authorization"}
    )
    if tasks:
        lines.append(f"   Tasks: <code>{len(tasks)}</code> total / <code>{active_task_count}</code> active")

    return "\n".join(lines)


async def fetch_heartbeat_status(server_port: int, agent_id: str, chat_file: str) -> Dict[str, Any]:
    if not agent_id:
        return {"ok": False, "error": "Missing agent_id"}

    timeout = httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(
                f"http://localhost:{server_port}/api/heartbeat/status",
                params={"agent_id": agent_id, "chat": chat_file},
            )
        payload = _coerce_json_payload(response)
        if response.status_code != 200:
            payload.setdefault("ok", False)
            payload.setdefault("error", f"HTTP {response.status_code}: {response.text}")
        return payload
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


async def execute_heartbeat_stop(
    server_port: int,
    agent_id: str,
    chat_file: str,
    force: bool = False,
) -> Dict[str, Any]:
    timeout = httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"http://localhost:{server_port}/api/heartbeat/stop",
                json={"agent_id": agent_id, "chat": chat_file, "force": bool(force)},
            )
        payload = _coerce_json_payload(response)
        if response.status_code != 200:
            payload.setdefault("ok", False)
            payload.setdefault("error", f"HTTP {response.status_code}: {response.text}")
        return payload
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def heartbeat_session_is_active(status: Dict[str, Any]) -> bool:
    session = dict(status.get("session") or {})
    runtime_state = str(session.get("runtime_state") or "").strip().lower()
    if runtime_state in {"running", "paused"}:
        return True
    return any(
        str(task.get("status") or "") in {"queued", "running", "waiting_authorization"}
        for task in (status.get("tasks") or [])
    )


def should_deliver_heartbeat_beat(*, decision_kind: str, message_delivery: str) -> bool:
    normalized_kind = str(decision_kind or "").strip().lower()
    normalized_delivery = str(message_delivery or "off").strip().lower()
    if normalized_kind == "alert":
        return True
    if normalized_kind == "message":
        return normalized_delivery == "deliver"
    return False


def build_heartbeat_beat_notification(beat: Dict[str, Any], *, agent_id: str, chat_file: str) -> str:
    payload = dict(beat or {})
    safe_agent = html.escape(str(agent_id or "none"), quote=False)
    safe_chat = html.escape(str(Path(chat_file or "default.json").stem or "default"), quote=False)
    safe_decision = html.escape(str(payload.get("decision_kind") or "planner"), quote=False)
    safe_summary = html.escape(str(payload.get("summary_line") or payload.get("decision_reason") or payload.get("last_error") or "Planner beat updated"), quote=False)
    safe_severity = html.escape(str(payload.get("alert_severity") or ""), quote=False)
    safe_code = html.escape(str(payload.get("alert_code") or ""), quote=False)
    safe_next_due_at = html.escape(str(payload.get("next_due_at") or ""), quote=False)
    beat_number = str(payload.get("beat_number") or payload.get("heartbeat_beat_number") or "").strip()

    lines = [
        " <b>Heartbeat Beat</b>",
        f"   Agent: <code>{safe_agent}</code>",
        f"   Chat: <code>{safe_chat}</code>",
    ]
    if beat_number:
        lines.append(f"   Beat: <code>{html.escape(beat_number, quote=False)}</code>")
    lines.append(f"   Decision: <code>{safe_decision}</code>")
    if safe_severity:
        lines.append(f"   Severity: <code>{safe_severity}</code>")
    if safe_code:
        lines.append(f"   Code: <code>{safe_code}</code>")
    lines.append(f"   Summary: {safe_summary}")
    if safe_next_due_at:
        lines.append(f"   Next Due: <code>{safe_next_due_at}</code>")
    return "\n".join(lines)


async def execute_heartbeat_approve(
    server_port: int,
    agent_id: str,
    task_id: str,
) -> Dict[str, Any]:
    timeout = httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"http://localhost:{server_port}/api/heartbeat/tasks/approve",
                json={"agent_id": agent_id, "task_id": task_id},
            )
        payload = _coerce_json_payload(response)
        if response.status_code != 200:
            payload.setdefault("ok", False)
            payload.setdefault("error", f"HTTP {response.status_code}: {response.text}")
        return payload
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


async def execute_heartbeat_reject(
    server_port: int,
    agent_id: str,
    task_id: str,
    reason: str = "Rejected via Telegram",
) -> Dict[str, Any]:
    timeout = httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"http://localhost:{server_port}/api/heartbeat/tasks/reject",
                json={"agent_id": agent_id, "task_id": task_id, "reason": reason},
            )
        payload = _coerce_json_payload(response)
        if response.status_code != 200:
            payload.setdefault("ok", False)
            payload.setdefault("error", f"HTTP {response.status_code}: {response.text}")
        return payload
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def extract_waiting_tasks(status: Dict[str, Any]) -> list[Dict[str, Any]]:
    """Extract tasks with waiting_authorization status from a heartbeat status payload."""
    return [
        task for task in (status.get("tasks") or [])
        if str(task.get("status") or "") == "waiting_authorization"
    ]


def _coerce_json_payload(response: httpx.Response) -> Dict[str, Any]:
    try:
        payload = response.json()
    except Exception:
        payload = {"ok": False, "error": response.text}
    return payload if isinstance(payload, dict) else {"ok": False, "error": "Invalid heartbeat response"}


__all__ = [
    "build_heartbeat_beat_notification",
    "build_heartbeat_status_block",
    "execute_heartbeat_approve",
    "execute_heartbeat_reject",
    "execute_heartbeat_stop",
    "extract_waiting_tasks",
    "fetch_heartbeat_status",
    "heartbeat_session_is_active",
    "should_deliver_heartbeat_beat",
]
