from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from server.engine.token_counter import estimate_tokens


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest() if text else ""


def _build_working_memory_block(workspace_path: str, chat_file: str) -> tuple[str, int]:
    try:
        from server.engine.working_memory import WorkingMemory

        working_memory = WorkingMemory(workspace_path, chat_file=chat_file)
        prompt_block = working_memory.to_injection_block()
        item_count = (
            len(working_memory.state.get("files_edited", []))
            + len(working_memory.state.get("decisions", []))
        )
        return prompt_block, item_count
    except Exception as exc:
        print(f"[Ghost] Failed to load WorkingMemory: {exc}")
        return "", 0


def _build_artifact_block(
    workspace_path: str,
    chat_file: str,
    user_prompt: str,
    exclude_artifact_paths: Optional[List[str]],
) -> str:
    try:
        from server.engine.artifacts import get_artifact_manager

        base_name = Path(chat_file).stem
        safe_name = re.sub(r"[^a-zA-Z0-9_-]", "_", base_name) or "default"
        hash_suffix = hashlib.md5(chat_file.encode()).hexdigest()[:8]
        chat_id = f"{safe_name}_{hash_suffix}"
        artifact_manager = get_artifact_manager(workspace_path, chat_id)
        exclude_set = set(exclude_artifact_paths) if exclude_artifact_paths else None
        return artifact_manager.get_injection_context(
            prompt=user_prompt,
            exclude_paths=exclude_set,
        )
    except Exception as exc:
        print(f"[Phase35] Failed to load Artifacts: {exc}")
        return ""


def _populate_injection_report(
    injection_report_out: Dict[str, Any],
    identity_block: str,
    identity_report: Optional[Dict[str, Any]],
    working_memory_block: str,
    artifact_block: str,
) -> None:
    injection_report_out["identity"] = {
        **(identity_report or {}),
        "sha256": _hash_text(identity_block),
        "tokens_est": estimate_tokens(identity_block) if identity_block else 0,
    }
    injection_report_out["soul"] = {
        "sha256": _hash_text(identity_block),
        "tokens_est": estimate_tokens(identity_block) if identity_block else 0,
    }
    injection_report_out["working_memory"] = {
        "sha256": _hash_text(working_memory_block),
        "tokens_est": estimate_tokens(working_memory_block) if working_memory_block else 0,
    }
    injection_report_out["artifacts"] = {
        "sha256": _hash_text(artifact_block),
        "tokens_est": estimate_tokens(artifact_block) if artifact_block else 0,
    }


def build_system_prompt_with_runtime_context(
    workspace_path: str,
    base_prompt: str,
    chat_file: str = "default.json",
    user_prompt: str = "",
    *,
    exclude_artifact_paths: Optional[List[str]] = None,
    identity_block_override: Optional[str] = None,
    injection_report_out: Optional[Dict[str, Any]] = None,
    identity_report: Optional[Dict[str, Any]] = None,
) -> str:
    if identity_block_override is None:
        from server.engine.soul import SoulLoader

        identity_block = SoulLoader(workspace_path).get_prompt_block()
    else:
        identity_block = identity_block_override

    working_memory_block, working_memory_items = _build_working_memory_block(
        workspace_path,
        chat_file,
    )
    artifact_block = _build_artifact_block(
        workspace_path,
        chat_file,
        user_prompt,
        exclude_artifact_paths,
    )

    identity_status = "Yes" if identity_block else "No"
    artifact_status = "Yes" if artifact_block else "No"
    print(
        f"[Ghost] Injected: Identity({identity_status}) | Memory({working_memory_items} items) | Artifacts({artifact_status})"
    )

    if injection_report_out is not None:
        try:
            _populate_injection_report(
                injection_report_out,
                identity_block,
                identity_report,
                working_memory_block,
                artifact_block,
            )
        except Exception as exc:
            print(f"[Phase 10] Injection report failed (non-fatal): {exc}")

    parts = []
    if identity_block:
        parts.append(identity_block)
    if working_memory_block:
        parts.append(working_memory_block)
    if artifact_block:
        parts.append(artifact_block)
    parts.append(base_prompt)
    return "\n".join(parts)
