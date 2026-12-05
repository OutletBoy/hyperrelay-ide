"""
ProviderCallContext — The contract between LLMBridge and provider adapters.
==========================================================================
Bundles everything a provider ``call_async()`` needs without requiring access
to the full ``LLMBridge`` instance.  Callbacks are bound methods from the
bridge (e.g. ``self._update_accumulator``).

**Do not mutate** — treat this as a read-only snapshot of bridge state.

T7.1 Phase 3 — created 2026-03-06
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass
class ProviderCallContext:
    """Everything a provider adapter needs from the LLMBridge.

    Constructed once per ``call_llm()`` invocation and passed to the
    provider's ``call_async(request, ctx)`` coroutine.

    **Convention**: Do not mutate fields after construction.  Callbacks
    carry implicit ``self`` from the bridge — they manage their own state.
    """

    # ── Agent identity ──────────────────────────────────────────────
    agent_name: str
    agent_id: str
    provider: str              # "google", "openai", "anthropic", "xai", "deepseek"
    model: str
    api_key: str
    parameters: Dict[str, Any] = field(default_factory=dict)

    # ── Runtime state ───────────────────────────────────────────────
    interaction_mode: str = "code"          # "strict_chat", "chat", "code", "semiauto", "auto"
    project_root: str = ""
    relay_dir: str = ""
    base_url: str = ""                      # Custom API endpoint (OpenAI-compatible providers)

    # ── Provider type (enum value) ──────────────────────────────────
    # Stored as the LLMProvider enum so providers can branch on it
    # (e.g. DeepSeek reuses the OpenAI adapter).
    provider_type: Any = None               # LLMProvider enum — typed as Any to avoid circular import

    # ── Callbacks (bound methods from LLMBridge) ────────────────────
    send_event: Callable = field(default=lambda event_type, data: None)
    dump_debug_payload: Callable = field(default=lambda payload, context="": None)
    update_accumulator: Callable = field(default=lambda content_parts, delta_type, delta_chunk: None)
    stamp_thought_duration: Callable = field(default=lambda content_parts, duration: None)
