"""
T0 Cost Optimization: Cache Telemetry
======================================
Parse and log cache performance from provider API responses.
Tracks cache hit rates, tokens saved, and estimated cost savings per provider.

Each provider adapter calls the appropriate ``parse_*_usage()`` after receiving
a response.  The returned ``CacheTelemetry`` is logged to console and optionally
appended to ``data/cost_telemetry.jsonl`` via ``log_cache_telemetry()``.

Created: T0 Phase A — 2026-03-22
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional


# ════════════════════════════════════════════════════════════════════════════
# Data Model
# ════════════════════════════════════════════════════════════════════════════

@dataclass
class CacheTelemetry:
    """Unified cache telemetry record across all providers."""

    provider: str
    model: str
    total_input_tokens: int = 0
    cached_tokens: int = 0            # Tokens served from cache (read)
    cache_write_tokens: int = 0       # Tokens written to cache (Anthropic only)
    uncached_tokens: int = 0          # Tokens processed fresh (no cache)
    output_tokens: int = 0
    estimated_savings_usd: float = 0.0

    @property
    def cache_hit_rate(self) -> float:
        """Fraction of input tokens served from cache (0.0–1.0)."""
        if self.total_input_tokens <= 0:
            return 0.0
        return self.cached_tokens / self.total_input_tokens


# ════════════════════════════════════════════════════════════════════════════
# Provider-Specific Pricing (per 1M tokens, USD)
# Used only for *estimated* savings — not billing-accurate.
# ════════════════════════════════════════════════════════════════════════════

_PRICING: Dict[str, Dict[str, float]] = {
    # {model_prefix: {input, cache_read, cache_write, output}}
    "claude-opus-4": {"input": 5.00, "cache_read": 0.50, "cache_write": 6.25, "output": 25.00},
    "claude-sonnet-4": {"input": 3.00, "cache_read": 0.30, "cache_write": 3.75, "output": 15.00},
    "claude-haiku-4": {"input": 0.80, "cache_read": 0.08, "cache_write": 1.00, "output": 4.00},
    "claude-3": {"input": 3.00, "cache_read": 0.30, "cache_write": 3.75, "output": 15.00},
    # OpenAI: cache read = 50% off, no write fee
    "gpt-5": {"input": 2.50, "cache_read": 1.25, "cache_write": 2.50, "output": 10.00},
    "gpt-4o": {"input": 2.50, "cache_read": 1.25, "cache_write": 2.50, "output": 10.00},
    "o3": {"input": 2.50, "cache_read": 1.25, "cache_write": 2.50, "output": 10.00},
    # Gemini: cache read = 90% off
    "gemini-2.5-flash": {"input": 0.30, "cache_read": 0.03, "cache_write": 0.30, "output": 2.50},
    "gemini-2.5-pro": {"input": 1.25, "cache_read": 0.125, "cache_write": 1.25, "output": 10.00},
    "gemini-3": {"input": 0.50, "cache_read": 0.05, "cache_write": 0.50, "output": 3.00},
    "gemini-2.0": {"input": 0.10, "cache_read": 0.025, "cache_write": 0.10, "output": 0.40},
    # xAI: auto-cache, pricing approximate
    "grok-4": {"input": 2.00, "cache_read": 1.00, "cache_write": 2.00, "output": 6.00},
    "grok-3": {"input": 3.00, "cache_read": 1.50, "cache_write": 3.00, "output": 15.00},
    # DeepSeek: cache hit = ~90% off
    "deepseek": {"input": 0.14, "cache_read": 0.014, "cache_write": 0.14, "output": 0.28},
}

_DEFAULT_PRICING = {"input": 1.00, "cache_read": 0.50, "cache_write": 1.00, "output": 5.00}


def _get_pricing(model: str) -> Dict[str, float]:
    """Look up approximate pricing by model prefix match."""
    model_lower = model.lower()
    for prefix, pricing in _PRICING.items():
        if prefix in model_lower:
            return pricing
    return _DEFAULT_PRICING


def _estimate_savings(telemetry: CacheTelemetry) -> float:
    """Estimate USD saved by caching vs. full-price input."""
    pricing = _get_pricing(telemetry.model)
    per_token = 1 / 1_000_000  # Convert per-1M to per-token

    cost_without_cache = telemetry.total_input_tokens * pricing["input"] * per_token
    cost_with_cache = (
        telemetry.cached_tokens * pricing["cache_read"] * per_token
        + telemetry.cache_write_tokens * pricing["cache_write"] * per_token
        + telemetry.uncached_tokens * pricing["input"] * per_token
    )
    return max(0.0, cost_without_cache - cost_with_cache)


# ════════════════════════════════════════════════════════════════════════════
# Provider Parsers
# ════════════════════════════════════════════════════════════════════════════

def parse_anthropic_usage(
    model: str,
    message_start_usage: Optional[Dict[str, Any]] = None,
    message_delta_usage: Optional[Dict[str, Any]] = None,
) -> CacheTelemetry:
    """Parse Anthropic ``message_start.message.usage`` + ``message_delta.usage``.

    Fields:
        - input_tokens (message_start)
        - cache_creation_input_tokens (message_start)
        - cache_read_input_tokens (message_start)
        - output_tokens (message_delta)
    """
    su = message_start_usage or {}
    du = message_delta_usage or {}

    input_tokens = su.get("input_tokens", 0)
    cache_write = su.get("cache_creation_input_tokens", 0)
    cache_read = su.get("cache_read_input_tokens", 0)
    output_tokens = du.get("output_tokens", 0)

    # Anthropic's input_tokens already excludes cache_read and cache_write.
    # It IS the uncached portion — do not subtract cache_read again.
    uncached = input_tokens

    t = CacheTelemetry(
        provider="anthropic",
        model=model,
        total_input_tokens=input_tokens + cache_write + cache_read,
        cached_tokens=cache_read,
        cache_write_tokens=cache_write,
        uncached_tokens=uncached,
        output_tokens=output_tokens,
    )
    t.estimated_savings_usd = _estimate_savings(t)
    return t


def parse_openai_usage(model: str, usage: Optional[Dict[str, Any]] = None) -> CacheTelemetry:
    """Parse OpenAI ``usage`` from Responses API or Chat Completions.

    Fields:
        - prompt_tokens / input_tokens
        - prompt_tokens_details.cached_tokens
        - completion_tokens / output_tokens
    """
    u = usage or {}
    prompt_tokens = u.get("prompt_tokens", u.get("input_tokens", 0))
    output_tokens = u.get("completion_tokens", u.get("output_tokens", 0))

    details = u.get("prompt_tokens_details", {}) or {}
    cached = details.get("cached_tokens", 0)
    uncached = max(0, prompt_tokens - cached)

    t = CacheTelemetry(
        provider="openai",
        model=model,
        total_input_tokens=prompt_tokens,
        cached_tokens=cached,
        cache_write_tokens=0,
        uncached_tokens=uncached,
        output_tokens=output_tokens,
    )
    t.estimated_savings_usd = _estimate_savings(t)
    return t


def parse_gemini_usage(model: str, usage_metadata: Optional[Dict[str, Any]] = None) -> CacheTelemetry:
    """Parse Gemini ``usageMetadata`` from response.

    Fields:
        - promptTokenCount
        - cachedContentTokenCount
        - candidatesTokenCount
    """
    u = usage_metadata or {}
    prompt_tokens = u.get("promptTokenCount", 0)
    cached = u.get("cachedContentTokenCount", 0)
    output_tokens = u.get("candidatesTokenCount", u.get("totalTokenCount", 0) - prompt_tokens)
    if output_tokens < 0:
        output_tokens = 0
    uncached = max(0, prompt_tokens - cached)

    t = CacheTelemetry(
        provider="google",
        model=model,
        total_input_tokens=prompt_tokens,
        cached_tokens=cached,
        cache_write_tokens=0,
        uncached_tokens=uncached,
        output_tokens=output_tokens,
    )
    t.estimated_savings_usd = _estimate_savings(t)
    return t


def parse_xai_usage(model: str, usage: Optional[Dict[str, Any]] = None) -> CacheTelemetry:
    """Parse xAI ``usage`` object (OpenAI-compatible format).

    Fields:
        - prompt_tokens
        - prompt_tokens_details.cached_tokens
        - completion_tokens
    """
    u = usage or {}
    prompt_tokens = u.get("prompt_tokens", 0)
    output_tokens = u.get("completion_tokens", 0)

    details = u.get("prompt_tokens_details", {}) or {}
    cached = details.get("cached_tokens", 0)
    uncached = max(0, prompt_tokens - cached)

    t = CacheTelemetry(
        provider="xai",
        model=model,
        total_input_tokens=prompt_tokens,
        cached_tokens=cached,
        cache_write_tokens=0,
        uncached_tokens=uncached,
        output_tokens=output_tokens,
    )
    t.estimated_savings_usd = _estimate_savings(t)
    return t


def parse_deepseek_usage(model: str, usage: Optional[Dict[str, Any]] = None) -> CacheTelemetry:
    """Parse DeepSeek ``usage`` with custom cache fields.

    Fields:
        - prompt_tokens
        - prompt_cache_hit_tokens
        - prompt_cache_miss_tokens
        - completion_tokens
    """
    u = usage or {}
    prompt_tokens = u.get("prompt_tokens", 0)
    output_tokens = u.get("completion_tokens", 0)

    cached = u.get("prompt_cache_hit_tokens", 0)
    uncached = u.get("prompt_cache_miss_tokens", max(0, prompt_tokens - cached))

    t = CacheTelemetry(
        provider="deepseek",
        model=model,
        total_input_tokens=prompt_tokens,
        cached_tokens=cached,
        cache_write_tokens=0,
        uncached_tokens=uncached,
        output_tokens=output_tokens,
    )
    t.estimated_savings_usd = _estimate_savings(t)
    return t


_JSONL_MAX_BYTES = 5 * 1024 * 1024  # 5 MB rotation threshold


def _maybe_rotate_jsonl(filepath: Path) -> None:
    """Rotate JSONL if it exceeds *_JSONL_MAX_BYTES*.

    Keeps the newest 50% of lines so historical trend data is preserved.
    Rotation is best-effort — failures are silently ignored.
    """
    try:
        if not filepath.exists():
            return
        size = filepath.stat().st_size
        if size < _JSONL_MAX_BYTES:
            return
        with open(filepath, "r", encoding="utf-8") as f:
            lines = f.readlines()
        keep = lines[len(lines) // 2:]
        with open(filepath, "w", encoding="utf-8") as f:
            f.writelines(keep)
        print(f"🔄 [T0 Cost] Rotated JSONL: {len(lines)} → {len(keep)} lines")
    except Exception:
        pass  # Non-fatal — next write will still append


# ════════════════════════════════════════════════════════════════════════════
# Logging
# ════════════════════════════════════════════════════════════════════════════

def log_cache_telemetry(
    telemetry: CacheTelemetry,
    chat_id: Optional[str] = None,
    agent_id: Optional[str] = None,
    data_dir: Optional[str] = None,
) -> None:
    """Log cache telemetry to console and optionally to JSONL file.

    Console output is always emitted.  JSONL append is best-effort
    (failures are swallowed and printed as warnings).
    """
    # ── Console log ──
    hit_pct = telemetry.cache_hit_rate * 100
    _parts = [
        f"💰 [{telemetry.provider}] Tokens: {telemetry.total_input_tokens} in / {telemetry.output_tokens} out",
    ]
    if telemetry.cached_tokens > 0 or telemetry.cache_write_tokens > 0:
        _parts.append(f"Cached: {telemetry.cached_tokens} ({hit_pct:.0f}%)")
        if telemetry.cache_write_tokens > 0:
            _parts.append(f"CacheWrite: {telemetry.cache_write_tokens}")
        _parts.append(f"Saved: ~${telemetry.estimated_savings_usd:.4f}")
    print(" | ".join(_parts))

    # ── JSONL file ──
    if data_dir is None:
        return
    try:
        cost_dir = Path(data_dir)
        cost_dir.mkdir(parents=True, exist_ok=True)
        filepath = cost_dir / "cost_telemetry.jsonl"

        # Rotate if file exceeds 5 MB — keep last 50% of lines
        _maybe_rotate_jsonl(filepath)

        record = asdict(telemetry)
        record["timestamp"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        record["cache_hit_rate"] = round(telemetry.cache_hit_rate, 4)
        if chat_id:
            record["chat_id"] = chat_id
        if agent_id:
            record["agent_id"] = agent_id
        line = json.dumps(record, ensure_ascii=False, default=str)
        with open(filepath, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception as e:
        print(f"⚠️ [T0 Cost] JSONL write failed (non-fatal): {e}")
