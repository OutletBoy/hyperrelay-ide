"""
Relay Trigger Handler
=====================
Handles relay trigger requests — resolves the target agent, builds relay context,
runs the sub-agent loop, and streams the response.

Extracted from server.engine.routes in Phase A2 Step 2.
AgentRouteHandler.handle_relay_trigger delegates to RelayTriggerHandler here.

Public API:
    RelayTriggerHandler(project_root, relay_dir, session_manager, session_memory,
                        agent_manager, feature_flags, history_loader, persister)
        .handle_relay_trigger(request_data, send_headers_callback=None) -> Generator
        ._handle_relay_async(request_data) -> AsyncGenerator
        ._scan_for_relay_tag(text, agent_manager) -> Optional[str]
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any, Dict, Generator, Optional

from server.agent_manager import get_agent_manager
from server.core import AgentState, ToolCall, ToolResult, get_session_manager
from server.engine.agent_request import SSEEvent
from server.engine.checkpoint_manager import CheckpointManager
from server.engine.debug_logger import get_debug_logger
from server.engine.llm_bridge import AgentConfig, create_llm_callback
from server.engine.loop import TickResult, create_agent_loop
from server.engine.relay_context import (
    HandoffMetadata,
    RelayContextBuilder,
    build_turns_from_chat_history,
)
from server.engine.tool_boundary_persistence import get_durable_staging_area
from server.engine.tools import create_tool_executor
from server.checkpoint_engine import get_checkpoint_manager as _p29_get_ckpt_mgr


class RelayTriggerHandler:
    """
    Handles relay trigger requests.

    Owns the _relayed_message_ids baton-lock set and all relay-path state.
    Delegates chat history loading to history_loader and response persistence
    to persister.
    """

    def __init__(
        self,
        project_root,
        relay_dir,
        session_manager,
        session_memory,
        agent_manager,
        feature_flags,
        history_loader,
        persister,
    ) -> None:
        self.project_root = Path(project_root).resolve()
        self.relay_dir = Path(relay_dir).resolve()
        self.session_manager = session_manager
        self.session_memory = session_memory
        self.agent_manager = agent_manager
        self.feature_flags = feature_flags
        self._history_loader = history_loader
        self._persister = persister

        # PHASE 5.18: Baton Lock - Prevent duplicate relays
        self._relayed_message_ids: set = set()

    # ─────────────────────────────────────────────────────────────────────────
    # Public sync wrapper
    # ─────────────────────────────────────────────────────────────────────────

    def handle_relay_trigger(
        self,
        request_data: Dict[str, Any],
        send_headers_callback=None
    ) -> Generator[str, None, None]:
        """
        Handle a relay trigger request and yield SSE events.

        This wraps the async relay handler in a synchronous generator for compatibility
        with the thread-per-request http.server architecture.

        Args:
            request_data: Payload containing 'target_query', 'chat', 'context_msg_id'
            send_headers_callback: Optional callback to send HTTP headers

        Yields:
            SSE-formatted strings
        """
        # Create a new event loop for this request
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        if send_headers_callback:
            send_headers_callback()

        try:
            # Run the async generator
            async_gen = self._handle_relay_async(request_data)
            it = async_gen.__aiter__()

            while True:
                try:
                    event = loop.run_until_complete(it.__anext__())
                    yield event
                except StopAsyncIteration:
                    break
                except Exception as e:
                    print(f"❌ [Routes] Async relay loop error: {e}")
                    # PHASE 9.5: Log to debug file for post-mortem analysis
                    try:
                        debug_logger = get_debug_logger(str(self.relay_dir))
                        debug_logger.log_error("ASYNC_LOOP_ERROR", str(e), fatal=True)
                    except:
                        pass  # Non-fatal, don't crash the error handler
                    yield SSEEvent("error", {"message": str(e)}).to_sse()
                    break
        finally:
            loop.close()

    # ─────────────────────────────────────────────────────────────────────────
    # Async implementation
    # ─────────────────────────────────────────────────────────────────────────

    async def _handle_relay_async(self, request_data: Dict[str, Any]) -> Generator[str, None, None]:
        """
        Async implementation of relay handling.
        """
        target_query = request_data.get('target_query', '')
        chat_file = request_data.get('chat', 'default.json')
        context_msg_id = request_data.get('context_msg_id', '')
        original_context = request_data.get('original_context', '')

        print(f"🔄 [Routes] Relay Trigger Async: query='{target_query}' ctx={context_msg_id}")

        # ════════════════════════════════════════════════════════════════
        # PHASE 5.18: BATON LOCK
        # Prevent double-firing of the same relay text from history.
        # Once a message passes the baton, it is "dead" for relay purposes.
        # ════════════════════════════════════════════════════════════════
        if context_msg_id and context_msg_id in self._relayed_message_ids:
            print(f"🔒 [Baton Lock] Rejecting duplicate relay trigger for msg {context_msg_id}")
            yield SSEEvent("error", {
                "error": "Duplicate Baton",
                "details": "This handoff has already been processed."
            }).to_sse()
            return

        if context_msg_id:
            self._relayed_message_ids.add(context_msg_id)

        # 1. Resolve Target Agent
        agent_manager = get_agent_manager(str(self.relay_dir))

        # FIX: Robust Extraction via Regex (Clean Slug)
        # FIX: Robust Extraction via Regex (Clean Slug)
        slug = self._scan_for_relay_tag(target_query, agent_manager)

        target_agent_dict = None
        target_report_name = target_query # For error reporting

        if slug:
             # Extracted clean slug (e.g. 'gem3' from '[!gem3]')
             target_report_name = slug
             target_agent_dict = agent_manager.get_agent_by_slug(slug)

        # Fallback: Loose Name Match (if regex failed or slug not found)
        if not target_agent_dict:
            clean_query = re.sub(r'[^a-zA-Z0-9]', '', target_query.lower())

            # Use list_agents to find by name
            agents = agent_manager.list_agents(redact_keys=False)
            for agent in agents:
                normalized_name = agent.get('name', '').replace(' ', '').lower()
                if normalized_name == clean_query:
                    target_agent_dict = agent
                    break

        if not target_agent_dict:
             yield SSEEvent("error", {"message": f"Target agent '{target_report_name}' not found"}).to_sse()
             return

        # ════════════════════════════════════════════════════════════════
        # SUMMARIZER GUARD: Summarizer agents exist solely for checkpoint
        # summarization and must NEVER be handoff targets.
        # ════════════════════════════════════════════════════════════════
        if target_agent_dict.get('is_summarizer'):
            print(f"🚫 [RELAY] Handoff to summarizer agent '{target_report_name}' blocked — summarizers cannot be chat targets")
            yield SSEEvent("error", {"message": f"Agent '{target_report_name}' is a summarizer and cannot be a handoff target"}).to_sse()
            return

        # ════════════════════════════════════════════════════════════════
        # PHASE 8.3: SELF-HANDOFF GUARD (Defense in Depth)
        # Double-check that target agent is not the same as the source agent.
        # The first guard is in loop.py, this is the second layer of protection.
        # ════════════════════════════════════════════════════════════════
        # PHASE 8.4: MULTI-HOP CHAIN GUARD
        # Also detect A→B→B consecutive loops where an agent hands to itself
        # repeatedly, even if the CURRENT source is different.
        # ════════════════════════════════════════════════════════════════
        session_manager = get_session_manager()

        # Try to get current session to check for self-handoff
        current_session = session_manager.get_or_create_session_for_chat(
            chat_file=chat_file,
            project_path=str(self.project_root),
            agent_id=None  # Don't require specific agent ID for lookup
        )

        if current_session and hasattr(current_session, 'metadata') and current_session.metadata:
            last_handoff_source = current_session.metadata.get('last_handoff_source')
            target_slug = target_agent_dict.get('slug', '')

            # PHASE 35.6: Normalize slugs for comparison (strip non-alphanumeric, lowercase)
            def normalize_slug(s):
                if not s:
                    return ""
                return ''.join(c.lower() for c in s if c.isalnum())

            source_normalized = normalize_slug(last_handoff_source)
            target_normalized = normalize_slug(target_slug)

            print(f"📊 [Self-Handoff Guard] source='{last_handoff_source}'→'{source_normalized}' target='{target_slug}'→'{target_normalized}'")

            # Original guard: Direct self-handoff (A → A) with normalized comparison
            if source_normalized and target_normalized and source_normalized == target_normalized:
                print(f"⚠️ [Self-Handoff Guard] Blocked: {target_slug} cannot hand off to itself!")
                yield SSEEvent("warning", {
                    "type": "self_handoff_blocked",
                    "message": f"Agent '{target_slug}' cannot hand off to itself. Ignoring handoff request.",
                    "source_slug": last_handoff_source,
                    "target_slug": target_slug
                }).to_sse()
                return

            # PHASE 8.4: Multi-Hop Chain Guard (A → B → B)
            # Check if target would create consecutive duplicates in the chain
            handoff_chain = current_session.metadata.get('handoff_chain', [])
            if handoff_chain and len(handoff_chain) >= 1:
                last_in_chain = handoff_chain[-1]
                last_chain_normalized = normalize_slug(last_in_chain)
                if last_chain_normalized and target_normalized and last_chain_normalized == target_normalized:
                    print(f"⚠️ [Multi-Hop Guard] Blocked: Consecutive loop detected! Chain: {handoff_chain} → {target_slug}")
                    print(f"   This prevents infinite loops like A→B→B→B...")
                    yield SSEEvent("warning", {
                        "type": "self_handoff_blocked",
                        "subtype": "consecutive_loop",
                        "message": f"Consecutive handoff loop detected: '{last_in_chain}' → '{target_slug}'. Breaking loop.",
                        "handoff_chain": handoff_chain,
                        "target_slug": target_slug
                    }).to_sse()
                    return

            # ════════════════════════════════════════════════════════════════
            # PHASE 8.4.3: Update Chain AFTER Guard Passes
            # The chain must be updated HERE, not in loop.py, because the guard
            # needs to check the chain BEFORE the new target is added.
            # ════════════════════════════════════════════════════════════════
            if current_session:
                if not hasattr(current_session, 'metadata') or current_session.metadata is None:
                    current_session.metadata = {}
                handoff_chain = current_session.metadata.get('handoff_chain', [])
                handoff_chain.append(target_slug)
                if len(handoff_chain) > 5:
                    handoff_chain = handoff_chain[-5:]
                current_session.metadata['handoff_chain'] = handoff_chain
                print(f"📋 [Chain] Updated after guard: {handoff_chain}")

        # Convert to AgentConfig object for create_llm_callback
        target_agent = AgentConfig(**target_agent_dict)

        # 2. Build Relay Prompt (User Message)
        usage_history = self._history_loader.load_chat_history(chat_file)

        # ════════════════════════════════════════════════════════════════
        # PHASE 8.3: TAGGED RELAY CONTEXT (The Relay Envelope)
        # Build structured context instead of raw history dump.
        # This prevents identity confusion and reduces token usage by 92%.
        # ════════════════════════════════════════════════════════════════

        # Get HandoffMetadata from session if available
        handoff_meta = None
        if current_session and hasattr(current_session, 'metadata') and current_session.metadata:
            meta_dict = current_session.metadata.get('handoff_meta')
            if meta_dict:
                handoff_meta = HandoffMetadata.from_dict(meta_dict)
                print(f"📦 [Relay Context] Found handoff metadata: {handoff_meta.source_agent_name} → {target_agent.name}")

        # Build TurnSummary list from chat history
        previous_turns = build_turns_from_chat_history(usage_history)
        print(f"📋 [Relay Context] Built {len(previous_turns)} turn summaries from history")

        # Find original user request (first user message in history)
        original_user_request = "Continue the collaborative task."
        for msg in usage_history:
            if msg.get('role') == 'user' or msg.get('sender') == 'User':
                content = msg.get('content', msg.get('message', ''))
                if isinstance(content, str) and len(content) > 10:
                    original_user_request = content[:500]
                    break

        # Build the Relay Envelope
        relay_envelope = ""
        if handoff_meta:
            builder = RelayContextBuilder(max_turns=5, max_message_chars=500)
            relay_envelope = builder.build_envelope(
                current_agent_id=target_agent.id,
                current_agent_name=target_agent.name,
                handoff_meta=handoff_meta,
                user_request=original_user_request,
                previous_turns=previous_turns[-5:],  # Last 5 turns
            )
            print(f"📨 [Relay Context] Built envelope: {len(relay_envelope)} chars")
        else:
            # Fallback: No metadata available (first agent in chain)
            print(f"⚠️ [Relay Context] No handoff metadata - using fallback context")
            # Create a simple summary for context
            history_summary = "\n".join([
                f"{m.get('role', 'unknown').upper()}: {str(m.get('content', ''))[:200]}..."
                for m in usage_history[-5:]
            ])
            relay_envelope = f"""═══════════════════════════════════════════════════════════════════
[YOUR IDENTITY]
═══════════════════════════════════════════════════════════════════
YOU ARE: {target_agent.name}
This is YOUR turn in a multi-agent relay.
═══════════════════════════════════════════════════════════════════

[RECENT HISTORY]
{history_summary}

[YOUR TASK]
Continue the collaborative task. Add YOUR contribution.
═══════════════════════════════════════════════════════════════════"""

        # Build the relay message with envelope prepended
        relay_message = agent_manager.build_relay_message(
            target_agent_name=target_agent.name,
            history_summary=relay_envelope,  # Use envelope instead of raw history
            original_context=original_context,
            provider=target_agent.provider,
            model_name=target_agent.model,
            target_slug=target_agent.slug
        )

        # 3. Initialize Loop for Target Agent
        session_manager = get_session_manager()

        # Create session tied to target agent
        session = session_manager.get_or_create_session_for_chat(
            chat_file=chat_file,
            project_path=str(self.project_root),
            agent_id=target_agent.id
        )

        # Create Event Queue for streaming
        stream_queue = asyncio.Queue()

        # PHASE 9.5: CRITICAL FIX - Use sync send_event with call_soon_threadsafe
        # LLMBridge runs HTTP calls in ThreadPoolExecutor. An async def send_event
        # cannot be awaited from a sync thread, causing events to buffer until the
        # task completes (the "one big chunk" streaming bug). This pattern matches
        # the working main chat path (line 372).
        main_loop = asyncio.get_running_loop()

        def send_event(event_type: str, data: Dict):
            try:
                main_loop.call_soon_threadsafe(
                    stream_queue.put_nowait,
                    SSEEvent(event=event_type, data=data).to_sse()
                )
            except RuntimeError:
                # Loop closed - request already finishing, swallow silently
                pass

        # Create LLM Callback
        # ════════════════════════════════════════════════════════════════
        # PHASE 8.4: ENVELOPE ENFORCEMENT - NO RAW HISTORY LEAKAGE
        # For relay handoffs, we pass EMPTY chat_history to prevent the
        # new agent from receiving the previous agent's raw response.
        # The relay_envelope (passed as user_message) already contains
        # all the context the agent needs in a structured, attributed format.
        # Passing raw history causes identity contamination (Opus thinks
        # it's Sonnet because it sees Sonnet's full response).
        # ════════════════════════════════════════════════════════════════
        # GHOST-9: Pass chat_file for per-chat WorkingMemory isolation
        llm_callback = await create_llm_callback(
            agent_config=target_agent,
            relay_dir=str(self.relay_dir),
            project_root=self.project_root,
            send_event=send_event,
            chat_history=[],  # EMPTY! Envelope is the sole source of context
            chat_file=chat_file
        )

        # Create Tool Executor
        # CRITICAL FIX (2026-01-07): Must wrap ToolExecutor in async callable!
        # AgentLoop expects a callable function, not a ToolExecutor object.
        # Without this, all tool calls fail: "'ToolExecutor' object is not callable"
        # GHOST-9: Always create per-chat isolated tool executor (don't reuse self._tool_executor)
        # Phase 29: Reuse session's staging area for relay continuations
        _p29_relay_staging = get_durable_staging_area(
            relay_dir=str(self.relay_dir),
            session_id=str(session.session_id),
            project_root=self.project_root,
            checkpoint_manager=_p29_get_ckpt_mgr(str(self.project_root)),
            session_memory=self.session_memory,
        )
        raw_executor = create_tool_executor(str(self.project_root), chat_file=chat_file, staging_area=_p29_relay_staging)

        async def bound_tool_executor(tool_call: ToolCall, message_id: Optional[str] = None) -> ToolResult:
            return await raw_executor.execute(
                tool_call=tool_call,
                message_id=message_id,
                session_id=session.session_id
            )

        loop = create_agent_loop(
            session_id=session.session_id,
            session_manager=self.session_manager,
            session_memory=self.session_memory,
            llm_callback=llm_callback,
            tool_executor=bound_tool_executor,  # Now a callable!
            send_event=send_event,
            project_root=str(self.project_root),  # PHASE 9.7 FIX: Pass project_root for VFS
            feature_flags=self.feature_flags  # Phase 03.01.A
        )

        # PHASE 8.4.7: Reset thought counter for new relay agent
        # Ensures each agent starts fresh (relay uses tick() not start())
        loop._consecutive_thought_count = 0
        print(f"🔄 [Relay] Reset thought counter for new handoff to {target_agent.name}")

        # PHASE 9.5 FIX: Start debug session logging for relay path
        # Previously only _handle_chat_async called start_session(), causing
        # relay-triggered agents (e.g. Opus via handoff) to have no debug logs.
        try:
            relay_debug_logger = get_debug_logger(str(self.relay_dir))
            relay_debug_logger.start_session(
                session_id=str(session.session_id),
                agent_name=target_agent.name,
                model=target_agent.model,
                provider=target_agent.provider
            )
            relay_debug_logger.log_info(f"Relay handoff from {request_data.get('original_context', 'unknown')[:80]}")
        except Exception:
            pass  # Non-fatal

        # INJECT User Message (The Relay Prompt)
        loop._current_context["user_message"] = relay_message

        # 4. Run Loop (Multi-Tick Until Terminal State)
        # MULTI-TICK FIX (2026-01-06): The relay handler must continue ticking
        # until the agent reaches a terminal state. Otherwise, closing text
        # after tool execution is lost ("Twin Peaks" bug).
        try:
            max_ticks = 50
            tick_count = 0

            # Use start() if IDLE, tick() otherwise
            if loop.current_state == AgentState.IDLE:
                tick_task = asyncio.create_task(loop.start(relay_message))
            else:
                tick_task = asyncio.create_task(loop.tick())

            while True:
                # Drain queue while tick runs
                while not tick_task.done():
                    try:
                        event = await asyncio.wait_for(stream_queue.get(), timeout=0.1)
                        yield event
                    except asyncio.TimeoutError:
                        # Keep alive / allow task to progress
                        await asyncio.sleep(0.01)
                        continue

                # Drain remaining events after tick completes
                while not stream_queue.empty():
                    try:
                        yield stream_queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break

                result = tick_task.result()
                tick_count += 1

                # Exit on terminal state (anything but CONTINUE)
                if result != TickResult.CONTINUE:
                    print(f"✅ [Relay] Tick loop complete after {tick_count} ticks (result={result})")
                    break

                # Safety valve - prevent infinite loops
                if tick_count >= max_ticks:
                    print(f"❌ [Relay] Max ticks reached ({max_ticks}). Aborting relay run.")
                    yield SSEEvent("error", {"error": f"Relay exceeded max ticks ({max_ticks})"}).to_sse()
                    return

                # Continue to next tick
                tick_task = asyncio.create_task(loop.tick())

            # 5. Save Response
            updated_session = session_manager.get_session(session.session_id)
            if updated_session:
                full_response = updated_session.last_response

                # [DEBUG PHASE 8.4.6] Trace Identity Theft Bug
                print(f"🕵️ [Relay Trace] Target Agent: {target_agent.id}")
                print(f"🕵️ [Relay Trace] Session ID: {updated_session.session_id}")
                print(f"🕵️ [Relay Trace] Response Source: {'Loop Output' if full_response else 'Fallback?'}")
                if full_response:
                    print(f"🕵️ [Relay Trace] Response Start: {str(full_response)[:50]}...")

                # [FIX 8.4.6] DISABLE FALLBACK - NEVER REUSE STALE DATA
                # When an agent fails to respond, we MUST fail cleanly.
                # Reusing last_tool_result causes Identity Theft (Gemini outputs GPT's response).
                if not full_response:
                    print(f"❌ [Relay] AgentLoop returned no response for {target_agent.id}. Aborting save.")
                    yield SSEEvent("error", {"error": f"Agent '{target_agent.name}' failed to generate response"}).to_sse()
                    return

                if full_response:
                    # METADATA INJECTION: relay_source
                    save_id, save_content = self._persister.save_ai_response_to_chat(
                        chat_file=chat_file,
                        response=full_response,
                        agent_id=target_agent.id,
                        agent_name=target_agent.name,
                        metadata={"relay_source": context_msg_id}
                    )

                    # Stream DONE event if save success
                    if save_id:
                        yield SSEEvent("done", {
                            "status": "success",
                            "agent": target_agent.name,
                            "message_id": save_id, # Return actual ID from save_result
                            # PHASE 8.2: Unified Content-Part Array for Virtual DOM Swap
                            "full_content": save_content,
                            # PHASE 5.20: The Turn Sentinel - Strict Sequential Lock
                            # Frontend must wait for this flag before triggering next agent.
                            # This guarantees persistence has finished.
                            "can_relay": True
                        }).to_sse()

            # PHASE 9.5 FIX: End debug session for relay path
            try:
                relay_debug_logger = get_debug_logger(str(self.relay_dir))
                relay_debug_logger.end_session(result_type="COMPLETE")
            except Exception:
                pass  # Non-fatal

        except Exception as e:
            print(f"❌ [Routes] Relay execution error: {e}")
            # PHASE 9.5: Log relay execution errors
            try:
                debug_logger = get_debug_logger(str(self.relay_dir))
                debug_logger.log_error("RELAY_EXECUTION_ERROR", str(e), fatal=True)
                debug_logger.end_session(result_type="ERROR")
            except:
                pass
            yield SSEEvent("error", {"message": str(e)}).to_sse()

    # ─────────────────────────────────────────────────────────────────────────
    # Helpers
    # ─────────────────────────────────────────────────────────────────────────

    def _scan_for_relay_tag(self, text: str, agent_manager) -> Optional[str]:
        """
        Scans text for relay tags [!slug] while IGNORING tags inside <thought> blocks.
        Implements 'Phase 5.19: Bouncer's Blindfold'.
        """
        import re

        # 1. Blindfold: Strip content within <thought>...</thought> tags
        # Use simple regex for stripping. Note: Nested tags not supported but unlikely here.
        # Use non-greedy match .*? to handle multiple blocks correctly
        blindfolded_text = re.sub(r'<thought>.*?</thought>', '', text, flags=re.DOTALL | re.IGNORECASE)

        # 2. Search for [!slug] in the sanitized text
        pattern = agent_manager.get_relay_regex()
        match = re.search(pattern, blindfolded_text)

        if match:
            return match.group(1)
        return None
