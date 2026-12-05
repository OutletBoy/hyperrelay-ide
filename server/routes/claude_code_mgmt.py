"""
claude_code_mgmt.py — Claude Code provider management routes.
T10: CLI status check and login initiation for the claude_code provider.

GET  /api/claude-code/status  — Check if CLI is installed and authenticated.
POST /api/claude-code/login   — Spawn 'claude login', stream back the auth URL
                                (the PC only: another device gets 409, phonefolder).
"""

import json
import shutil
import subprocess
import threading
from pathlib import Path

from server.routes.project_folders import LOGIN_AT_PC_ONLY, from_this_pc


# ── Helpers ────────────────────────────────────────────────────────────────

def _send_json(handler, status: int, payload: dict) -> None:
    body = json.dumps(payload).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _find_cli() -> str | None:
    """Return path to the claude CLI binary, or None if not found."""
    # 1. System PATH
    system_claude = shutil.which("claude")
    if system_claude:
        return system_claude

    # 2. Bundled inside claude_agent_sdk package
    try:
        import claude_agent_sdk  # noqa: F401
        pkg_dir = Path(claude_agent_sdk.__file__).parent
        for candidate in (
            pkg_dir / "_bundled" / "claude.exe",
            pkg_dir / "_bundled" / "claude",
        ):
            if candidate.exists():
                return str(candidate)
    except Exception:
        pass

    return None


def _check_auth() -> bool:
    """
    Heuristic: look for the Claude credentials file the CLI writes on login.
    Returns True if credentials appear present (non-empty file found).
    """
    home = Path.home()
    candidates = [
        home / ".claude" / "credentials.json",
        home / ".claude" / ".credentials.json",
        home / "AppData" / "Roaming" / "Claude" / "credentials.json",
        home / ".config" / "claude" / "credentials.json",
    ]
    for path in candidates:
        try:
            if path.exists() and path.stat().st_size > 10:
                return True
        except Exception:
            pass
    return False


def _get_version(cli_path: str) -> str | None:
    """Run 'claude --version' and return the output string."""
    try:
        result = subprocess.run(
            [cli_path, "--version"],
            capture_output=True, text=True, timeout=5
        )
        return (result.stdout.strip() or result.stderr.strip()) or None
    except Exception:
        return None


# ── Route handlers ──────────────────────────────────────────────────────────

def handle_get(handler, path: str, query: dict) -> bool:
    if path != "/api/claude-code/status":
        return False

    cli_path = _find_cli()
    installed = cli_path is not None
    authenticated = _check_auth() if installed else False
    version = _get_version(cli_path) if installed else None

    payload = {
        "installed": installed,
        "authenticated": authenticated,
        "version": version,
        "cli_path": cli_path,
    }
    body = json.dumps(payload).encode()
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)
    return True


def handle_post(handler, path: str) -> bool:
    if path != "/api/claude-code/login":
        return False

    # `claude login` opens a browser on the PC it runs on, so only the person
    # at the PC may start it (phonefolder fix round 4; the reveal routes' wall).
    if not from_this_pc(handler):
        _send_json(handler, 409, {"error": LOGIN_AT_PC_ONLY, "pc_only": True})
        return True

    cli_path = _find_cli()
    if not cli_path:
        body = json.dumps({
            "error": (
                "Claude Code CLI not found. "
                "Download from https://claude.ai/code, then run 'claude login' in your terminal."
            )
        }).encode()
        handler.send_response(404)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return True

    # Spawn 'claude login' and capture the auth URL it prints before waiting.
    lines: list[str] = []
    error: list[str] = []

    try:
        proc = subprocess.Popen(
            [cli_path, "login"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

        def _read():
            try:
                for line in proc.stdout:
                    lines.append(line.rstrip())
                    if len(lines) >= 15:
                        break
            except Exception as exc:
                error.append(str(exc))

        t = threading.Thread(target=_read, daemon=True)
        t.start()
        t.join(timeout=8)
        # Leave proc running — it waits for OAuth callback in the background.

    except Exception as exc:
        body = json.dumps({"error": str(exc)}).encode()
        handler.send_response(500)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return True

    output = "\n".join(lines)
    payload = {
        "output": output,
        "message": (
            "Login started. Open the URL printed above in your browser to authenticate. "
            "Click 'Check Status' after completing the OAuth flow."
        ),
    }
    body = json.dumps(payload).encode()
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)
    return True
