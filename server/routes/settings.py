"""
T7.2 Route Handlers — Settings & Configuration

Handles: /api/config, /api/config/key, /api/config/soft_limit, /api/relay/config,
         /api/user_rules_presets, /api/customizations, /api/cleanup/*
"""

import json
import os
import time
import hashlib

from server.routes.shared_state import state
from server.engine_rebuild.utils import credential_scrubber
from server.engine_rebuild.confinement.protected_integrity import write_json_trusted
from server.routes.one_engine import one_engine_flag, write_back_once
from server.core.chat_io import load_chat_messages
from server.routes.handler_utils import (
    send_json_response, send_json_error, send_json_ok, read_json_body, send_save_error,
)


# ═══════════════════════════════════════════════════════════════════
# Secret redaction (GET /api/config) + lossless restoration (POST)
# ═══════════════════════════════════════════════════════════════════
#
# A field is "secret-shape" when the ONE recogniser says it holds a saved secret
# (credential_scrubber.is_secret_setting: its name, and for a *tokens name its
# value -- the rule the AI's write guard and the AI's mask use; tests/test_configguard.py
# holds all three to it). Looked up at call time, never copied here.

_REDACTED_SENTINEL = '__REDACTED__'


def _is_secret_shape_key(key):
    return credential_scrubber.is_credential_key(key)


def _holds_a_secret_value(value):
    """A non-empty string, or a non-empty list / object (a key pool) -- hidden
    whole. Empty values stay visible: they are the 'field exists but unset'
    signal the frontend uses to render a placeholder."""
    return isinstance(value, (str, list, dict)) and bool(value)


def _redact_secrets(obj):
    """Return a structurally-copied version of obj with the value of every
    secret-shape field replaced by the __REDACTED__ sentinel -- a string, or a
    whole list or object of them (a key pool is one secret).

    Empty values stay empty (preserves the 'field exists but unset' signal the
    frontend uses to render a placeholder). Numbers and booleans in
    secret-shape keys pass through (they hold no key). The original input is
    never mutated."""
    if isinstance(obj, dict):
        return {
            k: (_REDACTED_SENTINEL
                if credential_scrubber.is_secret_setting(k, v) and _holds_a_secret_value(v)
                else _redact_secrets(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_redact_secrets(item) for item in obj]
    return obj


def _restore_redacted_secrets(incoming, on_disk):
    """Walk incoming + on_disk in parallel. For any secret-shape field where
    the incoming value equals __REDACTED__, replace it with the on-disk
    value (the user re-posted the redacted view unchanged). All other fields
    pass through from incoming, including rotated secret values and brand
    new fields. If a sentinel arrives for a field with no on-disk
    counterpart, drop the field — never persist the literal placeholder."""
    if isinstance(incoming, dict):
        disk_dict = on_disk if isinstance(on_disk, dict) else {}
        restored = {}
        for k, v in incoming.items():
            if (credential_scrubber.is_secret_setting(k, v)
                    and isinstance(v, str)
                    and v == _REDACTED_SENTINEL):
                if k in disk_dict and isinstance(disk_dict[k], (str, list, dict)):
                    restored[k] = disk_dict[k]
                # else: drop. Sentinel without on-disk source is degenerate.
            else:
                restored[k] = _restore_redacted_secrets(v, disk_dict.get(k))
        return restored
    if isinstance(incoming, list):
        disk_list = on_disk if isinstance(on_disk, list) else []
        return [
            _restore_redacted_secrets(
                item, disk_list[i] if i < len(disk_list) else None
            )
            for i, item in enumerate(incoming)
        ]
    return incoming


# ═══════════════════════════════════════════════════════════════════
# GET handlers
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for settings endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/config':
        return _get_config(handler)
    elif path == '/api/user_rules_presets':
        return _get_user_rules_presets(handler)
    elif path == '/api/cleanup/scan':
        return _get_cleanup_scan(handler)
    elif path == '/api/relay/config':
        return _get_relay_config(handler)
    elif path == '/api/customizations':
        return _get_customizations(handler)
    return False


def _get_config(handler):
    """GET /api/config — Read relay config.json (secrets redacted)."""
    config_path = os.path.join(state.relay_dir, 'config.json')
    try:
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8-sig') as f:
                config = json.load(f)
            if one_engine_flag(config):  # oneengine-a: an old engine value -> the new one, written back once
                write_back_once(config_path, config, write_json_trusted)
            response = _redact_secrets(config)
            response['needs_project'] = state.needs_project
            response['project_uuid'] = state.project_uuid
            if callable(getattr(state, 'get_active_project_root', None)):
                response['_workspace_root'] = state.get_active_project_root()
            send_json_response(handler, response)
        else:
            send_json_response(handler, {"error": "Config not found"}, status=404)
    except Exception as e:
        print(f"Error reading config: {e}")
        send_json_error(handler, str(e))
    return True


def _get_user_rules_presets(handler):
    """GET /api/user_rules_presets — List user rules presets."""
    presets_path = os.path.join(state.relay_dir, 'user_rules_presets.json')
    try:
        if os.path.exists(presets_path):
            with open(presets_path, 'r', encoding='utf-8-sig') as f:
                presets = json.load(f)
        else:
            presets = []
        send_json_response(handler, {"presets": presets})
    except Exception as e:
        print(f"[Phase 4] Error reading presets: {e}")
        send_json_error(handler, str(e))
    return True


def _get_cleanup_scan(handler):
    """GET /api/cleanup/scan — Scan for orphaned data."""
    try:
        print("🔍 [Cleanup] Scanning for orphaned data...")

        # Collect all valid message IDs from all chats
        valid_message_ids = set()
        chat_files = []

        for filename in os.listdir(state.chats_dir):
            if filename.endswith('.json'):
                chat_path = os.path.join(state.chats_dir, filename)
                try:
                    _uuid, chat_data = load_chat_messages(chat_path)
                    chat_files.append(filename)
                    for msg in chat_data:
                        if isinstance(msg, dict) and msg.get('id'):
                            valid_message_ids.add(msg['id'])
                except Exception as e:
                    print(f"⚠️ [Cleanup] Could not read {filename}: {e}")

        # Get all checkpointed message IDs
        checkpoint_manager = state.get_checkpoint_manager(state.get_active_project_root())
        checkpointed_message_ids = set(checkpoint_manager.get_all_message_ids())

        # Find orphaned checkpoints
        orphaned_checkpoint_ids = checkpointed_message_ids - valid_message_ids

        # Calculate checkpoint storage size
        checkpoint_stats = checkpoint_manager.get_stats()

        # Scan for orphaned workspace folders
        workspace_size = 0
        workspace_count = 0
        workspaces_dir = os.path.join(os.path.dirname(state.chats_dir), 'workspaces')
        if os.path.exists(workspaces_dir):
            for workspace_hash in os.listdir(workspaces_dir):
                workspace_path = os.path.join(workspaces_dir, workspace_hash)
                if os.path.isdir(workspace_path):
                    workspace_count += 1
                    for root, dirs, files in os.walk(workspace_path):
                        for file in files:
                            file_path = os.path.join(root, file)
                            try:
                                workspace_size += os.path.getsize(file_path)
                            except:
                                pass

        # S7b: beyond-retention .fork-backup sidecar sweep (live chats' undo data)
        from server.engine_rebuild.sidecar_sweep import scan_orphan_sidecars
        sidecar_scan = scan_orphan_sidecars(state.chats_dir)

        scan_results = {
            "chats": {
                "total": len(chat_files),
                "message_count": len(valid_message_ids)
            },
            "checkpoints": {
                "total": checkpoint_stats.get('total_checkpoints', 0),
                "orphaned": len(orphaned_checkpoint_ids),
                "orphaned_ids": list(orphaned_checkpoint_ids)[:10],
                "storage_bytes": checkpoint_stats.get('total_size_estimate', 0)
            },
            "workspaces": {
                "total": workspace_count,
                "storage_bytes": workspace_size
            },
            "sidecars": {
                "count": sidecar_scan["count"],
                "storage_bytes": sidecar_scan["storage_bytes"],
            },
            "total_orphaned_bytes": 0
        }

        print(f"✅ [Cleanup] Scan complete: {len(orphaned_checkpoint_ids)} orphaned checkpoints found")
        send_json_response(handler, scan_results)

    except Exception as e:
        print(f"❌ [Cleanup] Scan failed: {e}")
        send_json_error(handler, str(e))
    return True


def _get_relay_config(handler):
    """GET /api/relay/config — Centralized relay config for frontend."""
    try:
        agent_manager = state.get_agent_manager(state.relay_dir)
        config = agent_manager.get_relay_config_for_frontend()
        send_json_response(handler, config)
    except Exception as e:
        print(f"Error getting relay config: {e}")
        send_json_error(handler, str(e))
    return True


def _get_customizations(handler):
    """GET /api/customizations — Load per-project customizations."""
    try:
        from server.engine.customizations import load_or_init_customizations

        project_root = state.get_active_project_root()
        project_id = state.get_project_id(project_root)
        config_path = os.path.join(state.relay_dir, "config.json")

        data, storage_path, location_type = load_or_init_customizations(
            project_root=project_root,
            relay_dir=state.relay_dir,
            project_id=project_id,
            config_path=config_path,
        )

        response_json = json.dumps({
            "ok": True,
            "project_id": project_id,
            "storage_path": storage_path,
            "storage_type": location_type,
            "customizations": data,
        })
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.send_header('Content-Length', str(len(response_json.encode('utf-8'))))
        handler.end_headers()
        handler.wfile.write(response_json.encode('utf-8'))
    except Exception as e:
        print(f"❌ [Phase 16] GET /api/customizations error: {e}")
        import traceback
        traceback.print_exc()
        send_json_error(handler, str(e))
    return True


# ═══════════════════════════════════════════════════════════════════
# POST handlers
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for settings endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/config':
        return _post_config(handler)
    elif path == '/api/config/key':
        from server.routes.settings_config_key import post_config_key
        return post_config_key(handler)
    elif path == '/api/config/soft_limit':
        return _post_config_soft_limit(handler)
    elif path == '/api/user_rules_presets':
        return _post_user_rules_presets(handler)
    elif path == '/api/cleanup/execute':
        return _post_cleanup_execute(handler)
    elif path == '/api/customizations':
        return _post_customizations(handler)
    return False


def _preserve_delegate_setting(data, on_disk):
    """ADR-026: web_search.delegate_agent_id is owned SOLELY by the dedicated
    endpoint (POST /api/engine-rebuild/web-search-delegate). A full-config save
    (POST /api/config) must NEVER clobber it -- a stale aiConfig blob loaded
    before the dropdown wrote the delegate would otherwise zero it back to "".
    Preserve the authoritative on-disk value (mirrors _restore_redacted_secrets)."""
    if not isinstance(on_disk, dict) or not isinstance(data, dict):
        return data
    on_disk_ws = on_disk.get("web_search")
    if not isinstance(on_disk_ws, dict) or "delegate_agent_id" not in on_disk_ws:
        return data
    ws = data.get("web_search")
    if not isinstance(ws, dict):
        ws = {}
        data["web_search"] = ws
    ws["delegate_agent_id"] = on_disk_ws["delegate_agent_id"]
    return data


def _post_config(handler):
    """POST /api/config — Save relay config.json (sentinel secrets restored
    from on-disk values so a round-tripped redacted view never zeros out
    the live secrets)."""
    config_path = os.path.join(state.relay_dir, 'config.json')
    try:
        data = read_json_body(handler)
        if data is None:
            return True
        one_engine_flag(data)   # oneengine-a: an old tab saving 'stable' saves the new engine
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8-sig') as f:
                on_disk = json.load(f)
            data = _restore_redacted_secrets(data, on_disk)
            data = _preserve_delegate_setting(data, on_disk)
        write_json_trusted(config_path, data, indent=2)  # pathfloors item 13
        send_json_response(handler, {"status": "saved"})
    except Exception as e:
        print(f"Error saving config: {e}")
        send_save_error(handler, e)
    return True


def _post_config_soft_limit(handler):
    """POST /api/config/soft_limit — Atomic soft token limit update."""
    config_path = os.path.join(state.relay_dir, 'config.json')
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        new_limit = int(data.get('soft_limit', 40000))
        baseline = int(data.get('baseline_overhead', 0))
        model_limit = int(data.get('model_limit', 1000000))

        from server.engine_rebuild.wheel_stats import (
            compute_dynamic_soft_limit_min,
            get_baseline_overhead,
        )
        if baseline <= 0:
            try:
                baseline = int(get_baseline_overhead(
                    state.get_active_project_root(), state.relay_dir
                ))
            except Exception:
                baseline = 0
        dynamic_min = compute_dynamic_soft_limit_min(
            baseline_overhead=baseline,
            model_limit=model_limit,
        )
        new_limit = max(dynamic_min, min(model_limit, new_limit))

        # Atomic merge
        config = {}
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8-sig') as f:
                config = json.load(f)

        if 'summarizer' not in config:
            config['summarizer'] = {}
        config['summarizer']['soft_token_limit'] = new_limit

        write_json_trusted(config_path, config, indent=2)  # pathfloors item 13

        print(f"📊 [Config] Soft token limit updated to {new_limit:,}")
        send_json_response(handler, {
            "status": "saved",
            "soft_limit": new_limit,
            "dynamic_min": dynamic_min,
            "baseline_overhead": baseline
        })
    except Exception as e:
        print(f"❌ [Config] Error saving soft limit: {e}")
        send_save_error(handler, e)
    return True


def _post_user_rules_presets(handler):
    """POST /api/user_rules_presets — Create or update a preset."""
    presets_path = os.path.join(state.relay_dir, 'user_rules_presets.json')
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        preset_id = (data.get('id') or '').strip()
        name = (data.get('name') or '').strip()
        text = data.get('text', '')

        # Load existing presets
        if os.path.exists(presets_path):
            with open(presets_path, 'r', encoding='utf-8-sig') as f:
                presets = json.load(f)
        else:
            presets = []

        def _norm(n: str) -> str:
            return (n or '').strip().lower()

        # Update existing preset by id
        if preset_id:
            existing = next((p for p in presets if (p.get('id') or '') == preset_id), None)
            if not existing:
                send_json_response(handler, {"error": "Preset not found"}, status=404)
                return True

            new_name = name or (existing.get('name') or '').strip()
            if not new_name:
                send_json_error(handler, "Preset name required", status=400)
                return True

            if any(_norm(p.get('name')) == _norm(new_name)
                   and (p.get('id') or '') != preset_id for p in presets):
                send_json_response(handler, {"error": "Preset name already exists"}, status=409)
                return True

            existing['name'] = new_name
            existing['text'] = text
            existing['updated'] = time.strftime("%Y-%m-%d %H:%M:%S")
            status = "updated"

        # Create new preset
        else:
            if not name:
                send_json_error(handler, "Preset name required", status=400)
                return True

            if any(_norm(p.get('name')) == _norm(name) for p in presets):
                send_json_response(handler, {"error": "Preset name already exists"}, status=409)
                return True

            preset_id = hashlib.md5(f"{name}_{time.time()}".encode()).hexdigest()[:12]
            presets.append({
                "id": preset_id,
                "name": name,
                "text": text,
                "created": time.strftime("%Y-%m-%d %H:%M:%S")
            })
            status = "created"

        # Save
        with open(presets_path, 'w', encoding='utf-8') as f:
            json.dump(presets, f, indent=2)

        print(f"[Phase 4] Saved preset: {name or preset_id} ({preset_id})")
        response_json = json.dumps({"status": status, "id": preset_id})
        response_bytes = response_json.encode('utf-8')
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/json')
        handler.send_header('Content-Length', str(len(response_bytes)))
        handler.end_headers()
        handler.wfile.write(response_bytes)
        handler.wfile.flush()
    except Exception as e:
        print(f"[Phase 4] Error saving preset: {e}")
        send_json_error(handler, str(e))
    return True


def _post_cleanup_execute(handler):
    """POST /api/cleanup/execute — Execute orphaned data cleanup."""
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        cleanup_checkpoints = data.get('checkpoints', False)

        results = {
            "checkpoints_removed": 0,
            "sidecars_removed": 0,
            "bytes_freed": 0
        }

        if cleanup_checkpoints:
            print("🧹 [Cleanup] Executing checkpoint cleanup...")

            # Collect all valid message IDs from all chats
            valid_message_ids = set()
            for filename in os.listdir(state.chats_dir):
                if filename.endswith('.json'):
                    chat_path = os.path.join(state.chats_dir, filename)
                    try:
                        _uuid, chat_data = load_chat_messages(chat_path)
                        for msg in chat_data:
                            if isinstance(msg, dict) and msg.get('id'):
                                valid_message_ids.add(msg['id'])
                    except Exception as e:
                        print(f"⚠️ [Cleanup] Could not read {filename}: {e}")

            # Get orphaned checkpoint IDs
            checkpoint_manager = state.get_checkpoint_manager(state.get_active_project_root())
            checkpointed_message_ids = set(checkpoint_manager.get_all_message_ids())
            orphaned_checkpoint_ids = checkpointed_message_ids - valid_message_ids

            # Remove orphaned checkpoints
            if orphaned_checkpoint_ids:
                removed = checkpoint_manager.remove_checkpoints_by_message_ids(
                    list(orphaned_checkpoint_ids)
                )
                results['checkpoints_removed'] = removed
                print(f"✅ [Cleanup] Removed {removed} orphaned checkpoint(s)")

        cleanup_sidecars = data.get('sidecars', False)
        if cleanup_sidecars:
            print("🧹 [Cleanup] Executing stale-sidecar sweep...")
            from server.engine_rebuild.sidecar_sweep import (
                scan_orphan_sidecars, delete_sidecars,
            )
            # RE-DERIVE candidates server-side (never trust a client list) --
            # mirrors the checkpoint orphan re-derivation above.
            scan = scan_orphan_sidecars(state.chats_dir)
            paths = [c.path for c in scan["candidates"]]
            sidecar_res = delete_sidecars(paths)
            results['sidecars_removed'] = sidecar_res['sidecars_removed']
            results['bytes_freed'] += sidecar_res['bytes_freed']
            print(f"✅ [Cleanup] Removed {results['sidecars_removed']} stale sidecar(s)")

        send_json_response(handler, results)

    except Exception as e:
        print(f"❌ [Cleanup] Execute failed: {e}")
        send_json_error(handler, str(e))
    return True


def _post_customizations(handler):
    """POST /api/customizations — Patch a single section with optimistic concurrency."""
    try:
        from server.engine.customizations import (
            load_or_init_customizations,
            patch_customizations,
            save_customizations,
            VALID_SECTIONS,
        )

        data = read_json_body(handler)
        if data is None:
            return True

        section = data.get("section")
        value = data.get("value")
        expected_version = data.get("expected_version")

        # Validate required fields
        if not section or value is None:
            error_json = json.dumps({
                "ok": False,
                "error": "validation_error",
                "message": "Missing required fields: 'section' and 'value'",
            })
            handler.send_response(400)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(error_json.encode('utf-8'))
            return True

        project_root = state.get_active_project_root()
        project_id = state.get_project_id(project_root)
        config_path = os.path.join(state.relay_dir, "config.json")

        # Load current state
        current, storage_path, location_type = load_or_init_customizations(
            project_root=project_root,
            relay_dir=state.relay_dir,
            project_id=project_id,
            config_path=config_path,
        )

        # Apply patch with concurrency check
        updated, success, error_msg = patch_customizations(
            current=current,
            section=section,
            value=value,
            expected_version=expected_version,
        )

        if not success:
            if "version_conflict" in error_msg:
                conflict_json = json.dumps({
                    "ok": False,
                    "error": "version_conflict",
                    "current_version": current.get("version"),
                    "message": "Data was modified by another client. Please reload.",
                })
                handler.send_response(409)
                handler.send_header('Content-type', 'application/json')
                handler.send_header('Content-Length', str(len(conflict_json.encode('utf-8'))))
                handler.end_headers()
                handler.wfile.write(conflict_json.encode('utf-8'))
            else:
                validation_json = json.dumps({
                    "ok": False,
                    "error": "validation_error",
                    "message": error_msg.replace("validation_error: ", ""),
                })
                handler.send_response(400)
                handler.send_header('Content-type', 'application/json')
                handler.send_header('Content-Length', str(len(validation_json.encode('utf-8'))))
                handler.end_headers()
                handler.wfile.write(validation_json.encode('utf-8'))
            return True

        # Persist atomically
        save_customizations(updated, storage_path)

        # Invalidate skill snapshot when skills section is modified
        if section == 'skills':
            try:
                from server.engine_rebuild.skill_loader import invalidate_snapshot
                invalidate_snapshot()
                print(f"🔄 [Skill Ecosystem] Snapshot invalidated (inline skills changed)")
            except Exception as _inv_err:
                print(f"⚠️ [Skill Ecosystem] Snapshot invalidation failed: {_inv_err}")

        print(f"💾 [Phase 16] Saved customizations.{section} (v{updated['version']})")

        response_json = json.dumps({
            "ok": True,
            "new_version": updated["version"],
            "updated_at": updated["updated_at"],
        })
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.send_header('Content-Length', str(len(response_json.encode('utf-8'))))
        handler.end_headers()
        handler.wfile.write(response_json.encode('utf-8'))

    except Exception as e:
        print(f"❌ [Phase 16] POST /api/customizations error: {e}")
        import traceback
        traceback.print_exc()
        send_json_error(handler, str(e))
    return True


# ═══════════════════════════════════════════════════════════════════
# DELETE handler
# ═══════════════════════════════════════════════════════════════════

def handle_delete(handler, path):
    """Handle DELETE requests for settings endpoints.
    Returns True if handled, False to fall through."""
    if path.startswith('/api/user_rules_presets/'):
        return _delete_user_rules_preset(handler, path)
    return False


def _delete_user_rules_preset(handler, path):
    """DELETE /api/user_rules_presets/{id} — Delete a preset."""
    preset_id = path.split('/')[-1]
    presets_path = os.path.join(state.relay_dir, 'user_rules_presets.json')
    try:
        if os.path.exists(presets_path):
            with open(presets_path, 'r', encoding='utf-8-sig') as f:
                presets = json.load(f)
        else:
            presets = []

        # Find and remove preset
        original_len = len(presets)
        presets = [p for p in presets if p.get('id') != preset_id]

        if len(presets) == original_len:
            handler.send_response(404)
            handler.send_header('Content-type', 'application/json')
            handler.end_headers()
            handler.wfile.write(json.dumps({"error": "Preset not found"}).encode('utf-8'))
            return True

        # Save updated presets
        with open(presets_path, 'w', encoding='utf-8') as f:
            json.dump(presets, f, indent=2)

        print(f"[Phase 4] Deleted preset: {preset_id}")
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"status": "deleted"}).encode('utf-8'))
    except Exception as e:
        print(f"[Phase 4] Error deleting preset: {e}")
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.end_headers()
        handler.wfile.write(json.dumps({"error": str(e)}).encode('utf-8'))
    return True
