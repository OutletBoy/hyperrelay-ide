"""
Telegram File Security — Content Redaction & Access Control
=============================================================
Universal, future-proof security layer for the Telegram file browser.
Prevents leaking of credentials, API keys, personal information,
and gitignored files through the Telegram interface.

Architecture (Defense-in-Depth):
    Layer 1: Path Blocklist      — Files that are NEVER listed or viewable
    Layer 2: Gitignore Filtering — Respects .gitignore rules
    Layer 3: Content Redaction   — Scans viewed content and redacts secrets
    Layer 4: Binary Guard        — Prevents raw binary data from leaking

Each layer is independently testable and extensible.

Author: HyperRelay Architect
Phase: Telegram Bridge Security
"""

import os
import re
import logging
from pathlib import Path, PurePosixPath
from typing import List, Optional, Set, Tuple

logger = logging.getLogger("telegram_security")


# ════════════════════════════════════════════════════════════════════
# Layer 1: Sensitive Path Blocklist
# ════════════════════════════════════════════════════════════════════

# Files/directories that must NEVER be listed or served via Telegram.
# Case-insensitive matching on the filename or directory name.

BLOCKED_FILENAMES: Set[str] = {
    # Environment / dotenv files
    ".env", ".env.local", ".env.development", ".env.production",
    ".env.staging", ".env.test", ".env.example",
    # SSH keys
    "id_rsa", "id_rsa.pub", "id_ed25519", "id_ed25519.pub",
    "id_ecdsa", "id_ecdsa.pub", "id_dsa", "id_dsa.pub",
    "authorized_keys", "known_hosts",
    # Certificates and private keys
    "server.key", "server.pem", "private.key", "private.pem",
    "ca.pem", "ca.key", "client.key", "client.pem",
    # Docker / K8s secrets
    "docker-compose.override.yml", ".dockerenv",
    # Credential stores
    ".netrc", ".npmrc", ".pypirc", ".pgpass",
    # Git credentials
    ".git-credentials", ".gitcredentials",
    # Password databases
    "passwords.txt", "credentials.txt", "secrets.txt",
    # macOS
    ".DS_Store",
}

# File extensions that are ALWAYS blocked (case-insensitive)
BLOCKED_EXTENSIONS: Set[str] = {
    # Private keys & certificates
    ".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".truststore",
    ".cer", ".crt", ".der", ".p7b", ".p7c",
    # Credential databases
    ".kdbx", ".kdb",  # KeePass
    # Compiled / binary (prevent accidental raw data leak)
    ".exe", ".dll", ".so", ".dylib", ".bin",
    ".pyc", ".pyo", ".class",
    # Archives (may contain sensitive data, no preview value)
    ".zip", ".tar", ".gz", ".bz2", ".7z", ".rar", ".xz",
}

# Directory names that are ALWAYS blocked entirely
BLOCKED_DIRECTORIES: Set[str] = {
    ".git", "__pycache__", "node_modules", ".venv", "venv",
    ".env", ".ssh", ".gnupg", ".aws", ".azure",
    ".config", ".docker", ".kube",
    ".terraform", ".vault",
}

# Filename patterns (regex) — matched against the filename only (not full path)
BLOCKED_FILENAME_PATTERNS: List[re.Pattern] = [
    re.compile(r"^\.env(\..+)?$", re.IGNORECASE),          # .env, .env.anything
    re.compile(r".*secret.*", re.IGNORECASE),               # any-secret-file
    re.compile(r".*credential.*", re.IGNORECASE),           # any-credential-file
    re.compile(r".*password.*", re.IGNORECASE),             # any-password-file
    re.compile(r".*_token.*", re.IGNORECASE),               # any_token_file
    re.compile(r".*\.secret$", re.IGNORECASE),              # file.secret
    re.compile(r"^\.htpasswd$", re.IGNORECASE),             # Apache htpasswd
    re.compile(r"^\.htaccess$", re.IGNORECASE),             # Apache htaccess
    re.compile(r"^wp-config\.php$", re.IGNORECASE),         # WordPress config
    re.compile(r"^config\.php$", re.IGNORECASE),            # Generic PHP config
    re.compile(r"^secrets\.ya?ml$", re.IGNORECASE),         # Kubernetes secrets
]

# Full relative-path patterns — matched against the full relative path
BLOCKED_PATH_PATTERNS: List[re.Pattern] = [
    re.compile(r"relay/config\.json$", re.IGNORECASE),      # HyperRelay config (has API keys)
    re.compile(r"\.pinpals/", re.IGNORECASE),               # Internal state directory
]


def is_path_blocked(relative_path: str) -> bool:
    """
    Check if a file path should be blocked from Telegram listing/viewing.

    Args:
        relative_path: Path relative to project root (forward slashes)

    Returns:
        True if the file should be blocked
    """
    parts = PurePosixPath(relative_path).parts
    filename = parts[-1] if parts else ""
    filename_lower = filename.lower()

    # Check blocked directories — any directory component in the path
    for part in parts[:-1]:  # All directory parts (excluding filename)
        if part.lower() in {d.lower() for d in BLOCKED_DIRECTORIES}:
            return True

    # Check blocked filenames (exact match, case-insensitive)
    if filename_lower in {f.lower() for f in BLOCKED_FILENAMES}:
        return True

    # Check blocked extensions
    ext = ""
    if "." in filename:
        ext = "." + filename.rsplit(".", 1)[-1].lower()
    if ext in BLOCKED_EXTENSIONS:
        return True

    # Check filename patterns
    for pattern in BLOCKED_FILENAME_PATTERNS:
        if pattern.match(filename):
            return True

    # Check full path patterns
    normalized = relative_path.replace("\\", "/")
    for pattern in BLOCKED_PATH_PATTERNS:
        if pattern.search(normalized):
            return True

    return False


# ════════════════════════════════════════════════════════════════════
# Layer 2: Gitignore Filtering
# ════════════════════════════════════════════════════════════════════

class GitignoreFilter:
    """
    Parses .gitignore files and checks if paths are ignored.
    Implements the core subset of gitignore pattern matching:
    - Comment lines (starting with #)
    - Negation patterns (starting with !)
    - Directory patterns (ending with /)
    - Wildcard patterns (*, ?)
    - Double-star patterns (**)
    """

    def __init__(self, project_root: str):
        self._project_root = project_root
        self._patterns: List[Tuple[re.Pattern, bool]] = []  # (compiled_regex, is_negation)
        self._load_gitignore()

    def _load_gitignore(self) -> None:
        """Load and parse .gitignore from project root."""
        gitignore_path = os.path.join(self._project_root, ".gitignore")
        if not os.path.isfile(gitignore_path):
            return

        try:
            with open(gitignore_path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.rstrip("\n\r")
                    # Skip empty lines and comments
                    if not line.strip() or line.strip().startswith("#"):
                        continue

                    is_negation = line.startswith("!")
                    if is_negation:
                        line = line[1:]

                    pattern = self._gitignore_to_regex(line.strip())
                    if pattern:
                        self._patterns.append((pattern, is_negation))
        except Exception as e:
            logger.warning(f"[Security] Failed to load .gitignore: {e}")

    @staticmethod
    def _gitignore_to_regex(pattern: str) -> Optional[re.Pattern]:
        """Convert a gitignore pattern to a compiled regex."""
        if not pattern:
            return None

        # Remove trailing slashes (directory marker — we match both)
        original = pattern
        if pattern.endswith("/"):
            pattern = pattern[:-1]

        # Escape special regex chars (except * and ?)
        regex = ""
        i = 0
        while i < len(pattern):
            c = pattern[i]
            if c == "*":
                if i + 1 < len(pattern) and pattern[i + 1] == "*":
                    # ** — match everything including /
                    if i + 2 < len(pattern) and pattern[i + 2] == "/":
                        regex += "(?:.*/)?"; i += 3; continue
                    else:
                        regex += ".*"; i += 2; continue
                else:
                    regex += "[^/]*"
            elif c == "?":
                regex += "[^/]"
            elif c in ".+^${}()|[]":
                regex += "\\" + c
            else:
                regex += c
            i += 1

        # If pattern doesn't contain /, match against filename only
        if "/" not in original.rstrip("/"):
            # Match anywhere in the path (filename or directory component)
            compiled = f"(?:^|/){regex}(?:/|$)"
        else:
            # Match against full path from root
            compiled = f"^{regex}(?:/.*)?$"

        try:
            return re.compile(compiled, re.IGNORECASE)
        except re.error:
            return None

    def is_ignored(self, relative_path: str) -> bool:
        """
        Check if a file path is gitignored.

        Args:
            relative_path: Path relative to project root (forward slashes)

        Returns:
            True if the file is gitignored
        """
        if not self._patterns:
            return False

        normalized = relative_path.replace("\\", "/")
        is_ignored = False

        for pattern, is_negation in self._patterns:
            if pattern.search(normalized):
                is_ignored = not is_negation

        return is_ignored


# ════════════════════════════════════════════════════════════════════
# Layer 3: Content Redaction Engine
# ════════════════════════════════════════════════════════════════════

# The redaction placeholder
REDACTED = "██ REDACTED ██"

# Named pattern groups for credential detection
# Each tuple: (pattern_name, compiled_regex, group_to_redact_or_None)
# If group_to_redact is None, the entire match is redacted.
# If it's an int, only that capture group is replaced with REDACTED.

SECRET_PATTERNS: List[Tuple[str, re.Pattern, Optional[int]]] = [
    # ── API Keys (prefix-based) ──
    ("OpenAI API Key",
     re.compile(r"sk-[A-Za-z0-9_-]{20,}"), None),
    ("Anthropic API Key",
     re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"), None),
    ("xAI/Grok API Key",
     re.compile(r"xai-[A-Za-z0-9_-]{20,}"), None),
    ("Google AI API Key",
     re.compile(r"AIza[A-Za-z0-9_-]{30,}"), None),
    ("AWS Access Key",
     re.compile(r"AKIA[A-Z0-9]{16}"), None),
    ("AWS Secret Key",
     re.compile(r"(?i)(?:aws_secret_access_key|secret_key)\s*[=:]\s*['\"]?([A-Za-z0-9/+=]{30,})['\"]?"), 1),
    ("Stripe API Key",
     re.compile(r"(?:sk|pk)_(?:live|test)_[A-Za-z0-9]{20,}"), None),
    ("GitHub Token",
     re.compile(r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{36,}"), None),
    ("Slack Token",
     re.compile(r"xox[bporas]-[A-Za-z0-9-]{10,}"), None),
    ("Discord Token",
     re.compile(r"[MN][A-Za-z\d]{23,}\.[A-Za-z\d_-]{6}\.[A-Za-z\d_-]{27,}"), None),
    ("Telegram Bot Token",
     re.compile(r"\d{8,10}:[A-Za-z0-9_-]{35}"), None),
    ("Hugging Face Token",
     re.compile(r"hf_[A-Za-z0-9]{30,}"), None),
    ("Replicate API Token",
     re.compile(r"r8_[A-Za-z0-9]{30,}"), None),

    # ── JWT Tokens ──
    ("JWT Token",
     re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"), None),

    # ── Bearer Tokens ──
    ("Bearer Token",
     re.compile(r"(?i)Bearer\s+([A-Za-z0-9_.\-/+=]{20,})"), 1),

    # ── Generic Key/Value Assignments ──
    # Matches: api_key = "value", SECRET: value, password: 'value', pw = 123, etc.
    # Minimum value length is 1 — keyword context provides sufficient signal.
    # Allows up to 20 intervening word/space chars (e.g., "PW 2 = 12345").
    ("Config Secret Value",
     re.compile(
         r"(?i)"
         r"(?:api[_-]?key|api[_-]?secret|secret[_-]?key|access[_-]?key"
         r"|auth[_-]?token|access[_-]?token|refresh[_-]?token"
         r"|private[_-]?key|encryption[_-]?key|signing[_-]?key"
         r"|client[_-]?secret|app[_-]?secret"
         r"|password|passwd|pwd|pw"
         r"|db[_-]?password|database[_-]?password"
         r"|smtp[_-]?password|mail[_-]?password"
         r"|connection[_-]?string"
         r"|bot[_-]?token"
         r"|secret|token|credential"
         r"|email|api|key)"
         r"[\w\s._-]{0,20}\s*[=:\-\u2013\u2014]\s*['\"]?([^\s'\"#,;}{]+)['\"]?"
     ), 1),

    # ── Database Connection Strings ──
    ("Database URL",
     re.compile(
         r"(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp|mssql)"
         r"://[^\s'\"]{10,}"
     ), None),

    # ── Private Key Blocks ──
    ("Private Key Block",
     re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----"), None),

    # ── High-Entropy Base64 Strings (likely keys) — only in assignment context ──
    ("Base64 Key Assignment",
     re.compile(
         r"(?i)(?:key|secret|token|credential)\s*[=:]\s*['\"]?"
         r"([A-Za-z0-9+/=]{40,})"
         r"['\"]?"
     ), 1),
]

# ── PII Patterns (separate category) ──
PII_PATTERNS: List[Tuple[str, re.Pattern, Optional[int]]] = [
    # Email addresses
    ("Email Address",
     re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"), None),

    # Phone numbers (US/international formats)
    ("Phone Number",
     re.compile(r"(?:\+\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}"), None),

    # SSN (US Social Security Numbers)
    ("SSN",
     re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), None),

    # Credit card numbers (common formats)
    ("Credit Card",
     re.compile(r"\b(?:\d{4}[-\s]?){3}\d{4}\b"), None),
]

# Lines that are inherently sensitive (matched against individual lines)
SENSITIVE_LINE_PATTERNS: List[re.Pattern] = [
    re.compile(r"^\s*//\s*TODO.*(?:password|secret|key|token)", re.IGNORECASE),
    re.compile(r"^\s*#\s*TODO.*(?:password|secret|key|token)", re.IGNORECASE),
]


def redact_content(text: str, redact_pii: bool = True) -> Tuple[str, int]:
    """
    Scan text content and redact any detected secrets and credentials.

    Args:
        text: The raw file content to scan
        redact_pii: Whether to also redact PII (emails, phones, SSN, CC)

    Returns:
        Tuple of (redacted_text, redaction_count)
    """
    redaction_count = 0

    # Apply secret patterns
    for name, pattern, group_idx in SECRET_PATTERNS:
        if group_idx is not None:
            # Redact only the capture group
            def _group_replacer(m, _name=name, _gidx=group_idx):
                nonlocal redaction_count
                redaction_count += 1
                parts = list(m.groups())
                full = m.group(0)
                target = m.group(_gidx)
                return full.replace(target, REDACTED)
            text = pattern.sub(_group_replacer, text)
        else:
            # Redact entire match
            def _full_replacer(m, _name=name):
                nonlocal redaction_count
                redaction_count += 1
                return REDACTED
            text = pattern.sub(_full_replacer, text)

    # Apply PII patterns
    if redact_pii:
        for name, pattern, group_idx in PII_PATTERNS:
            if group_idx is not None:
                def _pii_group_replacer(m, _name=name, _gidx=group_idx):
                    nonlocal redaction_count
                    redaction_count += 1
                    full = m.group(0)
                    target = m.group(_gidx)
                    return full.replace(target, REDACTED)
                text = pattern.sub(_pii_group_replacer, text)
            else:
                def _pii_full_replacer(m, _name=name):
                    nonlocal redaction_count
                    redaction_count += 1
                    return REDACTED
                text = pattern.sub(_pii_full_replacer, text)

    # Line-level redaction
    lines = text.split("\n")
    for i, line in enumerate(lines):
        for lp in SENSITIVE_LINE_PATTERNS:
            if lp.search(line):
                lines[i] = REDACTED
                redaction_count += 1
                break
    text = "\n".join(lines)

    return text, redaction_count


# ════════════════════════════════════════════════════════════════════
# Layer 4: Binary Guard
# ════════════════════════════════════════════════════════════════════

BINARY_EXTENSIONS: Set[str] = {
    ".exe", ".dll", ".so", ".dylib", ".bin", ".o", ".obj",
    ".pyc", ".pyo", ".class", ".jar",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".ico", ".svg",
    ".tiff", ".tif", ".heic", ".heif",
    ".mp3", ".mp4", ".avi", ".mov", ".mkv", ".wav", ".flac", ".ogg",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".zip", ".tar", ".gz", ".bz2", ".7z", ".rar", ".xz",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".sqlite", ".db",
}


def is_binary_file(filename: str) -> bool:
    """Check if a file is binary based on extension."""
    ext = ""
    if "." in filename:
        ext = "." + filename.rsplit(".", 1)[-1].lower()
    return ext in BINARY_EXTENSIONS


# ════════════════════════════════════════════════════════════════════
# Unified Security Gate
# ════════════════════════════════════════════════════════════════════

class TelegramFileSecurity:
    """
    Unified security gate for the Telegram file browser.
    Combines all 4 security layers into a single, easy-to-use interface.

    Usage:
        security = TelegramFileSecurity(project_root)
        filtered_files = security.filter_file_list(all_files)
        safe_content, count = security.get_safe_content(filepath, raw_content)
    """

    def __init__(self, project_root: str):
        self._project_root = project_root
        self._gitignore = GitignoreFilter(project_root)

    def is_file_allowed(self, relative_path: str) -> bool:
        """
        Check if a file is safe to list/view in Telegram.
        Combines path blocklist + gitignore filtering.

        Args:
            relative_path: Path relative to project root (forward slashes)

        Returns:
            True if the file is safe to list/view
        """
        # Layer 1: Path blocklist
        if is_path_blocked(relative_path):
            return False

        # Layer 2: Gitignore
        if self._gitignore.is_ignored(relative_path):
            return False

        return True

    def filter_file_list(self, file_paths: List[str]) -> List[str]:
        """
        Filter a list of file paths, removing all blocked/ignored files.

        Args:
            file_paths: List of relative file paths

        Returns:
            Filtered list with only safe-to-view files
        """
        return [fp for fp in file_paths if self.is_file_allowed(fp)]

    def can_view_content(self, relative_path: str) -> Tuple[bool, str]:
        """
        Check if a file's content can be viewed.

        Returns:
            (can_view, reason) — if can_view is False, reason explains why
        """
        if is_path_blocked(relative_path):
            return False, "🔒 This file is blocked for security reasons."

        if self._gitignore.is_ignored(relative_path):
            return False, "🔒 This file is excluded by .gitignore."

        filename = relative_path.rsplit("/", 1)[-1] if "/" in relative_path else relative_path
        if is_binary_file(filename):
            return False, "📦 Binary file — cannot preview in Telegram."

        return True, ""

    def get_safe_content(self, relative_path: str, raw_content: str) -> Tuple[str, int]:
        """
        Get redacted content safe for Telegram viewing.

        Args:
            relative_path: File path (for context-aware redaction)
            raw_content: The raw file content

        Returns:
            (safe_content, redaction_count)
        """
        return redact_content(raw_content, redact_pii=True)

    def get_security_summary(self, file_paths: List[str]) -> dict:
        """
        Get a summary of how many files were filtered and why.
        Useful for the dashboard and debugging.
        """
        total = len(file_paths)
        blocked_path = 0
        blocked_gitignore = 0
        allowed = 0

        for fp in file_paths:
            if is_path_blocked(fp):
                blocked_path += 1
            elif self._gitignore.is_ignored(fp):
                blocked_gitignore += 1
            else:
                allowed += 1

        return {
            "total_scanned": total,
            "allowed": allowed,
            "blocked_by_policy": blocked_path,
            "blocked_by_gitignore": blocked_gitignore,
        }
