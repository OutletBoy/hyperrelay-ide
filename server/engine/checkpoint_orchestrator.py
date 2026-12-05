"""
Checkpoint Orchestrator for HyperRelay T1.5
=============================================
Centralized coordinator for the full compaction pipeline.

Wraps the existing CheckpointManager, SREAgent, and new
MemoryFlush + AdaptiveContextWindow + TokenMonitor into a
single entry point.

Phase: T1.5 — Context Extension & Compaction Pipeline
Author: Cascade (PSA)

Pipeline Stages:
  Stage 1: Memory Flush (active model writes durable notes)
  Stage 2: SRE Manifest (existing SREAgent updates XML manifest)
  Stage 3: Context Rebuild (adaptive window + condensed context)

Usage in routes.py:
    orchestrator = CheckpointOrchestrator(...)
    result = await orchestrator.check_and_act(messages, send_event, llm_callback)
    messages = result.messages

Usage in agentic loop (mid-stream):
    orchestrator.token_monitor.update(messages)
    if orchestrator.token_monitor.should_compact:
        result = await orchestrator.check_and_act(messages, ...)
        messages = result.messages
"""

import json
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Callable, Awaitable

from .token_counter import estimate_tokens, get_token_limit
from .checkpoint_manager import CheckpointManager
from .adaptive_window import AdaptiveContextWindow
from .memory_flush import MemoryFlush
from .token_monitor import TokenMonitor
from .context_utils import (
    load_summarizer_config,
    token_budget_slice,
    build_bounded_synthetic,
)


# ════════════════════════════════════════════════════════════════
# COMPACTION RESULT
# ════════════════════════════════════════════════════════════════

@dataclass
class CompactionResult:
    """Result of a compaction pipeline run."""
    compacted: bool = False
    messages: List[Dict] = field(default_factory=list)
    tokens_saved: int = 0
    checkpoint_number: int = 0
    memory_files: List[str] = field(default_factory=list)
    stage_reached: str = "none"  # none | flush | sre | rebuild | emergency
    duration_ms: int = 0
    reason: str = ""


class CheckpointOrchestrator:
    """
    Centralized coordinator for the full compaction pipeline.

    Wraps existing components (CheckpointManager, SREAgent) and new
    T1.5 components (MemoryFlush, AdaptiveContextWindow, TokenMonitor)
    into a single entry point.

    Instantiated per-request — no shared mutable state between requests.
    Chat file locking is handled by the existing FileLockManager in routes.py.
    """

    def __init__(
        self,
        project_root: str,
        model: str,
        chat_file: str = "default.json",
        config: Optional[Dict] = None,
    ):
        """
        Initialize the orchestrator with all sub-components.

        Args:
            project_root: Absolute path to workspace root.
            model: Current model identifier (e.g., "gpt-5.1").
            chat_file: Chat file name for isolation.
            config: Optional full config dict. If None, loaded from disk.
        """
        self.project_root = project_root
        self.model = model
        self.chat_file = chat_file

        # Load T1.5 config (with defaults for missing keys)
        self._config = config or {}
        self._summarizer_config = self._config.get("summarizer", None)
        if self._summarizer_config is None:
            self._summarizer_config = load_summarizer_config()

        # Initialize sub-components
        self.checkpoint_mgr = CheckpointManager(
            workspace_path=project_root,
            model=model,
            chat_file=chat_file
        )

        self.adaptive_window = AdaptiveContextWindow(self._summarizer_config)

        self.memory_flush = MemoryFlush(
            config=self._summarizer_config,
            workspace_path=project_root
        )

        self.token_monitor = TokenMonitor(
            model=model,
            config=self._summarizer_config
        )

    async def check_and_act(
        self,
        messages: List[Dict],
        send_event: Optional[Callable] = None,
        llm_callback: Optional[Callable] = None,
        raw_chat_tokens: Optional[int] = None,
        target_model: Optional[str] = None,
        force: bool = False,
    ) -> CompactionResult:
        """
        Full compaction pipeline.

        1. Check if compaction is needed (via existing should_summarize
           or TokenMonitor signals)
        2. If force_truncate (95%+): emergency truncation (CDD-3)
        3. If compact (85%+): run full pipeline:
           a. Stage 1: Memory Flush (active model writes notes)
           b. Stage 2: SRE Manifest (existing create_checkpoint)
           c. Stage 3: Adaptive Context Rebuild
        4. Return CompactionResult with condensed messages

        Args:
            messages: Full message list (will not be mutated).
            send_event: Optional SSE event sender for UI feedback.
            llm_callback: Callable to invoke the active model (for flush).
            raw_chat_tokens: Raw chat token count (for first-trigger accuracy).
            target_model: If relaying, the target model name.
            force: If True, force compaction regardless of thresholds.

        Returns:
            CompactionResult with compacted messages and metadata.
        """
        start_time = time.time()

        # ── Step 0: Check if compaction needed ────────────────────
        if not force:
            should, reason = self.checkpoint_mgr.should_summarize(
                messages=messages,
                target_model=target_model,
                raw_chat_tokens=raw_chat_tokens,
            )

            if not should and not self.token_monitor.should_compact:
                return CompactionResult(
                    compacted=False,
                    messages=list(messages),
                    reason=reason,
                )
        else:
            reason = "Force compaction requested"

        print(f"🔄 [Orchestrator] Compaction triggered: {reason}")

        # H5 Fix: Emit checkpoint_start to complete the SSE lifecycle
        # (checkpoint_start → checkpoint_stage(s) → checkpoint_complete)
        if send_event:
            _safe_send(send_event, "checkpoint_start", {
                "reason": reason,
                "force": force,
            })

        # ── Step 0b: Emergency truncation at 95%+ (CDD-3) ────────
        if self.token_monitor.should_force_truncate:
            return self._emergency_truncate(messages, start_time)

        # ── Stage 1: Memory Flush ─────────────────────────────────
        memory_files = []
        stage = "flush"

        if self.memory_flush.enabled and llm_callback:
            try:
                if send_event:
                    _safe_send(send_event, "checkpoint_stage", {
                        "stage": "memory_flush",
                        "message": "Persisting important context..."
                    })

                # Determine which messages will be compacted (old messages)
                # We need to know the recent window to figure out old vs recent
                manifest_tokens = 0
                existing_manifest = self.checkpoint_mgr.state.get("current_manifest")
                if existing_manifest:
                    manifest_tokens = estimate_tokens(existing_manifest)

                recent, _ = self.adaptive_window.calculate_recent_window(
                    messages, self.model, manifest_tokens
                )
                recent_count = len(recent)
                messages_to_compact = messages[:-recent_count] if recent_count < len(messages) else []

                if messages_to_compact:
                    memory_files = await self.memory_flush.execute_flush(
                        messages_to_compact=messages_to_compact,
                        llm_callback=llm_callback,
                        send_event=send_event,
                    )
            except Exception as e:
                # Invariant E: flush failure never blocks compaction
                print(f"⚠️ [Orchestrator] Memory flush failed (continuing): {e}")

        # ── Stage 2: SRE Manifest ────────────────────────────────
        stage = "sre"

        if send_event:
            _safe_send(send_event, "checkpoint_stage", {
                "stage": "sre_manifest",
                "message": "Generating context summary..."
            })

        try:
            checkpoint_result = await self.checkpoint_mgr.create_checkpoint(
                messages=messages,
                force=force,
                llm_callback=llm_callback,
            )
        except Exception as e:
            print(f"❌ [Orchestrator] SRE checkpoint failed: {e}")
            return CompactionResult(
                compacted=False,
                messages=list(messages),
                reason=f"SRE checkpoint failed: {e}",
                stage_reached=stage,
                duration_ms=_elapsed_ms(start_time),
            )

        # ── T1.6 Fix: Detect aborted checkpoint (empty old_messages guard) ──
        # If create_checkpoint returned with no breadcrumb and 0 tokens saved,
        # the split produced 0 messages to summarize. Do NOT rebuild context —
        # return originals to prevent wiping chat with an empty manifest.
        tokens_saved = checkpoint_result.get("tokens_saved", 0)
        breadcrumb = checkpoint_result.get("breadcrumb", "")
        if tokens_saved == 0 and not breadcrumb:
            duration_ms = _elapsed_ms(start_time)
            print(f"⚠️ [Orchestrator] Checkpoint aborted (0 messages to summarize) — "
                  f"returning original messages unchanged ({duration_ms}ms)")
            if send_event:
                _safe_send(send_event, "checkpoint_complete", {
                    "tokens_saved": 0,
                    "checkpoint_number": checkpoint_result.get("checkpoint_number", 0),
                    "memory_files": memory_files,
                    "duration_ms": duration_ms,
                    "recent_messages": len(messages),
                    "recent_tokens": 0,
                    "aborted": True,
                })
            return CompactionResult(
                compacted=False,
                messages=list(messages),
                tokens_saved=0,
                checkpoint_number=checkpoint_result.get("checkpoint_number", 0),
                memory_files=memory_files,
                stage_reached="sre",
                duration_ms=duration_ms,
                reason="Aborted: 0 messages to summarize after split",
            )

        # ── Stage 3: Adaptive Context Rebuild ────────────────────
        stage = "rebuild"

        manifest = checkpoint_result.get("manifest", "")
        checkpoint_num = checkpoint_result.get("checkpoint_number", 0)

        # Use the adaptive window to select recent messages
        manifest_tokens = estimate_tokens(manifest) if manifest else 0
        recent_messages, recent_tokens = self.adaptive_window.calculate_recent_window(
            messages, self.model, manifest_tokens
        )

        # Build condensed context using existing CheckpointManager method
        if manifest:
            condensed = self.checkpoint_mgr.build_condensed_context(
                manifest=manifest,
                recent_messages=recent_messages,
                breadcrumb=breadcrumb,
            )
        else:
            # No manifest produced (too few messages?) — return originals
            condensed = list(messages)

        duration_ms = _elapsed_ms(start_time)

        # T1.6 Fix: Compute actual before/after prompt tokens for accurate UX.
        # raw_chat_tokens is per-message content estimation (matching the
        # context wheel). Fallback: json.dumps per-message for stripped history.
        baseline = self.checkpoint_mgr._get_cached_baseline_overhead()
        before_tokens = (raw_chat_tokens or sum(
            estimate_tokens(json.dumps(m, default=str)) for m in messages
        )) + baseline
        after_tokens = manifest_tokens + recent_tokens + baseline
        effective_savings = max(0, before_tokens - after_tokens)

        if send_event:
            _safe_send(send_event, "checkpoint_complete", {
                "tokens_saved": effective_savings,
                "checkpoint_number": checkpoint_num,
                "memory_files": memory_files,
                "duration_ms": duration_ms,
                "recent_messages": len(recent_messages),
                "recent_tokens": recent_tokens,
                "before_tokens": before_tokens,
                "after_tokens": after_tokens,
                "manifest_tokens": manifest_tokens,
            })

        pct_saved = round(effective_savings / before_tokens * 100) if before_tokens > 0 else 0
        print(f"✅ [Orchestrator] Compaction complete in {duration_ms}ms: "
              f"{before_tokens:,} → {after_tokens:,} tokens ({pct_saved}% reduction), "
              f"kept {len(recent_messages)} recent ({recent_tokens:,} tokens), "
              f"{len(memory_files)} memory files")

        return CompactionResult(
            compacted=True,
            messages=condensed,
            tokens_saved=effective_savings,
            checkpoint_number=checkpoint_num,
            memory_files=memory_files,
            stage_reached=stage,
            duration_ms=duration_ms,
            reason=reason,
        )

    def _emergency_truncate(
        self,
        messages: List[Dict],
        start_time: float
    ) -> CompactionResult:
        """
        CDD-3: Emergency truncation at 95%+ usage.

        Skips memory flush and SRE entirely. Produces a bounded
        synthetic context block + token-budgeted recent messages.
        Guaranteed to fit within any model's context window.

        Args:
            messages: Full message list.
            start_time: Pipeline start time for duration tracking.

        Returns:
            CompactionResult with emergency-truncated context.
        """
        print("🚨 [Orchestrator] EMERGENCY TRUNCATION (95%+ usage)")

        # Get existing manifest for the synthetic block
        existing_manifest = self.checkpoint_mgr.state.get("current_manifest", "")

        # Build bounded synthetic context block (<=500 tokens)
        synthetic = build_bounded_synthetic(
            manifest=existing_manifest,
            max_tokens=500
        )

        # Get recent messages within 3K emergency budget
        emergency_recent, emergency_tokens = token_budget_slice(
            messages, max_tokens=3000, min_messages=2
        )

        # Assemble emergency context
        condensed = [
            {"role": "system", "content": synthetic}
        ]
        condensed.extend(emergency_recent)

        # Inject truncation marker
        condensed.append({
            "role": "system",
            "content": (
                "<EPHEMERAL_MESSAGE>\n"
                "[CONTEXT_TRUNCATED] Emergency compaction was triggered because "
                "context usage exceeded 95%. Some conversation history may be "
                "unavailable. Use read_checkpoint to access archived context.\n"
                "</EPHEMERAL_MESSAGE>"
            )
        })

        # Estimate tokens saved
        original_tokens = sum(
            estimate_tokens(json.dumps(m, default=str)) for m in messages
        )
        new_tokens = sum(
            estimate_tokens(json.dumps(m, default=str)) for m in condensed
        )
        tokens_saved = original_tokens - new_tokens

        duration_ms = _elapsed_ms(start_time)

        print(f"🚨 [Orchestrator] Emergency truncation complete in {duration_ms}ms: "
              f"saved {tokens_saved:,} tokens, kept {len(emergency_recent)} recent "
              f"({emergency_tokens:,} tokens)")

        return CompactionResult(
            compacted=True,
            messages=condensed,
            tokens_saved=tokens_saved,
            checkpoint_number=self.checkpoint_mgr.state.get("current_checkpoint", 0),
            memory_files=[],
            stage_reached="emergency",
            duration_ms=duration_ms,
            reason="Emergency truncation (95%+ usage)",
        )


# ════════════════════════════════════════════════════════════════
# HELPERS
# ════════════════════════════════════════════════════════════════

def _elapsed_ms(start: float) -> int:
    """Calculate elapsed milliseconds since start."""
    return int((time.time() - start) * 1000)


def _safe_send(send_event: Callable, event_type: str, data: Dict) -> None:
    """Send an SSE event, swallowing errors to avoid pipeline interruption."""
    try:
        send_event(event_type, data)
    except Exception as e:
        print(f"[Orchestrator] SSE send error (non-fatal): {e}")
