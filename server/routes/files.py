"""
T7.2 Route Handlers — File Operations

Handles: /api/files/list, /api/files/meta, /api/files/read, /api/files/write,
         /api/files/apply, /api/files/patch, /api/files/delete, /api/files/reveal,
         /api/files/create, /api/files/rename, /api/tools/search

The explorer's delete, delete-info, copy (paste) and root routes live in
server/routes/files_explorer.py; this module hands those paths to it.
"""

import json
import os
import shutil
import subprocess
import sys
import urllib.parse

from server.pathguard import is_root, is_within_lexical
from server.routes import files_explorer, project_folders
from server.routes.files_explorer import post_files_delete as _post_files_delete  # noqa: F401 (older callers)
from server.routes.files_explorer import post_files_reveal as _post_files_reveal  # noqa: F401 (moved)
from server.engine_rebuild import ide_write_ledger  # shellrecord: IDE writes are not a command's
from server.routes.shared_state import state
from server.routes.handler_utils import (
    read_json_body,
    send_json_response,
    send_json_error,
)


# ═══════════════════════════════════════════════════════════════════
# GET handlers
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for file endpoints.
    Returns True if handled, False to fall through."""

    if path == '/api/files/list':
        return _get_files_list(handler)
    elif files_explorer.handle_get(handler, path, query):
        return True
    elif path.startswith('/api/files/meta'):
        return _get_files_meta(handler, query)
    elif path.startswith('/api/files/read'):
        return _get_files_read(handler, query)
    elif path.startswith('/api/tools/search'):
        return _get_tools_search(handler, query)

    return False


# ═══════════════════════════════════════════════════════════════════
# POST handlers
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST /api/files/*; True if handled. A stale page's write is refused first (phonefolder)."""
    if project_folders.refused_stale_write(handler, path):
        return True
    if path == '/api/files/write':
        return _post_files_write(handler)
    elif path == '/api/files/apply':
        return _post_files_apply(handler)
    elif path == '/api/files/patch':
        return _post_files_patch(handler)
    elif files_explorer.handle_post(handler, path):
        return True
    elif path == '/api/files/reveal':
        return _post_files_reveal(handler)
    elif path == '/api/files/create':
        return _post_files_create(handler)
    elif path == '/api/files/rename':
        return _post_files_rename(handler)

    return False


# ═══════════════════════════════════════════════════════════════════
# GET: /api/files/list
# ═══════════════════════════════════════════════════════════════════

def list_project_files(project_root):
    """List files under project_root as a flat array of forward-slash relative
    paths (with trailing-slash markers for otherwise-empty directories).

    Resilient to individual paths that cannot be expressed relative to the root:
    a Windows reserved device name (nul/con/aux/prn/com#/lpt#) resolves to a
    different mount (e.g. \\.\nul), so os.path.relpath raises ValueError on it.
    One such bad entry must NOT abort the whole listing -- it is skipped, and the
    rest of the tree is returned intact.
    """
    # Phase 34.5: Asset Browsing - Blacklist folders, allow ALL file types
    BLACKLIST_DIRS = {'.git', '__pycache__', 'node_modules', '.venv', 'venv',
                      '.hyperrelay', '.pinpals', 'dist', 'build', '.idea', '.vscode'}

    file_list = []
    for root, dirs, files in os.walk(project_root):
        # Filter out blacklisted directories (in-place modification)
        dirs[:] = [d for d in dirs if d not in BLACKLIST_DIRS and not d.startswith('.')]

        visible_files = [
            filename for filename in files
            if not filename.startswith('.') and filename not in ('package-lock.json', 'yarn.lock', 'pnpm-lock.yaml')
        ]

        # Include directories that have no visible files of their own.
        # This keeps folders that only contain hidden anchors like `.keep`
        # visible in the explorer while still suppressing the hidden files.
        if not visible_files and root != project_root:
            try:
                rel_path = os.path.relpath(root, project_root)
            except ValueError:
                continue
            if rel_path != '.':
                file_list.append(rel_path.replace('\\', '/') + '/')

        for filename in visible_files:
            # Allow EVERYTHING else (images, PDFs, code, etc.)
            full_path = os.path.join(root, filename)
            try:
                rel_path = os.path.relpath(full_path, project_root)
            except ValueError:
                # Reserved device name / cross-mount path: cannot be made
                # relative to project_root. Skip it instead of 500-ing the
                # entire file tree.
                continue
            file_list.append(rel_path.replace('\\', '/'))

    return file_list


def _get_files_list(handler):
    """@ Reference System: List files in project directory."""
    try:
        file_list = list_project_files(state.get_active_project_root())
        send_json_response(handler, file_list)
    except Exception as e:
        print(f"Error listing files: {e}")
        send_json_error(handler, str(e))

    return True


# ═══════════════════════════════════════════════════════════════════
# GET: /api/files/meta
# ═══════════════════════════════════════════════════════════════════

def _get_files_meta(handler, query):
    """Batch file metadata endpoint for live editor synchronization."""
    try:
        if not query:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(handler.path).query)
        file_paths = query.get('path', [])

        if not file_paths:
            send_json_error(handler, "Missing 'path' parameter(s)", status=400)
            return True

        project_root = state.get_active_project_root()
        meta_list = []

        for raw_path in file_paths:
            file_path = str(raw_path or '').strip()
            if not file_path:
                continue

            full_path = os.path.abspath(os.path.join(project_root, file_path))
            normalized_rel = file_path.replace('\\', '/')

            if not state.is_safe_path(project_root, full_path):
                meta_list.append({
                    "path": normalized_rel,
                    "exists": False,
                    "error": "access_denied"
                })
                continue

            if not os.path.exists(full_path) or not os.path.isfile(full_path):
                meta_list.append({
                    "path": normalized_rel,
                    "exists": False
                })
                continue

            stat_result = os.stat(full_path)
            mtime_ns = int(getattr(stat_result, 'st_mtime_ns',
                                   int(stat_result.st_mtime * 1_000_000_000)))
            meta_list.append({
                "path": normalized_rel,
                "exists": True,
                "size": int(stat_result.st_size),
                "mtime_ns": mtime_ns,
            })

        # Send with Cache-Control: no-store
        payload = json.dumps({"files": meta_list}).encode("utf-8")
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.send_header('Cache-Control', 'no-store')
        handler.end_headers()
        handler.wfile.write(payload)
    except Exception as e:
        print(f"Error reading file metadata: {e}")
        send_json_error(handler, str(e))

    return True


# ═══════════════════════════════════════════════════════════════════
# GET: /api/files/read
# ═══════════════════════════════════════════════════════════════════

def _get_files_read(handler, query):
    """@ Reference System: Read a specific file's contents."""
    try:
        if not query:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(handler.path).query)
        file_path = query.get('path', [None])[0]

        if not file_path:
            send_json_error(handler, "Missing 'path' parameter", status=400)
            return True

        project_root = state.get_active_project_root()
        full_path = os.path.abspath(os.path.join(project_root, file_path))

        # Security check: the path, links resolved, must be inside the project
        if not state.is_safe_path(project_root, full_path):
            send_json_error(handler, "Access denied: Path outside project", status=403)
            return True

        if not os.path.exists(full_path) or not os.path.isfile(full_path):
            send_json_error(handler, "File not found", status=404)
            return True

        # Read file contents
        with state.file_lock_manager.lock(full_path):
            with open(full_path, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()
            stat_result = os.stat(full_path)
            mtime_ns = int(getattr(stat_result, 'st_mtime_ns',
                                   int(stat_result.st_mtime * 1_000_000_000)))

        send_json_response(handler, {
            "path": file_path,
            "content": content,
            "size": int(stat_result.st_size),
            "mtime_ns": mtime_ns,
        })
    except Exception as e:
        print(f"Error reading file: {e}")
        send_json_error(handler, str(e))

    return True


# ═══════════════════════════════════════════════════════════════════
# GET: /api/tools/search
# ═══════════════════════════════════════════════════════════════════

def _get_tools_search(handler, query):
    """Web Search API endpoint for frontend tool execution."""
    try:
        if not query:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(handler.path).query)
        search_query = query.get('q', [None])[0]

        if not search_query:
            send_json_error(handler, "Missing 'q' parameter", status=400)
            return True

        print(f"🔍 [API] Web search requested: '{search_query}'")

        # Check if search is enabled
        tools_config = {}
        config_path = os.path.join(state.relay_dir, 'config.json')
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8-sig') as f:
                config = json.load(f)
                tools_config = config.get('tools', {})

        if not tools_config.get('web_search_enabled', True):
            send_json_error(handler, "Web search is disabled in settings", status=403)
            return True

        # Perform the search
        search_engine = state.get_search_engine()
        search_results = search_engine.perform_search(search_query)
        print(f"🌐 [API] Search results: {len(search_results)} chars")

        send_json_response(handler, {
            "query": search_query,
            "results": search_results,
            "success": True
        })

    except Exception as e:
        print(f"❌ [API] Search error: {e}")
        send_json_error(handler, str(e))

    return True


# ═══════════════════════════════════════════════════════════════════
# POST: /api/files/write
# ═══════════════════════════════════════════════════════════════════

def _post_files_write(handler):
    """File Write System: Allow AIs to propose file changes."""
    content_length = int(handler.headers['Content-Length'])
    post_data = handler.rfile.read(content_length)
    try:
        data = json.loads(post_data.decode('utf-8'))
        filename = data.get('filename')
        content = data.get('content')
        message_id = data.get('message_id')  # Phase 6: Time Travel

        if not filename or content is None:
            send_json_error(handler, "Missing filename or content", status=400)
            return True

        project_root = state.get_active_project_root()
        full_path = os.path.join(project_root, filename)

        # Security Check - CRITICAL!
        if not state.is_safe_path(project_root, full_path):
            send_json_error(handler, "Access denied - path outside project", status=403)
            return True

        # Create parent directories if they don't exist
        parent_dir = os.path.dirname(full_path)
        if parent_dir and not os.path.exists(parent_dir):
            os.makedirs(parent_dir, exist_ok=True)

        # === PHASE 6 UPGRADED: TIME TRAVEL CHECKPOINT (Reverse Patching) ===
        print(f"[DEBUG CHECKPOINT] /api/files/write message_id: '{message_id}'")
        if message_id:
            print(f"[DEBUG CHECKPOINT] Creating checkpoint for message: {message_id[:16]}...")
            checkpoint_manager = state.get_checkpoint_manager(project_root)
            # Create efficient reverse patch checkpoint BEFORE writing
            checkpoint_manager.create_checkpoint(message_id, [(filename, content)])
        else:
            print(f"⚠️ [CHECKPOINT] No message_id provided - checkpoint NOT created for {filename}")
        # === END CHECKPOINT HOOK ===

        # Write the file
        with state.file_lock_manager.lock(full_path), ide_write_ledger.writing(full_path):
            with open(full_path, 'w', encoding='utf-8') as f:
                f.write(content)

        stat_result = os.stat(full_path)
        mtime_ns = int(getattr(stat_result, 'st_mtime_ns',
                               int(stat_result.st_mtime * 1_000_000_000)))
        size_bytes = int(stat_result.st_size)

        print(f"💾 Saved file: {filename}")

        # === EPISODIC MEMORY HOOK ===
        if state.memory_available and state.session_memory:
            state.session_memory.add_edit_event(
                filename=filename,
                cwd=state.active_terminal_cwd
            )
        # === END MEMORY HOOK ===

        # PHASE 2.1: Single JSON Response Guard - write + flush + return
        response_json = json.dumps({
            "message": "File saved successfully",
            "path": filename,
            "size": size_bytes,
            "mtime_ns": mtime_ns,
        })
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(response_json.encode('utf-8'))
        handler.wfile.flush()

    except Exception as e:
        print(f"Error writing file: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        error_json = json.dumps({"error": str(e)})
        handler.wfile.write(error_json.encode('utf-8'))
        handler.wfile.flush()

    return True


# ═══════════════════════════════════════════════════════════════════
# POST: /api/files/apply
# ═══════════════════════════════════════════════════════════════════

def _post_files_apply(handler):
    """Phase 21: Code Block Actions — Apply code to file."""
    content_length = int(handler.headers['Content-Length'])
    post_data = handler.rfile.read(content_length)
    try:
        data = json.loads(post_data.decode('utf-8'))
        filepath = data.get('filepath', '').strip()
        content = data.get('content')
        mode = data.get('mode', 'replace').strip().lower()

        if not filepath:
            send_json_error(handler, "Missing filepath", status=400)
            return True

        if content is None:
            send_json_error(handler, "Missing content", status=400)
            return True

        if mode not in ('replace', 'append'):
            send_json_error(handler, f"Unknown mode: {mode}. Use 'replace' or 'append'", status=400)
            return True

        # Security: resolve path and enforce project root boundary
        project_root = state.get_active_project_root()
        filepath_normalized = filepath.replace('\\', '/')
        full_path = os.path.normpath(os.path.join(project_root, filepath_normalized))

        if not state.is_safe_path(project_root, full_path):
            send_json_error(handler, "Access denied — path outside project root", status=403)
            return True

        # Create parent directories if needed
        parent_dir = os.path.dirname(full_path)
        if parent_dir and not os.path.exists(parent_dir):
            os.makedirs(parent_dir, exist_ok=True)

        # Atomic write: tmp file + os.replace
        tmp_path = full_path + '.tmp'
        try:
            with state.file_lock_manager.lock(full_path):
                if mode == 'append' and os.path.exists(full_path):
                    with open(full_path, 'r', encoding='utf-8') as f:
                        existing = f.read()
                    final_content = existing + content
                else:
                    final_content = content

                with open(tmp_path, 'w', encoding='utf-8') as f:
                    f.write(final_content)
                ide_write_ledger.replace(tmp_path, full_path)
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

        lines_written = content.count('\n') + (1 if content and not content.endswith('\n') else 0)
        print(f"📎 [Phase 21] Applied code to {filepath} ({lines_written} lines, mode={mode})")

        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({
            "ok": True,
            "filepath": full_path,
            "lines_written": lines_written
        }).encode('utf-8'))
        handler.wfile.flush()

    except Exception as e:
        print(f"❌ [Phase 21] Apply error: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"ok": False, "error": str(e)}).encode('utf-8'))
        handler.wfile.flush()

    return True


# ═══════════════════════════════════════════════════════════════════
# POST: /api/files/patch
# ═══════════════════════════════════════════════════════════════════

def _post_files_patch(handler):
    """Atomic Diff System: Surgical patching instead of full file rewrites."""
    content_length = int(handler.headers['Content-Length'])
    post_data = handler.rfile.read(content_length)
    try:
        data = json.loads(post_data.decode('utf-8'))
        file_path = data.get('path')
        search_block = data.get('search')
        replace_block = data.get('replace')
        replace_all = data.get('replace_all', False)
        message_id = data.get('message_id')  # Phase 6: Time Travel

        if not file_path:
            send_json_error(handler, "Missing 'path' field", status=400)
            return True

        if search_block is None or replace_block is None:
            send_json_error(handler, "Missing 'search' or 'replace' field", status=400)
            return True

        project_root = state.get_active_project_root()
        full_path = os.path.join(project_root, file_path)

        # Security Check - CRITICAL!
        if not state.is_safe_path(project_root, full_path):
            send_json_error(handler, "Access denied - path outside project", status=403)
            return True

        # Check file exists
        if not os.path.exists(full_path):
            send_json_error(handler, f"File not found: {file_path}", status=404)
            return True

        # Read current content
        with open(full_path, 'r', encoding='utf-8-sig') as f:
            original_content = f.read()

        # Apply patch
        PatchEngine = state.patch_engine
        try:
            new_content, replacements = PatchEngine.apply_patch(
                original_content,
                search_block,
                replace_block,
                replace_all=replace_all
            )
        except ValueError as patch_error:
            send_json_error(handler, str(patch_error), status=400)
            return True

        # === PHASE 6 UPGRADED: TIME TRAVEL CHECKPOINT (Reverse Patching) ===
        print(f"[DEBUG CHECKPOINT] message_id from request: '{message_id}'")
        try:
            if message_id:
                print(f"[DEBUG CHECKPOINT] Creating checkpoint for message: {message_id[:16]}...")
                checkpoint_manager = state.get_checkpoint_manager(project_root)
                checkpoint_manager.create_checkpoint(message_id, [(file_path, new_content)])
            else:
                print(f"⚠️ [CHECKPOINT] No message_id provided - checkpoint NOT created for {file_path}")
        except Exception as cp_error:
            print(f"⚠️ [CHECKPOINT] Failed to create checkpoint (non-fatal): {cp_error}")
        # === END CHECKPOINT HOOK ===

        # Write patched content (ATOMIC PROTOCOL PHASE 5.0.1)
        temp_path = full_path + '.tmp'
        try:
            with open(temp_path, 'w', encoding='utf-8') as f:
                f.write(new_content)
                f.flush()
                os.fsync(f.fileno())

            ide_write_ledger.replace(temp_path, full_path)
            print(f"🔧 [Patch] Applied {replacements} patch(es) to: {file_path} (Atomic Write)")

        except Exception as write_error:
            print(f"❌ [Patch] Atomic Write Failed: {write_error}")
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass
            raise write_error

        # === EPISODIC MEMORY HOOK ===
        try:
            if state.memory_available and state.session_memory:
                state.session_memory.add_edit_event(
                    filename=f"{file_path} (patched)",
                    cwd=state.active_terminal_cwd
                )
        except Exception as mem_error:
            print(f"⚠️ [MEMORY] Failed to record event (non-fatal): {mem_error}")
        # === END MEMORY HOOK ===

        # PHASE 1.1: Atomic Flush Guard
        response_json = json.dumps({
            "status": "success",
            "path": file_path,
            "replacements": replacements,
            "new_size": len(new_content)
        })
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(response_json.encode('utf-8'))
        handler.wfile.flush()

    except Exception as e:
        # PHASE 5.0.1: GLOBAL CRASH GUARD
        import traceback
        error_trace = traceback.format_exc(limit=2)
        print(f"❌ [Patch] CRITICAL HANDLER ERROR: {e}\n{error_trace}")

        try:
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({
                "status": "error",
                "message": f"Server Logic Error: {str(e)}",
                "traceback": error_trace
            }).encode('utf-8'))
        except Exception:
            print("Could not send JSON error response (headers likely already sent)")
        print(f"Error applying patch: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        error_json = json.dumps({"status": "error", "message": str(e)})
        handler.wfile.write(error_json.encode('utf-8'))
        handler.wfile.flush()

    return True


# ═══════════════════════════════════════════════════════════════════
# POST: /api/files/create
# ═══════════════════════════════════════════════════════════════════

def _post_files_create(handler):
    """Create file or folder."""
    try:
        content_length = int(handler.headers['Content-Length'])
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))

        file_path = data.get('path', '')
        is_folder = data.get('is_folder', False)

        if not file_path:
            send_json_error(handler, "No path provided", status=400)
            return True

        project_root = state.get_active_project_root()
        full_path = os.path.join(project_root, file_path)

        # Security check
        if not state.is_safe_path(project_root, full_path):
            send_json_error(handler, "Access denied: Cannot create outside project", status=403)
            return True

        # Never over an existing file or folder: the explorer shows the clash
        # where the name is being typed.
        if os.path.lexists(full_path):
            send_json_response(handler, {
                "ok": False,
                "error": f"A file or folder named '{os.path.basename(full_path)}' already exists here.",
                "code": "exists",
            }, status=409)
            return True

        if is_folder:
            os.makedirs(full_path)
            print(f"📁 Created folder: {file_path}")
        else:
            os.makedirs(os.path.dirname(full_path), exist_ok=True)
            ide_write_ledger.note_tree(full_path)
            with open(full_path, 'x', encoding='utf-8') as f:
                f.write('')
            ide_write_ledger.note_tree_done(full_path)
            print(f"📄 Created file: {file_path}")

        send_json_response(handler, {"status": "created", "path": file_path, "is_folder": is_folder})

    except Exception as e:
        print(f"Error creating file/folder: {e}")
        send_json_error(handler, str(e))

    return True


# ═══════════════════════════════════════════════════════════════════
# POST: /api/files/rename
# ═══════════════════════════════════════════════════════════════════

def _post_files_rename(handler):
    """Rename file or folder."""
    try:
        content_length = int(handler.headers['Content-Length'])
        post_data = handler.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))

        old_path = data.get('old_path', '')
        new_path = data.get('new_path', '')

        if not old_path or not new_path:
            send_json_error(handler, "Both old_path and new_path are required", status=400)
            return True

        project_root = state.get_active_project_root()
        full_old_path = os.path.join(project_root, old_path)
        full_new_path = os.path.join(project_root, new_path)

        # Security check for both paths
        if not state.is_safe_path(project_root, full_old_path) or \
           not state.is_safe_path(project_root, full_new_path):
            send_json_error(handler, "Access denied: Cannot rename outside project", status=403)
            return True

        if is_root(project_root, full_old_path) or is_root(project_root, full_new_path):
            send_json_error(handler, "Access denied: Cannot rename the project folder itself", status=403)
            return True

        if not os.path.exists(full_old_path):
            send_json_error(handler, "Source file/folder not found", status=404)
            return True

        # A rename or move never replaces what is already there. Changing only
        # the letter case of a name is the same item, and is allowed.
        same_item = (os.path.normcase(os.path.realpath(full_old_path))
                     == os.path.normcase(os.path.realpath(full_new_path)))
        if os.path.lexists(full_new_path) and not same_item:
            send_json_response(handler, {
                "ok": False,
                "error": f"A file or folder named '{os.path.basename(full_new_path)}' already exists there.",
                "code": "exists",
            }, status=409)
            return True
        if os.path.isdir(full_old_path) and not same_item and                 is_within_lexical(full_old_path, full_new_path):
            send_json_error(handler, "A folder cannot be moved into itself.", status=400)
            return True

        os.makedirs(os.path.dirname(full_new_path), exist_ok=True)
        ide_write_ledger.note_tree(full_old_path, full_new_path)
        shutil.move(full_old_path, full_new_path)
        ide_write_ledger.note_tree_done(full_new_path)   # its files, as the IDE left them
        print(f"✏️ Renamed: {old_path} -> {new_path}")

        send_json_response(handler, {
            "status": "renamed",
            "old_path": old_path,
            "new_path": new_path
        })

    except Exception as e:
        print(f"Error renaming: {e}")
        send_json_error(handler, str(e))

    return True
