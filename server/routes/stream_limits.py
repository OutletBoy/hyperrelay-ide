"""The Rebuild stream's tool-call ceiling, read from relay/config.json.

Moved out of ``server/routes/engine_rebuild_stream.py`` (``run_sse_loop``)
unchanged, so that file does not grow (phonesend-3 review, 2026-09-24).
"""
from __future__ import annotations

import json
import os

DEFAULT_TOOL_CEILING = 25
UNLIMITED_TOOL_CEILING = 9999


def read_tool_ceiling(relay_dir) -> int:
    """``feature_flags.agentic_max_ticks`` when ``agentic_max_ticks_enabled``
    is true; a very high ceiling (unlimited) when it is false; 25 when the
    config is missing or cannot be read."""
    ceiling = DEFAULT_TOOL_CEILING
    try:
        cfg_path = os.path.join(relay_dir, 'config.json')
        if os.path.isfile(cfg_path):
            with open(cfg_path, 'r', encoding='utf-8') as handle:
                flags = json.load(handle).get('feature_flags', {})
                if flags.get('agentic_max_ticks_enabled', False):
                    ceiling = int(flags.get('agentic_max_ticks', DEFAULT_TOOL_CEILING))
                else:
                    ceiling = UNLIMITED_TOOL_CEILING
    except Exception:
        pass
    return ceiling
