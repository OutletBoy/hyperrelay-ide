"""
Phase 10: Prompt Diff Viewer — Hash-Based Prompt Section Diffing

Pure-function module (no IO, no side effects) for computing diffs between
PromptBuildReport snapshots. Operates on serialized dicts (from session
metadata) rather than dataclasses, since previous-turn data comes from JSON.

Usage:
    from server.engine.prompt_diff import diff_reports, summarize_diff, semantic_sha256

    diff = diff_reports(prev_report_dict, curr_report_dict)
    print(summarize_diff(diff))
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple


# ════════════════════════════════════════════════════════════════════════════
# Semantic Normalization
# ════════════════════════════════════════════════════════════════════════════

def semantic_normalize(text: str) -> str:
    """
    Normalize prompt section text for semantic comparison.

    Strips entropy that should NOT trigger diffs:
    - HTML/XML comments (<!-- ... -->)
    - Trailing whitespace per line
    - Leading/trailing blank lines
    - Runs of 3+ consecutive blank lines → 2 blank lines
    - Normalizes all line endings to \\n

    Does NOT lowercase (case changes in prompts are meaningful).
    """
    if not text:
        return ""

    # Normalize line endings
    result = text.replace("\r\n", "\n").replace("\r", "\n")

    # Strip HTML/XML comments (single-line and multi-line)
    result = re.sub(r"<!--.*?-->", "", result, flags=re.DOTALL)

    # Strip trailing whitespace per line
    result = re.sub(r"[ \t]+$", "", result, flags=re.MULTILINE)

    # Collapse runs of 3+ blank lines into 2
    result = re.sub(r"\n{3,}", "\n\n", result)

    # Strip leading/trailing blank lines
    result = result.strip("\n")

    return result


def semantic_sha256(text: str) -> str:
    """SHA-256 of semantic_normalize(text)."""
    normalized = semantic_normalize(text)
    return hashlib.sha256(normalized.encode("utf-8", errors="replace")).hexdigest()


# ════════════════════════════════════════════════════════════════════════════
# PromptDiffSummary
# ════════════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class PromptDiffSummary:
    """
    Hash-based diff between two PromptBuildReport snapshots.

    All section references use stable section_id strings.
    """
    added: Tuple[str, ...]
    removed: Tuple[str, ...]
    changed: Tuple[str, ...]
    unchanged: Tuple[str, ...]

    total_token_delta: int
    per_section_token_delta: Dict[str, int]

    prev_final_sha256: str
    curr_final_sha256: str

    # Injection layer diffs (soul, working_memory, artifacts)
    injection_changed: Tuple[str, ...]
    injection_unchanged: Tuple[str, ...]


# ════════════════════════════════════════════════════════════════════════════
# Diff Computation
# ════════════════════════════════════════════════════════════════════════════

def _build_section_map(report_dict: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Build {section_id: section_data} map from a serialized report."""
    sections = report_dict.get("sections", [])
    return {s["section_id"]: s for s in sections if "section_id" in s}


def _build_injection_map(report_dict: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Build {layer_name: layer_data} map from injection report."""
    injection = report_dict.get("injection", {})
    return {k: v for k, v in injection.items() if isinstance(v, dict)}


def diff_reports(
    prev: Optional[Dict[str, Any]],
    curr: Dict[str, Any],
) -> PromptDiffSummary:
    """
    Compute a hash-based diff between two serialized PromptBuildReport dicts.

    Args:
        prev: Previous turn's report (from session.metadata). None on first turn.
        curr: Current turn's report.

    Returns:
        PromptDiffSummary with categorized section changes.
    """
    if prev is None:
        # First turn — everything is "added"
        curr_sections = _build_section_map(curr)
        curr_injection = _build_injection_map(curr)
        return PromptDiffSummary(
            added=tuple(curr_sections.keys()),
            removed=(),
            changed=(),
            unchanged=(),
            total_token_delta=curr.get("final_prompt_tokens_est", 0),
            per_section_token_delta={
                sid: s.get("tokens_est", 0) for sid, s in curr_sections.items()
            },
            prev_final_sha256="",
            curr_final_sha256=curr.get("final_prompt_sha256", ""),
            injection_changed=tuple(curr_injection.keys()),
            injection_unchanged=(),
        )

    prev_sections = _build_section_map(prev)
    curr_sections = _build_section_map(curr)

    prev_ids = set(prev_sections.keys())
    curr_ids = set(curr_sections.keys())

    added_ids = curr_ids - prev_ids
    removed_ids = prev_ids - curr_ids
    common_ids = prev_ids & curr_ids

    changed_ids = []
    unchanged_ids = []

    for sid in sorted(common_ids):
        prev_hash = prev_sections[sid].get("semantic_sha256") or prev_sections[sid].get("sha256", "")
        curr_hash = curr_sections[sid].get("semantic_sha256") or curr_sections[sid].get("sha256", "")
        if prev_hash != curr_hash:
            changed_ids.append(sid)
        else:
            unchanged_ids.append(sid)

    # Per-section token deltas
    per_section_delta: Dict[str, int] = {}
    for sid in sorted(added_ids):
        per_section_delta[sid] = curr_sections[sid].get("tokens_est", 0)
    for sid in sorted(removed_ids):
        per_section_delta[sid] = -prev_sections[sid].get("tokens_est", 0)
    for sid in changed_ids:
        delta = curr_sections[sid].get("tokens_est", 0) - prev_sections[sid].get("tokens_est", 0)
        if delta != 0:
            per_section_delta[sid] = delta

    total_delta = curr.get("final_prompt_tokens_est", 0) - prev.get("final_prompt_tokens_est", 0)

    # Injection layer diffs
    prev_injection = _build_injection_map(prev)
    curr_injection = _build_injection_map(curr)
    all_injection_keys = set(prev_injection.keys()) | set(curr_injection.keys())

    inj_changed = []
    inj_unchanged = []
    for key in sorted(all_injection_keys):
        prev_hash = prev_injection.get(key, {}).get("sha256", "")
        curr_hash = curr_injection.get(key, {}).get("sha256", "")
        if prev_hash != curr_hash:
            inj_changed.append(key)
        else:
            inj_unchanged.append(key)

    return PromptDiffSummary(
        added=tuple(sorted(added_ids)),
        removed=tuple(sorted(removed_ids)),
        changed=tuple(changed_ids),
        unchanged=tuple(unchanged_ids),
        total_token_delta=total_delta,
        per_section_token_delta=per_section_delta,
        prev_final_sha256=prev.get("final_prompt_sha256", ""),
        curr_final_sha256=curr.get("final_prompt_sha256", ""),
        injection_changed=tuple(inj_changed),
        injection_unchanged=tuple(inj_unchanged),
    )


# ════════════════════════════════════════════════════════════════════════════
# Human-Readable Summary
# ════════════════════════════════════════════════════════════════════════════

def summarize_diff(diff: PromptDiffSummary) -> str:
    """
    Produce a one-line human-readable summary of a PromptDiffSummary.

    Example outputs:
        "No changes (15 sections)"
        "+2 added, -1 removed, ~3 changed, =9 unchanged | Δtokens: +120"
        "First turn: 15 sections initialized"
    """
    if not diff.prev_final_sha256:
        # First turn
        total = len(diff.added)
        return f"First turn: {total} sections initialized"

    if not diff.added and not diff.removed and not diff.changed and not diff.injection_changed:
        total = len(diff.unchanged)
        return f"No changes ({total} sections)"

    parts = []
    if diff.added:
        parts.append(f"+{len(diff.added)} added")
    if diff.removed:
        parts.append(f"-{len(diff.removed)} removed")
    if diff.changed:
        parts.append(f"~{len(diff.changed)} changed")
    if diff.unchanged:
        parts.append(f"={len(diff.unchanged)} unchanged")

    summary = ", ".join(parts)

    if diff.total_token_delta != 0:
        sign = "+" if diff.total_token_delta > 0 else ""
        summary += f" | Δtokens: {sign}{diff.total_token_delta}"

    if diff.injection_changed:
        summary += f" | injection: {','.join(diff.injection_changed)}"

    return summary
