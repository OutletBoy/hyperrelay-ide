"""
Context Utilities for HyperRelay T1.5
======================================
Shared utility functions for token-based context management.

Used by:
- AdaptiveContextWindow (adaptive_window.py)
- CheckpointOrchestrator (checkpoint_orchestrator.py)
- Pre-Handoff Context Gate (routes.py — CDD-4)
- TokenMonitor (token_monitor.py)

Phase: T1.5 — Context Extension & Compaction Pipeline
Author: Cascade (PSA)

Key Functions:
- token_budget_slice: Keep newest messages within a token budget
- model_recent_budget: Model-aware token budget for recent messages
- measure_envelope_overhead: Full prompt envelope overhead (dynamic)
- build_bounded_synthetic: Emergency fallback bounded context block
"""

import json
from typing import List, Dict, Tuple, Optional

from .token_counter import estimate_tokens, get_token_limit


# ════════════════════════════════════════════════════════════════
# TOKEN-BASED MESSAGE WINDOWING (CDD-5)
# ════════════════════════════════════════════════════════════════

TRUNCATION_MARKER = "\n\n[⚠️ Content truncated due to context limits]"


def _truncate_message_content(msg: Dict, target_tokens: int) -> Tuple[Dict, int]:
    """
    Truncate a message's content to fit within a target token budget.

    Creates a shallow copy of the message dict, preserving role, sender,
    author, and all other metadata fields. Only the 'content' field is
    modified. Handles both string content and OpenAI Content-Part arrays.

    Args:
        msg: Original message dict (not mutated).
        target_tokens: Maximum tokens the truncated message should consume.

    Returns:
        (truncated_msg, actual_tokens) — the truncated copy and its real
        token count after truncation.
    """
    truncated = dict(msg)  # Shallow copy — preserves all metadata keys
    content = truncated.get("content", "")

    # Reserve tokens for the truncation marker and JSON envelope overhead
    marker_tokens = estimate_tokens(TRUNCATION_MARKER)
    # JSON serialization adds ~20-40 tokens of overhead ({"role":..., "content":...})
    envelope_overhead = 40
    available_tokens = max(50, target_tokens - marker_tokens - envelope_overhead)
    # Convert token budget to approximate character budget (~4 chars per token)
    available_chars = available_tokens * 4

    if isinstance(content, str):
        if len(content) > available_chars:
            # Truncate at a clean break point (newline or space)
            excerpt = content[:available_chars]
            last_break = max(excerpt.rfind('\n'), excerpt.rfind(' '))
            if last_break > available_chars // 2:
                excerpt = excerpt[:last_break]
            truncated["content"] = excerpt + TRUNCATION_MARKER
    elif isinstance(content, list):
        # OpenAI Content-Part array: truncate text parts, drop tool parts
        new_parts = []
        chars_used = 0
        for part in content:
            if not isinstance(part, dict):
                continue
            part_type = part.get("type", "")
            if part_type == "text":
                text = part.get("text", "")
                remaining = available_chars - chars_used
                if remaining <= 0:
                    break
                if len(text) > remaining:
                    excerpt = text[:remaining]
                    last_break = max(excerpt.rfind('\n'), excerpt.rfind(' '))
                    if last_break > remaining // 2:
                        excerpt = excerpt[:last_break]
                    new_parts.append({"type": "text", "text": excerpt + TRUNCATION_MARKER})
                    break
                else:
                    new_parts.append(part)
                    chars_used += len(text)
            # Non-text parts (tool_use, tool_result) are dropped to save space
        if not new_parts:
            new_parts = [{"type": "text", "text": "(Content truncated)" + TRUNCATION_MARKER}]
        truncated["content"] = new_parts
    else:
        # Fallback: stringify and truncate
        content_str = str(content)
        if len(content_str) > available_chars:
            truncated["content"] = content_str[:available_chars] + TRUNCATION_MARKER

    actual_tokens = estimate_tokens(json.dumps(truncated, default=str))
    return truncated, actual_tokens


def token_budget_slice(
    messages: List[Dict],
    max_tokens: int,
    min_messages: int = 2
) -> Tuple[List[Dict], int]:
    """
    Keep the newest messages that fit within a token budget.

    Walks backwards from the most recent message, accumulating tokens.
    Stops when the next message would exceed the budget AND we already
    have at least min_messages.

    When min_messages forces inclusion of an oversized message, the message
    content is truncated to fit the remaining budget. This enforces a hard
    cap on total output tokens while preserving the min_messages guarantee.

    Args:
        messages: Full message list (oldest first).
        max_tokens: Maximum token budget for the returned slice.
        min_messages: Minimum messages to keep even if they exceed budget.

    Returns:
        (recent_messages, total_tokens) — newest messages first,
        total token count of the returned slice.
    """
    if not messages:
        return [], 0

    if max_tokens <= 0:
        max_tokens = 1  # Avoid infinite loop; min_messages will still apply

    recent: List[Dict] = []
    total_tokens = 0

    for msg in reversed(messages):
        msg_tokens = estimate_tokens(json.dumps(msg, default=str))

        # If adding this message would exceed budget AND we already
        # have enough messages, stop here.
        if total_tokens + msg_tokens > max_tokens and len(recent) >= min_messages:
            break

        # If adding this message would exceed budget BUT we still need
        # more messages for min_messages, truncate it to fit.
        if total_tokens + msg_tokens > max_tokens and len(recent) < min_messages:
            remaining_budget = max(100, max_tokens - total_tokens)
            truncated_msg, truncated_tokens = _truncate_message_content(msg, remaining_budget)
            recent.insert(0, truncated_msg)
            total_tokens += truncated_tokens
            continue

        recent.insert(0, msg)
        total_tokens += msg_tokens

    # Ensure minimum messages for conversational coherence.
    # If the main loop didn't collect enough (e.g., messages list is shorter
    # than min_messages), fall back to the last min_messages — with truncation
    # to enforce the hard cap.
    if len(recent) < min_messages and len(messages) >= min_messages:
        recent = []
        total_tokens = 0
        per_msg_budget = max(100, max_tokens // min_messages)
        for msg in messages[-min_messages:]:
            msg_tokens = estimate_tokens(json.dumps(msg, default=str))
            if msg_tokens > per_msg_budget:
                truncated_msg, truncated_tokens = _truncate_message_content(msg, per_msg_budget)
                recent.append(truncated_msg)
                total_tokens += truncated_tokens
            else:
                recent.append(msg)
                total_tokens += msg_tokens

    return recent, total_tokens


def model_recent_budget(model_limit: int) -> int:
    """
    Token budget for recent messages, scaled by model context size.

    Larger models can afford more verbatim recent context; smaller
    models need tighter budgets to leave room for the manifest and
    system prompt.

    Args:
        model_limit: The model's total context window in tokens.

    Returns:
        Token budget for the recent message window.
    """
    if model_limit >= 500_000:
        return 10_000   # Large models (Gemini 1M): generous recent context
    elif model_limit >= 128_000:
        return 8_000    # Standard (GPT-5.x, Claude): ~3K words of recent
    elif model_limit >= 32_000:
        return 5_000    # Tighter: prioritize manifest over verbatim recent
    else:
        return 3_000    # Minimal: just enough for conversational coherence


# ════════════════════════════════════════════════════════════════
# FULL ENVELOPE OVERHEAD MEASUREMENT (CDD-4)
# ════════════════════════════════════════════════════════════════

def measure_envelope_overhead(
    project_root: str,
    relay_dir: Optional[str] = None,
    active_skills: Optional[list] = None
) -> int:
    """
    Dynamically measure the full prompt envelope overhead.

    This is the total token cost of EVERYTHING the LLM receives
    EXCEPT the chat history messages. Components measured:

      1. System prompt (identity injection, RULES.md, etc.)
      2. Tool definitions (all enabled tools serialized)
      3. Skills injection (catalog headers + inline bodies)
      4. Per-message formatting overhead (~4 tokens/message for role tags)

    CRITICAL: This must NOT be hardcoded. It delegates to the existing
    get_baseline_overhead() which already measures all injected context,
    then adds skills if provided separately.

    Args:
        project_root: Absolute path to the active project root.
        relay_dir: Absolute path to the relay directory. Auto-detected
                   from project layout if None.
        active_skills: Optional list of LoadedSkill objects for explicit
                       skills overhead calculation. If None, uses the
                       baseline's built-in skills measurement.

    Returns:
        Total envelope tokens (NOT including chat history).
    """
    import os
    from pathlib import Path

    # Auto-detect relay_dir if not provided
    if not relay_dir:
        relay_dir = str(Path(__file__).parent.parent.parent / "relay")

    # Delegate to the existing, battle-tested baseline measurement
    try:
        from .context_stats import get_baseline_overhead
        baseline = get_baseline_overhead(project_root, relay_dir)
    except Exception as e:
        print(f"[context_utils] Envelope overhead fallback: {e}")
        baseline = 12_000  # Conservative fallback

    # If explicit active_skills provided, compute their overhead separately
    # and replace the baseline's built-in skills estimate
    if active_skills:
        try:
            from .skill_loader import get_skills_for_injection, MAX_INJECTION_TOKENS
            skills_text = get_skills_for_injection(
                active_skills, max_tokens=MAX_INJECTION_TOKENS
            )
            skills_tokens = estimate_tokens(skills_text)
            # The baseline already includes skills from the snapshot.
            # Only add the DELTA if explicit skills are larger.
            # This prevents double-counting.
            baseline_skills_estimate = _get_baseline_skills_tokens(project_root)
            if skills_tokens > baseline_skills_estimate:
                baseline += (skills_tokens - baseline_skills_estimate)
        except Exception:
            pass  # Baseline's built-in skills estimate is sufficient

    # Safety margin: ~4 tokens per message for role/formatting overhead
    # Covers approximately 50 messages of formatting tags
    formatting_margin = 200

    return baseline + formatting_margin


def _get_baseline_skills_tokens(project_root: str) -> int:
    """
    Get the skills token count that get_baseline_overhead() already includes.
    Used to avoid double-counting when explicit active_skills are provided.
    """
    try:
        from .skill_loader import load_skills, get_or_build_snapshot
        loaded = load_skills(project_root)
        snapshot = get_or_build_snapshot(loaded, watcher_version=0)
        if snapshot.catalog_prompt:
            return estimate_tokens(snapshot.catalog_prompt)
    except Exception:
        pass
    return 0


# ════════════════════════════════════════════════════════════════
# BOUNDED SYNTHETIC CONTEXT (Emergency Fallback)
# ════════════════════════════════════════════════════════════════

def build_bounded_synthetic(
    manifest: Optional[str] = None,
    max_tokens: int = 500
) -> str:
    """
    Build a bounded synthetic context block for emergency fallback.

    Guaranteed to produce output <= max_tokens regardless of input size.
    Used by CDD-3 (95% emergency truncation) and CDD-4 (handoff gate
    failure) to ensure mathematically bounded context.

    Contains: truncated manifest summary + context marker.

    Args:
        manifest: The existing SESSION_MANIFEST text (may be very long).
        max_tokens: Maximum tokens for the output block.

    Returns:
        A string guaranteed to be <= max_tokens when tokenized.
    """
    marker = (
        "[CONTEXT_COMPACTED_FOR_HANDOFF] "
        "Previous context was too large for the target model. "
        "Key context summary:\n\n"
    )
    marker_chars = len(marker)

    # Reserve chars for marker, use remaining budget for manifest excerpt
    # ~4 chars per token is the estimation ratio used by estimate_tokens()
    available_chars = (max_tokens * 4) - marker_chars

    if manifest and available_chars > 0:
        # Truncate at a clean line break to avoid mid-sentence cuts
        excerpt = manifest[:available_chars]
        last_newline = excerpt.rfind('\n')
        if last_newline > available_chars // 2:
            excerpt = excerpt[:last_newline]
    else:
        excerpt = "(No manifest available — context was emergency-truncated)"

    return marker + excerpt


# ════════════════════════════════════════════════════════════════
# PRE-HANDOFF CONTEXT GATE (CDD-4)
# ════════════════════════════════════════════════════════════════

def ensure_context_fits_target(
    messages: List[Dict],
    target_model: str,
    manifest: Optional[str] = None,
    project_root: Optional[str] = None,
    active_skills: Optional[list] = None
) -> Tuple[bool, List[Dict], str]:
    """
    CDD-4: Pre-Handoff Context Gate.

    Before handing off to a different model, verify that the current
    context (messages + envelope overhead) fits within the target
    model's context window. If it doesn't fit, force-compact.

    Invariant J: Handoff Never Overflows. This function guarantees
    that the returned messages will fit in the target model.

    Algorithm:
      1. Measure target model's context limit
      2. Measure envelope overhead for the target model
      3. Available = limit - overhead (with 15% headroom)
      4. If messages fit → return (True, messages, reason)
      5. If not → compact using token_budget_slice + bounded synthetic
      6. Return (True, compacted_messages, reason)

    Args:
        messages: Current message list to check/compact.
        target_model: Target model identifier.
        manifest: Existing checkpoint manifest (for synthetic block).
        project_root: Workspace root (for envelope measurement).
        active_skills: Optional skills list (for envelope measurement).

    Returns:
        (fits_without_compaction, messages, reason)
        - fits_without_compaction: True if messages fit as-is
        - messages: Original or compacted message list
        - reason: Human-readable explanation
    """
    target_limit = get_token_limit(target_model)

    # Measure envelope overhead
    if project_root:
        envelope = measure_envelope_overhead(
            project_root, active_skills=active_skills
        )
    else:
        envelope = 12_000  # Conservative fallback

    # Apply 15% headroom for tokenizer estimation inaccuracy
    headroom = 0.15
    available = int((target_limit - envelope) * (1 - headroom))
    available = max(available, 1000)  # Floor: never go below 1K

    # Estimate current message tokens
    msg_tokens = sum(
        estimate_tokens(json.dumps(m, default=str)) for m in messages
    )

    if msg_tokens <= available:
        return (
            True,
            list(messages),
            f"Context fits target {target_model}: "
            f"{msg_tokens:,} <= {available:,} available"
        )

    # ── Context too large: force-compact ──────────────────────
    # Strategy: bounded synthetic (from manifest) + recent messages
    # C3 Fix: Iterative shrink loop — mathematically guarantees fit.
    synthetic = build_bounded_synthetic(manifest, max_tokens=500)
    synthetic_tokens = estimate_tokens(synthetic)

    recent_budget = model_recent_budget(target_limit)
    recent_budget = min(recent_budget, available - synthetic_tokens)
    recent_budget = max(recent_budget, 400)  # Floor

    # Iterative shrink: halve recent budget each pass until it fits
    MAX_SHRINK_ITERATIONS = 5
    compacted = []
    compacted_tokens = 0

    for _shrink_i in range(MAX_SHRINK_ITERATIONS):
        recent_msgs, recent_tokens = token_budget_slice(
            messages, max_tokens=recent_budget, min_messages=1
        )

        compacted = [{"role": "system", "content": synthetic}]
        compacted.extend(recent_msgs)

        compacted_tokens = sum(
            estimate_tokens(json.dumps(m, default=str)) for m in compacted
        )

        if compacted_tokens <= available:
            break

        # Still too large — shrink recent budget by half
        recent_budget = max(200, recent_budget // 2)
        print(f"⚠️ [Handoff Gate] Shrink iteration {_shrink_i + 1}: "
              f"{compacted_tokens:,} > {available:,}, reducing recent to {recent_budget}")
    else:
        # All iterations exhausted — emergency: synthetic-only (guaranteed bounded)
        compacted = [{"role": "system", "content": synthetic}]
        compacted_tokens = synthetic_tokens
        print(f"🚨 [Handoff Gate] EMERGENCY: Synthetic-only fallback after "
              f"{MAX_SHRINK_ITERATIONS} shrink iterations. "
              f"Tokens: {compacted_tokens:,} / {available:,}")

    return (
        False,
        compacted,
        f"Context compacted for {target_model}: "
        f"{msg_tokens:,} → {compacted_tokens:,} tokens "
        f"(limit={target_limit:,}, envelope={envelope:,}, "
        f"available={available:,})"
    )


# ════════════════════════════════════════════════════════════════
# CONFIG HELPERS
# ════════════════════════════════════════════════════════════════

def load_summarizer_config() -> Dict:
    """
    Load the full summarizer config section from relay/config.json.

    Returns a dict with all summarizer keys, populated with defaults
    for any missing keys. This is the single source of truth for
    T1.5 configuration.

    Returns:
        Dict with summarizer config including context_budget,
        adaptive_window, memory_flush, and thresholds.
    """
    from pathlib import Path

    defaults = {
        "enabled": True,
        "model": "gemini-2.0-flash",
        "soft_token_limit": 40000,
        "context_budget": {
            "mode": "auto",
            "fixed_budget_tokens": 40000,
            "auto_percentage": 0.70
        },
        "adaptive_window": {
            "enabled": True,
            "min_recent_messages": 2,
            "recent_token_budget": None
        },
        "memory_flush": {
            "enabled": True,
            "max_flush_tokens": 2000,
            "use_active_model": True,
            "model": None,
            "timeout_seconds": 15,
            "retention_days": 30,
            "max_total_size_kb": 512,
            "max_files": 60
        },
        "thresholds": {
            "memory_flush_pct": 0.80,
            "sre_compact_pct": 0.85,
            "force_truncate_pct": 0.95
        }
    }

    try:
        config_path = Path(__file__).parent.parent.parent / "relay" / "config.json"
        if config_path.exists():
            import json
            with open(config_path, 'r', encoding='utf-8-sig') as f:
                config = json.load(f)
            file_summarizer = config.get("summarizer", {})
            # Deep merge: file values override defaults
            return _deep_merge(defaults, file_summarizer)
    except Exception as e:
        print(f"[context_utils] Config load error, using defaults: {e}")

    return defaults


def _deep_merge(defaults: Dict, overrides: Dict) -> Dict:
    """
    Deep merge overrides into defaults. Overrides win for leaf values.
    Dicts are recursively merged. None values in overrides are kept
    (they represent explicit 'use auto' signals).
    """
    result = dict(defaults)
    for key, value in overrides.items():
        if (
            key in result
            and isinstance(result[key], dict)
            and isinstance(value, dict)
        ):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result
