"""
Checkpoint Manager
==================
Handles automatic context summarization and checkpoint storage.
Implements the "Cognitive Garbage Collector" for HyperRelay.

Phase: 9.3
Author: HyperRelay Architect

Key Features:
- Token-triggered summarization (85% threshold)
- State Accumulation (update manifest, never summarize recursively)
- Checkpoint storage with retrieval tool
- "Hotel California" safety valve for GPT handoffs
"""

import os
import json
import asyncio
import hashlib
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from datetime import datetime

from .token_counter import (
    estimate_tokens,
    get_token_limit,
    SUMMARIZE_THRESHOLD
)
from .sre_agent import SREAgent, extract_facts, apply_ghost_logic
from .context_stats import (
    estimate_chat_tokens,
    get_recent_messages_since_checkpoint,
    compute_dynamic_soft_limit_min,
)


# ════════════════════════════════════════════════════════════════
# CHECKPOINT CONFIGURATION
# ════════════════════════════════════════════════════════════════

# Tier 1: Keep last N messages verbatim
MAX_RECENT_MESSAGES = 8

# "Hotel California" safety valve: Force summarization for GPT handoffs
GPT_SAFE_THRESHOLD = 100000  # 100k tokens (GPT has 128k limit)

# Soft token limit: Trigger summarization at this threshold (cost efficiency)
# Industry standard: ~20-25% of context window for optimal cost/performance
# Now configurable via relay/config.json -> summarizer.soft_token_limit
def _get_soft_token_limit() -> int:
    """Read soft token limit from config.json, with fallback."""
    try:
        config_path = Path(__file__).parent.parent.parent / "relay" / "config.json"
        if config_path.exists():
            with open(config_path, 'r', encoding='utf-8-sig') as f:
                config = json.load(f)
                return config.get('summarizer', {}).get('soft_token_limit', 40000)
    except Exception as e:
        print(f"⚠️ [CheckpointManager] Could not read soft_token_limit from config: {e}")
    return 40000  # Default

# NOTE: SOFT_TOKEN_LIMIT is read dynamically via _get_soft_token_limit() in
# should_summarize() so config changes take effect without server restart.

# Models that need the Hotel California treatment
LIMITED_CONTEXT_MODELS = {
    "gpt-5.1": 128000,
    "gpt-5.2": 128000,
    "gpt-4o": 128000,
    "gpt-4o-mini": 128000,
}


class CheckpointManager:
    """
    Manages conversation checkpoints and summarization.
    
    The "Cognitive Garbage Collector" that maintains high-fidelity
    state manifests while keeping context windows manageable.
    
    Features:
    - Token-triggered summarization at 85% capacity
    - Tiered windowing (Tier 1: verbatim, Tier 2: manifest)
    - Checkpoint storage in .pinpals/checkpoints/
    - read_checkpoint tool for archive retrieval
    - Hotel California safety valve for GPT handoffs
    """
    
    def __init__(self, workspace_path: str, model: str = "gpt-5.1", chat_file: str = "default.json"):
        """
        Initialize Checkpoint Manager.
        
        Args:
            workspace_path: Path to workspace root
            model: Current model being used
            chat_file: Chat file name for isolation (e.g., "default.json")
        """
        self.workspace_path = Path(workspace_path)
        self.pinpals_dir = self.workspace_path / ".pinpals"
        self.model = model
        self.chat_file = chat_file
        
        # Create chat-specific folder for isolation
        self.chat_id = self._get_chat_id(chat_file)
        self.checkpoints_dir = self.pinpals_dir / "checkpoints" / self.chat_id
        
        # Ensure directories exist
        self.checkpoints_dir.mkdir(parents=True, exist_ok=True)
        
        # Load or initialize state
        self.state = self._load_state()
        
        # SRE Agent for manifest generation
        self.sre_agent = SREAgent()
        
        # Baseline overhead cache (60s TTL — avoids recomputing on every message)
        self._baseline_cache: Optional[int] = None
        self._baseline_cache_time: float = 0.0
        
        print(f"🏛️ [Checkpoint Manager] Initialized for model {model}, chat: {self.chat_id}")
    
    
    def _get_cached_baseline_overhead(self) -> int:
        """
        Get the total non-chat token overhead (system prompt, tools, rules,
        SOUL, skills, memory, learning, MCP, roles) with a 60-second cache.
        
        This is used by should_summarize() to compare TOTAL context against
        the soft limit, not just chat tokens.
        """
        now = time.time()
        if self._baseline_cache is not None and (now - self._baseline_cache_time) < 60:
            return self._baseline_cache
        
        try:
            from .context_stats import get_baseline_overhead
            relay_dir = str(Path(__file__).parent.parent.parent / "relay")
            self._baseline_cache = get_baseline_overhead(
                str(self.workspace_path), relay_dir
            )
        except Exception as e:
            print(f"⚠️ [CheckpointManager] Baseline estimate failed, using fallback: {e}")
            self._baseline_cache = 10000  # Conservative fallback
        
        self._baseline_cache_time = now
        return self._baseline_cache

    def ensure_prompts_dir(self):
        """Ensure SRE prompts directory exists with defaults"""
        prompts_dir = self.pinpals_dir / 'sre_prompts'
        prompts_dir.mkdir(parents=True, exist_ok=True)
        return prompts_dir

    def _get_chat_id(self, chat_file: str) -> str:
        """
        Generate readable chat ID for folder isolation.
        
        Format: {filename}_{hash8}
        Example: "default.json" -> "default_a3f2c1b9"
        """
        basename = Path(chat_file).stem
        hash_suffix = hashlib.md5(chat_file.encode()).hexdigest()[:8]
        return f"{basename}_{hash_suffix}"
    
    def _load_state(self) -> Dict:
        """Load checkpoint state from disk, with self-healing validation."""
        state_path = self.checkpoints_dir / "state.json"
        if state_path.exists():
            try:
                state = json.loads(state_path.read_text())
                # T1.6 Self-Healing: Detect and invalidate empty/broken manifests
                # from the empty compaction bug (trigger fired, 0 messages summarized)
                if state.get("current_manifest") and self._is_empty_manifest(state):
                    cp_num = state.get("current_checkpoint", 0)
                    print(f"🔧 [Checkpoint] Self-healing: invalidating empty manifest "
                          f"from checkpoint {cp_num} (0 messages were actually summarized)")
                    state["current_manifest"] = None
                    state["last_checkpoint_message_count"] = None
                    # Don't reset checkpoint number — preserve history
                    # Save corrected state so this only runs once
                    self.checkpoints_dir.mkdir(parents=True, exist_ok=True)
                    state_path.write_text(json.dumps(state, indent=2))
                state.setdefault("last_checkpoint_message_count", None)
                return state
            except:
                pass

        return {
            "current_checkpoint": 0,
            "current_manifest": None,
            "goal": "",
            "last_updated": None,
            "last_checkpoint_message_count": None,
        }

    def _checkpoint_file_candidates(self, checkpoint_num: int) -> List[Path]:
        """Return supported filename variants for a checkpoint number."""
        candidates: List[Path] = [self.checkpoints_dir / f"checkpoint_{checkpoint_num}.json"]
        try:
            cp_int = int(checkpoint_num)
            padded_path = self.checkpoints_dir / f"checkpoint_{cp_int:03d}.json"
            if padded_path not in candidates:
                candidates.append(padded_path)
        except Exception:
            pass
        return candidates
    
    def _is_empty_manifest(self, state: Dict) -> bool:
        """
        T1.6 Self-Healing: Check if a manifest is empty/broken.
        
        An empty manifest is one created by the empty compaction bug where
        the trigger fired but 0 messages were actually summarized. These
        contain only XML boilerplate with placeholder content like
        "(Waiting for initial user objective)" and "Session initialized."
        
        Detection strategy: check the latest checkpoint file on disk.
        If raw_messages is empty (message_count == 0), the manifest is broken.
        Falls back to content heuristics if checkpoint file is missing.
        """
        cp_num = state.get("current_checkpoint", 0)
        if cp_num <= 0:
            return False
        
        # Primary check: inspect the checkpoint file for message_count
        for cp_file in self._checkpoint_file_candidates(cp_num):
            if cp_file.exists():
                try:
                    cp_data = json.loads(cp_file.read_text())
                    if cp_data.get("message_count", -1) == 0:
                        return True
                    if not cp_data.get("raw_messages"):
                        return True
                    break
                except:
                    pass
        
        # Fallback: content heuristic — empty manifests contain placeholder text
        manifest = state.get("current_manifest", "")
        if not manifest:
            return False
        empty_indicators = [
            "(Waiting for initial user objective)",
            "Awaiting user input to establish session context",
            "Session initialized.",
        ]
        manifest_lower = manifest.lower()
        indicator_matches = sum(1 for ind in empty_indicators if ind.lower() in manifest_lower)
        # If 2+ indicators match AND manifest is small (<500 tokens), it's empty
        if indicator_matches >= 2 and len(manifest) < 2000:
            return True
        
        return False
    
    def _save_state(self) -> None:
        """Save checkpoint state to disk.

        CW-6: Atomic write via tmp-then-replace.  On POSIX this is a single
        rename(2) syscall — the original file survives until the new one is
        fully written.  On Windows, Path.replace() is not POSIX-atomic but is
        far safer than a direct overwrite because the original is only removed
        after the new file is fully flushed.
        """
        self.state["last_updated"] = datetime.now().isoformat()
        state_path = self.checkpoints_dir / "state.json"
        tmp_path = state_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(self.state, indent=2))
        tmp_path.replace(state_path)
    
    def should_summarize(
        self,
        messages: List[Dict],
        target_model: Optional[str] = None,
        raw_chat_tokens: Optional[int] = None
    ) -> Tuple[bool, str]:
        """
        Check if we should trigger summarization.
        
        Two-state logic:
          - NO manifest: Use raw_chat_tokens for accurate first-trigger detection
            (catches large tool_result content that _load_chat_history strips).
          - MANIFEST exists: Compute EFFECTIVE context = manifest + recent + baseline.
            Only re-trigger if the LLM would actually exceed the soft limit.
            This prevents the "every message re-triggers" problem.
        
        Args:
            messages: Full message history (may be stripped of tool content)
            target_model: If relaying, the target model
            raw_chat_tokens: Token count from the raw chat file (used for first trigger)
            
        Returns:
            (should_summarize: bool, reason: str)
        """
        baseline = self._get_cached_baseline_overhead()
        soft_limit = _get_soft_token_limit()
        
        # Enforce dynamic minimum: soft_limit must be at least baseline + small buffer.
        # This prevents premature triggers when a stale config value is below
        # the actual overhead (e.g., 5K limit with 8K baseline = instant trigger).
        # Uses shared context_stats formula (model-aware recent budget + manifest).
        dynamic_min = compute_dynamic_soft_limit_min(
            baseline_overhead=baseline,
            model_limit=get_token_limit(self.model),
        )
        if soft_limit < dynamic_min:
            print(f"⚠️ [Checkpoint] soft_limit {soft_limit:,} < dynamic_min {dynamic_min:,} "
                  f"(baseline={baseline:,}). Flooring to {dynamic_min:,}.")
            soft_limit = dynamic_min
        
        # ── STATE B: Manifest already exists ──────────────────────────
        # After a checkpoint, only re-trigger if the EFFECTIVE context
        # (manifest + messages SINCE checkpoint + baseline) exceeds soft limit.
        # Uses timestamp filtering (same as context_stats.py recent_msg_tokens)
        # so the trigger fires at the same % the wheel displays.
        # After compaction, last_updated=now → recent=0 → no re-trigger loop.
        existing_manifest = self.state.get("current_manifest")
        if existing_manifest:
            manifest_tokens = estimate_tokens(existing_manifest)
            
            # Count only messages SINCE the last checkpoint.
            # The manifest covers everything before last_updated; helper handles
            # mixed timestamp formats + fallback slicing for legacy chats.
            last_updated = self.state.get("last_updated")
            checkpoint_msg_count = self.state.get("last_checkpoint_message_count")
            recent_msgs = get_recent_messages_since_checkpoint(
                messages,
                last_updated,
                fallback_start_index=checkpoint_msg_count,
                fallback_tail_count=10,
            )

            recent_tokens = estimate_chat_tokens(recent_msgs)
            effective_tokens = manifest_tokens + recent_tokens + baseline
            
            if effective_tokens >= soft_limit:
                return True, (
                    f"Re-summarize: {effective_tokens:,} effective tokens "
                    f"({manifest_tokens:,} manifest + {recent_tokens:,} recent "
                    f"[{len(recent_msgs)} msgs since checkpoint] + {baseline:,} baseline) "
                    f">= {soft_limit:,} limit"
                )
            
            # "Hotel California" still applies even with manifest
            if target_model and target_model in LIMITED_CONTEXT_MODELS:
                if effective_tokens > GPT_SAFE_THRESHOLD:
                    target_limit = LIMITED_CONTEXT_MODELS[target_model]
                    return True, (
                        f"Hotel California: {effective_tokens:,} effective > {GPT_SAFE_THRESHOLD:,} "
                        f"(target {target_model} has {target_limit:,} limit)"
                    )
            
            print(f"📊 [Checkpoint] Manifest exists, effective OK: {effective_tokens:,} tokens "
                  f"({manifest_tokens:,} manifest + {recent_tokens:,} recent "
                  f"[{len(recent_msgs)} msgs since checkpoint] + {baseline:,} baseline) "
                  f"< {soft_limit:,} soft limit")
            return False, "Below threshold (manifest exists)"
        
        # ── STATE A: No manifest yet (first trigger) ─────────────────
        # Use raw_chat_tokens if available — computed via per-message content
        # estimation (matching the context wheel) for trigger/display parity.
        if raw_chat_tokens is not None:
            chat_tokens = raw_chat_tokens
            src = 'per_msg'
        else:
            chat_tokens = estimate_chat_tokens(messages)
            src = 'per_msg_fallback'
        
        total_context_tokens = chat_tokens + baseline
        
        # "Hotel California" safety valve for GPT handoffs
        if target_model and target_model in LIMITED_CONTEXT_MODELS:
            target_limit = LIMITED_CONTEXT_MODELS[target_model]
            if total_context_tokens > GPT_SAFE_THRESHOLD:
                return True, (
                    f"Hotel California: {total_context_tokens:,} tokens > {GPT_SAFE_THRESHOLD:,} "
                    f"(target {target_model} has {target_limit:,} limit)"
                )
        
        # Soft limit check (cost-efficiency threshold)
        if total_context_tokens >= soft_limit:
            return True, (
                f"Efficiency: {total_context_tokens:,} tokens "
                f"({chat_tokens:,} chat[{src}] + {baseline:,} baseline) >= {soft_limit:,} limit"
            )
        
        # Standard threshold check (85% of model hard limit)
        model_limit = get_token_limit(self.model)
        usage_pct = (total_context_tokens / model_limit) if model_limit > 0 else 1.0
        if usage_pct >= SUMMARIZE_THRESHOLD:
            return True, f"Context at {usage_pct*100:.0f}% capacity"
        
        print(f"📊 [Checkpoint] Below threshold: {total_context_tokens:,} tokens "
              f"({chat_tokens:,} chat[{src}] + {baseline:,} baseline) < {soft_limit:,} soft limit")
        return False, "Below threshold"
    
    async def create_checkpoint(
        self,
        messages: List[Dict],
        goal: Optional[str] = None,
        force: bool = False,
        llm_callback: Optional[Callable] = None,
    ) -> Dict:
        """
        Create a checkpoint by summarizing old messages.
        
        Implements State Accumulation: Updates existing manifest instead
        of recursively summarizing.
        
        Args:
            messages: Full message history
            goal: User's original objective (extracted if not provided)
            force: If True, bypass minimum message count check (for manual summarization)
            
        Returns:
            {
                "checkpoint_number": N,
                "manifest": "<SESSION_MANIFEST>...",
                "condensed_messages": [recent messages],
                "tokens_saved": X,
                "breadcrumb": "{{ CHECKPOINT N: ... }}"
            }
        """
        # Extract goal if not provided
        if not goal:
            goal = self._extract_goal(messages)
        self.state["goal"] = goal
        
        # ═══ Delta-only summarization ═══
        # When a prior manifest exists, only process messages that accumulated
        # SINCE the last checkpoint boundary.  This prevents:
        #   1. Re-summarizing already-compressed messages (wasteful)
        #   2. Unbounded growth that exceeds the SRE summarizer's context window
        # The SRE agent's generate_manifest already supports state accumulation
        # via previous_manifest — we just feed it the delta.
        prior_summarized = 0
        if self.state.get("current_manifest"):
            _prior = self.state.get("last_checkpoint_message_count")
            if isinstance(_prior, int) and 0 < _prior < len(messages):
                prior_summarized = _prior
                print(f"📐 [Checkpoint] Delta mode: skipping {prior_summarized} "
                      f"already-summarized messages, processing {len(messages) - prior_summarized} new")
        
        all_messages = messages  # Full list preserved for early returns
        messages = messages[prior_summarized:]  # Only unsummarized for split logic
        
        # Split into old (to summarize) and recent (to keep verbatim)
        MIN_MESSAGES_TO_SPLIT = 3  # Need at least 1 old + 2 recent
        
        if len(messages) < MIN_MESSAGES_TO_SPLIT and not force:
            # Truly too few messages to split meaningfully
            print(f"⚠️ [Checkpoint] Skipped: only {len(messages)} messages "
                  f"(need >={MIN_MESSAGES_TO_SPLIT} to split).")
            return {
                "checkpoint_number": self.state["current_checkpoint"],
                "manifest": self.state["current_manifest"],
                "condensed_messages": all_messages,
                "tokens_saved": 0,
                "breadcrumb": None
            }
        
        if force:
            # Manual "Summarize Now": aggressive — keep only 1 recent
            keep_recent = 1 if len(messages) > 1 else 0
            old_messages = messages[:-keep_recent] if keep_recent else messages
            recent_messages = messages[-keep_recent:] if keep_recent else []
        elif len(messages) > MAX_RECENT_MESSAGES:
            # T1.5: Token-based windowing (replaces fixed count of 8)
            # Falls back to count-based MAX_RECENT_MESSAGES if adaptive_window disabled
            try:
                from .context_utils import token_budget_slice, model_recent_budget, load_summarizer_config
                _config = load_summarizer_config()
                _adaptive = _config.get("adaptive_window", {})
                if _adaptive.get("enabled", True):
                    _model_limit = get_token_limit(self.model)
                    _budget = model_recent_budget(_model_limit)
                    # Subtract manifest tokens if a manifest exists
                    _existing = self.state.get("current_manifest")
                    if _existing:
                        _budget = max(_budget - estimate_tokens(_existing), 400)
                    recent_messages, _recent_tok = token_budget_slice(
                        messages, max_tokens=_budget, min_messages=2
                    )
                    old_messages = messages[:-len(recent_messages)] if len(recent_messages) < len(messages) else []
                    # T1.6 Fix: If token window kept everything as "recent" (0 to summarize),
                    # this usually means _load_chat_history stripped tool_result content,
                    # making messages appear much smaller than raw_chat_tokens.
                    # Fall back to count-based split: keep at most half as recent.
                    if not old_messages and len(messages) >= MIN_MESSAGES_TO_SPLIT:
                        keep_recent = max(2, len(messages) // 2)
                        old_messages = messages[:-keep_recent]
                        recent_messages = messages[-keep_recent:]
                        print(f"📐 [Checkpoint] T1.5 token window kept all as recent — "
                              f"fallback split: {len(old_messages)} to summarize, "
                              f"{len(recent_messages)} recent")
                    else:
                        print(f"📐 [Checkpoint] T1.5 token window: {len(old_messages)} to summarize, "
                              f"{len(recent_messages)} recent ({_recent_tok:,} tokens, budget={_budget:,})")
                else:
                    # Disabled: legacy count-based behavior (SLO-6 backward compat)
                    old_messages = messages[:-MAX_RECENT_MESSAGES]
                    recent_messages = messages[-MAX_RECENT_MESSAGES:]
            except Exception as _aw_err:
                # Fallback if context_utils not available or adaptive window fails
                # (catches ImportError, UnboundLocalError from partial imports, etc.)
                print(f"⚠️ [Checkpoint] Adaptive window failed ({type(_aw_err).__name__}: {_aw_err}) — using count-based fallback")
                old_messages = messages[:-MAX_RECENT_MESSAGES]
                recent_messages = messages[-MAX_RECENT_MESSAGES:]
        else:
            # Adaptive window for few-but-large messages (e.g., tool_result heavy chats)
            # Keep half as recent (min 2), summarize the other half
            keep_recent = max(2, len(messages) // 2)
            old_messages = messages[:-keep_recent]
            recent_messages = messages[-keep_recent:]
            print(f"📐 [Checkpoint] Adaptive window: {len(old_messages)} to summarize, "
                  f"{keep_recent} recent (total {len(messages)} <= {MAX_RECENT_MESSAGES})")
        
        # T1.6 Fix: Hard guard — if after all splitting logic old_messages is
        # still empty, abort. Creating a checkpoint with 0 archived messages
        # produces an empty manifest that wipes context without summarizing.
        if not old_messages:
            print(f"⚠️ [Checkpoint] Aborted: 0 messages to summarize after split "
                  f"({len(messages)} total, {len(recent_messages)} recent). "
                  f"This prevents empty manifests that lose context.")
            return {
                "checkpoint_number": self.state["current_checkpoint"],
                "manifest": self.state.get("current_manifest"),
                "condensed_messages": all_messages,
                "tokens_saved": 0,
                "breadcrumb": None
            }
        
        # Backup raw messages before summarization (for undo capability)
        self._backup_raw_messages(old_messages)
        
        # Apply Ghost Logic filter
        old_filtered = apply_ghost_logic(old_messages)
        
        # Extract facts (anchor points that MUST be preserved)
        facts = extract_facts(old_messages)
        
        # Increment checkpoint number
        self.state["current_checkpoint"] += 1
        checkpoint_num = self.state["current_checkpoint"]
        
        # Calculate tokens before
        old_tokens = estimate_tokens(json.dumps(old_messages))
        
        # Generate or update manifest using SRE Agent
        # CW-2: llm_callback propagated so active model can be used for summarization.
        # CW-3: generate_manifest raises on failure — exception propagates to orchestrator
        #        which returns CompactionResult(compacted=False) preserving full history.
        manifest = await self.sre_agent.generate_manifest(
            old_messages=old_filtered,
            previous_manifest=self.state["current_manifest"],
            goal=goal,
            extracted_facts=facts,
            checkpoint_number=checkpoint_num,
            active_model_name=self.model,
            llm_callback=llm_callback,
        )
        
        # Update state
        self.state["current_manifest"] = manifest
        self.state["last_checkpoint_message_count"] = prior_summarized + len(old_messages)
        
        # Save checkpoint to disk (for read_checkpoint tool)
        self._save_checkpoint(
            checkpoint_num=checkpoint_num,
            manifest=manifest,
            raw_messages=old_messages,
            facts=facts,
            cumulative_summarized=prior_summarized + len(old_messages),
        )
        
        # Save state
        self._save_state()
        
        # Calculate tokens saved
        new_tokens = estimate_tokens(manifest)
        tokens_saved = old_tokens - new_tokens
        
        # Create breadcrumb for context
        breadcrumb = (
            f"{{{{ CHECKPOINT {checkpoint_num}: "
            f"Use 'read_checkpoint' for details from turns 1-{prior_summarized + len(old_messages)} }}}}"
        )
        
        print(f"🏛️ [Checkpoint {checkpoint_num}] "
              f"Saved {tokens_saved:,} tokens "
              f"({len(old_messages)} messages → manifest)")
        print(f"   Anchor points preserved: {len(facts)}")
        
        return {
            "checkpoint_number": checkpoint_num,
            "manifest": manifest,
            "condensed_messages": recent_messages,
            "tokens_saved": tokens_saved,
            "breadcrumb": breadcrumb
        }
    
    def _save_checkpoint(
        self,
        checkpoint_num: int,
        manifest: str,
        raw_messages: List[Dict],
        facts: List[str],
        cumulative_summarized: Optional[int] = None,
    ) -> None:
        """
        Save checkpoint to disk for later retrieval.
        
        Enables the read_checkpoint tool to access archived data.
        
        Args:
            cumulative_summarized: Total messages summarized across ALL
                checkpoints up to and including this one.  Used by the
                rollback logic to restore last_checkpoint_message_count
                accurately when delta-only raw_messages are stored.
        """
        checkpoint_path = self.checkpoints_dir / f"checkpoint_{checkpoint_num}.json"
        
        checkpoint_data = {
            "checkpoint_number": checkpoint_num,
            "timestamp": datetime.now().isoformat(),
            "manifest": manifest,
            "raw_messages": raw_messages,
            "facts": facts,
            "message_count": len(raw_messages),
            "cumulative_summarized": cumulative_summarized if cumulative_summarized is not None else len(raw_messages),
            "goal": self.state.get("goal", ""),
            "source_chat": self.chat_file  # For filtering by chat
        }
        
        checkpoint_path.write_text(json.dumps(checkpoint_data, indent=2))
        print(f"   📁 Saved to {checkpoint_path}")
    
    def _backup_raw_messages(self, messages: List[Dict]) -> str:
        """
        Backup raw messages before summarization.
        
        Allows restore if user regrets summarizing.
        
        Returns:
            Path to backup file
        """
        backup_num = self.state.get("current_checkpoint", 0)
        backup_path = self.checkpoints_dir / f"raw_backup_{backup_num}.json"
        
        backup_data = {
            "backup_number": backup_num,
            "timestamp": datetime.now().isoformat(),
            "message_count": len(messages),
            "source_chat": self.chat_file,
            "messages": messages
        }
        
        backup_path.write_text(json.dumps(backup_data, indent=2, default=str))
        print(f"   📦 Raw backup saved: {backup_path.name}")
        return str(backup_path)
    
    def restore_from_backup(self, backup_num: int) -> Optional[List[Dict]]:
        """
        Restore raw messages from backup.
        
        Use this to undo a summarization operation.
        
        Args:
            backup_num: Backup number to restore from
            
        Returns:
            List of messages if backup exists, None otherwise
        """
        backup_path = self.checkpoints_dir / f"raw_backup_{backup_num}.json"
        if backup_path.exists():
            try:
                data = json.loads(backup_path.read_text())
                print(f"   ♻️ Restored {len(data.get('messages', []))} messages from backup {backup_num}")
                return data.get("messages", [])
            except Exception as e:
                print(f"   ❌ Failed to restore backup: {e}")
        return None
    
    def list_checkpoints(self) -> List[Dict]:
        """
        List all checkpoints for the current chat.
        
        Returns:
            List of checkpoint metadata (without raw_messages for efficiency)
        """
        checkpoints = []
        
        def _checkpoint_sort_key(path: Path) -> int:
            stem = path.stem
            suffix = stem.replace("checkpoint_", "", 1)
            try:
                return int(suffix)
            except Exception:
                return -1

        for cp_file in sorted(self.checkpoints_dir.glob("checkpoint_*.json"), key=_checkpoint_sort_key):
            try:
                data = json.loads(cp_file.read_text())
                # Return metadata only (exclude raw_messages for performance)
                checkpoints.append({
                    "checkpoint_number": data.get("checkpoint_number"),
                    "timestamp": data.get("timestamp"),
                    "message_count": data.get("message_count"),
                    "goal": data.get("goal", "")[:100],  # Truncate goal
                    "source_chat": data.get("source_chat", self.chat_file)
                })
            except Exception as e:
                print(f"   ⚠️ Failed to read checkpoint {cp_file.name}: {e}")
        
        return checkpoints
    
    def get_stats(self) -> Dict:
        """
        Get current checkpoint statistics for this chat.
        
        Returns:
            Dict with checkpoint count, current state, and chat info
        """
        checkpoints = self.list_checkpoints()
        return {
            "chat_id": self.chat_id,
            "chat_file": self.chat_file,
            "checkpoint_count": len(checkpoints),
            "current_checkpoint": self.state.get("current_checkpoint", 0),
            "has_manifest": self.state.get("current_manifest") is not None,
            "goal": self.state.get("goal", ""),
            "last_updated": self.state.get("last_updated"),
            "last_checkpoint_message_count": self.state.get("last_checkpoint_message_count"),
        }
    
    def read_checkpoint(self, checkpoint_num: int) -> Optional[Dict]:
        """
        Read a specific checkpoint by number.
        
        Args:
            checkpoint_num: Checkpoint number to read
            
        Returns:
            Full checkpoint data or None if not found
        """
        for checkpoint_path in self._checkpoint_file_candidates(checkpoint_num):
            if checkpoint_path.exists():
                try:
                    return json.loads(checkpoint_path.read_text())
                except Exception as e:
                    print(f"   ❌ Failed to read checkpoint {checkpoint_num}: {e}")
        return None
    
    def _extract_goal(self, messages: List[Dict]) -> str:
        """Extract the user's goal from the first few messages."""
        for msg in messages[:5]:
            if msg.get("role") == "user":
                content = str(msg.get("content", ""))
                # Truncate if too long
                if len(content) > 500:
                    content = content[:500] + "..."
                return content
        return "User objective not found"
    
    def build_condensed_context(
        self,
        manifest: str,
        recent_messages: List[Dict],
        breadcrumb: str
    ) -> List[Dict]:
        """
        Build the condensed context for API calls.
        
        Structure:
        1. Manifest (system message)
        2. Breadcrumb (tells AI about archived data)
        3. Recent messages (verbatim)
        """
        context = []
        
        # 1. Manifest as system message
        if manifest:
            context.append({
                "role": "system",
                "content": manifest
            })
        
        # 2. Breadcrumb
        if breadcrumb:
            context.append({
                "role": "system",
                "content": f"""
<EPHEMERAL_MESSAGE>
{breadcrumb}

If you need details from earlier turns, use the read_checkpoint tool.
</EPHEMERAL_MESSAGE>
"""
            })
        
        # 3. Recent messages (verbatim Tier 1)
        context.extend(recent_messages)
        
        return context
    
    # ════════════════════════════════════════════════════════════════
    # PROMPT 4E: REVERT CLEANUP METHODS
    # ════════════════════════════════════════════════════════════════
    
    def _message_matches_revert_set(
        self,
        msg: Dict,
        dead_ids: set,
        dead_timestamps: Optional[set] = None,
    ) -> bool:
        """Return True when a checkpoint raw message belongs to the reverted window."""
        if not isinstance(msg, dict):
            return False

        # 1) Direct message IDs (msg_*)
        msg_id = msg.get("id")
        if isinstance(msg_id, str) and msg_id in dead_ids:
            return True

        # 2) Direct tool_result carrier
        tool_use_id = msg.get("tool_use_id")
        if isinstance(tool_use_id, str) and tool_use_id in dead_ids:
            return True

        # 3) Embedded content parts (tool_use / tool_result)
        content = msg.get("content")
        if isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "tool_use":
                    call_id = part.get("id")
                    if isinstance(call_id, str) and call_id in dead_ids:
                        return True
                elif part.get("type") == "tool_result":
                    call_id = part.get("tool_use_id")
                    if isinstance(call_id, str) and call_id in dead_ids:
                        return True

        # 4) Legacy fallback: timestamps (older checkpoints may not carry IDs)
        if dead_timestamps:
            ts = msg.get("timestamp")
            if isinstance(ts, str) and ts in dead_timestamps:
                return True

        return False

    def preview_checkpoint_invalidation(
        self,
        dead_msg_ids: List[str],
        dead_messages: Optional[List[Dict]] = None,
    ) -> Dict:
        """
        Preview which checkpoints would be invalidated by reverting.
        
        A checkpoint is invalid when ANY raw message matches the reverted window:
        by direct message ID, tool call ID, or (legacy fallback) timestamp.
        
        Args:
            dead_msg_ids: List of message/tool IDs being deleted by revert
            dead_messages: Optional full message objects for timestamp fallback
            
        Returns:
            Dict with count and list of affected checkpoints
        """
        if not dead_msg_ids and not dead_messages:
            return {"count": 0, "checkpoints": []}
        
        dead_set = set(dead_msg_ids or [])
        dead_timestamps = {
            m.get("timestamp")
            for m in (dead_messages or [])
            if isinstance(m, dict) and isinstance(m.get("timestamp"), str)
        }
        earliest_dead_ts = min(dead_timestamps) if dead_timestamps else None
        affected_checkpoints = []
        
        # Check each checkpoint file
        checkpoints = self.list_checkpoints()
        for cp in checkpoints:
            cp_num = cp.get("checkpoint_number", 0)
            cp_data = self.read_checkpoint(cp_num)
            
            if cp_data:
                matched = False
                # Strategy 1 & 2: Match by ID/tool-call ID, then timestamp
                # fallback for legacy data.
                raw_messages = cp_data.get("raw_messages", [])
                for msg in raw_messages:
                    if self._message_matches_revert_set(msg, dead_set, dead_timestamps):
                        matched = True
                        break  # One match is enough to invalidate
                
                # Strategy 4: Checkpoint creation timestamp.
                # If this checkpoint was created AFTER the earliest dead
                # message, it belongs to a future state that is being
                # undone.  This catches the delta-mode gap where
                # raw_messages don't overlap with dead messages because
                # the dead messages were entirely in the recent window.
                if not matched and earliest_dead_ts:
                    cp_ts = cp_data.get("timestamp")
                    if isinstance(cp_ts, str) and cp_ts >= earliest_dead_ts:
                        matched = True
                        print(f"\U0001f50d [Preview] Checkpoint {cp_num} created at "
                              f"{cp_ts[:19]} >= earliest dead {earliest_dead_ts[:19]} "
                              "\u2192 from reverted future")

                if matched:
                    affected_checkpoints.append(f"Checkpoint {cp_num}")
        
        print(f"\U0001f50d [Checkpoint Preview] {len(affected_checkpoints)} checkpoint(s) would be invalidated")
        return {
            "count": len(affected_checkpoints),
            "checkpoints": affected_checkpoints
        }

    def clear_all_checkpoints(self, reason: str = "") -> int:
        """
        Hard-reset all context checkpoints for this chat.

        Used by time-travel revert to guarantee raw-history context semantics.
        This clears:
          - checkpoint_*.json archives
          - backup_pre_*.json files
          - raw_backup_*.json files
          - in-memory/state manifest pointers

        Args:
            reason: Optional diagnostic reason for logs.

        Returns:
            Number of checkpoint entries cleared.
        """
        checkpoints = self.list_checkpoints()
        checkpoint_numbers: List[int] = []
        for cp in checkpoints:
            cp_num = cp.get("checkpoint_number")
            if isinstance(cp_num, int) and cp_num > 0:
                checkpoint_numbers.append(cp_num)
            elif cp_num is not None:
                try:
                    cp_num_int = int(cp_num)
                    if cp_num_int > 0:
                        checkpoint_numbers.append(cp_num_int)
                except Exception:
                    pass

        unique_checkpoint_numbers = sorted(set(checkpoint_numbers))
        deleted_checkpoint_files = 0

        for pattern in ("checkpoint_*.json", "backup_pre_*.json", "raw_backup_*.json"):
            for artifact_path in list(self.checkpoints_dir.glob(pattern)):
                try:
                    artifact_path.unlink()
                    if pattern == "checkpoint_*.json":
                        deleted_checkpoint_files += 1
                    print(f"🗑️ [Revert] Deleted {artifact_path.name}")
                except Exception as e:
                    print(f"⚠️ [Revert] Failed to delete {artifact_path.name}: {e}")

        # Always clear active manifest pointers, even if no files were deleted.
        self.state["current_checkpoint"] = 0
        self.state["current_manifest"] = None
        self.state["last_checkpoint_message_count"] = None
        self._save_state()

        cleared_count = (
            len(unique_checkpoint_numbers)
            if unique_checkpoint_numbers
            else deleted_checkpoint_files
        )
        suffix = f" ({reason})" if reason else ""
        print(f"🧹 [Revert] Cleared {cleared_count} checkpoint(s) and reset manifest state{suffix}")
        return cleared_count
    
    def invalidate_checkpoints_for_messages(
        self,
        dead_msg_ids: List[str],
        dead_messages: Optional[List[Dict]] = None,
        remaining_message_count: Optional[int] = None,
    ) -> int:
        """
        Actually delete checkpoint files containing reverted messages and reset state.
        
        Called during revert to ensure AI has exact same memory as at revert point.
        
        Uses four matching strategies (in order):
          1. ID/tool-call matching via raw_messages (primary).
          2. Timestamp matching via raw_messages (legacy fallback).
          3. Message-count consistency check (catches the "recent window gap"
             where dead messages were in the checkpoint's recent window but
             NOT stored in raw_messages).
          4. Checkpoint creation timestamp — if the checkpoint was created
             AFTER the earliest dead message, it belongs to a future state
             that is being undone.
        
        Args:
            dead_msg_ids: List of message/tool IDs being deleted by revert
            dead_messages: Optional full message objects for timestamp fallback
            remaining_message_count: Optional count of messages remaining after
                revert.  Enables the message-count consistency check.
            
        Returns:
            Number of checkpoints deleted/invalidated
        """
        if not dead_msg_ids and not dead_messages:
            return 0
        
        dead_set = set(dead_msg_ids or [])
        dead_timestamps = {
            m.get("timestamp")
            for m in (dead_messages or [])
            if isinstance(m, dict) and isinstance(m.get("timestamp"), str)
        }
        # Strategy 4 prep: earliest dead message timestamp
        earliest_dead_ts = min(dead_timestamps) if dead_timestamps else None

        deleted_count = 0
        highest_valid_checkpoint = 0
        
        # Check each checkpoint and determine which to delete
        checkpoints = self.list_checkpoints()
        checkpoints_to_delete = []
        
        for cp in checkpoints:
            cp_num = cp.get("checkpoint_number", 0)
            cp_data = self.read_checkpoint(cp_num)
            
            if cp_data:
                raw_messages = cp_data.get("raw_messages", [])
                should_delete = False
                
                # Strategy 1 & 2: ID/timestamp matching against raw_messages
                for msg in raw_messages:
                    if self._message_matches_revert_set(msg, dead_set, dead_timestamps):
                        should_delete = True
                        break
                
                # Strategy 4: Checkpoint creation timestamp.
                # If this checkpoint was created AFTER the earliest dead
                # message, it belongs to a future state being undone.
                if not should_delete and earliest_dead_ts:
                    cp_ts = cp_data.get("timestamp")
                    if isinstance(cp_ts, str) and cp_ts >= earliest_dead_ts:
                        should_delete = True
                        print(f"🕐 [Revert] Checkpoint {cp_num} created at "
                              f"{cp_ts[:19]} >= earliest dead {earliest_dead_ts[:19]} "
                              f"→ from reverted future")
                
                if should_delete:
                    checkpoints_to_delete.append(cp_num)
                else:
                    # Track highest valid checkpoint for state rollback
                    if cp_num > highest_valid_checkpoint:
                        highest_valid_checkpoint = cp_num
        
        # Delete the affected checkpoint files
        for cp_num in checkpoints_to_delete:
            checkpoint_paths = self._checkpoint_file_candidates(cp_num)
            backup_path = self.checkpoints_dir / f"backup_pre_{cp_num}.json"
            raw_backup_candidates = [
                self.checkpoints_dir / f"raw_backup_{max(cp_num - 1, 0)}.json",
                self.checkpoints_dir / f"raw_backup_{cp_num}.json",
            ]
            
            try:
                checkpoint_deleted = False
                for checkpoint_path in checkpoint_paths:
                    if checkpoint_path.exists():
                        checkpoint_path.unlink()
                        checkpoint_deleted = True
                        print(f"🗑️ [Revert] Deleted {checkpoint_path.name}")
                if checkpoint_deleted:
                    deleted_count += 1
                
                # Also delete associated backup
                if backup_path.exists():
                    backup_path.unlink()
                    print(f"🗑️ [Revert] Deleted backup_pre_{cp_num}.json")

                for raw_backup_path in raw_backup_candidates:
                    if raw_backup_path.exists():
                        raw_backup_path.unlink()
                        print(f"🗑️ [Revert] Deleted {raw_backup_path.name}")
            except Exception as e:
                print(f"⚠️ [Revert] Failed to delete checkpoint {cp_num}: {e}")
        
        # Reset state to last valid checkpoint
        if deleted_count > 0:
            if highest_valid_checkpoint > 0:
                # Roll back to last valid checkpoint's manifest
                valid_cp = self.read_checkpoint(highest_valid_checkpoint)
                if valid_cp:
                    self.state["current_checkpoint"] = highest_valid_checkpoint
                    self.state["current_manifest"] = valid_cp.get("manifest")
                    # Prefer cumulative_summarized (delta-mode checkpoints store
                    # only new messages in raw_messages, so len(raw_messages)
                    # would under-count).  Fall back to len(raw_messages) for
                    # pre-delta checkpoint files where raw_messages IS the full set.
                    _cumulative = valid_cp.get("cumulative_summarized")
                    if isinstance(_cumulative, int) and _cumulative > 0:
                        self.state["last_checkpoint_message_count"] = _cumulative
                    else:
                        _raw = valid_cp.get("raw_messages")
                        if isinstance(_raw, list):
                            self.state["last_checkpoint_message_count"] = len(_raw)
                        else:
                            _msg_count = valid_cp.get("message_count")
                            self.state["last_checkpoint_message_count"] = (
                                _msg_count if isinstance(_msg_count, int) and _msg_count >= 0 else None
                            )
                    print(f"⏪ [Revert] State rolled back to checkpoint {highest_valid_checkpoint}")
                else:
                    # Surviving checkpoint could not be read (corrupt/unavailable).
                    # Fail safe: clear state to prevent stale manifest/count usage.
                    self.state["current_checkpoint"] = 0
                    self.state["current_manifest"] = None
                    self.state["last_checkpoint_message_count"] = None
                    print(f"⚠️ [Revert] Could not read checkpoint {highest_valid_checkpoint}; state reset to initial")
            else:
                # No valid checkpoints remain - reset to initial state
                self.state["current_checkpoint"] = 0
                self.state["current_manifest"] = None
                self.state["last_checkpoint_message_count"] = None
                print(f"⏪ [Revert] State reset to initial (no checkpoints)")
            
            self._save_state()
        
        # ════════════════════════════════════════════════════════════════
        # Strategy 3: MESSAGE-COUNT CONSISTENCY CHECK
        # ════════════════════════════════════════════════════════════════
        # Catches the "recent window gap": a checkpoint summarized N old
        # messages and kept R recent messages.  If the user reverts only
        # from within R, none of the dead messages appear in raw_messages
        # (which stores only the N old ones), so Strategies 1 & 2 miss it.
        #
        # Invariant: after revert the chat has `remaining_message_count`
        # messages.  The checkpoint was created when the chat had at least
        # `last_checkpoint_message_count` + 2 (minimum recent) messages.
        # If remaining < that sum, the checkpoint was born in a future
        # that no longer exists and its manifest is stale.
        # ════════════════════════════════════════════════════════════════
        if (
            remaining_message_count is not None
            and self.state.get("current_manifest")
        ):
            last_cp_msg_count = self.state.get("last_checkpoint_message_count")
            if isinstance(last_cp_msg_count, int) and last_cp_msg_count > 0:
                # The checkpoint was created when chat had ≥ summarized + 2 recent.
                min_total_at_creation = last_cp_msg_count + 2
                if remaining_message_count < min_total_at_creation:
                    print(
                        f"🛑 [Revert] Message-count consistency check failed: "
                        f"remaining={remaining_message_count} < "
                        f"checkpoint_basis={min_total_at_creation} "
                        f"(summarized={last_cp_msg_count} + 2 recent minimum). "
                        f"Force-resetting stale manifest."
                    )
                    # Delete ALL checkpoint files — the state is entirely stale
                    for cp in checkpoints:
                        cp_num = cp.get("checkpoint_number", 0)
                        if cp_num not in checkpoints_to_delete:
                            for p in self._checkpoint_file_candidates(cp_num):
                                try:
                                    if p.exists():
                                        p.unlink()
                                        print(f"🗑️ [Revert] Deleted stale {p.name}")
                                except Exception:
                                    pass
                            deleted_count += 1
                    
                    self.state["current_checkpoint"] = 0
                    self.state["current_manifest"] = None
                    self.state["last_checkpoint_message_count"] = None
                    self._save_state()
        
        print(f"✅ [Revert] Invalidated {deleted_count} context checkpoint(s)")
        return deleted_count


# ════════════════════════════════════════════════════════════════
# READ_CHECKPOINT TOOL
# ════════════════════════════════════════════════════════════════

def read_checkpoint(workspace_path: str, checkpoint_id: str) -> Dict:
    """
    The 'Baton' Retrieval Tool.
    
    Reads a checkpoint from .pinpals/checkpoints/ and returns
    the full, uncompressed content to the AI's current context.
    
    This allows an agent to "mental travel" back to earlier turns
    if it needs technical details that were pruned.
    
    Args:
        workspace_path: Path to workspace root
        checkpoint_id: Checkpoint identifier (e.g., "1" or "checkpoint_1")
        
    Returns:
        {
            "success": bool,
            "checkpoint": {...} or None,
            "error": str or None
        }
    """
    normalized_id = str(checkpoint_id).replace('\\', '/').strip()
    if '/' in normalized_id:
        parts = [p for p in normalized_id.split('/') if p]
        if len(parts) >= 2:
            normalized_id = '/'.join(parts[-2:])

    leaf = normalized_id.split('/')[-1]
    if not leaf.startswith("checkpoint_"):
        leaf = f"checkpoint_{leaf}"

    checkpoints_dir = Path(workspace_path) / ".pinpals" / "checkpoints"
    candidates = []

    legacy_path = checkpoints_dir / f"{leaf}.json"
    candidates.append(legacy_path)

    if '/' in normalized_id:
        chat_part = normalized_id.split('/')[0]
        candidates.append(checkpoints_dir / chat_part / f"{leaf}.json")

    for chat_dir in checkpoints_dir.glob('*'):
        if chat_dir.is_dir():
            candidates.append(chat_dir / f"{leaf}.json")

    checkpoint_path = next((p for p in candidates if p.exists()), None)

    if checkpoint_path is None:
        available = []
        if checkpoints_dir.exists():
            available.extend([f.stem for f in checkpoints_dir.glob("checkpoint_*.json")])
            for chat_dir in checkpoints_dir.glob('*'):
                if chat_dir.is_dir():
                    for f in chat_dir.glob("checkpoint_*.json"):
                        available.append(f"{chat_dir.name}/{f.stem}")

        return {
            "success": False,
            "checkpoint": None,
            "error": f"Checkpoint '{checkpoint_id}' not found. Available: {available}"
        }
    
    try:
        checkpoint_data = json.loads(checkpoint_path.read_text())
        
        print(f"📂 [read_checkpoint] Retrieved checkpoint {checkpoint_id}")
        print(f"   Messages: {checkpoint_data.get('message_count', '?')}")
        print(f"   Facts: {len(checkpoint_data.get('facts', []))}")
        
        return {
            "success": True,
            "checkpoint": checkpoint_data,
            "error": None
        }
        
    except Exception as e:
        return {
            "success": False,
            "checkpoint": None,
            "error": f"Error reading checkpoint: {str(e)}"
        }


def list_checkpoints(workspace_path: str) -> List[Dict]:
    """
    List all available checkpoints for a workspace.
    
    Returns summary info without full content.
    """
    checkpoints_dir = Path(workspace_path) / ".pinpals" / "checkpoints"

    if not checkpoints_dir.exists():
        return []

    checkpoints = []

    def _checkpoint_sort_key(path: Path) -> int:
        stem = path.stem
        suffix = stem.replace("checkpoint_", "", 1)
        try:
            return int(suffix)
        except Exception:
            return -1

    for checkpoint_file in sorted(checkpoints_dir.glob("checkpoint_*.json"), key=_checkpoint_sort_key):
        try:
            data = json.loads(checkpoint_file.read_text())
            goal = data.get("goal", "")
            checkpoints.append({
                "id": checkpoint_file.stem,
                "number": data.get("checkpoint_number"),
                "timestamp": data.get("timestamp"),
                "message_count": data.get("message_count"),
                "goal": goal[:100] + "..." if len(goal) > 100 else goal
            })
        except:
            pass

    for chat_dir in sorted([d for d in checkpoints_dir.glob('*') if d.is_dir()]):
        for checkpoint_file in sorted(chat_dir.glob("checkpoint_*.json"), key=_checkpoint_sort_key):
            try:
                data = json.loads(checkpoint_file.read_text())
                goal = data.get("goal", "")
                checkpoints.append({
                    "id": f"{chat_dir.name}/{checkpoint_file.stem}",
                    "number": data.get("checkpoint_number"),
                    "timestamp": data.get("timestamp"),
                    "message_count": data.get("message_count"),
                    "goal": goal[:100] + "..." if len(goal) > 100 else goal
                })
            except:
                pass

    return checkpoints
