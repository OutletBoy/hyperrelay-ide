"""
Feature F: Skill Dependency Install System — Tests

Tests for:
- F-T01: get_install_options() extracts specs from metadata
- F-T02: get_preferred_install() picks brew on macOS
- F-T03: get_preferred_install() picks winget on Windows
- F-T04: Install spec with unknown kind → filtered out
- F-T05: Download kind triggers security scan warning
- F-T06: Install failure returns error result (no crash)
- F-T07: Skill with no install specs → empty list
- F-T08: Post-install binary detection refresh
- F-T09: Platform filtering (no apt on Windows)
- F-T10: Install audit log written
"""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

# Ensure project root is on sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from server.engine.skill_eligibility import InstallOption
from server.engine.skill_installer import (
    InstallResult,
    get_install_options,
    get_preferred_install,
    filter_install_options_for_platform,
    install_skill_dependency,
    _build_install_command,
    _write_audit_log,
    SUPPORTED_KINDS,
    AUDIT_LOG_FILENAME,
)


# ════════════════════════════════════════════════════════════════
# HELPERS
# ════════════════════════════════════════════════════════════════

def _make_spec(kind="brew", package="gh", platforms=None):
    return InstallOption(kind=kind, package=package, platforms=platforms or [])


def _run_async(coro):
    """Run an async coroutine in a new event loop."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ════════════════════════════════════════════════════════════════
# F-T01: get_install_options() EXTRACTS SPECS FROM METADATA
# ════════════════════════════════════════════════════════════════

class TestGetInstallOptions(unittest.TestCase):
    """F-T01: get_install_options() extracts specs from metadata."""

    def test_extract_from_object_with_install_specs(self):
        """Extract from object with install_specs attribute."""
        mock_meta = MagicMock()
        mock_meta.install_specs = [
            _make_spec("brew", "gh"),
            _make_spec("winget", "GitHub.cli"),
        ]
        result = get_install_options(mock_meta)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0].kind, "brew")
        self.assertEqual(result[1].kind, "winget")

    def test_extract_from_dict(self):
        """Extract from dict with install key."""
        meta = {
            "install": [
                {"kind": "pip", "package": "requests"},
                {"kind": "npm", "package": "typescript"},
            ]
        }
        result = get_install_options(meta)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0].kind, "pip")
        self.assertEqual(result[1].kind, "npm")


# ════════════════════════════════════════════════════════════════
# F-T02: get_preferred_install() PICKS BREW ON macOS
# ════════════════════════════════════════════════════════════════

class TestPreferredInstallMacOS(unittest.TestCase):
    """F-T02: get_preferred_install() picks brew on macOS."""

    def test_brew_preferred_on_darwin(self):
        specs = [
            _make_spec("pip", "gh-cli"),
            _make_spec("brew", "gh"),
            _make_spec("npm", "gh"),
        ]
        preferred = get_preferred_install(specs, target_platform="darwin")
        self.assertIsNotNone(preferred)
        self.assertEqual(preferred.kind, "brew")


# ════════════════════════════════════════════════════════════════
# F-T03: get_preferred_install() PICKS WINGET ON WINDOWS
# ════════════════════════════════════════════════════════════════

class TestPreferredInstallWindows(unittest.TestCase):
    """F-T03: get_preferred_install() picks winget on Windows."""

    def test_winget_preferred_on_win32(self):
        specs = [
            _make_spec("brew", "gh"),
            _make_spec("winget", "GitHub.cli"),
            _make_spec("pip", "gh-cli"),
        ]
        preferred = get_preferred_install(specs, target_platform="win32")
        self.assertIsNotNone(preferred)
        self.assertEqual(preferred.kind, "winget")


# ════════════════════════════════════════════════════════════════
# F-T04: UNKNOWN KIND → FILTERED OUT
# ════════════════════════════════════════════════════════════════

class TestUnknownKindFiltered(unittest.TestCase):
    """F-T04: Install spec with unknown kind → filtered out."""

    def test_unknown_kind_removed(self):
        specs = [
            _make_spec("brew", "gh"),
            InstallOption(kind="snap", package="gh", platforms=[]),  # Unknown
            _make_spec("pip", "requests"),
        ]
        filtered = filter_install_options_for_platform(specs, target_platform="darwin")
        kinds = [s.kind for s in filtered]
        self.assertNotIn("snap", kinds)
        self.assertIn("brew", kinds)
        self.assertIn("pip", kinds)

    def test_build_command_unknown_kind_returns_none(self):
        spec = InstallOption(kind="snap", package="gh", platforms=[])
        self.assertIsNone(_build_install_command(spec))


# ════════════════════════════════════════════════════════════════
# F-T05: DOWNLOAD KIND TRIGGERS SECURITY SCAN WARNING
# ════════════════════════════════════════════════════════════════

class TestDownloadSecurityScan(unittest.TestCase):
    """F-T05: Download kind triggers security scan warning (F-INV-2)."""

    def test_download_install_adds_warning(self):
        spec = InstallOption(kind="download", package="tool.tar.gz", platforms=[])
        spec.url = "https://example.com/tool.tar.gz"

        # Mock the subprocess to avoid actual download
        mock_proc = AsyncMock()
        mock_proc.returncode = 0
        mock_proc.communicate = AsyncMock(return_value=(b"ok", b""))

        with patch("asyncio.create_subprocess_shell", return_value=mock_proc):
            result = _run_async(install_skill_dependency(spec, approved=True))

        self.assertTrue(result.success)
        self.assertTrue(any("security" in w.lower() for w in result.warnings))


# ════════════════════════════════════════════════════════════════
# F-T06: INSTALL FAILURE RETURNS ERROR RESULT (NO CRASH)
# ════════════════════════════════════════════════════════════════

class TestInstallFailure(unittest.TestCase):
    """F-T06: Install failure returns error result, never crashes (F-INV-3)."""

    def test_failed_install_returns_result(self):
        spec = _make_spec("pip", "nonexistent-package-xyz")

        mock_proc = AsyncMock()
        mock_proc.returncode = 1
        mock_proc.communicate = AsyncMock(return_value=(b"", b"ERROR: No matching distribution"))

        with patch("asyncio.create_subprocess_shell", return_value=mock_proc):
            result = _run_async(install_skill_dependency(spec, approved=True))

        self.assertFalse(result.success)
        self.assertIn("failed", result.message.lower())

    def test_exception_during_install_returns_result(self):
        spec = _make_spec("pip", "requests")

        with patch("asyncio.create_subprocess_shell", side_effect=OSError("No such command")):
            result = _run_async(install_skill_dependency(spec, approved=True))

        self.assertFalse(result.success)
        self.assertIn("error", result.message.lower())

    def test_unapproved_install_returns_error(self):
        """F-INV-1: Unapproved install → rejection."""
        spec = _make_spec("pip", "requests")
        result = _run_async(install_skill_dependency(spec, approved=False))
        self.assertFalse(result.success)
        self.assertIn("approval", result.message.lower())


# ════════════════════════════════════════════════════════════════
# F-T07: SKILL WITH NO INSTALL SPECS → EMPTY LIST
# ════════════════════════════════════════════════════════════════

class TestNoInstallSpecs(unittest.TestCase):
    """F-T07: Skill with no install specs → empty list."""

    def test_none_metadata(self):
        self.assertEqual(get_install_options(None), [])

    def test_empty_install_list(self):
        mock_meta = MagicMock()
        mock_meta.install_specs = []
        self.assertEqual(get_install_options(mock_meta), [])

    def test_dict_without_install_key(self):
        self.assertEqual(get_install_options({"name": "test"}), [])


# ════════════════════════════════════════════════════════════════
# F-T08: POST-INSTALL BINARY DETECTION REFRESH
# ════════════════════════════════════════════════════════════════

class TestPostInstallRefresh(unittest.TestCase):
    """F-T08: Post-install binary detection cache is refreshed."""

    def test_successful_install_clears_binary_cache(self):
        spec = _make_spec("pip", "requests")

        mock_proc = AsyncMock()
        mock_proc.returncode = 0
        mock_proc.communicate = AsyncMock(return_value=(b"ok", b""))

        with patch("asyncio.create_subprocess_shell", return_value=mock_proc), \
             patch("server.engine.skill_installer.refresh_binary_cache") as mock_clear:
            result = _run_async(install_skill_dependency(spec, approved=True))

        self.assertTrue(result.success)
        mock_clear.assert_called_once()


# ════════════════════════════════════════════════════════════════
# F-T09: PLATFORM FILTERING (NO APT ON WINDOWS)
# ════════════════════════════════════════════════════════════════

class TestPlatformFiltering(unittest.TestCase):
    """F-T09: Platform filtering removes incompatible kinds."""

    def test_no_apt_on_windows(self):
        specs = [
            _make_spec("apt", "gh"),
            _make_spec("winget", "GitHub.cli"),
        ]
        filtered = filter_install_options_for_platform(specs, target_platform="win32")
        kinds = [s.kind for s in filtered]
        self.assertNotIn("apt", kinds)
        self.assertIn("winget", kinds)

    def test_no_winget_on_darwin(self):
        specs = [
            _make_spec("winget", "GitHub.cli"),
            _make_spec("brew", "gh"),
        ]
        filtered = filter_install_options_for_platform(specs, target_platform="darwin")
        kinds = [s.kind for s in filtered]
        self.assertNotIn("winget", kinds)
        self.assertIn("brew", kinds)

    def test_no_brew_on_windows(self):
        specs = [_make_spec("brew", "gh")]
        filtered = filter_install_options_for_platform(specs, target_platform="win32")
        self.assertEqual(len(filtered), 0)

    def test_spec_platform_filter(self):
        """Spec with explicit platforms restricts further."""
        specs = [
            InstallOption(kind="brew", package="gh", platforms=["darwin"]),
        ]
        filtered = filter_install_options_for_platform(specs, target_platform="linux")
        self.assertEqual(len(filtered), 0)


# ════════════════════════════════════════════════════════════════
# F-T10: INSTALL AUDIT LOG WRITTEN
# ════════════════════════════════════════════════════════════════

class TestAuditLog(unittest.TestCase):
    """F-T10: Install audit log written on install."""

    def test_audit_log_written(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            audit_dir = Path(tmpdir) / "audit"
            spec = _make_spec("pip", "requests")

            mock_proc = AsyncMock()
            mock_proc.returncode = 0
            mock_proc.communicate = AsyncMock(return_value=(b"ok", b""))

            with patch("asyncio.create_subprocess_shell", return_value=mock_proc):
                result = _run_async(install_skill_dependency(spec, approved=True, audit_dir=audit_dir))

            self.assertTrue(result.success)

            log_path = audit_dir / AUDIT_LOG_FILENAME
            self.assertTrue(log_path.exists())

            with open(log_path, "r") as f:
                entry = json.loads(f.readline())

            self.assertEqual(entry["kind"], "pip")
            self.assertEqual(entry["package"], "requests")
            self.assertTrue(entry["success"])
            self.assertIn("timestamp", entry)
            self.assertIn("platform", entry)

    def test_audit_log_failure_does_not_crash(self):
        """Audit log write failure is non-critical."""
        spec = _make_spec("pip", "test")
        result = InstallResult(success=True, message="ok", command="pip install test")

        # Write to invalid path — should not raise
        _write_audit_log(Path("/nonexistent/\0invalid"), spec, result)


# ════════════════════════════════════════════════════════════════
# ADDITIONAL: Command building
# ════════════════════════════════════════════════════════════════

class TestBuildCommand(unittest.TestCase):
    """Build correct commands for each install kind."""

    def test_brew_command(self):
        cmd = _build_install_command(_make_spec("brew", "gh"))
        self.assertEqual(cmd, "brew install gh")

    def test_npm_command(self):
        cmd = _build_install_command(_make_spec("npm", "typescript"))
        self.assertEqual(cmd, "npm install -g typescript")

    def test_apt_command(self):
        cmd = _build_install_command(_make_spec("apt", "gh"))
        self.assertEqual(cmd, "sudo apt install -y gh")

    def test_winget_command(self):
        cmd = _build_install_command(_make_spec("winget", "GitHub.cli"))
        self.assertEqual(cmd, "winget install GitHub.cli")

    def test_go_command(self):
        cmd = _build_install_command(_make_spec("go", "github.com/cli/cli/v2"))
        self.assertEqual(cmd, "go install github.com/cli/cli/v2@latest")

    def test_empty_package_returns_none(self):
        spec = InstallOption(kind="pip", package="", platforms=[])
        self.assertIsNone(_build_install_command(spec))


if __name__ == '__main__':
    unittest.main()
