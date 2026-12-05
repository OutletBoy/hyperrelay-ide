"""
Feature M: MCP Integration + Marketplace — Tests

Tests for:
- M-T01: Registry endpoint returns curated list
- M-T02: Install flow writes correct config
- M-T03: Start/stop/restart lifecycle works correctly
- M-T04: Tool discovery populates InstalledMcpServer.tools
- M-T05: Env var values masked in API responses
- M-T06: Server crash → error status, not HyperRelay crash
- M-T07: Uninstall stops process before removing config
- M-T08: Search filters registry by name and description
- M-T09: Duplicate install attempt → friendly error
- M-T10: Auto-start servers launched on startup
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

# Ensure project root is on sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from server.engine.mcp_client import (
    McpRegistryEntry,
    InstalledMcpServer,
    load_registry,
    search_registry,
    load_mcp_config,
    save_mcp_config,
    get_installed_servers,
    add_server_to_config,
    remove_server_from_config,
    start_server,
    stop_server,
    restart_server,
    uninstall_server,
    start_auto_start_servers,
    mask_env_values,
    get_tool_count,
    check_tool_limit,
    _reset_state,
    STATUS_RUNNING,
    STATUS_STOPPED,
    STATUS_ERROR,
    ENV_MASK,
    DEFAULT_TOOL_LIMIT,
)


def _make_mock_popen():
    """Create a mock Popen that simulates a long-running MCP server process."""
    mock_proc = MagicMock()
    mock_proc.pid = 99999
    mock_proc.returncode = None
    mock_proc.poll.return_value = None  # Process still running
    mock_proc.terminate.return_value = None
    mock_proc.kill.return_value = None
    # First wait(timeout=0.5) in start_server → TimeoutExpired (process still alive)
    # Subsequent wait() calls (stop) → return normally
    _wait_call_count = [0]
    def _mock_wait(timeout=None):
        _wait_call_count[0] += 1
        if _wait_call_count[0] == 1 and timeout is not None and timeout < 1:
            raise subprocess.TimeoutExpired(cmd="mock", timeout=timeout)
        return 0
    mock_proc.wait.side_effect = _mock_wait
    return mock_proc


class TestSetup(unittest.TestCase):
    def setUp(self):
        _reset_state()
        # Patch subprocess.Popen so start_server doesn't spawn real processes
        self._popen_patcher = patch('server.engine.mcp_client.subprocess.Popen', side_effect=lambda *a, **kw: _make_mock_popen())
        self._mock_popen = self._popen_patcher.start()

    def tearDown(self):
        self._popen_patcher.stop()
        _reset_state()


# ════════════════════════════════════════════════════════════════
# M-T01: REGISTRY RETURNS CURATED LIST
# ════════════════════════════════════════════════════════════════

class TestRegistryLoad(TestSetup):
    """M-T01: Registry endpoint returns curated list."""

    def test_load_registry_returns_entries(self):
        entries = load_registry()
        self.assertGreater(len(entries), 0)
        # Check known entries
        ids = [e.id for e in entries]
        self.assertIn("playwright", ids)
        self.assertIn("memory", ids)
        self.assertIn("supabase", ids)

    def test_registry_entry_has_required_fields(self):
        entries = load_registry()
        for entry in entries:
            self.assertTrue(entry.id)
            self.assertTrue(entry.name)
            self.assertTrue(entry.description)
            self.assertTrue(entry.install_command)

    def test_registry_entry_to_dict(self):
        entries = load_registry()
        d = entries[0].to_dict()
        self.assertIn("id", d)
        self.assertIn("name", d)
        self.assertIn("badge", d)
        self.assertIn("category", d)


# ════════════════════════════════════════════════════════════════
# M-T02: INSTALL FLOW WRITES CORRECT CONFIG
# ════════════════════════════════════════════════════════════════

class TestInstallFlow(TestSetup):
    """M-T02: Install flow writes correct config."""

    def test_add_server_writes_config(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = Path(tmpdir) / "relay" / "config.json"
            server = InstalledMcpServer(
                name="playwright",
                command="npx",
                args=["-y", "@anthropic/mcp-playwright"],
                env={},
                auto_start=True,
            )
            result = add_server_to_config(config_path, server)
            self.assertTrue(result)

            # Verify config written
            with open(config_path) as f:
                data = json.load(f)
            servers = data["mcp"]["servers"]
            self.assertEqual(len(servers), 1)
            self.assertEqual(servers[0]["name"], "playwright")
            self.assertEqual(servers[0]["command"], "npx")

    def test_add_server_preserves_existing_config(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = Path(tmpdir) / "relay" / "config.json"
            config_path.parent.mkdir(parents=True)
            config_path.write_text(json.dumps({"other_key": "value"}))

            server = InstalledMcpServer(name="test", command="npx")
            add_server_to_config(config_path, server)

            with open(config_path) as f:
                data = json.load(f)
            self.assertEqual(data["other_key"], "value")
            self.assertIn("mcp", data)


# ════════════════════════════════════════════════════════════════
# M-T03: START/STOP/RESTART LIFECYCLE
# ════════════════════════════════════════════════════════════════

class TestServerLifecycle(TestSetup):
    """M-T03: Start/stop/restart lifecycle works correctly."""

    def test_start_server(self):
        server = InstalledMcpServer(name="test", command="npx", args=["-y", "test"])
        result = start_server(server)
        self.assertEqual(result.status, STATUS_RUNNING)
        self.assertIsNotNone(result.pid)

    def test_stop_server(self):
        server = InstalledMcpServer(name="test", command="npx")
        start_server(server)
        result = stop_server("test")
        self.assertTrue(result)

    def test_stop_nonexistent_server(self):
        result = stop_server("nonexistent")
        self.assertFalse(result)

    def test_restart_server(self):
        server = InstalledMcpServer(name="test", command="npx")
        result = restart_server(server)
        self.assertEqual(result.status, STATUS_RUNNING)


# ════════════════════════════════════════════════════════════════
# M-T04: TOOL DISCOVERY POPULATES TOOLS
# ════════════════════════════════════════════════════════════════

class TestToolDiscovery(TestSetup):
    """M-T04: Tool discovery populates InstalledMcpServer.tools."""

    def test_tools_cleared_on_start(self):
        """M-INV-3: Tools re-discovered on every start."""
        server = InstalledMcpServer(
            name="test", command="npx",
            tools=["old_tool_1", "old_tool_2"],
        )
        result = start_server(server)
        # Tools should be cleared (re-discovered via handshake)
        self.assertEqual(result.tools, [])

    def test_tool_count(self):
        s1 = InstalledMcpServer(name="s1", command="npx")
        s1 = start_server(s1)
        s1.tools = ["t1", "t2"]
        # Update in-memory
        from server.engine.mcp_client import _running_servers
        _running_servers["s1"] = s1

        self.assertEqual(get_tool_count(), 2)


# ════════════════════════════════════════════════════════════════
# M-T05: ENV VAR VALUES MASKED IN API RESPONSES
# ════════════════════════════════════════════════════════════════

class TestEnvMasking(TestSetup):
    """M-T05: Env var values masked in API responses."""

    def test_mask_env_values(self):
        env = {"API_KEY": "secret123", "TOKEN": "abc"}
        masked = mask_env_values(env)
        self.assertEqual(masked["API_KEY"], ENV_MASK)
        self.assertEqual(masked["TOKEN"], ENV_MASK)

    def test_to_dict_masks_env(self):
        server = InstalledMcpServer(
            name="test", command="npx",
            env={"SECRET": "hunter2"},
        )
        d = server.to_dict(mask_env=True)
        self.assertEqual(d["env"]["SECRET"], ENV_MASK)

    def test_to_dict_unmasked(self):
        server = InstalledMcpServer(
            name="test", command="npx",
            env={"SECRET": "hunter2"},
        )
        d = server.to_dict(mask_env=False)
        self.assertEqual(d["env"]["SECRET"], "hunter2")


# ════════════════════════════════════════════════════════════════
# M-T06: SERVER CRASH → ERROR STATUS
# ════════════════════════════════════════════════════════════════

class TestServerCrash(TestSetup):
    """M-T06: Server crash → error status, not HyperRelay crash."""

    def test_no_command_sets_error(self):
        """M-INV-1: Missing command → error status, not crash."""
        server = InstalledMcpServer(name="broken", command="")
        result = start_server(server)
        self.assertEqual(result.status, STATUS_ERROR)
        self.assertIsNotNone(result.error)

    def test_error_status_readable(self):
        server = InstalledMcpServer(name="broken", command="")
        result = start_server(server)
        d = result.to_dict()
        self.assertEqual(d["status"], "error")
        self.assertIsNotNone(d["error"])


# ════════════════════════════════════════════════════════════════
# M-T07: UNINSTALL STOPS PROCESS BEFORE REMOVING CONFIG
# ════════════════════════════════════════════════════════════════

class TestUninstall(TestSetup):
    """M-T07: Uninstall stops process before removing config."""

    def test_uninstall_removes_config(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = Path(tmpdir) / "relay" / "config.json"
            server = InstalledMcpServer(name="test", command="npx")
            add_server_to_config(config_path, server)

            # Start the server
            start_server(server)

            # Uninstall
            result = uninstall_server(config_path, "test")
            self.assertTrue(result)

            # Verify config empty
            servers = get_installed_servers(config_path)
            self.assertEqual(len(servers), 0)

            # Verify not running
            from server.engine.mcp_client import _running_servers
            self.assertNotIn("test", _running_servers)

    def test_uninstall_nonexistent(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = Path(tmpdir) / "relay" / "config.json"
            result = uninstall_server(config_path, "nonexistent")
            self.assertFalse(result)


# ════════════════════════════════════════════════════════════════
# M-T08: SEARCH FILTERS REGISTRY
# ════════════════════════════════════════════════════════════════

class TestRegistrySearch(TestSetup):
    """M-T08: Search filters registry by name and description."""

    def test_search_by_name(self):
        results = search_registry("playwright")
        self.assertGreater(len(results), 0)
        self.assertEqual(results[0].id, "playwright")

    def test_search_by_description(self):
        results = search_registry("browser")
        # Should find playwright, puppeteer, brave-search
        self.assertGreater(len(results), 0)

    def test_search_case_insensitive(self):
        results = search_registry("PLAYWRIGHT")
        self.assertGreater(len(results), 0)

    def test_empty_search_returns_all(self):
        all_entries = load_registry()
        results = search_registry("")
        self.assertEqual(len(results), len(all_entries))

    def test_category_filter(self):
        results = search_registry("", category="database")
        for r in results:
            self.assertEqual(r.category, "database")
        # Should include supabase and postgres
        ids = [r.id for r in results]
        self.assertIn("supabase", ids)
        self.assertIn("postgres", ids)

    def test_no_match_returns_empty(self):
        results = search_registry("zzzznonexistent")
        self.assertEqual(len(results), 0)


# ════════════════════════════════════════════════════════════════
# M-T09: DUPLICATE INSTALL → FRIENDLY ERROR
# ════════════════════════════════════════════════════════════════

class TestDuplicateInstall(TestSetup):
    """M-T09: Duplicate install attempt → friendly error (returns False)."""

    def test_duplicate_name_rejected(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = Path(tmpdir) / "relay" / "config.json"
            server1 = InstalledMcpServer(name="playwright", command="npx")
            server2 = InstalledMcpServer(name="playwright", command="npx")

            result1 = add_server_to_config(config_path, server1)
            result2 = add_server_to_config(config_path, server2)

            self.assertTrue(result1)
            self.assertFalse(result2)  # Duplicate rejected

            servers = get_installed_servers(config_path)
            self.assertEqual(len(servers), 1)


# ════════════════════════════════════════════════════════════════
# M-T10: AUTO-START SERVERS ON STARTUP
# ════════════════════════════════════════════════════════════════

class TestAutoStart(TestSetup):
    """M-T10: Auto-start servers launched on HyperRelay startup."""

    def test_auto_start_launches_servers(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = Path(tmpdir) / "relay" / "config.json"

            auto_server = InstalledMcpServer(
                name="auto", command="npx", args=["test"],
                auto_start=True,
            )
            manual_server = InstalledMcpServer(
                name="manual", command="npx", args=["test"],
                auto_start=False,
            )
            add_server_to_config(config_path, auto_server)
            add_server_to_config(config_path, manual_server)

            started = start_auto_start_servers(config_path)

            # Only auto-start server should be started
            self.assertEqual(len(started), 1)
            self.assertEqual(started[0].name, "auto")
            self.assertEqual(started[0].status, STATUS_RUNNING)


# ════════════════════════════════════════════════════════════════
# ADDITIONAL: Tool limit check
# ════════════════════════════════════════════════════════════════

class TestToolLimit(TestSetup):
    """M-INV-4: Tool limit is soft cap with warning."""

    def test_under_limit_no_warning(self):
        result = check_tool_limit(limit=100)
        self.assertFalse(result["exceeded"])
        self.assertIsNone(result["warning"])

    def test_over_limit_has_warning(self):
        # Add a server with many tools
        server = InstalledMcpServer(name="big", command="npx")
        server = start_server(server)
        server.tools = [f"tool_{i}" for i in range(150)]
        from server.engine.mcp_client import _running_servers
        _running_servers["big"] = server

        result = check_tool_limit(limit=100)
        self.assertTrue(result["exceeded"])
        self.assertIsNotNone(result["warning"])
        self.assertEqual(result["total_tools"], 150)


if __name__ == '__main__':
    unittest.main()
