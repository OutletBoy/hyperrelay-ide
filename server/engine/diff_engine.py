"""
Phase 22: Inline File Diff Viewer — Diff Computation Engine

Pure-function module that computes structured diffs from before/after content.
Uses Python's difflib for unified diff generation, then parses into structured
hunk objects suitable for JSON serialization and frontend rendering.

No side effects except is_binary_file() which reads first N bytes of a file.
All functions are independently testable.
"""

import difflib
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ════════════════════════════════════════════════════════════════════════════════
# Constants
# ════════════════════════════════════════════════════════════════════════════════

# Maximum diff lines before truncation (prevents bloating chat JSON)
MAX_DIFF_LINES_DEFAULT = 500

# Context lines around each change hunk
CONTEXT_LINES_DEFAULT = 3

# Binary file extensions (skip diff, show "binary file changed")
BINARY_EXTENSIONS = frozenset({
    '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.ico', '.tiff', '.heic',
    '.svg',  # SVG is technically text but often huge and not useful as a diff
    '.mp3', '.mp4', '.wav', '.ogg', '.flac', '.aac', '.m4a', '.wma',
    '.avi', '.mkv', '.mov', '.wmv', '.flv',
    '.zip', '.tar', '.gz', '.bz2', '.7z', '.rar', '.xz',
    '.exe', '.dll', '.so', '.dylib', '.bin', '.obj', '.o',
    '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx',
    '.woff', '.woff2', '.ttf', '.otf', '.eot',
    '.pyc', '.pyo', '.class',
    '.db', '.sqlite', '.sqlite3',
})

# Number of bytes to sample for null-byte binary detection
BINARY_SAMPLE_SIZE = 8192

# Hunk header regex: @@ -old_start,old_lines +new_start,new_lines @@
_HUNK_HEADER_RE = re.compile(
    r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@'
)


# ════════════════════════════════════════════════════════════════════════════════
# Type Definitions (plain dicts for JSON compatibility)
# ════════════════════════════════════════════════════════════════════════════════

def _make_hunk(
    old_start: int,
    old_lines: int,
    new_start: int,
    new_lines: int,
    lines: List[str],
) -> Dict[str, Any]:
    """Create a structured hunk dict."""
    return {
        "old_start": old_start,
        "old_lines": old_lines,
        "new_start": new_start,
        "new_lines": new_lines,
        "lines": lines,
    }


def _make_diff_data(
    filepath: str,
    diff_type: str,
    hunks: List[Dict[str, Any]],
    additions: int,
    deletions: int,
    is_binary: bool = False,
    truncated: bool = False,
) -> Dict[str, Any]:
    """Create a structured FileDiffData dict."""
    return {
        "filepath": filepath,
        "diff_type": diff_type,
        "hunks": hunks,
        "stats": {
            "additions": additions,
            "deletions": deletions,
        },
        "is_binary": is_binary,
        "truncated": truncated,
    }


# ════════════════════════════════════════════════════════════════════════════════
# Binary Detection
# ════════════════════════════════════════════════════════════════════════════════

def is_binary_file(filepath: str) -> bool:
    """
    Detect if a file is binary.

    Two-pass check:
    1. Extension-based: known binary extensions
    2. Content-based: presence of null bytes in first N bytes
    """
    ext = os.path.splitext(filepath)[1].lower()
    if ext in BINARY_EXTENSIONS:
        return True

    try:
        with open(filepath, 'rb') as f:
            chunk = f.read(BINARY_SAMPLE_SIZE)
            return b'\x00' in chunk
    except (OSError, IOError):
        return False


def is_binary_content(content: str) -> bool:
    """
    Check if string content appears binary (contains null characters).
    Useful when we already have content in memory.
    """
    return '\x00' in content


# ════════════════════════════════════════════════════════════════════════════════
# Unified Diff Parsing
# ════════════════════════════════════════════════════════════════════════════════

def parse_unified_diff(diff_lines: List[str]) -> Tuple[List[Dict[str, Any]], int, int]:
    """
    Parse raw unified diff lines into structured hunk objects.

    Args:
        diff_lines: Lines from difflib.unified_diff() output

    Returns:
        Tuple of (hunks, total_additions, total_deletions)
    """
    hunks: List[Dict[str, Any]] = []
    total_additions = 0
    total_deletions = 0

    current_hunk_lines: List[str] = []
    current_old_start = 0
    current_old_lines = 0
    current_new_start = 0
    current_new_lines = 0
    in_hunk = False

    for line in diff_lines:
        # Skip file headers (--- and +++)
        if line.startswith('--- ') or line.startswith('+++ '):
            continue

        # Hunk header
        match = _HUNK_HEADER_RE.match(line)
        if match:
            # Save previous hunk if exists
            if in_hunk and current_hunk_lines:
                hunks.append(_make_hunk(
                    current_old_start, current_old_lines,
                    current_new_start, current_new_lines,
                    current_hunk_lines,
                ))

            current_old_start = int(match.group(1))
            current_old_lines = int(match.group(2)) if match.group(2) else 1
            current_new_start = int(match.group(3))
            current_new_lines = int(match.group(4)) if match.group(4) else 1
            current_hunk_lines = []
            in_hunk = True
            continue

        if in_hunk:
            # Strip trailing newline/whitespace for clean display
            clean_line = line.rstrip('\n\r')

            if clean_line.startswith('+'):
                total_additions += 1
                current_hunk_lines.append(clean_line)
            elif clean_line.startswith('-'):
                total_deletions += 1
                current_hunk_lines.append(clean_line)
            elif clean_line.startswith(' ') or clean_line == '':
                # Context line — ensure it starts with space
                if clean_line == '':
                    current_hunk_lines.append(' ')
                else:
                    current_hunk_lines.append(clean_line)
            # Lines starting with '\' (no newline at end of file) — skip

    # Save last hunk
    if in_hunk and current_hunk_lines:
        hunks.append(_make_hunk(
            current_old_start, current_old_lines,
            current_new_start, current_new_lines,
            current_hunk_lines,
        ))

    return hunks, total_additions, total_deletions


# ════════════════════════════════════════════════════════════════════════════════
# Core Diff Computation
# ════════════════════════════════════════════════════════════════════════════════

def compute_file_diff(
    filepath: str,
    before_content: str,
    after_content: str,
    context_lines: int = CONTEXT_LINES_DEFAULT,
    max_lines: int = MAX_DIFF_LINES_DEFAULT,
) -> Dict[str, Any]:
    """
    Compute a structured diff between before and after content for a file modification.

    Args:
        filepath: Relative file path (for display)
        before_content: Original file content
        after_content: New file content
        context_lines: Number of context lines around changes
        max_lines: Maximum total diff lines before truncation

    Returns:
        FileDiffData dict suitable for JSON serialization
    """
    # Check for binary content
    if is_binary_content(before_content) or is_binary_content(after_content):
        return _make_diff_data(
            filepath=filepath,
            diff_type="modify",
            hunks=[],
            additions=0,
            deletions=0,
            is_binary=True,
        )

    # No change
    if before_content == after_content:
        return _make_diff_data(
            filepath=filepath,
            diff_type="modify",
            hunks=[],
            additions=0,
            deletions=0,
        )

    before_lines = before_content.splitlines(keepends=True)
    after_lines = after_content.splitlines(keepends=True)

    diff_iter = difflib.unified_diff(
        before_lines,
        after_lines,
        fromfile=f"a/{filepath}",
        tofile=f"b/{filepath}",
        n=context_lines,
    )

    diff_lines = list(diff_iter)

    if not diff_lines:
        return _make_diff_data(
            filepath=filepath,
            diff_type="modify",
            hunks=[],
            additions=0,
            deletions=0,
        )

    hunks, additions, deletions = parse_unified_diff(diff_lines)

    # Truncation check
    total_lines = sum(len(h["lines"]) for h in hunks)
    truncated = False
    if total_lines > max_lines:
        truncated = True
        # Trim hunks to fit within max_lines
        remaining = max_lines
        trimmed_hunks = []
        for hunk in hunks:
            if remaining <= 0:
                break
            if len(hunk["lines"]) <= remaining:
                trimmed_hunks.append(hunk)
                remaining -= len(hunk["lines"])
            else:
                # Partial hunk
                trimmed_hunk = _make_hunk(
                    hunk["old_start"], hunk["old_lines"],
                    hunk["new_start"], hunk["new_lines"],
                    hunk["lines"][:remaining],
                )
                trimmed_hunks.append(trimmed_hunk)
                remaining = 0
        hunks = trimmed_hunks

    return _make_diff_data(
        filepath=filepath,
        diff_type="modify",
        hunks=hunks,
        additions=additions,
        deletions=deletions,
        truncated=truncated,
    )


def compute_create_diff(
    filepath: str,
    content: str,
    max_lines: int = MAX_DIFF_LINES_DEFAULT,
) -> Dict[str, Any]:
    """
    Compute a structured diff for a newly created file (all lines are additions).

    Args:
        filepath: Relative file path (for display)
        content: New file content
        max_lines: Maximum lines before truncation

    Returns:
        FileDiffData dict with diff_type="create"
    """
    # Binary check
    if is_binary_content(content):
        return _make_diff_data(
            filepath=filepath,
            diff_type="create",
            hunks=[],
            additions=0,
            deletions=0,
            is_binary=True,
        )

    # Empty file creation
    if not content:
        return _make_diff_data(
            filepath=filepath,
            diff_type="create",
            hunks=[],
            additions=0,
            deletions=0,
        )

    lines = content.splitlines()
    total = len(lines)
    truncated = total > max_lines

    display_lines = lines[:max_lines] if truncated else lines
    hunk_lines = [f"+{line}" for line in display_lines]

    hunks = [_make_hunk(
        old_start=0,
        old_lines=0,
        new_start=1,
        new_lines=len(display_lines),
        lines=hunk_lines,
    )]

    return _make_diff_data(
        filepath=filepath,
        diff_type="create",
        hunks=hunks,
        additions=total,  # Report full count even if truncated
        deletions=0,
        truncated=truncated,
    )


def compute_delete_diff(
    filepath: str,
    content: str,
    max_lines: int = MAX_DIFF_LINES_DEFAULT,
) -> Dict[str, Any]:
    """
    Compute a structured diff for a deleted file (all lines are deletions).

    Args:
        filepath: Relative file path (for display)
        content: Deleted file content
        max_lines: Maximum lines before truncation

    Returns:
        FileDiffData dict with diff_type="delete"
    """
    if is_binary_content(content):
        return _make_diff_data(
            filepath=filepath,
            diff_type="delete",
            hunks=[],
            additions=0,
            deletions=0,
            is_binary=True,
        )

    if not content:
        return _make_diff_data(
            filepath=filepath,
            diff_type="delete",
            hunks=[],
            additions=0,
            deletions=0,
        )

    lines = content.splitlines()
    total = len(lines)
    truncated = total > max_lines

    display_lines = lines[:max_lines] if truncated else lines
    hunk_lines = [f"-{line}" for line in display_lines]

    hunks = [_make_hunk(
        old_start=1,
        old_lines=len(display_lines),
        new_start=0,
        new_lines=0,
        lines=hunk_lines,
    )]

    return _make_diff_data(
        filepath=filepath,
        diff_type="delete",
        hunks=hunks,
        additions=0,
        deletions=total,
        truncated=truncated,
    )


# ════════════════════════════════════════════════════════════════════════════════
# Serialization Helpers
# ════════════════════════════════════════════════════════════════════════════════

def serialize_diff(diff_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Ensure diff data is JSON-serializable (all values are primitive types).
    This is a validation/normalization pass — the data should already be clean.
    """
    return {
        "filepath": str(diff_data.get("filepath", "")),
        "diff_type": str(diff_data.get("diff_type", "modify")),
        "hunks": [
            {
                "old_start": int(h.get("old_start", 0)),
                "old_lines": int(h.get("old_lines", 0)),
                "new_start": int(h.get("new_start", 0)),
                "new_lines": int(h.get("new_lines", 0)),
                "lines": [str(ln) for ln in h.get("lines", [])],
            }
            for h in diff_data.get("hunks", [])
        ],
        "stats": {
            "additions": int(diff_data.get("stats", {}).get("additions", 0)),
            "deletions": int(diff_data.get("stats", {}).get("deletions", 0)),
        },
        "is_binary": bool(diff_data.get("is_binary", False)),
        "truncated": bool(diff_data.get("truncated", False)),
    }
