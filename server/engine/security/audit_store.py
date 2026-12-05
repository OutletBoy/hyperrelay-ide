from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict
from uuid import uuid4

from .models import ActionScanRequest, ActionScanVerdict


class ActionScannerAuditStore:
    def __init__(self, relay_dir: str):
        self.relay_dir = Path(relay_dir).resolve()

    def append(self, request: ActionScanRequest, verdict: ActionScanVerdict, *, policy_version: str) -> str:
        audit_id = uuid4().hex
        payload = {
            "audit_id": audit_id,
            "ts": datetime.now(timezone.utc).isoformat(),
            "policy_version": policy_version,
            "transport": request.transport,
            "interaction_mode": request.interaction_mode,
            "tool_name": request.tool_name,
            "sanitized_params_preview": _sanitize_params_preview(request.tool_params),
            "chat_id": request.chat_id,
            "session_id": request.session_id,
            "agent_id": request.agent_id,
            "project_root": request.project_root,
            "active_terminal_cwd": request.active_terminal_cwd,
            "auto_approve_requested": request.auto_approve_requested,
            "decision": verdict.to_dict(),
        }
        path = self._resolve_audit_path(request.project_root)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
        return audit_id

    def _resolve_audit_path(self, project_root: str) -> Path:
        project_id = hashlib.md5(str(project_root or "").encode("utf-8")).hexdigest()
        return self.relay_dir / "workspaces" / project_id / "security" / "security-events.jsonl"


def _sanitize_params_preview(tool_params: Dict[str, object]) -> Dict[str, object]:
    preview = {}
    sensitive_fragments = ("token", "secret", "password", "api_key", "authorization", "cookie", "ssh")
    for key, value in list((tool_params or {}).items())[:10]:
        key_text = str(key)
        if any(fragment in key_text.lower() for fragment in sensitive_fragments):
            preview[key_text] = "<redacted>"
            continue
        if isinstance(value, str):
            preview[key_text] = value if len(value) <= 160 else value[:157] + "..."
            continue
        if isinstance(value, (int, float, bool)) or value is None:
            preview[key_text] = value
            continue
        if isinstance(value, (list, tuple, set)):
            preview[key_text] = f"<{type(value).__name__}:{len(value)}>"
            continue
        if isinstance(value, dict):
            preview[key_text] = f"<dict:{len(value)}>"
            continue
        preview[key_text] = f"<{type(value).__name__}>"
    return preview
