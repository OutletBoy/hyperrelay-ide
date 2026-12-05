from __future__ import annotations

from pathlib import Path

from server.engine.storage_paths import pinpals_dir


HEARTBEAT_DIRNAME = "heartbeat"
QUEUE_FILENAME = "queue.json"
STATE_FILENAME = "state.json"
LEDGER_FILENAME = "ledger.json"
BEAT_JOURNAL_FILENAME = "beats.json"
PINS_FILENAME = "pins.json"
PIN_EVENTS_FILENAME = "pin_events.jsonl"


def resolve_heartbeat_dir(project_root: str) -> Path:
    target = pinpals_dir(project_root) / HEARTBEAT_DIRNAME
    target.mkdir(parents=True, exist_ok=True)
    return target


def resolve_queue_path(project_root: str) -> Path:
    return resolve_heartbeat_dir(project_root) / QUEUE_FILENAME


def resolve_state_path(project_root: str) -> Path:
    return resolve_heartbeat_dir(project_root) / STATE_FILENAME


def resolve_ledger_path(project_root: str) -> Path:
    return resolve_heartbeat_dir(project_root) / LEDGER_FILENAME


def resolve_beat_journal_path(project_root: str) -> Path:
    return resolve_heartbeat_dir(project_root) / BEAT_JOURNAL_FILENAME


def resolve_pins_path(project_root: str) -> Path:
    return resolve_heartbeat_dir(project_root) / PINS_FILENAME


def resolve_pin_events_path(project_root: str) -> Path:
    return resolve_heartbeat_dir(project_root) / PIN_EVENTS_FILENAME


def resolve_workspace_heartbeat_md_path(project_root: str) -> Path:
    return Path(project_root).resolve() / "HEARTBEAT.md"
