"""
HeartbeatV2Config — Minimal, frozen config dataclass for Heartbeat V2.

Replaces the ad-hoc dict parsing in _start_v2() with a typed, validated
config object. Deliberately separate from the legacy HeartbeatRuntimeConfig
(324 lines, 12+ fields, nested planner config) to keep V2 lean.

See: docs/implementation-plans/T3-core-features/3-3-3/heartbeat-phase2-config-preemption.md
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional

# Canonical definition — heartbeat.py re-exports this for backward compat
DEFAULT_HEARTBEAT_PROMPT = (
    "Read HEARTBEAT.md if it exists in the workspace root. "
    "Follow its checklist strictly — execute unchecked items top-to-bottom. "
    "After completing each item, immediately patch HEARTBEAT.md to mark it [x]. "
    "Do not create separate checklists — HEARTBEAT.md IS your checklist. "
    "\n\n"
    "HANDOFF PROTOCOL: "
    "To delegate a task to another agent, include their relay tag "
    "(e.g., [!claude] or [!gem3]) at the END of your response. "
    "Do NOT say HEARTBEAT_OK when handing off — your work is not yet complete. "
    "After the handoff agent responds, you will get an immediate follow-up beat "
    "to review their response and continue your checklist from where you left off. "
    "You can safely pause mid-checklist to hand off, knowing you will resume. "
    "\n\n"
    "HANDOFF DELEGATION: "
    "When handing off, include a SPECIFIC task or question for the target agent "
    "in your response text BEFORE the relay tag. Example: 'Please review my "
    "analysis above and add any architectural insights I missed. [!gem3]' "
    "The target agent will ONLY respond to your request — they do NOT manage "
    "your checklist. HEARTBEAT.md is YOUR responsibility alone. Never expect "
    "the handoff target to read, continue, or modify your checklist. "
    "\n\n"
    "COMPLETION: "
    "Only reply with HEARTBEAT_OK when ALL items are marked [x] and no handoffs "
    "are pending. If all items are already checked, reply immediately with "
    "just: HEARTBEAT_OK — do not re-read the file multiple times."
)

_MIN_INTERVAL_SECONDS = 10


@dataclass(frozen=True)
class HeartbeatV2Config:
    """Immutable configuration for a single Heartbeat V2 instance."""

    agent_id: str
    chat_file: str = "default.json"
    interval_seconds: int = 1800
    prompt: str = DEFAULT_HEARTBEAT_PROMPT
    active_hours: Optional[Dict[str, str]] = field(default=None, repr=False)
    owner_agent_id: str = ""
    owner_agent_slug: str = ""
    max_beat_duration_seconds: int = 600
    circuit_breaker_strikes: int = 3

    @classmethod
    def from_dict(cls, agent_id: str, data: Mapping[str, Any]) -> "HeartbeatV2Config":
        """Parse from the raw config_data dict sent by the frontend/service.

        Applies safe defaults for every field — a malformed dict cannot crash
        V2 startup.
        """
        raw = dict(data or {})
        agent_id = str(agent_id or "").strip()
        if not agent_id:
            raise ValueError("HeartbeatV2Config requires a non-empty agent_id")

        # Interval: accept interval_minutes (frontend) or interval_seconds (internal)
        interval_seconds = _MIN_INTERVAL_SECONDS
        if "interval_seconds" in raw:
            try:
                interval_seconds = max(_MIN_INTERVAL_SECONDS, int(raw["interval_seconds"]))
            except (TypeError, ValueError):
                interval_seconds = 1800
        elif "interval_minutes" in raw:
            try:
                raw_mins = raw["interval_minutes"]
                mins = int(raw_mins) if raw_mins is not None else 30
                interval_seconds = max(_MIN_INTERVAL_SECONDS, mins * 60)
            except (TypeError, ValueError):
                interval_seconds = 1800
        else:
            interval_seconds = 1800

        # Chat file: accept "chat_file" or "chat" key
        chat_file = str(
            raw.get("chat_file") or raw.get("chat") or "default.json"
        ).strip() or "default.json"

        # Prompt
        prompt = str(raw.get("prompt") or "").strip() or DEFAULT_HEARTBEAT_PROMPT

        # Active hours: must be a dict with start/end string keys
        active_hours_raw = raw.get("active_hours")
        active_hours: Optional[Dict[str, str]] = None
        if isinstance(active_hours_raw, dict):
            start = str(active_hours_raw.get("start", "") or "").strip()
            end = str(active_hours_raw.get("end", "") or "").strip()
            if start and end:
                active_hours = {"start": start, "end": end}

        # Owner metadata
        owner_agent_id = str(
            raw.get("owner_agent_id") or raw.get("agent_id") or agent_id
        ).strip() or agent_id
        owner_agent_slug = str(raw.get("owner_agent_slug") or "").strip()

        # Beat duration cap
        max_beat_duration_seconds = 600
        if "max_beat_duration_seconds" in raw:
            try:
                max_beat_duration_seconds = max(30, int(raw["max_beat_duration_seconds"]))
            except (TypeError, ValueError):
                pass

        # Circuit breaker: consecutive degenerate/error beats before auto-pause
        circuit_breaker_strikes = 3
        if "circuit_breaker_strikes" in raw:
            try:
                circuit_breaker_strikes = max(1, int(raw["circuit_breaker_strikes"]))
            except (TypeError, ValueError):
                pass

        return cls(
            agent_id=agent_id,
            chat_file=chat_file,
            interval_seconds=interval_seconds,
            prompt=prompt,
            active_hours=active_hours,
            owner_agent_id=owner_agent_id,
            owner_agent_slug=owner_agent_slug,
            max_beat_duration_seconds=max_beat_duration_seconds,
            circuit_breaker_strikes=circuit_breaker_strikes,
        )

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to a plain dict for status responses and logging."""
        return {
            "agent_id": self.agent_id,
            "chat_file": self.chat_file,
            "interval_seconds": self.interval_seconds,
            "interval_minutes": self.interval_seconds // 60,
            "prompt": self.prompt,
            "active_hours": self.active_hours,
            "owner_agent_id": self.owner_agent_id,
            "owner_agent_slug": self.owner_agent_slug,
            "max_beat_duration_seconds": self.max_beat_duration_seconds,
            "circuit_breaker_strikes": self.circuit_breaker_strikes,
        }
