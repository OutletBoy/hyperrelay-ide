"""
Feature Flags
=============
Feature flag management for gradual rollout.
Reads flags from relay/config.json with a 5-second TTL cache.

Extracted from server.engine.routes in Phase A2 Step 1.
routes.py imports FeatureFlags and get_feature_flags back with identical names.

Public API:
    FeatureFlags(relay_dir)     -- flag reader with caching
    get_feature_flags(relay_dir) -> FeatureFlags
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, Optional


class FeatureFlags:
    """
    Feature flag management for gradual rollout.

    Reads flags from relay/config.json.
    """

    # Engine dispatch: 'stable' targets /api/agent/v1/chat (current engine);
    # 'rebuild' targets /api/engine-rebuild/chat (clean-room build under
    # server/engine_rebuild/). Historical 'v1'/'v2' values are migrated to
    # 'stable' on first load — the old V1 legacy route is unwired from the UI.
    VALID_ENGINE_MODES = frozenset({"stable", "rebuild"})

    DEFAULT_FLAGS = {
        "engine_mode": "stable",  # Stable/Rebuild engine dispatch toggle (sole authority)
        "use_agentic_core": False,  # DEPRECATED — ignored, see engine_mode
        "agentic_auto_approve": False,  # Auto-approve low-risk tools
        "agentic_max_ticks": 50,  # Max ticks per request
        "agentic_debug": False,  # Enable debug logging
        # Phase 03.01 flags (all disabled by default)
        "p3_01_completion_accounting_v2": False,  # Artifact-aware completion accounting
        "p3_01_loop_watchdog": False,  # Repetitive pattern detection
        "p3_01_nudge_gating": False,  # Suppress nudge after completion-like events
        "p3_01_tool_event_validation": False,  # Validate tool_use/tool_result pairing
        # Phase 03.01.D flags (all disabled by default)
        "p3_01_tool_event_canonicalization": False,  # Prune orphan/duplicate tool_use before persistence
        "p3_01_ghost_hunter_no_revive_after_idle": False,  # Prevent IDLE revival for orphan tool events
        "p3_01_final_text_part_required": False,  # Guarantee 1-2 line confirmation text in finalization
    }

    def __init__(self, relay_dir: str):
        self.relay_dir = Path(relay_dir)
        self.config_path = self.relay_dir / "config.json"
        self._cache: Optional[Dict] = None
        self._cache_time: float = 0
        self._cache_ttl: float = 5.0  # Reload every 5 seconds

    def _load_config(self) -> Dict[str, Any]:
        """Load config from disk with caching."""
        now = time.time()

        if self._cache and (now - self._cache_time) < self._cache_ttl:
            return self._cache

        try:
            if self.config_path.exists():
                with open(self.config_path, 'r', encoding='utf-8') as f:
                    self._cache = json.load(f)
            else:
                self._cache = {}
        except Exception:
            self._cache = {}

        self._cache_time = now

        # Auto-migration: ensure engine_mode exists in config on first load,
        # and collapse any historical 'v1'/'v2' value onto the current
        # Stable/Rebuild vocabulary. The old V1 legacy path is no longer
        # reachable from the UI, so anything that is not explicitly
        # 'rebuild' becomes 'stable'.
        if "feature_flags" not in self._cache:
            self._cache["feature_flags"] = {}
        flags = self._cache["feature_flags"]
        current_mode = flags.get("engine_mode")
        if current_mode not in self.VALID_ENGINE_MODES:
            flags["engine_mode"] = "stable"
            try:
                with open(self.config_path, 'w', encoding='utf-8') as f:
                    json.dump(self._cache, f, indent=2)
            except Exception:
                pass  # Best-effort write

        # Deprecation warning for use_agentic_core
        if flags.get("use_agentic_core") is not None or self._cache.get("use_agentic_core") is not None:
            if not getattr(self, '_deprecation_warned', False):
                import logging
                logging.getLogger(__name__).warning(
                    "[DEPRECATED] 'use_agentic_core' flag detected in config — ignored. "
                    "Engine dispatch is now controlled exclusively by 'engine_mode'. "
                    "Remove 'use_agentic_core' from relay/config.json."
                )
                self._deprecation_warned = True

        return self._cache

    def get(self, flag_name: str, default: Any = None) -> Any:
        """Get a feature flag value."""
        config = self._load_config()

        # Check for flag in config root or under "feature_flags" key
        if flag_name in config:
            return config[flag_name]

        flags = config.get("feature_flags", {})
        if flag_name in flags:
            return flags[flag_name]

        # Return provided default or our defaults
        if default is not None:
            return default
        return self.DEFAULT_FLAGS.get(flag_name)

    def is_agentic_enabled(self) -> bool:
        """Check if new agentic core should be used."""
        return bool(self.get("use_agentic_core", False))

    def set(self, flag_name: str, value: Any) -> bool:
        """Set a feature flag value."""
        try:
            config = self._load_config()

            if "feature_flags" not in config:
                config["feature_flags"] = {}

            config["feature_flags"][flag_name] = value

            with open(self.config_path, 'w', encoding='utf-8') as f:
                json.dump(config, f, indent=2)

            self._cache = config
            self._cache_time = time.time()

            return True
        except Exception:
            return False


def get_feature_flags(relay_dir: str) -> FeatureFlags:
    """Get feature flags instance."""
    return FeatureFlags(relay_dir)
