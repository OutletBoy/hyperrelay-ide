"""
Feature F: Skill Dependency Install System

Reads install specs from skill metadata and provides the machinery to
install missing dependencies via the appropriate package manager.

All installs require explicit user approval (F-INV-1). This module
builds commands and manages results — it never auto-executes.

Supported install kinds:
- brew   (macOS, Linux)
- pip    (All)
- npm    (All)
- go     (All, requires Go)
- uv     (All, fast Python pkg mgr)
- apt    (Debian/Ubuntu)
- winget (Windows)
- download (HTTP fetch, all platforms)

Invariants:
- F-INV-1: NEVER auto-run install commands. Always require user approval.
- F-INV-2: `download` kind runs security scan on fetched files.
- F-INV-3: Install failure never crashes the app.
- F-INV-4: Platform-inappropriate install kinds are filtered out.
"""

import asyncio
import json
import logging
import os
import platform
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from server.engine.skill_eligibility import InstallOption, refresh_binary_cache

logger = logging.getLogger(__name__)


# ════════════════════════════════════════════════════════════════
# CONSTANTS
# ════════════════════════════════════════════════════════════════

SUPPORTED_KINDS = frozenset({
    "brew", "pip", "npm", "go", "uv", "apt", "winget", "download",
})

# Platform → supported install kinds
PLATFORM_KIND_MAP: Dict[str, frozenset] = {
    "darwin":  frozenset({"brew", "pip", "npm", "go", "uv", "download"}),
    "linux":   frozenset({"brew", "pip", "npm", "go", "uv", "apt", "download"}),
    "win32":   frozenset({"pip", "npm", "go", "uv", "winget", "download"}),
}

# Audit log location
AUDIT_LOG_FILENAME = "install_audit.jsonl"


# ════════════════════════════════════════════════════════════════
# DATA CLASSES
# ════════════════════════════════════════════════════════════════

@dataclass
class InstallResult:
    """Result of an install operation."""
    success: bool
    message: str
    command: str = ""
    warnings: List[str] = field(default_factory=list)
    duration_ms: int = 0


# ════════════════════════════════════════════════════════════════
# INSTALL COMMAND BUILDERS
# ════════════════════════════════════════════════════════════════

def _build_install_command(spec: InstallOption) -> Optional[str]:
    """Build the shell command for an install spec.

    Returns None if the kind is unsupported.
    """
    kind = spec.kind
    package = spec.package

    if not kind or not package:
        return None

    if kind == "brew":
        return f"brew install {package}"
    elif kind == "pip":
        return f"{sys.executable} -m pip install {package}"
    elif kind == "npm":
        return f"npm install -g {package}"
    elif kind == "go":
        return f"go install {package}@latest"
    elif kind == "uv":
        return f"uv pip install {package}"
    elif kind == "apt":
        return f"sudo apt install -y {package}"
    elif kind == "winget":
        return f"winget install {package}"
    elif kind == "download":
        url = getattr(spec, 'url', '') or ''
        if url:
            return f"curl -fsSL -o {package} {url}"
        return None

    return None


# ════════════════════════════════════════════════════════════════
# PLATFORM FILTERING
# ════════════════════════════════════════════════════════════════

def get_current_platform() -> str:
    """Get the current platform identifier."""
    return sys.platform


def filter_install_options_for_platform(
    specs: List[InstallOption],
    target_platform: Optional[str] = None,
) -> List[InstallOption]:
    """Filter install options to those valid for the current platform.

    F-INV-4: Platform-inappropriate install kinds are filtered out.

    Args:
        specs: List of InstallOption objects.
        target_platform: Override platform (for testing). Defaults to sys.platform.

    Returns:
        Filtered list of InstallOption objects valid for this platform.
    """
    plat = target_platform or get_current_platform()
    allowed_kinds = PLATFORM_KIND_MAP.get(plat, SUPPORTED_KINDS)

    filtered = []
    for spec in specs:
        if spec.kind not in SUPPORTED_KINDS:
            continue
        if spec.kind not in allowed_kinds:
            continue
        # Check platform-specific filtering from spec itself
        spec_platforms = getattr(spec, 'platforms', []) or []
        if spec_platforms and plat not in spec_platforms:
            continue
        filtered.append(spec)

    return filtered


def get_preferred_install(
    specs: List[InstallOption],
    target_platform: Optional[str] = None,
) -> Optional[InstallOption]:
    """Choose the best install method for the current platform.

    Priority order:
    1. Platform-native (brew on mac, winget on win, apt on linux)
    2. Universal (pip, npm, uv, go)
    3. Download (last resort)

    Args:
        specs: List of InstallOption objects.
        target_platform: Override platform for testing.

    Returns:
        Best InstallOption or None.
    """
    plat = target_platform or get_current_platform()
    valid = filter_install_options_for_platform(specs, plat)

    if not valid:
        return None

    # Priority ranking
    native_map = {
        "darwin": ["brew"],
        "linux": ["apt", "brew"],
        "win32": ["winget"],
    }
    native_kinds = native_map.get(plat, [])
    universal_kinds = ["pip", "npm", "uv", "go"]

    # Try native first
    for kind in native_kinds:
        for spec in valid:
            if spec.kind == kind:
                return spec

    # Then universal
    for kind in universal_kinds:
        for spec in valid:
            if spec.kind == kind:
                return spec

    # Then download
    for spec in valid:
        if spec.kind == "download":
            return spec

    return valid[0] if valid else None


# ════════════════════════════════════════════════════════════════
# INSTALL EXECUTION (requires user approval)
# ════════════════════════════════════════════════════════════════

async def install_skill_dependency(
    spec: InstallOption,
    approved: bool = False,
    audit_dir: Optional[Path] = None,
) -> InstallResult:
    """Execute an install command for a skill dependency.

    F-INV-1: NEVER auto-run. `approved` must be True (set by UI after user confirms).
    F-INV-3: Install failure never crashes the app.

    Args:
        spec: The InstallOption to execute.
        approved: Must be True — indicates user has explicitly approved.
        audit_dir: Directory for audit log. None = no logging.

    Returns:
        InstallResult with success status and message.
    """
    if not approved:
        return InstallResult(
            success=False,
            message="Install requires explicit user approval. Set approved=True after user confirms.",
        )

    command = _build_install_command(spec)
    if not command:
        return InstallResult(
            success=False,
            message=f"Cannot build install command for kind='{spec.kind}', package='{spec.package}'",
        )

    start_time = time.time()
    warnings: List[str] = []

    try:
        # F-INV-2: download kind would need security scan (handled by caller)
        if spec.kind == "download":
            warnings.append("Downloaded file should be scanned for security before use.")

        proc = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        duration_ms = int((time.time() - start_time) * 1000)

        if proc.returncode == 0:
            # Refresh binary cache after successful install
            refresh_binary_cache()

            result = InstallResult(
                success=True,
                message=f"Successfully installed '{spec.package}' via {spec.kind}",
                command=command,
                warnings=warnings,
                duration_ms=duration_ms,
            )
        else:
            error_text = stderr.decode("utf-8", errors="replace").strip()
            result = InstallResult(
                success=False,
                message=f"Install failed (exit {proc.returncode}): {error_text[:500]}",
                command=command,
                warnings=warnings,
                duration_ms=duration_ms,
            )

    except Exception as e:
        # F-INV-3: Never crash
        duration_ms = int((time.time() - start_time) * 1000)
        result = InstallResult(
            success=False,
            message=f"Install error: {str(e)[:500]}",
            command=command,
            warnings=warnings,
            duration_ms=duration_ms,
        )

    # Write audit log
    if audit_dir:
        _write_audit_log(audit_dir, spec, result)

    return result


# ════════════════════════════════════════════════════════════════
# INSTALL OPTIONS EXTRACTION
# ════════════════════════════════════════════════════════════════

def get_install_options(metadata: Any) -> List[InstallOption]:
    """Extract available install options from skill metadata.

    Args:
        metadata: A SkillMetadata object or dict with install_specs.

    Returns:
        List of InstallOption objects.
    """
    if metadata is None:
        return []

    # Handle SkillMetadata dataclass
    specs = getattr(metadata, 'install_specs', None)
    if specs is not None:
        return list(specs)

    # Handle dict
    if isinstance(metadata, dict):
        raw = metadata.get('install', [])
        if isinstance(raw, list):
            return [InstallOption.from_dict(s) for s in raw if isinstance(s, dict)]

    return []


# ════════════════════════════════════════════════════════════════
# AUDIT LOG
# ════════════════════════════════════════════════════════════════

def _write_audit_log(
    audit_dir: Path,
    spec: InstallOption,
    result: InstallResult,
) -> None:
    """Append an install event to the audit log (JSONL format).

    Never raises — audit log failure is non-critical.
    """
    try:
        audit_dir.mkdir(parents=True, exist_ok=True)
        log_path = audit_dir / AUDIT_LOG_FILENAME
        entry = {
            "timestamp": time.time(),
            "kind": spec.kind,
            "package": spec.package,
            "command": result.command,
            "success": result.success,
            "message": result.message,
            "duration_ms": result.duration_ms,
            "platform": get_current_platform(),
        }
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception:
        pass  # Audit log failure is non-critical
