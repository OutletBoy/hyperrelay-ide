"""
Overtime V2 Runtime
====================
Thin coordination layer that wires the existing Handoff + Return-to-Sender
mechanism into a supervised job loop. No daemon threads. No custom SSE.
All agent execution runs through the standard loop.py -> routes.py pipeline.

Public API:
    OvertimeRuntime.start_job(...)            -- create session, provision Lead, return session
    OvertimeRuntime.on_agent_complete(...)    -- called by routes.py when a Special Agent's turn ends
    OvertimeRuntime.on_lead_dispatch(...)     -- called by routes.py on [!slug] detection
    OvertimeRuntime.get_active_session(...)   -- returns session for a chat_file or None
    OvertimeRuntime.queue_user_message(...)   -- queue a user message for Lead's next cycle
    OvertimeRuntime.record_lead_update(...)   -- persist a proactive Lead -> User update
    OvertimeRuntime.revert_last_agent(...)    -- revert files to pre-dispatch checkpoint
    OvertimeRuntime.stop_job(...)             -- mark session stopped

Phase A: Skeleton only.
  - Verification (Phase B) is a stub.
  - Pre-flight analysis (Phase E) is a stub.
  - Lead channel UI (Phase G) is a stub.
  - Telegram events (Phase H) are stubs.

Created: Phase A -- 2026-03-28
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

from server.engine.overtime.contracts import (
    Assignment,
    AssignmentStatus,
    OvertimeSession,
    OvertimeStatus,
)
from server.engine.overtime.provisioning import get_or_provision_lead
from server.engine.overtime.session import (
    create_session,
    find_session_by_chat,
    save_session,
)

logger = logging.getLogger(__name__)


class OvertimeRuntime:
    """
    Coordinates the V2 Overtime job lifecycle.

    One instance per server process (registered in server/routes/__init__.py).
    Thread-safe: all mutations go through session file locking in session.py.
    """

    def __init__(self, relay_dir: str) -> None:
        self._relay_dir = relay_dir

    # ─────────────────────────────────────────────────────────────────────────
    # Job lifecycle
    # ─────────────────────────────────────────────────────────────────────────

    async def start_job(
        self,
        chat_file: str,
        goal: str,
        agent_team: List[str],
        auto_approve_level: str = "semi_auto",
        lead_model: Optional[str] = None,
        verification_mode: str = "auto",
        source_file: Optional[str] = None,
    ) -> OvertimeSession:
        """
        Create a new job session and provision the Lead agent.

        The Lead's first turn (pre-flight analysis) is triggered by the
        caller routing a chat message to the Lead agent -- this method
        does NOT fire any LLM call directly.
        """
        lead = get_or_provision_lead(
            self._relay_dir,
            override_model=lead_model,
        )

        session = OvertimeSession(
            chat_file=chat_file,
            status=OvertimeStatus.RUNNING,
            lead_agent_id=lead["id"],
            lead_agent_name=lead.get("name", "Lead"),
            job_goal=goal,
            job_source_file=source_file or "",
            agent_team=agent_team,
            auto_approve_level=auto_approve_level,
            verification_mode=verification_mode,
            started_at=time.time(),
            v2_enabled=True,
        )

        create_session(self._relay_dir, session)
        logger.info(
            "[OvertimeRuntime] Job started: %s | goal=%s | team=%s | auto_approve=%s",
            session.id, goal[:60], agent_team, auto_approve_level,
        )
        return session

    def get_active_session(self, chat_file: str) -> Optional[OvertimeSession]:
        """Return the active V2 session for a chat_file, or None."""
        session = find_session_by_chat(self._relay_dir, chat_file)
        if session and session.v2_enabled and session.status == OvertimeStatus.RUNNING:
            return session
        return None

    async def stop_job(self, chat_file: str) -> None:
        """Mark the job stopped. Does not cancel an in-flight agent turn."""
        session = find_session_by_chat(self._relay_dir, chat_file)
        if session and session.v2_enabled:
            session.status = OvertimeStatus.STOPPED
            session.completed_at = time.time()
            save_session(self._relay_dir, session)
            logger.info("[OvertimeRuntime] Job stopped: %s", session.id)

    # ─────────────────────────────────────────────────────────────────────────
    # routes.py hook points
    # ─────────────────────────────────────────────────────────────────────────

    async def on_lead_dispatch(
        self,
        chat_file: str,
        target_slug: str,
        task_description: str,
    ) -> None:
        """
        Called by routes.py when the Lead emits a [!slug] handoff.

        Records the assignment, saves a revertability checkpoint,
        and marks the assignment ACTIVE.
        Phase B adds: verification gate enforcement, safety gate checks.
        """
        session = find_session_by_chat(self._relay_dir, chat_file)
        if not session or not session.v2_enabled:
            return

        # Save pre-dispatch checkpoint BEFORE the Special Agent touches anything.
        checkpoint_id = self._save_checkpoint(session, f"pre_dispatch_{target_slug}")

        assignment = Assignment(
            assigned_agent_slug=target_slug,
            description=task_description,
            status=AssignmentStatus.ACTIVE,
            pre_dispatch_checkpoint_id=checkpoint_id,
        )
        session.assignments.append(assignment)
        session.current_assignee = target_slug
        save_session(self._relay_dir, session)

        logger.info(
            "[OvertimeRuntime] Dispatched [%s]: %s | checkpoint=%s",
            target_slug, task_description[:60], checkpoint_id,
        )

    async def on_agent_complete(
        self,
        chat_file: str,
        agent_slug: str,
        artifacts: Optional[List[str]] = None,
        result_block: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Called by routes.py when a Special Agent's turn ends (return-to-sender fires).

        Phase A: marks the assignment DONE and clears current_assignee.
        Phase B adds: verification run, confidence scoring, re-dispatch on failure,
                      auto-revert on max retries.
        """
        session = find_session_by_chat(self._relay_dir, chat_file)
        if not session or not session.v2_enabled:
            return

        # Find the most recent ACTIVE assignment for this agent
        active = next(
            (a for a in reversed(session.assignments)
             if a.assigned_agent_slug == agent_slug
             and a.status == AssignmentStatus.ACTIVE),
            None,
        )
        if active:
            active.status = AssignmentStatus.DONE
            active.artifacts = artifacts or []
            active.completed_at = time.time()
            if result_block:
                active.confidence = result_block.get("confidence")

        session.current_assignee = ""
        session.agent_dispatch_count += 1
        save_session(self._relay_dir, session)

        logger.info(
            "[OvertimeRuntime] Agent complete: [%s] | artifacts=%d | assignment=%s",
            agent_slug, len(artifacts or []), active.id if active else "unknown",
        )

    # ─────────────────────────────────────────────────────────────────────────
    # Lead <-> User channel
    # ─────────────────────────────────────────────────────────────────────────

    def queue_user_message(self, chat_file: str, message: str) -> bool:
        """
        Queue a user message for delivery to the Lead on its next review cycle.

        Non-blocking -- does NOT interrupt an active Special Agent.
        Returns True if queued successfully, False if no active session.
        Phase G wires this into the HQ panel chat input and Telegram reply handler.
        """
        session = find_session_by_chat(self._relay_dir, chat_file)
        if not session or not session.v2_enabled:
            return False

        session.lead_message_queue.append({
            "role": "user",
            "message": message,
            "timestamp": time.time(),
            "delivered": False,
        })
        save_session(self._relay_dir, session)
        logger.info("[OvertimeRuntime] User message queued for Lead: %s", message[:60])
        return True

    def record_lead_update(self, chat_file: str, message: str) -> None:
        """
        Record a proactive [UPDATE_USER] or [ASK_USER] message from the Lead.

        Persisted to session; Phase G renders it in the HQ Lead Chat zone;
        Phase H mirrors it to Telegram.
        """
        session = find_session_by_chat(self._relay_dir, chat_file)
        if not session or not session.v2_enabled:
            return

        session.lead_channel_history.append({
            "role": "lead",
            "message": message,
            "timestamp": time.time(),
            "type": "update",
        })
        save_session(self._relay_dir, session)

    # ─────────────────────────────────────────────────────────────────────────
    # Revertability
    # ─────────────────────────────────────────────────────────────────────────

    def _save_checkpoint(self, session: OvertimeSession, label: str) -> str:
        """
        Save a workspace checkpoint before a Special Agent dispatch.

        Phase A: records a timestamped placeholder in session.checkpoint_log.
        Phase A wiring: calls CheckpointOrchestrator.snapshot(label) to snapshot
                        actual file state.
        Returns checkpoint_id string.
        """
        # TODO(Phase A wiring): call CheckpointOrchestrator.snapshot(label)
        checkpoint_id = f"ckpt_{label}_{int(time.time())}"
        session.checkpoint_log.append({
            "id": checkpoint_id,
            "label": label,
            "timestamp": time.time(),
            "agent_slug": session.current_assignee or "",
        })
        return checkpoint_id

    async def revert_last_agent(self, chat_file: str) -> Dict[str, Any]:
        """
        Revert all file changes made by the most recent Special Agent
        by restoring the pre-dispatch checkpoint.

        Phase A: marks assignment REVERTED, returns stub response.
        Phase A wiring: calls CheckpointOrchestrator.restore(checkpoint_id).

        Returns: {"reverted": bool, "checkpoint_id": str, "agent": str}
        """
        session = find_session_by_chat(self._relay_dir, chat_file)
        if not session or not session.v2_enabled:
            return {"reverted": False, "error": "no active session"}

        # Find last assignment that has a checkpoint (search newest-first)
        last = next(
            (a for a in reversed(session.assignments)
             if a.pre_dispatch_checkpoint_id),
            None,
        )
        if not last:
            return {"reverted": False, "error": "no checkpoint available"}

        # TODO(Phase A wiring): CheckpointOrchestrator.restore(last.pre_dispatch_checkpoint_id)
        last.status = AssignmentStatus.REVERTED
        save_session(self._relay_dir, session)

        logger.info(
            "[OvertimeRuntime] Reverted [%s] to checkpoint %s",
            last.assigned_agent_slug, last.pre_dispatch_checkpoint_id,
        )
        return {
            "reverted": True,
            "checkpoint_id": last.pre_dispatch_checkpoint_id,
            "agent": last.assigned_agent_slug,
        }
