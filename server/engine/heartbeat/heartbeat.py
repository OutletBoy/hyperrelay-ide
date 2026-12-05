"""
Heartbeat V2 — A heartbeat is a chat turn on a timer that reads HEARTBEAT.md.

Replaces the legacy HeartbeatRuntime (runtime.py) with a single-purpose timer
that dispatches through the existing handle_chat() pipeline. The LLM sees the
same tools, staging, streaming, and auto-accept as any Auto-mode chat turn.

See: docs/implementation-plans/T3-core-features/3-3-3/heartbeat-phase1-core-loop.md
"""
from __future__ import annotations

import enum
import json
import logging
import re
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from uuid import uuid4

from .config import DEFAULT_HEARTBEAT_PROMPT, HeartbeatV2Config
from .paths import resolve_workspace_heartbeat_md_path

logger = logging.getLogger(__name__)

_PAUSE_POLL_SECONDS = 5  # How often to re-check pause state while paused

_BEAT_HEALTH_WINDOW = 5  # Rolling window size for beat health tracking

# Relay tag pattern — matches [!slug] handoff directives in model text
_RELAY_TAG_RE = re.compile(r'\[![\w-]+\]')


class BeatHealth(enum.Enum):
    """Health classification for a single heartbeat beat."""
    HEALTHY = "healthy"        # Beat completed with ≥1 successful tool execution
    DEGENERATE = "degenerate"  # Beat completed but had text-as-tool or zero tool executions
    ERROR = "error"            # Beat crashed or timed out


class HeartbeatTimerState(str, enum.Enum):
    """Explicit timer states for the heartbeat state machine."""
    TICKING = "ticking"                        # Counting down to next beat
    BEAT_IN_PROGRESS = "beat_in_progress"      # Executing a beat
    HANDOFF_IN_PROGRESS = "handoff_in_progress"  # Waiting for handoff target
    USER_ACTIVE = "user_active"                # User sent a message, agent responding


# ── Active Chat Registry ─────────────────────────────────────────────────────
# Thread-safe set of chat file names that currently have a non-heartbeat
# handle_chat() in progress.  Routes.py adds/removes entries; heartbeat.py
# reads via _is_chat_file_active() to skip beats during user turns.
_ACTIVE_CHATS_LOCK = threading.Lock()
_ACTIVE_CHATS: set = set()


def mark_chat_active(chat_file: str) -> None:
    """Called by routes.py when a non-heartbeat handle_chat() starts."""
    with _ACTIVE_CHATS_LOCK:
        _ACTIVE_CHATS.add(chat_file)


def mark_chat_inactive(chat_file: str) -> None:
    """Called by routes.py when a non-heartbeat handle_chat() finishes."""
    with _ACTIVE_CHATS_LOCK:
        _ACTIVE_CHATS.discard(chat_file)


def _is_chat_file_active(chat_file: str) -> bool:
    """Check if a chat file has a non-heartbeat session in progress."""
    with _ACTIVE_CHATS_LOCK:
        return chat_file in _ACTIVE_CHATS


# ── Heartbeat Class ──────────────────────────────────────────────────────────

class Heartbeat:
    """
    A heartbeat is a chat turn on a timer that reads HEARTBEAT.md.

    It dispatches through the existing AgentRouteHandler.handle_chat() pipeline,
    reusing the full agentic stack: tools, staging, auto-accept, streaming, and
    broker event broadcast. Zero custom infrastructure.
    """

    def __init__(
        self,
        *,
        config: HeartbeatV2Config,
        project_root: str,
        relay_dir: str,
        chats_dir: str,
        route_handler_factory: Callable,
        event_callback: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    ):
        # Store the frozen config object
        self._config = config

        # Unpack config into internal attributes (preserves all existing access patterns)
        self._agent_id = config.agent_id
        self._chat_file = config.chat_file
        self._interval_seconds = config.interval_seconds
        self._prompt = config.prompt
        self._active_hours = config.active_hours

        # Infrastructure (not part of config — varies per deployment)
        self._project_root = str(Path(project_root).resolve())
        self._relay_dir = str(Path(relay_dir).resolve())
        self._chats_dir = str(Path(chats_dir).resolve())
        self._route_handler_factory = route_handler_factory
        self._event_callback = event_callback

        # Session identity
        self._session_id = f"hb_v2_{uuid4().hex[:12]}"

        # State
        self._running = False
        self._paused = False
        self._pause_depth = 0                  # Reference counter for nested pause/resume
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()  # Set = paused
        self._beat_idle = threading.Event()    # Set = no beat in flight
        self._beat_idle.set()                  # Initially idle
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._timer_state = HeartbeatTimerState.TICKING
        self._last_beat_message_id: Optional[str] = None  # For handoff detection

        # Metrics
        self._beat_count = 0
        self._last_beat_at: Optional[str] = None
        self._last_error: Optional[str] = None
        self._started_at: Optional[str] = None

        # Phase 5 Circuit Breaker: Beat Health Tracking
        self._beat_health_window: deque = deque(maxlen=_BEAT_HEALTH_WINDOW)
        self._circuit_breaker_paused = False

    # ── Public API ───────────────────────────────────────────────────────

    def start(self) -> Dict[str, Any]:
        """Start the heartbeat timer. Returns status dict."""
        with self._lock:
            if self._running:
                return self.get_status()

            # BUG-2 FIX: If old thread is still alive (join timed out), refuse
            if self._thread is not None and self._thread.is_alive():
                logger.warning(
                    "[Heartbeat V2] Cannot start: previous thread still alive: agent=%s",
                    self._agent_id,
                )
                return self.get_status()

            self._running = True
            self._paused = False
            self._pause_depth = 0
            # BUG-2 FIX: Fresh stop event so old (dead) threads can't be resurrected
            self._stop_event = threading.Event()
            self._pause_event = threading.Event()
            # BUG-6 FIX: Regenerate session_id on each start
            self._session_id = f"hb_v2_{uuid4().hex[:12]}"
            self._started_at = datetime.now(timezone.utc).isoformat()

            self._thread = threading.Thread(
                target=self._beat_loop,
                name=f"heartbeat-v2-{self._agent_id}-{self._chat_file}",
                daemon=True,
            )
            self._thread.start()
            logger.info(
                "[Heartbeat V2] Started: agent=%s chat=%s interval=%ds",
                self._agent_id, self._chat_file, self._interval_seconds,
            )
            self._emit("heartbeat_v2_started", {
                "agent_id": self._agent_id,
                "chat_file": self._chat_file,
                "interval_seconds": self._interval_seconds,
                "session_id": self._session_id,
            })
            return self.get_status()

    def stop(self) -> Dict[str, Any]:
        """Stop the heartbeat timer. Returns status dict."""
        with self._lock:
            if not self._running:
                return self.get_status()

            self._running = False
            self._stop_event.set()

        # Wait for any in-flight beat to complete before joining thread
        if not self._beat_idle.wait(timeout=60):
            logger.warning(
                "[Heartbeat V2] Stop timed out waiting for in-flight beat: agent=%s",
                self._agent_id,
            )
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None

        logger.info(
            "[Heartbeat V2] Stopped: agent=%s chat=%s beats=%d",
            self._agent_id, self._chat_file, self._beat_count,
        )
        self._emit("heartbeat_v2_stopped", {
            "agent_id": self._agent_id,
            "chat_file": self._chat_file,
            "beat_count": self._beat_count,
            "session_id": self._session_id,
        })
        return self.get_status()

    def pause(self, wait_for_in_flight: bool = True, timeout: float = 60):
        """Pause beats (called when user sends a message on the bound chat).

        If a beat is currently in-flight (LLM streaming), blocks until it
        completes so the user's message doesn't race against the heartbeat
        response on the same chat file (Double-Writer prevention).

        Uses a reference counter (_pause_depth) so multiple concurrent user
        turns each call pause()/resume() without accidentally unpausing
        while another turn is still in-flight (BUG-1 FIX).
        """
        with self._lock:
            self._pause_depth += 1
            self._paused = True
            self._pause_event.set()
        if wait_for_in_flight and not self._beat_idle.is_set():
            logger.info(
                "[Heartbeat V2] Pausing — waiting for in-flight beat to finish: agent=%s",
                self._agent_id,
            )
            if not self._beat_idle.wait(timeout=timeout):
                logger.warning(
                    "[Heartbeat V2] Pause timed out waiting for in-flight beat: agent=%s",
                    self._agent_id,
                )
        logger.info(
            "[Heartbeat V2] Paused: agent=%s depth=%d",
            self._agent_id, self._pause_depth,
        )

    def resume(self):
        """Resume beats (called after user turn completes).

        Only actually unpauses when all pause() callers have been matched
        by a resume() call (reference counter reaches zero).
        """
        with self._lock:
            self._pause_depth = max(0, self._pause_depth - 1)
            if self._pause_depth == 0:
                self._paused = False
                self._pause_event.clear()
                logger.info("[Heartbeat V2] Resumed: agent=%s", self._agent_id)
            else:
                logger.info(
                    "[Heartbeat V2] Resume deferred (depth=%d): agent=%s",
                    self._pause_depth, self._agent_id,
                )

    def is_running(self) -> bool:
        return self._running

    def is_paused(self) -> bool:
        return self._paused

    def is_beat_in_flight(self) -> bool:
        """True if a beat is currently executing (LLM call active)."""
        return not self._beat_idle.is_set()

    def get_status(self) -> Dict[str, Any]:
        # Compute legacy-compatible runtime_state for frontend compat
        if self._running and not self._paused:
            runtime_state = "running"
        elif self._paused:
            runtime_state = "paused"
        else:
            runtime_state = "idle"

        return {
            # V2 native fields
            "running": self._running,
            "paused": self._paused,
            "beat_in_flight": self.is_beat_in_flight(),
            "interval_seconds": self._interval_seconds,
            "last_beat_at": self._last_beat_at,
            "beat_count": self._beat_count,
            "session_id": self._session_id,
            "started_at": self._started_at,
            "last_error": self._last_error,
            "version": "v2",
            "timer_state": self._timer_state.value,
            # Phase 5 Circuit Breaker
            "beat_health_window": [h.value for h in self._beat_health_window],
            "circuit_breaker_paused": self._circuit_breaker_paused,
            "circuit_breaker_strikes": self._config.circuit_breaker_strikes,
            "max_beat_duration_seconds": self._config.max_beat_duration_seconds,
            # Legacy-compatible fields (frontend reads these)
            "runtime_state": runtime_state,
            "agent_id": self._agent_id,
            "chat_file": self._chat_file,
            "owner_agent_id": self._config.owner_agent_id,
            "owner_agent_slug": self._config.owner_agent_slug,
            "config": self._config.to_dict(),
        }

    # ── Timer Loop ───────────────────────────────────────────────────────

    def _beat_loop(self):
        """Main timer loop. Runs on a daemon thread.

        Phase 5.1 FIX: The first beat fires immediately on activation
        instead of sleeping for the full interval first. Subsequent beats
        follow the normal sleep-then-beat cadence.

        Timer State Machine:
          TICKING → countdown → BEAT_IN_PROGRESS
          BEAT_IN_PROGRESS → no handoff → TICKING
          BEAT_IN_PROGRESS → handoff detected → HANDOFF_IN_PROGRESS
          HANDOFF_IN_PROGRESS → response received → BEAT_IN_PROGRESS (immediate follow-up)
          Any → user sends message → (pause mechanism handles this)
        """
        logger.info("[Heartbeat V2] Beat loop started: %s", self._session_id)
        _first_beat = True
        _after_handoff = False  # True when firing an immediate follow-up beat
        while self._running:
            # ── Phase 5.1: Immediate first beat ──────────────────────────
            # On the very first iteration, skip the sleep so the user sees
            # an immediate response when they switch to Heartbeat mode.
            # All subsequent iterations sleep for the configured interval.
            # Also skip sleep when firing an immediate follow-up after handoff.
            if _first_beat:
                _first_beat = False
            elif _after_handoff:
                # Immediate follow-up — no sleep
                pass  # _after_handoff consumed below at _execute_beat call
            else:
                self._timer_state = HeartbeatTimerState.TICKING
                # Sleep for the interval, but wake immediately on stop
                interrupted = self._stop_event.wait(timeout=self._interval_seconds)
                if interrupted or not self._running:
                    break

            # Wait out pause state
            while self._paused and self._running:
                stopped = self._stop_event.wait(timeout=_PAUSE_POLL_SECONDS)
                if stopped or not self._running:
                    break
            if not self._running:
                break

            # Active hours gate (BUG-5 FIX: exception here must not kill the loop)
            try:
                if not self._is_active_hours():
                    logger.debug("[Heartbeat V2] Outside active hours, skipping beat")
                    continue
            except Exception as hours_exc:
                logger.warning(
                    "[Heartbeat V2] Active hours check failed, allowing beat: %s",
                    hours_exc,
                )

            # Chat-active gate: skip beat if a user-initiated session is in progress
            if self._is_chat_active():
                logger.info(
                    "[Heartbeat V2] Chat is active (user message being handled) "
                    "— skipping beat: agent=%s",
                    self._agent_id,
                )
                continue

            # Execute the beat
            self._timer_state = HeartbeatTimerState.BEAT_IN_PROGRESS
            _is_followup = _after_handoff
            _after_handoff = False  # Consume the flag before execution
            try:
                self._execute_beat(after_handoff=_is_followup)
            except Exception as exc:
                self._last_error = str(exc)
                logger.error(
                    "[Heartbeat V2] Beat failed: agent=%s error=%s",
                    self._agent_id, exc, exc_info=True,
                )
                self._emit("heartbeat_error", {
                    "agent_id": self._agent_id,
                    "chat_file": self._chat_file,
                    "error": str(exc),
                    "session_id": self._session_id,
                })
                self._timer_state = HeartbeatTimerState.TICKING
                continue  # Next beat — do NOT crash the timer

            # ── Handoff detection: check if the beat triggered a relay ────
            handoff_target = self._detect_pending_handoff()
            if handoff_target and self._running:
                self._timer_state = HeartbeatTimerState.HANDOFF_IN_PROGRESS
                logger.info(
                    "[Heartbeat V2] Handoff detected to %s — pausing timer, "
                    "waiting for handoff response: agent=%s",
                    handoff_target, self._agent_id,
                )
                self._emit("heartbeat_handoff_waiting", {
                    "agent_id": self._agent_id,
                    "target_agent_id": handoff_target,
                    "session_id": self._session_id,
                })
                self._wait_for_handoff_completion(handoff_target)
                if self._running:
                    # After-handoff follow-up guard: if the handoff beat
                    # already contained the owner's HEARTBEAT_OK (owner
                    # resumed, completed checklist, and signaled done all
                    # within the same beat stream), the follow-up is redundant.
                    if getattr(self, '_last_beat_heartbeat_ok', False):
                        logger.info(
                            "[Heartbeat V2] Handoff complete but owner already "
                            "said HEARTBEAT_OK in-beat — skipping follow-up: "
                            "agent=%s",
                            self._agent_id,
                        )
                    else:
                        logger.info(
                            "[Heartbeat V2] Handoff complete — firing immediate "
                            "follow-up beat: agent=%s",
                            self._agent_id,
                        )
                        _after_handoff = True
                        # Loop will re-enter and skip sleep, firing immediately

            if not _after_handoff:
                self._timer_state = HeartbeatTimerState.TICKING

        self._timer_state = HeartbeatTimerState.TICKING
        logger.info("[Heartbeat V2] Beat loop exited: %s", self._session_id)

    # ── Beat Execution ───────────────────────────────────────────────────

    def _execute_beat(self, *, after_handoff: bool = False):
        """Execute a single heartbeat beat through handle_chat()."""
        self._beat_idle.clear()  # Signal: beat in flight
        try:
            self._execute_beat_inner(after_handoff=after_handoff)
            # BUG 1 defense-in-depth: if the beat stream contained a handoff
            # event, verify the target agent actually responded in the chat.
            # Normally the handoff executes inside the same handle_chat()
            # generator, but if it didn't (edge case), fire a follow-up call.
            if getattr(self, "_last_beat_handoff_detected", False):
                self._handle_pending_handoff()
        finally:
            self._beat_idle.set()  # Signal: beat finished (unblocks pause/stop)

    def _execute_beat_inner(self, *, after_handoff: bool = False):
        """Inner beat execution — separated so _beat_idle is always restored."""
        self._last_beat_handoff_detected = False
        heartbeat_md = self._read_heartbeat_md()
        request_data = self._build_request_data(heartbeat_md, after_handoff=after_handoff)

        handler = self._route_handler_factory(
            project_root=self._project_root,
            relay_dir=self._relay_dir,
            chats_dir=self._chats_dir,
        )

        done_payload: Dict[str, Any] = {}
        error_msg = ""
        aborted = False
        timed_out = False
        had_tool_execution = False
        had_text_as_tool = False
        beat_start = time.monotonic()
        max_duration = self._config.max_beat_duration_seconds

        # BUG-B FIX: Detect HEARTBEAT_OK signal in model text output.
        # Text is accumulated into a buffer because SSE text_delta events
        # deliver individual tokens — "HEARTBEAT_OK" is split across chunks.
        heartbeat_ok_detected = False
        _text_buffer = ""
        # BUG-C FIX: Cap tool actions per beat as a safety net.
        # Count only tool_result + tool_start events (real agentic actions),
        # NOT text_delta tokens — a single paragraph generates 50+ text_delta
        # SSE events which false-triggers the cap.  Time-based protection is
        # handled by max_beat_duration_seconds (600s).
        content_part_count = 0
        _MAX_BEAT_CONTENT_PARTS = 50

        # Track session_id from the start event so we can call handle_stop()
        # if we break out of the generator early (HEARTBEAT_OK, timeout, etc.).
        _stream_session_id = None
        _broke_early = False
        # BUG 1 defense-in-depth: track handoff SSE events in stream
        _handoff_in_stream = False

        chat_stream = handler.handle_chat(request_data)
        try:
            for sse_chunk in chat_stream:
                # Check for stop mid-stream — abort early if stopped
                if not self._running:
                    logger.info("[Heartbeat V2] Beat aborted mid-stream (stop requested)")
                    aborted = True
                    _broke_early = True
                    break

                # Layer 3: Max Beat Duration Cap
                elapsed = time.monotonic() - beat_start
                if elapsed >= max_duration:
                    logger.warning(
                        "[Heartbeat V2] Beat duration cap reached (%.1fs >= %ds): agent=%s",
                        elapsed, max_duration, self._agent_id,
                    )
                    timed_out = True
                    _broke_early = True
                    break

                event_name, payload = _parse_sse(sse_chunk)

                # Capture session_id from the start event for cleanup
                if event_name == "start" and not _stream_session_id:
                    _stream_session_id = payload.get("session_id")

                # ── BUG-B: Accumulate text and detect HEARTBEAT_OK ───────
                if event_name in ("text_delta", "message", "content"):
                    text_content = str(
                        payload.get("chunk", "")
                        or payload.get("text", "")
                        or payload.get("content", "")
                        or payload.get("raw", "")
                    )
                    _text_buffer += text_content
                    # Re-evaluate on every text event.  The flag can be set
                    # AND cleared as text accumulates — prevents false-positive
                    # from "Status: HEARTBEAT_OK" embedded in a larger summary
                    # when the model continues writing afterward.
                    if "HEARTBEAT_OK" in _text_buffer:
                        _ok_standalone = False
                        for _line in _text_buffer.splitlines():
                            _stripped = _line.strip()
                            if (
                                _stripped == "HEARTBEAT_OK"
                                or _stripped == "- HEARTBEAT_OK"
                                or _stripped.endswith(": HEARTBEAT_OK")
                            ):
                                _ok_standalone = True
                                break
                        if _ok_standalone:
                            _after_ok = _text_buffer.split("HEARTBEAT_OK", 1)[1]
                            if len(_after_ok.strip()) < 100:
                                if not heartbeat_ok_detected:
                                    heartbeat_ok_detected = True
                                    logger.info(
                                        "[Heartbeat V2] HEARTBEAT_OK detected as "
                                        "standalone signal — will finish beat: agent=%s",
                                        self._agent_id,
                                    )
                            else:
                                if heartbeat_ok_detected:
                                    logger.info(
                                        "[Heartbeat V2] HEARTBEAT_OK retracted — model "
                                        "continued writing (%d chars after signal): agent=%s",
                                        len(_after_ok.strip()), self._agent_id,
                                    )
                                    heartbeat_ok_detected = False

                    # ── RELAY TAG PRIORITY ──────────────────────────────
                    # If model emitted both HEARTBEAT_OK and a relay [!slug]
                    # tag, the handoff takes priority — beat must NOT break
                    # early so the handoff executes inline within the stream.
                    if heartbeat_ok_detected and _RELAY_TAG_RE.search(_text_buffer):
                        heartbeat_ok_detected = False
                        logger.info(
                            "[Heartbeat V2] HEARTBEAT_OK suppressed — relay tag "
                            "detected in text, handoff takes priority: agent=%s",
                            self._agent_id,
                        )

                # BUG 1: Track handoff SSE events emitted by routes.py
                # during relay.  When a handoff fires, clear HEARTBEAT_OK so
                # the target agent gets to complete its response.
                if event_name == "handoff":
                    _handoff_in_stream = True
                    _text_buffer = ""
                    logger.info(
                        "[Heartbeat V2] Handoff event in beat stream "
                        "(to=%s): agent=%s",
                        payload.get("slug", "?"), self._agent_id,
                    )
                    if heartbeat_ok_detected:
                        heartbeat_ok_detected = False
                        logger.info(
                            "[Heartbeat V2] HEARTBEAT_OK cleared — handoff "
                            "target needs to run: agent=%s",
                            self._agent_id,
                        )

                # AGENT CHANGE: Reset text buffer so returning agent gets
                # clean HEARTBEAT_OK detection (not poisoned by target's text)
                if event_name == "agent_change":
                    _text_buffer = ""
                    heartbeat_ok_detected = False

                # BUG 2B + BUG 1: After HEARTBEAT_OK, break on:
                #   - done   → model finished naturally
                #   - thought_start → new LLM iteration starting (verbosity
                #     loop where model re-reads files after saying OK)
                # BUT: skip the thought_start break if a handoff is in
                # progress — the handoff target's first thought_start is
                # legitimate, not a verbosity loop.
                if heartbeat_ok_detected:
                    if event_name == "done":
                        logger.info(
                            "[Heartbeat V2] Completing beat — HEARTBEAT_OK + "
                            "done: agent=%s",
                            self._agent_id,
                        )
                        _broke_early = True
                        break
                    if event_name == "thought_start" and not _handoff_in_stream:
                        logger.info(
                            "[Heartbeat V2] Completing beat — HEARTBEAT_OK + "
                            "new LLM iteration (suppressing verbosity loop): "
                            "agent=%s",
                            self._agent_id,
                        )
                        _broke_early = True
                        break

                # ── BUG-C: Cap tool actions per beat (safety net) ────────
                # Count only tool_result + tool_start events (real agentic actions),
                # NOT text_delta tokens — a single paragraph generates 50+ text_delta
                # SSE events which false-triggers the cap.  Time-based protection is
                # handled by max_beat_duration_seconds (600s).
                if event_name in ("tool_result", "tool_start"):
                    content_part_count += 1
                if content_part_count >= _MAX_BEAT_CONTENT_PARTS:
                    logger.warning(
                        "[Heartbeat V2] Tool action cap reached (%d): agent=%s",
                        content_part_count, self._agent_id,
                    )
                    _broke_early = True
                    break

                if event_name == "error":
                    error_msg = str(payload.get("message") or payload.get("error") or "")
                elif event_name == "done":
                    done_payload = dict(payload or {})
                elif event_name == "tool_result":
                    had_tool_execution = True
                elif event_name == "warning" and payload.get("type") == "text_as_tool":
                    had_text_as_tool = True
        finally:
            # Always close the generator to release server-side resources
            try:
                chat_stream.close()
            except Exception:
                pass
            # Expose handoff detection to caller for defense-in-depth check
            self._last_beat_handoff_detected = _handoff_in_stream
            # Expose HEARTBEAT_OK detection to _beat_loop for after-handoff guard
            self._last_beat_heartbeat_ok = heartbeat_ok_detected

        # ── Early-break cleanup: terminate the session so frontend stops
        # showing the streaming indicator. Without this, the session stays
        # in EXECUTING and the stop button / cursor persist indefinitely.
        if _broke_early and _stream_session_id:
            try:
                stop_reason = "heartbeat_ok" if heartbeat_ok_detected else "heartbeat_cap"
                # Silent noop: pure HEARTBEAT_OK beats (no real tool work) should
                # NOT produce a visible chat row. skip_persist tells handle_stop()
                # to clean up the session without saving a partial response.
                _is_pure_noop = heartbeat_ok_detected and not had_tool_execution
                handler.handle_stop(
                    _stream_session_id,
                    stop_reason=stop_reason,
                    skip_persist=_is_pure_noop,
                )
                if _is_pure_noop:
                    logger.info(
                        "[Heartbeat V2] Silent noop — HEARTBEAT_OK with no tool "
                        "work, chat persistence skipped: agent=%s",
                        self._agent_id,
                    )
                logger.info(
                    "[Heartbeat V2] Session %s cleaned up after early break "
                    "(reason=%s, skip_persist=%s): agent=%s",
                    _stream_session_id[:8], stop_reason, _is_pure_noop,
                    self._agent_id,
                )
            except Exception as stop_err:
                logger.warning(
                    "[Heartbeat V2] handle_stop failed after early break: %s",
                    stop_err,
                )

        self._last_beat_at = datetime.now(timezone.utc).isoformat()
        self._last_error = error_msg or None

        # ── Layer 2: Classify beat health ─────────────────────────────
        if aborted:
            # Aborted beats don't count toward health tracking
            logger.info(
                "[Heartbeat V2] Beat aborted (not counted): agent=%s",
                self._agent_id,
            )
            return

        self._beat_count += 1

        if error_msg or timed_out:
            health = BeatHealth.ERROR
        elif heartbeat_ok_detected:
            # HEARTBEAT_OK noop beats are healthy — the agent confirmed nothing
            # needs attention. Without this, noop beats are classified DEGENERATE
            # (no tool execution) and trip the circuit breaker after 3 consecutive.
            health = BeatHealth.HEALTHY
        elif had_text_as_tool or not had_tool_execution:
            health = BeatHealth.DEGENERATE
        else:
            health = BeatHealth.HEALTHY

        self._beat_health_window.append(health)
        logger.info(
            "[Heartbeat V2] Beat #%d completed: agent=%s health=%s window=%s",
            self._beat_count, self._agent_id, health.value,
            [h.value for h in self._beat_health_window],
        )

        self._emit("heartbeat_beat_completed", {
            "agent_id": self._agent_id,
            "chat_file": self._chat_file,
            "beat_number": self._beat_count,
            "had_error": bool(error_msg),
            "timed_out": timed_out,
            "health": health.value,
            "session_id": self._session_id,
        })

        # ── Layer 2: 3-Strike auto-pause ──────────────────────────────
        strikes_needed = self._config.circuit_breaker_strikes
        if len(self._beat_health_window) >= strikes_needed:
            recent = list(self._beat_health_window)[-strikes_needed:]
            all_bad = all(h in (BeatHealth.DEGENERATE, BeatHealth.ERROR) for h in recent)
            if all_bad:
                logger.warning(
                    "[Heartbeat V2] CIRCUIT BREAKER: %d consecutive bad beats "
                    "(%s). Auto-pausing heartbeat: agent=%s",
                    strikes_needed, [h.value for h in recent], self._agent_id,
                )
                self._circuit_breaker_paused = True
                with self._lock:
                    self._paused = True
                    self._pause_event.set()
                self._emit("heartbeat_circuit_breaker", {
                    "agent_id": self._agent_id,
                    "chat_file": self._chat_file,
                    "strikes": strikes_needed,
                    "recent_health": [h.value for h in recent],
                    "session_id": self._session_id,
                    "action": "auto_paused",
                })

    def _build_request_data(
        self, heartbeat_md_content: str, *, after_handoff: bool = False
    ) -> Dict[str, Any]:
        """Build the request dict for handle_chat()."""
        # After-handoff follow-up: tell the agent to review the handoff response
        if after_handoff:
            message = (
                "A handoff you requested has completed. The target agent's response "
                "is in the chat history above. Review their response, then continue "
                "your heartbeat checklist. Mark completed items with [x] in HEARTBEAT.md. "
                "If all items are now complete, reply with just: HEARTBEAT_OK"
            )
        # BUG-A FIX: On beat 2+, use a continuation prompt so the model
        # reviews prior work instead of restarting from the original instruction.
        elif self._beat_count > 0:
            message = (
                "This is a continuation heartbeat. Re-read HEARTBEAT.md. "
                "If ALL items are already marked [x], respond with just: HEARTBEAT_OK "
                "Do NOT re-read the file multiple times or re-run completed searches. "
                "If any items are unchecked, execute them and mark [x] immediately. "
                "Do not create separate checklists — HEARTBEAT.md IS your checklist. "
                "Do NOT say HEARTBEAT_OK if you are handing off to another agent."
            )
        else:
            message = self._prompt
        if heartbeat_md_content:
            message += (
                "\n\n---\nContents of HEARTBEAT.md:\n"
                + heartbeat_md_content
                + "\n---"
            )

        return {
            # Core fields (map to AgentRequest via _parse_request)
            "message": message,
            "chat": self._chat_file,
            "agent_id": self._agent_id,
            "auto_approve": True,
            "interaction_mode": "heartbeat",
            "includeTree": True,
            "relayEnabled": True,
            # Heartbeat-specific flags
            "_heartbeat_injected_message": True,
            "_heartbeat_agent_id": self._agent_id,
            # Stream context (tags broker events for IDE/Telegram routing)
            "_heartbeat_stream_context": {
                "stream_source": "heartbeat",
                "heartbeat_runtime_session_id": self._session_id,
                "heartbeat_chat_file": self._chat_file,
            },
        }

    # ── Handoff Defense-in-Depth ─────────────────────────────────────────

    def _handle_pending_handoff(self):
        """If a handoff was detected in the beat stream but the target agent
        didn't respond, fire a follow-up handle_chat() for the target.

        Normally the handoff executes inside the same handle_chat() generator
        (routes.py sets TickResult.CONTINUE and the new agent runs in the same
        stream).  This method is a safety net for edge cases where the stream
        was interrupted before the target could respond.
        """
        from .heartbeat_handoff import check_for_pending_handoff, execute_handoff_beat

        chat_path = str(Path(self._chats_dir) / self._chat_file)
        handoff_info = check_for_pending_handoff(chat_path)

        if handoff_info is None:
            logger.info(
                "[Heartbeat V2] Handoff target already responded — "
                "no follow-up needed: agent=%s",
                self._agent_id,
            )
            return

        logger.warning(
            "[Heartbeat V2] Handoff target %s did NOT respond — "
            "firing defense-in-depth follow-up: agent=%s",
            handoff_info["to_agent_id"], self._agent_id,
        )

        success = execute_handoff_beat(
            handoff_info=handoff_info,
            chat_file=self._chat_file,
            project_root=self._project_root,
            relay_dir=self._relay_dir,
            chats_dir=self._chats_dir,
            route_handler_factory=self._route_handler_factory,
            session_id=self._session_id,
            max_duration_seconds=self._config.max_beat_duration_seconds,
            heartbeat_owner_agent_id=self._agent_id,
            event_callback=self._emit,  # BUG-HB-2: Forward SSE events
        )

        if success:
            self._emit("heartbeat_handoff_followup", {
                "agent_id": self._agent_id,
                "target_agent_id": handoff_info["to_agent_id"],
                "target_agent_name": handoff_info.get("to_agent_name", ""),
                "session_id": self._session_id,
                "status": "completed",
            })

    # ── Helpers ──────────────────────────────────────────────────────────

    def _read_heartbeat_md(self) -> str:
        """Read HEARTBEAT.md from the workspace root. Returns empty string if absent.

        BUG-HB-18: Duplicate-header guard.  If the file contains multiple
        ``## Heartbeat Instructions`` headers (e.g. old checked content
        concatenated after a fresh template), auto-repair by keeping only the
        section with the most progress (highest ``[x]`` count) and writing the
        repaired content back to disk.  This prevents the agent from seeing
        two conflicting checklists and entering a confused read-loop.
        """
        path = resolve_workspace_heartbeat_md_path(self._project_root)
        if not path.exists() or not path.is_file():
            return ""
        try:
            content = path.read_text(encoding="utf-8").strip()
        except Exception:  # BUG-7 FIX: catch UnicodeDecodeError too
            return ""

        # BUG-HB-18: Detect and repair duplicate-header corruption
        _HEADER = "## Heartbeat Instructions"
        if content.count(_HEADER) > 1:
            logger.warning(
                "[Heartbeat V2] BUG-HB-18: Detected %d duplicate headers in "
                "HEARTBEAT.md — auto-repairing: project_root=%s",
                content.count(_HEADER), self._project_root,
            )
            # Split on the header, keeping it attached to each section
            parts = content.split(_HEADER)
            # parts[0] is empty or whitespace before the first header
            sections = [
                (_HEADER + part).strip()
                for part in parts[1:]  # skip empty prefix
            ]
            # Pick the section with the most [x] marks (active progress)
            best = max(sections, key=lambda s: s.count("[x]"))
            try:
                path.write_text(best + "\n", encoding="utf-8")
                logger.info(
                    "[Heartbeat V2] BUG-HB-18: Repaired HEARTBEAT.md — kept "
                    "section with %d [x] marks (%d bytes)",
                    best.count("[x]"), len(best),
                )
            except Exception as e:
                logger.warning(
                    "[Heartbeat V2] BUG-HB-18: Failed to write repaired "
                    "HEARTBEAT.md: %s", e,
                )
            content = best

        return content

    def _is_chat_active(self) -> bool:
        """Check if a non-heartbeat session is active on this chat file."""
        return _is_chat_file_active(self._chat_file)

    def _read_chat_messages(self) -> List[Dict[str, Any]]:
        """Read and parse the chat JSON file. Returns empty list on error."""
        from server.core.locks import FileLockManager
        chat_path = str(Path(self._chats_dir) / self._chat_file)
        try:
            with FileLockManager.lock(chat_path):
                data = json.loads(Path(chat_path).read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception as exc:
            logger.warning(
                "[Heartbeat V2] Failed to read chat JSON: %s", exc,
            )
            return []

    def _detect_pending_handoff(self) -> Optional[str]:
        """After a beat, check if a relay handoff was triggered.

        Uses the in-stream handoff flag as a fast-path check, then reads
        the chat JSON to find the target agent_id.

        BUG-HB-6a FIX: If return-to-sender already fired within the same
        beat (owner responded AFTER the guest), the handoff cycle is fully
        complete — return None so the next beat doesn't get a stale
        after-handoff prompt that causes the LLM to hallucinate receiving
        a handoff it already processed.

        Returns the target agent_id if a handoff is pending, None otherwise.
        """
        if not getattr(self, "_last_beat_handoff_detected", False):
            return None

        messages = self._read_chat_messages()
        if not messages:
            return None

        # Scan backwards for the last relay "executed" event
        relay_idx = None
        target_id = None
        for i in range(len(messages) - 1, -1, -1):
            msg = messages[i]
            if (
                isinstance(msg, dict)
                and msg.get("system_event") == "relay"
                and msg.get("relay_action") == "executed"
            ):
                target_id = msg.get("to_agent_id")
                relay_idx = i
                break

        if relay_idx is None or not target_id:
            return None

        # Check messages after the relay event for completion state
        after_relay = messages[relay_idx + 1:]
        target_responded = False
        owner_responded_after = False
        for msg in after_relay:
            if not isinstance(msg, dict):
                continue
            if (
                msg.get("role") == "assistant"
                and msg.get("agent_id") == target_id
            ):
                target_responded = True
            elif (
                target_responded
                and msg.get("role") == "assistant"
                and msg.get("agent_id") == self._agent_id
            ):
                owner_responded_after = True
                break

        if owner_responded_after:
            # Return-to-sender already handled the full cycle within the beat
            logger.info(
                "[Heartbeat V2] Handoff to %s fully completed via "
                "return-to-sender (owner already responded) — no "
                "follow-up needed: agent=%s",
                target_id, self._agent_id,
            )
            return None

        if target_responded:
            # Target responded but owner hasn't continued yet — needs follow-up
            logger.info(
                "[Heartbeat V2] Detected completed handoff to %s but owner "
                "hasn't responded — firing follow-up beat: agent=%s",
                target_id, self._agent_id,
            )
            return str(target_id)

        # Target hasn't responded at all — genuinely pending
        logger.info(
            "[Heartbeat V2] Detected pending handoff to %s "
            "(slug=%s, awaiting response): agent=%s",
            target_id,
            messages[relay_idx].get("to_slug", "?"),
            self._agent_id,
        )
        return str(target_id)

    def _wait_for_handoff_completion(
        self, target_agent_id: str, timeout: int = 300
    ) -> None:
        """Poll chat JSON until the handoff target's response appears.

        Blocks the beat loop thread until the target agent posts a complete
        assistant message, or until timeout / stop is requested.
        """
        start = time.monotonic()
        poll_interval = 2  # seconds
        while time.monotonic() - start < timeout:
            if not self._running:
                return  # Stop requested

            messages = self._read_chat_messages()
            # Find the last relay event, then look for the target's response after it
            relay_idx = None
            for i in range(len(messages) - 1, -1, -1):
                msg = messages[i]
                if (
                    isinstance(msg, dict)
                    and msg.get("system_event") == "relay"
                    and msg.get("relay_action") == "executed"
                    and msg.get("to_agent_id") == target_agent_id
                ):
                    relay_idx = i
                    break

            if relay_idx is not None:
                # Check for target's assistant message AFTER the relay event
                for msg in messages[relay_idx + 1:]:
                    if (
                        isinstance(msg, dict)
                        and msg.get("role") == "assistant"
                        and msg.get("agent_id") == target_agent_id
                    ):
                        elapsed = time.monotonic() - start
                        logger.info(
                            "[Heartbeat V2] Handoff response received from %s "
                            "(%.1fs): agent=%s",
                            target_agent_id, elapsed, self._agent_id,
                        )
                        return

            self._stop_event.wait(timeout=poll_interval)

        logger.warning(
            "[Heartbeat V2] Handoff response timeout after %ds for %s: agent=%s",
            timeout, target_agent_id, self._agent_id,
        )

    def _is_active_hours(self) -> bool:
        """Check if the current time is within the configured active hours window.

        Handles midnight wrap-around: {"start": "22:00", "end": "06:00"}
        means active from 10 PM to 6 AM (BUG-3 FIX).
        """
        if not self._active_hours:
            return True
        start = str(self._active_hours.get("start", "00:00") or "00:00")
        end = str(self._active_hours.get("end", "24:00") or "24:00")
        now_str = datetime.now().strftime("%H:%M")
        if start <= end:
            # Normal range: e.g. 08:00 to 22:00
            return start <= now_str < end
        else:
            # Midnight wrap: e.g. 22:00 to 06:00 → active if now >= 22:00 OR now < 06:00
            return now_str >= start or now_str < end

    def _emit(self, event_name: str, payload: Dict[str, Any]) -> None:
        """Emit an event via the callback, swallowing errors."""
        if self._event_callback is None:
            return
        try:
            self._event_callback(event_name, payload)
        except Exception:
            pass


# ── Module-level Helpers ─────────────────────────────────────────────────────

def _parse_sse(sse_chunk: str) -> Tuple[str, Dict[str, Any]]:
    """Parse an SSE chunk into (event_name, payload_dict)."""
    event_name = "message"
    data_lines = []
    for line in str(sse_chunk or "").splitlines():
        if line.startswith("event:"):
            event_name = line.split(":", 1)[1].strip() or "message"
        elif line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].strip())
    text = "\n".join(data_lines).strip()
    if not text:
        return event_name, {}
    try:
        payload = json.loads(text)
    except Exception:
        payload = {"raw": text}
    return event_name, payload if isinstance(payload, dict) else {"value": payload}
