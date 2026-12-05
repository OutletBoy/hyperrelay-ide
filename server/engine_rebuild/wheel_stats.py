# Moved from server/engine/context_stats.py (engineimports part c, C1 + R1).
# Import changes: server.engine.token_counter -> server.engine_rebuild.wheel_tokens;
# server.engine.skill_loader (2 sites) -> server.engine_rebuild.skill_loader (moved in a1);
# server.engine.context_engine.history_stats -> server.engine_rebuild.history_stats (R1,
# passing the CheckpointManager snapshot already read at :555 so checkpoint_manager stays in part f).
# Remaining 7 lazy server.engine.* imports stay intact and allow-listed in test_engineimports.py.
# Comments/docstrings normalized to ASCII only (no runtime behaviour changes).
"""
Context Stats Engine for HyperRelay T1.2
=========================================
Calculates comprehensive token usage across ALL context sources
that get injected into every LLM request.

This mirrors the actual token accounting from llm_bridge.py's
_build_system_prompt() so the Context Wheel displays accurate usage.

Author: Cascade (PSA)
Phase: T1.2 -- Context Wheel Fix
"""

import hashlib
import json
import math
import os
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, Optional, Tuple, List

from server.core.locks import FileLockManager
from server.engine_rebuild.capabilities.resolver import resolve as resolve_capabilities
from server.engine_rebuild.wheel_tokens import estimate_tokens

# ============================================================================
# Hard floor for soft_token_limit. Setting the limit below this value causes
# premature checkpoint triggers because baseline overhead (system prompt,
# tools, skills, roles, memory ~11-12K) alone can exceed tiny budgets.
# This constant is the single source of truth -- imported by
# checkpoint_manager.py, server.py, and telegram_bridge.py.
# ============================================================================
ABSOLUTE_MIN_SOFT_LIMIT = 15000
MANIFEST_OVERHEAD_ESTIMATE = 2000
SOFT_LIMIT_ROUND_STEP = 5000


def compute_dynamic_soft_limit_min(
    baseline_overhead: int,
    model_limit: int,
) -> int:
    """
    Compute minimum safe soft_token_limit for meaningful checkpointing.

    The floor must exceed baseline injection overhead plus the expected
    post-checkpoint context view (manifest + recent window), otherwise
    summarization triggers too early and yields no effective compression.
    """
    try:
        from server.engine.context_utils import model_recent_budget
        recent_budget = model_recent_budget(max(1, int(model_limit or 0)))
    except Exception:
        recent_budget = 8000

    baseline = max(0, int(baseline_overhead or 0))
    buffer = recent_budget + MANIFEST_OVERHEAD_ESTIMATE
    dynamic_min = math.ceil((baseline + buffer) / SOFT_LIMIT_ROUND_STEP) * SOFT_LIMIT_ROUND_STEP
    return max(ABSOLUTE_MIN_SOFT_LIMIT, dynamic_min)


def get_baseline_overhead(
    project_root: str,
    relay_dir: str,
) -> int:
    """
    Calculate the total token cost of all non-chat context injected into every
    LLM request (system prompt, tools, rules, memory, SOUL, skills, etc.).

    This is intentionally lighter than get_comprehensive_context_stats() --
    it skips chat history, checkpoints, and manifest computation, making it
    safe to call on every message for the summarization trigger check.

    Args:
        project_root: Absolute path to the active project root.
        relay_dir: Absolute path to the relay directory.

    Returns:
        Estimated token count for all injected (non-chat) context.
    """
    baseline = 0
    pinpals_dir = os.path.join(project_root, ".pinpals") if project_root else ""

    # -- System Prompt Base (identity + OS + tool dialect + examples) --
    baseline += 850

    # -- Customizations (rules, workflows) --
    try:
        from server.engine.customizations import load_or_init_customizations
        customizations, _, _ = load_or_init_customizations(project_root, relay_dir)
        rules = customizations.get("rules", {})
        if rules.get("enabled", True):
            rules_text = rules.get("text", "").strip()
            if rules_text:
                baseline += estimate_tokens(rules_text)
        workflows = customizations.get("workflows", {})
        workflows_items = workflows.get("items", [])
        if workflows_items:
            baseline += estimate_tokens(json.dumps(workflows_items))
    except Exception:
        pass

    # -- Persistent Memory --
    try:
        from server.engine.persistent_memory import (
            load_or_init_memories,
            get_memories_for_injection,
        )
        memories, _, _ = load_or_init_memories(project_root, relay_dir)
        mem_text = get_memories_for_injection(memories, max_tokens=2000)
        if mem_text:
            baseline += estimate_tokens(mem_text)
    except Exception:
        pass

    # -- Continuous Learning --
    try:
        from server.engine.learning_store import (
            load_or_init_learning,
            get_learning_for_injection,
        )
        learning, _, _ = load_or_init_learning(project_root, relay_dir)
        learn_text = get_learning_for_injection(learning, max_tokens=1500)
        if learn_text:
            baseline += estimate_tokens(learn_text)
    except Exception:
        pass

    # -- SOUL --
    soul_path = os.path.join(pinpals_dir, "soul.json") if pinpals_dir else ""
    if soul_path and os.path.isfile(soul_path):
        try:
            with open(soul_path, "r", encoding="utf-8-sig") as f:
                soul_data = json.load(f)
            baseline += estimate_tokens(json.dumps(soul_data))
        except Exception:
            pass

    # -- Active Skills --
    try:
        from server.engine_rebuild.skill_loader import load_skills, get_or_build_snapshot
        loaded = load_skills(project_root)
        snapshot = get_or_build_snapshot(loaded, watcher_version=0)
        if snapshot.catalog_prompt:
            baseline += estimate_tokens(snapshot.catalog_prompt)
    except Exception:
        pass

    # -- Built-in Tool Definitions --
    try:
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        baseline += estimate_tokens(json.dumps(HYPERRELAY_TOOLS))
    except Exception:
        baseline += 8000  # Conservative fallback for 21 tool schemas

    # -- MCP Tool Schemas --
    try:
        from server.engine.mcp_bridge import get_all_mcp_tools
        mcp_tools = get_all_mcp_tools()
        if mcp_tools:
            baseline += estimate_tokens(json.dumps(mcp_tools))
    except Exception:
        pass

    # -- Role Definition (approximate) --
    baseline += 300

    return baseline


def _estimate_message_tokens(msg: Dict) -> int:
    """Estimate token count for a single chat message.

    Handles both string content (user messages with 'message' key) and
    multipart list content (AI messages with 'content' key containing
    thoughts, text, tool_use, and tool_result parts).
    """
    content = msg.get("message", "") or msg.get("content", "") or ""
    if isinstance(content, str):
        return estimate_tokens(content)
    if isinstance(content, list):
        tokens = 0
        for part in content:
            if not isinstance(part, dict):
                continue
            # T1.6 Bug 10 Fix: Only count 'type: text' parts.
            # _load_chat_history() extracts ONLY text parts and skips thoughts,
            # tool_use, and tool_result. The context wheel must match this
            # extraction to avoid inflated token counts. Thoughts alone can
            # be 3-5x the response size, causing the wheel to over-report.
            # Previous code used `if part.get("text"):` which matched BOTH
            # type:"text" AND type:"thought" (both have a "text" field).
            if part.get("type") == "text" and part.get("text"):
                tokens += estimate_tokens(part["text"])
        return tokens
    return 0


def estimate_chat_tokens(messages: List[Dict]) -> int:
    """Estimate chat tokens from message content only (no JSON envelope overhead)."""
    if not messages:
        return 0
    total = 0
    for msg in messages:
        if isinstance(msg, dict):
            total += _estimate_message_tokens(msg)
    return total


def _parse_timestamp_value(value: Any) -> Optional[float]:
    """
    Parse mixed timestamp formats into epoch seconds.

    Supports:
      - Unix timestamps (int/float or numeric strings)
      - ISO-8601 strings (including trailing 'Z')
    """
    if value is None:
        return None

    if isinstance(value, (int, float)):
        return float(value)

    text = str(value).strip()
    if not text:
        return None

    # Numeric timestamp strings
    numeric_chars = set("0123456789+-.eE")
    if all(ch in numeric_chars for ch in text):
        try:
            return float(text)
        except Exception:
            pass

    # ISO-8601 with optional trailing Z
    iso_text = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(iso_text)
    except Exception:
        return None

    try:
        return dt.timestamp()
    except Exception:
        return None


def get_recent_messages_since_checkpoint(
    messages: List[Dict],
    checkpoint_timestamp: Optional[str],
    fallback_start_index: Optional[int] = None,
    fallback_tail_count: int = 10,
) -> List[Dict]:
    """
    Return the unsummarized messages that exist after the last checkpoint.

    Priority order:
      1. **Index-based** (``fallback_start_index`` = ``last_checkpoint_message_count``).
         This is the ground truth: the checkpoint records exactly how many
         messages it summarized.  Everything after that index is unsummarized.
      2. **Timestamp-based** -- only used when no index is available.
         NOTE: the checkpoint creation timestamp (``datetime.now()``) is always
         *after* every existing message, so a naive ``> cutoff`` comparison
         returns only messages sent *after* the checkpoint was written, missing
         the recent-window messages that existed at checkpoint time but were
         intentionally kept unsummarized.
      3. **Tail fallback** -- last ``fallback_tail_count`` messages.

    Order is preserved (oldest -> newest).
    """
    if not messages:
        return []

    total = len(messages)

    # -- PRIMARY: Index-based (ground truth) --------------------------
    has_explicit_start_index = (
        isinstance(fallback_start_index, int)
        and not isinstance(fallback_start_index, bool)
        and fallback_start_index >= 0
    )
    if has_explicit_start_index:
        if fallback_start_index >= total:
            return []
        return list(messages[fallback_start_index:])

    # -- SECONDARY: Timestamp-based -----------------------------------
    if checkpoint_timestamp:
        cutoff = _parse_timestamp_value(checkpoint_timestamp)

        if cutoff is not None:
            first_recent_index = None
            for idx, msg in enumerate(messages):
                if not isinstance(msg, dict):
                    continue
                parsed_ts = _parse_timestamp_value(msg.get("timestamp"))
                if parsed_ts is not None and parsed_ts > cutoff:
                    first_recent_index = idx
                    break
            if first_recent_index is not None:
                return list(messages[first_recent_index:])
        else:
            # Unparseable cutoff -- try lexical comparison
            checkpoint_str = str(checkpoint_timestamp)
            lexical_recent = [
                msg for msg in messages
                if isinstance(msg, dict)
                and isinstance(msg.get("timestamp"), str)
                and msg.get("timestamp", "") > checkpoint_str
            ]
            if lexical_recent:
                return lexical_recent

    # -- TERTIARY: Tail fallback --------------------------------------
    if fallback_tail_count > 0:
        return list(messages[-min(total, fallback_tail_count):])

    return list(messages)


def get_comprehensive_context_stats(
    project_root: str,
    relay_dir: str,
    chat_file: str,
    model: str = "",
    chats_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Calculate token usage for every component injected into the LLM context.

    Args:
        project_root: Absolute path to the active project root.
        relay_dir: Absolute path to the relay directory.
        chat_file: Chat filename (e.g., "default.json").
        model: Model identifier for context limit lookup.
        chats_dir: Workspace-aware chats directory (passed from server.py global).

    Returns a dict with:
      - components: per-source token counts
      - total_tokens: sum of all component tokens (raw chat)
      - effective_tokens: what the AI actually sees (manifest + recent + injected)
      - has_manifest: whether checkpoints exist
      - messages_since_checkpoint: count of messages after last checkpoint
      - checkpoint_count: total checkpoints
      - limit: hard model context limit
      - soft_limit: configurable summarization threshold
      - percentage: effective_tokens / soft_limit * 100
      - raw_percentage: total_tokens / soft_limit * 100
    """

    components: Dict[str, int] = {
        "chat_history": 0,
        "system_prompt_base": 0,
        "rules": 0,
        "workflows": 0,
        "memory": 0,
        "learning": 0,
        "soul": 0,
        "skills": 0,
        "tools": 0,
        "mcp_tools": 0,
        "roles": 0,
        "manifest": 0,
    }

    pinpals_dir = os.path.join(project_root, ".pinpals") if project_root else ""
    if not chats_dir:
        chats_dir = os.path.join(relay_dir, "chats") if relay_dir else ""

    # -- 1. Chat History ------------------------------------------
    history = []
    chat_path = os.path.join(chats_dir, chat_file) if chats_dir else ""
    if chat_path and os.path.isfile(chat_path):
        try:
            # CRITICAL: Acquire file lock before reading.  On Windows,
            # open(path, 'w') truncates to 0 bytes immediately.  Without
            # locking, a concurrent write (revert, save) causes json.load()
            # to see an empty or partial file -> chat_history = 0.
            with FileLockManager.lock(chat_path):
                with open(chat_path, "r", encoding="utf-8-sig") as f:
                    raw = json.load(f)
            # Guard: chat file must be a list of messages
            history = raw if isinstance(raw, list) else []
            # Estimate tokens from all message content (uses shared helper
            # that handles both string and multipart list content)
            for msg in history:
                components["chat_history"] += _estimate_message_tokens(msg)
        except Exception as e:
            print(f"[Context Stats] Chat history error: {e}")

    # -- 2. System Prompt Base ------------------------------------
    # Approximate the identity block + OS environment + tool instructions
    # These are always present regardless of customizations
    # Identity (~100 tokens) + OS (~50) + Tool dialect (~500) + examples (~200)
    components["system_prompt_base"] = 850

    # -- 3. Customizations (rules, workflows, memory, learning) --
    try:
        from server.engine.customizations import load_or_init_customizations
        customizations, _, _ = load_or_init_customizations(project_root, relay_dir)

        # Rules
        rules = customizations.get("rules", {})
        if rules.get("enabled", True):
            rules_text = rules.get("text", "").strip()
            if rules_text:
                components["rules"] = estimate_tokens(rules_text)

        # Workflows
        workflows = customizations.get("workflows", {})
        workflows_items = workflows.get("items", [])
        if workflows_items:
            wf_text = json.dumps(workflows_items)
            components["workflows"] = estimate_tokens(wf_text)

    except Exception as e:
        print(f"[Context Stats] Customizations error: {e}")

    # -- 4. Persistent Memory ------------------------------------
    try:
        from server.engine.persistent_memory import (
            load_or_init_memories,
            get_memories_for_injection,
        )
        memories, _, _ = load_or_init_memories(project_root, relay_dir)
        mem_text = get_memories_for_injection(memories, max_tokens=2000)
        if mem_text:
            components["memory"] = estimate_tokens(mem_text)
    except Exception as e:
        print(f"[Context Stats] Memory error: {e}")

    # -- 5. Continuous Learning ----------------------------------
    try:
        from server.engine.learning_store import (
            load_or_init_learning,
            get_learning_for_injection,
        )
        learning, _, _ = load_or_init_learning(project_root, relay_dir)
        learn_text = get_learning_for_injection(learning, max_tokens=1500)
        if learn_text:
            components["learning"] = estimate_tokens(learn_text)
    except Exception as e:
        print(f"[Context Stats] Learning error: {e}")

    # -- 6. SOUL -------------------------------------------------
    soul_path = os.path.join(pinpals_dir, "soul.json") if pinpals_dir else ""
    if soul_path and os.path.isfile(soul_path):
        try:
            with open(soul_path, "r", encoding="utf-8-sig") as f:
                soul_data = json.load(f)
            soul_text = json.dumps(soul_data)
            components["soul"] = estimate_tokens(soul_text)
        except Exception as e:
            print(f"[Context Stats] Soul error: {e}")

    # -- 7. Active Skills ----------------------------------------
    try:
        from server.engine_rebuild.skill_loader import (
            load_skills,
            get_or_build_snapshot,
        )
        loaded = load_skills(project_root)
        snapshot = get_or_build_snapshot(loaded, watcher_version=0)
        if snapshot.catalog_prompt:
            components["skills"] = estimate_tokens(snapshot.catalog_prompt)
    except Exception as e:
        print(f"[Context Stats] Skills error: {e}")

    # -- 8. Built-in Tool Definitions ----------------------------
    try:
        from server.engine.provider_dialects import HYPERRELAY_TOOLS
        tools_text = json.dumps(HYPERRELAY_TOOLS)
        components["tools"] = estimate_tokens(tools_text)
    except Exception as e:
        print(f"[Context Stats] Tools error: {e}")

    # -- 9. MCP Tool Schemas -------------------------------------
    try:
        from server.engine.mcp_bridge import get_all_mcp_tools
        mcp_tools = get_all_mcp_tools()
        if mcp_tools:
            mcp_text = json.dumps(mcp_tools)
            components["mcp_tools"] = estimate_tokens(mcp_text)
    except Exception as e:
        print(f"[Context Stats] MCP tools error: {e}")

    # -- 10. Role Definition -------------------------------------
    # Approximate -- roles are typically 200-500 tokens
    # We can't know which role is active without agent context, so use a fixed estimate
    components["roles"] = 300

    # -- 11. Checkpoint Manifest ---------------------------------
    checkpoint_count = 0
    has_manifest = False
    manifest_tokens = 0
    last_checkpoint_time = None
    checkpoint_message_count: Optional[int] = None

    # Resolve chat-specific checkpoint directory (mirrors CheckpointManager._get_chat_id)
    chat_id = ""
    if chat_file:
        basename = Path(chat_file).stem
        hash_suffix = hashlib.md5(chat_file.encode()).hexdigest()[:8]
        chat_id = f"{basename}_{hash_suffix}"

    checkpoints_dir = os.path.join(pinpals_dir, "checkpoints", chat_id) if (pinpals_dir and chat_id) else ""
    if checkpoints_dir and os.path.isdir(checkpoints_dir):
        try:
            def _checkpoint_sort_key(filename: str) -> int:
                stem = Path(filename).stem
                suffix = stem.replace("checkpoint_", "", 1)
                try:
                    return int(suffix)
                except Exception:
                    return -1

            cp_files = sorted(
                [f for f in os.listdir(checkpoints_dir) if f.startswith("checkpoint_") and f.endswith(".json")],
                key=_checkpoint_sort_key,
            )
            checkpoint_count = len(cp_files)
            if cp_files:
                # Read the latest checkpoint for manifest tokens
                latest_cp = os.path.join(checkpoints_dir, cp_files[-1])
                with open(latest_cp, "r", encoding="utf-8-sig") as f:
                    cp_data = json.load(f)
                # T1.6 Self-Healing: Validate checkpoint is not empty/broken
                # (the empty compaction bug created checkpoints with 0 archived messages)
                _msg_count = cp_data.get("message_count", -1)
                _raw_msgs = cp_data.get("raw_messages")
                if _msg_count == 0 or (isinstance(_raw_msgs, list) and len(_raw_msgs) == 0):
                    # Empty checkpoint -- treat as no manifest
                    has_manifest = False
                    manifest_tokens = 0
                else:
                    has_manifest = True
                    if isinstance(_msg_count, int) and _msg_count >= 0:
                        checkpoint_message_count = _msg_count
                    manifest_text = cp_data.get("manifest", "") or cp_data.get("summary", "")
                    if manifest_text:
                        manifest_tokens = estimate_tokens(manifest_text)
                        components["manifest"] = manifest_tokens
                last_checkpoint_time = cp_data.get("timestamp") or cp_data.get("created_at")
        except Exception as e:
            print(f"[Context Stats] Checkpoint error: {e}")

    # Also try the CheckpointManager for more accurate data (state.json)
    checkpoint_snapshot: Dict[str, Any] = {}
    try:
        from server.engine.checkpoint_manager import CheckpointManager
        mgr = CheckpointManager(project_root, model=model, chat_file=chat_file)
        stats = mgr.get_stats()
        checkpoint_snapshot = {
            "checkpoint_count": int(stats.get("checkpoint_count", 0) or 0),
            "checkpoint_message_count": mgr.state.get("last_checkpoint_message_count"),
            "has_manifest": bool(mgr.state.get("current_manifest")),
            "manifest_text": mgr.state.get("current_manifest") or "",
        }
        checkpoint_count = max(checkpoint_count, stats.get("checkpoint_count", 0))
        # State is authoritative: checkpoint archives can exist after a revert,
        # but only state.current_manifest determines whether runtime compaction
        # is active for this chat.
        state_has_manifest = bool(stats.get("has_manifest"))
        if state_has_manifest:
            has_manifest = True
            _manifest_text = mgr.state.get("current_manifest", "")
            if _manifest_text:
                manifest_tokens = estimate_tokens(_manifest_text)
                components["manifest"] = manifest_tokens
            else:
                # Defensive: never keep stale file-derived manifest tokens when
                # state indicates active manifest but text is missing.
                manifest_tokens = 0
                components["manifest"] = 0
        else:
            # If state says no manifest, force clear any file-derived manifest
            # signal so post-revert stats reflect full raw history.
            has_manifest = False
            manifest_tokens = 0
            components["manifest"] = 0
            checkpoint_message_count = None
        # Fix key mismatch: get_stats() returns "last_updated", not
        # "last_checkpoint_time". Fall back so timestamp filtering works.
        _cp_time = stats.get("last_checkpoint_time") or stats.get("last_updated")
        if _cp_time:
            last_checkpoint_time = _cp_time
        _state_count = mgr.state.get("last_checkpoint_message_count")
        if isinstance(_state_count, int) and _state_count >= 0:
            checkpoint_message_count = _state_count
    except Exception:
        pass

    # ==============================================================
    # AGGREGATE CALCULATIONS
    # ==============================================================

    injected_tokens = (
        components["system_prompt_base"]
        + components["rules"]
        + components["workflows"]
        + components["memory"]
        + components["learning"]
        + components["soul"]
        + components["skills"]
        + components["tools"]
        + components["mcp_tools"]
        + components["roles"]
    )
    from server.engine_rebuild.history_stats import build_context_wheel_history_stats

    history_stats = build_context_wheel_history_stats(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=chat_file,
        model_name=model,
        system_prompt_tokens=injected_tokens,
        chats_dir=chats_dir,
        checkpoint_snapshot=checkpoint_snapshot,
    )
    history_result = history_stats["history_result"]
    has_manifest = bool(history_stats["has_manifest"])
    checkpoint_count = int(history_stats["checkpoint_count"])
    manifest_tokens = int(history_stats["manifest_tokens"])
    components["manifest"] = manifest_tokens
    components["chat_history"] = int(history_stats["visible_history_tokens"])
    chat_history_raw = int(history_stats["raw_history_tokens"])
    recent_msg_tokens = components["chat_history"]
    messages_since_checkpoint = int(history_stats["messages_since_checkpoint"])
    total_tokens = injected_tokens + chat_history_raw
    effective_tokens = injected_tokens + int(history_result.history_tokens)

    # Limits -- resolved capability profile (unknown model gets safe floor)
    model_limit = resolve_capabilities(model, {}, relay_dir=relay_dir).context_window

    soft_limit = 40000
    config_path = os.path.join(relay_dir, "config.json") if relay_dir else ""
    if config_path and os.path.isfile(config_path):
        try:
            with open(config_path, "r", encoding="utf-8-sig") as f:
                config = json.load(f)
            soft_limit = config.get("summarizer", {}).get("soft_token_limit", 40000)
        except Exception:
            pass

    # Auto-clamp soft_limit to model context window.
    # This ensures switching from a large-context model (Gemini 1M) to a smaller one
    # (Claude Haiku 200K) automatically bounds the displayed budget. The stored
    # config value is NOT modified -- switching back restores the user's preference.
    soft_limit = min(soft_limit, model_limit)

    # Dynamic floor (shared with trigger/API enforcement):
    # baseline + model-sized recent window + manifest overhead.
    dynamic_min = compute_dynamic_soft_limit_min(injected_tokens, model_limit)

    # Apply dynamic_min floor to displayed soft_limit so the wheel matches
    # the trigger's actual threshold. Without this, the wheel shows a phantom
    # 100% (e.g., 14K/10K) that the trigger silently overrides to 15K.
    soft_limit = max(soft_limit, dynamic_min)

    # Percentages against soft limit (now reflects the real effective threshold)
    effective_pct = min(100.0, (effective_tokens / soft_limit) * 100) if soft_limit > 0 else 0
    raw_pct = min(100.0, (total_tokens / soft_limit) * 100) if soft_limit > 0 else 0

    return {
        "tokens": total_tokens,
        "effective_tokens": effective_tokens,
        "has_manifest": has_manifest,
        "soft_limit": soft_limit,
        "limit": model_limit,
        "checkpoint_count": checkpoint_count,
        "percentage": round(effective_pct, 1),
        "raw_percentage": round(raw_pct, 1),
        "messages_since_checkpoint": messages_since_checkpoint,
        "components": components,
        "baseline_overhead": injected_tokens,
        "dynamic_min": dynamic_min,
        # T1.6 UX: Additional fields for frontend clarity
        "chat_history_raw": chat_history_raw,
        "recent_messages_tokens": recent_msg_tokens,
        "manifest_tokens": manifest_tokens,
        "tiered_history_tokens": int(history_result.history_tokens),
        "history_report": history_result.report,
    }
