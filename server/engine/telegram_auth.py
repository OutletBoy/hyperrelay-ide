"""
Telegram Bridge — Authentication Module
========================================
TOTP (Google Authenticator) generation, validation, chat ID binding,
and rate-limited brute-force protection.

All secrets live in relay/config.json under the 'telegram' key.
Nothing is hardcoded.

Author: HyperRelay Architect
Phase: Telegram Bridge M1
"""

import json
import time
import threading
from pathlib import Path
from typing import Optional, List, Dict, Any

try:
    import pyotp
    PYOTP_AVAILABLE = True
except ImportError:
    PYOTP_AVAILABLE = False

try:
    import qrcode
    import qrcode.image.svg
    import io
    import base64
    QRCODE_AVAILABLE = True
except ImportError:
    QRCODE_AVAILABLE = False


# ════════════════════════════════════════════════════════════════════
# Constants
# ════════════════════════════════════════════════════════════════════

TOTP_ISSUER = "HyperRelay"
TOTP_DIGITS = 6
TOTP_INTERVAL = 30           # Standard Google Authenticator interval

MAX_TOTP_ATTEMPTS = 5        # Per chat_id per window
TOTP_LOCKOUT_WINDOW = 60     # Seconds — attempt counter window
TOTP_LOCKOUT_DURATION = 900  # 15 minutes lockout after exceeding attempts

REAUTH_WINDOW_SECONDS = 86400  # 24 hours before requiring re-auth


class TelegramAuthError(Exception):
    """Raised for authentication failures."""
    pass


class TelegramAuth:
    """
    Manages TOTP-based authentication and chat ID binding for the
    Telegram Bridge.

    Thread-safe: all state mutations are guarded by self._lock.

    Usage:
        auth = TelegramAuth(relay_dir='/path/to/relay')
        secret = auth.generate_totp_secret()
        qr_uri = auth.get_totp_provisioning_uri(user_label='MyRelay')
        is_valid = auth.validate_totp(chat_id=123456, code='123456')
    """

    def __init__(self, relay_dir: str):
        self._relay_dir = Path(relay_dir)
        self._config_path = self._relay_dir / "config.json"
        self._lock = threading.Lock()

        # In-memory rate limiter: { chat_id: { 'attempts': [...timestamps], 'locked_until': float } }
        self._rate_limits: Dict[int, Dict[str, Any]] = {}

        # In-memory auth sessions: { chat_id: last_auth_timestamp }
        self._auth_sessions: Dict[int, float] = {}

    # ════════════════════════════════════════════════════════════════
    # Config I/O
    # ════════════════════════════════════════════════════════════════

    def _read_config(self) -> dict:
        """Read the full relay config.json."""
        try:
            with open(self._config_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError) as e:
            print(f"⚠️ [Telegram Auth] Config read error: {e}")
            return {}

    def _write_config(self, config: dict) -> None:
        """Write the full relay config.json atomically."""
        tmp_path = self._config_path.with_suffix('.json.tmp')
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
        tmp_path.replace(self._config_path)

    def _get_telegram_config(self) -> dict:
        """Get the 'telegram' section from config, or empty defaults."""
        config = self._read_config()
        return config.get('telegram', {})

    def _set_telegram_config(self, telegram_cfg: dict) -> None:
        """Merge updated telegram section back into the full config."""
        config = self._read_config()
        config['telegram'] = telegram_cfg
        self._write_config(config)

    # ════════════════════════════════════════════════════════════════
    # TOTP Secret Management
    # ════════════════════════════════════════════════════════════════

    def generate_totp_secret(self) -> str:
        """
        Generate a new TOTP secret and persist it to config.
        Returns the base32-encoded secret string.
        """
        if not PYOTP_AVAILABLE:
            raise TelegramAuthError("pyotp is not installed. Run: pip install pyotp")

        with self._lock:
            secret = pyotp.random_base32()
            tg_cfg = self._get_telegram_config()
            tg_cfg['totp_secret'] = secret
            # Clear any previously bound chat IDs when regenerating secret
            tg_cfg['authorized_chat_ids'] = []
            self._set_telegram_config(tg_cfg)
            # Clear in-memory sessions
            self._auth_sessions.clear()
            self._rate_limits.clear()

        print(f"🔐 [Telegram Auth] New TOTP secret generated")
        return secret

    def get_totp_secret(self) -> Optional[str]:
        """Return the stored TOTP secret, or None if not configured."""
        tg_cfg = self._get_telegram_config()
        return tg_cfg.get('totp_secret') or None

    def get_totp_provisioning_uri(self, user_label: str = "HyperRelay") -> Optional[str]:
        """
        Return the otpauth:// URI for scanning with Google Authenticator.
        Returns None if no secret is configured.
        """
        if not PYOTP_AVAILABLE:
            return None

        secret = self.get_totp_secret()
        if not secret:
            return None

        totp = pyotp.TOTP(secret, digits=TOTP_DIGITS, interval=TOTP_INTERVAL)
        return totp.provisioning_uri(name=user_label, issuer_name=TOTP_ISSUER)

    def get_totp_qr_code_base64(self, user_label: str = "HyperRelay") -> Optional[str]:
        """
        Generate a QR code PNG as a base64-encoded string for display in the UI.
        Returns None if qrcode library is not available or no secret is configured.
        """
        if not QRCODE_AVAILABLE:
            return None

        uri = self.get_totp_provisioning_uri(user_label)
        if not uri:
            return None

        img = qrcode.make(uri, box_size=6, border=2)
        buf = io.BytesIO()
        img.save(buf, format='PNG')
        buf.seek(0)
        return base64.b64encode(buf.read()).decode('ascii')

    # ════════════════════════════════════════════════════════════════
    # TOTP Validation
    # ════════════════════════════════════════════════════════════════

    def validate_totp(self, chat_id: int, code: str) -> bool:
        """
        Validate a 6-digit TOTP code for the given chat_id.
        Applies rate limiting and lockout protection.

        Returns True if valid, False otherwise.
        Raises TelegramAuthError if locked out.
        """
        if not PYOTP_AVAILABLE:
            raise TelegramAuthError("pyotp is not installed")

        secret = self.get_totp_secret()
        if not secret:
            raise TelegramAuthError("No TOTP secret configured")

        with self._lock:
            # Check lockout
            self._check_rate_limit(chat_id)

            totp = pyotp.TOTP(secret, digits=TOTP_DIGITS, interval=TOTP_INTERVAL)
            # valid_window=1 allows the previous and next 30-second code (clock drift tolerance)
            is_valid = totp.verify(code, valid_window=1)

            if is_valid:
                # Bind chat_id and record auth session
                self._bind_chat_id(chat_id)
                self._auth_sessions[chat_id] = time.time()
                # Reset rate limiter on success
                self._rate_limits.pop(chat_id, None)
                print(f"✅ [Telegram Auth] Chat {chat_id} authenticated via TOTP")
                return True
            else:
                # Record failed attempt
                self._record_failed_attempt(chat_id)
                return False

    # ════════════════════════════════════════════════════════════════
    # Chat ID Binding
    # ════════════════════════════════════════════════════════════════

    def _bind_chat_id(self, chat_id: int) -> None:
        """Add chat_id to the authorized whitelist (persisted). Must hold self._lock."""
        tg_cfg = self._get_telegram_config()
        authorized = tg_cfg.get('authorized_chat_ids', [])
        if chat_id not in authorized:
            authorized.append(chat_id)
            tg_cfg['authorized_chat_ids'] = authorized
            self._set_telegram_config(tg_cfg)
            print(f"🔗 [Telegram Auth] Chat {chat_id} bound to whitelist")

    def unbind_chat_id(self, chat_id: int) -> bool:
        """Remove a chat_id from the authorized whitelist. Returns True if removed."""
        with self._lock:
            tg_cfg = self._get_telegram_config()
            authorized = tg_cfg.get('authorized_chat_ids', [])
            if chat_id in authorized:
                authorized.remove(chat_id)
                tg_cfg['authorized_chat_ids'] = authorized
                self._set_telegram_config(tg_cfg)
                self._auth_sessions.pop(chat_id, None)
                print(f"🔓 [Telegram Auth] Chat {chat_id} removed from whitelist")
                return True
            return False

    def is_chat_authorized(self, chat_id: int) -> bool:
        """Check if a chat_id is in the whitelist AND has a valid session."""
        tg_cfg = self._get_telegram_config()
        authorized = tg_cfg.get('authorized_chat_ids', [])
        if chat_id not in authorized:
            return False

        # Check if session is still valid (within reauth window)
        last_auth = self._auth_sessions.get(chat_id)
        if last_auth is None:
            # First request after server restart — require re-auth
            return False
        if (time.time() - last_auth) > REAUTH_WINDOW_SECONDS:
            return False

        return True

    def get_authorized_chat_ids(self) -> List[int]:
        """Return the list of authorized chat IDs from config."""
        tg_cfg = self._get_telegram_config()
        return list(tg_cfg.get('authorized_chat_ids', []))

    def restore_sessions(self) -> None:
        """
        On server restart, pre-populate auth sessions for all authorized chat IDs
        so they don't need to immediately re-authenticate.
        Sets their last auth time to now.
        """
        with self._lock:
            authorized = self.get_authorized_chat_ids()
            now = time.time()
            for cid in authorized:
                if cid not in self._auth_sessions:
                    self._auth_sessions[cid] = now
            if authorized:
                print(f"🔐 [Telegram Auth] Restored sessions for {len(authorized)} authorized chat(s)")

    # ════════════════════════════════════════════════════════════════
    # Rate Limiting
    # ════════════════════════════════════════════════════════════════

    def _check_rate_limit(self, chat_id: int) -> None:
        """Check if chat_id is currently locked out. Must hold self._lock."""
        entry = self._rate_limits.get(chat_id)
        if not entry:
            return

        locked_until = entry.get('locked_until', 0)
        if time.time() < locked_until:
            remaining = int(locked_until - time.time())
            raise TelegramAuthError(
                f"Too many failed attempts. Locked out for {remaining}s."
            )

        # Prune old attempts outside the window
        cutoff = time.time() - TOTP_LOCKOUT_WINDOW
        entry['attempts'] = [t for t in entry.get('attempts', []) if t > cutoff]

    def _record_failed_attempt(self, chat_id: int) -> None:
        """Record a failed TOTP attempt. Must hold self._lock."""
        now = time.time()
        if chat_id not in self._rate_limits:
            self._rate_limits[chat_id] = {'attempts': [], 'locked_until': 0}

        entry = self._rate_limits[chat_id]
        entry['attempts'].append(now)

        # Prune old attempts
        cutoff = now - TOTP_LOCKOUT_WINDOW
        entry['attempts'] = [t for t in entry['attempts'] if t > cutoff]

        if len(entry['attempts']) >= MAX_TOTP_ATTEMPTS:
            entry['locked_until'] = now + TOTP_LOCKOUT_DURATION
            print(f"🔒 [Telegram Auth] Chat {chat_id} locked out for {TOTP_LOCKOUT_DURATION}s "
                  f"after {MAX_TOTP_ATTEMPTS} failed TOTP attempts")

    # ════════════════════════════════════════════════════════════════
    # Utility
    # ════════════════════════════════════════════════════════════════

    def is_totp_configured(self) -> bool:
        """Return True if a TOTP secret has been generated."""
        return bool(self.get_totp_secret())

    def is_enabled(self) -> bool:
        """Return True if Telegram bridge is enabled in config."""
        tg_cfg = self._get_telegram_config()
        return bool(tg_cfg.get('enabled', False))

    def get_bot_token(self) -> Optional[str]:
        """Return the bot token from config, or None."""
        tg_cfg = self._get_telegram_config()
        token = tg_cfg.get('bot_token', '')
        return token if token else None
