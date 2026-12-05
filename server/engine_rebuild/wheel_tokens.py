# Moved from server/engine/token_counter.py (engineimports part c, C1).
# Changes past the move: comments/docstrings normalized to ASCII and emoji
# string literals written as Python \u/\U escapes for pure-ASCII source
# with byte-identical runtime output (verified in tests/test_engineimports_c.py).
"""
Token Counter for HyperRelay Phase 9
====================================
Tracks context window usage and triggers summarization when approaching limits.

Phase: 9.2
Author: HyperRelay Architect

Features:
- Token estimation (~4 chars per token)
- Model-specific token limits
- Threshold detection (warning, summarize, critical)
- Context usage reporting
"""

import json as _json
from pathlib import Path as _Path
from typing import Any, Dict, Optional
import re


# Special characters that often tokenize as single tokens
SINGLE_TOKEN_CHARS = set(r"""{}[]()<>|\/:;"',=&!@#$%^*+-""")

# Safety buffer to avoid underestimation (10%)
SAFETY_BUFFER = 1.10


# ================================================================
# PHASE 1.1 (T1.5): EXACT-MATCH TOKENIZATION VIA TIKTOKEN
# ================================================================
#
# masterred4 part c (C2): encoding selection never matches model names.
# The capability profile is consulted first; when it names no tokenizer,
# one default encoding (cl100k_base, the old counter's default) serves every model (estimate only).
#
# Feature flag: "use_exact_tokenization" in relay/config.json (default: True)
# Rollback: set to false -> instant revert to heuristic math.
# ================================================================

_tiktoken_available: Optional[bool] = None
_encoding_cache: Dict[str, Any] = {}
_exact_mode: Optional[bool] = None  # None = not checked yet

_DEFAULT_ENCODING = "cl100k_base"
_ENCODINGS = (_DEFAULT_ENCODING,)


def _encoding_name_for(model: str = "") -> str:
    """Resolve tokenizer encoding name from capability profile, else default (C2)."""
    if model:
        try:
            from server.engine_rebuild.capabilities import resolver as resolverlib
            profile = resolverlib.resolve(model, {})
            tok = getattr(profile, "tokenizer", None)
            if isinstance(tok, str) and tok.strip():
                return tok.strip()
        except Exception:
            pass
    return _DEFAULT_ENCODING


def _get_tiktoken_encoding(model: str = ""):
    """
    Get the appropriate tiktoken encoding for a model.
    Returns the encoding object, or None if tiktoken is unavailable.
    Uses lazy loading and caching for performance.
    """
    global _tiktoken_available

    if _tiktoken_available is None:
        try:
            import tiktoken as _tk  # noqa: F401
            _tiktoken_available = True
        except ImportError:
            _tiktoken_available = False

    if not _tiktoken_available:
        return None

    import tiktoken

    encoding_name = _encoding_name_for(model)

    # Cache encoding objects (expensive to instantiate)
    if encoding_name not in _encoding_cache:
        try:
            _encoding_cache[encoding_name] = tiktoken.get_encoding(encoding_name)
        except Exception:
            return None

    return _encoding_cache[encoding_name]


def _is_exact_tokenization_enabled() -> bool:
    """
    Check the ``use_exact_tokenization`` feature flag in relay/config.json.
    Defaults to **True** -- tiktoken is strictly better than heuristic math.
    Set to ``false`` in config to instantly revert to heuristic.
    """
    global _exact_mode
    if _exact_mode is not None:
        return _exact_mode

    try:
        config_path = _Path(__file__).resolve().parent.parent.parent / "relay" / "config.json"
        if config_path.exists():
            with open(config_path, "r", encoding="utf-8") as f:
                config = _json.load(f)
            if "use_exact_tokenization" in config:
                _exact_mode = bool(config["use_exact_tokenization"])
                return _exact_mode
            flags = config.get("feature_flags", {})
            if "use_exact_tokenization" in flags:
                _exact_mode = bool(flags["use_exact_tokenization"])
                return _exact_mode
    except Exception:
        pass

    _exact_mode = True  # Default: enabled
    return _exact_mode


def reset_tokenization_cache() -> None:
    """Reset the cached feature-flag and encoding state.  Useful for tests."""
    global _exact_mode, _tiktoken_available, _encoding_cache
    _exact_mode = None
    _tiktoken_available = None
    _encoding_cache = {}


def _estimate_tokens_heuristic(text: str) -> int:
    """
    Legacy heuristic token estimator (~4 chars/token + special char counting).
    Kept as the fallback when tiktoken is unavailable or the feature flag is off.
    """
    if not text:
        return 0
    special_count = sum(1 for c in text if c in SINGLE_TOKEN_CHARS)
    alpha_count = len(text) - special_count
    alpha_tokens = alpha_count // 4
    base_estimate = special_count + alpha_tokens
    return int(base_estimate * SAFETY_BUFFER)


def estimate_tokens_exact(text: str, model: str = "") -> int:
    """
    Count tokens using tiktoken for exact (or near-exact) results.

    Strategy by provider:
        OpenAI    -> model's exact encoding (o200k_base / cl100k_base)
        Anthropic -> cl100k_base proxy (~5% accuracy vs actual usage)
        Gemini    -> cl100k_base proxy (avoids API round-trip)
        Grok      -> cl100k_base proxy
        DeepSeek  -> cl100k_base proxy

    Falls back to heuristic if tiktoken is unavailable.

    Args:
        text:  Input text to tokenize.
        model: Model name for encoding selection.  Empty -> cl100k_base.

    Returns:
        Token count.
    """
    if not text:
        return 0

    encoding = _get_tiktoken_encoding(model)
    if encoding is None:
        return _estimate_tokens_heuristic(text)

    try:
        return len(encoding.encode(text))
    except Exception:
        return _estimate_tokens_heuristic(text)


def estimate_tokens(text: str, model: str = "") -> int:
    """
    Estimate token count for text.

    When ``use_exact_tokenization`` is enabled (default) and tiktoken is
    installed, uses exact BPE tokenization.  Otherwise falls back to the
    legacy heuristic (~4 chars/token + special-char counting + 10% buffer).

    This function is the **single public entry point** used by all callers
    across HyperRelay (token_monitor, context_stats, output_budget, etc.).
    The optional ``model`` parameter is additive -- existing callers that
    omit it get cl100k_base counting, which is strictly more accurate
    than the old heuristic for every provider.

    Args:
        text:  Input text to estimate.
        model: Optional model name for encoding selection.

    Returns:
        Token count (exact or estimated).
    """
    if not text:
        return 0

    if _is_exact_tokenization_enabled():
        return estimate_tokens_exact(text, model)

    return _estimate_tokens_heuristic(text)


# ================================================================
# MODEL CONTEXT LIMITS (masterred4 part c, C1: capability profile)
# ================================================================

# Safe floor when model is empty, unknown, or profile cannot be read.
DEFAULT_TOKEN_LIMIT = 128000


# ================================================================
# ACTION THRESHOLDS
# ================================================================

WARNING_THRESHOLD = 0.75      # 75% - inject system warning
SUMMARIZE_THRESHOLD = 0.85    # 85% - trigger SRE Agent summarization
CRITICAL_THRESHOLD = 0.95     # 95% - force immediate truncation


def get_token_limit(model: str, relay_dir: Optional[str] = None) -> int:
    """
    Get context window token limit from the resolved capability profile (C1).
    Falls back to the safe floor (DEFAULT_TOKEN_LIMIT = 128000) when the model
    is empty/unknown or the capability profile cannot be read.
    """
    try:
        from server.engine_rebuild.capabilities import resolver as resolverlib
        profile = resolverlib.resolve(model or "", {}, relay_dir=relay_dir)
        limit = getattr(profile, "context_window", None)
        if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
            return limit
    except Exception:
        pass
    return DEFAULT_TOKEN_LIMIT


def get_token_stats(
    system_prompt: str = "",
    messages: list = None,
    tools: list = None,
    model: str = ""
) -> Dict:
    """
    Calculate comprehensive token statistics for an LLM payload.
    
    PHASE 9: API Full Message Visibility
    Returns per-component breakdown for debugging.
    
    Args:
        system_prompt: System prompt text
        messages: List of message dicts
        tools: List of tool definitions
        model: Model name for context limit lookup
        
    Returns:
        Dict with token counts per component, total, limit, usage %.
    """
    import json
    
    messages = messages or []
    tools = tools or []
    
    # Count system prompt
    system_tokens = estimate_tokens(system_prompt)
    
    # Count messages (serialize to JSON for accurate count)
    try:
        messages_text = json.dumps(messages, ensure_ascii=False)
    except (TypeError, ValueError):
        messages_text = str(messages)
    messages_tokens = estimate_tokens(messages_text)
    
    # Count tools (serialize to JSON)
    try:
        tools_text = json.dumps(tools, ensure_ascii=False)
    except (TypeError, ValueError):
        tools_text = str(tools)
    tools_tokens = estimate_tokens(tools_text)
    
    total = system_tokens + messages_tokens + tools_tokens
    limit = get_token_limit(model)
    usage_percent = round((total / limit) * 100, 2) if limit > 0 else 0
    
    return {
        "system_prompt_tokens": system_tokens,
        "messages_tokens": messages_tokens,
        "tools_tokens": tools_tokens,
        "total_input_tokens": total,
        "model_context_limit": limit,
        "usage_percent": usage_percent,
        "headroom_tokens": limit - total,
        "warning": usage_percent > 80,
        "danger": usage_percent > 95
    }


def format_token_summary(stats: Dict) -> str:
    """Format token stats as a human-readable summary line."""
    total = stats.get("total_input_tokens", 0)
    limit = stats.get("model_context_limit", 128000)
    percent = stats.get("usage_percent", 0)
    
    # Add warning indicators
    indicator = ""
    if stats.get("danger"):
        indicator = "\U0001f534 DANGER "
    elif stats.get("warning"):
        indicator = "\U0001f7e1 WARNING "
    
    return f"{indicator}{total:,} / {limit:,} tokens ({percent}%)"


def get_context_usage(text: str, model: str) -> Dict:
    """
    Calculate context window usage for a model.
    
    Args:
        text: Full context text to analyze
        model: Model identifier
        
    Returns:
        {
            "tokens": estimated token count,
            "limit": model's token limit,
            "percentage": usage as decimal (0.0-1.0),
            "remaining": tokens remaining before limit,
            "status": "ok" | "warning" | "summarize" | "critical"
        }
    """
    tokens = estimate_tokens(text)
    limit = get_token_limit(model)
    percentage = tokens / limit if limit > 0 else 1.0
    remaining = max(0, limit - tokens)
    
    if percentage >= CRITICAL_THRESHOLD:
        status = "critical"
    elif percentage >= SUMMARIZE_THRESHOLD:
        status = "summarize"
    elif percentage >= WARNING_THRESHOLD:
        status = "warning"
    else:
        status = "ok"
    
    return {
        "tokens": tokens,
        "limit": limit,
        "percentage": percentage,
        "remaining": remaining,
        "status": status
    }


def format_context_audit(usage: Dict) -> str:
    """
    Format context usage for terminal logging.
    
    Args:
        usage: Result from get_context_usage()
        
    Returns:
        Formatted string for terminal output
    """
    status_icons = {
        "ok": "\u2705",
        "warning": "\u26a0\ufe0f",
        "summarize": "\U0001f536",
        "critical": "\U0001f534"
    }
    
    icon = status_icons.get(usage["status"], "\U0001f4ca")
    percentage = usage["percentage"] * 100
    
    return (
        f"{icon} [Context Audit] "
        f"Total: {usage['tokens']:,} tokens "
        f"({percentage:.1f}% of {usage['limit']:,} limit) "
        f"[{usage['status'].upper()}]"
    )


def generate_context_warning(usage: Dict) -> str:
    """
    Generate an ephemeral warning message for context window pressure.
    
    Args:
        usage: Result from get_context_usage()
        
    Returns:
        Ephemeral message string to inject
    """
    percentage = usage["percentage"] * 100
    remaining = usage["remaining"]
    
    if usage["status"] == "critical":
        return f"""
<EPHEMERAL_MESSAGE>
[CRITICAL WARNING]: Context window at {percentage:.0f}%!
Immediate action required. Finalize current task or abort.
Remaining capacity: {remaining:,} tokens.
</EPHEMERAL_MESSAGE>
"""
    elif usage["status"] == "summarize":
        return f"""
<EPHEMERAL_MESSAGE>
[SYSTEM WARNING]: Context window at {percentage:.0f}%.
Triggering automatic summarization. Your next response should be concise.
Remaining capacity: {remaining:,} tokens.
</EPHEMERAL_MESSAGE>
"""
    elif usage["status"] == "warning":
        return f"""
<EPHEMERAL_MESSAGE>
[SYSTEM NOTICE]: Context window at {percentage:.0f}%.
Please finalize your current task or summarize progress soon.
Remaining capacity: {remaining:,} tokens.
</EPHEMERAL_MESSAGE>
"""
    return ""
