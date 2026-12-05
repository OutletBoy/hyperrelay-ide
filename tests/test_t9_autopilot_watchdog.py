"""
T9.0 Autopilot — Watchdog + Health Endpoint Tests
===================================================
Verifies:
1. /api/health endpoint returns 200 with correct payload
2. Watchdog health ping logic (success / failure counting)
3. Watchdog branch-aware recovery (GAP-6)
4. Watchdog git revert only on autopilot/* branches

Run:  py -m pytest tests/test_t9_autopilot_watchdog.py -v
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch, call

import pytest

# Ensure project root is on sys.path
_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


# ════════════════════════════════════════════════════════════════════════════
# /api/health endpoint tests
# ════════════════════════════════════════════════════════════════════════════


class TestHealthEndpoint:
    """Test the /api/health GET handler in misc.py."""

    def _make_handler(self):
        handler = MagicMock()
        handler.wfile = MagicMock()
        return handler

    def test_health_returns_200(self):
        from server.routes.misc import _get_health

        handler = self._make_handler()

        with patch("server.routes.misc.state") as mock_state:
            mock_state.server_started_at = time.time() - 60
            result = _get_health(handler)

        assert result is True
        handler.send_response.assert_called_once_with(200)

    def test_health_returns_json_payload(self):
        from server.routes.misc import _get_health

        handler = self._make_handler()

        with patch("server.routes.misc.state") as mock_state:
            mock_state.server_started_at = time.time() - 120
            _get_health(handler)

        written = handler.wfile.write.call_args[0][0]
        data = json.loads(written.decode("utf-8"))
        assert data["status"] == "ok"
        assert "uptime_seconds" in data
        assert data["uptime_seconds"] >= 119  # Allow 1s drift

    def test_health_no_server_started_at(self):
        from server.routes.misc import _get_health

        handler = self._make_handler()

        with patch("server.routes.misc.state") as mock_state:
            # Simulate state without server_started_at attribute
            del mock_state.server_started_at
            _get_health(handler)

        written = handler.wfile.write.call_args[0][0]
        data = json.loads(written.decode("utf-8"))
        assert data["status"] == "ok"
        assert data["uptime_seconds"] == 0

    def test_health_dispatch_registered(self):
        """Verify /api/health is in the GET dispatch table."""
        from server.routes import _GET_DISPATCH, misc
        health_entry = [
            (prefix, mod) for prefix, mod in _GET_DISPATCH
            if prefix == "/api/health"
        ]
        assert len(health_entry) == 1
        assert health_entry[0][1] is misc


# ════════════════════════════════════════════════════════════════════════════
# Watchdog unit tests (no HyperRelay imports — test watchdog.py directly)
# ════════════════════════════════════════════════════════════════════════════


# Import watchdog module (standalone, no server deps)
sys.path.insert(0, _ROOT)
import watchdog as wd


class TestWatchdogPing:
    """Test the _ping_health function."""

    def test_ping_success(self):
        with patch("watchdog.urllib.request.urlopen") as mock_urlopen:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.__enter__ = MagicMock(return_value=mock_resp)
            mock_resp.__exit__ = MagicMock(return_value=False)
            mock_urlopen.return_value = mock_resp
            assert wd._ping_health("http://localhost:8080/api/health") is True

    def test_ping_failure_connection_refused(self):
        with patch("watchdog.urllib.request.urlopen", side_effect=ConnectionRefusedError):
            assert wd._ping_health("http://localhost:8080/api/health") is False

    def test_ping_failure_timeout(self):
        with patch("watchdog.urllib.request.urlopen", side_effect=TimeoutError):
            assert wd._ping_health("http://localhost:8080/api/health") is False


class TestWatchdogGitHelpers:
    """Test git helper functions."""

    def test_git_current_branch_success(self):
        with patch("watchdog.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="autopilot/T3.3.3-5A\n")
            branch = wd._git_current_branch("/fake/root")
            assert branch == "autopilot/T3.3.3-5A"

    def test_git_current_branch_failure(self):
        with patch("watchdog.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=128, stdout="")
            branch = wd._git_current_branch("/fake/root")
            assert branch is None

    def test_git_current_branch_exception(self):
        with patch("watchdog.subprocess.run", side_effect=Exception("git not found")):
            branch = wd._git_current_branch("/fake/root")
            assert branch is None

    def test_git_revert_head_success(self):
        with patch("watchdog.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="Revert completed")
            result = wd._git_revert_head("/fake/root")
            assert result is True
            mock_run.assert_called_once()
            args = mock_run.call_args[0][0]
            assert args == ["git", "revert", "HEAD", "--no-edit"]

    def test_git_revert_head_failure(self):
        with patch("watchdog.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=1, stderr="conflict")
            result = wd._git_revert_head("/fake/root")
            assert result is False


class TestWatchdogRecovery:
    """Test the _recover function — GAP-6 branch awareness."""

    @patch("watchdog._restart_server")
    @patch("watchdog._git_revert_head")
    @patch("watchdog._git_current_branch")
    def test_recover_on_autopilot_branch_reverts(self, mock_branch, mock_revert, mock_restart):
        """On an autopilot branch, recovery should revert HEAD then restart."""
        mock_branch.return_value = "autopilot/T3.3.3-5A"
        mock_revert.return_value = True

        wd._recover("/fake/root")

        mock_revert.assert_called_once_with("/fake/root")
        mock_restart.assert_called_once_with("/fake/root")

    @patch("watchdog._restart_server")
    @patch("watchdog._git_revert_head")
    @patch("watchdog._git_current_branch")
    def test_recover_on_main_branch_no_revert(self, mock_branch, mock_revert, mock_restart):
        """On main branch, recovery should NOT revert — just restart (GAP-6)."""
        mock_branch.return_value = "main"

        wd._recover("/fake/root")

        mock_revert.assert_not_called()
        mock_restart.assert_called_once_with("/fake/root")

    @patch("watchdog._restart_server")
    @patch("watchdog._git_revert_head")
    @patch("watchdog._git_current_branch")
    def test_recover_on_unknown_branch_no_revert(self, mock_branch, mock_revert, mock_restart):
        """If branch detection fails, don't revert — just restart."""
        mock_branch.return_value = None

        wd._recover("/fake/root")

        mock_revert.assert_not_called()
        mock_restart.assert_called_once_with("/fake/root")

    @patch("watchdog._restart_server")
    @patch("watchdog._git_revert_head")
    @patch("watchdog._git_current_branch")
    def test_recover_on_feature_branch_no_revert(self, mock_branch, mock_revert, mock_restart):
        """On a non-autopilot feature branch, don't revert."""
        mock_branch.return_value = "feature/my-feature"

        wd._recover("/fake/root")

        mock_revert.assert_not_called()
        mock_restart.assert_called_once_with("/fake/root")


class TestWatchdogLogging:
    """Test log initialization and writing."""

    def test_init_log_creates_directory(self, tmp_path):
        log_dir = tmp_path / "autopilot"
        wd._init_log(str(log_dir))
        assert log_dir.exists()
        assert wd._log_path == log_dir / "watchdog.log"

    def test_log_writes_to_file(self, tmp_path):
        log_dir = tmp_path / "autopilot"
        wd._init_log(str(log_dir))
        wd._log("TEST", "Hello from test")
        content = wd._log_path.read_text()
        assert "[TEST]" in content
        assert "Hello from test" in content
