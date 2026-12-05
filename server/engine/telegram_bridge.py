"""
Telegram Bridge — Core Module
==============================
Full-duplex bridge between Telegram and HyperRelay's chat system.
Runs in a dedicated daemon thread with its own asyncio event loop,
completely isolated from the synchronous HTTP server.

Architecture (Appendix A.5 of the plan):
    - TelegramBridgeState: Thread-safe state with threading.Lock
    - TelegramBridgeThread: Daemon thread with persistent asyncio loop
    - Bot handlers: /start (TOTP auth), message forwarding via SSE streaming
    - /stop: Real HTTP call to /api/agent/v1/stop + relay disable
    - /menu, /chat, /mode, /llm, /relay, /settings: Inline keyboard controls
    - Callback query router: action:payload dispatch system
    - Silent rejection of unauthorized chat IDs (security invariant S2)

Author: HyperRelay Architect
Phase: Telegram Bridge M1 + M2 + M3
"""

import asyncio
import html as _html
import json
import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, List, Dict, Any

from server.engine.control_plane import set_active_agent_state, set_chat_state, set_mode_state
from server.engine.stream_broker import StreamBroker
from server.engine.telegram_auth import TelegramAuth, TelegramAuthError
from server.engine.telegram_heartbeat import build_heartbeat_status_block, execute_heartbeat_approve, execute_heartbeat_reject, execute_heartbeat_stop, extract_waiting_tasks, fetch_heartbeat_status, heartbeat_session_is_active
from server.engine.telegram_heartbeat_delivery import mirror_heartbeat_beat_summary
from server.engine.telegram_streaming import TelegramStreamConsumer, execute_emergency_stop
from server.engine.telegram_security import TelegramFileSecurity

# Conditional import — bridge is a sidecar, not a hard dependency
try:
    from telegram import Update, BotCommand, InlineKeyboardButton, InlineKeyboardMarkup
    from telegram.ext import (
        ApplicationBuilder,
        CommandHandler,
        MessageHandler,
        CallbackQueryHandler,
        ContextTypes,
        filters,
    )
    TELEGRAM_AVAILABLE = True
except ImportError:
    TELEGRAM_AVAILABLE = False

# Suppress noisy httpx logs from python-telegram-bot
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("telegram.ext").setLevel(logging.INFO)

logger = logging.getLogger("telegram_bridge")


# ════════════════════════════════════════════════════════════════════
# Per-Chat Ephemeral UI State (M8: State Isolation)
# ════════════════════════════════════════════════════════════════════

@dataclass
class ChatLocalState:
    """Per-chat ephemeral state for UI navigation.

    Each authorized Telegram chat_id gets its own instance. This prevents
    multi-user race conditions where one user's file browser pagination
    or pending two-step action could be stomped by another user's input.

    Cleanup: entries unused for >24 hours are evicted to prevent memory leaks.
    """
    files_cwd: str = ""
    files_page: int = 0
    files_search: str = ""
    chat_page: int = 0
    chat_search: str = ""
    pending_action: Optional[str] = None
    pending_payload: Optional[Dict[str, Any]] = None
    file_path_map: Dict[str, str] = field(default_factory=dict)
    last_active: float = field(default_factory=time.time)


# ════════════════════════════════════════════════════════════════════
# Thread-Safe Bridge State (Appendix A.4)
# ════════════════════════════════════════════════════════════════════

@dataclass
class TelegramBridgeState:
    """
    Thread-safe bridge state. All reads/writes go through lock-guarded
    properties to prevent TOCTOU races between the SSE consumer and
    the Telegram message handler.

    Why threading.Lock and not asyncio.Lock:
        The HTTP server thread (sync) needs to read state for
        /api/telegram/status. asyncio.Lock cannot be acquired from
        a synchronous context. Sub-microsecond lock acquisitions
        on simple field reads/writes won't block the event loop.
    """
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # --- Guarded fields (private, accessed via properties) ---
    _current_chat: str = "default.json"
    _current_agent_id: str = ""
    _interaction_mode: str = "auto"
    _relay_enabled: bool = False
    _is_streaming: bool = False
    _active_session_id: Optional[str] = None
    _active_handoff_chain: List[str] = field(default_factory=list)
    _input_locked: bool = False
    _pending_approval: Optional[dict] = None
    _streaming_text: str = ""
    _streaming_agent: str = ""

    # --- M8: Connection health (exposed via snapshot for IDE status) ---
    _connection_healthy: bool = True
    _reconnect_attempts: int = 0

    # --- Properties ---

    @property
    def current_chat(self) -> str:
        with self._lock:
            return self._current_chat

    @current_chat.setter
    def current_chat(self, value: str) -> None:
        with self._lock:
            self._current_chat = value

    @property
    def current_agent_id(self) -> str:
        with self._lock:
            return self._current_agent_id

    @current_agent_id.setter
    def current_agent_id(self, value: str) -> None:
        with self._lock:
            self._current_agent_id = value

    @property
    def interaction_mode(self) -> str:
        with self._lock:
            return self._interaction_mode

    @interaction_mode.setter
    def interaction_mode(self, value: str) -> None:
        with self._lock:
            self._interaction_mode = value

    @property
    def relay_enabled(self) -> bool:
        with self._lock:
            return self._relay_enabled

    @relay_enabled.setter
    def relay_enabled(self, value: bool) -> None:
        with self._lock:
            self._relay_enabled = value

    @property
    def is_streaming(self) -> bool:
        with self._lock:
            return self._is_streaming

    @is_streaming.setter
    def is_streaming(self, value: bool) -> None:
        with self._lock:
            self._is_streaming = value
            self._input_locked = value

    @property
    def input_locked(self) -> bool:
        with self._lock:
            return self._input_locked

    def try_lock_streaming(self) -> bool:
        """Atomically check-and-set input lock. Returns True if lock acquired."""
        with self._lock:
            if self._input_locked:
                return False
            self._is_streaming = True
            self._input_locked = True
            return True

    @property
    def active_session_id(self) -> Optional[str]:
        with self._lock:
            return self._active_session_id

    @active_session_id.setter
    def active_session_id(self, value: Optional[str]) -> None:
        with self._lock:
            self._active_session_id = value

    @property
    def pending_approval(self) -> Optional[dict]:
        with self._lock:
            return self._pending_approval

    @pending_approval.setter
    def pending_approval(self, value: Optional[dict]) -> None:
        with self._lock:
            self._pending_approval = value

    @property
    def streaming_text(self) -> str:
        with self._lock:
            return self._streaming_text

    @streaming_text.setter
    def streaming_text(self, value: str) -> None:
        with self._lock:
            self._streaming_text = value

    @property
    def streaming_agent(self) -> str:
        with self._lock:
            return self._streaming_agent

    @streaming_agent.setter
    def streaming_agent(self, value: str) -> None:
        with self._lock:
            self._streaming_agent = value

    @property
    def connection_healthy(self) -> bool:
        with self._lock:
            return self._connection_healthy

    @connection_healthy.setter
    def connection_healthy(self, value: bool) -> None:
        with self._lock:
            self._connection_healthy = value

    @property
    def reconnect_attempts(self) -> int:
        with self._lock:
            return self._reconnect_attempts

    @reconnect_attempts.setter
    def reconnect_attempts(self, value: int) -> None:
        with self._lock:
            self._reconnect_attempts = value

    def append_streaming_text(self, text: str) -> None:
        """Atomically append text to the streaming buffer (called per token)."""
        with self._lock:
            self._streaming_text += text

    def snapshot(self) -> dict:
        """Atomic snapshot of all state for /status command and API."""
        with self._lock:
            return {
                "chat": self._current_chat,
                "agent": self._current_agent_id,
                "mode": self._interaction_mode,
                "relay": self._relay_enabled,
                "streaming": self._is_streaming,
                "session": self._active_session_id,
                "input_locked": self._input_locked,
                "handoff_chain": list(self._active_handoff_chain),
                "streaming_text": self._streaming_text,
                "streaming_agent": self._streaming_agent,
                "pending_approval": self._pending_approval,
                "connection_healthy": self._connection_healthy,
                "reconnect_attempts": self._reconnect_attempts,
            }


# ════════════════════════════════════════════════════════════════════
# Default Config
# ════════════════════════════════════════════════════════════════════

DEFAULT_TELEGRAM_CONFIG = {
    "enabled": False,
    "bot_token": "",
    "totp_secret": "",
    "authorized_chat_ids": [],
    "settings": {
        "default_interaction_mode": "auto",
        "chunk_interval_ms": 1500,
        "chunk_max_chars": 3000,
        "show_thoughts": True,
        "show_tool_calls": True,
        "notification_sound": True,
        "auto_approve_in_auto_mode": True,
    },
}


def get_default_telegram_config() -> dict:
    """Return a deep copy of the default Telegram config."""
    return json.loads(json.dumps(DEFAULT_TELEGRAM_CONFIG))


# ════════════════════════════════════════════════════════════════════
# Persistent IDE Session State (survives restarts)
# ════════════════════════════════════════════════════════════════════

def _session_state_path(relay_dir: str) -> Path:
    """Return the path to relay/session_state.json."""
    return Path(relay_dir) / "session_state.json"


def read_session_state(relay_dir: str) -> dict:
    """Read the persisted IDE session state. Returns empty dict on missing/corrupt file."""
    p = _session_state_path(relay_dir)
    if not p.exists():
        return {}
    try:
        with open(p, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def write_session_state(relay_dir: str, **updates) -> None:
    """Atomically merge updates into relay/session_state.json.

    Only keys with non-None values are written. Uses tmp+rename
    for crash safety (same pattern as telegram_auth config writes).
    """
    p = _session_state_path(relay_dir)
    current = read_session_state(relay_dir)
    for k, v in updates.items():
        if v is not None:
            current[k] = v
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix('.json.tmp')
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(current, f, indent=2, ensure_ascii=False)
        tmp.replace(p)
    except Exception as e:
        logger.warning(f"[Telegram] Failed to write session state: {e}")


# ════════════════════════════════════════════════════════════════════
# Bridge Thread (Appendix A.5)
# ════════════════════════════════════════════════════════════════════

class TelegramBridgeThread(threading.Thread):
    """
    Runs the Telegram bot in a dedicated daemon thread with its own
    asyncio event loop. Completely isolated from the main HTTP server.

    Lifecycle:
        server.py creates & starts this thread on Telegram enable.
        server.py calls .request_stop() on disable or shutdown.
    """

    def __init__(
        self,
        bot_token: str,
        auth: TelegramAuth,
        state: TelegramBridgeState,
        config: dict,
        server_port: int = 8080,
        relay_dir: str = "relay",
    ):
        super().__init__(daemon=True, name="TelegramBridge")
        self.bot_token = bot_token
        self.auth = auth
        self.state = state
        self.config = config
        self.server_port = server_port
        self.relay_dir = relay_dir

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._app = None  # telegram.ext.Application
        self._ready = threading.Event()
        self._stop_requested = threading.Event()
        self._error: Optional[str] = None
        self._active_consumer: Optional[TelegramStreamConsumer] = None
        self._last_notified_state: dict = {}   # Baseline for IDE change detection
        self._suppress_fields: set = set()     # Fields changed by Telegram (skip notification)
        self._file_security: Optional[TelegramFileSecurity] = None  # Lazy-init on first use
        self._thought_store: Dict[int, dict] = {}   # msg_id → {label, duration_s, content} for thought accordion
        self._last_session_id: Optional[str] = None  # Last SSE session_id for staging accept/reject

        # M8: Per-chat ephemeral UI state (replaces shared instance vars)
        self._chat_states: Dict[int, ChatLocalState] = {}

        # M8: Config cache (mtime-based — zero-cost stat, only reads on change)
        self._settings_cache: Optional[dict] = None
        self._settings_cache_mtime: float = 0.0

        # M8: Reconnect tracking
        self._reconnect_attempts: int = 0

        # Desktop ↔ Telegram Mirror: StreamBroker subscriber
        self._telegram_streaming: bool = False       # True while TG-initiated stream is active (echo guard)
        self._mirror_task: Optional[asyncio.Task] = None
        self._mirror_sub_id: Optional[str] = None
        self._mirror_queue: Optional[queue.Queue] = None
        self._mirror_accumulator: str = ""           # Accumulates text_delta for desktop AI responses
        self._mirror_thought_accumulator: str = ""   # Accumulates thought_delta for desktop AI thoughts
        self._mirror_agent_label: str = ""           # Agent name for the current mirrored stream
        self._mirror_status_msg_id: Optional[int] = None  # "Agent is working..." indicator message
        self._mirror_thought_msg_id: Optional[int] = None  # Live "💭 Thinking..." indicator message
        self._mirror_thought_start_time: float = 0.0       # Timestamp when current thought started

    @property
    def is_ready(self) -> bool:
        return self._ready.is_set()

    @property
    def last_error(self) -> Optional[str]:
        return self._error

    def _get_chat_state(self, chat_id: int) -> ChatLocalState:
        """Get or create per-chat ephemeral UI state."""
        if chat_id not in self._chat_states:
            self._chat_states[chat_id] = ChatLocalState()
        cs = self._chat_states[chat_id]
        cs.last_active = time.time()
        return cs

    def _clear_pending_action(self, chat_id: int) -> ChatLocalState:
        """Clear any pending two-step action payload for a chat."""
        cs = self._get_chat_state(chat_id)
        cs.pending_action = None
        cs.pending_payload = None
        return cs

    def _cleanup_stale_chat_states(self) -> None:
        """Evict per-chat state entries inactive for >24 hours."""
        cutoff = time.time() - 86400  # 24 hours
        stale = [cid for cid, cs in self._chat_states.items() if cs.last_active < cutoff]
        for cid in stale:
            del self._chat_states[cid]
        if stale:
            logger.debug(f"[Telegram] Evicted {len(stale)} stale chat state(s)")

    # M8: Reconnect constants
    _MAX_RECONNECT_ATTEMPTS = 10
    _BACKOFF_BASE_S = 5.0
    _BACKOFF_CAP_S = 60.0
    _CLEANUP_INTERVAL_S = 3600  # Run stale chat cleanup every hour

    def run(self):
        """Thread entry point. Creates a fresh event loop and runs the bot with auto-reconnect."""
        if not TELEGRAM_AVAILABLE:
            self._error = "python-telegram-bot is not installed"
            print(f"❌ [Telegram] {self._error}")
            return

        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)

        try:
            self._loop.run_until_complete(self._run_bot_with_reconnect())
        except Exception as e:
            self._error = str(e)
            print(f"❌ [Telegram] Bridge thread crashed: {e}")
            import traceback
            traceback.print_exc()
        finally:
            try:
                pending = asyncio.all_tasks(self._loop)
                for task in pending:
                    task.cancel()
                if pending:
                    self._loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True)
                    )
            except Exception:
                pass
            self._loop.close()
            self._loop = None
            print("📱 [Telegram] Bridge thread exited")

    async def _run_bot_with_reconnect(self):
        """Wrapper around _run_bot() with exponential backoff reconnect.

        Fatal errors (InvalidToken) abort immediately.
        Recoverable errors (network, timeout) retry up to _MAX_RECONNECT_ATTEMPTS.
        """
        is_first_run = True

        while not self._stop_requested.is_set():
            try:
                await self._run_bot(is_first_run=is_first_run)
                # Normal exit (stop requested) — break the reconnect loop
                break
            except Exception as e:
                # Detect fatal errors that should NOT be retried
                err_str = str(e).lower()
                is_fatal = (
                    'invalid token' in err_str
                    or 'unauthorized' in err_str
                    or 'not found' in err_str  # Bot deleted
                )
                if is_fatal:
                    self._error = f"Fatal: {e}"
                    self.state.connection_healthy = False
                    print(f"❌ [Telegram] FATAL — not retrying: {e}")
                    break

                # Recoverable error — attempt reconnect
                self._reconnect_attempts += 1
                self.state.reconnect_attempts = self._reconnect_attempts
                self.state.connection_healthy = False

                if self._reconnect_attempts >= self._MAX_RECONNECT_ATTEMPTS:
                    self._error = (
                        f"Disconnected after {self._MAX_RECONNECT_ATTEMPTS} "
                        f"reconnect attempts: {e}"
                    )
                    print(f"❌ [Telegram] {self._error}")
                    break

                backoff = min(
                    self._BACKOFF_BASE_S * (2 ** (self._reconnect_attempts - 1)),
                    self._BACKOFF_CAP_S,
                )
                print(
                    f"⚠️ [Telegram] Connection lost: {e}. "
                    f"Retry {self._reconnect_attempts}/{self._MAX_RECONNECT_ATTEMPTS} "
                    f"in {backoff:.0f}s"
                )

                # Interruptible sleep — checks stop_requested every 0.5s
                elapsed = 0.0
                while elapsed < backoff and not self._stop_requested.is_set():
                    await asyncio.sleep(0.5)
                    elapsed += 0.5

                is_first_run = False

    async def _run_bot(self, *, is_first_run: bool = True):
        """Single bot lifecycle: build → start → poll → shutdown.

        On clean stop (via request_stop), returns normally.
        On error, raises the exception for _run_bot_with_reconnect to handle.
        """
        print(f"📱 [Telegram] Initializing bot...")

        self._app = (
            ApplicationBuilder()
            .token(self.bot_token)
            .concurrent_updates(True)
            .build()
        )

        # Register handlers + global error handler
        self._register_handlers()
        self._app.add_error_handler(self._on_error)

        # Set bot commands for the Telegram menu
        await self._set_bot_commands()

        # Initialize and start the application
        await self._app.initialize()
        await self._app.start()

        # Mark connection as healthy + reset reconnect counter
        self.state.connection_healthy = True
        self.state.reconnect_attempts = 0
        self._reconnect_attempts = 0

        if is_first_run:
            self._ready.set()
            print(f"✅ [Telegram] Bot is running (polling for updates)")
        else:
            print(f"📱 [Telegram] Reconnected successfully")

        # Start polling
        updater = self._app.updater
        await updater.start_polling(drop_pending_updates=True)

        if is_first_run:
            await self._send_startup_notification()

        # Snapshot baseline state for IDE change detection
        self._last_notified_state = self._get_watchable_state()

        # Start the StreamBroker mirror subscriber (Desktop → Telegram mirroring)
        self._start_broker_mirror()

        # Main loop — wait until stop is requested or polling dies
        last_cleanup = time.time()
        try:
            while not self._stop_requested.is_set():
                await asyncio.sleep(0.5)
                await self._check_state_changes()

                # Periodic stale chat state cleanup (every hour)
                now = time.time()
                if now - last_cleanup > self._CLEANUP_INTERVAL_S:
                    self._cleanup_stale_chat_states()
                    last_cleanup = now
        finally:
            # Stop the broker mirror before shutting down the bot
            self._stop_broker_mirror()

            # Graceful shutdown of the current application instance
            print(f"📱 [Telegram] Stopping bot...")
            try:
                if updater.running:
                    await updater.stop()
                await self._app.stop()
                await self._app.shutdown()
            except Exception as e:
                logger.debug(f"[Telegram] Shutdown cleanup error (non-fatal): {e}")
            print(f"📱 [Telegram] Bot stopped gracefully")

    def request_stop(self):
        """
        Thread-safe shutdown request. Called from the main server thread.
        Signals the polling loop to exit gracefully.
        """
        self._stop_requested.set()

    def schedule(self, coro):
        """
        Schedule an async coroutine on the bridge's event loop from
        any thread. Used by server.py to push events to Telegram.

        Returns a concurrent.futures.Future for optional result retrieval.
        Returns None if the loop is not running.
        """
        if self._loop and self._loop.is_running():
            return asyncio.run_coroutine_threadsafe(coro, self._loop)
        return None

    # ════════════════════════════════════════════════════════════════
    # Handler Registration
    # ════════════════════════════════════════════════════════════════

    def _register_handlers(self):
        """Register all Telegram command and message handlers."""
        app = self._app

        # /start — TOTP authentication flow
        app.add_handler(CommandHandler("start", self._handle_start))

        # /status — Show current bridge state
        app.add_handler(CommandHandler("status", self._handle_status))

        # /help — Command reference
        app.add_handler(CommandHandler("help", self._handle_help))

        # /stop — Emergency stop (always works, even during streaming).
        # Registered in group -1 so it runs BEFORE and independently of
        # the default group (0) where text/photo handlers block.
        app.add_handler(CommandHandler("stop", self._handle_stop), group=-1)

        # M3: Menu and control commands
        app.add_handler(CommandHandler("menu", self._handle_menu))
        app.add_handler(CommandHandler("chat", self._handle_chat))
        app.add_handler(CommandHandler("mode", self._handle_mode))
        app.add_handler(CommandHandler("llm", self._handle_llm))
        app.add_handler(CommandHandler("relay", self._handle_relay))
        app.add_handler(CommandHandler("settings", self._handle_settings))
        app.add_handler(CommandHandler("history", self._handle_history))
        app.add_handler(CommandHandler("context", self._handle_context))
        app.add_handler(CommandHandler("disconnect", self._handle_disconnect))
        app.add_handler(CommandHandler("bridge_restart", self._handle_bridge_restart))
        app.add_handler(CommandHandler("server_restart", self._handle_server_restart))
        app.add_handler(CommandHandler("revert", self._handle_revert))

        # Heartbeat task approval
        app.add_handler(CommandHandler("approve", self._handle_heartbeat_approve))
        app.add_handler(CommandHandler("reject", self._handle_heartbeat_reject))

        # Creative features: File browser, dashboard, code search, bookmarks
        app.add_handler(CommandHandler("files", self._handle_files))
        app.add_handler(CommandHandler("dashboard", self._handle_dashboard))
        app.add_handler(CommandHandler("grep", self._handle_grep))
        app.add_handler(CommandHandler("pin", self._handle_pin))

        # Text messages — Forward to HyperRelay chat
        app.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            self._handle_text_message,
        ))

        # Photo messages — Download image, save as attachment, forward to chat
        app.add_handler(MessageHandler(
            filters.PHOTO,
            self._handle_photo_message,
        ))

        # Callback queries — Inline keyboard button presses (M3/M4 will expand)
        app.add_handler(CallbackQueryHandler(self._handle_callback))

    async def _set_bot_commands(self):
        """Set the bot's command menu visible in Telegram's UI."""
        commands = [
            BotCommand("start", "Authenticate with TOTP code"),
            BotCommand("menu", "Main control panel"),
            BotCommand("chat", "Switch between chats"),
            BotCommand("mode", "Change interaction mode"),
            BotCommand("llm", "Switch active LLM"),
            BotCommand("relay", "Toggle relay on/off"),
            BotCommand("stop", "Emergency stop generation"),
            BotCommand("status", "Show current state"),
            BotCommand("settings", "Telegram settings"),
            BotCommand("context", "Context usage & checkpoints"),
            BotCommand("history", "Load recent messages"),
            BotCommand("revert", "Preview + confirm chat revert"),
            BotCommand("disconnect", "Unbind this Telegram chat"),
            BotCommand("bridge_restart", "Restart Telegram bridge"),
            BotCommand("server_restart", "Restart HyperRelay server"),
            BotCommand("files", "Browse project files"),
            BotCommand("dashboard", "Project health dashboard"),
            BotCommand("grep", "Search code in project"),
            BotCommand("pin", "Bookmark snippets"),
            BotCommand("help", "Command reference"),
        ]
        try:
            await self._app.bot.set_my_commands(commands)
        except Exception as e:
            print(f"⚠️ [Telegram] Failed to set bot commands: {e}")

    # ════════════════════════════════════════════════════════════════
    # Global Error Handler
    # ════════════════════════════════════════════════════════════════

    async def _on_error(self, update: object, context: 'ContextTypes.DEFAULT_TYPE') -> None:
        """Global error handler — log and notify user on unhandled exceptions."""
        import traceback
        err = context.error
        print(f"❌ [Telegram] Unhandled error: {err}")
        traceback.print_exception(type(err), err, err.__traceback__)
        # Try to notify the user if we have a valid chat
        try:
            if update and hasattr(update, 'effective_chat') and update.effective_chat:
                await context.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text=f"❌ <b>Error</b>\n{_html.escape(str(err)[:300])}",
                    parse_mode="HTML",
                )
        except Exception:
            pass  # Best-effort notification

    async def _send_startup_notification(self) -> None:
        """Send a rich status notification to all authorized chats on bridge startup."""
        chat_ids = self.auth.get_authorized_chat_ids()
        if not chat_ids:
            return

        snap = self.state.snapshot()
        mode_labels = {
            "strict_chat": "🚫 Strictly Chat",
            "chat": "💬 Chat",
            "code": "🔧 Code",
            "heartbeat": "🫀 Heartbeat",
            "semiauto": "🔁 Semi-Auto",
            "auto": "⚡ Auto",
        }
        relay_str = "🟢 ON" if snap["relay"] else "🔴 OFF"

        text = (
            "🟢 <b>HyperRelay is Online</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📂 Chat: <code>{snap['chat']}</code>\n"
            f"🤖 Agent: <code>{snap['agent'] or 'none'}</code>\n"
            f"⚡ Mode: {mode_labels.get(snap['mode'], snap['mode'])}\n"
            f"🔗 Relay: {relay_str}\n\n"
            "💡 Type /help for commands or /menu to get started."
        )

        for cid in chat_ids:
            try:
                await self._app.bot.send_message(
                    chat_id=cid,
                    text=text,
                    parse_mode="HTML",
                )
            except Exception as e:
                logger.debug(f"[Telegram] Startup notification skipped for {cid}: {e}")

    def _get_watchable_state(self) -> dict:
        """Get the subset of state watched for IDE-side change notifications."""
        snap = self.state.snapshot()
        return {
            'chat': snap['chat'],
            'agent': snap['agent'],
            'mode': snap['mode'],
            'relay': snap['relay'],
        }

    def _state_from_event_payload(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Build a watchable-state snapshot from a bridge state event payload."""
        if not isinstance(payload, dict):
            return None

        source_state = payload.get('state')
        if not isinstance(source_state, dict):
            source_state = payload.get('delta')
        if not isinstance(source_state, dict):
            return None

        current = dict(self._last_notified_state or self._get_watchable_state())

        chat = source_state.get('chat')
        if isinstance(chat, str):
            current['chat'] = chat

        agent = source_state.get('agent')
        if isinstance(agent, str):
            current['agent'] = agent

        mode = source_state.get('mode')
        if isinstance(mode, str) and mode in {'strict_chat', 'chat', 'code', 'semiauto', 'auto'}:
            current['mode'] = mode

        relay = source_state.get('relay')
        if isinstance(relay, bool):
            current['relay'] = relay

        return current

    def _collect_state_change_lines(self, current: Dict[str, Any]) -> List[str]:
        """Return formatted watchable-state change lines with Telegram-origin suppression."""
        mode_labels = {
            'strict_chat': '🚫 Strictly Chat',
            'chat': '💬 Chat',
            'code': '🔧 Code',
            'heartbeat': '🫀 Heartbeat',
            'semiauto': '🔁 Semi-Auto',
            'auto': '⚡ Auto',
        }
        changes: List[str] = []
        for key in ('chat', 'agent', 'mode', 'relay'):
            old_val = self._last_notified_state.get(key)
            new_val = current.get(key)
            if new_val == old_val:
                continue
            if key in self._suppress_fields:
                self._suppress_fields.discard(key)
                continue
            if key == 'chat':
                changes.append(
                    f"📂 Chat → <code>{_html.escape(str(new_val), quote=False)}</code>"
                )
            elif key == 'agent':
                changes.append(
                    f"🤖 Agent → <code>{_html.escape(str(new_val or 'none'), quote=False)}</code>"
                )
            elif key == 'mode':
                changes.append(
                    f"⚡ Mode → {mode_labels.get(str(new_val), new_val)}"
                )
            elif key == 'relay':
                status = '🟢 ON' if bool(new_val) else '🔴 OFF'
                changes.append(f"🔗 Relay → {status}")
        return changes

    async def _notify_state_changes(self, current: Dict[str, Any], *, source_label: str) -> None:
        """Send a compact state-change notification to all authorized Telegram chats."""
        changes = self._collect_state_change_lines(current)
        self._last_notified_state = dict(current)

        if not changes:
            return

        safe_source = _html.escape(source_label, quote=False)
        text = (
            f"🔔 <b>Settings changed ({safe_source})</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            + "\n".join(changes)
        )

        await self._mirror_send_to_all(text)

    async def _check_state_changes(self) -> None:
        """Detect state changes made from the IDE/web UI and notify Telegram users.

        Compares the current watchable state against the last known baseline.
        Fields in ``_suppress_fields`` were changed by Telegram callbacks and
        are skipped to prevent double-notification.
        """
        current = self._get_watchable_state()
        if current == self._last_notified_state:
            return

        # When broker mirror is active, state-change notifications are emitted
        # by event handlers to keep ordering deterministic and avoid duplicates.
        if self._mirror_sub_id and self._mirror_queue is not None:
            self._last_notified_state = current
            return

        await self._notify_state_changes(current, source_label='IDE')

    # ════════════════════════════════════════════════════════════════
    # Desktop → Telegram Mirror (StreamBroker Subscriber)
    # ════════════════════════════════════════════════════════════════

    def _start_broker_mirror(self) -> None:
        """Subscribe to the StreamBroker and spawn a background task that
        forwards desktop-originated events to all authorized Telegram chats.

        Called once during _run_bot() after polling starts.
        """
        try:
            broker = StreamBroker.get_instance()
            self._mirror_sub_id, self._mirror_queue = broker.subscribe()
            self._mirror_task = asyncio.ensure_future(self._broker_mirror_loop())
            print(f"🪞 [Telegram] Broker mirror started (sub={self._mirror_sub_id})")
        except Exception as e:
            print(f"⚠️ [Telegram] Failed to start broker mirror: {e}")

    def _stop_broker_mirror(self) -> None:
        """Unsubscribe from the StreamBroker and cancel the mirror task.

        Called during bot shutdown.
        """
        if self._mirror_task and not self._mirror_task.done():
            self._mirror_task.cancel()
            self._mirror_task = None
        if self._mirror_sub_id:
            try:
                broker = StreamBroker.get_instance()
                broker.unsubscribe(self._mirror_sub_id)
            except Exception:
                pass
            self._mirror_sub_id = None
        self._mirror_queue = None
        print(f"🪞 [Telegram] Broker mirror stopped")

    async def _broker_mirror_loop(self) -> None:
        """Background task: poll the broker queue and dispatch events.

        Runs on the bridge's asyncio event loop. Uses a short async sleep
        between polls to yield control and avoid busy-waiting. Events are
        raw SSE strings that need parsing before dispatch.
        """
        POLL_INTERVAL = 0.15  # seconds — responsive without busy-spin
        while True:
            try:
                # Drain all available events in a non-blocking burst
                events_processed = 0
                while self._mirror_queue is not None:
                    try:
                        raw_sse = self._mirror_queue.get_nowait()
                    except queue.Empty:
                        break

                    # Echo guard: skip ALL events while Telegram is streaming
                    if self._telegram_streaming:
                        continue

                    event_type, data = self._parse_sse_event(raw_sse)
                    if event_type:
                        await self._mirror_dispatch(event_type, data)
                        events_processed += 1

                await asyncio.sleep(POLL_INTERVAL)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning(f"[Telegram Mirror] Loop error: {e}")
                await asyncio.sleep(1.0)  # Back off on errors

    @staticmethod
    def _parse_sse_event(raw: str) -> tuple:
        """Parse a raw SSE string into (event_type, data_dict).

        SSE format:  event: <type>\\ndata: <json>\\n\\n

        Returns:
            (event_type, data_dict) on success.
            (None, {}) if the string is malformed or a heartbeat.
        """
        event_type = None
        data_str = None

        for line in raw.split('\n'):
            line = line.strip()
            if line.startswith('event:'):
                event_type = line[6:].strip()
            elif line.startswith('data:'):
                data_str = line[5:].strip()

        if not event_type or event_type == 'heartbeat':
            return (None, {})

        data = {}
        if data_str:
            try:
                data = json.loads(data_str)
            except (json.JSONDecodeError, TypeError):
                data = {"raw": data_str}

        return (event_type, data)

    async def _mirror_dispatch(self, event_type: str, data: dict) -> None:
        """Route a parsed broker event to the appropriate mirror handler.

        Only handles events relevant to mirroring. All others are silently
        ignored to keep Telegram noise-free.
        """
        try:
            if event_type == 'user_message':
                await self._mirror_user_message(data)
            elif event_type == 'start':
                await self._mirror_stream_start(data)
            elif event_type in ('text_delta', 'delta'):
                self._mirror_accumulate_text(data)
            elif event_type == 'thought_start':
                await self._mirror_thought_start(data)
            elif event_type == 'thought_delta':
                self._mirror_accumulate_thought(data)
            elif event_type == 'thought_end':
                await self._mirror_thought_end(data)
            elif event_type == 'agent_done':
                await self._mirror_agent_done(data)
            elif event_type == 'agent_change':
                await self._mirror_agent_change(data)
            elif event_type == 'done':
                await self._mirror_stream_done(data)
            elif event_type == 'error':
                await self._mirror_stream_error(data)
            elif event_type == 'tool_start':
                await self._mirror_tool_start(data)
            elif event_type in ('bridge_state_delta', 'bridge_state_snapshot'):
                await self._mirror_bridge_state_event(data)
            elif event_type == 'bridge_command_ack':
                await self._mirror_command_ack(data)
            elif event_type == 'heartbeat_beat_summary':
                await mirror_heartbeat_beat_summary(data=data, settings=self._read_telegram_settings(), send_text=self._mirror_send_to_all)
        except Exception as e:
            logger.warning(f"[Telegram Mirror] Dispatch error for '{event_type}': {e}")

    # ── Mirror Event Handlers ────────────────────────────────────────

    async def _mirror_bridge_state_event(self, data: dict) -> None:
        """Mirror bridge state updates (e.g., chat/mode/agent/relay) to Telegram."""
        current = self._state_from_event_payload(data)
        if not current:
            return

        source = str((data or {}).get('source') or '').strip().lower()
        source_label = 'IDE'
        if source.endswith('.telegram') or '.telegram.' in source:
            source_label = 'Telegram'

        await self._notify_state_changes(current, source_label=source_label)

    async def _mirror_command_ack(self, data: dict) -> None:
        """Mirror important command ACK events that are not represented in state deltas."""
        if not isinstance(data, dict):
            return

        command = str(data.get('command') or '').strip().lower()
        if command != 'agent.role.update':
            return

        details = data.get('details') if isinstance(data.get('details'), dict) else {}
        source = str(data.get('source') or '').strip().lower()
        origin = str(details.get('origin') or '').strip().lower()

        if not origin:
            if source.endswith('.telegram') or '.telegram.' in source:
                origin = 'telegram'
            elif source.endswith('.ide') or '.ide.' in source:
                origin = 'ide'

        if origin == 'telegram':
            return

        safe_agent = _html.escape(str(details.get('agent_id') or 'unknown')[:80], quote=False)
        safe_role = _html.escape(str(details.get('role_id') or 'unknown')[:80], quote=False)

        if bool(data.get('ok')):
            text = (
                '🎭 <b>Role updated (IDE)</b>\n'
                '━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n'
                f'🤖 Agent: <code>{safe_agent}</code>\n'
                f'🧩 Role: <code>{safe_role}</code>'
            )
        else:
            safe_err = _html.escape(str(data.get('error') or 'Unknown error')[:180], quote=False)
            text = (
                '❌ <b>Role update failed (IDE)</b>\n'
                '━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n'
                f'🤖 Agent: <code>{safe_agent}</code>\n'
                f'🧩 Role: <code>{safe_role}</code>\n'
                f'⚠️ Error: <code>{safe_err}</code>'
            )

        await self._mirror_send_to_all(text)

    async def _mirror_user_message(self, data: dict) -> None:
        """Mirror a desktop user message to Telegram.

        Sent when the IDE user sends a message via /api/send.
        """
        source = data.get('source', 'desktop')
        if source == 'telegram':
            return  # Never echo Telegram's own messages

        message = data.get('message', '')
        chat_file = data.get('chat_file', '')
        if not message:
            return

        # Truncate for Telegram display
        preview = message[:500]
        if len(message) > 500:
            preview += "…"

        safe_preview = _html.escape(preview, quote=False)
        safe_chat = _html.escape(
            chat_file.replace('.json', '') if chat_file else 'default',
            quote=False,
        )

        text = (
            f"💻 <b>Desktop Message</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📂 <code>{safe_chat}</code>\n\n"
            f"{safe_preview}"
        )

        await self._mirror_send_to_all(text)

    async def _mirror_stream_start(self, data: dict) -> None:
        """Handle an AI stream starting from the desktop.

        Sends a brief "Agent is working..." indicator to Telegram.
        Also tracks the session so /stop from Telegram can abort
        desktop-initiated streams.
        """
        # Reset accumulators for new stream
        self._mirror_accumulator = ""
        self._mirror_thought_accumulator = ""
        self._mirror_thought_msg_id = None
        self._mirror_thought_start_time = 0.0

        # Track session so /stop can target it
        _sid = data.get('session_id')
        if _sid:
            self.state.active_session_id = _sid
        self.state.is_streaming = True

        # Extract agent name from the active stream info
        broker = StreamBroker.get_instance()
        info = broker.get_active_stream_info()
        agent_name = (info or {}).get('agent_name', '') if info else ''
        self._mirror_agent_label = agent_name or 'AI'

        safe_agent = _html.escape(self._mirror_agent_label, quote=False)
        text = f"🤔 <b>{safe_agent}</b> is working (Desktop)…"

        # Send indicator and store message ID for later editing
        chat_ids = self.auth.get_authorized_chat_ids()
        for cid in chat_ids:
            try:
                msg = await self._app.bot.send_message(
                    chat_id=cid,
                    text=text,
                    parse_mode="HTML",
                )
                # Store the last status msg for potential edit on done
                self._mirror_status_msg_id = msg.message_id
            except Exception:
                pass

    def _mirror_accumulate_text(self, data: dict) -> None:
        """Accumulate text deltas from a desktop AI stream.

        The ContentStreamParser emits text_delta with key 'chunk'.
        Some providers may use 'delta' or 'content' instead.
        """
        text = data.get('chunk', '') or data.get('delta', '') or data.get('content', '')
        if text:
            self._mirror_accumulator += text

    def _mirror_accumulate_thought(self, data: dict) -> None:
        """Accumulate thought deltas from a desktop AI stream.

        The ContentStreamParser emits thought_delta with key 'chunk'.
        """
        text = data.get('chunk', '') or data.get('delta', '') or data.get('content', '')
        if text:
            self._mirror_thought_accumulator += text

    async def _mirror_flush_text(self) -> None:
        """Flush accumulated mirror text as a Telegram message.

        Called before thought_start to preserve ordering: text that arrived
        before a thought block is sent as its own message so it appears
        above the thought indicator — matching TelegramStreamConsumer.
        """
        text = self._mirror_accumulator.strip()
        self._mirror_accumulator = ""
        if not text:
            return

        from server.engine.telegram_streaming import (
            sanitize_for_telegram,
            format_code_blocks,
        )

        safe_text = sanitize_for_telegram(text)
        formatted = format_code_blocks(safe_text)
        safe_agent = _html.escape(self._mirror_agent_label or 'AI', quote=False)
        msg_text = (
            f"💻 <b>{safe_agent}</b> (Desktop)\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{formatted}"
        )

        MAX_LEN = 3800
        if len(msg_text) > MAX_LEN:
            msg_text = msg_text[:MAX_LEN] + "\n\n<i>… (truncated)</i>"

        sent = False
        if self._mirror_status_msg_id:
            chat_ids = self.auth.get_authorized_chat_ids()
            for cid in chat_ids:
                try:
                    await self._app.bot.edit_message_text(
                        chat_id=cid,
                        message_id=self._mirror_status_msg_id,
                        text=msg_text,
                        parse_mode="HTML",
                    )
                    sent = True
                except Exception:
                    try:
                        await self._app.bot.send_message(
                            chat_id=cid, text=msg_text, parse_mode="HTML",
                        )
                        sent = True
                    except Exception:
                        pass
        if not sent:
            await self._mirror_send_to_all(msg_text)
        self._mirror_status_msg_id = None

    async def _mirror_thought_start(self, data: dict) -> None:
        """Handle thought_start during desktop mirror.

        Flushes any pending text accumulator so message ordering is
        preserved, then sends a '💭 Thinking…' indicator that will be
        finalized by _mirror_thought_end with duration and an expandable
        accordion button — matching TelegramStreamConsumer behavior.
        """
        # Flush pending text to preserve ordering (text appears above thought)
        had_text = bool(self._mirror_accumulator.strip())
        if had_text:
            await self._mirror_flush_text()

        # Reset thought state
        self._mirror_thought_accumulator = ""
        self._mirror_thought_start_time = time.time()

        label = data.get('thinking_label', 'Thinking')
        safe_label = _html.escape(label, quote=False)
        indicator = f"💭 <i>{safe_label}…</i>"

        # If status msg exists and no text was flushed, reuse it as
        # the thought indicator (avoids orphan "working…" message).
        if self._mirror_status_msg_id and not had_text:
            chat_ids = self.auth.get_authorized_chat_ids()
            for cid in chat_ids:
                try:
                    await self._app.bot.edit_message_text(
                        chat_id=cid,
                        message_id=self._mirror_status_msg_id,
                        text=indicator,
                        parse_mode="HTML",
                    )
                    self._mirror_thought_msg_id = self._mirror_status_msg_id
                except Exception:
                    try:
                        msg = await self._app.bot.send_message(
                            chat_id=cid, text=indicator, parse_mode="HTML",
                        )
                        self._mirror_thought_msg_id = msg.message_id
                    except Exception:
                        pass
            self._mirror_status_msg_id = None
        else:
            # Send new thought indicator message
            self._mirror_thought_msg_id = None
            chat_ids = self.auth.get_authorized_chat_ids()
            for cid in chat_ids:
                try:
                    msg = await self._app.bot.send_message(
                        chat_id=cid, text=indicator, parse_mode="HTML",
                    )
                    self._mirror_thought_msg_id = msg.message_id
                except Exception:
                    pass

    async def _mirror_thought_end(self, data: dict) -> None:
        """Finalize a thought message with duration, char count, and accordion button.

        Stores thought content in self._thought_store so the existing
        _cb_thought_toggle callback can expand/collapse it — identical
        to how TelegramStreamConsumer finalizes thoughts.
        """
        content = self._mirror_thought_accumulator.strip()
        duration_s = (
            time.time() - self._mirror_thought_start_time
            if self._mirror_thought_start_time > 0 else 0.0
        )
        label = data.get('thinking_label', 'Thinking')
        char_count = len(content)

        if not self._mirror_thought_msg_id:
            # No indicator message to finalize — reset and return
            self._mirror_thought_accumulator = ""
            self._mirror_thought_start_time = 0.0
            return

        msg_id = self._mirror_thought_msg_id
        safe_label = _html.escape(label, quote=False)
        summary = f"💭 <i>{safe_label} ({duration_s:.1f}s)</i>  · {char_count:,} chars"

        # Store in thought_store for accordion toggle (shared with consumer)
        if content:
            self._thought_store[msg_id] = {
                'label': label,
                'duration_s': duration_s,
                'content': content,
            }

        # Build expandable "Show thoughts" button
        show_kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(
                "▶ Show thoughts",
                callback_data=f"thought:s:{msg_id}",
            )]
        ]) if content else None

        # Edit indicator to final summary with button
        chat_ids = self.auth.get_authorized_chat_ids()
        for cid in chat_ids:
            try:
                await self._app.bot.edit_message_text(
                    chat_id=cid,
                    message_id=msg_id,
                    text=summary,
                    parse_mode="HTML",
                    reply_markup=show_kb,
                )
            except Exception:
                pass

        # Reset thought state
        self._mirror_thought_msg_id = None
        self._mirror_thought_accumulator = ""
        self._mirror_thought_start_time = 0.0

    async def _mirror_finalize_pending_thought(self) -> None:
        """Finalize any in-progress thought that hasn't received thought_end.

        Called from _mirror_agent_done and _mirror_stream_done to handle
        the edge case where the stream ends mid-thought.
        """
        if self._mirror_thought_msg_id:
            await self._mirror_thought_end({'thinking_label': 'Thinking'})

    async def _mirror_tool_start(self, data: dict) -> None:
        """Optionally notify about tool usage during a desktop stream.

        Only sends for significant tools to avoid noise.
        """
        tool = data.get('tool', '')
        if not tool:
            return

        # Only mirror notable tools (file writes, commands, web)
        notable = {'write_file', 'execute_command', 'run_command', 'web_search', 'create_file'}
        if tool not in notable:
            return

        safe_tool = _html.escape(tool, quote=False)
        file_info = data.get('file', '')
        cmd_info = data.get('command', '')
        detail = ''
        if file_info:
            detail = f"\n📄 <code>{_html.escape(str(file_info)[:80], quote=False)}</code>"
        elif cmd_info:
            detail = f"\n⌨️ <code>{_html.escape(str(cmd_info)[:80], quote=False)}</code>"

        text = f"🔧 <i>{safe_tool}</i>{detail}"

        await self._mirror_send_to_all(text)

    async def _mirror_agent_done(self, data: dict) -> None:
        """Flush accumulated text for a completed agent in a handoff chain.

        Called when an intermediate agent finishes before the next agent starts.
        Thoughts are already sent as individual messages (via thought_start/end),
        so this method only handles the remaining text — matching the per-message
        experience the TelegramStreamConsumer provides.
        """
        # Finalize any in-progress thought that didn't receive thought_end
        await self._mirror_finalize_pending_thought()

        response_text = self._mirror_accumulator.strip()
        self._mirror_accumulator = ""
        self._mirror_thought_accumulator = ""

        agent_name = data.get('agent', self._mirror_agent_label or 'AI')
        handoff_to = data.get('handoff_to', '')

        if not response_text:
            # No text output — clear the status msg
            if self._mirror_status_msg_id:
                chat_ids = self.auth.get_authorized_chat_ids()
                for cid in chat_ids:
                    try:
                        await self._app.bot.edit_message_text(
                            chat_id=cid,
                            message_id=self._mirror_status_msg_id,
                            text=f"✅ <b>{_html.escape(agent_name, quote=False)}</b> finished (no text output)",
                            parse_mode="HTML",
                        )
                    except Exception:
                        pass
                self._mirror_status_msg_id = None
            return

        from server.engine.telegram_streaming import (
            sanitize_for_telegram,
            format_code_blocks,
        )

        safe_text = sanitize_for_telegram(response_text)
        formatted = format_code_blocks(safe_text)

        MAX_BODY = 3600
        if len(formatted) > MAX_BODY:
            formatted = formatted[:MAX_BODY] + "\n\n<i>… (truncated — view full in IDE)</i>"

        safe_agent = _html.escape(agent_name, quote=False)
        safe_handoff = _html.escape(handoff_to, quote=False) if handoff_to else ''
        footer = f"✅ {safe_agent} done"
        if safe_handoff:
            footer += f" · handing off to <b>{safe_handoff}</b>"

        full_msg = (
            f"💻 <b>{safe_agent}</b> (Desktop)\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{formatted}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{footer}"
        )

        sent = False
        if self._mirror_status_msg_id:
            chat_ids = self.auth.get_authorized_chat_ids()
            for cid in chat_ids:
                try:
                    await self._app.bot.edit_message_text(
                        chat_id=cid,
                        message_id=self._mirror_status_msg_id,
                        text=full_msg,
                        parse_mode="HTML",
                    )
                    sent = True
                except Exception:
                    try:
                        await self._app.bot.send_message(
                            chat_id=cid,
                            text=full_msg,
                            parse_mode="HTML",
                        )
                        sent = True
                    except Exception:
                        pass

        if not sent:
            await self._mirror_send_to_all(full_msg)

        self._mirror_status_msg_id = None

    async def _mirror_agent_change(self, data: dict) -> None:
        """Handle agent handoff notification during desktop streaming.

        Resets accumulators for the new agent and sends a handoff banner,
        mirroring the TelegramStreamConsumer._on_agent_change behavior.
        A fresh "working…" status message is created for the incoming agent.
        """
        new_agent = data.get('agent_name', data.get('agent_slug', 'unknown'))
        prev_agent = data.get('previous_agent', self._mirror_agent_label or 'unknown')

        safe_new = _html.escape(new_agent, quote=False)
        safe_prev = _html.escape(prev_agent, quote=False)

        # Reset accumulators for the new agent
        self._mirror_accumulator = ""
        self._mirror_thought_accumulator = ""
        self._mirror_thought_msg_id = None
        self._mirror_thought_start_time = 0.0
        self._mirror_agent_label = new_agent

        # Send handoff banner
        text = (
            f"🔄 <b>Handoff: {safe_prev} → {safe_new}</b> (Desktop)\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        )
        await self._mirror_send_to_all(text)

        # Send new "working..." status for the incoming agent
        status_text = f"🤔 <b>{safe_new}</b> is working (Desktop)…"
        chat_ids = self.auth.get_authorized_chat_ids()
        for cid in chat_ids:
            try:
                msg = await self._app.bot.send_message(
                    chat_id=cid,
                    text=status_text,
                    parse_mode="HTML",
                )
                self._mirror_status_msg_id = msg.message_id
            except Exception:
                pass

    async def _mirror_stream_done(self, data: dict) -> None:
        """Send the accumulated AI response to Telegram when a desktop stream finishes.

        Thoughts are already sent as individual accordion messages (via
        thought_start/end), so this method only handles the remaining text.
        """
        # Finalize any in-progress thought that didn't receive thought_end
        await self._mirror_finalize_pending_thought()

        response_text = self._mirror_accumulator.strip()
        self._mirror_accumulator = ""
        self._mirror_thought_accumulator = ""

        if not response_text:
            # Stream ended with no text (might be tool-only or cancelled)
            if self._mirror_status_msg_id:
                chat_ids = self.auth.get_authorized_chat_ids()
                for cid in chat_ids:
                    try:
                        await self._app.bot.edit_message_text(
                            chat_id=cid,
                            message_id=self._mirror_status_msg_id,
                            text=f"✅ <b>{_html.escape(self._mirror_agent_label, quote=False)}</b> finished (no text output)",
                            parse_mode="HTML",
                        )
                    except Exception:
                        pass
            self._mirror_status_msg_id = None

            # Clear session tracking so /stop doesn't target a stale session
            self.state.active_session_id = None
            self.state.is_streaming = False
            return

        # Format the response for Telegram
        from server.engine.telegram_streaming import (
            sanitize_for_telegram,
            format_code_blocks,
        )

        # Build duration string if available
        duration_ms = data.get('duration_ms', 0) or data.get('elapsed_ms', 0)
        tokens = data.get('total_tokens', 0) or data.get('tokens', 0)
        footer_parts = []
        if duration_ms:
            footer_parts.append(f"{duration_ms / 1000:.1f}s")
        if tokens:
            footer_parts.append(f"{tokens:,} tokens")
        safe_agent = _html.escape(self._mirror_agent_label, quote=False)
        footer = f"✅ Done · {safe_agent}"
        if footer_parts:
            footer += f" · {' · '.join(footer_parts)}"

        safe_text = sanitize_for_telegram(response_text)
        formatted = format_code_blocks(safe_text)

        MAX_BODY = 3600
        if len(formatted) > MAX_BODY:
            formatted = formatted[:MAX_BODY] + "\n\n<i>… (truncated — view full response in IDE)</i>"

        full_msg = (
            f"💻 <b>Desktop Response</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{formatted}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{footer}"
        )

        # Try to edit the "working..." indicator first, fall back to new message
        sent = False
        if self._mirror_status_msg_id:
            chat_ids = self.auth.get_authorized_chat_ids()
            for cid in chat_ids:
                try:
                    await self._app.bot.edit_message_text(
                        chat_id=cid,
                        message_id=self._mirror_status_msg_id,
                        text=full_msg,
                        parse_mode="HTML",
                    )
                    sent = True
                except Exception:
                    # Edit failed (message too old, deleted, etc.) — send new
                    try:
                        await self._app.bot.send_message(
                            chat_id=cid,
                            text=full_msg,
                            parse_mode="HTML",
                        )
                        sent = True
                    except Exception:
                        pass

        if not sent:
            await self._mirror_send_to_all(full_msg)

        self._mirror_status_msg_id = None

        # Clear session tracking so /stop doesn't target a stale session
        self.state.active_session_id = None
        self.state.is_streaming = False

    async def _mirror_stream_error(self, data: dict) -> None:
        """Notify Telegram of a desktop stream error."""
        error_msg = data.get('message', 'Unknown error')
        safe_err = _html.escape(str(error_msg)[:500], quote=False)
        safe_agent = _html.escape(self._mirror_agent_label or 'AI', quote=False)

        text = (
            f"❌ <b>Desktop Error</b> · {safe_agent}\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"{safe_err}"
        )

        # Try to edit the status indicator, else send new
        if self._mirror_status_msg_id:
            chat_ids = self.auth.get_authorized_chat_ids()
            for cid in chat_ids:
                try:
                    await self._app.bot.edit_message_text(
                        chat_id=cid,
                        message_id=self._mirror_status_msg_id,
                        text=text,
                        parse_mode="HTML",
                    )
                except Exception:
                    try:
                        await self._app.bot.send_message(
                            chat_id=cid,
                            text=text,
                            parse_mode="HTML",
                        )
                    except Exception:
                        pass
        else:
            await self._mirror_send_to_all(text)

        self._mirror_status_msg_id = None
        self._mirror_accumulator = ""
        self._mirror_thought_accumulator = ""

        # Clear session tracking so /stop doesn't target a stale session
        self.state.active_session_id = None
        self.state.is_streaming = False

    async def _mirror_send_to_all(self, text: str) -> None:
        """Send an HTML message to all authorized Telegram chats.

        Best-effort delivery — failures are logged but do not raise.
        """
        chat_ids = self.auth.get_authorized_chat_ids()
        for cid in chat_ids:
            try:
                await self._app.bot.send_message(
                    chat_id=cid,
                    text=text,
                    parse_mode="HTML",
                )
            except Exception as e:
                logger.debug(f"[Telegram Mirror] Send to {cid} failed: {e}")

    # ════════════════════════════════════════════════════════════════
    # Auth Guard
    # ════════════════════════════════════════════════════════════════

    def _is_authorized(self, chat_id: int) -> bool:
        """Check if a chat_id is authorized. Returns False silently for security."""
        return self.auth.is_chat_authorized(chat_id)

    async def _require_auth(self, update: Update) -> bool:
        """
        Check authorization. If unauthorized, silently ignore (security invariant S2).
        Returns True if authorized, False if not.
        """
        chat_id = update.effective_chat.id
        if self._is_authorized(chat_id):
            return True

        # Security: Do NOT reply to unauthorized users (prevents probing)
        # Exception: if they're in the whitelist but session expired, hint at /start
        authorized_ids = self.auth.get_authorized_chat_ids()
        if chat_id in authorized_ids:
            # Session expired — safe to hint since they're already bound
            await update.message.reply_text(
                "🔐 Session expired. Please re-authenticate with /start <code>TOTP_CODE</code>",
                parse_mode="HTML",
            )
        # For completely unknown chat IDs: total silence (anti-hijack invariant S2)
        return False

    # ════════════════════════════════════════════════════════════════
    # Command Handlers
    # ════════════════════════════════════════════════════════════════

    async def _handle_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """
        /start [TOTP_CODE] — Authenticate with a 6-digit TOTP code.
        If no code is provided, show instructions.
        """
        chat_id = update.effective_chat.id
        args = context.args  # e.g., /start 123456 → args = ['123456']

        if not args:
            # No code provided — show instructions
            await update.message.reply_text(
                "🔐 <b>HyperRelay Authentication</b>\n\n"
                "To connect, enter your 6-digit code from Google Authenticator:\n\n"
                "<code>/start 123456</code>\n\n"
                "If you haven't set up authentication yet, go to:\n"
                "<b>HyperRelay Settings → Telegram Bridge → Show QR Code</b>\n"
                "and scan it with your authenticator app.",
                parse_mode="HTML",
            )
            return

        code = args[0].strip()

        # Validate code format
        if not code.isdigit() or len(code) != 6:
            await update.message.reply_text(
                "❌ <b>Error</b>\nInvalid code format. Please enter exactly 6 digits:\n"
                "<code>/start 123456</code>",
                parse_mode="HTML",
            )
            return

        # Validate TOTP
        try:
            is_valid = self.auth.validate_totp(chat_id, code)
        except TelegramAuthError as e:
            await update.message.reply_text(f"🔒 {str(e)}")
            return

        if is_valid:
            await update.message.reply_text(
                "✅ <b>Authenticated!</b> You're connected to HyperRelay.\n\n"
                "Type /help for commands or /menu to get started.",
                parse_mode="HTML",
            )
        else:
            await update.message.reply_text(
                "❌ <b>Error</b>\nInvalid code. Please check your authenticator app "
                "and try again.\n\n"
                "⏰ Codes refresh every 30 seconds.",
                parse_mode="HTML",
            )

    async def _handle_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show current bridge state including active role."""
        if not await self._require_auth(update):
            return

        snap = self.state.snapshot()
        mode_labels = {
            "strict_chat": "🚫 Strictly Chat",
            "chat": "💬 Chat",
            "code": "🔧 Code",
            "heartbeat": "🫀 Heartbeat",
            "semiauto": "🔁 Semi-Auto",
            "auto": "⚡ Auto",
        }
        relay_str = "🟢 ON" if snap["relay"] else "🔴 OFF"
        streaming_str = "🟢 Streaming" if snap["streaming"] else "⚪ Idle"

        pending = snap.get("pending_approval")
        approval_str = "⚠️ Pending" if pending else "✅ None"

        # Fetch active agent's role
        role_display = "default"
        if snap['agent']:
            try:
                import httpx as _httpx
                async with _httpx.AsyncClient(timeout=_httpx.Timeout(3.0)) as client:
                    resp = await client.get(
                        f"http://localhost:{self.server_port}/api/agents?include_disabled=true"
                    )
                    if resp.status_code == 200:
                        body = resp.json()
                        for a in body.get('agents', []):
                            if a.get('id') == snap['agent']:
                                role_display = a.get('role_id', 'default')
                                break
            except Exception:
                pass  # Non-critical — show default

        safe_role = _html.escape(role_display, quote=False)

        text = (
            "📊 <b>HyperRelay Status</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"🌐 Bridge: {'🟢 Connected' if snap.get('connection_healthy', True) else '🔴 Reconnecting (' + str(snap.get('reconnect_attempts', 0)) + ')'}\n"
            f"📂 Chat: <code>{snap['chat']}</code>\n"
            f"🤖 Agent: <code>{snap['agent'] or 'none'}</code>\n"
            f"🎭 Role: <code>{safe_role}</code>\n"
            f"⚡ Mode: {mode_labels.get(snap['mode'], snap['mode'])}\n"
            f"🔗 Relay: {relay_str}\n"
            f"📡 State: {streaming_str}\n"
            f"🛡️ Approval: {approval_str}\n"
        )
        if pending:
            tool = pending.get('tool', 'unknown')
            text += f"   └─ Tool: <code>{_html.escape(tool, quote=False)}</code>\n"
        if snap["session"]:
            text += f"🔑 Session: <code>{snap['session'][:16]}...</code>\n"
        if snap["handoff_chain"]:
            text += f"🔗 Chain: {' → '.join(snap['handoff_chain'])}\n"
        if snap["agent"]:
            heartbeat_status = await fetch_heartbeat_status(self.server_port, snap["agent"], snap["chat"])
            if heartbeat_status.get("ok"):
                text += build_heartbeat_status_block(heartbeat_status, agent_id=snap["agent"], chat_file=snap["chat"])

        back_kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Refresh", callback_data="menu:status"),
             InlineKeyboardButton("↩️ Menu", callback_data="menu:back")],
        ])
        await update.message.reply_text(text, parse_mode="HTML", reply_markup=back_kb)

    async def _handle_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show command reference."""
        if not await self._require_auth(update):
            return

        text = (
            "📖 <b>HyperRelay Telegram Bridge</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "<b>Commands:</b>\n"
            "/menu — Open navigation menu\n"
            "/chat — Switch conversation\n"
            "/mode — Change interaction mode\n"
            "/llm — Switch LLM provider\n"
            "/relay — Toggle relay on/off\n"
            "/settings — View configuration\n"
            "/context — Context usage & checkpoints\n"
            "/status — Connection status\n"
            "/stop — Emergency stop\n"
            "/history — Load recent messages\n"
            "/revert [last|message_id] — Preview + confirm rollback\n"
            "/disconnect — Unbind this Telegram chat\n"
            "/bridge_restart — Restart Telegram bridge\n"
            "/server_restart RESTART_SERVER — Restart HyperRelay server\n"
            "/files — Browse project files\n"
            "/dashboard — Project health dashboard\n"
            "/grep — Search code in project\n"
            "/pin — Bookmark snippets\n"
            "/approve [task_id] — Approve a Heartbeat task\n"
            "/reject [task_id] [reason] — Reject a Heartbeat task\n"
            "/help — This help message\n\n"
            "<b>Sending Messages:</b>\n"
            "Just type normally — your message is sent to the active AI agent.\n"
            "Use ➕ New button (in /chat) to create a new conversation.\n\n"
            "<b>Approvals:</b>\n"
            "When a tool needs approval, tap ✅ or ❌ on the inline buttons.\n"
            "Auto mode skips approval. 5-min timeout auto-rejects.\n"
            "Heartbeat tasks: use /approve or /reject from Telegram.\n\n"
            "<b>Modes:</b>\n"
            "• <b>Chat</b> — Conversation only, no file tools\n"
            "• <b>Code</b> — Code generation and file editing\n"
            "• <b>Heartbeat</b> — Autonomous background beats on a timer\n"
            "• <b>Semi-Auto</b> — Asks before destructive tools\n"
            "• <b>Auto</b> \u2014 Full autonomous, tools auto-approved\n"
        )
        nav_kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📊 Menu", callback_data="menu:back"),
             InlineKeyboardButton("📊 Status", callback_data="menu:status")],
        ])
        await update.message.reply_text(text, parse_mode="HTML", reply_markup=nav_kb)

    async def _handle_stop(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """
        Emergency stop. Always works, even during streaming.
        Calls /api/agent/v1/stop on the HyperRelay server and
        optionally disables relay to prevent further handoffs.
        """
        if not await self._require_auth(update):
            return

        # ── Phase 1: Stop heartbeat daemon if in heartbeat mode ──────
        # Check heartbeat FIRST regardless of active_session_id, because
        # when a beat is in-flight the session is set but the heartbeat
        # daemon must still be killed to prevent future beats.
        heartbeat_was_stopped = False
        mode_switched_to = None
        if self.state.interaction_mode == 'heartbeat':
            heartbeat_status = await fetch_heartbeat_status(self.server_port, self.state.current_agent_id, self.state.current_chat)
            if heartbeat_session_is_active(heartbeat_status):
                hb_result = await execute_heartbeat_stop(self.server_port, self.state.current_agent_id, self.state.current_chat, force=False)
                heartbeat_was_stopped = hb_result.get('ok', False)
                print(f"🛑 [Telegram] Heartbeat daemon stopped (ok={heartbeat_was_stopped})")
            # Switch mode away from heartbeat
            fallback = 'auto'
            try:
                saved = read_session_state(self.relay_dir)
                saved_mode = saved.get('mode', '')
                if saved_mode and saved_mode != 'heartbeat' and saved_mode in ('strict_chat', 'chat', 'code', 'semiauto', 'auto'):
                    fallback = saved_mode
                else:
                    tg_settings = self._read_telegram_settings() or {}
                    fallback = tg_settings.get('default_interaction_mode', 'auto')
                    if fallback not in ('strict_chat', 'chat', 'code', 'semiauto', 'auto'):
                        fallback = 'auto'
            except Exception:
                fallback = 'auto'
            try:
                set_mode_state(self.relay_dir, self.server_port, fallback)
                mode_switched_to = fallback
                print(f"⚡ [Telegram] Mode switched from heartbeat → {fallback}")
            except Exception as e:
                print(f"⚠️ [Telegram] Failed to switch mode from heartbeat after stop: {e}")

        # ── Phase 2: Kill active session / in-flight stream ──────────
        session_id = self.state.active_session_id
        session_stopped = False
        if session_id:
            if self._active_consumer:
                self._active_consumer.cancel_stream()
                self._active_consumer = None
            relay_was_on = self.state.relay_enabled
            result = await execute_emergency_stop(
                server_port=self.server_port,
                session_id=session_id,
                relay_enabled=relay_was_on,
            )
            session_stopped = result.get('ok', False)
            self.state.is_streaming = False
            self.state.active_session_id = None
            self.state.streaming_text = ""
            self.state.streaming_agent = ""
            self.state.pending_approval = None
            with self.state._lock:
                self.state._active_handoff_chain = []

        # ── Phase 3: Check idle heartbeat (no active session, no mode) ─
        if not heartbeat_was_stopped and not session_id:
            heartbeat_status = await fetch_heartbeat_status(self.server_port, self.state.current_agent_id, self.state.current_chat)
            if heartbeat_session_is_active(heartbeat_status):
                hb_result = await execute_heartbeat_stop(self.server_port, self.state.current_agent_id, self.state.current_chat, force=False)
                heartbeat_was_stopped = hb_result.get('ok', False)
                print(f"🛑 [Telegram] Idle heartbeat daemon stopped (ok={heartbeat_was_stopped})")
            elif not session_id:
                await update.message.reply_text("⚪ Nothing is running.")
                return

        # ── Phase 4: Emit remote_stop SSE for frontend cleanup ───────
        StreamBroker.get_instance().broadcast_command_ack(
            command="remote_stop",
            ok=heartbeat_was_stopped or session_stopped,
            source="telegram._handle_stop.combined",
            details={
                "agent_id": self.state.current_agent_id,
                "chat_file": self.state.current_chat,
                "session_id": session_id or "",
                "heartbeat_stopped": heartbeat_was_stopped,
            },
        )

        # ── Phase 5: Reply to user ───────────────────────────────────
        mode_labels = {'strict_chat': 'Strictly Chat', 'chat': 'Chat', 'code': 'Code', 'semiauto': 'Semi-Auto', 'auto': 'Auto'}
        if heartbeat_was_stopped:
            text = "🛑 <b>Heartbeat stopped.</b>"
            if mode_switched_to:
                text += f"\n⚡ Mode switched to <b>{mode_labels.get(mode_switched_to, mode_switched_to)}</b>."
            if session_stopped:
                text += "\n🧹 In-flight generation also halted."
        elif session_stopped:
            text = "🛑 <b>Stop requested.</b>\nGeneration will be halted."
        else:
            text = "🛑 <b>Stop requested.</b>"

        await update.message.reply_text(text, parse_mode="HTML")
        print(f"🛑 [Telegram] Stop completed by chat {update.effective_chat.id} (heartbeat={heartbeat_was_stopped}, session={session_stopped}, mode={mode_switched_to})")

    # ════════════════════════════════════════════════════════════════
    # Message Handler
    # ════════════════════════════════════════════════════════════════

    async def _handle_text_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """
        Handle incoming text messages. Forwards to HyperRelay's /api/agent/v1/chat
        and streams the SSE response back as chunked Telegram messages.
        """
        if not await self._require_auth(update):
            return

        user_text = update.message.text
        if not user_text or not user_text.strip():
            return

        # --- Two-step action handler (e.g. "New Chat" name prompt) ---
        # M8: Per-chat state — pending_action is intrinsically per-chat now
        _cid = update.effective_chat.id
        _cs = self._get_chat_state(_cid)

        if _cs.pending_action == "create_chat":
            _cs.pending_action = None
            _cs.pending_payload = None
            chat_name = user_text.strip()
            await self._create_chat_from_telegram(update, chat_name)
            return

        if _cs.pending_action == "search_chat":
            _cs.pending_action = None
            _cs.pending_payload = None
            _cs.chat_search = user_text.strip()
            _cs.chat_page = 0
            keyboard = await self._build_chat_keyboard(_cid)
            safe_q = _html.escape(_cs.chat_search[:30], quote=False)
            await update.message.reply_text(
                f"💬 <b>Chats matching</b> \"<code>{safe_q}</code>\"",
                parse_mode="HTML",
                reply_markup=keyboard,
            )
            return

        if _cs.pending_action == "load_history":
            _cs.pending_action = None
            _cs.pending_payload = None
            try:
                count = int(user_text.strip())
                count = max(1, min(count, 50))
            except ValueError:
                await update.message.reply_text(
                    "⚠️ Please enter a number between 1 and 50.",
                    parse_mode="HTML",
                )
                return
            await self._load_and_send_history(_cid, count)
            return

        if _cs.pending_action == "files_search":
            _cs.pending_action = None
            _cs.pending_payload = None
            _cs.files_search = user_text.strip()
            _cs.files_page = 0
            _cs.files_cwd = ""  # Search across all directories
            keyboard = await self._build_files_keyboard(_cid)
            safe_q = _html.escape(_cs.files_search[:30], quote=False)
            if keyboard:
                await update.message.reply_text(
                    f"📁 <b>Project Files</b> 🔒\n"
                    f"🔍 Filter: <code>{safe_q}</code>",
                    parse_mode="HTML",
                    reply_markup=keyboard,
                )
            else:
                await update.message.reply_text(
                    f"❌ No files found matching \"<code>{safe_q}</code>\"",
                    parse_mode="HTML",
                )
            return

        if _cs.pending_action == "grep_query":
            _cs.pending_action = None
            _cs.pending_payload = None
            await self._execute_grep(update, user_text.strip())
            return

        if _cs.pending_action == "pin_save":
            _cs.pending_action = None
            _cs.pending_payload = None
            await self._save_pin(update, user_text.strip())
            return

        if _cs.pending_action == "set_soft_limit":
            _cs.pending_action = None
            _cs.pending_payload = None
            await self._apply_custom_soft_limit(update, user_text.strip())
            return

        if _cs.pending_action in {
            "confirm_disconnect",
            "confirm_bridge_restart",
            "confirm_server_restart",
            "confirm_revert",
        }:
            await update.message.reply_text(
                "⚠️ An admin action is awaiting confirmation.\n"
                "Use the inline buttons in the pending prompt, or /menu to cancel.",
                parse_mode="HTML",
            )
            return

        # Guard: no agent selected
        if not self.state.current_agent_id:
            await update.message.reply_text(
                "⚠️ No agent selected. Use /llm to pick an LLM first.",
                parse_mode="HTML",
            )
            return

        # Atomic input locking: prevent concurrent streams
        if not self.state.try_lock_streaming():
            await update.message.reply_text(
                "⏳ AI is responding... please wait.\n"
                "Use /stop to cancel.",
            )
            return

        chat_id = update.effective_chat.id

        print(f"📨 [Telegram] Message from chat {chat_id}: {user_text[:80]}...")

        # Send receipt notification (transitions: receipt → thinking → response)
        status_msg_id = None
        try:
            safe_agent = _html.escape(
                self.state.current_agent_id or 'AI', quote=False
            )
            safe_chat = _html.escape(
                self.state.current_chat or 'default', quote=False
            )
            receipt_msg = await self._app.bot.send_message(
                chat_id=chat_id,
                text=f"📨 <b>Received</b> · <code>{safe_agent}</code> · 📂 <code>{safe_chat}</code>",
                parse_mode="HTML",
            )
            status_msg_id = receipt_msg.message_id
        except Exception:
            pass  # Non-critical — stream will still work

        # Persist user message to the chat file so it appears in the web UI.
        # Mirrors what the frontend does via API.sendMessage() → /api/send.
        try:
            import httpx as _httpx
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(10.0)) as _client:
                await _client.post(
                    f"http://localhost:{self.server_port}/api/send",
                    json={
                        "message": user_text,
                        "target": self.state.current_agent_id or "telegram",
                        "chat": self.state.current_chat,
                        "source": "telegram",
                    },
                )
        except Exception as e:
            print(f"⚠️ [Telegram] Failed to mirror message to web chat: {e}")

        # Read current config for stream settings
        settings = self.config

        # Create a stream consumer for this request
        consumer = TelegramStreamConsumer(
            chat_id=chat_id,
            bot=self._app.bot,
            state=self.state,
            config=settings,
            server_port=self.server_port,
            relay_dir=self.relay_dir,
            status_msg_id=status_msg_id,
            thought_store=self._thought_store,
            bridge_ref=self,
        )
        self._active_consumer = consumer
        self._telegram_streaming = True  # Echo guard: suppress broker mirror while TG streams

        try:
            await consumer.send_and_stream(
                user_text=user_text,
                chat_file=self.state.current_chat,
                agent_id=self.state.current_agent_id,
                mode=self.state.interaction_mode,
            )
        except Exception as e:
            print(f"❌ [Telegram] Stream error: {e}")
            import traceback
            traceback.print_exc()
            try:
                await update.message.reply_text(
                    f"❌ <b>Error</b>\n{self._truncate(str(e), 500)}",
                    parse_mode="HTML",
                )
            except Exception:
                pass
        finally:
            self._telegram_streaming = False
            self._cleanup_streaming_state()

    # ════════════════════════════════════════════════════════════════
    # Photo Message Handler
    # ════════════════════════════════════════════════════════════════

    async def _handle_photo_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """
        Handle incoming photo messages from Telegram.

        Downloads the highest-resolution photo, saves it to relay/attachments/,
        mirrors the message + base64 attachment to /api/send (chat history),
        then triggers AI streaming via send_and_stream with a lightweight
        path-only attachment reference (no redundant base64 in the SSE payload).
        """
        if not await self._require_auth(update):
            return

        # Guard: no agent selected
        if not self.state.current_agent_id:
            await update.message.reply_text(
                "⚠️ No agent selected. Use /llm to pick an LLM first.",
                parse_mode="HTML",
            )
            return

        # Atomic input locking
        if not self.state.try_lock_streaming():
            await update.message.reply_text(
                "⏳ AI is responding... please wait.\nUse /stop to cancel.",
            )
            return

        chat_id = update.effective_chat.id
        caption = update.message.caption or ""

        # Get the highest resolution photo (last in the array)
        photo = update.message.photo[-1]  # PhotoSize with largest dimensions

        try:
            # Download photo from Telegram servers
            tg_file = await photo.get_file()

            # Save to relay/attachments/ directory
            import os
            import uuid
            attachments_dir = os.path.join(self.relay_dir, "attachments")
            os.makedirs(attachments_dir, exist_ok=True)

            file_ext = ".jpg"
            if tg_file.file_path:
                _ext = os.path.splitext(tg_file.file_path)[1].lower()
                if _ext in ('.png', '.jpg', '.jpeg', '.webp', '.gif'):
                    file_ext = _ext

            filename = f"telegram_{uuid.uuid4().hex[:12]}{file_ext}"
            local_path = os.path.join(attachments_dir, filename)

            await tg_file.download_to_drive(local_path)
            print(f"🖼️ [Telegram] Photo saved: {local_path} ({photo.width}x{photo.height})")

            # Build full attachment payload (with base64) for /api/send mirror.
            # /api/send decodes the data URI, saves to disk, and stores a
            # lightweight record in chat history (path + mime, NO base64).
            import base64
            with open(local_path, "rb") as img_f:
                b64_data = base64.b64encode(img_f.read()).decode("utf-8")

            mime_map = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                        ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}
            mime_type = mime_map.get(file_ext, "image/jpeg")

            send_attachment = {
                "type": "image",
                "path": f"relay/attachments/{filename}",
                "mime_type": mime_type,
                "data": f"data:{mime_type};base64,{b64_data}",
            }

            user_text = caption.strip() if caption.strip() else "What's in this image?"

            # Send receipt notification
            status_msg_id = None
            try:
                safe_agent = _html.escape(
                    self.state.current_agent_id or 'AI', quote=False
                )
                receipt_msg = await self._app.bot.send_message(
                    chat_id=chat_id,
                    text=f"📨🖼️ <b>Image received</b> · <code>{safe_agent}</code>",
                    parse_mode="HTML",
                )
                status_msg_id = receipt_msg.message_id
            except Exception:
                pass

            # Persist user message + attachment to web chat history via /api/send.
            # This saves the base64 to disk and stores the lightweight record.
            try:
                import httpx as _httpx
                async with _httpx.AsyncClient(timeout=_httpx.Timeout(10.0)) as _client:
                    await _client.post(
                        f"http://localhost:{self.server_port}/api/send",
                        json={
                            "message": user_text,
                            "target": self.state.current_agent_id or "telegram",
                            "chat": self.state.current_chat,
                            "source": "telegram",
                            "attachments": [send_attachment],
                        },
                    )
            except Exception as e:
                print(f"⚠️ [Telegram] Failed to mirror photo message to web chat: {e}")

            # Free the large base64 string — no longer needed after /api/send.
            del b64_data, send_attachment

            # Build a lightweight attachment reference for the SSE payload.
            # The LLM bridge resolves the image from disk using the path field;
            # it never reads base64 from the SSE payload. This keeps the POST
            # body small (~200 bytes instead of ~322KB).
            sse_attachment = {
                "type": "image",
                "path": f"relay/attachments/{filename}",
                "mime": mime_type,
            }

            # Stream the AI response via the standard consumer (with retry,
            # HTTPX_SSE check, and proper cleanup — same path as text messages).
            consumer = TelegramStreamConsumer(
                chat_id=chat_id,
                bot=self._app.bot,
                state=self.state,
                config=self.config,
                server_port=self.server_port,
                relay_dir=self.relay_dir,
                status_msg_id=status_msg_id,
                thought_store=self._thought_store,
                bridge_ref=self,
            )
            self._active_consumer = consumer
            self._telegram_streaming = True  # Echo guard: suppress broker mirror while TG streams

            try:
                await consumer.send_and_stream(
                    user_text=user_text,
                    chat_file=self.state.current_chat,
                    agent_id=self.state.current_agent_id,
                    mode=self.state.interaction_mode,
                    image_attachments=[sse_attachment],
                )
            except Exception as e:
                print(f"❌ [Telegram] Photo stream error: {e}")
                import traceback
                traceback.print_exc()
                try:
                    await update.message.reply_text(
                        f"❌ <b>Error</b>\n{self._truncate(str(e), 500)}",
                        parse_mode="HTML",
                    )
                except Exception:
                    pass

        except Exception as e:
            print(f"❌ [Telegram] Photo handling error: {e}")
            import traceback
            traceback.print_exc()
            try:
                await update.message.reply_text(
                    f"❌ <b>Error processing image</b>\n{_html.escape(str(e)[:300], quote=False)}",
                    parse_mode="HTML",
                )
            except Exception:
                pass
        finally:
            self._telegram_streaming = False
            self._cleanup_streaming_state()

    # ════════════════════════════════════════════════════════════════
    # Chat Creation Helper
    # ════════════════════════════════════════════════════════════════

    async def _create_chat_from_telegram(self, update: Update, chat_name: str) -> None:
        """Create a new chat via POST /api/chats, switch to it, and confirm."""
        import httpx as _httpx
        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                resp = await client.post(
                    f"http://localhost:{self.server_port}/api/chats",
                    json={"name": chat_name},
                )
                if resp.status_code == 200:
                    body = resp.json()
                    filename = body.get("file", f"{chat_name}.json")
                    self._suppress_fields.add('chat')
                    try:
                        set_chat_state(
                            self.relay_dir,
                            self.server_port,
                            filename,
                            require_bridge_running=True,
                        )
                    except Exception as e:
                        self._suppress_fields.discard('chat')
                        await update.message.reply_text(
                            "⚠️ <b>Chat created, but switch failed</b>\n"
                            f"<code>{_html.escape(filename, quote=False)}</code>\n"
                            f"Error: {_html.escape(str(e)[:180], quote=False)}",
                            parse_mode="HTML",
                        )
                        return
                    safe_name = _html.escape(filename, quote=False)
                    keyboard = await self._build_chat_keyboard(update.effective_chat.id)
                    await update.message.reply_text(
                        f"✅ Created & switched to <code>{safe_name}</code>",
                        parse_mode="HTML",
                        reply_markup=keyboard,
                    )
                    print(f"📂 [Telegram] Created new chat: {filename}")
                else:
                    error = resp.json().get("error", f"HTTP {resp.status_code}")
                    await update.message.reply_text(
                        f"❌ <b>Error</b>\nFailed to create chat: {_html.escape(str(error), quote=False)}",
                        parse_mode="HTML",
                    )
        except Exception as e:
            await update.message.reply_text(
                f"❌ <b>Error</b>\nFailed to create chat: {_html.escape(str(e)[:200], quote=False)}",
                parse_mode="HTML",
            )

    # ════════════════════════════════════════════════════════════════
    # M3: Menu & Control Commands
    # ════════════════════════════════════════════════════════════════

    async def _handle_menu(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Main control panel with inline keyboard grid."""
        if not await self._require_auth(update):
            return
        self._clear_pending_action(update.effective_chat.id)
        keyboard = self._build_menu_keyboard()
        await update.message.reply_text(
            "📊 <b>HyperRelay Control Panel</b>",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    async def _handle_chat(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show chat file selector."""
        if not await self._require_auth(update):
            return
        _cid = update.effective_chat.id
        _cs = self._clear_pending_action(_cid)
        _cs.chat_page = 0
        _cs.chat_search = ""
        keyboard = await self._build_chat_keyboard(_cid)
        await update.message.reply_text(
            "💬 <b>Select a Chat</b>",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    async def _handle_mode(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show interaction mode selector."""
        if not await self._require_auth(update):
            return
        keyboard = self._build_mode_keyboard()
        current = self.state.interaction_mode
        mode_labels = {"strict_chat": "Strictly Chat", "chat": "Chat", "code": "Code", "heartbeat": "Heartbeat", "semiauto": "Semi-Auto", "auto": "Auto"}
        await update.message.reply_text(
            f"⚡ <b>Interaction Mode</b> (current: {mode_labels.get(current, current)})",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    async def _handle_llm(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show LLM provider selector."""
        if not await self._require_auth(update):
            return
        keyboard = await self._build_llm_keyboard()
        if keyboard is None:
            await update.message.reply_text(
                "⚠️ Could not read provider list from config.",
                parse_mode="HTML",
            )
            return
        current = self.state.current_agent_id
        safe_current = _html.escape(current or "none", quote=False)
        await update.message.reply_text(
            f"🤖 <b>Select LLM</b> (current: <code>{safe_current}</code>)",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    async def _handle_relay(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show relay toggle button."""
        if not await self._require_auth(update):
            return
        keyboard = self._build_relay_keyboard()
        relay_str = "🟢 ON" if self.state.relay_enabled else "🔴 OFF"
        await update.message.reply_text(
            f"🔗 <b>Relay</b>: {relay_str}",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    async def _handle_settings(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show Telegram bridge settings toggles."""
        if not await self._require_auth(update):
            return
        keyboard = self._build_settings_keyboard()
        if keyboard is None:
            await update.message.reply_text(
                "⚠️ Could not read Telegram settings from config.",
                parse_mode="HTML",
            )
            return
        await update.message.reply_text(
            "⚙️ <b>Telegram Settings</b>",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    async def _handle_history(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show history count selector."""
        if not await self._require_auth(update):
            return
        self._clear_pending_action(update.effective_chat.id)
        keyboard = self._build_history_keyboard()
        await update.message.reply_text(
            "📜 <b>Load Recent Messages</b>",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    async def _handle_context(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show context usage stats, checkpoint info, and soft limit controls."""
        if not await self._require_auth(update):
            return
        text, keyboard = await self._build_context_panel()
        await update.message.reply_text(text, parse_mode="HTML", reply_markup=keyboard)

    async def _handle_disconnect(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Prompt to unbind the current Telegram chat from HyperRelay."""
        if not await self._require_auth(update):
            return

        chat_id = update.effective_chat.id
        cs = self._clear_pending_action(chat_id)
        cs.pending_action = "confirm_disconnect"
        cs.pending_payload = {"chat_id": int(chat_id)}

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("⚠️ Yes, disconnect", callback_data="admin:disconnect_confirm"),
                InlineKeyboardButton("↩️ Cancel", callback_data="admin:cancel"),
            ]
        ])
        await update.message.reply_text(
            "🔌 <b>Disconnect this Telegram chat?</b>\n\n"
            "This removes this chat from the authorized whitelist.\n"
            "You can reconnect later with <code>/start 123456</code>.",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    async def _handle_bridge_restart(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Prompt to restart only the Telegram bridge process."""
        if not await self._require_auth(update):
            return

        chat_id = update.effective_chat.id
        cs = self._clear_pending_action(chat_id)
        cs.pending_action = "confirm_bridge_restart"
        cs.pending_payload = {"delay_ms": 750}

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🔄 Restart bridge", callback_data="admin:bridge_restart_confirm"),
                InlineKeyboardButton("↩️ Cancel", callback_data="admin:cancel"),
            ]
        ])
        await update.message.reply_text(
            "🔄 <b>Restart Telegram bridge?</b>\n\n"
            "This restarts the Telegram sidecar only (not the full HyperRelay server).",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    async def _handle_server_restart(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Prompt to restart the full HyperRelay server with explicit phrase gating."""
        if not await self._require_auth(update):
            return

        args = context.args or []
        if not args or str(args[0]).strip() != "RESTART_SERVER":
            await update.message.reply_text(
                "🛑 <b>Server restart is protected.</b>\n\n"
                "Use: <code>/server_restart RESTART_SERVER</code>\n"
                "Then confirm on the inline prompt.",
                parse_mode="HTML",
            )
            return

        delay_ms = 1500
        if len(args) >= 2:
            try:
                delay_s = float(str(args[1]).strip())
                delay_ms = int(delay_s * 1000)
            except Exception:
                delay_ms = 1500
        delay_ms = max(500, min(delay_ms, 15000))

        chat_id = update.effective_chat.id
        cs = self._clear_pending_action(chat_id)
        cs.pending_action = "confirm_server_restart"
        cs.pending_payload = {"delay_ms": delay_ms}

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🛑 Restart server", callback_data="admin:server_restart_confirm"),
                InlineKeyboardButton("↩️ Cancel", callback_data="admin:cancel"),
            ]
        ])
        await update.message.reply_text(
            "🛑 <b>Confirm full HyperRelay server restart</b>\n\n"
            f"Delay: <b>{delay_ms} ms</b>\n"
            "The current process will exit and relaunch automatically.",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    async def _handle_revert(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Preview a chat revert and require explicit confirmation before execution."""
        if not await self._require_auth(update):
            return

        chat_id = update.effective_chat.id
        cs = self._clear_pending_action(chat_id)

        chat_file = self.state.current_chat or "default.json"
        requested_target = (context.args[0].strip() if context.args else "last")

        import httpx as _httpx

        history: List[Dict[str, Any]] = []
        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(10.0)) as client:
                history_resp = await client.get(
                    f"http://localhost:{self.server_port}/api/history",
                    params={"chat": chat_file},
                )
                if history_resp.status_code != 200:
                    await update.message.reply_text(
                        f"❌ Failed to load chat history (HTTP {history_resp.status_code}).",
                        parse_mode="HTML",
                    )
                    return
                payload = history_resp.json()
                history = payload if isinstance(payload, list) else []
        except Exception as e:
            await update.message.reply_text(
                f"❌ <b>Error</b>\n{_html.escape(str(e)[:240], quote=False)}",
                parse_mode="HTML",
            )
            return

        revertable = [
            m for m in history
            if isinstance(m, dict)
            and m.get("id")
            and not (m.get("role") == "system" and m.get("system_event"))
        ]
        if not revertable:
            await update.message.reply_text(
                "⚠️ No revertable messages found in the active chat.",
                parse_mode="HTML",
            )
            return

        target_message: Optional[Dict[str, Any]] = None
        if requested_target.lower() == "last":
            target_message = revertable[-1]
        else:
            target_message = next(
                (m for m in revertable if str(m.get("id", "")).strip() == requested_target),
                None,
            )
            if target_message is None:
                safe_id = _html.escape(requested_target[:80], quote=False)
                await update.message.reply_text(
                    "⚠️ Message ID not found in this chat.\n"
                    f"Requested: <code>{safe_id}</code>\n"
                    "Tip: use <code>/revert last</code> to revert from the latest message.",
                    parse_mode="HTML",
                )
                return

        target_id = str(target_message.get("id", "")).strip()
        if not target_id:
            await update.message.reply_text(
                "❌ Could not determine a valid target message for revert.",
                parse_mode="HTML",
            )
            return

        preview_body: Dict[str, Any] = {}
        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(20.0)) as client:
                preview_resp = await client.post(
                    f"http://localhost:{self.server_port}/api/revert/preview",
                    json={"message_id": target_id, "chat": chat_file},
                )
                if preview_resp.status_code != 200:
                    err_text = _html.escape(preview_resp.text[:250], quote=False)
                    await update.message.reply_text(
                        f"❌ Revert preview failed (HTTP {preview_resp.status_code})\n"
                        f"<code>{err_text}</code>",
                        parse_mode="HTML",
                    )
                    return
                preview_body = preview_resp.json() if isinstance(preview_resp.json(), dict) else {}
        except Exception as e:
            await update.message.reply_text(
                f"❌ <b>Preview error</b>\n{_html.escape(str(e)[:240], quote=False)}",
                parse_mode="HTML",
            )
            return

        if preview_body.get("status") != "success":
            err = _html.escape(str(preview_body.get("error", "Unknown error"))[:240], quote=False)
            await update.message.reply_text(
                f"❌ Revert preview failed\n<code>{err}</code>",
                parse_mode="HTML",
            )
            return

        impacts = preview_body.get("impact", [])
        if not isinstance(impacts, list):
            impacts = []
        artifacts_meta = preview_body.get("artifacts_affected", {})
        if not isinstance(artifacts_meta, dict):
            artifacts_meta = {}
        checkpoints_meta = preview_body.get("checkpoints_affected", {})
        if not isinstance(checkpoints_meta, dict):
            checkpoints_meta = {}

        artifact_count = int(artifacts_meta.get("count", 0) or 0)
        checkpoint_count = int(checkpoints_meta.get("count", 0) or 0)

        impact_lines: List[str] = []
        for row in impacts[:6]:
            if not isinstance(row, dict):
                continue
            file_name = _html.escape(str(row.get("file", ""))[:72], quote=False)
            action = _html.escape(str(row.get("action", "REVERT")), quote=False)
            stats = _html.escape(str(row.get("stats", "")), quote=False)
            line = f"• <code>{file_name}</code> → {action}"
            if stats:
                line += f" ({stats})"
            impact_lines.append(line)
        if len(impacts) > len(impact_lines):
            impact_lines.append(f"• …and {len(impacts) - len(impact_lines)} more file(s)")

        safe_chat = _html.escape(chat_file, quote=False)
        safe_target = _html.escape(target_id[:24], quote=False)
        preview_text = (
            "⏪ <b>Revert Preview</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📂 Chat: <code>{safe_chat}</code>\n"
            f"🧷 Target message: <code>{safe_target}</code>\n"
            f"🗂️ Files impacted: <b>{len(impacts)}</b>\n"
            f"🧠 Checkpoints impacted: <b>{checkpoint_count}</b>\n"
            f"🧹 Artifacts impacted: <b>{artifact_count}</b>"
        )
        if impact_lines:
            preview_text += "\n\n" + "\n".join(impact_lines)
        preview_text += "\n\n⚠️ Confirm to apply this rollback."
        if len(preview_text) > 3900:
            preview_text = preview_text[:3900] + "\n…"

        cs.pending_action = "confirm_revert"
        cs.pending_payload = {
            "message_id": target_id,
            "chat": chat_file,
        }

        confirm_kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("⏪ Apply Revert", callback_data="admin:revert_confirm"),
                InlineKeyboardButton("↩️ Cancel", callback_data="admin:cancel"),
            ]
        ])
        await update.message.reply_text(
            preview_text,
            parse_mode="HTML",
            reply_markup=confirm_kb,
        )

    # ════════════════════════════════════════════════════════════════
    # Heartbeat Task Approval via Telegram
    # ════════════════════════════════════════════════════════════════

    async def _handle_heartbeat_approve(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """/approve [task_id] — Approve a waiting Heartbeat task. Omit task_id to auto-approve the only waiting task."""
        if not await self._require_auth(update):
            return

        agent_id = self.state.current_agent_id
        chat_file = self.state.current_chat or "default.json"
        if not agent_id:
            await update.message.reply_text("⚠️ No active agent. Use /status to check.", parse_mode="HTML")
            return

        task_id = context.args[0].strip() if context.args else None
        if not task_id:
            status = await fetch_heartbeat_status(self.server_port, agent_id, chat_file)
            waiting = extract_waiting_tasks(status) if status.get("ok") else []
            if len(waiting) == 0:
                await update.message.reply_text("✅ No Heartbeat tasks waiting for approval.", parse_mode="HTML")
                return
            if len(waiting) > 1:
                lines = ["⚠️ <b>Multiple tasks waiting — specify a task_id:</b>\n"]
                for t in waiting:
                    tid = _html.escape(str(t.get("task_id") or "?"), quote=False)
                    title = _html.escape(str(t.get("title") or t.get("description") or "")[:80], quote=False)
                    lines.append(f"• <code>/approve {tid}</code> — {title}")
                await update.message.reply_text("\n".join(lines), parse_mode="HTML")
                return
            task_id = str(waiting[0].get("task_id") or "")

        result = await execute_heartbeat_approve(self.server_port, agent_id, task_id)
        if result.get("ok"):
            safe_id = _html.escape(task_id[:40], quote=False)
            await update.message.reply_text(f"✅ <b>Approved</b> Heartbeat task <code>{safe_id}</code>", parse_mode="HTML")
        else:
            error = _html.escape(str(result.get("error", "unknown"))[:200], quote=False)
            await update.message.reply_text(f"❌ <b>Approve failed:</b> {error}", parse_mode="HTML")

    async def _handle_heartbeat_reject(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """/reject [task_id] [reason] — Reject a waiting Heartbeat task. Omit task_id to auto-reject the only waiting task."""
        if not await self._require_auth(update):
            return

        agent_id = self.state.current_agent_id
        chat_file = self.state.current_chat or "default.json"
        if not agent_id:
            await update.message.reply_text("⚠️ No active agent. Use /status to check.", parse_mode="HTML")
            return

        args = list(context.args or [])
        task_id = None
        reason = "Rejected via Telegram"

        if args:
            task_id = args[0].strip()
            if len(args) > 1:
                reason = " ".join(args[1:])

        if not task_id:
            status = await fetch_heartbeat_status(self.server_port, agent_id, chat_file)
            waiting = extract_waiting_tasks(status) if status.get("ok") else []
            if len(waiting) == 0:
                await update.message.reply_text("✅ No Heartbeat tasks waiting for approval.", parse_mode="HTML")
                return
            if len(waiting) > 1:
                lines = ["⚠️ <b>Multiple tasks waiting — specify a task_id:</b>\n"]
                for t in waiting:
                    tid = _html.escape(str(t.get("task_id") or "?"), quote=False)
                    title = _html.escape(str(t.get("title") or t.get("description") or "")[:80], quote=False)
                    lines.append(f"• <code>/reject {tid}</code> — {title}")
                await update.message.reply_text("\n".join(lines), parse_mode="HTML")
                return
            task_id = str(waiting[0].get("task_id") or "")

        result = await execute_heartbeat_reject(self.server_port, agent_id, task_id, reason=reason)
        if result.get("ok"):
            safe_id = _html.escape(task_id[:40], quote=False)
            await update.message.reply_text(f"🚫 <b>Rejected</b> Heartbeat task <code>{safe_id}</code>", parse_mode="HTML")
        else:
            error = _html.escape(str(result.get("error", "unknown"))[:200], quote=False)
            await update.message.reply_text(f"❌ <b>Reject failed:</b> {error}", parse_mode="HTML")

    # ════════════════════════════════════════════════════════════════
    # Context Management Helpers
    # ════════════════════════════════════════════════════════════════

    async def _fetch_agent_model(self) -> str:
        """Resolve the model string for the currently active agent.

        Queries /api/agents to map agent_id → model. Returns empty string
        on failure (the context stats endpoint will use its own default).
        """
        agent_id = self.state.current_agent_id
        if not agent_id:
            return ""
        try:
            import httpx as _httpx
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(3.0)) as client:
                resp = await client.get(
                    f"http://localhost:{self.server_port}/api/agents?include_disabled=true"
                )
                if resp.status_code == 200:
                    body = resp.json()
                    for a in body.get('agents', []):
                        if a.get('id') == agent_id:
                            return a.get('model', '')
        except Exception:
            pass
        return ""

    async def _fetch_context_stats(self) -> Optional[dict]:
        """Fetch context stats from POST /api/context/stats.

        Returns the full stats dict on success, None on failure.
        Uses the current chat and resolved agent model.
        """
        chat_file = self.state.current_chat or "default.json"
        model = await self._fetch_agent_model()
        try:
            import httpx as _httpx
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                resp = await client.post(
                    f"http://localhost:{self.server_port}/api/context/stats",
                    json={"chat": chat_file, "model": model or "gemini-2.0-flash-exp"},
                )
                if resp.status_code == 200:
                    return resp.json()
        except Exception as e:
            logger.warning(f"[Telegram] Failed to fetch context stats: {e}")
        return None

    async def _fetch_checkpoints_list(self) -> Optional[list]:
        """Fetch checkpoint list from POST /api/checkpoints/list.

        Returns a list of checkpoint dicts on success, None on failure.
        """
        chat_file = self.state.current_chat or "default.json"
        try:
            import httpx as _httpx
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                resp = await client.post(
                    f"http://localhost:{self.server_port}/api/checkpoints/list",
                    json={"chat": chat_file},
                )
                if resp.status_code == 200:
                    return resp.json()
        except Exception as e:
            logger.warning(f"[Telegram] Failed to fetch checkpoints: {e}")
        return None

    async def _fetch_checkpoint_content(self, checkpoint_num: int) -> Optional[dict]:
        """Fetch a specific checkpoint's content from POST /api/checkpoints/get.

        Returns the checkpoint dict on success, None on failure.
        """
        chat_file = self.state.current_chat or "default.json"
        try:
            import httpx as _httpx
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                resp = await client.post(
                    f"http://localhost:{self.server_port}/api/checkpoints/get",
                    json={"chat": chat_file, "checkpoint": checkpoint_num},
                )
                if resp.status_code == 200:
                    return resp.json()
        except Exception as e:
            logger.warning(f"[Telegram] Failed to fetch checkpoint {checkpoint_num}: {e}")
        return None

    async def _apply_custom_soft_limit(self, update: Update, raw_input: str) -> None:
        """Parse and apply a custom soft limit from free-text user input.

        Supports formats: '50000', '50k', '50K', '100000'.
        """
        text = raw_input.lower().strip()

        # Parse K/k suffix
        multiplier = 1
        if text.endswith('k'):
            text = text[:-1]
            multiplier = 1000

        try:
            value = int(float(text) * multiplier)
        except (ValueError, OverflowError):
            await update.message.reply_text(
                "⚠️ Invalid number. Please enter a value like <code>50000</code> or <code>50k</code>.\n"
                "Send /context to go back.",
                parse_mode="HTML",
            )
            return

        if value < 15000 or value > 2000000:
            await update.message.reply_text(
                "⚠️ Soft limit must be between 15K and 2M tokens.\n"
                "Send /context to go back.",
                parse_mode="HTML",
            )
            return

        # Fetch baseline for dynamic_min calculation
        stats = await self._fetch_context_stats()
        baseline = 0
        model_limit = 1000000
        if stats:
            # Use the comprehensive baseline_overhead from context_stats
            # (includes system_prompt, tools, memory, soul, skills, roles)
            baseline = stats.get('baseline_overhead', 0)
            model_limit = stats.get('model_limit', 1000000)

        # POST to /api/config/soft_limit
        import httpx as _httpx
        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                resp = await client.post(
                    f"http://localhost:{self.server_port}/api/config/soft_limit",
                    json={
                        "soft_limit": value,
                        "baseline_overhead": baseline,
                        "model_limit": model_limit,
                    },
                )
                if resp.status_code == 200:
                    body = resp.json()
                    actual = body.get('soft_limit', value)
                    display = f"{actual / 1000:.0f}K" if actual >= 1000 else str(actual)
                    print(f"📊 [Telegram] Custom soft limit set to {actual:,}")

                    # Build confirmation message with transparency
                    requested_display = f"{value / 1000:.0f}K" if value >= 1000 else str(value)
                    if actual > value:
                        # Backend adjusted the value — explain why
                        baseline_display = f"{baseline / 1000:.0f}K" if baseline >= 1000 else str(baseline)
                        confirm_msg = (
                            f"⚠️ Requested <b>{requested_display}</b>, adjusted to "
                            f"<b>{display}</b>\n"
                            f"<i>System overhead is ~{baseline_display} tokens. "
                            f"The minimum total budget must exceed this overhead "
                            f"to leave room for chat history.</i>"
                        )
                    else:
                        confirm_msg = f"✅ Soft limit set to <b>{display}</b> tokens"

                    # Show updated context panel
                    panel_text, keyboard = await self._build_context_panel()
                    await update.message.reply_text(
                        confirm_msg + "\n\n" + panel_text,
                        parse_mode="HTML",
                        reply_markup=keyboard,
                    )
                else:
                    error = resp.text[:200]
                    await update.message.reply_text(
                        f"❌ Failed to set soft limit: {_html.escape(error, quote=False)}",
                        parse_mode="HTML",
                    )
        except Exception as e:
            await update.message.reply_text(
                f"❌ Error: {_html.escape(str(e)[:200], quote=False)}",
                parse_mode="HTML",
            )

    async def _build_context_panel(self) -> tuple:
        """Build the context stats display text and keyboard.

        Returns (text: str, keyboard: InlineKeyboardMarkup).
        """
        stats = await self._fetch_context_stats()
        if stats is None:
            text = (
                "📊 <b>Context Stats</b>\n"
                "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                "⚠️ Could not fetch context stats.\n"
                "Server may be unreachable."
            )
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 Retry", callback_data="ctx:refresh")],
                [InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back")],
            ])
            return text, keyboard

        effective = stats.get('effective_tokens', 0)
        soft_limit = stats.get('soft_limit', 0)
        baseline = stats.get('baseline_overhead', 0)
        checkpoint_count = stats.get('checkpoint_count', 0)
        components = stats.get('components', {})
        has_manifest = stats.get('has_manifest', False)

        # Chat-only view (matching IDE context wheel format):
        # chat_tokens = effective - baseline, chat_budget = soft_limit - baseline
        chat_tokens = max(0, effective - baseline)
        chat_budget = max(1, soft_limit - baseline)
        chat_pct = min(100, (chat_tokens / chat_budget) * 100) if chat_budget > 0 else 0

        # Format token counts as compact K values
        def _fmt_k(tokens: int) -> str:
            if tokens >= 1000:
                return f"{tokens / 1000:.1f}K"
            return str(tokens)

        # Build progress bar (20 chars wide)
        pct_clamped = max(0, min(100, chat_pct))
        filled = round(pct_clamped / 5)
        bar = "█" * filled + "░" * (20 - filled)

        # Color indicator
        if chat_pct >= 85:
            color_icon = "🔴"
        elif chat_pct >= 60:
            color_icon = "🟡"
        else:
            color_icon = "🟢"

        safe_chat = _html.escape(self.state.current_chat or "default.json", quote=False)

        text = (
            "📊 <b>Context Usage</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📂 <code>{safe_chat}</code>\n\n"
            f"{color_icon} <b>{_fmt_k(chat_tokens)}</b> / <b>{_fmt_k(chat_budget)}</b> ({chat_pct:.0f}%)\n"
            f"<code>{bar}</code>\n\n"
        )

        # Token breakdown (only show non-zero components)
        breakdown_items = [
            ("system_prompt", "🧠 System Prompt"),
            ("chat_history", "💬 Chat History"),
            ("manifest", "📦 Checkpoint Manifest"),
            ("recent_messages", "📝 Recent Messages"),
            ("tools", "🔧 Tools"),
            ("skills", "🎯 Skills"),
            ("memories", "💾 Memories"),
            ("learning", "📖 Learning"),
            ("code_interaction", "📄 Code Tracker"),
            ("soul", "✨ Soul"),
        ]
        breakdown_lines = []
        for key, label in breakdown_items:
            val = components.get(key, 0)
            if val > 0:
                breakdown_lines.append(f"  {label}: <b>{_fmt_k(val)}</b>")

        if breakdown_lines:
            text += "<b>Token Breakdown:</b>\n"
            text += "\n".join(breakdown_lines) + "\n\n"

        # Checkpoint summary
        text += f"📦 <b>Checkpoints:</b> {checkpoint_count}\n"
        if has_manifest:
            manifest_tokens = components.get('manifest', 0)
            text += f"  └─ Active manifest: <b>{_fmt_k(manifest_tokens)}</b> tokens\n"

        # Soft limit info
        dynamic_min = stats.get('dynamic_min', 0)
        if dynamic_min > 0:
            text += f"\n⚙️ Soft Limit: <b>{_fmt_k(soft_limit)}</b> (min: {_fmt_k(dynamic_min)})"

        # Build keyboard
        buttons = [
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="ctx:refresh"),
                InlineKeyboardButton("📦 Checkpoints", callback_data="ctx:checkpoints"),
            ],
            [
                InlineKeyboardButton("⚙️ Adjust Limit", callback_data="ctx:adjust"),
            ],
            [
                InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back"),
            ],
        ]
        keyboard = InlineKeyboardMarkup(buttons)
        return text, keyboard

    def _build_soft_limit_keyboard(self, current_limit: int = 0) -> 'InlineKeyboardMarkup':
        """Build soft limit adjustment keyboard with presets and custom option.

        Args:
            current_limit: Current soft limit value for highlighting.
        """
        presets = [
            (15000, "15K"), (20000, "20K"), (40000, "40K"),
            (60000, "60K"), (80000, "80K"), (100000, "100K"),
        ]
        rows = []
        row = []
        for value, label in presets:
            display = f"✅ {label}" if value == current_limit else label
            row.append(InlineKeyboardButton(display, callback_data=f"ctxlim:{value}"))
            if len(row) == 3:
                rows.append(row)
                row = []
        if row:
            rows.append(row)

        rows.append([InlineKeyboardButton("✏️ Custom value", callback_data="ctxlim:custom")])
        rows.append([InlineKeyboardButton("↩️ Back to Context", callback_data="ctx:refresh")])
        return InlineKeyboardMarkup(rows)

    # ════════════════════════════════════════════════════════════════
    # Keyboard Builders
    # ════════════════════════════════════════════════════════════════

    def _build_menu_keyboard(self) -> 'InlineKeyboardMarkup':
        """Build the main control panel inline keyboard."""
        relay_label = "🔗 Relay: 🟢 ON" if self.state.relay_enabled else "🔗 Relay: 🔴 OFF"
        return InlineKeyboardMarkup([
            [
                InlineKeyboardButton("💬 Chat", callback_data="menu:chat"),
                InlineKeyboardButton("⚡ Mode", callback_data="menu:mode"),
                InlineKeyboardButton("🤖 LLM", callback_data="menu:llm"),
            ],
            [
                InlineKeyboardButton(relay_label, callback_data="menu:relay"),
                InlineKeyboardButton("⚙️ Settings", callback_data="menu:settings"),
            ],
            [
                InlineKeyboardButton("🎭 Roles", callback_data="menu:roles"),
                InlineKeyboardButton("📊 Context", callback_data="menu:context"),
                InlineKeyboardButton("📜 History", callback_data="menu:history"),
            ],
            [
                InlineKeyboardButton("📡 Status", callback_data="menu:status"),
            ],
            [
                InlineKeyboardButton("📁 Files", callback_data="menu:files"),
                InlineKeyboardButton("📈 Dashboard", callback_data="menu:dashboard"),
                InlineKeyboardButton("🔍 Grep", callback_data="menu:grep"),
                InlineKeyboardButton("📌 Pins", callback_data="menu:pins"),
            ],
        ])

    async def _build_chat_keyboard(self, chat_id: int) -> 'InlineKeyboardMarkup':
        """Build paginated, searchable chat selector via /api/chats."""
        PAGE_SIZE = 10
        cs = self._get_chat_state(chat_id)
        current = self.state.current_chat
        chat_files: list = []
        try:
            import httpx as _httpx
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                resp = await client.get(f"http://localhost:{self.server_port}/api/chats")
                if resp.status_code == 200:
                    body = resp.json()
                    if isinstance(body, dict):
                        chat_files = body.get('files', [])
                    elif isinstance(body, list):
                        chat_files = body
                    else:
                        chat_files = []
        except Exception as e:
            print(f"⚠️ [Telegram] Failed to fetch chat list: {e}")

        if not chat_files:
            chat_files = ["default.json"]

        # Sort alphabetically (server already sorts reverse; re-sort for consistency)
        chat_files = sorted(chat_files)

        # Apply search filter if active
        search = cs.chat_search
        if search:
            search_lower = search.lower()
            chat_files = [f for f in chat_files if search_lower in f.lower()]

        total = len(chat_files)

        # Clamp page to valid range
        max_page = max(0, (total - 1) // PAGE_SIZE)
        cs.chat_page = max(0, min(cs.chat_page, max_page))
        page = cs.chat_page
        start = page * PAGE_SIZE
        page_files = chat_files[start:start + PAGE_SIZE]

        # --- Top action row ---
        top_row = [
            InlineKeyboardButton("➕ New", callback_data="chat:__new__"),
            InlineKeyboardButton("🔍 Search", callback_data="chat:__search__"),
        ]
        buttons = [top_row]

        # Clear search indicator
        if search:
            safe_q = _html.escape(search[:20], quote=False)
            buttons.append([InlineKeyboardButton(
                f"✖️ Clear filter: \"{safe_q}\"",
                callback_data="chat:__clear__",
            )])

        # --- Chat file buttons for this page ---
        for fname in page_files:
            label = f"✅ {fname}" if fname == current else fname
            cb_data = f"chat:{fname}"
            if len(cb_data.encode('utf-8')) > 64:
                cb_data = f"chat:{fname[:50]}"
            row = [InlineKeyboardButton(label, callback_data=cb_data)]
            # Add delete button for non-active chats (safety: can't delete active)
            if fname != current:
                del_cb = f"chatdel:{fname}"
                if len(del_cb.encode('utf-8')) > 64:
                    del_cb = f"chatdel:{fname[:47]}"
                row.append(InlineKeyboardButton("🗑️", callback_data=del_cb))
            buttons.append(row)

        # --- Navigation row ---
        if total > PAGE_SIZE:
            nav_row = []
            if page > 0:
                nav_row.append(InlineKeyboardButton("◀️ Prev", callback_data="chat:__prev__"))
            nav_row.append(InlineKeyboardButton(
                f"{page + 1}/{max_page + 1} ({total})",
                callback_data="noop:",
            ))
            if page < max_page:
                nav_row.append(InlineKeyboardButton("▶️ Next", callback_data="chat:__next__"))
            buttons.append(nav_row)

        # Back to menu button (always last row)
        buttons.append([InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back")])
        return InlineKeyboardMarkup(buttons)

    def _build_mode_keyboard(self) -> 'InlineKeyboardMarkup':
        """Build interaction mode selector keyboard."""
        current = self.state.interaction_mode
        modes = [
            ("strict_chat", "🚫 Strictly Chat"),
            ("chat", "💬 Chat"),
            ("code", "🔧 Code"),
            ("heartbeat", "🫀 Heartbeat"),
            ("semiauto", "🔁 Semi-Auto"),
            ("auto", "⚡ Auto"),
        ]
        row1, row2, row3, row4 = [], [], [], []
        for mode_id, label in modes:
            display = f"✅ {label}" if mode_id == current else label
            btn = InlineKeyboardButton(display, callback_data=f"mode:{mode_id}")
            if mode_id == "strict_chat":
                row1.append(btn)
            elif mode_id in ("chat", "code"):
                row2.append(btn)
            elif mode_id == "heartbeat":
                row3.append(btn)
            else:
                row4.append(btn)
        return InlineKeyboardMarkup([row1, row2, row3, row4, [InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back")]])

    async def _build_llm_keyboard(self) -> Optional['InlineKeyboardMarkup']:
        """Build LLM selector keyboard via /api/agents (includes disabled for toggle control)."""
        agents: list = []
        try:
            import httpx as _httpx
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                resp = await client.get(
                    f"http://localhost:{self.server_port}/api/agents?include_disabled=true"
                )
                if resp.status_code == 200:
                    body = resp.json()
                    agents = body.get('agents', []) if isinstance(body, dict) else []
        except Exception as e:
            print(f"⚠️ [Telegram] Failed to fetch agent list: {e}")
            return None

        if not agents:
            return InlineKeyboardMarkup([
                [InlineKeyboardButton("⚠️ No agents configured", callback_data="noop:")]
            ])

        current = self.state.current_agent_id
        buttons = []
        for agent in agents:
            agent_id = agent.get('id', '')
            display_name = agent.get('name', agent_id)
            is_enabled = agent.get('enabled', True)
            is_active = agent_id == current

            # Select button: ✅ active, 🚫 disabled, or plain name
            if is_active:
                select_label = f"✅ {display_name}"
            elif not is_enabled:
                select_label = f"🚫 {display_name}"
            else:
                select_label = display_name
            select_cb = f"llm:{agent_id}"
            if len(select_cb.encode('utf-8')) > 64:
                select_cb = f"llm:{agent_id[:55]}"

            # Toggle button: 🟢 enabled → tap to disable, 🔴 disabled → tap to enable
            toggle_icon = "🟢" if is_enabled else "🔴"
            toggle_cb = f"llmtoggle:{agent_id}"
            if len(toggle_cb.encode('utf-8')) > 64:
                toggle_cb = f"llmtoggle:{agent_id[:49]}"

            select_btn = InlineKeyboardButton(select_label, callback_data=select_cb)
            toggle_btn = InlineKeyboardButton(toggle_icon, callback_data=toggle_cb)
            buttons.append([select_btn, toggle_btn])

        buttons.append([InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back")])
        return InlineKeyboardMarkup(buttons)

    def _build_relay_keyboard(self) -> 'InlineKeyboardMarkup':
        """Build relay toggle keyboard."""
        if self.state.relay_enabled:
            label = "🔴 Turn Relay OFF"
        else:
            label = "🟢 Turn Relay ON"
        return InlineKeyboardMarkup([
            [InlineKeyboardButton(label, callback_data="relay:toggle")],
            [InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back")],
        ])

    async def _build_roles_keyboard(self) -> Optional['InlineKeyboardMarkup']:
        """Build role selector keyboard for the currently active agent."""
        roles: list = []
        current_role_id: str = 'default'
        try:
            import httpx as _httpx
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                # Fetch available roles
                resp = await client.get(f"http://localhost:{self.server_port}/api/roles")
                if resp.status_code == 200:
                    body = resp.json()
                    roles = body.get('roles', []) if isinstance(body, dict) else []

                # Fetch current agent's role_id from full agent list
                resp2 = await client.get(
                    f"http://localhost:{self.server_port}/api/agents?include_disabled=true"
                )
                if resp2.status_code == 200:
                    body2 = resp2.json()
                    agents = body2.get('agents', []) if isinstance(body2, dict) else []
                    active_id = self.state.current_agent_id
                    for a in agents:
                        if a.get('id') == active_id:
                            current_role_id = a.get('role_id', 'default')
                            break
        except Exception as e:
            print(f"⚠️ [Telegram] Failed to fetch roles: {e}")
            return None

        if not roles:
            return InlineKeyboardMarkup([
                [InlineKeyboardButton("⚠️ No roles available", callback_data="noop:")],
                [InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back")],
            ])

        buttons = []
        for role in roles:
            role_id = role.get('id', '')
            role_name = role.get('name', role_id)
            is_active = role_id == current_role_id
            is_enabled = role.get('enabled', True)
            if not is_enabled:
                continue  # Skip disabled roles
            label = f"✅ {role_name}" if is_active else role_name
            cb_data = f"role:{role_id}"
            if len(cb_data.encode('utf-8')) > 64:
                cb_data = f"role:{role_id[:58]}"
            buttons.append([InlineKeyboardButton(label, callback_data=cb_data)])

        buttons.append([InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back")])
        return InlineKeyboardMarkup(buttons)

    def _build_settings_keyboard(self) -> Optional['InlineKeyboardMarkup']:
        """Build settings toggles keyboard from telegram config."""
        settings = self._read_telegram_settings()
        if settings is None:
            return None

        toggles = [
            ("show_thoughts", "💭 Show Thoughts"),
            ("show_tool_calls", "🔧 Show Tool Calls"),
            ("auto_approve_in_auto_mode", "⚡ Auto-Approve (Auto Mode)"),
            ("notification_sound", "🔊 Notification Sound"),
        ]
        buttons = []
        for key, label in toggles:
            is_on = settings.get(key, False)
            status = "✅ ON" if is_on else "❌ OFF"
            buttons.append([InlineKeyboardButton(
                f"{label}: {status}",
                callback_data=f"set:{key}",
            )])
        buttons.append([InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back")])
        return InlineKeyboardMarkup(buttons)

    def _build_history_keyboard(self) -> 'InlineKeyboardMarkup':
        """Build history count selector keyboard."""
        return InlineKeyboardMarkup([
            [
                InlineKeyboardButton("Last 4", callback_data="history:4"),
                InlineKeyboardButton("Last 8", callback_data="history:8"),
            ],
            [
                InlineKeyboardButton("Last 12", callback_data="history:12"),
                InlineKeyboardButton("Last 20", callback_data="history:20"),
            ],
            [
                InlineKeyboardButton("✏️ Custom count", callback_data="history:custom"),
            ],
            [
                InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back"),
            ],
        ])

    async def _load_and_send_history(self, chat_id: int, count: int) -> None:
        """Load the last N messages from the current chat and send to Telegram."""
        chat_file = self.state.current_chat
        if not chat_file:
            await self._app.bot.send_message(
                chat_id=chat_id,
                text="⚠️ No chat selected. Use /chat to pick one first.",
                parse_mode="HTML",
            )
            return

        # Fetch chat history via server API (handles all path resolution)
        import httpx as _httpx
        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(10.0)) as client:
                resp = await client.get(
                    f"http://localhost:{self.server_port}/api/history",
                    params={"chat": chat_file},
                )
                if resp.status_code != 200:
                    await self._app.bot.send_message(
                        chat_id=chat_id,
                        text=f"⚠️ Failed to load history (HTTP {resp.status_code})",
                        parse_mode="HTML",
                    )
                    return
                raw_history = resp.json()
        except Exception as e:
            await self._app.bot.send_message(
                chat_id=chat_id,
                text=f"❌ <b>Error</b>\nFailed to load chat: {_html.escape(str(e)[:200], quote=False)}",
                parse_mode="HTML",
            )
            return

        # Filter out system events
        messages = [
            m for m in raw_history
            if not (m.get('role') == 'system' and m.get('system_event'))
        ]

        if not messages:
            await self._app.bot.send_message(
                chat_id=chat_id,
                text="📜 No messages in this chat yet.",
                parse_mode="HTML",
            )
            return

        last_n = messages[-count:]
        actual = len(last_n)
        total = len(messages)

        header = (
            f"📜 <b>Recent Messages</b> (last {actual} of {total})\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        )
        current_text = header

        for msg in last_n:
            # Determine role from 'sender' (legacy) or 'role' (structured)
            sender = msg.get('sender') or ''
            role = msg.get('role') or ''
            if sender.lower() == 'user' or role == 'user':
                role_icon, role_label = "👤", "You"
            else:
                role_icon = "🤖"
                role_label = sender or msg.get('author', '') or "AI"

            # Extract text + thought parts from structured content or flat message
            text_parts: list = []
            thought_parts: list = []
            raw_content = msg.get('content', '')
            if isinstance(raw_content, list):
                for part in raw_content:
                    if isinstance(part, dict):
                        p_type = part.get('type', '')
                        p_text = part.get('text', '')
                        if p_type == 'thought' and p_text.strip():
                            thought_parts.append(p_text.strip())
                        elif p_type == 'text' and p_text.strip():
                            text_parts.append(p_text.strip())
                    elif isinstance(part, str) and part.strip():
                        text_parts.append(part.strip())
            elif isinstance(raw_content, str) and raw_content.strip():
                text_parts.append(raw_content.strip())

            # Fallback to 'message' field if no text parts extracted
            if not text_parts:
                flat_msg = msg.get('message', '')
                if isinstance(flat_msg, str) and flat_msg.strip():
                    text_parts.append(flat_msg.strip())

            content = '\n'.join(text_parts)
            safe_label = _html.escape(role_label, quote=False)

            # Build the entry — thoughts first (collapsible), then text
            entry_lines = [f"\n{role_icon} <b>{safe_label}</b>:"]

            if thought_parts:
                total_chars = sum(len(t) for t in thought_parts)
                entry_lines.append(f"💭 <i>Thought ({total_chars:,} chars)</i>")

            if content:
                safe_content = _html.escape(content, quote=False)
                entry_lines.append(safe_content)

            entry_lines.append("")  # trailing newline
            entry = '\n'.join(entry_lines)

            # If the entry itself exceeds 3900 chars, flush current_text
            # first, then split the entry across multiple messages.
            if len(entry) > 3900:
                if current_text.strip():
                    try:
                        await self._app.bot.send_message(
                            chat_id=chat_id,
                            text=current_text,
                            parse_mode="HTML",
                        )
                    except Exception as e:
                        logger.warning(f"[Telegram] History send failed: {e}")
                    current_text = ""
                # Split oversized entry into <=3900 char chunks at newline boundaries
                remaining = entry
                while remaining:
                    if len(remaining) <= 3900:
                        current_text = remaining
                        break
                    # Find a good split point (last newline before 3900)
                    split_at = remaining.rfind('\n', 0, 3900)
                    if split_at <= 0:
                        split_at = 3900  # No newline found, hard-split
                    chunk = remaining[:split_at]
                    remaining = remaining[split_at:].lstrip('\n')
                    try:
                        await self._app.bot.send_message(
                            chat_id=chat_id,
                            text=chunk,
                            parse_mode="HTML",
                        )
                    except Exception as e:
                        logger.warning(f"[Telegram] History send failed: {e}")
                continue

            # Normal case: flush current_text if adding entry would exceed limit
            if len(current_text) + len(entry) > 3900:
                try:
                    await self._app.bot.send_message(
                        chat_id=chat_id,
                        text=current_text,
                        parse_mode="HTML",
                    )
                except Exception as e:
                    logger.warning(f"[Telegram] History send failed: {e}")
                current_text = ""

            current_text += entry

        # Send remaining content
        if current_text.strip():
            try:
                await self._app.bot.send_message(
                    chat_id=chat_id,
                    text=current_text,
                    parse_mode="HTML",
                )
            except Exception as e:
                logger.warning(f"[Telegram] History send failed: {e}")

    # ════════════════════════════════════════════════════════════════
    # Config Readers (filesystem — same machine)
    # ════════════════════════════════════════════════════════════════

    def _read_enabled_providers(self) -> Optional[Dict[str, Any]]:
        """DEPRECATED: Use _build_llm_keyboard (async, /api/agents) instead.
        Kept for backward compatibility if any sync code path needs it."""
        try:
            config_path = Path(self.relay_dir) / "config.json"
            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
            providers = config.get('external_ai', {}).get('providers', {})
            return {k: v for k, v in providers.items() if v.get('enabled')}
        except Exception as e:
            logger.warning(f"[Telegram] Failed to read providers: {e}")
            return None

    def _read_telegram_settings(self) -> Optional[dict]:
        """Read telegram.settings from relay/config.json with mtime-based cache.

        M8: Uses filesystem stat() as cache key — zero-cost stat check,
        only reads and parses JSON when the file has actually been modified.
        """
        try:
            config_path = Path(self.relay_dir) / "config.json"
            current_mtime = config_path.stat().st_mtime
            if self._settings_cache is not None and current_mtime == self._settings_cache_mtime:
                return self._settings_cache
            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
            self._settings_cache = config.get('telegram', {}).get('settings', {})
            self._settings_cache_mtime = current_mtime
            return self._settings_cache
        except Exception as e:
            logger.warning(f"[Telegram] Failed to read telegram settings: {e}")
            return self._settings_cache or None

    def _write_telegram_setting(self, key: str, value: Any) -> bool:
        """Update a single telegram.settings key in relay/config.json.

        Uses the atomic tmp-file rename pattern consistent with
        telegram_auth.py's _write_config() to prevent partial writes.
        """
        try:
            config_path = Path(self.relay_dir) / "config.json"
            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
            if 'telegram' not in config:
                config['telegram'] = {}
            if 'settings' not in config['telegram']:
                config['telegram']['settings'] = {}
            config['telegram']['settings'][key] = value
            tmp_path = config_path.with_suffix('.json.tmp')
            with open(tmp_path, 'w', encoding='utf-8') as f:
                json.dump(config, f, indent=2, ensure_ascii=False)
            tmp_path.replace(config_path)
            # Also update the in-memory config
            self.config[key] = value
            # M8: Invalidate settings cache so next read picks up the change
            self._settings_cache = None
            self._settings_cache_mtime = 0.0
            return True
        except Exception as e:
            logger.warning(f"[Telegram] Failed to write setting {key}: {e}")
            return False

    # ════════════════════════════════════════════════════════════════
    # Callback Query Handler (Inline Keyboard Presses)
    # ════════════════════════════════════════════════════════════════

    async def _handle_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """
        Route inline keyboard button presses based on callback_data prefix.
        Format: "action:payload"
        """
        query = update.callback_query
        chat_id = query.message.chat_id
        if not self.auth.is_chat_authorized(chat_id):
            return  # Silent rejection

        data = query.data or ""
        if ":" not in data:
            await query.answer("Unknown action.")
            return

        action, payload = data.split(":", 1)

        try:
            if action == "menu":
                await self._cb_menu(query, payload)
            elif action == "chat":
                await self._cb_chat(query, payload)
            elif action == "chatdel":
                await self._cb_chat_delete(query, payload)
            elif action == "chatdel_confirm":
                await self._cb_chat_delete_confirm(query, payload)
            elif action == "mode":
                await self._cb_mode(query, payload)
            elif action == "llm":
                await self._cb_llm(query, payload)
            elif action == "llmtoggle":
                await self._cb_llm_toggle(query, payload)
            elif action == "role":
                await self._cb_role(query, payload)
            elif action == "relay":
                await self._cb_relay(query, payload)
            elif action == "set":
                await self._cb_setting(query, payload)
            elif action == "approve":
                await self._cb_approve(query, payload)
            elif action == "history":
                await self._cb_history(query, payload)
            elif action == "quickmsg":
                await self._cb_quickmsg(query, payload)
            elif action == "files":
                await self._cb_files(query, payload)
            elif action == "pin":
                await self._cb_pin(query, payload)
            elif action == "thought":
                await self._cb_thought(query, payload)
            elif action == "staging":
                await self._cb_staging(query, payload)
            elif action == "ctx":
                await self._cb_context(query, payload)
            elif action == "ctxlim":
                await self._cb_context_limit(query, payload)
            elif action == "ctxcp":
                await self._cb_checkpoint_view(query, payload)
            elif action == "admin":
                await self._cb_admin(query, payload)
            elif action == "noop":
                await query.answer()
            else:
                await query.answer("Unknown action.")
        except Exception as e:
            logger.warning(f"[Telegram] Callback error: {e}")
            await query.answer(f"Error: {str(e)[:100]}")

    # ════════════════════════════════════════════════════════════════
    # Callback Action Handlers
    # ════════════════════════════════════════════════════════════════

    async def _cb_menu(self, query, payload: str) -> None:
        """Handle menu button presses — navigate to sub-panels."""
        _cid = query.message.chat_id
        cs = self._get_chat_state(_cid)
        await query.answer()
        if payload == "chat":
            cs.chat_page = 0
            cs.chat_search = ""
            keyboard = await self._build_chat_keyboard(_cid)
            await query.edit_message_text(
                "💬 <b>Select a Chat</b>",
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        elif payload == "mode":
            current = self.state.interaction_mode
            mode_labels = {"strict_chat": "Strictly Chat", "chat": "Chat", "code": "Code", "heartbeat": "Heartbeat", "semiauto": "Semi-Auto", "auto": "Auto"}
            keyboard = self._build_mode_keyboard()
            await query.edit_message_text(
                f"⚡ <b>Interaction Mode</b> (current: {mode_labels.get(current, current)})",
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        elif payload == "llm":
            keyboard = await self._build_llm_keyboard()
            if keyboard is None:
                await query.edit_message_text("⚠️ Could not read provider list.", parse_mode="HTML")
                return
            current = self.state.current_agent_id
            safe_current = _html.escape(current or "none", quote=False)
            await query.edit_message_text(
                f"🤖 <b>Select LLM</b> (current: <code>{safe_current}</code>)",
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        elif payload == "relay":
            keyboard = self._build_relay_keyboard()
            relay_str = "🟢 ON" if self.state.relay_enabled else "🔴 OFF"
            await query.edit_message_text(
                f"🔗 <b>Relay</b>: {relay_str}",
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        elif payload == "settings":
            keyboard = self._build_settings_keyboard()
            if keyboard is None:
                await query.edit_message_text("⚠️ Could not read settings.", parse_mode="HTML")
                return
            await query.edit_message_text(
                "⚙️ <b>Telegram Settings</b>",
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        elif payload == "roles":
            keyboard = await self._build_roles_keyboard()
            if keyboard is None:
                await query.edit_message_text("⚠️ Could not read roles.", parse_mode="HTML")
                return
            agent_name = _html.escape(self.state.current_agent_id or "none", quote=False)
            await query.edit_message_text(
                f"🎭 <b>Role for</b> <code>{agent_name}</code>",
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        elif payload == "context":
            text, keyboard = await self._build_context_panel()
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=keyboard)
        elif payload == "status":
            snap = self.state.snapshot()
            mode_labels = {"strict_chat": "🚫 Strictly Chat", "chat": "💬 Chat", "code": "🔧 Code", "heartbeat": "🫀 Heartbeat", "semiauto": "🔁 Semi-Auto", "auto": "⚡ Auto"}
            relay_str = "🟢 ON" if snap["relay"] else "🔴 OFF"
            streaming_str = "🟢 Streaming" if snap["streaming"] else "⚪ Idle"
            conn_str = "🟢 Connected" if snap.get("connection_healthy", True) else f"🔴 Reconnecting ({snap.get('reconnect_attempts', 0)})"
            text = (
                "📊 <b>HyperRelay Status</b>\n"
                "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"📂 Chat: <code>{snap['chat']}</code>\n"
                f"🤖 Agent: <code>{snap['agent'] or 'none'}</code>\n"
                f"⚡ Mode: {mode_labels.get(snap['mode'], snap['mode'])}\n"
                f"🔗 Relay: {relay_str}\n"
                f"📡 State: {streaming_str}\n"
                f"📱 Bridge: {conn_str}\n"
            )
            back_kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back")],
            ])
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=back_kb)
        elif payload == "history":
            keyboard = self._build_history_keyboard()
            await query.edit_message_text(
                "📜 <b>Load Recent Messages</b>",
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        elif payload == "files":
            cs.files_cwd = ""
            cs.files_page = 0
            cs.files_search = ""
            keyboard = await self._build_files_keyboard(_cid)
            if keyboard is None:
                await query.edit_message_text("❌ Could not list project files.", parse_mode="HTML")
                return
            await query.edit_message_text(
                "📁 <b>Project Files</b> 🔒\n<code>/</code>",
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        elif payload == "dashboard":
            await query.edit_message_text(
                "📊 Loading dashboard...",
                parse_mode="HTML",
            )
            text = await self._build_dashboard_text()
            back_kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back")],
            ])
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=back_kb)
        elif payload == "grep":
            cs.pending_action = "grep_query"
            await query.answer("Send your search query")
            await query.edit_message_text(
                "🔍 <b>Code Search</b>\n\n"
                "Send your search query as your next message.\n"
                "Example: <code>def handle_</code> or <code>TODO</code>\n\n"
                "Send /menu to cancel.",
                parse_mode="HTML",
            )
        elif payload == "pins":
            pins = self._read_pins()
            if not pins:
                back_kb = InlineKeyboardMarkup([
                    [InlineKeyboardButton("➕ New Pin", callback_data="pin:new")],
                    [InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back")],
                ])
                await query.edit_message_text(
                    "📌 <b>No Pins Yet</b>\n\nTap ➕ to create one.",
                    parse_mode="HTML",
                    reply_markup=back_kb,
                )
                return
            text = "📌 <b>Your Pins</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            buttons = []
            for i, pin in enumerate(pins):
                tag = pin.get('tag', f'pin_{i}')
                preview = pin.get('content', '')[:60].replace('\n', ' ')
                safe_tag = _html.escape(tag, quote=False)
                safe_preview = _html.escape(preview, quote=False)
                text += f"<b>#{safe_tag}</b> — <i>{safe_preview}</i>\n"
                buttons.append([
                    InlineKeyboardButton(f"📌 #{safe_tag}", callback_data=f"pin:v:{i}"),
                    InlineKeyboardButton("🗑️", callback_data=f"pin:d:{i}"),
                ])
            buttons.append([InlineKeyboardButton("➕ New Pin", callback_data="pin:new")])
            buttons.append([InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back")])
            if len(text) > 4096:
                text = text[:4080] + "\n..."
            await query.edit_message_text(
                text,
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(buttons),
            )
        elif payload == "back":
            self._clear_pending_action(_cid)
            keyboard = self._build_menu_keyboard()
            await query.edit_message_text(
                "📊 <b>HyperRelay Control Panel</b>",
                parse_mode="HTML",
                reply_markup=keyboard,
            )

    async def _cb_admin(self, query, payload: str) -> None:
        """Handle admin confirmation callbacks for remote management commands."""
        _cid = query.message.chat_id
        cs = self._get_chat_state(_cid)

        if payload == "cancel":
            self._clear_pending_action(_cid)
            await query.answer("Cancelled")
            keyboard = self._build_menu_keyboard()
            await query.edit_message_text(
                "✅ <b>Admin action cancelled.</b>",
                parse_mode="HTML",
                reply_markup=keyboard,
            )
            return

        import httpx as _httpx

        async def _post_json(path: str, body: Dict[str, Any], timeout_s: float = 15.0) -> tuple:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(timeout_s)) as client:
                resp = await client.post(f"http://localhost:{self.server_port}{path}", json=body)
            parsed: Dict[str, Any]
            try:
                parsed = resp.json() if isinstance(resp.json(), dict) else {"raw": str(resp.text)[:250]}
            except Exception:
                parsed = {"raw": str(resp.text)[:250]}
            return resp.status_code, parsed

        if payload == "disconnect_confirm":
            if cs.pending_action != "confirm_disconnect":
                await query.answer("No pending disconnect request.", show_alert=True)
                return

            request_chat_id = int((cs.pending_payload or {}).get("chat_id", _cid))
            self._clear_pending_action(_cid)
            await query.answer("Disconnecting...")

            try:
                status_code, body = await _post_json("/api/telegram/unbind", {"chat_id": request_chat_id}, timeout_s=8.0)
            except Exception as e:
                await query.edit_message_text(
                    f"❌ Disconnect failed: {_html.escape(str(e)[:200], quote=False)}",
                    parse_mode="HTML",
                )
                return

            ok = status_code == 200 and bool(body.get("ok"))
            removed = bool(body.get("removed"))
            if ok and removed:
                await query.edit_message_text(
                    "🔌 <b>Disconnected.</b>\n"
                    "This Telegram chat is now unbound from HyperRelay.",
                    parse_mode="HTML",
                )
            elif ok:
                await query.edit_message_text(
                    "⚠️ <b>No change.</b>\n"
                    "This chat was not bound in the whitelist.",
                    parse_mode="HTML",
                )
            else:
                err = _html.escape(str(body.get("error") or body.get("raw") or f"HTTP {status_code}")[:250], quote=False)
                await query.edit_message_text(
                    f"❌ Disconnect failed\n<code>{err}</code>",
                    parse_mode="HTML",
                )
            return

        if payload == "bridge_restart_confirm":
            if cs.pending_action != "confirm_bridge_restart":
                await query.answer("No pending bridge restart request.", show_alert=True)
                return

            delay_ms = int((cs.pending_payload or {}).get("delay_ms", 750) or 750)
            delay_ms = max(250, min(delay_ms, 5000))
            self._clear_pending_action(_cid)
            await query.answer("Scheduling bridge restart...")

            try:
                status_code, body = await _post_json("/api/telegram/restart", {"delay_ms": delay_ms}, timeout_s=10.0)
            except Exception as e:
                await query.edit_message_text(
                    f"❌ Bridge restart failed: {_html.escape(str(e)[:200], quote=False)}",
                    parse_mode="HTML",
                )
                return

            ok = status_code in (200, 202) and bool(body.get("ok"))
            if ok:
                await query.edit_message_text(
                    "🔄 <b>Bridge restart scheduled.</b>\n"
                    f"Delay: <b>{delay_ms} ms</b>",
                    parse_mode="HTML",
                )
            else:
                err = _html.escape(str(body.get("error") or body.get("raw") or f"HTTP {status_code}")[:250], quote=False)
                await query.edit_message_text(
                    f"❌ Bridge restart failed\n<code>{err}</code>",
                    parse_mode="HTML",
                )
            return

        if payload == "server_restart_confirm":
            if cs.pending_action != "confirm_server_restart":
                await query.answer("No pending server restart request.", show_alert=True)
                return

            delay_ms = int((cs.pending_payload or {}).get("delay_ms", 1500) or 1500)
            delay_ms = max(500, min(delay_ms, 15000))
            self._clear_pending_action(_cid)
            await query.answer("Scheduling server restart...")

            try:
                status_code, body = await _post_json(
                    "/api/server/restart",
                    {
                        "confirm_phrase": "RESTART_SERVER",
                        "delay_ms": delay_ms,
                        "source": "telegram",
                    },
                    timeout_s=10.0,
                )
            except Exception as e:
                await query.edit_message_text(
                    f"❌ Server restart failed: {_html.escape(str(e)[:200], quote=False)}",
                    parse_mode="HTML",
                )
                return

            ok = status_code in (200, 202) and bool(body.get("ok"))
            if ok:
                await query.edit_message_text(
                    "🛑 <b>Server restart scheduled.</b>\n"
                    f"Delay: <b>{delay_ms} ms</b>",
                    parse_mode="HTML",
                )
            else:
                err = _html.escape(str(body.get("error") or body.get("raw") or f"HTTP {status_code}")[:250], quote=False)
                await query.edit_message_text(
                    f"❌ Server restart failed\n<code>{err}</code>",
                    parse_mode="HTML",
                )
            return

        if payload == "revert_confirm":
            if cs.pending_action != "confirm_revert":
                await query.answer("No pending revert request.", show_alert=True)
                return

            pending = dict(cs.pending_payload or {})
            target_id = str(pending.get("message_id", "")).strip()
            chat_file = str(pending.get("chat") or self.state.current_chat or "default.json")
            if not target_id:
                self._clear_pending_action(_cid)
                await query.edit_message_text(
                    "❌ Revert failed: missing target message ID.",
                    parse_mode="HTML",
                )
                return

            self._clear_pending_action(_cid)
            await query.answer("Applying revert...")

            try:
                status_code, body = await _post_json(
                    "/api/revert",
                    {
                        "message_id": target_id,
                        "chat": chat_file,
                    },
                    timeout_s=30.0,
                )
            except Exception as e:
                await query.edit_message_text(
                    f"❌ Revert failed: {_html.escape(str(e)[:240], quote=False)}",
                    parse_mode="HTML",
                )
                return

            ok = status_code == 200 and str(body.get("status", "")).lower() == "success"
            if not ok:
                err = _html.escape(str(body.get("error") or body.get("message") or body.get("raw") or f"HTTP {status_code}")[:260], quote=False)
                await query.edit_message_text(
                    f"❌ Revert failed\n<code>{err}</code>",
                    parse_mode="HTML",
                )
                return

            files_restored = int(body.get("files_restored", 0) or 0)
            messages_removed = int(body.get("messages_removed", 0) or 0)
            checkpoints_cleared = int(body.get("checkpoints_cleared", 0) or 0)
            artifacts_deleted = int(body.get("artifacts_deleted", 0) or 0)

            await query.edit_message_text(
                "✅ <b>Revert applied.</b>\n"
                f"🗂️ Files restored: <b>{files_restored}</b>\n"
                f"💬 Messages removed: <b>{messages_removed}</b>\n"
                f"🧠 Checkpoints cleared: <b>{checkpoints_cleared}</b>\n"
                f"🧹 Artifacts deleted: <b>{artifacts_deleted}</b>",
                parse_mode="HTML",
            )
            return

        await query.answer("Unknown admin action.")

    async def _cb_chat(self, query, payload: str) -> None:
        """Handle chat navigation, search, creation, and selection."""
        _cid = query.message.chat_id
        cs = self._get_chat_state(_cid)

        if payload == "__new__":
            cs.pending_action = "create_chat"
            await query.answer("Send a name for the new chat")
            await query.edit_message_text(
                "📝 <b>Create New Chat</b>\n\n"
                "Send me the name for the new chat as your next message.\n"
                "Or send /chat to cancel.",
                parse_mode="HTML",
            )
            return

        if payload == "__search__":
            cs.pending_action = "search_chat"
            await query.answer("Send a search keyword")
            await query.edit_message_text(
                "🔍 <b>Search Chats</b>\n\n"
                "Send a keyword to filter chats.\n"
                "Or send /chat to cancel.",
                parse_mode="HTML",
            )
            return

        if payload == "__clear__":
            cs.chat_search = ""
            cs.chat_page = 0
            await query.answer("Filter cleared")
            keyboard = await self._build_chat_keyboard(_cid)
            await query.edit_message_text(
                "💬 <b>Select a Chat</b>",
                parse_mode="HTML",
                reply_markup=keyboard,
            )
            return

        if payload == "__prev__":
            cs.chat_page = max(0, cs.chat_page - 1)
            await query.answer(f"Page {cs.chat_page + 1}")
            keyboard = await self._build_chat_keyboard(_cid)
            title = "💬 <b>Select a Chat</b>"
            if cs.chat_search:
                safe_q = _html.escape(cs.chat_search[:30], quote=False)
                title = f"💬 <b>Chats matching</b> \"<code>{safe_q}</code>\""
            await query.edit_message_text(title, parse_mode="HTML", reply_markup=keyboard)
            return

        if payload == "__next__":
            cs.chat_page += 1
            await query.answer(f"Page {cs.chat_page + 1}")
            keyboard = await self._build_chat_keyboard(_cid)
            title = "💬 <b>Select a Chat</b>"
            if cs.chat_search:
                safe_q = _html.escape(cs.chat_search[:30], quote=False)
                title = f"💬 <b>Chats matching</b> \"<code>{safe_q}</code>\""
            await query.edit_message_text(title, parse_mode="HTML", reply_markup=keyboard)
            return

        # Normal chat selection
        self._suppress_fields.add('chat')
        try:
            set_chat_state(
                self.relay_dir,
                self.server_port,
                payload,
                require_bridge_running=True,
            )
        except Exception as e:
            self._suppress_fields.discard('chat')
            await query.answer(f"Error: {str(e)[:80]}")
            return
        cs.chat_search = ""  # Reset search on selection
        cs.chat_page = 0
        await query.answer(f"Chat switched to {payload}")
        keyboard = await self._build_chat_keyboard(_cid)
        safe_payload = _html.escape(payload, quote=False)
        await query.edit_message_text(
            f"💬 <b>Select a Chat</b>\n\n✅ Switched to <code>{safe_payload}</code>",
            parse_mode="HTML",
            reply_markup=keyboard,
        )
        print(f"📂 [Telegram] Chat switched to: {payload}")

    async def _cb_chat_delete(self, query, payload: str) -> None:
        """Show confirmation before deleting a chat file. Cannot delete the active chat."""
        # Safety: prevent deleting the active chat
        if payload == self.state.current_chat:
            await query.answer("Cannot delete the active chat.")
            return

        safe_name = _html.escape(payload, quote=False)

        # Build confirm/cancel callback data (truncate to fit 64 bytes)
        confirm_cb = f"chatdel_confirm:{payload}"
        if len(confirm_cb.encode('utf-8')) > 64:
            confirm_cb = f"chatdel_confirm:{payload[:43]}"

        confirm_kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(f"⚠️ Yes, delete", callback_data=confirm_cb),
                InlineKeyboardButton("↩️ Cancel", callback_data="chat:__clear__"),
            ],
        ])
        await query.answer()
        await query.edit_message_text(
            f"🗑️ <b>Delete chat?</b>\n\n"
            f"<code>{safe_name}</code>\n\n"
            f"This action cannot be undone.",
            parse_mode="HTML",
            reply_markup=confirm_kb,
        )

    async def _cb_chat_delete_confirm(self, query, payload: str) -> None:
        """Execute the confirmed chat deletion via /api/chats/delete."""
        import httpx as _httpx

        # Re-verify safety
        if payload == self.state.current_chat:
            await query.answer("Cannot delete the active chat.")
            return

        safe_name = _html.escape(payload, quote=False)

        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                resp = await client.post(
                    f"http://localhost:{self.server_port}/api/chats/delete",
                    json={"name": payload},
                )
                if resp.status_code != 200:
                    error = resp.text[:100]
                    await query.answer(f"Error: {error}")
                    return
        except Exception as e:
            await query.answer(f"Error: {str(e)[:80]}")
            return

        await query.answer(f"Deleted: {payload[:30]}")

        # Refresh chat keyboard
        keyboard = await self._build_chat_keyboard(query.message.chat_id)
        await query.edit_message_text(
            f"💬 <b>Select a Chat</b>\n\n🗑️ Deleted <code>{safe_name}</code>",
            parse_mode="HTML",
            reply_markup=keyboard,
        )
        print(f"🗑️ [Telegram] Chat deleted: {payload}")

    async def _cb_mode(self, query, payload: str) -> None:
        """Handle interaction mode selection (includes Heartbeat start/stop lifecycle)."""
        valid_modes = ("strict_chat", "chat", "code", "heartbeat", "semiauto", "auto")
        if payload not in valid_modes:
            await query.answer("Invalid mode.")
            return

        current_mode = self.state.interaction_mode
        agent_id = self.state.current_agent_id
        chat_file = self.state.current_chat

        # ── Heartbeat lifecycle: stop previous if leaving heartbeat ──
        if current_mode == "heartbeat" and payload != "heartbeat":
            try:
                import httpx as _httpx
                async with _httpx.AsyncClient(timeout=_httpx.Timeout(10.0)) as client:
                    resp = await client.post(
                        f"http://localhost:{self.server_port}/api/heartbeat/stop",
                        json={"agent_id": agent_id, "chat_file": chat_file},
                    )
                    if resp.status_code == 200:
                        print(f"🫀 [Telegram] Heartbeat stopped for mode switch → {payload}")
                    else:
                        print(f"⚠️ [Telegram] Heartbeat stop returned {resp.status_code}")
            except Exception as e:
                print(f"⚠️ [Telegram] Failed to stop heartbeat on mode switch: {e}")

            # Kill active stream consumer + in-flight session so the
            # frontend streaming UI is cleaned up (blinking cursor, stop
            # button, "AI is thinking..." indicator).
            if self._active_consumer:
                self._active_consumer.cancel_stream()
                self._active_consumer = None
            session_id = self.state.active_session_id
            if session_id:
                try:
                    await execute_emergency_stop(
                        server_port=self.server_port,
                        session_id=session_id,
                        relay_enabled=self.state.relay_enabled,
                    )
                except Exception as e:
                    print(f"⚠️ [Telegram] Failed to emergency-stop in-flight session on mode switch: {e}")
                self.state.is_streaming = False
                self.state.active_session_id = None
                self.state.streaming_text = ""
                self.state.streaming_agent = ""
                self.state.pending_approval = None
                with self.state._lock:
                    self.state._active_handoff_chain = []

            # Emit remote_stop so the IDE frontend cleans up streaming UI
            StreamBroker.get_instance().broadcast_command_ack(
                command="remote_stop",
                ok=True,
                source="telegram._cb_mode.heartbeat_exit",
                details={"agent_id": agent_id, "chat_file": chat_file, "new_mode": payload},
            )

        # ── Heartbeat lifecycle: start if entering heartbeat ──
        if payload == "heartbeat" and current_mode != "heartbeat":
            if not agent_id:
                await query.answer("Select an agent first (/llm).")
                return
            try:
                import httpx as _httpx
                async with _httpx.AsyncClient(timeout=_httpx.Timeout(10.0)) as client:
                    resp = await client.post(
                        f"http://localhost:{self.server_port}/api/heartbeat/start",
                        json={"agent_id": agent_id, "chat_file": chat_file},
                    )
                    body = resp.json() if resp.status_code == 200 else {}
                    if resp.status_code != 200 or body.get("ok") is False:
                        err = body.get("message") or body.get("error") or f"HTTP {resp.status_code}"
                        await query.answer(f"Heartbeat start failed: {str(err)[:60]}")
                        return
                    print(f"🫀 [Telegram] Heartbeat started on {chat_file}")
            except Exception as e:
                await query.answer(f"Heartbeat start error: {str(e)[:60]}")
                return

        self._suppress_fields.add('mode')
        try:
            set_mode_state(
                self.relay_dir,
                self.server_port,
                payload,
                require_bridge_running=True,
            )
        except Exception as e:
            self._suppress_fields.discard('mode')
            await query.answer(f"Error: {str(e)[:80]}")
            return
        mode_labels = {"strict_chat": "🚫 Strictly Chat", "chat": "💬 Chat", "code": "🔧 Code", "heartbeat": "🫀 Heartbeat", "semiauto": "🔁 Semi-Auto", "auto": "⚡ Auto"}
        await query.answer(f"Mode: {mode_labels.get(payload, payload)}")
        # Refresh keyboard
        keyboard = self._build_mode_keyboard()
        display_labels = {"strict_chat": "Strictly Chat", "chat": "Chat", "code": "Code", "heartbeat": "Heartbeat", "semiauto": "Semi-Auto", "auto": "Auto"}
        await query.edit_message_text(
            f"⚡ <b>Interaction Mode</b> (current: {display_labels.get(payload, payload)})",
            parse_mode="HTML",
            reply_markup=keyboard,
        )
        print(f"⚡ [Telegram] Mode switched to: {payload}")

    async def _cb_llm(self, query, payload: str) -> None:
        """Handle LLM provider selection — sets active agent in both bridge and backend."""
        self._suppress_fields.add('agent')
        try:
            result = set_active_agent_state(
                self.relay_dir,
                self.server_port,
                payload,
                require_bridge_running=True,
            )
        except Exception as e:
            self._suppress_fields.discard('agent')
            await query.answer(f"Error: {str(e)[:80]}")
            return
        if not result.get('ok'):
            self._suppress_fields.discard('agent')
            err = str(result.get('error', 'Failed to set active agent'))[:80]
            await query.answer(f"Error: {err}")
            return

        active_agent_id = str(result.get('active_agent_id') or payload)
        safe_payload = _html.escape(active_agent_id, quote=False)
        await query.answer(f"LLM: {active_agent_id}")
        # Refresh keyboard
        keyboard = await self._build_llm_keyboard()
        if keyboard is None:
            await query.edit_message_text("⚠️ Could not refresh provider list.", parse_mode="HTML")
            return
        await query.edit_message_text(
            f"🤖 <b>Select LLM</b> (current: <code>{safe_payload}</code>)",
            parse_mode="HTML",
            reply_markup=keyboard,
        )
        print(f"🤖 [Telegram] LLM switched to: {active_agent_id}")

    async def _cb_llm_toggle(self, query, payload: str) -> None:
        """Toggle an LLM agent's enabled/disabled state via /api/agents/manage."""
        import httpx as _httpx

        # First, fetch current enabled state for this agent
        current_enabled = True
        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                resp = await client.get(
                    f"http://localhost:{self.server_port}/api/agents?include_disabled=true"
                )
                if resp.status_code == 200:
                    body = resp.json()
                    for a in body.get('agents', []):
                        if a.get('id') == payload:
                            current_enabled = a.get('enabled', True)
                            break
        except Exception as e:
            await query.answer(f"Error reading agents: {str(e)[:80]}")
            return

        new_enabled = not current_enabled

        # Push the update via /api/agents/manage
        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                resp = await client.post(
                    f"http://localhost:{self.server_port}/api/agents/manage",
                    json={
                        "action": "update",
                        "agent_id": payload,
                        "agent": {"enabled": new_enabled},
                    },
                )
                if resp.status_code != 200:
                    error_body = resp.text[:100]
                    await query.answer(f"Error: {error_body}")
                    return
        except Exception as e:
            await query.answer(f"Error: {str(e)[:80]}")
            return

        status = "enabled" if new_enabled else "disabled"
        safe_name = _html.escape(payload, quote=False)
        await query.answer(f"{safe_name}: {status}")

        # Refresh LLM keyboard
        keyboard = await self._build_llm_keyboard()
        if keyboard is None:
            await query.edit_message_text("⚠️ Could not refresh provider list.", parse_mode="HTML")
            return
        current = self.state.current_agent_id
        safe_current = _html.escape(current or "none", quote=False)
        await query.edit_message_text(
            f"🤖 <b>Select LLM</b> (current: <code>{safe_current}</code>)",
            parse_mode="HTML",
            reply_markup=keyboard,
        )
        print(f"🤖 [Telegram] Agent '{payload}' toggled to: {status}")

    async def _cb_role(self, query, payload: str) -> None:
        """Assign a role to the currently active agent via /api/agents/manage."""
        import httpx as _httpx

        active_agent = self.state.current_agent_id
        if not active_agent:
            await query.answer("No active agent selected.")
            return

        # Push role change via /api/agents/manage with action update_role
        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                resp = await client.post(
                    f"http://localhost:{self.server_port}/api/agents/manage",
                    json={
                        "action": "update_role",
                        "agent_id": active_agent,
                        "role_id": payload,
                        "origin": "telegram",
                    },
                )
                if resp.status_code != 200:
                    error_body = resp.text[:100]
                    await query.answer(f"Error: {error_body}")
                    return
        except Exception as e:
            await query.answer(f"Error: {str(e)[:80]}")
            return

        safe_role = _html.escape(payload, quote=False)
        safe_agent = _html.escape(active_agent, quote=False)
        await query.answer(f"Role: {safe_role}")

        # Refresh roles keyboard
        keyboard = await self._build_roles_keyboard()
        if keyboard is None:
            await query.edit_message_text("⚠️ Could not refresh roles.", parse_mode="HTML")
            return
        await query.edit_message_text(
            f"🎭 <b>Role for</b> <code>{safe_agent}</code>\n"
            f"Current: <code>{safe_role}</code>",
            parse_mode="HTML",
            reply_markup=keyboard,
        )
        print(f"🎭 [Telegram] Role for '{active_agent}' set to: {payload}")

    async def _cb_relay(self, query, payload: str) -> None:
        """Handle relay toggle."""
        if payload != "toggle":
            await query.answer("Unknown relay action.")
            return

        new_state = not self.state.relay_enabled

        # Make the real HTTP call to toggle relay
        import httpx
        try:
            timeout = httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)
            self._suppress_fields.add('relay')
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    f"http://localhost:{self.server_port}/api/relay/state",
                    json={"enabled": new_state},
                )
                if resp.status_code == 200:
                    body = resp.json()
                    effective_enabled = bool(body.get("enabled", new_state))
                    status = "🟢 ON" if effective_enabled else "🔴 OFF"
                    await query.answer(f"Relay: {status}")
                else:
                    self._suppress_fields.discard('relay')
                    await query.answer(f"Error: HTTP {resp.status_code}")
                    return
        except Exception as e:
            self._suppress_fields.discard('relay')
            await query.answer(f"Error: {str(e)[:100]}")
            return

        # Refresh keyboard
        keyboard = self._build_relay_keyboard()
        relay_str = "🟢 ON" if self.state.relay_enabled else "🔴 OFF"
        await query.edit_message_text(
            f"🔗 <b>Relay</b>: {relay_str}",
            parse_mode="HTML",
            reply_markup=keyboard,
        )
        print(f"🔗 [Telegram] Relay toggled to: {self.state.relay_enabled}")

    async def _cb_setting(self, query, payload: str) -> None:
        """Handle settings toggle."""
        valid_keys = ("show_thoughts", "show_tool_calls", "auto_approve_in_auto_mode", "notification_sound")
        if payload not in valid_keys:
            await query.answer("Unknown setting.")
            return

        # Read current value and toggle
        settings = self._read_telegram_settings()
        if settings is None:
            await query.answer("Could not read settings.")
            return

        current_val = settings.get(payload, False)
        new_val = not current_val

        if self._write_telegram_setting(payload, new_val):
            status = "ON" if new_val else "OFF"
            await query.answer(f"{payload}: {status}")
        else:
            await query.answer("Failed to save setting.")
            return

        # Refresh keyboard
        keyboard = self._build_settings_keyboard()
        if keyboard is None:
            return
        await query.edit_message_text(
            "⚙️ <b>Telegram Settings</b>",
            parse_mode="HTML",
            reply_markup=keyboard,
        )
        print(f"⚙️ [Telegram] Setting {payload} toggled to: {new_val}")

    async def _cb_approve(self, query, payload: str) -> None:
        """Handle inline approve/reject button presses.

        Validates the pending approval state, calls the server API,
        edits the approval message to show the result, and clears state.
        """
        pending = self.state.pending_approval
        if not pending:
            await query.answer("⚠️ Approval has expired.")
            return

        session_id = pending.get('session_id')
        if not session_id:
            await query.answer("Missing session ID.")
            self.state.pending_approval = None
            return

        is_approved = (payload == "yes")
        tool_name = pending.get('tool', 'unknown')
        safe_tool = _html.escape(tool_name, quote=False)

        # Cancel the timeout task (the consumer owns it)
        if self._active_consumer:
            self._active_consumer._cancel_approval_timeout()

        # Call the approval API
        import httpx as _httpx
        timeout = _httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)
        try:
            async with _httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    f"http://localhost:{self.server_port}/api/agent/v1/approve",
                    json={
                        "session_id": session_id,
                        "approved": is_approved,
                        "reason": "Approved via Telegram" if is_approved else "Rejected via Telegram",
                    },
                )
                result = resp.json()
        except Exception as e:
            await query.answer(f"Error: {str(e)[:100]}")
            return

        # Check if the API call succeeded
        if not result.get('success'):
            error_msg = result.get('error', 'Unknown error')
            await query.answer(f"⚠️ {error_msg[:100]}")
            # Clear stale state if session is gone
            if 'not found' in error_msg.lower() or 'no tool pending' in error_msg.lower():
                self.state.pending_approval = None
            return

        # Clear pending approval state
        self.state.pending_approval = None

        # Edit the approval message — remove buttons, show result
        if is_approved:
            new_text = f"✅ <b>Approved</b>: <code>{safe_tool}</code>\nExecution will continue."
        else:
            new_text = f"❌ <b>Rejected</b>: <code>{safe_tool}</code>\nGeneration stopped."

        try:
            await query.edit_message_text(new_text, parse_mode="HTML")
        except Exception:
            pass  # MessageNotModified or other non-critical error

        await query.answer("✅ Approved" if is_approved else "❌ Rejected")
        action_str = "approved" if is_approved else "rejected"
        print(f"🛡️ [Telegram] Tool '{tool_name}' {action_str} via Telegram")

    async def _cb_quickmsg(self, query, payload: str) -> None:
        """Handle quick-action buttons (Continue, Summarize, etc.).

        Triggers the full AI streaming flow as if the user typed the payload text.
        Reuses the same input locking, mirroring, and streaming pipeline as
        _handle_text_message to ensure consistent behavior.
        """
        user_text = payload.strip()
        if not user_text:
            await query.answer("Empty message.")
            return

        # Guard: no agent selected
        if not self.state.current_agent_id:
            await query.answer("No agent selected. Use /llm first.")
            return

        # Atomic input locking
        if not self.state.try_lock_streaming():
            await query.answer("AI is still responding...")
            return

        await query.answer(f"Sending: {user_text[:30]}")

        chat_id = query.message.chat_id
        print(f"📨 [Telegram] Quick message from chat {chat_id}: {user_text}")

        # Send receipt notification
        status_msg_id = None
        try:
            safe_agent = _html.escape(
                self.state.current_agent_id or 'AI', quote=False
            )
            safe_chat = _html.escape(
                self.state.current_chat or 'default', quote=False
            )
            receipt_msg = await self._app.bot.send_message(
                chat_id=chat_id,
                text=f"📨 <b>Received</b> · <code>{safe_agent}</code> · 📂 <code>{safe_chat}</code>\n"
                     f"💬 <i>{_html.escape(user_text[:60], quote=False)}</i>",
                parse_mode="HTML",
            )
            status_msg_id = receipt_msg.message_id
        except Exception:
            pass

        # Mirror to web chat
        try:
            import httpx as _httpx
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(10.0)) as _client:
                await _client.post(
                    f"http://localhost:{self.server_port}/api/send",
                    json={
                        "message": user_text,
                        "target": self.state.current_agent_id or "telegram",
                        "chat": self.state.current_chat,
                        "source": "telegram",
                    },
                )
        except Exception as e:
            print(f"⚠️ [Telegram] Failed to mirror quick message: {e}")

        # Stream response
        consumer = TelegramStreamConsumer(
            chat_id=chat_id,
            bot=self._app.bot,
            state=self.state,
            config=self.config,
            server_port=self.server_port,
            relay_dir=self.relay_dir,
            status_msg_id=status_msg_id,
            thought_store=self._thought_store,
            bridge_ref=self,
        )
        self._active_consumer = consumer

        try:
            await consumer.send_and_stream(
                user_text=user_text,
                chat_file=self.state.current_chat,
                agent_id=self.state.current_agent_id,
                mode=self.state.interaction_mode,
            )
        except Exception as e:
            print(f"❌ [Telegram] Quick message stream error: {e}")
            try:
                await self._app.bot.send_message(
                    chat_id=chat_id,
                    text=f"❌ <b>Error</b>\n{self._truncate(str(e), 500)}",
                    parse_mode="HTML",
                )
            except Exception:
                pass
        finally:
            self._cleanup_streaming_state()

    async def _cb_history(self, query, payload: str) -> None:
        """Handle history count selection from inline keyboard."""
        if payload == "custom":
            self._get_chat_state(query.message.chat_id).pending_action = "load_history"
            await query.answer("Send the number of messages to load")
            await query.edit_message_text(
                "📜 <b>Load History</b>\n\n"
                "Send the number of messages to load (1–50).\n\n"
                "Send /menu to cancel.",
                parse_mode="HTML",
            )
            return

        try:
            count = int(payload)
        except ValueError:
            await query.answer("Invalid count.")
            return

        count = max(1, min(count, 50))
        await query.answer(f"Loading last {count}...")
        await self._load_and_send_history(query.message.chat_id, count)

    # ════════════════════════════════════════════════════════════════
    # Feature: 📁 Interactive File Browser
    # ════════════════════════════════════════════════════════════════

    async def _handle_files(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Open the interactive project file browser at the project root."""
        if not await self._require_auth(update):
            return
        _cid = update.effective_chat.id
        _cs = self._clear_pending_action(_cid)
        _cs.files_cwd = ""
        _cs.files_page = 0
        _cs.files_search = ""
        keyboard = await self._build_files_keyboard(_cid)
        if keyboard is None:
            await update.message.reply_text(
                "❌ Could not list project files.", parse_mode="HTML"
            )
            return
        label = self._get_project_label()
        await update.message.reply_text(
            f"📁 <b>{_html.escape(label, quote=False)}</b>\n"
            f"<code>/</code>",
            parse_mode="HTML",
            reply_markup=keyboard,
        )

    # ════════════════════════════════════════════════════════════════
    # Callback: 💭 Thought Accordion Toggle
    # ════════════════════════════════════════════════════════════════

    async def _cb_thought(self, query, payload: str) -> None:
        """Handle thought accordion toggle (show/hide thought content).

        Callback data format: thought:s:{msg_id} (show) or thought:h:{msg_id} (hide)
        """
        if len(payload) < 3 or payload[1] != ':':
            await query.answer("Invalid thought action.")
            return

        action = payload[0]  # 's' or 'h'
        try:
            msg_id = int(payload[2:])
        except (ValueError, IndexError):
            await query.answer("Invalid thought reference.")
            return

        entry = self._thought_store.get(msg_id)
        if not entry:
            await query.answer("Thought content expired.")
            return

        label = _html.escape(entry['label'], quote=False)
        duration_s = entry['duration_s']
        summary = f"💭 <i>{label} ({duration_s:.1f}s)</i>  · {len(entry['content']):,} chars"

        if action == 's':
            # SHOW: expand thought content
            safe_content = _html.escape(entry['content'], quote=False)
            # Truncate content to fit within Telegram's 4096 char limit
            overhead = len(summary) + len("\n\n<pre>") + len("</pre>") + 50
            max_content = max(200, 4096 - overhead)
            if len(safe_content) > max_content:
                safe_content = safe_content[:max_content] + "\n... (truncated)"

            text = f"{summary}\n\n<pre>{safe_content}</pre>"
            hide_kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("▼ Hide thoughts", callback_data=f"thought:h:{msg_id}")]
            ])

            try:
                await query.edit_message_text(
                    text=text,
                    parse_mode="HTML",
                    reply_markup=hide_kb,
                )
            except Exception as e:
                err_str = str(e).lower()
                if "message is not modified" in err_str:
                    pass
                elif "parse entities" in err_str or "can't parse" in err_str:
                    # HTML parse error — fallback without <pre> tags
                    plain_text = f"{summary}\n\n{_html.escape(entry['content'][:3500], quote=False)}"
                    if len(plain_text) > 4096:
                        plain_text = plain_text[:4080] + "\n..."
                    try:
                        await query.edit_message_text(
                            text=plain_text,
                            parse_mode="HTML",
                            reply_markup=hide_kb,
                        )
                    except Exception:
                        await query.answer("Could not display thought content.")
                else:
                    await query.answer(f"Error: {str(e)[:80]}")
            await query.answer()

        elif action == 'h':
            # HIDE: collapse back to summary
            show_kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("▶ Show thoughts", callback_data=f"thought:s:{msg_id}")]
            ])
            try:
                await query.edit_message_text(
                    text=summary,
                    parse_mode="HTML",
                    reply_markup=show_kb,
                )
            except Exception as e:
                if "message is not modified" not in str(e).lower():
                    await query.answer(f"Error: {str(e)[:80]}")
            await query.answer()
        else:
            await query.answer("Unknown thought action.")

    # ════════════════════════════════════════════════════════════════
    # Callback: 📦 Staging Accept / Reject All
    # ════════════════════════════════════════════════════════════════

    async def _cb_staging(self, query, payload: str) -> None:
        """Handle staged file changes accept/reject from inline keyboard.

        Callback data: staging:accept or staging:reject
        Uses _last_session_id to identify which session's staged changes to act on.
        """
        import httpx as _httpx

        session_id = self._last_session_id or self.state.active_session_id
        if not session_id:
            await query.answer("No active session found.")
            return

        is_accept = (payload == "accept")
        endpoint = "/api/staging/accept" if is_accept else "/api/staging/reject"
        action_label = "Accepted" if is_accept else "Rejected"
        action_icon = "✅" if is_accept else "❌"

        await query.answer(f"{'Accepting' if is_accept else 'Rejecting'} changes...")

        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(15.0)) as client:
                resp = await client.post(
                    f"http://localhost:{self.server_port}{endpoint}",
                    json={"session_id": session_id},
                )
                if resp.status_code == 200:
                    body = resp.json()
                    count_key = "accepted_count" if is_accept else "rejected_count"
                    count = body.get(count_key, 0)
                    remaining = body.get("pending_count", 0)
                    errors = body.get("errors", [])

                    result_text = f"{action_icon} <b>{action_label} {count} file(s)</b>"
                    if remaining > 0:
                        result_text += f"\n📦 {remaining} file(s) still pending"
                    if errors:
                        for err in errors[:3]:
                            result_text += f"\n⚠️ {_html.escape(str(err)[:100], quote=False)}"

                    await query.edit_message_text(
                        result_text,
                        parse_mode="HTML",
                    )
                else:
                    error_body = resp.text[:200]
                    await query.edit_message_text(
                        f"❌ <b>Failed</b>: Server returned {resp.status_code}\n"
                        f"<code>{_html.escape(error_body, quote=False)}</code>",
                        parse_mode="HTML",
                    )
        except Exception as e:
            logger.warning(f"[Telegram] Staging {payload} failed: {e}")
            await query.edit_message_text(
                f"❌ <b>Error</b>: {_html.escape(str(e)[:200], quote=False)}",
                parse_mode="HTML",
            )

    # ════════════════════════════════════════════════════════════════
    # Callback: 📊 Context Management
    # ════════════════════════════════════════════════════════════════

    async def _cb_context(self, query, payload: str) -> None:
        """Handle context panel callbacks: refresh, checkpoints, adjust."""
        await query.answer()

        if payload == "refresh":
            text, keyboard = await self._build_context_panel()
            try:
                await query.edit_message_text(text, parse_mode="HTML", reply_markup=keyboard)
            except Exception as e:
                if "message is not modified" not in str(e).lower():
                    logger.warning(f"[Telegram] Context refresh edit failed: {e}")

        elif payload == "checkpoints":
            checkpoints = await self._fetch_checkpoints_list()
            if not checkpoints or (isinstance(checkpoints, dict) and checkpoints.get('error')):
                back_kb = InlineKeyboardMarkup([
                    [InlineKeyboardButton("↩️ Back to Context", callback_data="ctx:refresh")],
                ])
                await query.edit_message_text(
                    "📦 <b>Checkpoints</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                    "No checkpoints found for this chat.\n"
                    "Checkpoints are created automatically when\n"
                    "context usage approaches the soft limit.",
                    parse_mode="HTML",
                    reply_markup=back_kb,
                )
                return

            # Build checkpoint list display
            if isinstance(checkpoints, dict):
                cp_list = checkpoints.get('checkpoints', [])
            elif isinstance(checkpoints, list):
                cp_list = checkpoints
            else:
                cp_list = []

            if not cp_list:
                back_kb = InlineKeyboardMarkup([
                    [InlineKeyboardButton("↩️ Back to Context", callback_data="ctx:refresh")],
                ])
                await query.edit_message_text(
                    "📦 <b>Checkpoints</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                    "No checkpoints found for this chat.",
                    parse_mode="HTML",
                    reply_markup=back_kb,
                )
                return

            safe_chat = _html.escape(self.state.current_chat or "default.json", quote=False)
            text = (
                f"📦 <b>Checkpoints</b> — <code>{safe_chat}</code>\n"
                "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            )

            buttons = []
            for i, cp in enumerate(cp_list):
                cp_num = cp.get('number', cp.get('checkpoint_number', i + 1))
                timestamp = cp.get('timestamp', cp.get('created', ''))
                token_count = cp.get('token_count', cp.get('tokens', 0))
                msg_count = cp.get('message_count', cp.get('messages', 0))

                # Format timestamp (show date + time if available)
                time_str = ""
                if timestamp:
                    try:
                        from datetime import datetime
                        if isinstance(timestamp, (int, float)):
                            dt = datetime.fromtimestamp(timestamp)
                        else:
                            dt = datetime.fromisoformat(str(timestamp).replace('Z', '+00:00'))
                        time_str = dt.strftime("%m/%d %H:%M")
                    except Exception:
                        time_str = str(timestamp)[:16]

                # Build summary line
                label_parts = [f"#{cp_num}"]
                if time_str:
                    label_parts.append(time_str)
                if token_count:
                    if token_count >= 1000:
                        label_parts.append(f"{token_count / 1000:.1f}K tok")
                    else:
                        label_parts.append(f"{token_count} tok")
                if msg_count:
                    label_parts.append(f"{msg_count} msgs")

                text += f"  📄 <b>Checkpoint {cp_num}</b>"
                if time_str:
                    text += f" — {time_str}"
                if token_count:
                    tk = f"{token_count / 1000:.1f}K" if token_count >= 1000 else str(token_count)
                    text += f" · {tk} tokens"
                if msg_count:
                    text += f" · {msg_count} msgs"
                text += "\n"

                # View button (callback data must fit in 64 bytes)
                btn_label = f"📄 #{cp_num}"
                if time_str:
                    btn_label += f" ({time_str})"
                buttons.append([InlineKeyboardButton(
                    btn_label,
                    callback_data=f"ctxcp:{cp_num}",
                )])

            # Limit text length for Telegram
            if len(text) > 3800:
                text = text[:3800] + "\n... (truncated)"

            buttons.append([InlineKeyboardButton("↩️ Back to Context", callback_data="ctx:refresh")])
            await query.edit_message_text(
                text,
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(buttons),
            )

        elif payload == "adjust":
            stats = await self._fetch_context_stats()
            current_limit = stats.get('soft_limit', 0) if stats else 0
            keyboard = self._build_soft_limit_keyboard(current_limit)

            limit_display = f"{current_limit / 1000:.0f}K" if current_limit >= 1000 else str(current_limit)
            await query.edit_message_text(
                f"⚙️ <b>Adjust Soft Limit</b>\n"
                "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                f"Current: <b>{limit_display}</b> tokens\n\n"
                "Select a preset or enter a custom value.\n"
                "The soft limit controls when context\n"
                "compaction (summarization) triggers.",
                parse_mode="HTML",
                reply_markup=keyboard,
            )

    async def _cb_context_limit(self, query, payload: str) -> None:
        """Handle soft limit adjustment from inline keyboard.

        Callback data: ctxlim:<value> or ctxlim:custom
        """
        if payload == "custom":
            _cid = query.message.chat_id
            cs = self._get_chat_state(_cid)
            cs.pending_action = "set_soft_limit"
            await query.answer("Send the new soft limit value")
            await query.edit_message_text(
                "⚙️ <b>Custom Soft Limit</b>\n\n"
                "Send the new soft limit as a number (in tokens).\n"
                "Example: <code>50000</code> or <code>50k</code>\n\n"
                "Send /context to cancel.",
                parse_mode="HTML",
            )
            return

        # Parse numeric value
        try:
            new_limit = int(payload)
        except ValueError:
            await query.answer("Invalid limit value.")
            return

        if new_limit < 15000 or new_limit > 2000000:
            await query.answer("Limit must be between 15K and 2M tokens.")
            return

        # Fetch current stats for baseline_overhead
        stats = await self._fetch_context_stats()
        baseline = 0
        model_limit = 1000000
        if stats:
            # Use the comprehensive baseline_overhead from context_stats
            # (includes system_prompt, tools, memory, soul, skills, roles)
            baseline = stats.get('baseline_overhead', 0)
            model_limit = stats.get('model_limit', 1000000)

        # POST to /api/config/soft_limit
        import httpx as _httpx
        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                resp = await client.post(
                    f"http://localhost:{self.server_port}/api/config/soft_limit",
                    json={
                        "soft_limit": new_limit,
                        "baseline_overhead": baseline,
                        "model_limit": model_limit,
                    },
                )
                if resp.status_code == 200:
                    body = resp.json()
                    actual_limit = body.get('soft_limit', new_limit)
                    actual_display = f"{actual_limit / 1000:.0f}K" if actual_limit >= 1000 else str(actual_limit)
                    # UX Transparency: explain when backend adjusts the value
                    if actual_limit > new_limit:
                        await query.answer(
                            f"Adjusted {new_limit // 1000}K → {actual_display} "
                            f"(overhead ~{baseline // 1000}K)",
                            show_alert=True,
                        )
                    else:
                        await query.answer(f"Soft limit set to {actual_display}")
                    print(f"📊 [Telegram] Soft limit updated to {actual_limit:,}")
                else:
                    error = resp.text[:100]
                    await query.answer(f"Error: {error}")
                    return
        except Exception as e:
            await query.answer(f"Error: {str(e)[:80]}")
            return

        # Refresh context panel to show new limit
        text, keyboard = await self._build_context_panel()
        try:
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=keyboard)
        except Exception as e:
            if "message is not modified" not in str(e).lower():
                logger.warning(f"[Telegram] Context limit refresh failed: {e}")

    async def _cb_checkpoint_view(self, query, payload: str) -> None:
        """View a specific checkpoint's content.

        Callback data: ctxcp:<checkpoint_number>
        """
        try:
            cp_num = int(payload)
        except ValueError:
            await query.answer("Invalid checkpoint number.")
            return

        await query.answer(f"Loading checkpoint #{cp_num}...")

        content = await self._fetch_checkpoint_content(cp_num)
        if content is None:
            back_kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("↩️ Back to Checkpoints", callback_data="ctx:checkpoints")],
            ])
            await query.edit_message_text(
                f"❌ Checkpoint #{cp_num} not found or could not be loaded.",
                parse_mode="HTML",
                reply_markup=back_kb,
            )
            return

        # Extract relevant fields from checkpoint content
        manifest = content.get('manifest', content.get('content', ''))
        timestamp = content.get('timestamp', content.get('created', ''))
        token_count = content.get('token_count', content.get('tokens', 0))
        msg_count = content.get('message_count', content.get('messages', 0))

        # If manifest is a dict, try to get its text representation
        if isinstance(manifest, dict):
            manifest = manifest.get('text', manifest.get('content', str(manifest)))
        if isinstance(manifest, list):
            manifest = '\n'.join(str(item) for item in manifest)
        manifest = str(manifest) if manifest else "(empty)"

        # Format timestamp
        time_str = ""
        if timestamp:
            try:
                from datetime import datetime
                if isinstance(timestamp, (int, float)):
                    dt = datetime.fromtimestamp(timestamp)
                else:
                    dt = datetime.fromisoformat(str(timestamp).replace('Z', '+00:00'))
                time_str = dt.strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                time_str = str(timestamp)[:19]

        header = f"📄 <b>Checkpoint #{cp_num}</b>\n"
        header += "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        if time_str:
            header += f"🕐 {time_str}\n"
        if token_count:
            tk = f"{token_count / 1000:.1f}K" if token_count >= 1000 else str(token_count)
            header += f"📊 {tk} tokens"
            if msg_count:
                header += f" · {msg_count} messages"
            header += "\n"
        header += "\n"

        # Truncate manifest to fit Telegram's 4096 limit
        safe_manifest = _html.escape(manifest, quote=False)
        max_manifest_len = 4096 - len(header) - 100  # Reserve space for buttons + tags
        if max_manifest_len < 200:
            max_manifest_len = 200
        if len(safe_manifest) > max_manifest_len:
            safe_manifest = safe_manifest[:max_manifest_len] + "\n... (truncated)"

        text = header + f"<pre>{safe_manifest}</pre>"

        # Ensure total length fits
        if len(text) > 4096:
            text = text[:4080] + "\n...</pre>"

        back_kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("↩️ Back to Checkpoints", callback_data="ctx:checkpoints")],
            [InlineKeyboardButton("↩️ Back to Context", callback_data="ctx:refresh")],
        ])

        try:
            await query.edit_message_text(text, parse_mode="HTML", reply_markup=back_kb)
        except Exception as e:
            err_str = str(e).lower()
            if "parse entities" in err_str or "can't parse" in err_str:
                # HTML parse error — retry without <pre> tags
                plain_text = header + manifest[:max_manifest_len]
                if len(plain_text) > 4096:
                    plain_text = plain_text[:4080] + "\n..."
                try:
                    await query.edit_message_text(
                        plain_text,
                        reply_markup=back_kb,
                    )
                except Exception:
                    await query.edit_message_text(
                        f"❌ Could not display checkpoint #{cp_num} content.\n"
                        "The manifest may contain unparseable characters.",
                        parse_mode="HTML",
                        reply_markup=back_kb,
                    )
            elif "message is not modified" not in err_str:
                logger.warning(f"[Telegram] Checkpoint view edit failed: {e}")

    @staticmethod
    def _get_project_label() -> str:
        """Return the file browser header label."""
        return "Project Files"

    async def _get_file_security_async(self) -> 'TelegramFileSecurity':
        """Async-compatible lazy-init for TelegramFileSecurity.

        Resolves the active project root by querying the server's file API,
        which uses get_active_project_root(). This ensures the security gate
        and file browser operate on the same directory — critical when the
        user switches projects at runtime.
        """
        import httpx as _httpx
        import os

        project_root = None

        # ── Primary: Ask the server for the active project root ──
        # The /api/telegram/status endpoint includes project_root from
        # get_active_project_root(), ensuring bridge and server agree.
        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(3.0)) as client:
                resp = await client.get(
                    f"http://localhost:{self.server_port}/api/telegram/status"
                )
                if resp.status_code == 200:
                    body = resp.json()
                    pr = body.get("project_root")
                    if pr and os.path.isdir(pr):
                        project_root = str(pr)
        except Exception:
            pass

        # ── Fallback: Derive from relay_dir parent ──
        if not project_root:
            relay_path = Path(self.relay_dir)
            candidate = str(relay_path.parent if relay_path.is_absolute()
                            else relay_path.resolve().parent)
            if os.path.isdir(candidate):
                project_root = candidate

        if not project_root:
            project_root = os.getcwd()

        # ── Invalidate cache if the project root changed ──
        if self._file_security is not None:
            if self._file_security._project_root == project_root:
                return self._file_security
            logger.info(f"[Security] Project root changed → reinitializing")

        self._file_security = TelegramFileSecurity(project_root)
        logger.info(f"[Security] Initialized file security for: {project_root}")
        return self._file_security

    async def _build_files_keyboard(self, chat_id: int) -> Optional['InlineKeyboardMarkup']:
        """Build paginated file browser keyboard for the current directory.

        Security: All files are filtered through TelegramFileSecurity before
        being listed. Blocked files (secrets, gitignored, etc.) are invisible.
        """
        PAGE_SIZE = 8
        cs = self._get_chat_state(chat_id)
        import httpx as _httpx

        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                resp = await client.get(
                    f"http://localhost:{self.server_port}/api/files/list"
                )
                if resp.status_code != 200:
                    return None
                all_files = resp.json()
                if not isinstance(all_files, list):
                    return None
        except Exception:
            return None

        # ── Security Layer: Filter out blocked/gitignored files ──
        security = await self._get_file_security_async()
        all_files = security.filter_file_list(all_files)

        # ── Search filter: If active, match against full relative path ──
        search_q = cs.files_search.strip().lower()
        if search_q:
            all_files = [
                fp for fp in all_files
                if search_q in fp.lower()
            ]

        cwd = cs.files_cwd
        # Filter to items in the current directory
        dirs_set = set()
        files_here = []
        cwd_prefix = (cwd + "/") if cwd else ""

        for fpath in all_files:
            if not fpath.startswith(cwd_prefix):
                continue
            remainder = fpath[len(cwd_prefix):]
            if "/" in remainder:
                # It's inside a subdirectory
                subdir = remainder.split("/")[0]
                dirs_set.add(subdir)
            else:
                if remainder:  # It's a file in this directory
                    files_here.append(remainder)

        # Build sorted listing: directories first, then files
        entries = []
        for d in sorted(dirs_set):
            entries.append(("dir", d))
        for f in sorted(files_here):
            entries.append(("file", f))

        total = len(entries)
        max_page = max(0, (total - 1) // PAGE_SIZE)
        cs.files_page = max(0, min(cs.files_page, max_page))
        page = cs.files_page
        start = page * PAGE_SIZE
        page_entries = entries[start:start + PAGE_SIZE]

        buttons = []

        # Top row: Back (if not root) + Search
        top_row = []
        if cwd:
            top_row.append(InlineKeyboardButton(
                "📂 ↩️ Back", callback_data="files:__up__"
            ))
        top_row.append(InlineKeyboardButton(
            "🔍 Search" if not search_q else f"🔍 '{search_q[:12]}'",
            callback_data="files:__search__"
        ))
        if search_q:
            top_row.append(InlineKeyboardButton(
                "✖ Clear", callback_data="files:__clear_search__"
            ))
        buttons.append(top_row)

        # Security indicator
        if total == 0 and search_q:
            buttons.append([InlineKeyboardButton(
                f"No files matching '{search_q[:20]}'", callback_data="noop:"
            )])
        elif total == 0:
            buttons.append([InlineKeyboardButton("(empty folder)", callback_data="noop:")])

        for entry_type, name in page_entries:
            if entry_type == "dir":
                label = f"📂 {name}/"
                cb_path = f"{cwd}/{name}" if cwd else name
                cb_prefix = "files:d:"
            else:
                icon = self._file_icon(name)
                label = f"{icon} {name}"
                cb_path = f"{cwd}/{name}" if cwd else name
                cb_prefix = "files:f:"

            cb_data = f"{cb_prefix}{cb_path}"
            # Telegram callback_data limit: 64 bytes — use hash lookup for long paths
            if len(cb_data.encode('utf-8')) > 64:
                import hashlib
                short_key = hashlib.sha256(cb_path.encode('utf-8')).hexdigest()[:12]
                cs.file_path_map[short_key] = cb_path
                cb_data = f"{cb_prefix}@{short_key}"
            buttons.append([InlineKeyboardButton(label, callback_data=cb_data)])

        # Pagination
        if total > PAGE_SIZE:
            nav_row = []
            if page > 0:
                nav_row.append(InlineKeyboardButton("◀️ Prev", callback_data="files:__prev__"))
            nav_row.append(InlineKeyboardButton(
                f"{page + 1}/{max_page + 1} ({total})", callback_data="noop:"
            ))
            if page < max_page:
                nav_row.append(InlineKeyboardButton("▶️ Next", callback_data="files:__next__"))
            buttons.append(nav_row)

        # Bottom: security badge + back to menu
        bottom_row = [
            InlineKeyboardButton("🔒 Secured", callback_data="noop:"),
            InlineKeyboardButton("↩️ Menu", callback_data="menu:back"),
        ]
        buttons.append(bottom_row)
        return InlineKeyboardMarkup(buttons)

    @staticmethod
    def _file_icon(filename: str) -> str:
        """Return an emoji icon based on file extension."""
        ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
        icons = {
            'py': '🐍', 'js': '🟨', 'ts': '🔷', 'jsx': '⚛️', 'tsx': '⚛️',
            'html': '🌐', 'css': '🎨', 'scss': '🎨', 'json': '📋',
            'md': '📝', 'txt': '📄', 'yml': '⚙️', 'yaml': '⚙️',
            'toml': '⚙️', 'ini': '⚙️', 'cfg': '⚙️',
            'sh': '🖥️', 'bat': '🖥️', 'ps1': '🖥️',
            'png': '🖼️', 'jpg': '🖼️', 'gif': '🖼️', 'svg': '🖼️',
            'zip': '📦', 'tar': '📦', 'gz': '📦',
            'sql': '🗃️', 'db': '🗃️',
            'lock': '🔒', 'env': '🔐',
        }
        return icons.get(ext, '📄')

    async def _cb_files(self, query, payload: str) -> None:
        """Handle file browser navigation callbacks."""
        _cid = query.message.chat_id
        cs = self._get_chat_state(_cid)

        async def _refresh_files_view(q) -> None:
            """Shared helper: rebuild file keyboard and update the message."""
            keyboard = await self._build_files_keyboard(_cid)
            if keyboard is None:
                fallback_kb = InlineKeyboardMarkup([
                    [InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back")],
                ])
                await q.edit_message_text(
                    "❌ Could not load files. Server may be unreachable.",
                    parse_mode="HTML",
                    reply_markup=fallback_kb,
                )
                return
            cwd_display = _html.escape(cs.files_cwd or "/", quote=False)
            search_indicator = ""
            if cs.files_search:
                safe_q = _html.escape(cs.files_search[:30], quote=False)
                search_indicator = f"\n🔍 Filter: <code>{safe_q}</code>"
            await q.edit_message_text(
                f"📁 <b>Project Files</b> 🔒\n<code>{cwd_display}</code>{search_indicator}",
                parse_mode="HTML",
                reply_markup=keyboard,
            )

        if payload == "__up__":
            if "/" in cs.files_cwd:
                cs.files_cwd = cs.files_cwd.rsplit("/", 1)[0]
            else:
                cs.files_cwd = ""
            cs.files_page = 0
            await query.answer()
            await _refresh_files_view(query)
            return

        if payload == "__prev__":
            cs.files_page = max(0, cs.files_page - 1)
            await query.answer(f"Page {cs.files_page + 1}")
            await _refresh_files_view(query)
            return

        if payload == "__next__":
            cs.files_page += 1
            await query.answer(f"Page {cs.files_page + 1}")
            await _refresh_files_view(query)
            return

        # Search: prompt user for search query
        if payload == "__search__":
            cs.pending_action = "files_search"
            await query.answer("Type your search query...")
            await query.edit_message_text(
                "🔍 <b>File Search</b>\n\n"
                "Type a filename or path fragment to search for.\n"
                "Example: <code>config</code>, <code>.py</code>, <code>utils/</code>\n\n"
                "Send /menu to cancel.",
                parse_mode="HTML",
            )
            return

        # Clear search filter
        if payload == "__clear_search__":
            cs.files_search = ""
            cs.files_page = 0
            await query.answer("Search cleared")
            await _refresh_files_view(query)
            return

        # Directory navigation: "d:path/to/dir" or "d:@hashkey"
        if payload.startswith("d:"):
            dir_path = payload[2:]
            if dir_path.startswith("@"):
                dir_path = cs.file_path_map.get(dir_path[1:], dir_path)
            cs.files_cwd = dir_path
            cs.files_page = 0
            await query.answer()
            await _refresh_files_view(query)
            return

        # File view: "f:path/to/file" or "f:@hashkey"
        if payload.startswith("f:"):
            file_path = payload[2:]
            if file_path.startswith("@"):
                file_path = cs.file_path_map.get(file_path[1:], file_path)
            await query.answer("Loading file...")
            await self._send_file_preview(_cid, file_path)
            return

        await query.answer("Unknown files action.")

    async def _send_file_preview(self, chat_id: int, file_path: str) -> None:
        """Fetch and send a file's content with security redaction.

        Security layers applied:
        1. Path access check (blocklist + gitignore)
        2. Image files → send as Telegram photo
        3. Binary file guard (non-image binaries blocked)
        4. Content redaction (API keys, tokens, PII)
        """
        import httpx as _httpx
        import urllib.parse

        security = await self._get_file_security_async()

        # ── Security Layer 1: Path access check (applies to ALL files) ──
        from server.engine.telegram_security import is_path_blocked
        if is_path_blocked(file_path):
            await self._app.bot.send_message(
                chat_id=chat_id,
                text=f"🔒 This file is blocked for security reasons.\n\n"
                     f"<code>{_html.escape(file_path, quote=False)}</code>",
                parse_mode="HTML",
            )
            return
        if security._gitignore.is_ignored(file_path):
            await self._app.bot.send_message(
                chat_id=chat_id,
                text=f"🔒 This file is excluded by .gitignore.\n\n"
                     f"<code>{_html.escape(file_path, quote=False)}</code>",
                parse_mode="HTML",
            )
            return

        # ── Image files: send as Telegram photo instead of text preview ──
        _IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp'}
        ext = ''
        if '.' in file_path:
            ext = '.' + file_path.rsplit('.', 1)[-1].lower()
        if ext in _IMAGE_EXTS:
            await self._send_image_preview(chat_id, file_path, security)
            return

        # ── Security Layer: Check remaining binary/text viewability ──
        can_view, reason = security.can_view_content(file_path)
        if not can_view:
            await self._app.bot.send_message(
                chat_id=chat_id,
                text=f"{reason}\n\n<code>{_html.escape(file_path, quote=False)}</code>",
                parse_mode="HTML",
            )
            return

        try:
            encoded = urllib.parse.quote(file_path, safe='')
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                resp = await client.get(
                    f"http://localhost:{self.server_port}/api/files/read?path={encoded}"
                )
                if resp.status_code != 200:
                    await self._app.bot.send_message(
                        chat_id=chat_id,
                        text=f"❌ Could not read <code>{_html.escape(file_path)}</code>",
                        parse_mode="HTML",
                    )
                    return
                body = resp.json()
                content = body.get('content', '')
        except Exception as e:
            await self._app.bot.send_message(
                chat_id=chat_id,
                text=f"❌ Error reading file: {_html.escape(str(e)[:200])}",
                parse_mode="HTML",
            )
            return

        # ── Security Layer: Redact secrets from content ──
        content, redaction_count = security.get_safe_content(file_path, content)

        lines = content.split('\n')
        total_lines = len(lines)
        preview_lines = lines[:60]
        preview = '\n'.join(preview_lines)

        # Determine language for syntax hint
        ext = file_path.rsplit('.', 1)[-1].lower() if '.' in file_path else ''
        icon = self._file_icon(file_path)
        safe_path = _html.escape(file_path, quote=False)

        # File info header
        size_kb = len(content) / 1024
        redact_badge = f"\n🔒 {redaction_count} secret(s) redacted" if redaction_count > 0 else ""
        header = (
            f"{icon} <b>{safe_path}</b>\n"
            f"📏 {total_lines} lines · {size_kb:.1f} KB{redact_badge}"
        )

        # Reserve space for header + <pre></pre> tags + ellipsis suffix
        overhead = len(header) + len("\n<pre>") + len("</pre>") + 50
        max_content = max(100, 4096 - overhead)
        truncated_preview = preview[:max_content]
        safe_content = _html.escape(truncated_preview, quote=False)
        if total_lines > 60:
            safe_content += f"\n\n... ({total_lines - 60} more lines)"

        text = f"{header}\n<pre>{safe_content}</pre>"
        # Final safety clamp — should never trigger given the math above
        if len(text) > 4096:
            # Trim the safe_content portion, preserving valid HTML structure
            trim_by = len(text) - 4090
            safe_content = safe_content[:len(safe_content) - trim_by]
            text = f"{header}\n<pre>{safe_content}</pre>"

        try:
            await self._app.bot.send_message(
                chat_id=chat_id,
                text=text,
                parse_mode="HTML",
            )
        except Exception:
            # Fallback without HTML if parse fails
            try:
                plain = f"{file_path}\n{total_lines} lines · {size_kb:.1f} KB\n\n{preview[:3500]}"
                await self._app.bot.send_message(chat_id=chat_id, text=plain[:4096])
            except Exception:
                pass

    async def _send_image_preview(self, chat_id: int, file_path: str, security) -> None:
        """Send an image file as a Telegram photo.

        Downloads the image from the server's /project/ endpoint (which
        resolves paths against get_active_project_root()) and sends it
        as a Telegram photo.  This avoids any project-root mismatch.
        """
        import httpx as _httpx
        import urllib.parse
        import io

        encoded = urllib.parse.quote(file_path, safe='/')
        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(10.0)) as client:
                resp = await client.get(
                    f"http://localhost:{self.server_port}/project/{encoded}"
                )
                if resp.status_code != 200:
                    await self._app.bot.send_message(
                        chat_id=chat_id,
                        text=f"❌ Image file not found:\n<code>{_html.escape(file_path)}</code>",
                        parse_mode="HTML",
                    )
                    return

                image_bytes = resp.content
        except Exception as e:
            await self._app.bot.send_message(
                chat_id=chat_id,
                text=f"❌ Error loading image:\n<code>{_html.escape(file_path)}</code>"
                     f"\n\n{_html.escape(str(e)[:200])}",
                parse_mode="HTML",
            )
            return

        # Telegram photo upload limit: 10 MB
        if len(image_bytes) > 10 * 1024 * 1024:
            size_mb = len(image_bytes) / (1024 * 1024)
            await self._app.bot.send_message(
                chat_id=chat_id,
                text=f"📦 Image too large for Telegram ({size_mb:.1f} MB).\n\n"
                     f"<code>{_html.escape(file_path)}</code>",
                parse_mode="HTML",
            )
            return

        icon = self._file_icon(file_path)
        safe_path = _html.escape(file_path, quote=False)
        size_kb = len(image_bytes) / 1024
        caption = f"{icon} <b>{safe_path}</b>\n📐 {size_kb:.1f} KB"

        try:
            await self._app.bot.send_photo(
                chat_id=chat_id,
                photo=io.BytesIO(image_bytes),
                caption=caption,
                parse_mode="HTML",
            )
        except Exception as e:
            logger.warning(f"[Files] Failed to send image {file_path}: {e}")
            await self._app.bot.send_message(
                chat_id=chat_id,
                text=f"❌ Could not send image:\n<code>{_html.escape(file_path)}</code>"
                     f"\n\n{_html.escape(str(e)[:200])}",
                parse_mode="HTML",
            )

    # ════════════════════════════════════════════════════════════════
    # Feature: 📊 Project Health Dashboard
    # ════════════════════════════════════════════════════════════════

    async def _handle_dashboard(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show a rich project health dashboard with git info, file stats, and metrics."""
        if not await self._require_auth(update):
            return
        text = await self._build_dashboard_text()
        back_kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Refresh", callback_data="menu:dashboard"),
             InlineKeyboardButton("↩️ Menu", callback_data="menu:back")],
        ])
        await update.message.reply_text(text, parse_mode="HTML", reply_markup=back_kb)

    async def _build_dashboard_text(self) -> str:
        """Build the full dashboard text. Shared by /dashboard command and menu:dashboard."""
        import httpx as _httpx

        sections = []
        sections.append("📊 <b>Project Dashboard</b>")
        sections.append("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")

        # --- Git Info ---
        git_info = await self._get_git_info()
        if git_info:
            sections.append("")
            sections.append("🔀 <b>Git</b>")
            if git_info.get('branch'):
                sections.append(f"   Branch: <code>{_html.escape(git_info['branch'])}</code>")
            if git_info.get('last_commit'):
                sections.append(f"   Last commit: <code>{_html.escape(git_info['last_commit'][:60])}</code>")
            if git_info.get('author'):
                sections.append(f"   Author: {_html.escape(git_info['author'])}")
            if git_info.get('dirty_count') is not None:
                sections.append(f"   Modified files: {git_info['dirty_count']}")

        # --- File Stats ---
        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(5.0)) as client:
                resp = await client.get(
                    f"http://localhost:{self.server_port}/api/files/list"
                )
                if resp.status_code == 200:
                    all_files = resp.json()
                    if not isinstance(all_files, list):
                        raise ValueError("Unexpected response type")
                    total_files = len([f for f in all_files if not f.endswith('/')])

                    # Count by extension (top 6)
                    ext_counts: Dict[str, int] = {}
                    for fpath in all_files:
                        if fpath.endswith('/'):
                            continue
                        ext = fpath.rsplit('.', 1)[-1].lower() if '.' in fpath else 'other'
                        ext_counts[ext] = ext_counts.get(ext, 0) + 1
                    top_exts = sorted(ext_counts.items(), key=lambda x: x[1], reverse=True)[:6]

                    sections.append("")
                    sections.append(f"📂 <b>Files</b>: {total_files:,} total")
                    for ext, count in top_exts:
                        icon = self._file_icon(f"x.{ext}")
                        bar = "█" * min(count, 20)
                        sections.append(f"   {icon} .{ext}: {count} {bar}")
        except Exception:
            pass

        # --- Chat Stats ---
        try:
            chats_dir = Path(self.relay_dir) / "chats"
            if chats_dir.exists():
                chat_files = list(chats_dir.glob("*.json"))
                sections.append("")
                sections.append(f"💬 <b>Chats</b>: {len(chat_files)}")
                sections.append(f"   Active: <code>{_html.escape(self.state.current_chat)}</code>")
        except Exception:
            pass

        # --- System Status ---
        snap = self.state.snapshot()
        mode_labels = {"strict_chat": "🚫 Strictly Chat", "chat": "💬 Chat", "code": "🔧 Code", "semiauto": "🔁 Semi-Auto", "auto": "⚡ Auto"}
        sections.append("")
        sections.append("⚡ <b>System</b>")
        sections.append(f"   Mode: {mode_labels.get(snap['mode'], snap['mode'])}")
        sections.append(f"   Agent: <code>{_html.escape(snap['agent'] or 'none')}</code>")
        sections.append(f"   Relay: {'🟢 ON' if snap['relay'] else '🔴 OFF'}")
        sections.append(f"   State: {'🟢 Streaming' if snap['streaming'] else '⚪ Idle'}")

        # --- Pins Count ---
        pins = self._read_pins()
        if pins:
            sections.append(f"   📌 Pins: {len(pins)}")

        text = "\n".join(sections)
        if len(text) > 4096:
            text = text[:4080] + "\n..."
        return text

    async def _get_git_info(self) -> Optional[dict]:
        """Fetch git information by calling git commands via the terminal API.

        Uses a single HTTP client for all commands to minimize connection overhead.
        """
        import httpx as _httpx

        results = {}
        commands = {
            'branch': 'git rev-parse --abbrev-ref HEAD',
            'last_commit': 'git log -1 --format=%s',
            'author': 'git log -1 --format=%an',
            'dirty_count': 'git status --porcelain',
        }

        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(10.0)) as client:
                for key, cmd in commands.items():
                    try:
                        resp = await client.post(
                            f"http://localhost:{self.server_port}/api/terminal/execute",
                            json={"command": cmd},
                        )
                        if resp.status_code == 200:
                            body = resp.json()
                            output = body.get('output', '').strip()
                            if key == 'dirty_count':
                                results[key] = len([l for l in output.split('\n') if l.strip()])
                            else:
                                results[key] = output
                    except Exception:
                        continue
        except Exception:
            pass

        return results if results else None

    # ════════════════════════════════════════════════════════════════
    # Feature: 🔍 Remote Code Search (/grep)
    # ════════════════════════════════════════════════════════════════

    async def _handle_grep(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Search code in the project. Usage: /grep <query> or two-step flow."""
        if not await self._require_auth(update):
            return

        # Check if query was provided inline
        args = context.args
        if args:
            query = " ".join(args)
            await self._execute_grep(update, query)
        else:
            self._get_chat_state(update.effective_chat.id).pending_action = "grep_query"
            await update.message.reply_text(
                "🔍 <b>Code Search</b>\n\n"
                "Send your search query (text or regex).\n"
                "Example: <code>def handle_</code> or <code>TODO</code>\n\n"
                "Send /menu to cancel.",
                parse_mode="HTML",
            )

    async def _execute_grep(self, update: Update, query: str) -> None:
        """Execute a code search via the terminal API and display results."""
        import httpx as _httpx

        if not query:
            await update.message.reply_text("⚠️ Empty search query.")
            return

        safe_query = _html.escape(query, quote=False)
        await update.message.reply_text(
            f"🔍 Searching for <code>{safe_query}</code>...",
            parse_mode="HTML",
        )

        # Sanitize for shell safety: strip all characters that could break
        # out of the findstr /c:"..." argument on Windows
        import re
        sanitized = re.sub(r'["|&><^;%!`\x00-\x1f]', '', query)
        if not sanitized.strip():
            await update.message.reply_text("⚠️ Query contains only special characters.")
            return
        if len(sanitized) > 200:
            sanitized = sanitized[:200]
        cmd = f'findstr /s /n /i /c:"{sanitized}" *.py *.js *.ts *.html *.css *.json *.md *.yaml *.yml *.toml'

        try:
            async with _httpx.AsyncClient(timeout=_httpx.Timeout(15.0)) as client:
                resp = await client.post(
                    f"http://localhost:{self.server_port}/api/terminal/execute",
                    json={"command": cmd},
                )
                if resp.status_code != 200:
                    await update.message.reply_text(
                        "❌ Search failed. Server returned an error.",
                        parse_mode="HTML",
                    )
                    return
                body = resp.json()
                output = body.get('output', '')
        except Exception as e:
            await update.message.reply_text(
                f"❌ Search error: {_html.escape(str(e)[:200])}",
                parse_mode="HTML",
            )
            return

        if not output or not output.strip():
            await update.message.reply_text(
                f"🔍 No results for <code>{safe_query}</code>",
                parse_mode="HTML",
            )
            return

        # Parse and format results
        lines = output.strip().split('\n')
        total = len(lines)
        display_lines = lines[:30]  # Show first 30 matches

        # Group by file
        results_text = f"🔍 <b>Results for</b> <code>{safe_query}</code>\n"
        results_text += f"Found {total} match{'es' if total != 1 else ''}"
        if total > 30:
            results_text += f" (showing first 30)"
        results_text += "\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"

        for line in display_lines:
            safe_line = _html.escape(line[:120], quote=False)
            results_text += f"<code>{safe_line}</code>\n"

        if len(results_text) > 4096:
            results_text = results_text[:4080] + "\n..."

        nav_kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔍 Search Again", callback_data="menu:grep"),
             InlineKeyboardButton("↩️ Menu", callback_data="menu:back")],
        ])
        await update.message.reply_text(results_text, parse_mode="HTML", reply_markup=nav_kb)

    # ════════════════════════════════════════════════════════════════
    # Feature: 📌 Snippet Bookmarks (/pin)
    # ════════════════════════════════════════════════════════════════

    async def _handle_pin(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Manage bookmarked snippets. /pin to list, /pin <tag> to view, /pin save to add."""
        if not await self._require_auth(update):
            return

        args = context.args
        if not args:
            # List all pins
            pins = self._read_pins()
            if not pins:
                await update.message.reply_text(
                    "📌 <b>No Pins Yet</b>\n\n"
                    "Save a snippet:\n"
                    "• /pin save — then paste your snippet\n"
                    "• Or reply to any AI message with /pin",
                    parse_mode="HTML",
                )
                return

            text = "📌 <b>Your Pins</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            buttons = []
            for i, pin in enumerate(pins):
                tag = pin.get('tag', f'pin_{i}')
                preview = pin.get('content', '')[:60].replace('\n', ' ')
                safe_tag = _html.escape(tag, quote=False)
                safe_preview = _html.escape(preview, quote=False)
                text += f"<b>#{safe_tag}</b> — <i>{safe_preview}</i>\n"
                # View button
                cb_data = f"pin:v:{i}"
                buttons.append([
                    InlineKeyboardButton(f"📌 #{safe_tag}", callback_data=cb_data),
                    InlineKeyboardButton("🗑️", callback_data=f"pin:d:{i}"),
                ])

            buttons.append([InlineKeyboardButton("➕ New Pin", callback_data="pin:new")])
            buttons.append([InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back")])

            if len(text) > 4096:
                text = text[:4080] + "\n..."

            await update.message.reply_text(
                text,
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(buttons),
            )
            return

        if args[0].lower() == "save":
            self._get_chat_state(update.effective_chat.id).pending_action = "pin_save"
            await update.message.reply_text(
                "📌 <b>New Pin</b>\n\n"
                "Send the content to pin.\n"
                "First line = tag name, rest = content.\n\n"
                "Example:\n<code>auth_fix\nThe auth bug was in line 42 of server.py</code>\n\n"
                "Send /menu to cancel.",
                parse_mode="HTML",
            )
            return

        # View a specific pin by tag
        tag = args[0].lower().strip('#')
        pins = self._read_pins()
        for pin in pins:
            if pin.get('tag', '').lower() == tag:
                safe_tag = _html.escape(pin['tag'], quote=False)
                safe_content = _html.escape(pin['content'][:3500], quote=False)
                ts = pin.get('timestamp', '')
                await update.message.reply_text(
                    f"📌 <b>#{safe_tag}</b>\n"
                    f"<i>{_html.escape(ts[:19])}</i>\n\n"
                    f"<pre>{safe_content}</pre>",
                    parse_mode="HTML",
                )
                return

        await update.message.reply_text(
            f"📌 Pin <code>{_html.escape(args[0])}</code> not found.",
            parse_mode="HTML",
        )

    async def _save_pin(self, update: Update, content: str) -> None:
        """Save a new pin from user input."""
        MAX_PINS = 50
        if not content:
            await update.message.reply_text("⚠️ Empty pin content.")
            return

        MAX_PIN_CONTENT = 4000  # Prevent bloating pins.json
        lines = content.split('\n', 1)
        tag = lines[0].strip().replace(' ', '_')[:30]
        body = lines[1].strip() if len(lines) > 1 else tag
        if not tag:
            tag = f"pin_{int(time.time())}"
        if len(body) > MAX_PIN_CONTENT:
            body = body[:MAX_PIN_CONTENT]

        pins = self._read_pins()
        if len(pins) >= MAX_PINS:
            await update.message.reply_text(
                f"⚠️ Pin limit reached ({MAX_PINS}). Delete old pins first.",
                parse_mode="HTML",
            )
            return
        pins.append({
            "tag": tag,
            "content": body,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
        self._write_pins(pins)

        safe_tag = _html.escape(tag, quote=False)
        await update.message.reply_text(
            f"📌 Pinned as <b>#{safe_tag}</b>\n"
            f"View with <code>/pin {safe_tag}</code>",
            parse_mode="HTML",
        )

    def _read_pins(self) -> list:
        """Read pins from relay/pins.json.

        Returns an empty list if the file doesn't exist, contains invalid
        JSON, or the root value is not a list.
        """
        pins_path = Path(self.relay_dir) / "pins.json"
        try:
            if pins_path.exists():
                with open(pins_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, list):
                    return data
                logger.warning("[Telegram] pins.json root is not a list — returning empty")
        except Exception as e:
            logger.warning(f"[Telegram] Failed to read pins.json: {e}")
        return []

    def _write_pins(self, pins: list) -> bool:
        """Write pins to relay/pins.json atomically."""
        pins_path = Path(self.relay_dir) / "pins.json"
        try:
            tmp_path = pins_path.with_suffix('.tmp')
            with open(tmp_path, 'w', encoding='utf-8') as f:
                json.dump(pins, f, indent=2, ensure_ascii=False)
            tmp_path.replace(pins_path)
            return True
        except Exception as e:
            logger.warning(f"[Telegram] Failed to write pins: {e}")
            return False

    async def _cb_pin(self, query, payload: str) -> None:
        """Handle pin management callbacks (view, delete, new)."""
        if payload == "new":
            self._get_chat_state(query.message.chat_id).pending_action = "pin_save"
            await query.answer("Send your pin content")
            await query.edit_message_text(
                "📌 <b>New Pin</b>\n\n"
                "Send the content to pin.\n"
                "First line = tag name, rest = content.\n\n"
                "Send /menu to cancel.",
                parse_mode="HTML",
            )
            return

        if payload.startswith("v:"):
            # View pin by index
            try:
                idx = int(payload[2:])
            except ValueError:
                await query.answer("Invalid pin.")
                return
            pins = self._read_pins()
            if idx < 0 or idx >= len(pins):
                await query.answer("Pin not found.")
                return
            pin = pins[idx]
            safe_tag = _html.escape(pin['tag'], quote=False)
            safe_content = _html.escape(pin['content'][:3500], quote=False)
            ts = pin.get('timestamp', '')
            await query.answer()
            try:
                await self._app.bot.send_message(
                    chat_id=query.message.chat_id,
                    text=f"📌 <b>#{safe_tag}</b>\n"
                         f"<i>{_html.escape(ts[:19])}</i>\n\n"
                         f"<pre>{safe_content}</pre>",
                    parse_mode="HTML",
                )
            except Exception:
                # Fallback without HTML
                try:
                    await self._app.bot.send_message(
                        chat_id=query.message.chat_id,
                        text=f"#{pin['tag']}\n{pin['content'][:3500]}",
                    )
                except Exception:
                    pass
            return

        if payload.startswith("d:"):
            # Delete pin by index
            try:
                idx = int(payload[2:])
            except ValueError:
                await query.answer("Invalid pin.")
                return
            pins = self._read_pins()
            if idx < 0 or idx >= len(pins):
                await query.answer("Pin not found.")
                return
            removed = pins.pop(idx)
            self._write_pins(pins)
            await query.answer(f"Deleted: #{removed.get('tag', '')}")

            # Refresh pin list
            if not pins:
                await query.edit_message_text(
                    "📌 <b>No pins remaining.</b>\n"
                    "Use /pin save to create one.",
                    parse_mode="HTML",
                )
                return

            text = "📌 <b>Your Pins</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            buttons = []
            for i, pin in enumerate(pins):
                tag = pin.get('tag', f'pin_{i}')
                preview = pin.get('content', '')[:60].replace('\n', ' ')
                safe_tag = _html.escape(tag, quote=False)
                safe_preview = _html.escape(preview, quote=False)
                text += f"<b>#{safe_tag}</b> — <i>{safe_preview}</i>\n"
                buttons.append([
                    InlineKeyboardButton(f"📌 #{safe_tag}", callback_data=f"pin:v:{i}"),
                    InlineKeyboardButton("🗑️", callback_data=f"pin:d:{i}"),
                ])
            buttons.append([InlineKeyboardButton("➕ New Pin", callback_data="pin:new")])
            buttons.append([InlineKeyboardButton("↩️ Back to Menu", callback_data="menu:back")])

            if len(text) > 4096:
                text = text[:4080] + "\n..."

            await query.edit_message_text(
                text,
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(buttons),
            )
            return

        await query.answer("Unknown pin action.")

    # ════════════════════════════════════════════════════════════════
    # Utility
    # ════════════════════════════════════════════════════════════════

    def _cleanup_streaming_state(self) -> None:
        """Reset all streaming-related state after a stream completes or fails.

        Centralizes the cleanup pattern used by _handle_text_message,
        _handle_photo_message, and _cb_quickmsg to prevent drift.
        """
        self.state.is_streaming = False
        self.state.streaming_text = ""
        self.state.streaming_agent = ""
        self.state.pending_approval = None
        with self.state._lock:
            self.state._active_handoff_chain = []
        self._active_consumer = None

    @staticmethod
    def _truncate(text: str, max_len: int = 200) -> str:
        """Truncate text for display, escaping HTML entities."""
        safe = _html.escape(text[:max_len], quote=False)
        if len(text) > max_len:
            safe += "..."
        return safe


# ════════════════════════════════════════════════════════════════════
# Bridge Manager (Singleton lifecycle for server.py)
# ════════════════════════════════════════════════════════════════════

class TelegramBridgeManager:
    """
    Manages the lifecycle of the Telegram bridge thread.
    Used by server.py to start/stop the bridge and query status.

    Thread-safe singleton — only one bridge can run at a time.
    """

    def __init__(self, relay_dir: str, server_port: int = 8080):
        self._relay_dir = relay_dir
        self._server_port = server_port
        self._lock = threading.Lock()
        self._thread: Optional[TelegramBridgeThread] = None
        self._auth = TelegramAuth(relay_dir)
        self._state = TelegramBridgeState()

    @property
    def auth(self) -> TelegramAuth:
        return self._auth

    @property
    def state(self) -> TelegramBridgeState:
        return self._state

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def start(self) -> dict:
        """
        Start the Telegram bridge. Returns a status dict.
        Validates prerequisites before launching the thread.
        """
        with self._lock:
            if self._thread and self._thread.is_alive():
                return {"ok": True, "status": "already_running"}

            # Validate prerequisites
            if not TELEGRAM_AVAILABLE:
                return {
                    "ok": False,
                    "error": "python-telegram-bot is not installed. "
                             "Run: pip install python-telegram-bot"
                }

            bot_token = self._auth.get_bot_token()
            if not bot_token:
                return {"ok": False, "error": "No bot token configured"}

            if not self._auth.is_totp_configured():
                return {"ok": False, "error": "TOTP secret not configured. Generate one first."}

            # Read telegram-specific settings
            config = self._auth._get_telegram_config()
            settings = config.get('settings', {})

            # Seed bridge state from persistent session_state.json (survives restarts).
            # This ensures the bridge starts with whatever state the IDE had last,
            # NOT the static 'default_interaction_mode' from telegram config.
            saved = read_session_state(self._relay_dir)
            if saved.get('mode') in ('strict_chat', 'chat', 'code', 'semiauto', 'auto'):
                self._state.interaction_mode = saved['mode']
            else:
                self._state.interaction_mode = settings.get('default_interaction_mode', 'code')
            if saved.get('chat') and isinstance(saved['chat'], str):
                self._state.current_chat = saved['chat']
            if saved.get('agent') and isinstance(saved['agent'], str):
                self._state.current_agent_id = saved['agent']
            if isinstance(saved.get('relay'), bool):
                self._state.relay_enabled = saved['relay']
            print(f"📱 [Telegram] Startup state from session_state.json: "
                  f"mode={self._state.interaction_mode}, "
                  f"chat={self._state.current_chat}, "
                  f"agent={self._state.current_agent_id or 'none'}, "
                  f"relay={'ON' if self._state.relay_enabled else 'OFF'}")

            # Restore auth sessions for previously-bound chat IDs
            self._auth.restore_sessions()

            # Launch bridge thread
            self._thread = TelegramBridgeThread(
                bot_token=bot_token,
                auth=self._auth,
                state=self._state,
                config=settings,
                server_port=self._server_port,
                relay_dir=self._relay_dir,
            )
            self._thread.start()

            # Wait for the bot to be ready (up to 10 seconds)
            ready = self._thread._ready.wait(timeout=10)
            if not ready:
                error = self._thread.last_error or "Bot failed to start within 10 seconds"
                return {"ok": False, "error": error}

            print(f"✅ [Telegram] Bridge started successfully")
            return {"ok": True, "status": "started"}

    def stop(self) -> dict:
        """Stop the Telegram bridge. Returns a status dict."""
        with self._lock:
            if not self._thread or not self._thread.is_alive():
                self._thread = None
                return {"ok": True, "status": "not_running"}

            self._thread.request_stop()
            self._thread.join(timeout=10)

            if self._thread.is_alive():
                print(f"⚠️ [Telegram] Bridge thread did not stop gracefully")
                return {"ok": False, "error": "Thread did not stop within 10s"}

            self._thread = None
            print(f"📱 [Telegram] Bridge stopped")
            return {"ok": True, "status": "stopped"}

    def restart(self) -> dict:
        """Restart the bridge (stop + start)."""
        self.stop()
        return self.start()

    def get_status(self) -> dict:
        """Get comprehensive bridge status for the API."""
        is_running = self.is_running
        state_snap = self._state.snapshot() if is_running else None
        last_error = None
        if self._thread:
            last_error = self._thread.last_error

        return {
            "running": is_running,
            "ready": is_running and self._thread and self._thread.is_ready,
            "enabled": self._auth.is_enabled(),
            "totp_configured": self._auth.is_totp_configured(),
            "bot_token_set": bool(self._auth.get_bot_token()),
            "authorized_chat_ids": self._auth.get_authorized_chat_ids(),
            "state": state_snap,
            "last_error": last_error,
            "telegram_lib_available": TELEGRAM_AVAILABLE,
        }


# ════════════════════════════════════════════════════════════════════
# Module-level singleton (lazy-initialized by server.py)
# ════════════════════════════════════════════════════════════════════

_bridge_manager: Optional[TelegramBridgeManager] = None
_bridge_manager_lock = threading.Lock()


def get_bridge_manager(relay_dir: str, server_port: int = 8080) -> TelegramBridgeManager:
    """Get or create the singleton TelegramBridgeManager."""
    global _bridge_manager
    with _bridge_manager_lock:
        if _bridge_manager is None:
            _bridge_manager = TelegramBridgeManager(relay_dir, server_port)
        return _bridge_manager
