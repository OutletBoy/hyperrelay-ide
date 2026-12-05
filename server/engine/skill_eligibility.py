"""
Feature D: Binary & Environment Detection

Provides skill eligibility checking based on:
- Required binary availability on PATH (with 60s TTL cache)
- Required environment variables
- OS compatibility (win32/darwin/linux)
- Config path truthiness (dotted paths into relay/config.json)
- Per-skill environment variable injection (primaryEnv pattern)
- Comprehensive skill status reporting API

All functions are pure — no class state, no singletons.
Cache is module-level with TTL-based invalidation.
"""

import os
import platform
import shutil
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple


# ════════════════════════════════════════════════════════════════
# CONSTANTS
# ════════════════════════════════════════════════════════════════

BINARY_CACHE_TTL_SECONDS = 60.0
SUPPORTED_OS_VALUES = frozenset({"win32", "darwin", "linux"})


# ════════════════════════════════════════════════════════════════
# BINARY DETECTION WITH CACHE
# ════════════════════════════════════════════════════════════════

# Module-level cache: maps binary_name -> (is_available: bool, checked_at: float)
_binary_cache: Dict[str, Tuple[bool, float]] = {}


def has_binary(name: str, ttl: float = BINARY_CACHE_TTL_SECONDS) -> bool:
    """Check if a binary/executable is available on PATH.

    Uses shutil.which() with a TTL cache to avoid repeated filesystem scans.
    Never raises — returns False on any error.

    Args:
        name: Binary name to check (e.g., "gh", "python", "docker").
        ttl: Cache TTL in seconds. Default 60s.

    Returns:
        True if the binary is found on PATH, False otherwise.
    """
    if not name or not isinstance(name, str):
        return False

    name = name.strip()
    if not name:
        return False

    now = time.monotonic()

    # Check cache
    cached = _binary_cache.get(name)
    if cached is not None:
        is_available, checked_at = cached
        if (now - checked_at) < ttl:
            return is_available

    # Cache miss or expired — perform actual check
    try:
        result = shutil.which(name) is not None
    except Exception:
        result = False

    _binary_cache[name] = (result, now)
    return result


def refresh_binary_cache(name: Optional[str] = None) -> None:
    """Force-refresh the binary cache for a specific binary or all binaries.

    Args:
        name: If provided, refresh only this binary. If None, clear entire cache.
    """
    global _binary_cache
    if name is None:
        _binary_cache = {}
    else:
        _binary_cache.pop(name, None)


# ════════════════════════════════════════════════════════════════
# DATA CLASSES
# ════════════════════════════════════════════════════════════════

@dataclass
class InstallOption:
    """A way to install a missing binary."""
    kind: str           # brew | pip | npm | apt | winget | go | uv | download
    package: str        # Package name or URL
    platforms: List[str] = field(default_factory=list)  # ["darwin", "linux", "win32"] or [] for all

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": self.kind, "package": self.package, "platforms": self.platforms}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "InstallOption":
        return cls(
            kind=str(d.get("kind", "")),
            # Feature Q: community format uses 'formula' instead of 'package'
            package=str(d.get("package", d.get("formula", ""))),
            platforms=d.get("platforms", []),
        )


@dataclass
class EligibilityRequirements:
    """What a skill needs to be eligible for activation.

    Parsed from skill metadata (SKILL.md frontmatter).
    """
    bins: List[str] = field(default_factory=list)         # ALL must be present
    any_bins: List[str] = field(default_factory=list)     # At least ONE must be present
    env: List[str] = field(default_factory=list)          # ALL env vars must be set
    os: List[str] = field(default_factory=list)           # Current OS must be in list (empty = any)
    config: List[str] = field(default_factory=list)       # Dotted config paths that must be truthy
    env_overrides: Dict[str, str] = field(default_factory=dict)  # env_var -> dotted.config.path
    primary_env: str = ""                                 # Primary env var name (e.g., "GITHUB_TOKEN")
    install_specs: List[InstallOption] = field(default_factory=list)

    @classmethod
    def from_metadata(cls, meta: Dict[str, Any]) -> "EligibilityRequirements":
        """Parse eligibility requirements from skill metadata dict.

        Handles flat, nested (metadata.pinpals.requires), and community
        (metadata.openclaw.requires) formats.
        """
        requires: Dict[str, Any] = {}
        install_raw: list = []
        oc_primary_env = ""

        # Check for nested format: metadata.pinpals.requires or community (metadata.openclaw.requires)
        if "metadata" in meta:
            metadata_block = meta.get("metadata") or {}
            if not isinstance(metadata_block, dict):
                metadata_block = {}

            pinpals = metadata_block.get("pinpals", {})
            openclaw = metadata_block.get("openclaw", {})

            if isinstance(pinpals, dict) and pinpals:
                requires = pinpals.get("requires", {}) if isinstance(pinpals, dict) else {}
                install_raw = pinpals.get("install", []) if isinstance(pinpals, dict) else []
            elif isinstance(openclaw, dict) and openclaw:
                # Feature Q: community skill format compatibility
                requires = openclaw.get("requires", {}) if isinstance(openclaw, dict) else {}
                install_raw = openclaw.get("install", []) if isinstance(openclaw, dict) else []
                # primaryEnv lives at the community format level, not inside requires
                oc_primary_env = str(openclaw.get("primaryEnv", "")) or ""
            else:
                requires = meta.get("requires", {}) if isinstance(meta, dict) else {}
                install_raw = meta.get("install", [])
        else:
            requires = meta.get("requires", {}) if isinstance(meta, dict) else {}
            install_raw = meta.get("install", [])

        if not isinstance(requires, dict):
            requires = {}
        if not isinstance(install_raw, list):
            install_raw = []

        bins = requires.get("bins", [])
        if not isinstance(bins, list):
            bins = [str(bins)] if bins else []

        any_bins = requires.get("anyBins", requires.get("any_bins", []))
        if not isinstance(any_bins, list):
            any_bins = [str(any_bins)] if any_bins else []

        env = requires.get("env", [])
        if not isinstance(env, list):
            env = [str(env)] if env else []

        os_req = requires.get("os", [])
        if not isinstance(os_req, list):
            os_req = [str(os_req)] if os_req else []

        config_paths = requires.get("config", [])
        if not isinstance(config_paths, list):
            config_paths = [str(config_paths)] if config_paths else []

        env_overrides = requires.get("env_overrides", {})
        if not isinstance(env_overrides, dict):
            env_overrides = {}

        primary_env = str(requires.get("primaryEnv", requires.get("primary_env", ""))) or ""
        # Feature Q: community format primaryEnv at top level takes precedence
        if not primary_env and oc_primary_env:
            primary_env = oc_primary_env

        install_specs = []
        for spec in install_raw:
            if isinstance(spec, dict):
                install_specs.append(InstallOption.from_dict(spec))

        return cls(
            bins=bins,
            any_bins=any_bins,
            env=env,
            os=os_req,
            config=config_paths,
            env_overrides=env_overrides,
            primary_env=primary_env,
            install_specs=install_specs,
        )


@dataclass
class EligibilityResult:
    """Result of an eligibility check for a skill.

    Comprehensive diagnostic: tells you exactly why a skill is or isn't eligible,
    and what can be done about it.
    """
    eligible: bool = True
    reason: str = ""
    missing_bins: List[str] = field(default_factory=list)
    missing_env: List[str] = field(default_factory=list)
    missing_config: List[str] = field(default_factory=list)
    os_mismatch: bool = False
    install_options: List[InstallOption] = field(default_factory=list)
    disabled_by_user: bool = False
    blocked_by_scan: bool = False
    scan_verdict: Optional[str] = None
    env_injected: List[str] = field(default_factory=list)
    diagnostic_summary: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "eligible": self.eligible,
            "reason": self.reason,
            "missing_bins": self.missing_bins,
            "missing_env": self.missing_env,
            "missing_config": self.missing_config,
            "os_mismatch": self.os_mismatch,
            "install_options": [o.to_dict() for o in self.install_options],
            "disabled_by_user": self.disabled_by_user,
            "blocked_by_scan": self.blocked_by_scan,
            "scan_verdict": self.scan_verdict,
            "env_injected": self.env_injected,
            "diagnostic_summary": self.diagnostic_summary,
        }


# ════════════════════════════════════════════════════════════════
# CONFIG PATH CHECKING
# ════════════════════════════════════════════════════════════════

def check_config_paths(
    paths: List[str],
    config: Dict[str, Any],
) -> Tuple[List[str], List[str]]:
    """Check dotted config paths for truthiness.

    Args:
        paths: List of dotted paths (e.g., ["providers.openai.api_key", "skills.enabled"]).
        config: The relay config dict (from relay/config.json).

    Returns:
        Tuple of (present_paths, missing_paths).
        A path is "present" if it resolves to a truthy value.
        Never raises — missing/invalid paths go to the missing list.
    """
    present: List[str] = []
    missing: List[str] = []

    for path in paths:
        if not path or not isinstance(path, str):
            missing.append(path or "")
            continue

        try:
            value = _resolve_dotted_path(config, path)
            if value:
                present.append(path)
            else:
                missing.append(path)
        except Exception:
            missing.append(path)

    return (present, missing)


def _resolve_dotted_path(obj: Any, path: str) -> Any:
    """Resolve a dotted path like 'providers.openai.api_key' into a nested dict.

    Returns None if any segment is missing.
    """
    parts = path.split(".")
    current = obj
    for part in parts:
        if isinstance(current, dict):
            current = current.get(part)
        else:
            return None
        if current is None:
            return None
    return current


# ════════════════════════════════════════════════════════════════
# ENVIRONMENT VARIABLE INJECTION
# ════════════════════════════════════════════════════════════════

@contextmanager
def inject_skill_env(
    env_overrides: Dict[str, str],
    config: Dict[str, Any],
    primary_env: str = "",
):
    """Context manager that injects skill-specific env vars from config.

    Temporarily sets environment variables by resolving dotted config paths
    to their values. Restores original env state on exit.

    Args:
        env_overrides: Map of ENV_VAR_NAME -> dotted.config.path.
        config: The relay config dict.
        primary_env: If set, also check this env var name for injection.

    Yields:
        List of env var names that were injected.

    Usage:
        with inject_skill_env({"GITHUB_TOKEN": "providers.github.token"}, config) as injected:
            # GITHUB_TOKEN is now set in os.environ
            run_skill()
        # Original env restored
    """
    originals: Dict[str, Optional[str]] = {}
    injected: List[str] = []

    try:
        for env_name, config_path in env_overrides.items():
            if not env_name or not config_path:
                continue

            value = _resolve_dotted_path(config, config_path)
            if value and isinstance(value, str):
                originals[env_name] = os.environ.get(env_name)
                os.environ[env_name] = value
                injected.append(env_name)

        # Handle primaryEnv: if the primary env var isn't already set,
        # try to resolve it from a conventional config path
        if primary_env and primary_env not in os.environ:
            # Convention: look under providers.<lowercase_name>.api_key
            # e.g., GITHUB_TOKEN -> providers.github.api_key
            conventional_key = primary_env.lower().replace("_token", "").replace("_api_key", "")
            conventional_path = f"providers.{conventional_key}.api_key"
            value = _resolve_dotted_path(config, conventional_path)
            if value and isinstance(value, str):
                originals[primary_env] = os.environ.get(primary_env)
                os.environ[primary_env] = value
                injected.append(primary_env)

        yield injected

    finally:
        # Restore original environment state exactly
        for env_name, original_value in originals.items():
            if original_value is None:
                os.environ.pop(env_name, None)
            else:
                os.environ[env_name] = original_value


# ════════════════════════════════════════════════════════════════
# MAIN ELIGIBILITY CHECK
# ════════════════════════════════════════════════════════════════

def _get_current_os() -> str:
    """Get the current OS identifier matching community skill convention.

    Returns one of: 'win32', 'darwin', 'linux'.
    """
    sys_platform = platform.system().lower()
    if sys_platform == "windows":
        return "win32"
    elif sys_platform == "darwin":
        return "darwin"
    else:
        return "linux"


def check_eligibility(
    requirements: EligibilityRequirements,
    config: Optional[Dict[str, Any]] = None,
    user_disabled: bool = False,
    scan_verdict: Optional[str] = None,
    always_active: bool = False,
) -> EligibilityResult:
    """Check if a skill meets all its eligibility requirements.

    Args:
        requirements: Parsed requirements from skill metadata.
        config: The relay config dict (for config path checks and env injection).
        user_disabled: True if the user explicitly disabled this skill.
        scan_verdict: Result of security scan ("clean", "warnings", "blocked", or None).
        always_active: If True, skill is eligible regardless of requirements
                       (but still respects user_disabled and scan_blocked).

    Returns:
        EligibilityResult with full diagnostics.

    Invariants:
        - Never raises. Returns ineligible result with reason on any error.
        - No requirements = always eligible.
        - always_active overrides bin/env/OS checks (but not user disable or scan block).
    """
    result = EligibilityResult()
    reasons: List[str] = []

    # User disable check (overrides everything)
    if user_disabled:
        result.eligible = False
        result.disabled_by_user = True
        result.reason = "Disabled by user"
        result.diagnostic_summary = "Skill disabled by user preference."
        return result

    # Scan block check
    if scan_verdict == "blocked":
        result.eligible = False
        result.blocked_by_scan = True
        result.scan_verdict = scan_verdict
        result.reason = "Blocked by security scan"
        result.diagnostic_summary = "Skill blocked by 3-stage security scanner."
        return result
    if scan_verdict:
        result.scan_verdict = scan_verdict

    # always_active skips bin/env/OS checks
    if always_active:
        result.eligible = True
        result.reason = "Always-active skill"
        result.diagnostic_summary = "Always-active: eligible regardless of requirements."
        return result

    # No requirements = always eligible
    if (not requirements.bins and not requirements.any_bins and
            not requirements.env and not requirements.os and
            not requirements.config):
        result.eligible = True
        result.reason = "No requirements"
        result.diagnostic_summary = "No requirements specified — always eligible."
        return result

    # Check required binaries (ALL must be present)
    if requirements.bins:
        for bin_name in requirements.bins:
            if not has_binary(bin_name):
                result.missing_bins.append(bin_name)

    # Check any_bins (at least ONE must be present)
    if requirements.any_bins:
        found_any = False
        for bin_name in requirements.any_bins:
            if has_binary(bin_name):
                found_any = True
                break
        if not found_any:
            result.missing_bins.extend(requirements.any_bins)

    if result.missing_bins:
        reasons.append(f"Missing binary: {', '.join(result.missing_bins)}")

    # Check required env vars
    if requirements.env:
        for env_name in requirements.env:
            if not os.environ.get(env_name):
                result.missing_env.append(env_name)
        if result.missing_env:
            reasons.append(f"Missing env: {', '.join(result.missing_env)}")

    # Check OS compatibility
    if requirements.os:
        current_os = _get_current_os()
        if current_os not in requirements.os:
            result.os_mismatch = True
            reasons.append(f"OS mismatch: current={current_os}, required={requirements.os}")

    # Check config paths
    if requirements.config and config:
        _, missing_config = check_config_paths(requirements.config, config)
        result.missing_config = missing_config
        if missing_config:
            reasons.append(f"Missing config: {', '.join(missing_config)}")

    # Filter install options by current platform
    if requirements.install_specs:
        current_os = _get_current_os()
        result.install_options = [
            spec for spec in requirements.install_specs
            if not spec.platforms or current_os in spec.platforms
        ]

    # Determine overall eligibility
    if reasons:
        result.eligible = False
        result.reason = "; ".join(reasons)
        result.diagnostic_summary = f"Ineligible: {result.reason}"
    else:
        result.eligible = True
        result.reason = "All requirements met"
        result.diagnostic_summary = "All requirements satisfied."

    return result


# ════════════════════════════════════════════════════════════════
# SKILL STATUS REPORT
# ════════════════════════════════════════════════════════════════

def build_skill_status(
    skill_id: str,
    skill_name: str,
    requirements: EligibilityRequirements,
    result: EligibilityResult,
) -> Dict[str, Any]:
    """Build a comprehensive status report for a single skill.

    This is what GET /api/skills/status returns per skill.
    """
    return {
        "skill_id": skill_id,
        "name": skill_name,
        "eligible": result.eligible,
        "reason": result.reason,
        "missing_bins": result.missing_bins,
        "missing_env": result.missing_env,
        "missing_config": result.missing_config,
        "os_mismatch": result.os_mismatch,
        "install_options": [o.to_dict() for o in result.install_options],
        "disabled_by_user": result.disabled_by_user,
        "blocked_by_scan": result.blocked_by_scan,
        "scan_verdict": result.scan_verdict,
        "env_injected": result.env_injected,
        "diagnostic_summary": result.diagnostic_summary,
    }


# ════════════════════════════════════════════════════════════════
# TEST UTILITIES (not for production use)
# ════════════════════════════════════════════════════════════════

def _reset_binary_cache():
    """Clear the binary cache. For testing only."""
    global _binary_cache
    _binary_cache = {}
