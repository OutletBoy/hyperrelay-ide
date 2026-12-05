# Moved intact from server/engine/llm_utils.py
# (engineimports part c, Revision 2026-11-22 14:54 R1 / msg-008721).
# Comments/docstrings normalized to ASCII; ActionNarrator arrows escaped as \u2192 for identical runtime output.
"""
LLM Utilities -- General-purpose helpers for LLM processing
============================================================
Extracted from ``llm_bridge.py`` in T7.1 Phase 4 Step 4.

Contents:
- History sanitization (thought/thinking block stripping)
- Leaky pattern filtering (internal model artifacts)
- Stale file content block pattern
- Line diff calculation
- ActionNarrator (silent turn summaries)

T7.1 Phase 4 -- created 2026-03-06
"""

from __future__ import annotations

import re
from typing import Dict


# ============================================================================
# HISTORY SANITIZER - "Silent History" / Architectural Masking
# ============================================================================
# Purpose: Strip <thought>...</thought> blocks from message content before
# sending to AI APIs. This prevents models from seeing their own "inner workings"
# in history, which causes confusion when they're told "don't output thought tags"
# but see thought tags in previous messages.
#
# The tags are preserved in the chat JSON for UI persistence, but the AI only
# sees clean "Narrative Text" and "Tool Results" - never the reasoning blocks.
# ============================================================================

# Regex to match <thought>...</thought> blocks (including multiline)
_THOUGHT_BLOCK_PATTERN = re.compile(
    r'<thought>.*?</thought>\s*',
    re.DOTALL | re.IGNORECASE
)

# Also match <thinking>...</thinking> for Anthropic native format
_THINKING_BLOCK_PATTERN = re.compile(
    r'<thinking>.*?</thinking>\s*',
    re.DOTALL | re.IGNORECASE
)

# ============================================================================
# RC-2: LEAKY PATTERNS - Internal Model Artifacts to Filter
# ============================================================================
# These patterns are internal reasoning artifacts from various LLM providers
# that should be filtered from the user-visible history and ledger.
# ============================================================================
LEAKY_PATTERNS = [
    r'Here is the next thinking you need to rewrite',
    r'Here is the thinking',
    r'Thinking Process:',
    r'\[Internal reasoning\]',
    r'\[System reasoning\]',
]

# Compile leaky patterns for performance
_LEAKY_PATTERN_REGEXES = [re.compile(p, re.IGNORECASE) for p in LEAKY_PATTERNS]


# ============================================================================
# RC-3: STALE FILE PRUNER - Context Optimization
# ============================================================================
# Matches file content blocks injected by tool_engine.py
# Pattern: [System: Content of 'filepath'(optional range)]\n```content```
# Captures: (1) filepath, (2) range_info (e.g., " (lines 10-50)")
_FILE_CONTENT_BLOCK_PATTERN = re.compile(
    r"\[System: Content of '([^']+)'([^\]]*)\]\n```[\s\S]*?```",
    re.IGNORECASE
)


# ============================================================================
# RC-2: LINE DIFF UTILITY - Calculate +/- Line Statistics
# ============================================================================
def get_line_diff(old_content: str, new_content: str) -> tuple:
    """
    Calculate line diff statistics between old and new content.
    
    Args:
        old_content: Original file content (empty string if new file)
        new_content: New file content
        
    Returns:
        Tuple of (lines_added, lines_removed)
        
    Example:
        >>> get_line_diff("a\\nb\\nc", "a\\nb\\nd\\ne")
        (2, 1)  # +2 lines, -1 line
    """
    if not old_content:
        # New file - all lines are additions
        new_lines = new_content.count('\n') + 1 if new_content else 0
        return (new_lines, 0)
    
    if not new_content:
        # File deleted - all lines are removals
        old_lines = old_content.count('\n') + 1 if old_content else 0
        return (0, old_lines)
    
    old_lines = old_content.splitlines()
    new_lines = new_content.splitlines()
    
    # Simple diff: count lines that changed
    old_set = set(old_lines)
    new_set = set(new_lines)
    
    lines_added = len(new_set - old_set)
    lines_removed = len(old_set - new_set)
    
    return (lines_added, lines_removed)


# ============================================================================
# RC-2: ACTION NARRATOR - Synthesize Descriptive Turn Summaries
# ============================================================================
class ActionNarrator:
    """
    Synthesizes human-readable, machine-parseable summaries for silent agent turns.
    
    When an agent executes tool calls but produces 0 characters of text output,
    this class generates a descriptive system log entry for the ledger.
    
    Example outputs:
    - Single: [System: GPT-5.1 executed write_file(grid.html) -> Success (1,074 bytes, +42 / -18 lines)]
    - Multi:  [System: Gemini 3 performed 3 actions: write_file(grid.html), patch_file(server.py), read_file(routes.py) -> All Successful]
    """
    
    @staticmethod
    def synthesize(agent_name: str, tool_results: list, diff_stats: dict = None) -> str:
        """
        Synthesize a narrative summary of tool actions.
        
        Args:
            agent_name: Display name of the agent (e.g., "GPT-5.1", "Gemini 3 Pro")
            tool_results: List of tool result dicts with 'tool', 'path', 'success', 'bytes' keys
            diff_stats: Optional dict mapping paths to (lines_added, lines_removed) tuples
            
        Returns:
            Formatted system log string
        """
        if not tool_results:
            return f"[System: {agent_name} turn completed. No actions recorded.]"
        
        diff_stats = diff_stats or {}
        
        if len(tool_results) == 1:
            # Single tool format
            result = tool_results[0]
            tool_name = result.get('tool', 'unknown_tool')
            path = result.get('path', '')
            success = result.get('success', True)
            byte_count = result.get('bytes', 0)
            
            # Build diff string if available
            diff_str = ""
            if path in diff_stats:
                added, removed = diff_stats[path]
                diff_str = f", +{added} / -{removed} lines"
            
            # Build byte string
            byte_str = f"({byte_count:,} bytes{diff_str})" if byte_count else ""
            
            status = "Success" if success else "Failed"
            path_str = f"({path})" if path else ""
            
            return f"[System: {agent_name} executed {tool_name}{path_str} \u2192 {status} {byte_str}]".strip()
        
        else:
            # Multi-tool format
            tool_summary = ", ".join([
                f"{r.get('tool', 'unknown')}({r.get('path', '')})" 
                for r in tool_results
            ])
            
            all_success = all(r.get('success', True) for r in tool_results)
            status = "All Successful" if all_success else "Some Failed"
            
            return f"[System: {agent_name} performed {len(tool_results)} actions: {tool_summary} \u2192 {status}]"


def sanitize_message_content(content: str) -> str:
    """
    Remove <thought> and <thinking> blocks from message content.
    
    This is the "Silent History" fix - AI models see clean history
    without their own reasoning blocks, preventing the confusion of
    "seeing thought tags but being told not to output them."
    
    RC-2 Update: Also filters LEAKY_PATTERNS (internal model artifacts).
    
    Args:
        content: Raw message content that may contain thought blocks
        
    Returns:
        Sanitized content with thought blocks and leaky patterns removed
    """
    if not content:
        return content
    
    # Strip <thought>...</thought> blocks
    sanitized = _THOUGHT_BLOCK_PATTERN.sub('', content)
    
    # Strip <thinking>...</thinking> blocks
    sanitized = _THINKING_BLOCK_PATTERN.sub('', sanitized)
    
    # RC-2: Strip LEAKY_PATTERNS (internal model artifacts)
    for pattern in _LEAKY_PATTERN_REGEXES:
        sanitized = pattern.sub('', sanitized)
    
    # PHASE 5.18: Zero-Echo History - Scrub summon tags to prevent accidental re-handoffs
    sanitized = re.sub(r'\[![\w-]+\]', '', sanitized)
    
    # Clean up any resulting double whitespace/newlines
    sanitized = re.sub(r'\n{3,}', '\n\n', sanitized)
    
    return sanitized.strip()
