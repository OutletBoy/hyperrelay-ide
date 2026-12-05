"""
Telegram Bridge — SSE Stream Consumer & Chunked Delivery
=========================================================
Consumes SSE events from HyperRelay's /api/agent/v1/chat endpoint
and delivers chunked responses to a Telegram chat via message editing.

Architecture:
    User Text → _handle_text_message() → POST /api/agent/v1/chat (httpx)
                                                ↓
                                          SSE Stream
                                                ↓
                                      TelegramStreamConsumer
                                      ┌─────────────────────┐
                                      │ text_delta → buffer  │
                                      │ flush timer (1.5s)   │→ Edit TG msg / New TG msg
                                      │ thought_delta → fmt  │→ Italic TG message
                                      │ tool_start/end → fmt │→ "🔧 Running: read_file"
                                      │ done → footer        │→ "✅ Done · 2.3s · 1,247 tokens"
                                      │ error → alert        │→ "❌ Error: ..."
                                      └─────────────────────┘

Message Editing Strategy:
    First chunk  → bot.send_message()       → Store message_id
    Subsequent   → bot.edit_message_text()   → Update in-place
    > max_chars  → Start a new message, reset accumulator
    Stream end   → Final edit with completion footer
    Error        → New message with error details

Author: HyperRelay Architect
Phase: Telegram Bridge M2
"""

import asyncio
import html
import json
import logging
import re
import time
from typing import Optional, Any

import httpx

try:
    from httpx_sse import aconnect_sse
    HTTPX_SSE_AVAILABLE = True
except ImportError:
    HTTPX_SSE_AVAILABLE = False

try:
    import telegram
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from telegram.error import BadRequest as TelegramBadRequest
    TELEGRAM_AVAILABLE = True
except ImportError:
    TELEGRAM_AVAILABLE = False

logger = logging.getLogger("telegram_streaming")


# ════════════════════════════════════════════════════════════════════
# HTML Sanitization for Telegram
# ════════════════════════════════════════════════════════════════════

def sanitize_for_telegram(text: str) -> str:
    """
    Escape HTML entities for Telegram HTML parse mode.
    Telegram only allows: <b>, <i>, <u>, <s>, <code>, <pre>, <a>.
    All other < > & must be escaped.
    """
    return html.escape(text, quote=False)


def format_code_blocks(text: str) -> str:
    """
    Convert markdown formatting to Telegram HTML tags.

    Handles: fenced code blocks, inline code, bold, italic,
    strikethrough, links, headers, and bullet lists.

    Applied AFTER sanitization so the tags themselves are not escaped.
    Uses a placeholder strategy to protect code content from further
    markdown transformation passes.
    """
    result = text
    _placeholders: list = []

    def _save(content: str) -> str:
        idx = len(_placeholders)
        _placeholders.append(content)
        return f'\x00PH{idx}\x00'

    # ── Step 1: Fenced code blocks (protect content from further passes) ──
    result = re.sub(
        r'```[a-zA-Z0-9_]*\n(.*?)```',
        lambda m: _save(f'<pre>{m.group(1)}</pre>'),
        result, flags=re.DOTALL,
    )
    result = re.sub(
        r'```(.*?)```',
        lambda m: _save(f'<pre>{m.group(1)}</pre>'),
        result, flags=re.DOTALL,
    )

    # ── Step 2: Inline code (protect content) ──
    result = re.sub(
        r'`([^`\n]+?)`',
        lambda m: _save(f'<code>{m.group(1)}</code>'),
        result,
    )

    # ── Step 3: Bold **text** → <b>text</b> ──
    result = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', result)

    # ── Step 4: Bullet lists at line start (before italic — prevents * items) ──
    result = re.sub(r'^\*\s+', '• ', result, flags=re.MULTILINE)
    result = re.sub(r'^-\s+', '• ', result, flags=re.MULTILINE)

    # ── Step 5: Italic *text* → <i>text</i> (after bold/bullets consumed) ──
    result = re.sub(r'\*([^\*\n]+?)\*', r'<i>\1</i>', result)

    # ── Step 6: Strikethrough ~~text~~ → <s>text</s> ──
    result = re.sub(r'~~(.+?)~~', r'<s>\1</s>', result)

    # ── Step 7: Links [text](url) → <a href="url">text</a> ──
    result = re.sub(
        r'\[([^\]]+?)\]\((https?://[^\)]+?)\)',
        r'<a href="\2">\1</a>',
        result,
    )

    # ── Step 8: Headers # text → <b>text</b> (at start of line) ──
    result = re.sub(r'^#{1,6}\s+(.+)$', r'<b>\1</b>', result, flags=re.MULTILINE)

    # ── Restore protected code content ──
    for idx, content in enumerate(_placeholders):
        result = result.replace(f'\x00PH{idx}\x00', content)

    return result


# ════════════════════════════════════════════════════════════════════
# SSE Connection with Retry
# ════════════════════════════════════════════════════════════════════

MAX_SSE_RETRIES = 3
SSE_RETRY_BACKOFF = [1.0, 2.0, 4.0]  # Seconds between retries
SSE_CONNECT_TIMEOUT = 30.0
SSE_READ_TIMEOUT = 300.0  # 5 minutes for long-running generations


# ════════════════════════════════════════════════════════════════════
# TelegramStreamConsumer
# ════════════════════════════════════════════════════════════════════

class TelegramStreamConsumer:
    """
    Consumes SSE events from /api/agent/v1/chat and delivers
    chunked responses to a Telegram chat via message editing.

    Lifecycle:
        1. send_and_stream() is called from _handle_text_message
        2. Opens httpx SSE connection to HyperRelay
        3. Routes each event type to its handler
        4. Flush timer batches text_delta events into edits
        5. On done/error, performs final edit and cleans up
    """

    MAX_THOUGHT_STORE = 20  # Max thought entries to keep for accordion toggle

    def __init__(
        self,
        chat_id: int,
        bot: Any,  # telegram.Bot instance
        state: Any,  # TelegramBridgeState
        config: dict,
        server_port: int = 8080,
        relay_dir: str = "relay",
        status_msg_id: Optional[int] = None,
        thought_store: Optional[dict] = None,
        bridge_ref: Any = None,
    ):
        self.chat_id = chat_id
        self.bot = bot
        self.state = state
        self.config = config
        self.server_port = server_port
        self.relay_dir = relay_dir
        self._status_msg_id = status_msg_id
        self._thought_store = thought_store if thought_store is not None else {}
        self._bridge_ref = bridge_ref

        # Configurable settings with defaults
        self.chunk_interval_ms: int = config.get('chunk_interval_ms', 1500)
        self.chunk_max_chars: int = config.get('chunk_max_chars', 3000)
        self.show_thoughts: bool = config.get('show_thoughts', True)
        # Derive show_tool_calls from mode: Chat mode has no destructive tools
        self.show_tool_calls: bool = config.get('show_tool_calls', True)

        # --- Internal state for a single stream session ---
        self._text_buffer: str = ""          # Accumulated text (sanitized)
        self._buffer_dirty: bool = False     # Whether buffer has new content since last flush
        self._current_msg_id: Optional[int] = None  # Telegram message_id being edited
        self._current_msg_text: str = ""     # Full text of the current TG message
        self._flush_task: Optional[asyncio.Task] = None
        self._stream_active: bool = False
        self._start_time: float = 0.0
        self._last_edit_text: str = ""       # Prevent MessageNotModified errors

        # Thought tracking (separate message)
        self._thought_msg_id: Optional[int] = None
        self._thought_buffer: str = ""
        self._thought_label: str = "Thinking"
        self._thought_dirty: bool = False
        self._thought_flush_task: Optional[asyncio.Task] = None

        # Tool call tracking (consolidated edit-in-place message)
        self._tool_msg_id: Optional[int] = None
        self._tool_entries: list = []  # [{name, status, icon}]

        # Approval timeout tracking
        self._approval_timeout_task: Optional[asyncio.Task] = None

        # Handoff tracking
        self._previous_agent_name: str = ""
        self._show_agent_label: bool = False
        self._agent_start_time: float = 0.0

        # Terminal-event guard: prevent duplicate Done footer / Control Panel
        self._done_sent: bool = False

    # ════════════════════════════════════════════════════════════════
    # Main Entry Point
    # ════════════════════════════════════════════════════════════════

    async def send_and_stream(
        self,
        user_text: str,
        chat_file: str,
        agent_id: str,
        mode: str,
        image_attachments: list = None,
    ) -> None:
        """
        POST the message to HyperRelay and consume the SSE response stream.
        This is the main entry point called from _handle_text_message and
        _handle_photo_message.

        Args:
            image_attachments: Optional list of lightweight attachment dicts
                (path + mime only, NO base64 data — the LLM bridge reads
                from disk via the path saved by /api/send).
        """
        if not HTTPX_SSE_AVAILABLE:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text="❌ <b>Error:</b> <code>httpx-sse</code> is not installed.\n"
                     "Run: <code>pip install httpx-sse</code>",
                parse_mode="HTML",
            )
            return

        self._stream_active = True
        self._start_time = time.time()
        self._agent_start_time = time.time()
        self._reset_buffers()
        print(f"🔍 [TG-DIAG] send_and_stream ENTERED for agent={agent_id}, chat={chat_file}, mode={mode}")

        # Status message (receipt/thinking) is kept separate from the response.
        # Response starts as a fresh send_message; status msg is cleaned up after.

        # Initialize IDE-visible streaming buffer
        self.state.streaming_text = ""
        self.state.streaming_agent = agent_id

        # Initialize handoff chain with the first agent
        with self.state._lock:
            self.state._active_handoff_chain = [agent_id]

        # Build the request payload matching AgentRequest expectations
        payload = {
            "message": user_text,
            "chat": chat_file,
            "agent_id": agent_id,
            "interaction_mode": mode,
            "auto_approve": self.config.get('auto_approve_in_auto_mode', True) and mode == 'auto',
            "relayEnabled": self.state.relay_enabled,
        }

        # Phase 36: Include lightweight attachment references for image messages.
        # The LLM bridge resolves files from disk using the path field — sending
        # only path+mime keeps the SSE POST payload small (~200 bytes vs ~322KB).
        if image_attachments:
            payload["image_attachments"] = image_attachments

        base_url = f"http://localhost:{self.server_port}"

        # Send "typing" indicator
        await self._send_typing_indicator()

        last_error = None
        for attempt in range(MAX_SSE_RETRIES):
            try:
                await self._consume_sse_stream(base_url, payload)
                last_error = None
                break  # Success — no retry needed
            except (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError) as e:
                last_error = e
                if attempt < MAX_SSE_RETRIES - 1:
                    wait = SSE_RETRY_BACKOFF[attempt]
                    logger.warning(
                        f"[Telegram SSE] Connection failed (attempt {attempt + 1}/"
                        f"{MAX_SSE_RETRIES}), retrying in {wait}s: {e}"
                    )
                    await asyncio.sleep(wait)
                else:
                    logger.error(f"[Telegram SSE] All {MAX_SSE_RETRIES} attempts failed: {e}")
            except Exception as e:
                last_error = e
                logger.error(f"[Telegram SSE] Unexpected error: {e}")
                break  # Don't retry on unexpected errors

        if last_error is not None:
            print(f"❌ [TG-DIAG] send_and_stream FAILED: {last_error}")
            await self._send_error(f"Connection failed: {last_error}")
        else:
            print(f"✅ [TG-DIAG] send_and_stream completed normally")

        # Cleanup
        self._cancel_flush_tasks()
        self._stream_active = False

    # ════════════════════════════════════════════════════════════════
    # SSE Stream Consumer
    # ════════════════════════════════════════════════════════════════

    async def _consume_sse_stream(self, base_url: str, payload: dict) -> None:
        """Open SSE connection and route events to handlers."""
        timeout = httpx.Timeout(
            connect=SSE_CONNECT_TIMEOUT,
            read=SSE_READ_TIMEOUT,
            write=30.0,
            pool=30.0,
        )
        print(f"🔍 [TG-DIAG] _consume_sse_stream connecting to {base_url}/api/agent/v1/chat")
        _diag_event_count = 0

        async with httpx.AsyncClient(timeout=timeout) as client:
            async with aconnect_sse(
                client, "POST", f"{base_url}/api/agent/v1/chat",
                json=payload,
                headers={"Accept": "text/event-stream"},
            ) as event_source:
                print(f"🔍 [TG-DIAG] SSE connection established (status={event_source.response.status_code})")

                # Guard: Non-200 responses mean the server rejected the request
                # (e.g., 400 'No valid agent/API key', 403 'Agentic Core disabled').
                # aconnect_sse does NOT throw on non-200 — it silently yields
                # zero events, causing the consumer to complete with nothing shown.
                if event_source.response.status_code != 200:
                    error_body = ""
                    try:
                        # Try to read the error body for diagnostics
                        raw = await event_source.response.aread()
                        error_body = raw.decode('utf-8', errors='replace')[:500]
                    except Exception:
                        pass
                    raise Exception(
                        f"Server returned HTTP {event_source.response.status_code}: {error_body or 'unknown error'}"
                    )

                async for sse in event_source.aiter_sse():
                    if not self._stream_active:
                        break  # /stop was called or previous event was terminal

                    event_type = sse.event
                    _diag_event_count += 1
                    try:
                        data = json.loads(sse.data) if sse.data else {}
                    except json.JSONDecodeError:
                        data = {"raw": sse.data}

                    if _diag_event_count <= 5 or event_type in ('done', 'error'):
                        print(f"🔍 [TG-DIAG] SSE event #{_diag_event_count}: {event_type} (keys={list(data.keys()) if isinstance(data, dict) else '?'})")

                    try:
                        await self._route_event(event_type, data)
                    except Exception as route_err:
                        # CRITICAL: Never let a handler exception kill the SSE loop.
                        # If a handler fails (e.g., Telegram API error during thought
                        # editing), we log and continue — the stream must survive
                        # until the backend sends a genuine 'done' or 'error' event.
                        logger.warning(
                            f"[Telegram SSE] Handler error for '{event_type}': {route_err}"
                        )

                    # Break immediately after terminal events so we don't
                    # block on __anext__() waiting for the server to close
                    # the SSE connection (which can take up to READ_TIMEOUT).
                    if not self._stream_active:
                        break

                # Guard: If the SSE loop completed without receiving any events,
                # the server likely returned a non-SSE response body despite 200
                # status, or the connection was reset before any data arrived.
                if _diag_event_count == 0:
                    print(f"⚠️ [TG-DIAG] SSE stream ended with 0 events received")
                    raise Exception("No SSE events received from server — stream was empty")
                else:
                    print(f"🔍 [TG-DIAG] SSE stream ended after {_diag_event_count} events")

    async def _route_event(self, event_type: str, data: dict) -> None:
        """Route an SSE event to the appropriate handler."""
        # --- Text content ---
        if event_type in ('text_delta', 'delta'):
            await self._on_text_delta(data)

        # --- Thoughts ---
        elif event_type == 'thought_start':
            await self._on_thought_start(data)
        elif event_type == 'thought_delta':
            await self._on_thought_delta(data)
        elif event_type == 'thought_end':
            await self._on_thought_end(data)

        # --- Tool calls ---
        elif event_type == 'tool_start':
            await self._on_tool_start(data)
        elif event_type == 'tool_end':
            await self._on_tool_end(data)
        elif event_type == 'tool_result':
            await self._on_tool_result(data)

        # --- Lifecycle ---
        elif event_type == 'start':
            session_id = data.get('session_id')
            if session_id:
                self.state.active_session_id = session_id
                # Store on bridge for staging accept/reject callbacks
                if self._bridge_ref is not None:
                    self._bridge_ref._last_session_id = session_id
            # Update receipt message to thinking indicator (separate from response)
            if self._status_msg_id:
                agent = sanitize_for_telegram(
                    self.state.streaming_agent or 'AI'
                )
                thinking_text = f"🤔 <b>{agent}</b> is thinking..."
                try:
                    await self.bot.edit_message_text(
                        chat_id=self.chat_id,
                        message_id=self._status_msg_id,
                        text=thinking_text,
                        parse_mode="HTML",
                    )
                except Exception:
                    pass  # Non-critical

        elif event_type == 'agent_change':
            await self._on_agent_change(data)

        elif event_type == 'approval_required':
            await self._on_approval_required(data)

        elif event_type == 'done':
            await self._on_done(data)

        elif event_type == 'error':
            await self._on_error(data)

        elif event_type == 'agent_done':
            await self._on_agent_done(data)

        # --- Staging ---
        elif event_type == 'staging_flush':
            await self._on_staging_flush(data)

        # --- T1.5: Compaction Pipeline ---
        elif event_type == 'checkpoint_start':
            await self._on_checkpoint_status(data, '📦 Summarizing context...')
        elif event_type == 'checkpoint_stage':
            stage_msgs = {
                'memory_flush': '💾 Persisting important context...',
                'sre_manifest': '📝 Generating context summary...',
            }
            msg = stage_msgs.get(data.get('stage', ''), data.get('message', '⏳ Compacting...'))
            await self._on_checkpoint_status(data, msg)
        elif event_type == 'checkpoint_complete':
            saved = data.get('tokens_saved', 0)
            msg = f'✅ Context compacted — saved {saved:,} tokens' if saved else '✅ Context compacted'
            await self._on_checkpoint_status(data, msg)

    # ════════════════════════════════════════════════════════════════
    # Event Handlers
    # ════════════════════════════════════════════════════════════════

    async def _on_text_delta(self, data: dict) -> None:
        """Accumulate text content and schedule a flush.

        Includes thought-tag boundary detection: when <thought>...</thought>
        blocks appear in the text stream (some providers embed raw thought
        XML in text_delta events), the thought content is stripped and used
        as a text-split boundary.  This ensures text segments separated by
        thoughts appear as separate Telegram messages, matching IDE order.
        """
        chunk = data.get('text', data.get('chunk', ''))
        if not chunk:
            return

        # Feed raw text to bridge state for IDE live-spectating
        self.state.append_streaming_text(chunk)

        # Filter thought XML from the raw text stream
        segments = self._filter_thought_from_text(chunk)

        for action, text in segments:
            if action == 'text' and text:
                sanitized = sanitize_for_telegram(text)
                self._text_buffer += sanitized
                self._buffer_dirty = True
            elif action == 'split':
                # Thought boundary detected — flush and finalize current
                # text message so the next segment starts a FRESH message
                if self._text_buffer.strip():
                    if self._flush_task and not self._flush_task.done():
                        self._flush_task.cancel()
                        self._flush_task = None
                    await self._flush_text_buffer()
                    self._current_msg_id = None
                    self._current_msg_text = ""
                    self._last_edit_text = ""
                    self._text_buffer = ""
                    self._buffer_dirty = False

        # Schedule flush if we have dirty content
        if self._buffer_dirty:
            if self._flush_task is None or self._flush_task.done():
                self._flush_task = asyncio.create_task(self._flush_timer())

    def _filter_thought_from_text(self, chunk: str) -> list:
        """Filter <thought>...</thought> blocks from the raw text stream.

        Returns a list of (action, text) tuples:
          ('text', content)  — clean text to add to the buffer
          ('split', '')      — thought boundary; flush & split here

        State tracked across calls:
          self._in_thought_text  — True while inside a thought block
          self._tag_partial      — buffered partial tag at chunk boundary
        """
        result = []

        # Prepend any buffered partial tag from the previous chunk
        if self._tag_partial:
            chunk = self._tag_partial + chunk
            self._tag_partial = ""

        pos = 0
        while pos < len(chunk):
            if self._in_thought_text:
                # ── Inside thought block: scan for </thought> ──
                end_idx = chunk.find('</thought>', pos)
                if end_idx != -1:
                    self._in_thought_text = False
                    pos = end_idx + len('</thought>')
                    # Emit split so text before & after thought are separate msgs
                    result.append(('split', ''))
                else:
                    # Closing tag might be split across chunks — buffer tail
                    tail_start = max(pos, len(chunk) - 10)
                    tail = chunk[tail_start:]
                    for k in range(len(tail), 0, -1):
                        if '</thought>'.startswith(tail[-k:]):
                            self._tag_partial = tail[-k:]
                            break
                    break  # Discard thought content, wait for next chunk
            else:
                # ── Outside thought: scan for <thought ──
                start_idx = chunk.find('<thought', pos)
                if start_idx != -1:
                    # Emit text before the tag
                    if start_idx > pos:
                        result.append(('text', chunk[pos:start_idx]))
                    # Find end of opening tag (the '>')
                    tag_close = chunk.find('>', start_idx)
                    if tag_close != -1:
                        self._in_thought_text = True
                        pos = tag_close + 1
                    else:
                        # Incomplete opening tag — buffer for next chunk
                        self._tag_partial = chunk[start_idx:]
                        break
                else:
                    # No thought tag — check for partial '<' near end
                    remaining = chunk[pos:]
                    last_lt = remaining.rfind('<')
                    if last_lt != -1 and last_lt > len(remaining) - 12:
                        candidate = remaining[last_lt:]
                        if ('<thought'.startswith(candidate)
                                or '</thought>'.startswith(candidate)):
                            if last_lt > 0:
                                result.append(('text', remaining[:last_lt]))
                            self._tag_partial = candidate
                            break
                    # No tag — emit all remaining text
                    if remaining:
                        result.append(('text', remaining))
                    break

        return result

    async def _flush_timer(self) -> None:
        """Wait for the chunk interval, then flush the buffer to Telegram."""
        await asyncio.sleep(self.chunk_interval_ms / 1000.0)
        if self._buffer_dirty:
            await self._flush_text_buffer()

    async def _flush_text_buffer(self) -> None:
        """Send or edit the Telegram message with accumulated text.

        Split logic operates entirely in raw-buffer space so the
        threshold check and slice point are in the same coordinate
        system.  Formatting (```, `) → <pre>/<code>) is applied
        *after* splitting to avoid length-mismatch between the
        formatted display_text and the raw self._text_buffer.
        """
        if not self._text_buffer:
            return

        self._buffer_dirty = False

        # Check if we need to start a new message (raw buffer exceeds max chars)
        if self._current_msg_id and len(self._text_buffer) > self.chunk_max_chars:
            # Find a clean break point (paragraph > line > sentence > word)
            split_at = self._find_split_point(self._text_buffer, self.chunk_max_chars)
            send_raw = self._text_buffer[:split_at]
            overflow = self._text_buffer[split_at:]

            # Format and finalize current message with what fits
            await self._edit_or_send(format_code_blocks(send_raw))

            # Start fresh message with overflow
            self._current_msg_id = None
            self._current_msg_text = ""
            self._last_edit_text = ""
            self._text_buffer = overflow
            if overflow:
                await self._flush_text_buffer()
            return

        # Normal case: format full buffer and send/edit
        await self._edit_or_send(format_code_blocks(self._text_buffer))

    @staticmethod
    def _find_split_point(text: str, max_chars: int) -> int:
        """Find the best split point near max_chars respecting text boundaries.

        Priority: paragraph break > line break > sentence end > word break.
        Searches backwards from max_chars within a 500-char window to find
        a clean break point, avoiding mid-word truncation.
        """
        if len(text) <= max_chars:
            return len(text)

        search_start = max(0, max_chars - 500)
        search_region = text[search_start:max_chars]

        # Priority 1: Paragraph break (\n\n)
        idx = search_region.rfind('\n\n')
        if idx != -1:
            return search_start + idx + 2

        # Priority 2: Line break (\n)
        idx = search_region.rfind('\n')
        if idx != -1:
            return search_start + idx + 1

        # Priority 3: Sentence end (. ? !)
        for pattern in ['. ', '.\n', '? ', '?\n', '! ', '!\n']:
            idx = search_region.rfind(pattern)
            if idx != -1:
                return search_start + idx + len(pattern)

        # Priority 4: Word break (space)
        idx = search_region.rfind(' ')
        if idx != -1:
            return search_start + idx + 1

        # Fallback: hard cut at max_chars
        return max_chars

    async def _edit_or_send(self, text: str) -> None:
        """Edit existing message or send a new one."""
        if not text.strip():
            return

        # Telegram has a 4096-char limit per message
        if len(text) > 4096:
            text = text[:4090] + "\n..."

        if self._current_msg_id:
            # Edit existing message — guard against MessageNotModified
            if text == self._last_edit_text:
                return  # Skip identical edit
            try:
                await self.bot.edit_message_text(
                    chat_id=self.chat_id,
                    message_id=self._current_msg_id,
                    text=text,
                    parse_mode="HTML",
                )
                self._last_edit_text = text
            except Exception as e:
                err_str = str(e).lower()
                if "message is not modified" in err_str:
                    pass  # Expected — Telegram rejects identical edits
                elif "message to edit not found" in err_str:
                    # Message was deleted — send a new one
                    self._current_msg_id = None
                    await self._edit_or_send(text)
                elif "parse entities" in err_str or "can't parse" in err_str:
                    # HTML parse error — retry edit without parse_mode
                    try:
                        await self.bot.edit_message_text(
                            chat_id=self.chat_id,
                            message_id=self._current_msg_id,
                            text=html.unescape(text),
                        )
                        self._last_edit_text = text
                    except Exception:
                        # Edit unrecoverable — send as a new message
                        logger.warning("[Telegram] Fallback edit failed, sending new message")
                        self._current_msg_id = None
                        await self._edit_or_send(text)
                else:
                    # Other edit error — send as a new message
                    logger.warning(f"[Telegram] Edit failed ({e}), sending new message")
                    self._current_msg_id = None
                    await self._edit_or_send(text)
        else:
            # Send new message
            try:
                msg = await self.bot.send_message(
                    chat_id=self.chat_id,
                    text=text,
                    parse_mode="HTML",
                )
                self._current_msg_id = msg.message_id
                self._current_msg_text = text
                self._last_edit_text = text
                await self._delete_status_message()
            except Exception as e:
                logger.error(f"[Telegram] Send failed: {e}")
                # Fallback: try without HTML parsing
                try:
                    msg = await self.bot.send_message(
                        chat_id=self.chat_id,
                        text=html.unescape(text),
                    )
                    self._current_msg_id = msg.message_id
                    self._current_msg_text = text
                    self._last_edit_text = text
                    await self._delete_status_message()
                except Exception as e2:
                    logger.error(f"[Telegram] Fallback send also failed: {e2}")

    async def _delete_status_message(self) -> None:
        """Delete the receipt/thinking notification once the response message exists."""
        if not self._status_msg_id:
            return
        try:
            await self.bot.delete_message(
                chat_id=self.chat_id,
                message_id=self._status_msg_id,
            )
        except Exception:
            pass  # Best-effort cleanup
        self._status_msg_id = None

    # --- Thoughts ---

    async def _on_thought_start(self, data: dict) -> None:
        """Start accumulating thought content.

        Resets _thought_msg_id so each thought cycle gets its own
        Telegram message with its own accordion toggle button.
        This is critical for multi-thought responses where the model
        thinks, writes text, then thinks again.

        ORDERING FIX: Flush any pending text buffer FIRST so text
        appears before the thought in Telegram chat, matching IDE order.
        """
        if not self.show_thoughts:
            return

        # Flush pending text so it appears BEFORE this thought (correct ordering)
        if self._buffer_dirty:
            if self._flush_task and not self._flush_task.done():
                self._flush_task.cancel()
                self._flush_task = None
            await self._flush_text_buffer()

        # ORDERING: Finalize the current text message so any new text_deltas
        # after this thought create a FRESH message AFTER it in the chat.
        # Without this, new text would edit the old message (before the thought).
        self._current_msg_id = None
        self._current_msg_text = ""
        self._last_edit_text = ""
        self._text_buffer = ""
        self._buffer_dirty = False

        # Reset tool state so tools after this thought get their own message
        self._tool_msg_id = None
        self._tool_entries = []

        self._thought_dirty = False
        self._thought_label = data.get('thinking_label', 'Thinking')
        self._thought_buffer = ""
        self._thought_msg_id = None  # Each thought cycle gets its own message
        self._thought_start_time = asyncio.get_event_loop().time()

    async def _on_thought_delta(self, data: dict) -> None:
        """Accumulate thought content (tracked for length, not displayed)."""
        if not self.show_thoughts:
            return
        chunk = data.get('chunk', data.get('text', ''))
        if not chunk:
            return
        self._thought_buffer += chunk  # Track length only, never displayed
        self._thought_dirty = True

        if self._thought_flush_task is None or self._thought_flush_task.done():
            self._thought_flush_task = asyncio.create_task(self._thought_flush_timer())

    async def _thought_flush_timer(self) -> None:
        """Flush thought buffer on a timer."""
        await asyncio.sleep(self.chunk_interval_ms / 1000.0)
        if self._thought_dirty:
            await self._flush_thought_buffer()

    async def _flush_thought_buffer(self) -> None:
        """Send or edit the thought indicator (compact single-line, no body content)."""
        self._thought_dirty = False

        label = sanitize_for_telegram(getattr(self, '_thought_label', 'Thinking'))
        elapsed = asyncio.get_event_loop().time() - getattr(self, '_thought_start_time', 0)
        if elapsed >= 1.0:
            display = f"💭 <i>{label}... ({elapsed:.0f}s)</i>"
        else:
            display = f"💭 <i>{label}...</i>"

        if self._thought_msg_id:
            try:
                await self.bot.edit_message_text(
                    chat_id=self.chat_id,
                    message_id=self._thought_msg_id,
                    text=display,
                    parse_mode="HTML",
                )
            except Exception as e:
                err_str = str(e).lower()
                if "message is not modified" in err_str:
                    pass
                else:
                    logger.warning(f"[Telegram] Thought edit failed: {e}")
        else:
            try:
                msg = await self.bot.send_message(
                    chat_id=self.chat_id,
                    text=display,
                    parse_mode="HTML",
                )
                self._thought_msg_id = msg.message_id
            except Exception as e:
                logger.warning(f"[Telegram] Thought send failed: {e}")

    async def _on_thought_end(self, data: dict) -> None:
        """Finalize thought message with accordion toggle button.

        Stores the thought content in _thought_store (shared with bridge)
        and adds an inline 'Show thoughts' button so the user can
        expand/collapse the thought content after streaming ends.

        CRITICAL: Cancel pending flush task FIRST to prevent the timer
        from firing after finalization and overwriting the button.
        """
        if not self.show_thoughts:
            return

        # Cancel pending flush timer — prevents it from overwriting the finalized state
        if self._thought_flush_task and not self._thought_flush_task.done():
            self._thought_flush_task.cancel()
            self._thought_flush_task = None

        # Flush any remaining dirty content to ensure _thought_msg_id is set
        if self._thought_dirty and not self._thought_msg_id:
            await self._flush_thought_buffer()

        duration_ms = data.get('duration_ms')
        duration_s = (duration_ms / 1000.0) if duration_ms else (data.get('duration') or 0)
        if not duration_s:
            # Fallback: compute from our own timer
            duration_s = asyncio.get_event_loop().time() - getattr(self, '_thought_start_time', 0)

        label = sanitize_for_telegram(getattr(self, '_thought_label', 'Thinking'))
        thought_content = self._thought_buffer.strip()
        content_len = len(thought_content)
        final_text = f"💭 <i>{label} ({duration_s:.1f}s)</i>"
        if content_len > 0:
            final_text += f"  · {content_len:,} chars"

        # Build inline keyboard with Show button (only if there's content)
        reply_markup = None
        msg_id = self._thought_msg_id

        if self._thought_msg_id:
            if content_len > 0:
                reply_markup = InlineKeyboardMarkup([
                    [InlineKeyboardButton("▶ Show thoughts", callback_data=f"thought:s:{self._thought_msg_id}")]
                ])
            try:
                await self.bot.edit_message_text(
                    chat_id=self.chat_id,
                    message_id=self._thought_msg_id,
                    text=final_text,
                    parse_mode="HTML",
                    reply_markup=reply_markup,
                )
            except Exception as e:
                if "message is not modified" not in str(e).lower():
                    logger.warning(f"[Telegram] Thought end edit failed: {e}")
        else:
            # Never got a message out during streaming — send the summary now
            if content_len > 0:
                # We don't know the msg_id yet, so send first, then store
                pass  # reply_markup set after send
            try:
                msg = await self.bot.send_message(
                    chat_id=self.chat_id,
                    text=final_text,
                    parse_mode="HTML",
                )
                self._thought_msg_id = msg.message_id
                msg_id = msg.message_id
                # Now add the button if there's content
                if content_len > 0:
                    reply_markup = InlineKeyboardMarkup([
                        [InlineKeyboardButton("▶ Show thoughts", callback_data=f"thought:s:{msg_id}")]
                    ])
                    try:
                        await self.bot.edit_message_text(
                            chat_id=self.chat_id,
                            message_id=msg_id,
                            text=final_text,
                            parse_mode="HTML",
                            reply_markup=reply_markup,
                        )
                    except Exception:
                        pass  # Best-effort
            except Exception as e:
                logger.warning(f"[Telegram] Thought end send failed: {e}")

        # Store thought content for accordion toggle (keyed by msg_id)
        if self._thought_msg_id and content_len > 0:
            # FIFO eviction if store is full
            while len(self._thought_store) >= self.MAX_THOUGHT_STORE:
                oldest_key = next(iter(self._thought_store))
                del self._thought_store[oldest_key]

            self._thought_store[self._thought_msg_id] = {
                "label": getattr(self, '_thought_label', 'Thinking'),
                "duration_s": duration_s,
                "content": thought_content,
            }

    # --- Tool Calls ---

    async def _on_tool_start(self, data: dict) -> None:
        """Display tool execution start (consolidated edit-in-place).

        ORDERING FIX: Flush pending text buffer before tool card
        so text content appears before the tool in correct order.
        """
        if not self.show_tool_calls:
            return

        # Flush pending text so it appears BEFORE this tool card (correct ordering)
        if self._buffer_dirty:
            if self._flush_task and not self._flush_task.done():
                self._flush_task.cancel()
                self._flush_task = None
            await self._flush_text_buffer()

        # ORDERING: Finalize the current text message so any new text_deltas
        # after this tool create a FRESH message AFTER it in the chat.
        self._current_msg_id = None
        self._current_msg_text = ""
        self._last_edit_text = ""
        self._text_buffer = ""
        self._buffer_dirty = False

        tool_name = data.get('tool', data.get('name', 'unknown'))
        self._tool_entries.append({"name": tool_name, "status": "running", "icon": "⏳"})
        await self._flush_tool_status()

    async def _on_tool_end(self, data: dict) -> None:
        """Update tool status to completed/failed (consolidated edit-in-place)."""
        if not self.show_tool_calls:
            return
        tool_name = data.get('tool', data.get('name', 'unknown'))
        is_error = data.get('is_error', False)

        # Find and update the matching running entry (last match)
        for entry in reversed(self._tool_entries):
            if entry["name"] == tool_name and entry["status"] == "running":
                entry["status"] = "error" if is_error else "done"
                entry["icon"] = "❌" if is_error else "✅"
                break
        else:
            # Tool end without a matching start — append as completed
            icon = "❌" if is_error else "✅"
            self._tool_entries.append({"name": tool_name, "status": "done", "icon": icon})

        await self._flush_tool_status()

    async def _on_tool_result(self, data: dict) -> None:
        """Handle tool_result events — detect image artifacts and send as photos.

        When the LLM generates an image (e.g., via generate_image tool),
        the tool_result event contains artifact paths. We detect image files
        and send them as Telegram photos so the user sees them inline.
        """
        artifacts = data.get('artifacts', [])
        staged_filepath = data.get('staged_filepath', '')

        # Check for image artifacts
        IMAGE_EXTS = ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp')
        image_paths = []

        for artifact in (artifacts if isinstance(artifacts, list) else []):
            if isinstance(artifact, str) and artifact.strip():
                lower = artifact.strip().lower()
                if any(lower.endswith(ext) for ext in IMAGE_EXTS):
                    image_paths.append(artifact.strip())

        # Also check staged_filepath for image files
        if staged_filepath and isinstance(staged_filepath, str):
            lower = staged_filepath.strip().lower()
            if any(lower.endswith(ext) for ext in IMAGE_EXTS):
                if staged_filepath.strip() not in image_paths:
                    image_paths.append(staged_filepath.strip())

        if not image_paths:
            return

        # Send each image as a Telegram photo
        import os
        for img_path in image_paths:
            try:
                # Resolve to absolute path via project root
                # Try /project/ URL path first (same as IDE), then absolute
                full_path = None

                # Try as relative to project root
                import httpx as _httpx
                url = f"http://localhost:{self.server_port}/project/{img_path}"
                async with _httpx.AsyncClient(timeout=_httpx.Timeout(10.0)) as client:
                    resp = await client.get(url)
                    if resp.status_code == 200 and resp.headers.get('content-type', '').startswith('image/'):
                        # Send the image bytes directly
                        from io import BytesIO
                        photo_bytes = BytesIO(resp.content)
                        photo_bytes.name = os.path.basename(img_path)
                        safe_path = sanitize_for_telegram(img_path)

                        await self.bot.send_photo(
                            chat_id=self.chat_id,
                            photo=photo_bytes,
                            caption=f"🎨 <code>{safe_path}</code>",
                            parse_mode="HTML",
                        )
                        logger.info(f"[Telegram] Sent generated image: {img_path}")
                    else:
                        logger.warning(f"[Telegram] Image not found or invalid: {img_path} (status={resp.status_code})")
            except Exception as e:
                logger.warning(f"[Telegram] Failed to send image {img_path}: {e}")

    async def _flush_tool_status(self) -> None:
        """Build and send/edit the consolidated tool status message."""
        if not self._tool_entries:
            return
        lines = ["🔧 <b>Tools</b>"]
        for entry in self._tool_entries:
            safe_name = sanitize_for_telegram(entry["name"])
            lines.append(f"  {entry['icon']} <code>{safe_name}</code>")
        text = "\n".join(lines)
        if len(text) > 4096:
            text = text[:4090] + "\n..."

        if self._tool_msg_id:
            try:
                await self.bot.edit_message_text(
                    chat_id=self.chat_id,
                    message_id=self._tool_msg_id,
                    text=text,
                    parse_mode="HTML",
                )
            except Exception as e:
                if "message is not modified" not in str(e).lower():
                    logger.warning(f"[Telegram] Tool status edit failed: {e}")
        else:
            try:
                msg = await self.bot.send_message(
                    chat_id=self.chat_id,
                    text=text,
                    parse_mode="HTML",
                )
                self._tool_msg_id = msg.message_id
            except Exception as e:
                logger.warning(f"[Telegram] Tool status send failed: {e}")

    # --- Agent Change ---

    async def _on_agent_change(self, data: dict) -> None:
        """Display rich agent handoff notification.

        Critical: flush the previous agent's text buffer and start a
        fresh Telegram message so responses from different agents don't
        get concatenated into one mangled message.
        """
        # Flush any remaining text from the previous agent
        self._cancel_flush_tasks()
        if self._text_buffer:
            await self._flush_text_buffer()

        # Reset buffer state so the next agent starts a clean message
        self._current_msg_id = None
        self._current_msg_text = ""
        self._last_edit_text = ""
        self._text_buffer = ""
        self._buffer_dirty = False

        # Also reset thought and tool state for the new agent
        self._thought_msg_id = None
        self._thought_buffer = ""
        self._thought_dirty = False
        self._tool_msg_id = None
        self._tool_entries = []

        new_agent = data.get('agent_name', data.get('agent_slug', 'unknown'))
        prev_agent = data.get('previous_agent', self._previous_agent_name or 'unknown')
        safe_new = sanitize_for_telegram(new_agent)
        safe_prev = sanitize_for_telegram(prev_agent)

        # Track previous agent for future handoffs and per-agent duration
        self._previous_agent_name = new_agent
        self._agent_start_time = time.time()

        # Update bridge state for IDE spectator
        self.state.streaming_agent = new_agent

        # Add new agent to handoff chain
        with self.state._lock:
            if new_agent not in self.state._active_handoff_chain:
                self.state._active_handoff_chain.append(new_agent)
            chain = list(self.state._active_handoff_chain)

        # --- Build rich handoff notification ---
        chain_step = len(chain)
        parts = [
            f"🔄 <b>Handoff: {safe_prev} → {safe_new}</b>",
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        ]

        # Try to read handoff memo from filesystem
        memo_text = self._read_handoff_memo()
        if memo_text:
            truncated = memo_text[:200]
            if len(memo_text) > 200:
                truncated += "..."
            parts.append(f"📋 Memo: <i>{sanitize_for_telegram(truncated)}</i>")

        # Chain breadcrumb
        if chain_step > 1:
            chain_display = " → ".join(sanitize_for_telegram(a) for a in chain)
            parts.append(f"🔗 Chain: {chain_display} (step {chain_step})")

        text = "\n".join(parts)

        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=text,
                parse_mode="HTML",
            )
        except Exception as e:
            logger.warning(f"[Telegram] Agent change message failed: {e}")

        # Set flag so the next agent's first message gets a label prefix
        if chain_step > 1:
            self._show_agent_label = True
            self._text_buffer = f"🤖 <b>{safe_new}</b>:\n"
            self._buffer_dirty = True

    def _read_handoff_memo(self) -> str:
        """Try to read relay/handoff_memo.md from filesystem. Returns empty if not found."""
        try:
            from pathlib import Path
            memo_path = Path(self.relay_dir) / "handoff_memo.md"
            if memo_path.exists():
                return memo_path.read_text(encoding='utf-8').strip()
        except Exception:
            pass
        return ""

    async def _on_agent_done(self, data: dict) -> None:
        """Per-agent completion notice when in a relay chain."""
        with self.state._lock:
            chain_len = len(self.state._active_handoff_chain)

        # Only show for relay chains (> 1 agent)
        if chain_len <= 1:
            return

        agent_name = data.get('agent', 'unknown')
        safe_name = sanitize_for_telegram(agent_name)
        handoff_to = data.get('handoff_to', '')

        # Compute per-agent duration
        if self._agent_start_time > 0:
            duration_s = time.time() - self._agent_start_time
        else:
            duration_s = 0.0

        text = f"✅ <b>{safe_name}</b> finished ({duration_s:.1f}s)"
        if handoff_to:
            text += " — Passing to next agent..."

        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=text,
                parse_mode="HTML",
            )
        except Exception as e:
            logger.warning(f"[Telegram] Agent done message failed: {e}")

    # --- Approval Required (Inline Keyboard) ---

    async def _on_approval_required(self, data: dict) -> None:
        """Display approval request with inline approve/reject buttons.

        Auto-approve mode: sends a notification instead of buttons.
        If a previous approval is still pending, auto-rejects it first.
        Starts a 295-second timeout that auto-rejects if no response.
        """
        tool_name = data.get('tool', 'unknown')
        safe_name = sanitize_for_telegram(tool_name)
        message = data.get('message', '')
        safe_message = sanitize_for_telegram(message)
        session_id = data.get('session_id', self.state.active_session_id or '')

        # --- Auto-approve in Auto mode ---
        is_auto = (
            self.config.get('auto_approve_in_auto_mode', True)
            and self.state.interaction_mode == 'auto'
        )
        if is_auto:
            try:
                await self.bot.send_message(
                    chat_id=self.chat_id,
                    text=f"⚡ <b>Auto-approved</b>: <code>{safe_name}</code>",
                    parse_mode="HTML",
                )
            except Exception as e:
                logger.warning(f"[Telegram] Auto-approve notification failed: {e}")
            return

        # --- Auto-reject old pending approval if one exists ---
        await self._reject_stale_approval("Superseded by new tool approval request")

        # --- Build params summary (truncated) ---
        params = data.get('params', {})
        param_lines = ""
        if isinstance(params, dict):
            for key, val in list(params.items())[:3]:
                val_str = str(val)
                if len(val_str) > 80:
                    val_str = val_str[:77] + "..."
                param_lines += f"📎 <code>{sanitize_for_telegram(key)}</code>: {sanitize_for_telegram(val_str)}\n"

        # --- Send approval message with inline keyboard ---
        text = (
            f"⚠️ <b>Approval Required</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🔧 Tool: <code>{safe_name}</code>\n"
            f"{param_lines}"
            f"📋 {safe_message}"
        )
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ Approve", callback_data="approve:yes"),
                InlineKeyboardButton("❌ Reject", callback_data="approve:no"),
            ]
        ])

        try:
            msg = await self.bot.send_message(
                chat_id=self.chat_id,
                text=text,
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        except Exception as e:
            logger.warning(f"[Telegram] Approval message failed: {e}")
            return

        # --- Store pending approval in shared state ---
        self.state.pending_approval = {
            "tool": tool_name,
            "message": message,
            "session_id": str(session_id),
            "message_id": msg.message_id,
            "chat_id": self.chat_id,
            "timestamp": time.time(),
        }

        # --- Start timeout auto-reject (295s < server's 300s) ---
        self._cancel_approval_timeout()
        self._approval_timeout_task = asyncio.create_task(
            self._approval_timeout(295.0)
        )

    async def _reject_stale_approval(self, reason: str) -> None:
        """Auto-reject an existing pending approval if one exists."""
        pending = self.state.pending_approval
        if not pending:
            return

        self._cancel_approval_timeout()
        old_session = pending.get('session_id')
        old_tool = pending.get('tool', 'unknown')
        old_msg_id = pending.get('message_id')
        old_chat_id = pending.get('chat_id', self.chat_id)

        # Call reject API for the old approval
        if old_session:
            timeout = httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    await client.post(
                        f"http://localhost:{self.server_port}/api/agent/v1/approve",
                        json={
                            "session_id": old_session,
                            "approved": False,
                            "reason": reason,
                        },
                    )
            except Exception as e:
                logger.warning(f"[Telegram] Stale approval reject failed: {e}")

        # Edit the old message to indicate superseded
        if old_msg_id:
            safe_tool = sanitize_for_telegram(old_tool)
            try:
                await self.bot.edit_message_text(
                    chat_id=old_chat_id,
                    message_id=old_msg_id,
                    text=f"⚠️ <b>Superseded</b>: <code>{safe_tool}</code>\n<i>{sanitize_for_telegram(reason)}</i>",
                    parse_mode="HTML",
                )
            except Exception:
                pass

        self.state.pending_approval = None

    async def _approval_timeout(self, duration_s: float) -> None:
        """Auto-reject the pending approval after a timeout."""
        try:
            await asyncio.sleep(duration_s)

            pending = self.state.pending_approval
            if not pending:
                return  # Already handled

            session_id = pending.get('session_id')
            tool_name = pending.get('tool', 'unknown')
            msg_id = pending.get('message_id')
            chat_id = pending.get('chat_id', self.chat_id)

            # Call reject API
            if session_id:
                timeout = httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)
                try:
                    async with httpx.AsyncClient(timeout=timeout) as client:
                        await client.post(
                            f"http://localhost:{self.server_port}/api/agent/v1/approve",
                            json={
                                "session_id": session_id,
                                "approved": False,
                                "reason": "Timed out (5 minutes) — auto-rejected",
                            },
                        )
                except Exception as e:
                    logger.warning(f"[Telegram] Timeout reject API call failed: {e}")

            # Edit the approval message
            if msg_id:
                safe_tool = sanitize_for_telegram(tool_name)
                try:
                    await self.bot.edit_message_text(
                        chat_id=chat_id,
                        message_id=msg_id,
                        text=f"⏰ <b>Timed out</b> — auto-rejected\n🔧 Tool: <code>{safe_tool}</code>",
                        parse_mode="HTML",
                    )
                except Exception:
                    pass

            self.state.pending_approval = None
            logger.info(f"[Telegram] Approval timed out for tool '{tool_name}'")

        except asyncio.CancelledError:
            pass  # Expected when user approves/rejects before timeout

    def _cancel_approval_timeout(self) -> None:
        """Cancel the pending approval timeout task if active."""
        if self._approval_timeout_task and not self._approval_timeout_task.done():
            self._approval_timeout_task.cancel()
            self._approval_timeout_task = None

    # --- Completion ---

    async def _on_done(self, data: dict) -> None:
        """Finalize the stream with a completion footer.

        Guarded by _done_sent to ensure this only runs ONCE, even if
        the backend sends duplicate done events or cleanup code re-enters.
        """
        if self._done_sent:
            return
        self._done_sent = True
        self._stream_active = False

        # Clear any pending approval (stream completed normally)
        self._cancel_approval_timeout()
        self.state.pending_approval = None

        # Final flush of any remaining text
        self._cancel_flush_tasks()
        if self._buffer_dirty or self._text_buffer:
            await self._flush_text_buffer()

        # Build footer
        duration_ms = data.get('duration_ms', 0)
        duration_s = duration_ms / 1000.0 if duration_ms else time.time() - self._start_time
        agent_name = data.get('agent_name', '')
        token_count = data.get('token_count', data.get('tokens', 0))

        # Get chain info before clearing
        with self.state._lock:
            chain = list(self.state._active_handoff_chain)

        footer_parts = ["━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"]
        # Build the "Done" line with duration + optional tokens
        done_line = f"✅ Done · {duration_s:.1f}s"
        if token_count and isinstance(token_count, (int, float)) and token_count > 0:
            done_line += f" · {int(token_count):,} tokens"
        if len(chain) > 1:
            done_line += f" · {len(chain)} agents"
            footer_parts.append(done_line)
            chain_display = " → ".join(sanitize_for_telegram(a) for a in chain)
            footer_parts.append(f"🔗 {chain_display}")
        else:
            if agent_name:
                done_line += f" · {sanitize_for_telegram(agent_name)}"
            footer_parts.append(done_line)

        # Fetch context stats for the footer (non-blocking, best-effort)
        ctx_line = await self._fetch_context_stats_line()
        if ctx_line:
            footer_parts.append(ctx_line)

        footer = "\n".join(footer_parts)

        # Clear handoff chain after displaying
        with self.state._lock:
            self.state._active_handoff_chain = []

        # Append footer to the last message
        if self._current_msg_id:
            display_text = format_code_blocks(self._text_buffer)
            final_text = display_text + "\n\n" + footer
            if len(final_text) > 4096:
                final_text = final_text[:4080] + "\n..."
            try:
                await self.bot.edit_message_text(
                    chat_id=self.chat_id,
                    message_id=self._current_msg_id,
                    text=final_text,
                    parse_mode="HTML",
                )
            except Exception as e:
                err_str = str(e).lower()
                if "message is not modified" in err_str:
                    pass
                elif "parse entities" in err_str or "can't parse" in err_str:
                    # HTML parse error — retry without parse_mode
                    try:
                        await self.bot.edit_message_text(
                            chat_id=self.chat_id,
                            message_id=self._current_msg_id,
                            text=html.unescape(final_text),
                        )
                    except Exception:
                        # Edit unrecoverable — send full content + footer as new message
                        try:
                            await self.bot.send_message(
                                chat_id=self.chat_id,
                                text=html.unescape(final_text)[:4096],
                            )
                        except Exception:
                            pass
                else:
                    # Other error — send full content + footer as new message
                    try:
                        await self.bot.send_message(
                            chat_id=self.chat_id,
                            text=final_text,
                            parse_mode="HTML",
                        )
                    except Exception:
                        try:
                            await self.bot.send_message(
                                chat_id=self.chat_id,
                                text=html.unescape(final_text)[:4096],
                            )
                        except Exception:
                            pass
        else:
            # No text was accumulated — just send the footer
            try:
                await self.bot.send_message(
                    chat_id=self.chat_id,
                    text=footer,
                    parse_mode="HTML",
                )
            except Exception:
                pass

        # Clean up thinking/receipt notification if still visible
        await self._delete_status_message()

        # Send slim quick-action bar after AI reply (only when AI produced text output)
        if self._text_buffer.strip():
            try:
                panel_kb = InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton("▶️ Continue", callback_data="quickmsg:continue"),
                        InlineKeyboardButton("📝 Summarize", callback_data="quickmsg:summarize this"),
                    ],
                    [
                        InlineKeyboardButton("📊 Context", callback_data="ctx:refresh"),
                        InlineKeyboardButton("📁 Files", callback_data="menu:files"),
                        InlineKeyboardButton("� Menu", callback_data="menu:back"),
                    ],
                ])
                await self.bot.send_message(
                    chat_id=self.chat_id,
                    text="━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
                    reply_markup=panel_kb,
                )
            except Exception:
                pass  # Non-critical UX enhancement

        # Check for pending staged file changes — show Accept/Reject buttons
        await self._check_pending_staging()

    async def _fetch_context_stats_line(self) -> str:
        """Fetch context stats and return a compact one-line summary for the footer.

        Returns a string like "📊 12.5K / 40.0K (31%) · 2 checkpoints"
        or empty string on failure (best-effort, never raises).
        """
        try:
            chat_file = self.state.current_chat or "default.json"

            # Resolve model from bridge_ref (avoids an extra HTTP call)
            model = ""
            if self._bridge_ref is not None:
                model = await self._bridge_ref._fetch_agent_model()

            async with httpx.AsyncClient(timeout=httpx.Timeout(3.0)) as client:
                resp = await client.post(
                    f"http://localhost:{self.server_port}/api/context/stats",
                    json={"chat": chat_file, "model": model or "gemini-2.0-flash-exp"},
                )
                if resp.status_code != 200:
                    return ""
                stats = resp.json()

            effective = stats.get('effective_tokens', 0)
            soft_limit = stats.get('soft_limit', 0)
            baseline = stats.get('baseline_overhead', 0)
            checkpoint_count = stats.get('checkpoint_count', 0)

            if soft_limit <= 0:
                return ""

            # Chat-only view (matching IDE context wheel format):
            # chat_tokens = effective - baseline, chat_budget = soft_limit - baseline
            chat_tokens = max(0, effective - baseline)
            chat_budget = max(1, soft_limit - baseline)  # avoid div/0
            chat_pct = min(100, (chat_tokens / chat_budget) * 100) if chat_budget > 0 else 0

            def _k(t: int) -> str:
                return f"{t / 1000:.1f}K" if t >= 1000 else str(t)

            # Color indicator
            if chat_pct >= 85:
                icon = "🔴"
            elif chat_pct >= 60:
                icon = "🟡"
            else:
                icon = "🟢"

            line = f"{icon} Context: {_k(chat_tokens)} / {_k(chat_budget)} ({chat_pct:.0f}%)"
            if checkpoint_count > 0:
                line += f" · {checkpoint_count} checkpoint{'s' if checkpoint_count != 1 else ''}"

            return line
        except Exception as e:
            logger.debug(f"[Telegram] Context stats fetch for footer failed: {e}")
            return ""

    async def _check_pending_staging(self) -> None:
        """After stream completes, check for pending staged file changes.

        If pending changes exist, send a message with Accept All / Reject All
        buttons so the user can review file changes from Telegram.
        """
        session_id = None
        if self._bridge_ref is not None:
            session_id = getattr(self._bridge_ref, '_last_session_id', None)
        if not session_id:
            session_id = self.state.active_session_id
        if not session_id:
            logger.debug("[Telegram] Staging check skipped: no session_id available")
            return

        logger.info(f"[Telegram] Checking staging status for session: {session_id}")

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
                resp = await client.get(
                    f"http://localhost:{self.server_port}/api/staging/status",
                    params={"session_id": session_id},
                )
                if resp.status_code != 200:
                    logger.warning(f"[Telegram] Staging status returned {resp.status_code}")
                    return
                body = resp.json()
                pending_count = body.get('pending_count', 0)
                logger.info(f"[Telegram] Staging status: {pending_count} pending file(s)")
                if pending_count <= 0:
                    return

                # Build file list summary
                pending_files = body.get('pending_files', [])
                file_lines = []
                for fp in pending_files[:8]:
                    safe_fp = sanitize_for_telegram(str(fp))
                    file_lines.append(f"  📄 <code>{safe_fp}</code>")
                if len(pending_files) > 8:
                    file_lines.append(f"  ... and {len(pending_files) - 8} more")

                text = (
                    f"📦 <b>Staged Changes</b> — {pending_count} file(s)\n"
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                )
                if file_lines:
                    text += "\n".join(file_lines) + "\n"

                keyboard = InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton(
                            f"✅ Accept All ({pending_count})",
                            callback_data="staging:accept",
                        ),
                        InlineKeyboardButton(
                            "❌ Reject All",
                            callback_data="staging:reject",
                        ),
                    ],
                ])

                if len(text) > 4096:
                    text = text[:4080] + "\n..."

                await self.bot.send_message(
                    chat_id=self.chat_id,
                    text=text,
                    parse_mode="HTML",
                    reply_markup=keyboard,
                )
        except Exception as e:
            logger.debug(f"[Telegram] Staging check skipped: {e}")

    async def _on_staging_flush(self, data: dict) -> None:
        """Handle staging_flush events (auto-accepted changes during handoff/autopilot)."""
        reason = data.get('reason', 'unknown')
        accepted_count = data.get('accepted_count', 0)
        accepted_files = data.get('accepted_files', [])
        error_count = data.get('error_count', 0)
        from_agent = data.get('from_agent', '')

        if accepted_count <= 0:
            return

        reason_labels = {
            'handoff': '🔄 Handoff auto-accept',
            'auto_pilot': '⚡ Auto-pilot accept',
            'handoff_chain_completion': '🔗 Chain completion accept',
        }
        reason_label = reason_labels.get(reason, f'📦 Auto-accept ({reason})')

        parts = [f"{reason_label}: <b>{accepted_count} file(s)</b>"]
        if from_agent:
            parts[0] += f" from {sanitize_for_telegram(from_agent)}"

        for fp in accepted_files[:5]:
            parts.append(f"  ✅ <code>{sanitize_for_telegram(str(fp))}</code>")
        if len(accepted_files) > 5:
            parts.append(f"  ... and {len(accepted_files) - 5} more")
        if error_count > 0:
            parts.append(f"  ⚠️ {error_count} error(s)")

        text = "\n".join(parts)
        if len(text) > 4096:
            text = text[:4080] + "\n..."

        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=text,
                parse_mode="HTML",
            )
        except Exception as e:
            logger.warning(f"[Telegram] Staging flush notification failed: {e}")

    async def _on_checkpoint_status(self, data: dict, message: str) -> None:
        """T1.5: Send compaction status to Telegram chat."""
        safe_msg = sanitize_for_telegram(message)
        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=safe_msg,
                parse_mode="HTML",
            )
        except Exception as e:
            logger.debug(f"[Telegram] Checkpoint status notification failed: {e}")

    async def _on_error(self, data: dict) -> None:
        """Handle stream error."""
        self._stream_active = False
        self._cancel_flush_tasks()
        self._cancel_approval_timeout()
        self.state.pending_approval = None

        error_msg = data.get('error', data.get('message', 'Unknown error'))
        safe_error = sanitize_for_telegram(str(error_msg))

        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=f"❌ <b>Error</b>\n{safe_error}",
                parse_mode="HTML",
            )
        except Exception as e:
            logger.error(f"[Telegram] Error message send failed: {e}")

    # ════════════════════════════════════════════════════════════════
    # Error Delivery
    # ════════════════════════════════════════════════════════════════

    async def _send_error(self, error: str) -> None:
        """Send an error message to the user."""
        safe = sanitize_for_telegram(str(error))
        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=f"❌ <b>Error</b>\n{safe}",
                parse_mode="HTML",
            )
        except Exception as e:
            logger.error(f"[Telegram] Error delivery failed: {e}")

    # ════════════════════════════════════════════════════════════════
    # Telegram Typing Indicator
    # ════════════════════════════════════════════════════════════════

    async def _send_typing_indicator(self) -> None:
        """Send a 'typing' action to show the bot is processing."""
        try:
            await self.bot.send_chat_action(
                chat_id=self.chat_id,
                action="typing",
            )
        except Exception:
            pass  # Non-critical

    # ════════════════════════════════════════════════════════════════
    # Cleanup
    # ════════════════════════════════════════════════════════════════

    def cancel_stream(self) -> None:
        """Cancel the active stream (called by /stop handler)."""
        self._stream_active = False
        self._cancel_flush_tasks()
        self._cancel_approval_timeout()

    def _cancel_flush_tasks(self) -> None:
        """Cancel any pending flush timers."""
        if self._flush_task and not self._flush_task.done():
            self._flush_task.cancel()
            self._flush_task = None
        if self._thought_flush_task and not self._thought_flush_task.done():
            self._thought_flush_task.cancel()
            self._thought_flush_task = None

    def _reset_buffers(self) -> None:
        """Reset all internal buffers for a new stream session."""
        self._text_buffer = ""
        self._buffer_dirty = False
        self._current_msg_id = None
        self._current_msg_text = ""
        self._last_edit_text = ""
        self._flush_task = None
        self._thought_msg_id = None
        self._thought_buffer = ""
        self._thought_label = "Thinking"
        self._thought_dirty = False
        self._thought_flush_task = None
        self._done_sent = False
        self._tool_msg_id = None
        self._tool_entries = []
        self._approval_timeout_task = None
        self._previous_agent_name = ""
        self._show_agent_label = False
        self._agent_start_time = 0.0
        self._in_thought_text = False
        self._tag_partial = ""


# ════════════════════════════════════════════════════════════════════
# Emergency Stop Helper
# ════════════════════════════════════════════════════════════════════

async def execute_emergency_stop(
    server_port: int,
    session_id: str,
    relay_enabled: bool = False,
) -> dict:
    """
    Send a stop request to HyperRelay's agentic endpoint.
    Only stops the current generation — does NOT modify relay state.
    The user controls relay independently via the toggle.

    Returns a dict with 'ok' and optional 'error' keys.
    """
    results = {"ok": True}
    timeout = httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            # Stop the current generation
            resp = await client.post(
                f"http://localhost:{server_port}/api/agent/v1/stop",
                json={"session_id": session_id},
            )
            if resp.status_code != 200:
                results["stop_error"] = f"HTTP {resp.status_code}: {resp.text}"

    except Exception as e:
        results = {"ok": False, "error": str(e)}

    return results
