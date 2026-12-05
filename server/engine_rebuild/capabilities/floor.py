"""L4 -- conservative floor. May only deny or supply safe minimums; NEVER offers
an authoritative axis (spec Sec 6: 'floor can never offer')."""
from __future__ import annotations

from typing import Any


def floor_layer() -> dict[str, Any]:
    """Generic partial profile for a model nothing else knows about."""
    return {
        "context_window": 128_000,
        "max_output_tokens": 4_096,
        "thinking_supported": False,
        "effort_supported": False,
        "vision": False,
        "pdf_input": False,
        "tool_calling": False,
        "structured_outputs": False,
        "temperature_supported": True,
        "temperature_max": 2.0,
        # The CONSERVATIVE cache floor. 1024 is the highest documented
        # per-model minimum across the roster (audit 2026-07-25 SecA-3), so an
        # unknown model withholds a breakpoint it might have been allowed
        # rather than emitting one that is silently ignored. Over-stating the
        # floor forfeits caching; under-stating it burns a slot with no error.
        # Only the manifest may lower this, per model, from documented values.
        #
        # Read precisely (C1-R, 2026-07-27): 1024 is the highest among the
        # CURRENT ROSTER's documented floors. It is NOT a universal ceiling --
        # models above it (e.g. a Haiku-class 4096) exist and are absent from
        # the roster by preference, not by guarantee. Such a model is covered
        # by the runtime self-check, not by this constant: C2's floor
        # self-check observes that markers were emitted while the provider
        # reported neither a cache write nor a cache read, and flags the model.
        # Raising this number to cover an unmeasured model would be a guess
        # (CLAUDE.md Sec 25); observing the real behaviour is not.
        "cache_min_tokens": 1_024,
        # geminicache: no growth rule unless the provider documents one, so an
        # unknown model's zero reads are judged as strictly as before.
        "cache_prefix_growth_min_tokens": 0,
        # vertexpriority: no Priority lane and no region but the row's own
        # until a model's own row cites Google's page for them.
        "vertex_priority": False,
        "vertex_regions": (),
        "thinking_progress_updates": False,
        "thinking_block_binding": False,
        "native_search": False,
        "search_via_responses_api": False,
        "search_max_uses_supported": False,
    }
