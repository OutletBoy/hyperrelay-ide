"""
Pre-Compaction Memory Flush for HyperRelay T1.5
=================================================
Before the SRE Agent creates/updates the manifest, the active model
gets a silent agentic turn to write important context to files.

Key architectural insight: the active model knows what's important
in the conversation. The SRE Agent is good at structuring, but the
active model understands nuance, user intent, and context.

Phase: T1.5 — Context Extension & Compaction Pipeline
Author: Cascade (PSA)
Invariant: D (Memory Flush Isolation), E (Graceful Degradation)

Flow:
  1. Prune old flush files (retention policy)
  2. Construct a flush prompt with messages about to be compacted
  3. Call the active model (no tools — plain text output only)
  4. Capture the LLM's text response (durable notes)
  5. Write notes directly to .pinpals/memory/YYYY-MM-DD.md (bypasses tool executor)
  6. Return list of files written (for reference injection)

A2 Fix (2026-02-19): Switched from tool-executor-based writes to direct file I/O.
This bypasses three overlapping bugs:
  - GHOST-9 hard-block on .pinpals/ writes (tools.py:537-557)
  - Staging interception routing writes to ghost state
  - No path sandboxing on flush tool calls
"""

import os
import time
import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Dict, Optional, Callable, Awaitable

from .token_counter import estimate_tokens


# ════════════════════════════════════════════════════════════════
# CONFIGURATION CONSTANTS
# ════════════════════════════════════════════════════════════════

MAX_FLUSH_TOKENS = 2000  # Hard cap on flush response output tokens

FLUSH_SYSTEM_PROMPT = (
    "Session is approaching compaction. Before older messages are "
    "summarized, persist any important context that should survive.\n\n"
    "Output your durable notes as plain text. Start with a markdown heading.\n"
    "Do NOT use any tools — just output the notes directly.\n\n"
    "Focus on:\n"
    "- Standing user instructions or preferences from this session\n"
    "- Key decisions made and their rationale\n"
    "- Technical context that would be expensive to rediscover\n"
    "- Anything the user explicitly asked you to remember\n\n"
    "If nothing is worth persisting, reply with exactly: NO_NOTES"
)


class MemoryFlush:
    """
    Pre-compaction memory flush — active model writes durable notes.

    Uses the active model (same LLM the user is chatting with) to
    persist important context before the SRE Agent summarizes it away.

    A2 Architecture (direct I/O):
    - The LLM outputs plain text notes (no tool calls)
    - This class writes the notes directly to disk (bypasses tool executor)
    - Path is sandboxed to self.memory_dir / {today}.md (code-enforced)
    - GHOST-9, staging, and tool whitelist are all irrelevant

    Flush is optional and fail-safe:
    - If flush fails (timeout, model error), compaction proceeds without it
    - If flush writes 0 files, that's valid (not all sessions have noteworthy content)
    - Flush never mutates chat history, directives, or session state (Invariant D)
    """

    def __init__(self, config: Dict, workspace_path: str):
        """
        Initialize MemoryFlush from summarizer config.

        Args:
            config: Full summarizer config dict (from load_summarizer_config()).
            workspace_path: Absolute path to workspace root.
        """
        flush_config = config.get("memory_flush", {})

        self.enabled = flush_config.get("enabled", True)
        self.max_flush_tokens = flush_config.get("max_flush_tokens", MAX_FLUSH_TOKENS)
        self.use_active_model = flush_config.get("use_active_model", True)
        self.flush_model = flush_config.get("model", None)
        self.timeout_seconds = flush_config.get("timeout_seconds", 15)

        # Pruning configuration
        self.retention_days = flush_config.get("retention_days", 30)
        self.max_total_size_kb = flush_config.get("max_total_size_kb", 512)
        self.max_files = flush_config.get("max_files", 60)

        self.workspace_path = Path(workspace_path)
        self.memory_dir = self.workspace_path / ".pinpals" / "memory"

    async def execute_flush(
        self,
        messages_to_compact: List[Dict],
        llm_callback: Optional[Callable] = None,
        send_event: Optional[Callable] = None
    ) -> List[str]:
        """
        Execute memory flush. Returns list of files written.

        A2 Architecture: The LLM produces plain text notes, then this method
        writes them directly to disk. No tool executor involvement.

        Args:
            messages_to_compact: Messages about to be summarized by SRE.
            llm_callback: Callable to invoke the active model. If None,
                          flush is skipped (Invariant E: graceful degradation).
            send_event: Optional SSE event sender for UI progress feedback.

        Returns:
            List of file paths written during flush. Empty list on skip/failure.
        """
        if not self.enabled:
            return []

        if llm_callback is None:
            print("[MemoryFlush] No LLM callback provided — skipping flush")
            return []

        # Step 0: Prune old flush files (cheap operation)
        self._prune_old_files()

        # Build the flush prompt
        flush_prompt = FLUSH_SYSTEM_PROMPT

        # Build a compact representation of messages to compact
        compact_repr = self._build_compact_representation(messages_to_compact)

        flush_messages = [
            {"role": "system", "content": flush_prompt},
            {"role": "user", "content": (
                "The following messages are about to be compacted. "
                "Review them and output any important context as durable notes.\n\n"
                f"{compact_repr}"
            )}
        ]

        # Emit UX progress event before flush model call
        if send_event:
            try:
                send_event("progress", {
                    "message": "\U0001f9e0 Pausing to write durable memories to disk. This may take 5\u201315 seconds...",
                    "phase": "memory_flush"
                })
            except Exception:
                pass

        # Execute flush with timeout — capture the LLM's text response
        notes_text = None
        try:
            notes_text = await asyncio.wait_for(
                self._call_flush_model(flush_messages, llm_callback),
                timeout=self.timeout_seconds
            )
        except asyncio.TimeoutError:
            print(f"[MemoryFlush] Timeout after {self.timeout_seconds}s — skipping")
            if send_event:
                try:
                    send_event("progress", {
                        "message": "\u26a0\ufe0f Memory flush timed out — continuing without notes",
                        "phase": "memory_flush_done"
                    })
                except Exception:
                    pass
            return []
        except Exception as e:
            print(f"[MemoryFlush] Error during flush — skipping: {e}")
            if send_event:
                try:
                    send_event("progress", {
                        "message": "\u26a0\ufe0f Memory flush error — continuing without notes",
                        "phase": "memory_flush_done"
                    })
                except Exception:
                    pass
            return []

        # Write the LLM's notes directly to disk (A2: direct I/O)
        file_path = self._write_flush_notes(notes_text)

        if file_path:
            print(f"[MemoryFlush] Wrote notes to: {file_path}")
            if send_event:
                try:
                    send_event("progress", {
                        "message": "\u2705 Memory flush complete",
                        "phase": "memory_flush_done"
                    })
                except Exception:
                    pass
            return [file_path]
        else:
            print("[MemoryFlush] No notes to persist (valid — nothing noteworthy)")
            if send_event:
                try:
                    send_event("progress", {
                        "message": "\u2139\ufe0f Nothing worth memorizing this cycle",
                        "phase": "memory_flush_done"
                    })
                except Exception:
                    pass
            return []

    def _write_flush_notes(self, notes_content: Optional[str]) -> Optional[str]:
        """
        Write flush notes directly to disk (bypasses tool executor).

        Path-sandboxed: only writes to self.memory_dir / {today}.md.
        Creates parent dirs if needed. Appends if file exists.

        Args:
            notes_content: The LLM's text output. None or "NO_NOTES" → skip.

        Returns:
            The file path written as a string, or None if nothing was written.
        """
        if not notes_content or notes_content.strip() == "NO_NOTES":
            return None

        # Strip any leading/trailing whitespace from the LLM response
        notes_content = notes_content.strip()
        if not notes_content:
            return None

        self.memory_dir.mkdir(parents=True, exist_ok=True)
        today = datetime.now().strftime("%Y-%m-%d")
        target = self.memory_dir / f"{today}.md"

        try:
            if target.exists():
                # Append mode: add separator before new content
                existing = target.read_text(encoding="utf-8")
                target.write_text(
                    existing + "\n\n---\n\n" + notes_content,
                    encoding="utf-8"
                )
            else:
                target.write_text(notes_content, encoding="utf-8")
            return str(target)
        except OSError as e:
            print(f"[MemoryFlush] Failed to write flush notes: {e}")
            return None

    async def _call_flush_model(
        self,
        flush_messages: List[Dict],
        llm_callback: Callable
    ) -> Optional[str]:
        """
        Call the LLM for the flush turn and return its text response.

        The callback follows the standard AgentLoop LLM callback interface:
            async def callback(prompt: str, context: dict) -> str

        A2 Architecture: No tools are provided. The LLM outputs plain text
        notes which the caller writes to disk via _write_flush_notes().

        Returns:
            The LLM's text response (flush notes), or None on error.
        """
        # Build a single prompt string from the flush messages
        prompt_parts = []
        for msg in flush_messages:
            role = msg.get("role", "system")
            content = msg.get("content", "")
            if role == "system":
                prompt_parts.append(content)
            else:
                prompt_parts.append(f"\n---\n{content}")
        prompt = "\n\n".join(prompt_parts)

        # Context dict: no tools, silent mode, capped output
        context = {
            "flush_mode": True,
            "silent": True,
            "no_tools": True,
            "max_tokens": self.max_flush_tokens,
        }

        try:
            response = await llm_callback(prompt, context)
            return response if isinstance(response, str) else str(response) if response else None
        except Exception as e:
            print(f"[MemoryFlush] LLM callback error: {e}")
            raise

    def _build_compact_representation(
        self,
        messages: List[Dict],
        max_chars: int = 20000
    ) -> str:
        """
        Build a compact text representation of messages for the flush prompt.

        Limits total size to avoid blowing up the flush call's input tokens.
        Focuses on user messages, assistant responses, and tool results.

        Args:
            messages: Messages to represent.
            max_chars: Maximum characters for the representation.

        Returns:
            Compact text representation.
        """
        parts = []
        used_chars = 0

        for msg in messages:
            role = msg.get("role", "unknown")
            content = msg.get("content", "")

            if isinstance(content, list):
                # Extract text from content parts
                text_parts = []
                for part in content:
                    if isinstance(part, dict):
                        text = part.get("text", "")
                        if text:
                            text_parts.append(text)
                content = "\n".join(text_parts)

            if not isinstance(content, str):
                content = str(content)

            # Truncate individual messages to keep total manageable
            max_per_msg = min(2000, max_chars - used_chars)
            if max_per_msg <= 0:
                parts.append(f"\n[... {len(messages) - len(parts)} more messages truncated ...]")
                break

            if len(content) > max_per_msg:
                content = content[:max_per_msg] + "... [truncated]"

            entry = f"[{role}]: {content}"
            parts.append(entry)
            used_chars += len(entry)

        return "\n\n".join(parts)

    # ════════════════════════════════════════════════════════════════
    # FILE PRUNING (Gap #1 from audit)
    # ════════════════════════════════════════════════════════════════

    def _prune_old_files(self) -> int:
        """
        Prune old memory flush files according to retention policy.

        Runs at the START of each execute_flush() call (before writing).
        Three independent policies, all enforced:
          1. Delete files older than retention_days
          2. If total size exceeds max_total_size_kb, delete oldest (LRU)
          3. If file count exceeds max_files, delete oldest

        Returns:
            Number of files deleted.
        """
        if not self.memory_dir.exists():
            return 0

        deleted = 0
        md_files = sorted(
            self.memory_dir.glob("*.md"),
            key=lambda f: f.stat().st_mtime
        )

        if not md_files:
            return 0

        # Policy 1: Age-based retention
        cutoff_time = time.time() - (self.retention_days * 86400)
        for f in list(md_files):
            try:
                if f.stat().st_mtime < cutoff_time:
                    f.unlink()
                    md_files.remove(f)
                    deleted += 1
            except OSError:
                pass

        # Policy 2: Total size cap (LRU eviction)
        max_bytes = self.max_total_size_kb * 1024
        total_size = sum(f.stat().st_size for f in md_files if f.exists())
        while total_size > max_bytes and md_files:
            oldest = md_files.pop(0)
            try:
                file_size = oldest.stat().st_size
                oldest.unlink()
                total_size -= file_size
                deleted += 1
            except OSError:
                pass

        # Policy 3: File count cap
        while len(md_files) > self.max_files:
            oldest = md_files.pop(0)
            try:
                oldest.unlink()
                deleted += 1
            except OSError:
                pass

        if deleted > 0:
            print(f"[MemoryFlush] Pruned {deleted} old memory file(s)")

        return deleted
