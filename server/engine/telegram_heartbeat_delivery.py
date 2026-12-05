from __future__ import annotations

from typing import Any, Awaitable, Callable, Dict, Mapping, Optional

from .telegram_heartbeat import build_heartbeat_beat_notification, should_deliver_heartbeat_beat


TelegramMirrorSender = Callable[[str], Awaitable[None]]


async def mirror_heartbeat_beat_summary(
    *,
    data: Mapping[str, Any],
    settings: Optional[dict],
    send_text: TelegramMirrorSender,
) -> bool:
    if not isinstance(data, Mapping):
        return False

    payload: Dict[str, Any] = dict(data)
    message_delivery = str((settings or {}).get("heartbeat_message_delivery") or "off").strip().lower()
    decision_kind = str(payload.get("decision_kind") or "").strip().lower()
    if not should_deliver_heartbeat_beat(decision_kind=decision_kind, message_delivery=message_delivery):
        return False

    notification = build_heartbeat_beat_notification(
        payload,
        agent_id=str(payload.get("agent_id") or ""),
        chat_file=str(payload.get("heartbeat_chat_file") or payload.get("chat_file") or ""),
    )
    if not notification:
        return False

    await send_text(notification)
    return True


__all__ = ["mirror_heartbeat_beat_summary"]
