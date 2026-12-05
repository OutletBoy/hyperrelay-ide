"""
Feature M: MCP Integration + Marketplace

Native MCP (Model Context Protocol) client for HyperRelay. Manages MCP server
lifecycle (start/stop/restart), tool discovery, config persistence, and
provides the registry browsing/search API for the Marketplace UI.

Invariants:
- M-INV-1: MCP server process crash never crashes HyperRelay.
- M-INV-2: Env var values in config are never logged/exposed (masked as ***).
- M-INV-3: Tool discovery re-run on every server start. Stale tools never served.
- M-INV-4: Tool limit (default 100) is soft cap with warning.
- M-INV-5: Uninstall stops process first, then removes config. No orphan processes.
"""

import json
import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ════════════════════════════════════════════════════════════════
# CONSTANTS
# ════════════════════════════════════════════════════════════════

DEFAULT_TOOL_LIMIT = 100
REGISTRY_FILENAME = "mcp_registry.json"
MCP_CONFIG_KEY = "mcp"
ENV_MASK = "***"

# Server statuses
STATUS_RUNNING = "running"
STATUS_STOPPED = "stopped"
STATUS_ERROR = "error"


# ════════════════════════════════════════════════════════════════
# DATA CLASSES
# ════════════════════════════════════════════════════════════════

@dataclass
class McpRegistryEntry:
    """An entry in the curated MCP registry."""
    id: str
    name: str
    description: str = ""
    icon: Optional[str] = None
    initials: str = ""
    initials_color: str = "#6366f1"
    badge: str = "community"
    category: str = "other"
    install_command: str = ""
    default_args: List[str] = field(default_factory=list)
    default_env: Dict[str, str] = field(default_factory=dict)
    homepage: Optional[str] = None
    tool_count: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "icon": self.icon,
            "initials": self.initials,
            "initials_color": self.initials_color,
            "badge": self.badge,
            "category": self.category,
            "install_command": self.install_command,
            "default_args": self.default_args,
            "default_env": self.default_env,
            "homepage": self.homepage,
            "tool_count": self.tool_count,
        }

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "McpRegistryEntry":
        return McpRegistryEntry(
            id=d.get("id", ""),
            name=d.get("name", ""),
            description=d.get("description", ""),
            icon=d.get("icon"),
            initials=d.get("initials", ""),
            initials_color=d.get("initials_color", "#6366f1"),
            badge=d.get("badge", "community"),
            category=d.get("category", "other"),
            install_command=d.get("install_command", ""),
            default_args=d.get("default_args", []),
            default_env=d.get("default_env", {}),
            homepage=d.get("homepage"),
            tool_count=d.get("tool_count"),
        )


@dataclass
class InstalledMcpServer:
    """An installed and potentially running MCP server."""
    name: str
    command: str = ""
    args: List[str] = field(default_factory=list)
    env: Dict[str, str] = field(default_factory=dict)
    status: str = STATUS_STOPPED
    tools: List[str] = field(default_factory=list)
    pid: Optional[int] = None
    error: Optional[str] = None
    auto_start: bool = False

    def to_dict(self, mask_env: bool = True) -> Dict[str, Any]:
        """Serialize to dict. M-INV-2: env values masked by default."""
        env_out = {}
        if mask_env:
            env_out = {k: ENV_MASK for k in self.env}
        else:
            env_out = dict(self.env)

        return {
            "name": self.name,
            "command": self.command,
            "args": self.args,
            "env": env_out,
            "status": self.status,
            "tools": self.tools,
            "pid": self.pid,
            "error": self.error,
            "auto_start": self.auto_start,
        }

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "InstalledMcpServer":
        return InstalledMcpServer(
            name=d.get("name", ""),
            command=d.get("command", ""),
            args=d.get("args", []),
            env=d.get("env", {}),
            status=d.get("status", STATUS_STOPPED),
            tools=d.get("tools", []),
            pid=d.get("pid"),
            error=d.get("error"),
            auto_start=d.get("auto_start", False),
        )


# ════════════════════════════════════════════════════════════════
# REGISTRY (bundled JSON)
# ════════════════════════════════════════════════════════════════

_registry_cache: Optional[List[McpRegistryEntry]] = None


def _registry_path() -> Path:
    """Path to the bundled MCP registry JSON file."""
    return Path(__file__).resolve().parent / REGISTRY_FILENAME


def load_registry() -> List[McpRegistryEntry]:
    """Load the curated MCP registry from bundled JSON.

    Returns cached result on subsequent calls.
    """
    global _registry_cache
    if _registry_cache is not None:
        return _registry_cache

    reg_path = _registry_path()
    if not reg_path.is_file():
        logger.warning("MCP registry file not found: %s", reg_path)
        return []

    try:
        with open(reg_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        servers = data.get("servers", [])
        _registry_cache = [McpRegistryEntry.from_dict(s) for s in servers]
        return _registry_cache
    except Exception as e:
        logger.error("Failed to load MCP registry: %s", e)
        return []


def search_registry(query: str, category: Optional[str] = None) -> List[McpRegistryEntry]:
    """Search the MCP registry by name and description.

    Args:
        query: Search query (substring match, case-insensitive).
        category: Optional category filter.

    Returns:
        Filtered list of McpRegistryEntry objects.
    """
    entries = load_registry()

    if category:
        entries = [e for e in entries if e.category == category]

    if not query or not query.strip():
        return entries

    q = query.lower().strip()
    return [
        e for e in entries
        if q in e.name.lower() or q in e.description.lower() or q in e.id.lower()
    ]


# ════════════════════════════════════════════════════════════════
# CONFIG PERSISTENCE
# ════════════════════════════════════════════════════════════════

def load_mcp_config(config_path: Path) -> Dict[str, Any]:
    """Load MCP config section from relay/config.json.

    Returns the 'mcp' section or empty dict.
    """
    if not config_path.is_file():
        return {}
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get(MCP_CONFIG_KEY, {})
    except Exception:
        return {}


def save_mcp_config(config_path: Path, mcp_config: Dict[str, Any]) -> bool:
    """Save MCP config section to relay/config.json.

    Merges into existing config, preserving other sections.
    Returns True on success.
    """
    try:
        existing = {}
        if config_path.is_file():
            with open(config_path, "r", encoding="utf-8") as f:
                existing = json.load(f)

        existing[MCP_CONFIG_KEY] = mcp_config

        config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(existing, f, indent=2)
        return True
    except Exception as e:
        logger.error("Failed to save MCP config: %s", e)
        return False


def get_installed_servers(config_path: Path) -> List[InstalledMcpServer]:
    """Get list of installed MCP servers from config."""
    mcp = load_mcp_config(config_path)
    servers_raw = mcp.get("servers", [])
    return [InstalledMcpServer.from_dict(s) for s in servers_raw if isinstance(s, dict)]


def add_server_to_config(
    config_path: Path,
    server: InstalledMcpServer,
) -> bool:
    """Add an MCP server to config. Returns False if duplicate name."""
    mcp = load_mcp_config(config_path)
    servers = mcp.get("servers", [])

    # Check duplicate
    for s in servers:
        if isinstance(s, dict) and s.get("name") == server.name:
            return False

    servers.append(server.to_dict(mask_env=False))
    mcp["servers"] = servers
    return save_mcp_config(config_path, mcp)


def remove_server_from_config(config_path: Path, name: str) -> bool:
    """Remove an MCP server from config by name."""
    mcp = load_mcp_config(config_path)
    servers = mcp.get("servers", [])
    original_count = len(servers)
    servers = [s for s in servers if not (isinstance(s, dict) and s.get("name") == name)]

    if len(servers) == original_count:
        return False  # Not found

    mcp["servers"] = servers
    return save_mcp_config(config_path, mcp)


# ════════════════════════════════════════════════════════════════
# SERVER LIFECYCLE (real subprocess management)
# ════════════════════════════════════════════════════════════════

# In-memory server state: name → (InstalledMcpServer, Popen|None)
_running_servers: Dict[str, InstalledMcpServer] = {}
_server_processes: Dict[str, subprocess.Popen] = {}

STOP_TIMEOUT_SECONDS = 5


def start_server(server: InstalledMcpServer) -> InstalledMcpServer:
    """Start an MCP server process via subprocess.Popen.

    M-INV-1: Server crash never crashes HyperRelay.
    M-INV-3: Tool discovery re-run on every start.

    Spawns the command+args as a subprocess with stdout/stderr pipes.
    The real PID is captured from the spawned process.
    """
    try:
        # Validate command
        if not server.command:
            server.status = STATUS_ERROR
            server.error = "No command specified"
            return server

        # M-INV-3: Clear tools on every start (re-discovered via handshake)
        server.tools = []

        # Build environment with server-specific env vars merged
        proc_env = dict(os.environ)
        if server.env:
            proc_env.update(server.env)

        # Resolve command via shutil.which() — on Windows, npx/npm are .cmd
        # batch files that subprocess.Popen cannot find without shell=True.
        resolved = shutil.which(server.command, path=proc_env.get('PATH'))
        if not resolved:
            server.status = STATUS_ERROR
            server.error = f"Command not found: {server.command}"
            logger.error("MCP server '%s': command not found in PATH: %s", server.name, server.command)
            return server

        # Build command list with resolved path
        cmd = [resolved] + list(server.args or [])

        # Spawn the process (stdin pipe for MCP JSON-RPC communication)
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=proc_env,
            # Don't let child block on Windows console
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
        )

        # Check for immediate crash (give it 500ms)
        try:
            proc.wait(timeout=0.5)
            # If we get here, process exited immediately — that's an error
            stderr_out = ""
            if proc.stderr:
                try:
                    stderr_out = proc.stderr.read().decode('utf-8', errors='replace')[:500]
                except Exception:
                    pass
            server.status = STATUS_ERROR
            server.error = f"Process exited immediately (code {proc.returncode}): {stderr_out}".strip()
            server.pid = None
            logger.error("MCP server '%s' exited immediately: %s", server.name, server.error)
            return server
        except subprocess.TimeoutExpired:
            # Good — process is still running after 500ms
            pass

        server.status = STATUS_RUNNING
        server.error = None
        server.pid = proc.pid
        _running_servers[server.name] = server
        _server_processes[server.name] = proc
        logger.info("MCP server '%s' started (PID %d)", server.name, proc.pid)

        # MCP Tool Bridge: handshake + tool discovery
        try:
            from server.engine.mcp_bridge import McpConnection, register_connection
            conn = McpConnection(server.name, proc)
            if conn.connect():
                server.tools = [t.name for t in conn.tools]
                register_connection(server.name, conn)
                logger.info(
                    "MCP server '%s' bridge connected — %d tool(s)",
                    server.name, len(conn.tools),
                )
            else:
                logger.warning(
                    "MCP server '%s' running but bridge handshake failed", server.name
                )
        except Exception as bridge_err:
            # M-INV-1: Bridge failure never prevents server from running
            logger.warning(
                "MCP server '%s' bridge init error (non-fatal): %s",
                server.name, bridge_err,
            )

        return server

    except FileNotFoundError:
        server.status = STATUS_ERROR
        server.error = f"Command not found: {server.command}"
        logger.error("MCP server '%s': command not found: %s", server.name, server.command)
        return server
    except Exception as e:
        # M-INV-1: Never crash HyperRelay
        server.status = STATUS_ERROR
        server.error = str(e)[:500]
        logger.error("Failed to start MCP server '%s': %s", server.name, e)
        return server


def stop_server(name: str) -> bool:
    """Stop a running MCP server.

    Uses process.terminate() then process.wait(timeout=5).
    Falls back to process.kill() if terminate doesn't work.
    Returns True if stopped, False if not found.
    """
    # MCP Tool Bridge: disconnect before stopping process
    try:
        from server.engine.mcp_bridge import unregister_connection
        unregister_connection(name)
    except Exception:
        pass

    server = _running_servers.pop(name, None)
    proc = _server_processes.pop(name, None)

    if not server and not proc:
        return False

    if proc and proc.poll() is None:
        # Process is still running — terminate gracefully
        try:
            proc.terminate()
            proc.wait(timeout=STOP_TIMEOUT_SECONDS)
            logger.info("MCP server '%s' terminated gracefully (PID %d)", name, proc.pid)
        except subprocess.TimeoutExpired:
            # Force kill
            try:
                proc.kill()
                proc.wait(timeout=2)
                logger.warning("MCP server '%s' force-killed (PID %d)", name, proc.pid)
            except Exception as kill_err:
                logger.error("MCP server '%s' kill failed: %s", name, kill_err)
        except Exception as e:
            logger.error("MCP server '%s' stop error: %s", name, e)

    if server:
        server.status = STATUS_STOPPED
        server.pid = None
        server.tools = []

    logger.info("MCP server '%s' stopped", name)
    return True


def restart_server(server: InstalledMcpServer) -> InstalledMcpServer:
    """Restart an MCP server (stop then start)."""
    stop_server(server.name)
    return start_server(server)


def get_server_status(name: str) -> Optional[InstalledMcpServer]:
    """Get the current in-memory status of a running server."""
    return _running_servers.get(name)


def get_all_running_servers() -> List[InstalledMcpServer]:
    """Get all currently running MCP servers."""
    return list(_running_servers.values())


def uninstall_server(config_path: Path, name: str) -> bool:
    """Uninstall an MCP server.

    M-INV-5: Stop first, then remove config.
    """
    # Stop if running
    stop_server(name)
    # Remove from config
    return remove_server_from_config(config_path, name)


def start_auto_start_servers(config_path: Path) -> List[InstalledMcpServer]:
    """Start all servers marked with auto_start=True.

    Called on HyperRelay startup.
    """
    servers = get_installed_servers(config_path)
    started = []
    for server in servers:
        if server.auto_start:
            result = start_server(server)
            started.append(result)
    return started


def mask_env_values(env: Dict[str, str]) -> Dict[str, str]:
    """Mask environment variable values for API responses.

    M-INV-2: Env var values never exposed.
    """
    return {k: ENV_MASK for k in env}


def get_tool_count() -> int:
    """Get total tool count across all running servers."""
    return sum(len(s.tools) for s in _running_servers.values())


def check_tool_limit(limit: int = DEFAULT_TOOL_LIMIT) -> Dict[str, Any]:
    """Check if tool count exceeds the soft limit.

    M-INV-4: Soft cap with warning, not hard block.
    """
    count = get_tool_count()
    return {
        "total_tools": count,
        "limit": limit,
        "exceeded": count > limit,
        "warning": f"Tool count ({count}) exceeds recommended limit ({limit})" if count > limit else None,
    }


# ════════════════════════════════════════════════════════════════
# TEST UTILITIES
# ════════════════════════════════════════════════════════════════

def _reset_state():
    """Reset all in-memory state. For testing only."""
    global _registry_cache, _running_servers, _server_processes
    _registry_cache = None
    _running_servers = {}
    _server_processes = {}
