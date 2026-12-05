"""
T7.2 Route Handlers — Terminal

Handles: /api/terminal

Sticky Shell command execution with safety checks and episodic memory hooks.
1 POST endpoint
"""

import json
import os
import subprocess
import platform

from server.engine_rebuild.timeout_config import resolve_timeout
from server.routes.shared_state import state

# The ceiling is the USER'S. Its shipped default (180s -- LA-directed 2026-07-26,
# the 3-minute tool floor) lives in timeout_config's registry.
#
# This is a ROUTE, not a tool, and that is exactly why it was missed: the first
# census swept `tools/` and stopped, so the terminal panel -- the surface the
# user drives BY HAND -- kept a 60-second ceiling after every tool had been
# raised. The tripwire that now walks the whole tree exists because of this file.
#
# Resolved ONCE per request into a local, then used for both the subprocess call
# and the message the user reads. That pairing is deliberate: the literal 60 and
# the words "60 seconds" once lived in different branches and were free to
# disagree the moment either moved.


# ═══════════════════════════════════════════════════════════════════
# POST handler
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for terminal endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/terminal':
        return _post_terminal(handler)
    return False


def _post_terminal(handler):
    """Execute terminal commands with safety checks (Human-in-the-Loop).
    Sticky Shell: Maintains persistent working directory across commands."""
    # Resolved before the try so the timeout branch below can name the same value
    # the subprocess was actually given. None means the user chose no limit.
    timeout_sec = resolve_timeout("terminal")
    try:
        content_length = int(handler.headers['Content-Length'])
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))

        command = data.get('command', '').strip()

        if not command:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "No command provided", "cwd": state.active_terminal_cwd}).encode('utf-8'))
            return True

        # SECURITY: Blacklist dangerous commands
        blacklist = ['rm -rf /', 'del /s /q c:', 'format', 'mkfs', ':(){:|:&};:', 'dd if=']
        for bad in blacklist:
            if bad.lower() in command.lower():
                handler.send_response(403)
                handler.send_header('Content-type', 'application/json')
                handler.end_headers()
                handler.wfile.write(json.dumps({"error": "Command blocked for safety", "status": "blocked", "cwd": state.active_terminal_cwd}).encode('utf-8'))
                return True

        # ========== STICKY SHELL: Handle 'cd' commands ==========
        cmd_lower = command.lower().strip()
        if cmd_lower == 'cd' or cmd_lower.startswith('cd ') or cmd_lower.startswith('cd\t'):
            if cmd_lower == 'cd':
                target_path = state.project_root
            else:
                target_path = command[2:].strip().strip('"').strip("'")

            if target_path == '~' or target_path == '':
                target_path = state.project_root
            elif target_path == '-':
                target_path = state.project_root

            if os.path.isabs(target_path):
                new_path = os.path.normpath(target_path)
            else:
                new_path = os.path.normpath(os.path.join(state.active_terminal_cwd, target_path))

            if not state.is_safe_path(state.project_root, new_path):
                handler.send_response(403)
                handler.send_header('Content-type', 'application/json')
                handler.end_headers()
                handler.wfile.write(json.dumps({
                    "output": f"❌ Error: Access denied - cannot navigate outside project root",
                    "status": "error",
                    "cwd": state.active_terminal_cwd
                }).encode('utf-8'))
                return True

            if os.path.isdir(new_path):
                state.active_terminal_cwd = new_path
                try:
                    rel_path = os.path.relpath(new_path, state.project_root)
                    display_path = '(project root)' if rel_path == '.' else rel_path
                except ValueError:
                    display_path = new_path

                print(f"[Terminal] Changed directory to: {new_path}")
                handler.send_response(200)
                handler.send_header('Content-type', 'application/json')
                handler.end_headers()
                handler.wfile.write(json.dumps({
                    "output": f"📂 Changed directory to: {display_path}",
                    "status": "success",
                    "return_code": 0,
                    "cwd": state.active_terminal_cwd
                }).encode('utf-8'))
            else:
                handler.send_response(200)
                handler.send_header('Content-type', 'application/json')
                handler.end_headers()
                handler.wfile.write(json.dumps({
                    "output": f"❌ Error: Directory not found: {target_path}",
                    "status": "error",
                    "return_code": 1,
                    "cwd": state.active_terminal_cwd
                }).encode('utf-8'))
            return True
        # ========== END STICKY SHELL CD HANDLING ==========

        print(f"[Terminal] Executing in {state.active_terminal_cwd}: {command}")

        # ========== WINDOWS COMPATIBILITY ==========
        if platform.system() == 'Windows':
            if command.strip().lower().startswith('mkdir -p '):
                original_command = command
                command = command.replace('mkdir -p ', 'mkdir ', 1)
                command = command.replace('mkdir -p\t', 'mkdir\t', 1)
                print(f"[Phase 29] Windows compat: '{original_command}' → '{command}'")
        # ========== END WINDOWS COMPATIBILITY ==========

        result = subprocess.run(
            command,
            shell=True,
            cwd=state.active_terminal_cwd,
            capture_output=True,
            text=True,
            timeout=timeout_sec
        )

        output = result.stdout if result.stdout else result.stderr
        status = "success" if result.returncode == 0 else "error"

        # === EPISODIC MEMORY HOOK ===
        if state.memory_available and state.session_memory:
            state.session_memory.add_terminal_event(
                cmd=command,
                output=output or "",
                exit_code=result.returncode,
                cwd=state.active_terminal_cwd
            )
            print(f"[Memory] Captured command: {command} (Exit {result.returncode})")
        else:
            print(f"[Memory] NOT captured - MEMORY_AVAILABLE={state.memory_available}, session_memory={state.session_memory}")
        # === END MEMORY HOOK ===

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "output": output or "Command executed with no output.",
            "status": status,
            "return_code": result.returncode,
            "cwd": state.active_terminal_cwd
        }).encode('utf-8'))

    except subprocess.TimeoutExpired:
        handler.send_response(408)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": f"Command timed out after {timeout_sec} seconds", "status": "timeout", "cwd": state.active_terminal_cwd}).encode('utf-8'))
    except Exception as e:
        print(f"Error executing terminal command: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e), "status": "error", "cwd": state.active_terminal_cwd}).encode('utf-8'))
    return True
