"""Rebuild Engine -- the anthropic-beta header step of an Anthropic request.

Extracted from ``anthropic_stream._build_request_params_counted`` (sec-9,
compaction slice C-10) when the C62 header latch was added, so the bridge file
does not grow past its size. The step builds the ``HeaderContext`` from the
finished params, assembles the registry's headers (``api_headers``), passes
them through the per-chat latch (``cache_header_latch``), and writes
``extra_headers`` only when at least one header is on.

Must run AFTER cache markers and the thinking object are placed:
``has_cache_breakpoints(params)`` reads the real request shape.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from server.engine_rebuild.api_headers import (
    HeaderContext,
    assemble_beta_headers,
    has_cache_breakpoints,
)
from server.engine_rebuild.cache_header_latch import latch_beta_headers

if TYPE_CHECKING:
    from server.engine_rebuild.turn_handler import TurnContext


def apply_beta_headers(
    params: dict[str, Any],
    context: TurnContext,
    *,
    provider: str,
    has_thinking: bool,
    progress_updates: bool,
    binds: bool,
) -> None:
    """Set ``params["extra_headers"]`` for the betas this request needs.

    An engine-added beta stays on for the chat until its next compaction
    (C62); the per-header policy is in ``cache_header_latch``.
    """
    header_ctx = HeaderContext(
        model=context.model_config.model_id,
        provider=provider,
        has_thinking=has_thinking,
        has_budget_control=context.model_config.supports_effort,
        is_fast_mode=context.is_fast_mode,
        cache_breakpoints_present=has_cache_breakpoints(params),
        thinking_display_updates=progress_updates,
        thinking_block_binding=binds,
        thinking_adaptive=context.model_config.thinking_adaptive,
    )
    beta_headers = latch_beta_headers(
        context.session_id, context.model_config.model_id,
        assemble_beta_headers(header_ctx),
    )
    if beta_headers:
        params["extra_headers"] = {
            "anthropic-beta": ", ".join(beta_headers),
        }
