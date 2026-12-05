"""
MCP Tool Bridge — JSON-RPC 2.0 stdio client for MCP server tool discovery & execution.

Connects running MCP servers to HyperRelay's LLM tool pipeline.

Architecture:
- Each MCP server gets an McpConnection with a background reader thread
- Tool discovery happens on connect (initialize → notifications/initialized → tools/list)
- Tool execution routes through call_tool() → JSON-RPC tools/call
- Global registry tracks active connections + discovered tools
- Schema translation: MCP inputSchema → HyperRelay tool format

Invariants:
- MB-INV-1: Reader thread never crashes main process (daemon thread + exception guard)
- MB-INV-2: Tool names namespaced as mcp_{server}_{tool} to avoid conflicts
- MB-INV-3: Timeouts on all I/O to prevent indefinite blocking
- MB-INV-4: Disconnection always cleans up (thread, pipes, registry)
- MB-INV-5: Thread-safe access to shared state via locks
"""

import json
import logging
import subprocess
import threading
import queue
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ════════════════════════════════════════════════════════════════
# CONSTANTS
# ════════════════════════════════════════════════════════════════

MCP_PROTOCOL_VERSION = "2024-11-05"
RESPONSE_TIMEOUT_SECONDS = 30
INIT_TIMEOUT_SECONDS = 15
TOOL_PREFIX = "mcp"


# ════════════════════════════════════════════════════════════════
# DATA CLASSES
# ════════════════════════════════════════════════════════════════

@dataclass
class McpToolSchema:
    """A tool discovered from an MCP server, with its JSON Schema."""
    name: str
    description: str = ""
    input_schema: Dict[str, Any] = field(default_factory=dict)
    server_name: str = ""

    @property
    def namespaced_name(self) -> str:
        """Unique tool name: mcp_{server}_{tool}."""
        safe_server = self.server_name.replace("-", "_").replace(" ", "_").lower()
        safe_tool = self.name.replace("-", "_").replace(" ", "_").lower()
        return f"{TOOL_PREFIX}_{safe_server}_{safe_tool}"

    def to_hyperrelay_tool(self) -> Dict[str, Any]:
        """Convert to HyperRelay tool schema format for LLM injection."""
        params = self.input_schema or {}
        properties = params.get("properties", {})
        required = params.get("required", [])

        hr_params = {}
        for pname, pschema in properties.items():
            # Preserve the full JSON Schema property from the MCP server
            # (items, minItems, pattern, format, etc.) so provider dialect
            # layers like Gemini receive valid schemas for array types.
            hr_param = dict(pschema)
            hr_param.setdefault("type", "string")
            hr_param.setdefault("description", "")
            hr_params[pname] = hr_param

        return {
            "name": self.namespaced_name,
            "description": (
                f"[MCP: {self.server_name}] {self.description}"
                if self.description
                else f"[MCP: {self.server_name}] {self.name}"
            ),
            "parameters": {
                "type": "object",
                "properties": hr_params,
                "required": required,
            },
            "strict": False,
            "_mcp_server": self.server_name,
            "_mcp_tool": self.name,
        }


# ════════════════════════════════════════════════════════════════
# MCP CONNECTION (single server)
# ════════════════════════════════════════════════════════════════

class McpConnection:
    """Active JSON-RPC 2.0 stdio connection to an MCP server process."""

    def __init__(self, server_name: str, process: subprocess.Popen):
        self.server_name = server_name
        self.process = process
        self.tools: List[McpToolSchema] = []
        self.server_info: Dict[str, Any] = {}
        self.initialized = False

        self._request_id = 0
        self._lock = threading.Lock()
        self._response_queues: Dict[int, queue.Queue] = {}
        self._reader_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None
        self._shutdown = threading.Event()

    def _next_id(self) -> int:
        with self._lock:
            self._request_id += 1
            return self._request_id

    # ── Reader Thread ──────────────────────────────────────────

    def _start_reader(self):
        """Start background daemon threads for stdout (protocol) and stderr (drain)."""
        self._reader_thread = threading.Thread(
            target=self._reader_loop,
            name=f"mcp-reader-{self.server_name}",
            daemon=True,
        )
        self._reader_thread.start()

        # Drain stderr to prevent pipe buffer deadlock (64KB limit)
        if self.process.stderr:
            self._stderr_thread = threading.Thread(
                target=self._stderr_drain,
                name=f"mcp-stderr-{self.server_name}",
                daemon=True,
            )
            self._stderr_thread.start()

    def _stderr_drain(self):
        """Read and discard stderr to prevent pipe buffer deadlock."""
        try:
            while not self._shutdown.is_set():
                if self.process.poll() is not None:
                    break
                try:
                    line = self.process.stderr.readline()
                    if not line:
                        break
                    # Log first few stderr lines for debugging
                    if isinstance(line, bytes):
                        line = line.decode("utf-8", errors="replace")
                    line = line.strip()
                    if line:
                        logger.debug("[MCP:%s] stderr: %s", self.server_name, line[:200])
                except Exception:
                    break
        except Exception:
            pass

    def _reader_loop(self):
        """MB-INV-1: Reader thread with full exception guard."""
        try:
            while not self._shutdown.is_set():
                if self.process.poll() is not None:
                    break
                try:
                    line = self.process.stdout.readline()
                    if not line:
                        break
                    line = line.strip()
                    if not line:
                        continue

                    if isinstance(line, bytes):
                        line = line.decode("utf-8", errors="replace")

                    msg = json.loads(line)
                    msg_id = msg.get("id")

                    if msg_id is not None:
                        with self._lock:
                            q = self._response_queues.get(msg_id)
                        if q:
                            q.put(msg)
                    else:
                        # Notification or server-initiated message — log and discard
                        method = msg.get("method", "")
                        if method:
                            logger.debug(
                                "[MCP:%s] notification: %s", self.server_name, method
                            )
                except json.JSONDecodeError:
                    continue
                except Exception as inner_err:
                    if not self._shutdown.is_set():
                        logger.debug(
                            "[MCP:%s] reader inner error: %s",
                            self.server_name, inner_err,
                        )
                    continue
        except Exception as outer_err:
            if not self._shutdown.is_set():
                logger.warning(
                    "[MCP:%s] reader thread exited: %s", self.server_name, outer_err
                )

    # ── JSON-RPC Send/Receive ──────────────────────────────────

    def _send_request(self, method: str, params: Optional[Dict] = None) -> int:
        """Send a JSON-RPC request and return its ID."""
        req_id = self._next_id()
        msg = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
        }
        if params is not None:
            msg["params"] = params

        # Create response queue BEFORE sending to avoid race
        with self._lock:
            self._response_queues[req_id] = queue.Queue()

        raw = json.dumps(msg) + "\n"
        try:
            self.process.stdin.write(raw.encode("utf-8"))
            self.process.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            with self._lock:
                self._response_queues.pop(req_id, None)
            raise ConnectionError(f"MCP server '{self.server_name}' pipe broken: {e}")

        return req_id

    def _send_notification(self, method: str, params: Optional[Dict] = None):
        """Send a JSON-RPC notification (no id, no response expected)."""
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        raw = json.dumps(msg) + "\n"
        try:
            self.process.stdin.write(raw.encode("utf-8"))
            self.process.stdin.flush()
        except (BrokenPipeError, OSError):
            pass

    def _wait_response(self, req_id: int, timeout: float = RESPONSE_TIMEOUT_SECONDS) -> Dict:
        """Wait for a response matching req_id. MB-INV-3: Always times out."""
        with self._lock:
            q = self._response_queues.get(req_id)
        if not q:
            raise RuntimeError(f"No response queue for request {req_id}")

        try:
            msg = q.get(timeout=timeout)
            return msg
        except queue.Empty:
            raise TimeoutError(
                f"MCP server '{self.server_name}' did not respond within {timeout}s"
            )
        finally:
            with self._lock:
                self._response_queues.pop(req_id, None)

    # ── Protocol Methods ───────────────────────────────────────

    def connect(self) -> bool:
        """Perform MCP handshake: initialize → notifications/initialized → tools/list.

        Returns True on success, False on failure.
        """
        self._start_reader()

        try:
            # Step 1: initialize
            req_id = self._send_request("initialize", {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {
                    "tools": {},
                },
                "clientInfo": {
                    "name": "HyperRelay",
                    "version": "1.0.0",
                },
            })
            resp = self._wait_response(req_id, timeout=INIT_TIMEOUT_SECONDS)

            if "error" in resp:
                err = resp["error"]
                logger.error(
                    "[MCP:%s] initialize error: %s",
                    self.server_name, err.get("message", err),
                )
                return False

            result = resp.get("result", {})
            self.server_info = result.get("serverInfo", {})
            logger.info(
                "[MCP:%s] initialized — server: %s v%s",
                self.server_name,
                self.server_info.get("name", "?"),
                self.server_info.get("version", "?"),
            )

            # Step 2: notifications/initialized
            self._send_notification("notifications/initialized")

            # Step 3: tools/list
            req_id = self._send_request("tools/list", {})
            resp = self._wait_response(req_id, timeout=RESPONSE_TIMEOUT_SECONDS)

            if "error" in resp:
                err = resp["error"]
                logger.warning(
                    "[MCP:%s] tools/list error: %s",
                    self.server_name, err.get("message", err),
                )
                self.tools = []
            else:
                raw_tools = resp.get("result", {}).get("tools", [])
                self.tools = []
                for t in raw_tools:
                    self.tools.append(McpToolSchema(
                        name=t.get("name", ""),
                        description=t.get("description", ""),
                        input_schema=t.get("inputSchema", {}),
                        server_name=self.server_name,
                    ))
                logger.info(
                    "[MCP:%s] discovered %d tool(s): %s",
                    self.server_name,
                    len(self.tools),
                    [t.name for t in self.tools],
                )

            self.initialized = True
            return True

        except (TimeoutError, ConnectionError, OSError) as e:
            logger.error("[MCP:%s] connect failed: %s", self.server_name, e)
            # Clean up reader threads on handshake failure
            self._shutdown.set()
            return False

    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute a tool call via JSON-RPC tools/call.

        Args:
            tool_name: The MCP-native tool name (not namespaced).
            arguments: Tool arguments dict.

        Returns:
            Dict with 'content' list (MCP response) or 'error' string.
        """
        if not self.initialized:
            return {"error": f"MCP server '{self.server_name}' not initialized"}

        try:
            req_id = self._send_request("tools/call", {
                "name": tool_name,
                "arguments": arguments,
            })
            resp = self._wait_response(req_id, timeout=RESPONSE_TIMEOUT_SECONDS)

            if "error" in resp:
                err = resp["error"]
                return {"error": err.get("message", str(err))}

            result = resp.get("result", {})
            return result

        except (TimeoutError, ConnectionError, OSError) as e:
            return {"error": str(e)}

    def disconnect(self):
        """MB-INV-4: Clean shutdown of connection."""
        self._shutdown.set()
        self.initialized = False
        self.tools = []

        # Close stdin to signal server
        try:
            if self.process.stdin and not self.process.stdin.closed:
                self.process.stdin.close()
        except Exception:
            pass

        # Wait for reader threads to finish
        if self._reader_thread and self._reader_thread.is_alive():
            self._reader_thread.join(timeout=2)
        if self._stderr_thread and self._stderr_thread.is_alive():
            self._stderr_thread.join(timeout=1)

        # Clean up response queues
        with self._lock:
            self._response_queues.clear()


# ════════════════════════════════════════════════════════════════
# GLOBAL CONNECTION REGISTRY — MB-INV-5: Thread-safe
# ════════════════════════════════════════════════════════════════

_connections: Dict[str, McpConnection] = {}
_registry_lock = threading.Lock()


def register_connection(name: str, conn: McpConnection):
    """Register an active MCP connection."""
    with _registry_lock:
        _connections[name] = conn


def unregister_connection(name: str):
    """Remove an MCP connection from the registry."""
    with _registry_lock:
        conn = _connections.pop(name, None)
    if conn:
        conn.disconnect()


def get_connection(name: str) -> Optional[McpConnection]:
    """Get an active MCP connection by server name."""
    with _registry_lock:
        return _connections.get(name)


def get_all_mcp_tools() -> List[Dict[str, Any]]:
    """Return all discovered MCP tools in HyperRelay tool schema format.

    Called by provider_dialects.get_hyperrelay_tools() to merge into the
    tool list sent to the LLM.
    """
    with _registry_lock:
        conns = list(_connections.values())

    tools = []
    for conn in conns:
        if conn.initialized:
            for t in conn.tools:
                tools.append(t.to_hyperrelay_tool())
    return tools


def get_mcp_tool_count() -> int:
    """Total number of MCP tools across all active connections."""
    with _registry_lock:
        return sum(len(c.tools) for c in _connections.values() if c.initialized)


def resolve_mcp_tool(namespaced_name: str) -> Optional[tuple]:
    """Resolve a namespaced tool name to (McpConnection, mcp_native_tool_name).

    Returns None if the tool isn't an MCP tool or the server isn't connected.
    """
    if not namespaced_name.startswith(TOOL_PREFIX + "_"):
        return None

    with _registry_lock:
        for conn in _connections.values():
            if not conn.initialized:
                continue
            for t in conn.tools:
                if t.namespaced_name == namespaced_name:
                    return (conn, t.name)
    return None


def call_mcp_tool(namespaced_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Route a tool call to the correct MCP server.

    Args:
        namespaced_name: The namespaced tool name (e.g. mcp_github_create_issue).
        arguments: Tool arguments dict.

    Returns:
        Dict with result content or error.
    """
    resolved = resolve_mcp_tool(namespaced_name)
    if not resolved:
        return {"error": f"MCP tool '{namespaced_name}' not found or server disconnected"}

    conn, native_name = resolved
    return conn.call_tool(native_name, arguments)


def format_mcp_result(result: Dict[str, Any]) -> str:
    """Convert MCP tool result to a plain string for the LLM.

    MCP results have a 'content' array of {type, text/data} items.
    The isError flag indicates tool-level failure (distinct from JSON-RPC errors).
    """
    if "error" in result:
        return f"Error: {result['error']}"

    is_error = result.get("isError", False)
    content = result.get("content", [])
    if not content:
        return "Tool error: no output returned." if is_error else "Tool executed successfully (no output)."

    parts = []
    for item in content:
        if isinstance(item, dict):
            if item.get("type") == "text":
                parts.append(item.get("text", ""))
            elif item.get("type") == "image":
                parts.append(f"[Image: {item.get('mimeType', 'image')}]")
            elif item.get("type") == "resource":
                uri = item.get("resource", {}).get("uri", "?")
                parts.append(f"[Resource: {uri}]")
            else:
                parts.append(json.dumps(item))
        elif isinstance(item, str):
            parts.append(item)
    return "\n".join(parts) if parts else "Tool executed successfully."


# ════════════════════════════════════════════════════════════════
# TEST UTILITIES
# ════════════════════════════════════════════════════════════════

def _reset_state():
    """Reset all state. For testing only."""
    global _connections
    with _registry_lock:
        for conn in _connections.values():
            conn.disconnect()
        _connections = {}
