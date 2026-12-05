"""
T9.0 Autopilot — External Watchdog Process
============================================
A lightweight, standalone process that monitors the HyperRelay server
and auto-recovers from crashes caused by autopilot code changes.

**Zero HyperRelay imports** — this file must never import anything from
the ``server/`` package.  It communicates only via HTTP health checks
and git CLI commands.

Usage:
    py watchdog.py                          # defaults
    py watchdog.py --url http://localhost:8080 --interval 10

Behaviour:
    1. Pings ``/api/health`` every *interval* seconds.
    2. After *max_failures* consecutive failures, checks if the active
       git branch starts with ``autopilot/``.
    3. If on an autopilot branch → ``git revert HEAD --no-edit`` then
       restart the server.
    4. If on any other branch → restart only (no revert).  GAP-6 safety.
    5. Logs every event to ``relay/autopilot/watchdog.log``.

Created: T9.0 Phase A.1 — 2026-03-21
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# ════════════════════════════════════════════════════════════════════════════
# Constants
# ════════════════════════════════════════════════════════════════════════════

_DEFAULT_URL = "http://localhost:8080"
_DEFAULT_HEALTH = "/api/health"
_DEFAULT_INTERVAL = 10  # seconds between pings
_DEFAULT_MAX_FAILURES = 3
_DEFAULT_LOG_DIR = "relay/autopilot"
_DEFAULT_LOG_FILE = "watchdog.log"
_HTTP_TIMEOUT = 5  # seconds per request

# ════════════════════════════════════════════════════════════════════════════
# Logging
# ════════════════════════════════════════════════════════════════════════════

_log_path: Path | None = None


def _init_log(log_dir: str) -> None:
    """Create the log directory and set the global log path."""
    global _log_path
    d = Path(log_dir)
    d.mkdir(parents=True, exist_ok=True)
    _log_path = d / _DEFAULT_LOG_FILE


def _log(level: str, message: str) -> None:
    """Write a structured log line to stdout and the log file."""
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"[{ts}] [{level}] {message}"
    print(line)
    if _log_path:
        try:
            with open(_log_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass  # Non-fatal — stdout still works


# ════════════════════════════════════════════════════════════════════════════
# Health Check
# ════════════════════════════════════════════════════════════════════════════


def _ping_health(url: str) -> bool:
    """Return True if the server responds 200 to the health endpoint."""
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            if resp.status == 200:
                return True
    except (urllib.error.URLError, OSError, Exception):
        pass
    return False


# ════════════════════════════════════════════════════════════════════════════
# Git Helpers (GAP-6: branch-aware revert)
# ════════════════════════════════════════════════════════════════════════════


def _git_current_branch(project_root: str) -> str | None:
    """Return the current git branch name, or None on error."""
    try:
        result = subprocess.run(
            ["git", "branch", "--show-current"],
            capture_output=True, text=True, cwd=project_root, timeout=10,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return None


def _git_revert_head(project_root: str) -> bool:
    """Revert HEAD on the current branch. Returns True on success."""
    try:
        result = subprocess.run(
            ["git", "revert", "HEAD", "--no-edit"],
            capture_output=True, text=True, cwd=project_root, timeout=30,
        )
        if result.returncode == 0:
            _log("REVERT", f"git revert HEAD succeeded: {result.stdout.strip()}")
            return True
        else:
            _log("ERROR", f"git revert HEAD failed: {result.stderr.strip()}")
    except Exception as e:
        _log("ERROR", f"git revert HEAD exception: {e}")
    return False


# ════════════════════════════════════════════════════════════════════════════
# Server Restart
# ════════════════════════════════════════════════════════════════════════════


def _find_python() -> str:
    """Find the Python executable, preferring the same one running this script."""
    return sys.executable or "py"


def _restart_server(project_root: str) -> None:
    """Kill lingering server processes on port 8080 and start a fresh one.

    Uses a targeted approach instead of the aggressive restart_server.bat
    (which would kill the watchdog itself since it's also Python).
    """
    _log("RESTART", "Killing any process on port 8080...")

    # Kill processes on port 8080 (Windows-specific)
    if sys.platform == "win32":
        try:
            result = subprocess.run(
                ["netstat", "-ano"],
                capture_output=True, text=True, timeout=10,
            )
            for line in result.stdout.splitlines():
                if ":8080" in line and "LISTENING" in line:
                    parts = line.split()
                    pid = parts[-1]
                    try:
                        pid_int = int(pid)
                        # Don't kill ourselves
                        if pid_int != os.getpid():
                            subprocess.run(
                                ["taskkill", "/PID", pid, "/F"],
                                capture_output=True, timeout=10,
                            )
                            _log("RESTART", f"Killed PID {pid} on port 8080")
                    except (ValueError, subprocess.SubprocessError):
                        pass
        except Exception as e:
            _log("WARN", f"Port cleanup failed: {e}")
    else:
        # Unix: fuser or lsof
        try:
            subprocess.run(
                ["fuser", "-k", "8080/tcp"],
                capture_output=True, timeout=10,
            )
        except Exception:
            pass

    # Wait for port release
    time.sleep(3)

    # Start server in background
    python = _find_python()
    server_py = os.path.join(project_root, "server.py")
    _log("RESTART", f"Starting server: {python} {server_py}")

    try:
        subprocess.Popen(
            [python, server_py],
            cwd=project_root,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP
            if sys.platform == "win32" else 0,
        )
        _log("RESTART", "Server process launched — waiting for health check...")
    except Exception as e:
        _log("ERROR", f"Failed to start server: {e}")


# ════════════════════════════════════════════════════════════════════════════
# Recovery Logic
# ════════════════════════════════════════════════════════════════════════════


def _recover(project_root: str) -> None:
    """Execute the crash-recovery sequence.

    1. Check current git branch.
    2. If on an autopilot/* branch → revert HEAD.
    3. Restart the server regardless.
    """
    branch = _git_current_branch(project_root)
    _log("RECOVER", f"Current branch: {branch or 'unknown'}")

    if branch and branch.startswith("autopilot/"):
        _log("RECOVER", f"On autopilot branch '{branch}' — reverting HEAD")
        _git_revert_head(project_root)
    else:
        _log("RECOVER", f"Not on autopilot branch — skipping revert (GAP-6)")

    _restart_server(project_root)


# ════════════════════════════════════════════════════════════════════════════
# Main Loop
# ════════════════════════════════════════════════════════════════════════════


def run(
    server_url: str = _DEFAULT_URL,
    health_path: str = _DEFAULT_HEALTH,
    interval: int = _DEFAULT_INTERVAL,
    max_failures: int = _DEFAULT_MAX_FAILURES,
    project_root: str | None = None,
) -> None:
    """Run the watchdog loop indefinitely."""
    if project_root is None:
        project_root = str(Path(__file__).resolve().parent)

    log_dir = os.path.join(project_root, _DEFAULT_LOG_DIR)
    _init_log(log_dir)

    health_url = f"{server_url.rstrip('/')}{health_path}"
    consecutive_failures = 0
    total_recoveries = 0

    _log("START", f"Watchdog started — target: {health_url}")
    _log("START", f"  interval={interval}s, max_failures={max_failures}")
    _log("START", f"  project_root={project_root}")

    while True:
        try:
            ok = _ping_health(health_url)

            if ok:
                if consecutive_failures > 0:
                    _log("OK", f"Server recovered after {consecutive_failures} failures")
                consecutive_failures = 0
            else:
                consecutive_failures += 1
                _log("FAIL", f"Health check failed ({consecutive_failures}/{max_failures})")

                if consecutive_failures >= max_failures:
                    total_recoveries += 1
                    _log("RECOVER", f"Threshold reached — initiating recovery #{total_recoveries}")
                    _recover(project_root)
                    consecutive_failures = 0

                    # Wait extra time for server to start
                    _log("WAIT", "Waiting 15s for server to initialize...")
                    time.sleep(15)

        except KeyboardInterrupt:
            _log("STOP", "Watchdog stopped by user (Ctrl+C)")
            break
        except Exception as e:
            _log("ERROR", f"Watchdog loop error: {e}")

        time.sleep(interval)


# ════════════════════════════════════════════════════════════════════════════
# CLI
# ════════════════════════════════════════════════════════════════════════════


def main() -> None:
    parser = argparse.ArgumentParser(
        description="T9.0 Autopilot Watchdog — monitors HyperRelay server health",
    )
    parser.add_argument("--url", default=_DEFAULT_URL, help="Server base URL")
    parser.add_argument("--health", default=_DEFAULT_HEALTH, help="Health endpoint path")
    parser.add_argument("--interval", type=int, default=_DEFAULT_INTERVAL, help="Seconds between pings")
    parser.add_argument("--max-failures", type=int, default=_DEFAULT_MAX_FAILURES, help="Failures before recovery")
    parser.add_argument("--project-root", default=None, help="Project root (default: script directory)")
    args = parser.parse_args()

    run(
        server_url=args.url,
        health_path=args.health,
        interval=args.interval,
        max_failures=args.max_failures,
        project_root=args.project_root,
    )


if __name__ == "__main__":
    main()
