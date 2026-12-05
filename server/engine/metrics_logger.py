"""
Phase 9: Observability & Metrics — Per-Turn Metrics Pipeline

Provides a durable JSONL metrics sink and a per-request metrics collector.
All functions are non-fatal: errors are swallowed and printed as warnings.

Usage:
    collector = TurnMetricsCollector()
    collector.record_tool_call("read_file", {"path": "foo.py"})
    collector.record_first_stream_event(time.time())
    collector.set_token_stats(token_stats_dict)

    metrics = collector.build_turn_metrics(
        session_id="abc", turn_id="20260206_190000_000000",
        agent_id="agent-1", agent_name="Gemini Flash",
        provider="google", model="gemini-2.0-flash",
        prompt_version="v2",
        request_start_ts=start, request_end_ts=end,
    )

    append_turn_metrics(relay_dir, session_id, metrics)
"""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


# ════════════════════════════════════════════════════════════════════════════
# Constants
# ════════════════════════════════════════════════════════════════════════════

MAX_LINES_PER_FILE = 10_000
MAX_ROTATED_AGE_DAYS = 7
MAX_REPEATED_EXAMPLES = 5
REPETITION_THRESHOLD = 3


# ════════════════════════════════════════════════════════════════════════════
# Tool Key Normalization
# ════════════════════════════════════════════════════════════════════════════

def _normalize_tool_key(tool_name: str, params: dict) -> str:
    """
    Build a stable normalized key for tool-call repetition detection.

    Rules:
        read_file          → read_file:{path}
        patch_file/write_file → write_file:{path}
        search/grep        → search:{query[:80]}
        run_terminal       → run_terminal:{command[:80]}
        remember/recall/forget → memory:{key}
        other              → {tool_name}:{first_param[:80]}
    """
    params = params or {}
    name = (tool_name or "").lower().strip()

    if name == "read_file":
        return f"read_file:{params.get('path', '')}"

    if name in ("patch_file", "write_file", "create_file"):
        return f"write_file:{params.get('path', params.get('file_path', ''))}"

    if name in ("search", "grep", "grep_search", "find_by_name"):
        query = str(params.get("query", params.get("pattern", "")))[:80]
        return f"search:{query}"

    if name in ("run_terminal", "execute_command", "run_command"):
        cmd = str(params.get("command", params.get("cmd", "")))[:80]
        return f"run_terminal:{cmd}"

    if name in ("remember", "recall", "forget"):
        return f"memory:{params.get('key', '')}"

    # Fallback: use first param value
    first_val = ""
    if params:
        first_key = next(iter(params), None)
        if first_key is not None:
            first_val = str(params[first_key])[:80]
    return f"{name}:{first_val}"


# ════════════════════════════════════════════════════════════════════════════
# TurnMetricsCollector
# ════════════════════════════════════════════════════════════════════════════

class TurnMetricsCollector:
    """
    Collects tool call + latency data during a single request.

    NOT thread-safe — one instance per request in the async handler.
    """

    def __init__(self) -> None:
        self._tool_calls: List[Dict[str, str]] = []  # [{tool, normalized_key}]
        self._first_stream_ts: Optional[float] = None
        self._token_stats: Optional[Dict[str, Any]] = None
        # Phase 11: Circuit breaker observability
        self._circuit_breaker_triggered: bool = False
        self._circuit_breaker_reason: Optional[str] = None

    def record_tool_call(self, tool_name: str, params: dict) -> None:
        """Record a tool execution with normalized key for repetition detection."""
        normalized = _normalize_tool_key(tool_name, params)
        self._tool_calls.append({
            "tool": tool_name or "unknown",
            "normalized_key": normalized,
        })

    def record_first_stream_event(self, ts: float) -> None:
        """Record timestamp of first user-visible stream event (TTFT)."""
        if self._first_stream_ts is None:
            self._first_stream_ts = ts

    def set_token_stats(self, stats: Dict[str, Any]) -> None:
        """Set token stats from _dump_debug_payload (single source of truth)."""
        self._token_stats = stats

    def record_circuit_breaker(self, reason: str) -> None:
        """Phase 11: Record that the circuit breaker fired during this turn."""
        self._circuit_breaker_triggered = True
        self._circuit_breaker_reason = reason

    def build_turn_metrics(
        self,
        session_id: str,
        turn_id: str,
        agent_id: str,
        agent_name: str,
        provider: str,
        model: str,
        prompt_version: str,
        request_start_ts: float,
        request_end_ts: float,
        result_type: str = "complete",
    ) -> Dict[str, Any]:
        """
        Build the final TurnMetrics dict for JSONL emission.

        Returns a flat dict with all required keys.
        """
        # ── Token metrics (from _dump_debug_payload) ──
        ts = self._token_stats or {}
        total_input_tokens = ts.get("total_input_tokens", 0)
        system_prompt_tokens = ts.get("system_prompt_tokens", 0)
        messages_tokens = ts.get("messages_tokens", 0)
        tools_tokens = ts.get("tools_tokens", 0)
        base_prompt_tokens = ts.get("base_prompt_tokens", 0)
        model_context_limit = ts.get("model_context_limit", 0)
        usage_percent = ts.get("usage_percent", 0.0)
        warning = ts.get("warning", False)
        danger = ts.get("danger", False)

        # ── Tool metrics ──
        total_tool_calls = len(self._tool_calls)
        key_counts: Counter = Counter(tc["normalized_key"] for tc in self._tool_calls)
        unique_tool_calls = len(key_counts)

        repeated_keys = {k: c for k, c in key_counts.items() if c >= REPETITION_THRESHOLD}
        repeated_tool_calls = sum(repeated_keys.values())
        repeated_tool_examples = sorted(repeated_keys.keys())[:MAX_REPEATED_EXAMPLES]

        # ── Latency ──
        total_duration_ms = int((request_end_ts - request_start_ts) * 1000)

        ttft_ms: Optional[int] = None
        if self._first_stream_ts is not None:
            ttft_ms = int((self._first_stream_ts - request_start_ts) * 1000)

        return {
            "timestamp": datetime.now().isoformat(),
            "session_id": session_id,
            "turn_id": turn_id,
            "agent_id": agent_id,
            "agent_name": agent_name,
            "provider": provider,
            "model": model,
            "prompt_version": prompt_version,
            "result_type": result_type,
            # Token metrics
            "total_input_tokens": total_input_tokens,
            "system_prompt_tokens": system_prompt_tokens,
            "messages_tokens": messages_tokens,
            "tools_tokens": tools_tokens,
            "base_prompt_tokens": base_prompt_tokens,
            "model_context_limit": model_context_limit,
            "usage_percent": usage_percent,
            # Tool metrics
            "tool_calls": total_tool_calls,
            "unique_tool_calls": unique_tool_calls,
            "repeated_tool_calls": repeated_tool_calls,
            "repeated_tool_examples": repeated_tool_examples,
            # Latency
            "time_to_first_token_ms": ttft_ms,
            "total_duration_ms": total_duration_ms,
            # Diagnostic flags
            "warning": warning,
            "danger": danger,
            # Phase 11: Circuit breaker
            "circuit_breaker_triggered": self._circuit_breaker_triggered,
            "circuit_breaker_reason": self._circuit_breaker_reason,
        }


# ════════════════════════════════════════════════════════════════════════════
# JSONL Sink — Durable Metrics Writer
# ════════════════════════════════════════════════════════════════════════════

def _count_lines(filepath: Path) -> int:
    """Count lines in a file. Returns 0 if file doesn't exist or on error."""
    try:
        if not filepath.exists():
            return 0
        with open(filepath, "r", encoding="utf-8") as f:
            return sum(1 for _ in f)
    except Exception:
        return 0


def _rotate_if_needed(filepath: Path, max_lines: int = MAX_LINES_PER_FILE) -> None:
    """
    If filepath exceeds max_lines, rename to a numbered rotation file.

    Example: session_abc.jsonl → session_abc_001.jsonl
    """
    try:
        if not filepath.exists():
            return
        line_count = _count_lines(filepath)
        if line_count < max_lines:
            return

        # Find next rotation number
        stem = filepath.stem  # e.g. "session_abc"
        parent = filepath.parent
        suffix = filepath.suffix  # ".jsonl"

        rotation_num = 1
        while (parent / f"{stem}_{rotation_num:03d}{suffix}").exists():
            rotation_num += 1

        rotated = parent / f"{stem}_{rotation_num:03d}{suffix}"
        filepath.rename(rotated)
    except Exception as e:
        print(f"⚠️ [Phase 9] Rotation failed (non-fatal): {e}")


def _prune_old_metrics(metrics_dir: Path, max_age_days: int = MAX_ROTATED_AGE_DAYS) -> None:
    """
    Delete rotated metrics files older than max_age_days.

    Only deletes files matching the *_NNN.jsonl rotation pattern.
    Never deletes the active (non-rotated) file.
    """
    try:
        if not metrics_dir.exists():
            return

        cutoff = time.time() - (max_age_days * 86400)

        for f in metrics_dir.iterdir():
            if not f.is_file():
                continue
            if not f.suffix == ".jsonl":
                continue
            # Only prune rotated files (contain _NNN before .jsonl)
            stem = f.stem
            parts = stem.rsplit("_", 1)
            if len(parts) < 2:
                continue
            try:
                int(parts[-1])  # Must be a number (rotation index)
            except ValueError:
                continue

            if f.stat().st_mtime < cutoff:
                f.unlink()
    except Exception as e:
        print(f"⚠️ [Phase 9] Pruning failed (non-fatal): {e}")


# Per-process flag: only prune once per session to avoid repeated FS scans
_pruning_done: set = set()


def append_turn_metrics(
    relay_dir: str,
    session_id: str,
    metrics: Dict[str, Any],
) -> Optional[str]:
    """
    Append a single turn metrics record to the session's JSONL file.

    - Creates relay/metrics/ directory if needed
    - Appends one JSON line to relay/metrics/session_{session_id}.jsonl
    - Implements rotation: if file exceeds MAX_LINES_PER_FILE, rotates
    - Prunes old rotated files on first write per session
    - NEVER raises — all errors are swallowed and printed as warnings.

    Returns:
        Path to the JSONL file on success, None on failure.
    """
    try:
        metrics_dir = Path(relay_dir) / "metrics"
        metrics_dir.mkdir(parents=True, exist_ok=True)

        # Prune old rotated files once per session per process
        if session_id not in _pruning_done:
            _pruning_done.add(session_id)
            _prune_old_metrics(metrics_dir)

        filename = f"session_{session_id}.jsonl"
        filepath = metrics_dir / filename

        # Rotate if needed before writing
        _rotate_if_needed(filepath)

        # Append one JSON line
        line = json.dumps(metrics, ensure_ascii=False, default=str)
        with open(filepath, "a", encoding="utf-8") as f:
            f.write(line + "\n")

        return str(filepath)

    except Exception as e:
        print(f"⚠️ [Phase 9] Metrics append failed (non-fatal): {e}")
        return None
