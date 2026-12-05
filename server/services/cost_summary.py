"""
T0 Cost Optimization: Cost Summary Service
============================================
Reads ``cost_telemetry.jsonl`` and aggregates cache performance stats
for the dashboard API endpoint.

Provides session-level, daily, weekly, and per-provider breakdowns.

Created: T0 Phase B — 2026-03-22
"""

from __future__ import annotations

import json
import os
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


def get_cost_data_dir(relay_dir: str) -> str:
    """Return the cost telemetry data directory path."""
    return os.path.join(relay_dir, "cost")


def get_jsonl_path(relay_dir: str) -> Path:
    """Return the path to the cost_telemetry.jsonl file."""
    return Path(get_cost_data_dir(relay_dir)) / "cost_telemetry.jsonl"


def read_telemetry_records(
    relay_dir: str,
    since: Optional[str] = None,
    provider: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Read telemetry records from JSONL, optionally filtered.

    Args:
        relay_dir: Path to the relay data directory.
        since: ISO timestamp string — only return records after this time.
        provider: Filter to a single provider name.

    Returns:
        List of telemetry record dicts, newest-first.
    """
    jsonl_path = get_jsonl_path(relay_dir)
    if not jsonl_path.exists():
        return []

    records: List[Dict[str, Any]] = []
    try:
        with open(jsonl_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue

                # Time filter
                if since and record.get("timestamp", "") < since:
                    continue

                # Provider filter
                if provider and record.get("provider", "") != provider:
                    continue

                records.append(record)
    except Exception as e:
        print(f"⚠️ [T0 Cost] Failed to read JSONL: {e}")
        return []

    # Newest first
    records.sort(key=lambda r: r.get("timestamp", ""), reverse=True)
    return records


def aggregate_summary(
    records: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Aggregate telemetry records into a summary payload.

    Returns a dict with:
        - totals: aggregate token counts and savings
        - by_provider: per-provider breakdown
        - by_day: daily breakdown (last 30 days)
        - record_count: number of records processed
    """
    if not records:
        return {
            "totals": _empty_totals(),
            "by_provider": {},
            "by_day": [],
            "record_count": 0,
        }

    # Accumulators
    totals = _empty_totals()
    by_provider: Dict[str, Dict[str, Any]] = defaultdict(_empty_totals)
    by_day: Dict[str, Dict[str, Any]] = defaultdict(_empty_totals)

    for r in records:
        _accumulate(totals, r)

        prov = r.get("provider", "unknown")
        _accumulate(by_provider[prov], r)

        ts = r.get("timestamp", "")
        day = ts[:10] if len(ts) >= 10 else "unknown"
        _accumulate(by_day[day], r)

    # Compute hit rates
    _finalize_hit_rate(totals)
    for v in by_provider.values():
        _finalize_hit_rate(v)
    for v in by_day.values():
        _finalize_hit_rate(v)

    # Sort days descending
    sorted_days = sorted(by_day.items(), key=lambda x: x[0], reverse=True)
    day_list = [{"date": k, **v} for k, v in sorted_days[:30]]

    return {
        "totals": totals,
        "by_provider": dict(by_provider),
        "by_day": day_list,
        "record_count": len(records),
    }


def _empty_totals() -> Dict[str, Any]:
    return {
        "total_input_tokens": 0,
        "cached_tokens": 0,
        "cache_write_tokens": 0,
        "uncached_tokens": 0,
        "output_tokens": 0,
        "estimated_savings_usd": 0.0,
        "request_count": 0,
        "cache_hit_rate": 0.0,
    }


def _safe_int(val: Any) -> int:
    """Coerce to int, returning 0 for non-numeric or missing values."""
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


def _safe_float(val: Any) -> float:
    """Coerce to float, returning 0.0 for non-numeric or missing values."""
    try:
        return float(val)
    except (TypeError, ValueError):
        return 0.0


def _accumulate(acc: Dict[str, Any], record: Dict[str, Any]) -> None:
    acc["total_input_tokens"] += _safe_int(record.get("total_input_tokens", 0))
    acc["cached_tokens"] += _safe_int(record.get("cached_tokens", 0))
    acc["cache_write_tokens"] += _safe_int(record.get("cache_write_tokens", 0))
    acc["uncached_tokens"] += _safe_int(record.get("uncached_tokens", 0))
    acc["output_tokens"] += _safe_int(record.get("output_tokens", 0))
    acc["estimated_savings_usd"] += _safe_float(record.get("estimated_savings_usd", 0.0))
    acc["request_count"] += 1


def _finalize_hit_rate(acc: Dict[str, Any]) -> None:
    total_in = acc.get("total_input_tokens", 0)
    cached = acc.get("cached_tokens", 0)
    acc["cache_hit_rate"] = round(cached / total_in, 4) if total_in > 0 else 0.0
    acc["estimated_savings_usd"] = round(acc["estimated_savings_usd"], 6)
