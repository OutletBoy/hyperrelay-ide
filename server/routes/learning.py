"""
T7.2 Route Handlers — Learning Store, Soul, Memories

Handles: /api/learning, /api/learning/audit, /api/learning/rollback,
         /api/soul, /api/soul/audit, /api/soul/rollback,
         /api/memories, /api/memories/audit, /api/memories/undo

6 GET + 6 POST = 12 endpoints
"""

import json
import os

from server.routes.shared_state import state


# ═══════════════════════════════════════════════════════════════════
# GET handlers
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for learning/soul/memories endpoints.
    Returns True if handled, False to fall through."""
    # Memories
    if path == '/api/memories':
        return _get_memories(handler)
    elif path == '/api/memories/audit':
        return _get_memories_audit(handler)
    # Soul
    elif path == '/api/soul':
        return _get_soul(handler)
    elif path == '/api/soul/audit':
        return _get_soul_audit(handler)
    # Learning
    elif path == '/api/learning':
        return _get_learning(handler)
    elif path == '/api/learning/audit':
        return _get_learning_audit(handler)
    return False


def _get_memories(handler):
    """GET /api/memories — Load governed memories for the active project."""
    try:
        from server.engine.persistent_memory import (
            load_or_init_memories, resolve_audit_path,
        )

        project_root = state.get_active_project_root()
        project_id = state.get_project_id(project_root)

        data, storage_path, location_type = load_or_init_memories(
            project_root=project_root,
            relay_dir=state.relay_dir,
            project_id=project_id,
        )

        audit_path = resolve_audit_path(project_root)

        response_json = json.dumps({
            "ok": True,
            "project_id": project_id,
            "storage_path": storage_path,
            "storage_type": location_type,
            "memories": data,
            "audit_available": os.path.isfile(audit_path),
        })
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.send_header('Content-Length', str(len(response_json.encode('utf-8'))))
        handler.end_headers()
        handler.wfile.write(response_json.encode('utf-8'))
    except Exception as e:
        print(f"❌ [Phase 17] GET /api/memories error: {e}")
        import traceback
        traceback.print_exc()
        _send_error_with_length(handler, str(e))
    return True


def _get_memories_audit(handler):
    """GET /api/memories/audit — Load recent audit entries."""
    try:
        from server.engine.persistent_memory import (
            resolve_audit_path, load_audit_entries,
        )

        project_root = state.get_active_project_root()
        audit_path = resolve_audit_path(project_root)
        entries = load_audit_entries(audit_path, limit=50)

        response_json = json.dumps({
            "ok": True,
            "entries": entries,
            "total_entries": len(entries),
            "showing": min(50, len(entries)),
        })
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.send_header('Content-Length', str(len(response_json.encode('utf-8'))))
        handler.end_headers()
        handler.wfile.write(response_json.encode('utf-8'))
    except Exception as e:
        print(f"❌ [Phase 17] GET /api/memories/audit error: {e}")
        import traceback
        traceback.print_exc()
        _send_error_with_length(handler, str(e))
    return True


def _get_soul(handler):
    """GET /api/soul — Load soul.json + hash for the active project."""
    try:
        from server.engine.soul import SoulLoader

        project_root = state.get_active_project_root()
        loader = SoulLoader(project_root)
        soul_data = loader.load()
        content_hash = loader.compute_hash()

        response_json = json.dumps({
            "ok": True,
            "soul": soul_data,
            "hash": content_hash,
            "storage_path": str(loader.soul_path),
        })
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.send_header('Content-Length', str(len(response_json.encode('utf-8'))))
        handler.end_headers()
        handler.wfile.write(response_json.encode('utf-8'))
    except Exception as e:
        print(f"❌ [Phase 18] GET /api/soul error: {e}")
        import traceback
        traceback.print_exc()
        _send_error_with_length(handler, str(e))
    return True


def _get_soul_audit(handler):
    """GET /api/soul/audit — Load recent SOUL audit entries."""
    try:
        from server.engine.soul_audit import load_soul_audit_entries

        project_root = state.get_active_project_root()
        entries = load_soul_audit_entries(project_root, limit=50)

        response_json = json.dumps({
            "ok": True,
            "entries": entries,
            "count": len(entries),
        })
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.send_header('Content-Length', str(len(response_json.encode('utf-8'))))
        handler.end_headers()
        handler.wfile.write(response_json.encode('utf-8'))
    except Exception as e:
        print(f"❌ [Phase 18] GET /api/soul/audit error: {e}")
        import traceback
        traceback.print_exc()
        _send_error_with_length(handler, str(e))
    return True


def _get_learning(handler):
    """GET /api/learning — Load learning store for the active project."""
    try:
        from server.engine.learning_store import (
            load_or_init_learning, resolve_learning_audit_path,
        )

        project_root = state.get_active_project_root()
        project_id = state.get_project_id(project_root)

        data, storage_path, location_type = load_or_init_learning(
            project_root=project_root,
            relay_dir=state.relay_dir,
            project_id=project_id,
        )

        audit_path = resolve_learning_audit_path(project_root)

        response_json = json.dumps({
            "ok": True,
            "project_id": project_id,
            "storage_path": storage_path,
            "storage_type": location_type,
            "learning": data,
            "version": data.get("version", 1),
            "audit_available": os.path.isfile(audit_path),
        })
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.send_header('Content-Length', str(len(response_json.encode('utf-8'))))
        handler.end_headers()
        handler.wfile.write(response_json.encode('utf-8'))
    except Exception as e:
        print(f"❌ [Phase 19] GET /api/learning error: {e}")
        import traceback
        traceback.print_exc()
        _send_error_with_length(handler, str(e))
    return True


def _get_learning_audit(handler):
    """GET /api/learning/audit — Load recent learning audit entries."""
    try:
        from server.engine.learning_store import (
            resolve_learning_audit_path, load_audit_entries,
        )

        project_root = state.get_active_project_root()
        audit_path = resolve_learning_audit_path(project_root)
        entries = load_audit_entries(audit_path, limit=50)

        response_json = json.dumps({
            "ok": True,
            "entries": entries,
        })
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.send_header('Content-Length', str(len(response_json.encode('utf-8'))))
        handler.end_headers()
        handler.wfile.write(response_json.encode('utf-8'))
    except Exception as e:
        print(f"❌ [Phase 19] GET /api/learning/audit error: {e}")
        import traceback
        traceback.print_exc()
        _send_error_with_length(handler, str(e))
    return True


# ═══════════════════════════════════════════════════════════════════
# POST handlers
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for learning/soul/memories endpoints.
    Returns True if handled, False to fall through."""
    # Memories
    if path == '/api/memories':
        return _post_memories(handler)
    elif path == '/api/memories/undo':
        return _post_memories_undo(handler)
    # Soul
    elif path == '/api/soul':
        return _post_soul(handler)
    elif path == '/api/soul/rollback':
        return _post_soul_rollback(handler)
    # Learning
    elif path == '/api/learning':
        return _post_learning(handler)
    elif path == '/api/learning/rollback':
        return _post_learning_rollback(handler)
    return False


# ── Helpers ───────────────────────────────────────────────────────

def _send_json_with_length(handler, data_dict, status=200):
    """Send JSON response with Content-Length header."""
    body = json.dumps(data_dict)
    handler.send_response(status)
    handler.send_header('Content-type', 'application/json')
    handler.send_header('Content-Length', str(len(body.encode('utf-8'))))
    handler.end_headers()
    handler.wfile.write(body.encode('utf-8'))


def _send_error_with_length(handler, message, status=500):
    """Send error JSON with Content-Length header."""
    body = json.dumps({"ok": False, "error": message})
    handler.send_response(status)
    handler.send_header('Content-type', 'application/json')
    handler.send_header('Content-Length', str(len(body.encode('utf-8'))))
    handler.end_headers()
    handler.wfile.write(body.encode('utf-8'))


def _read_post_body(handler):
    """Read and parse JSON POST body."""
    content_length = int(handler.headers['Content-Length'])
    post_data = handler.rfile.read(content_length)
    return json.loads(post_data.decode('utf-8'))


def _send_ai_actor_403(handler, message):
    """Send 403 for AI-actor mutations that must use tools."""
    _send_json_with_length(handler, {
        "ok": False,
        "error": "forbidden",
        "message": message,
    }, status=403)


def _send_version_conflict(handler, current_version):
    """Send 409 for optimistic concurrency conflicts."""
    _send_json_with_length(handler, {
        "ok": False,
        "error": "version_conflict",
        "current_version": current_version,
        "message": "Data was modified by another client. Please reload.",
    }, status=409)


def _send_validation_error(handler, message):
    """Send 400 for validation errors."""
    _send_json_with_length(handler, {
        "ok": False,
        "error": "validation_error",
        "message": message,
    }, status=400)


# ── POST: Memories ───────────────────────────────────────────────

def _post_memories(handler):
    """POST /api/memories — User-initiated memory CRUD."""
    try:
        from server.engine.persistent_memory import (
            load_or_init_memories, patch_memories,
            save_memories, append_audit_entry,
            resolve_audit_path, rotate_audit_log,
        )

        data = _read_post_body(handler)

        action = data.get("action")
        item = data.get("item", {})
        memory_id = data.get("memory_id")
        expected_version = data.get("expected_version")

        if not action:
            _send_validation_error(handler, "Missing required field: 'action'")
            return True

        project_root = state.get_active_project_root()
        project_id = state.get_project_id(project_root)

        # Build params from the request
        params = {}
        if action == "create":
            params["category"] = item.get("category", "user_preference")
            params["text"] = item.get("text", "")
            params["enabled"] = item.get("enabled", True)
        elif action == "update":
            params["memory_id"] = memory_id or item.get("id")
            if "text" in item:
                params["text"] = item["text"]
            if "category" in item:
                params["category"] = item["category"]
            if "enabled" in item:
                params["enabled"] = item["enabled"]
        elif action == "delete":
            params["memory_id"] = memory_id or item.get("id")

        # Load current state
        current, storage_path, location_type = load_or_init_memories(
            project_root=project_root,
            relay_dir=state.relay_dir,
            project_id=project_id,
        )

        # Apply mutation with concurrency check
        updated, audit_entry, success, error_msg = patch_memories(
            current=current,
            action=action,
            params=params,
            expected_version=expected_version,
            actor="user",
            project_id=project_id,
            reason=f"User {action}d via UI",
        )

        if not success:
            if "version_conflict" in error_msg:
                _send_version_conflict(handler, current.get("version"))
            else:
                _send_validation_error(handler, error_msg)
            return True

        # Persist: audit first, then data
        audit_path = resolve_audit_path(project_root)
        append_audit_entry(audit_entry, audit_path)
        save_memories(updated, storage_path)
        rotate_audit_log(audit_path)

        # Find the affected item for response
        affected_item = None
        if action in ("create", "update") and audit_entry.get("after"):
            affected_item = audit_entry["after"]

        print(f"💾 [Phase 17] Memory {action}: v{updated['version']}")

        _send_json_with_length(handler, {
            "ok": True,
            "new_version": updated["version"],
            "updated_at": updated["updated_at"],
            "item": affected_item,
        })
    except Exception as e:
        print(f"❌ [Phase 17] POST /api/memories error: {e}")
        import traceback
        traceback.print_exc()
        _send_error_with_length(handler, str(e))
    return True


def _post_memories_undo(handler):
    """POST /api/memories/undo — Rollback the most recent mutation."""
    try:
        from server.engine.persistent_memory import (
            load_or_init_memories, rollback_mutation,
            save_memories, append_audit_entry,
            resolve_audit_path, load_audit_entries,
            find_audit_entry_by_ts, rotate_audit_log,
        )

        data = _read_post_body(handler)
        audit_ts = data.get("audit_ts")

        project_root = state.get_active_project_root()
        project_id = state.get_project_id(project_root)
        audit_path = resolve_audit_path(project_root)

        # Find the audit entry to undo
        if audit_ts:
            target_entry = find_audit_entry_by_ts(audit_path, audit_ts)
        else:
            entries = load_audit_entries(audit_path, limit=10)
            target_entry = None
            for entry in entries:
                if entry.get("action") != "rollback":
                    target_entry = entry
                    break

        if not target_entry:
            _send_json_with_length(handler, {
                "ok": False,
                "error": "rollback_failed",
                "message": "No audit entry found to undo.",
            }, status=400)
            return True

        # Load current memories
        current, storage_path, _ = load_or_init_memories(
            project_root=project_root,
            relay_dir=state.relay_dir,
            project_id=project_id,
        )

        # Apply rollback
        updated, rollback_audit, success, error_msg = rollback_mutation(
            memories=current,
            audit_entry=target_entry,
            project_id=project_id,
        )

        if not success:
            _send_json_with_length(handler, {
                "ok": False,
                "error": "rollback_failed",
                "message": error_msg,
            }, status=400)
            return True

        # Persist: audit first, then data
        append_audit_entry(rollback_audit, audit_path)
        save_memories(updated, storage_path)
        rotate_audit_log(audit_path)

        print(f"↩️ [Phase 17] Rollback: {target_entry.get('action')} → v{updated['version']}")

        _send_json_with_length(handler, {
            "ok": True,
            "new_version": updated["version"],
            "rolled_back_action": target_entry.get("action"),
            "memory_id": target_entry.get("memory_id"),
            "message": f"Rolled back {target_entry.get('action')} to {target_entry.get('memory_id')}",
        })
    except Exception as e:
        print(f"❌ [Phase 17] POST /api/memories/undo error: {e}")
        import traceback
        traceback.print_exc()
        _send_error_with_length(handler, str(e))
    return True


# ── POST: Soul ───────────────────────────────────────────────────

def _post_soul(handler):
    """POST /api/soul — User-initiated SOUL edits with concurrency + audit.
    AI-actor mutations blocked (must use update_identity tool).
    """
    try:
        data = _read_post_body(handler)

        actor = data.get("actor", "user")
        expected_hash = data.get("expected_hash")
        ops = data.get("ops", [])

        # Invariant B: Block AI actor from REST API
        if actor == "ai":
            _send_ai_actor_403(handler,
                "AI must use update_identity tool (approval-gated). Direct API access is blocked.")
            return True

        if not ops:
            _send_json_with_length(handler, {
                "ok": False, "error": "no_ops",
                "message": "No operations provided.",
            }, status=400)
            return True

        from server.engine.soul import SoulLoader
        from server.engine.soul_audit import (
            create_soul_audit_entry, append_soul_audit_entry, rotate_soul_audit_log,
        )

        project_root = state.get_active_project_root()
        loader = SoulLoader(project_root)
        soul_before = loader.load()

        # Invariant D: Concurrency check
        if expected_hash:
            current_hash = loader.compute_hash()
            if current_hash != expected_hash:
                _send_json_with_length(handler, {
                    "ok": False, "error": "conflict",
                    "message": "Soul was modified by another session. Please reload and retry.",
                    "current_hash": current_hash,
                }, status=409)
                return True

        # Apply operations
        import copy
        soul_after = copy.deepcopy(soul_before)
        applied_ops = _apply_soul_ops(soul_after, ops)

        if not applied_ops:
            _send_json_with_length(handler, {
                "ok": False, "error": "no_changes",
                "message": "No operations resulted in changes.",
            }, status=400)
            return True

        # Save atomically
        new_hash = loader.save(soul_after)

        # Invariant C: Audit every mutation
        audit_entry = create_soul_audit_entry(
            project_root=project_root,
            actor=actor,
            action="; ".join(applied_ops),
            before=soul_before,
            after=soul_after,
            detail=f"{len(applied_ops)} ops applied",
        )
        append_soul_audit_entry(project_root, audit_entry)
        rotate_soul_audit_log(project_root)

        print(f"🧿 [Phase 18] SOUL updated (hash={new_hash[:12]}..., ops={len(applied_ops)})")

        _send_json_with_length(handler, {
            "ok": True,
            "hash": new_hash,
            "applied_ops": applied_ops,
            "ops_count": len(applied_ops),
        })
    except Exception as e:
        print(f"❌ [Phase 18] POST /api/soul error: {e}")
        import traceback
        traceback.print_exc()
        _send_error_with_length(handler, str(e))
    return True


def _apply_soul_ops(soul, ops):
    """Apply a list of soul operations and return list of applied op descriptions.
    Mutates `soul` in place.
    """
    applied = []
    for op in ops:
        op_type = op.get("type")
        field = op.get("field", "")
        value = op.get("value")

        if op_type == "set_field":
            parts = field.split(".")
            target = soul
            for part in parts[:-1]:
                if part not in target:
                    target[part] = {}
                target = target[part]
            target[parts[-1]] = value
            applied.append(f"set {field} = {value}")

        elif op_type == "add_fact":
            if "facts" not in soul:
                soul["facts"] = []
            if value and value not in soul["facts"]:
                soul["facts"].append(value)
                applied.append(f"add_fact: {value}")

        elif op_type == "remove_fact":
            if "facts" in soul and value in soul["facts"]:
                soul["facts"].remove(value)
                applied.append(f"remove_fact: {value}")

        elif op_type == "add_preference":
            key = op.get("key", "")
            if "preferences" not in soul:
                soul["preferences"] = {}
            if key:
                soul["preferences"][key] = value
                applied.append(f"add_preference: {key}={value}")

        elif op_type == "remove_preference":
            key = op.get("key", "")
            if "preferences" in soul and key in soul["preferences"]:
                del soul["preferences"][key]
                applied.append(f"remove_preference: {key}")

        elif op_type == "add_rule":
            if "do_not_repeat" not in soul:
                soul["do_not_repeat"] = []
            if value and value not in soul["do_not_repeat"]:
                soul["do_not_repeat"].append(value)
                applied.append(f"add_rule: {value}")

        elif op_type == "remove_rule":
            if "do_not_repeat" in soul and value in soul["do_not_repeat"]:
                soul["do_not_repeat"].remove(value)
                applied.append(f"remove_rule: {value}")

        elif op_type == "full_replace":
            if isinstance(value, dict):
                soul.clear()
                soul.update(value)
                applied.append("full_replace")

    return applied


def _post_soul_rollback(handler):
    """POST /api/soul/rollback — Rollback SOUL to a previous state."""
    try:
        data = _read_post_body(handler)
        audit_ts = data.get("audit_ts")

        from server.engine.soul import SoulLoader
        from server.engine.soul_audit import (
            create_soul_audit_entry, append_soul_audit_entry,
            find_audit_entry_by_ts, load_soul_audit_entries,
            rotate_soul_audit_log,
        )

        project_root = state.get_active_project_root()
        loader = SoulLoader(project_root)

        # Find the audit entry to roll back
        if audit_ts:
            target_entry = find_audit_entry_by_ts(project_root, audit_ts)
        else:
            entries = load_soul_audit_entries(project_root, limit=10)
            target_entry = None
            for entry in entries:
                if entry.get("action") != "rollback":
                    target_entry = entry
                    break

        if not target_entry:
            _send_json_with_length(handler, {
                "ok": False, "error": "not_found",
                "message": "No audit entry found to roll back.",
            }, status=400)
            return True

        restore_to = target_entry.get("before")
        if not restore_to or not isinstance(restore_to, dict):
            _send_json_with_length(handler, {
                "ok": False, "error": "invalid_snapshot",
                "message": "Audit entry has no valid 'before' snapshot.",
            }, status=400)
            return True

        # Save current state as "before" for the rollback audit
        soul_current = loader.load()
        new_hash = loader.save(restore_to)

        # Audit the rollback itself
        rollback_audit = create_soul_audit_entry(
            project_root=project_root,
            actor="user",
            action="rollback",
            before=soul_current,
            after=restore_to,
            detail=f"Rolled back to state before: {target_entry.get('action', 'unknown')} at {target_entry.get('ts', 'unknown')}",
        )
        append_soul_audit_entry(project_root, rollback_audit)
        rotate_soul_audit_log(project_root)

        print(f"↩️ [Phase 18] SOUL rollback (hash={new_hash[:12]}..., restored from {target_entry.get('ts', '?')})")

        _send_json_with_length(handler, {
            "ok": True,
            "hash": new_hash,
            "rolled_back_action": target_entry.get("action"),
            "rolled_back_ts": target_entry.get("ts"),
            "message": f"Rolled back to state before: {target_entry.get('action')}",
        })
    except Exception as e:
        print(f"❌ [Phase 18] POST /api/soul/rollback error: {e}")
        import traceback
        traceback.print_exc()
        _send_error_with_length(handler, str(e))
    return True


# ── POST: Learning ───────────────────────────────────────────────

def _post_learning(handler):
    """POST /api/learning — User-initiated learning CRUD.
    AI-actor mutations blocked (must use learning_write tool).
    """
    try:
        from server.engine.learning_store import (
            load_or_init_learning, patch_learning,
            save_learning, append_audit_entry,
            resolve_learning_audit_path, rotate_audit_log,
        )

        data = _read_post_body(handler)

        actor = data.get("actor", "user")
        expected_version = data.get("expected_version")
        op = data.get("op", {})
        reason = data.get("reason", "")

        # INVARIANT A: Block AI actor — must use learning_write tool
        if actor == "ai":
            _send_ai_actor_403(handler,
                "AI must use the learning_write tool (requires approval). "
                "Direct API access is blocked for actor='ai'.")
            return True

        action = op.get("type")
        if not action:
            _send_validation_error(handler,
                "Missing required field: 'op.type' (create | update | delete)")
            return True

        project_root = state.get_active_project_root()
        project_id = state.get_project_id(project_root)

        # Build params from op
        params = {}
        if action == "create":
            params["item"] = op.get("item", {})
        elif action == "update":
            params["id"] = op.get("id") or op.get("item_id")
            params["patch"] = op.get("patch", {})
        elif action == "delete":
            params["id"] = op.get("id") or op.get("item_id")

        # Load current state
        current, storage_path, location_type = load_or_init_learning(
            project_root=project_root,
            relay_dir=state.relay_dir,
            project_id=project_id,
        )

        # Apply mutation with concurrency check
        updated, audit_entry, success, error_msg = patch_learning(
            current=current,
            action=action,
            params=params,
            expected_version=expected_version,
            actor=actor,
            reason=reason or f"User {action}d via UI",
        )

        if not success:
            if "version_conflict" in error_msg:
                _send_version_conflict(handler, current.get("version"))
            else:
                _send_validation_error(handler, error_msg)
            return True

        # Persist: audit first, then data
        audit_path = resolve_learning_audit_path(project_root)
        append_audit_entry(audit_entry, audit_path)
        save_learning(updated, storage_path)
        rotate_audit_log(audit_path)

        # Find the affected item for response
        affected_item = None
        item_id = audit_entry.get("item_id", "")
        if action in ("create", "update") and audit_entry.get("after"):
            affected_item = audit_entry["after"]

        print(f"💾 [Phase 19] Learning {action}: v{updated['version']}")

        _send_json_with_length(handler, {
            "ok": True,
            "version": updated["version"],
            "item_id": item_id,
            "updated_at": updated["updated_at"],
            "item": affected_item,
        })
    except Exception as e:
        print(f"❌ [Phase 19] POST /api/learning error: {e}")
        import traceback
        traceback.print_exc()
        _send_error_with_length(handler, str(e))
    return True


def _post_learning_rollback(handler):
    """POST /api/learning/rollback — Rollback a learning mutation."""
    try:
        from server.engine.learning_store import (
            load_or_init_learning, rollback_mutation,
            save_learning, append_audit_entry,
            resolve_learning_audit_path, load_audit_entries,
            find_audit_entry_by_ts, rotate_audit_log,
        )

        data = _read_post_body(handler)
        audit_ts = data.get("audit_ts")

        project_root = state.get_active_project_root()
        project_id = state.get_project_id(project_root)
        audit_path = resolve_learning_audit_path(project_root)

        # Find the audit entry to undo
        if audit_ts:
            target_entry = find_audit_entry_by_ts(audit_path, audit_ts)
        else:
            entries = load_audit_entries(audit_path, limit=10)
            target_entry = None
            for entry in entries:
                if entry.get("action") != "rollback":
                    target_entry = entry
                    break

        if not target_entry:
            _send_json_with_length(handler, {
                "ok": False, "error": "rollback_failed",
                "message": "No audit entry found to undo.",
            }, status=400)
            return True

        # Load current learning
        current, storage_path, _ = load_or_init_learning(
            project_root=project_root,
            relay_dir=state.relay_dir,
            project_id=project_id,
        )

        # Apply rollback
        updated, rollback_audit, success, error_msg = rollback_mutation(
            learning=current,
            audit_entry=target_entry,
        )

        if not success:
            _send_json_with_length(handler, {
                "ok": False, "error": "rollback_failed",
                "message": error_msg,
            }, status=400)
            return True

        # Persist: audit first, then data
        append_audit_entry(rollback_audit, audit_path)
        save_learning(updated, storage_path)
        rotate_audit_log(audit_path)

        print(f"↩️ [Phase 19] Learning rollback: {target_entry.get('action')} → v{updated['version']}")

        _send_json_with_length(handler, {
            "ok": True,
            "version": updated["version"],
            "rolled_back_action": target_entry.get("action"),
            "item_id": target_entry.get("item_id"),
            "message": f"Rolled back {target_entry.get('action')} for {target_entry.get('item_id')}",
        })
    except Exception as e:
        print(f"❌ [Phase 19] POST /api/learning/rollback error: {e}")
        import traceback
        traceback.print_exc()
        _send_error_with_length(handler, str(e))
    return True
