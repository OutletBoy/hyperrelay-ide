"""
T7.2 Route Handlers — Agent CRUD & Status

Handles: /api/agents, /api/agents/active, /api/agents/manage,
         /api/agents/reorder, /api/agents/delete-key, /api/roster/status

Saved keys (/api/agents/keys*, /api/agents/share-key) are in agent_keys.py.
settingslift S4 removed GET /api/agents/key: it returned a saved key in full
to the page; a key is now copied between models on the server (share-key).
Agentic loop endpoints (/api/agent/v1/*) are in agents_chat.py.
"""

import json

from server.engine.identity.profile_binding import list_identity_profiles
from server.routes.shared_state import state
from server.routes.handler_utils import send_json_response, send_json_error, read_json_body
from server import api_key_store
from server.routes.name_cap import refuse_long_names
from server.agent_roster_order import apply_order, broadcast_order, clean_order, sort_agents
from server.agent_roster_events import broadcast_roster_changed


# ═══════════════════════════════════════════════════════════════════
# GET handlers
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for agent endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/agents' or path == '/api/agents/':
        return _get_agents(handler, query)
    elif path == '/api/roster/status':
        return _get_roster_status(handler)
    # /api/agent/v1/* routes handled by agents_chat module
    elif path.startswith('/api/agent/v1/'):
        from server.routes import agents_chat
        return agents_chat.handle_get(handler, path, query)
    return False


# ═══════════════════════════════════════════════════════════════════
# POST handlers
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for agent endpoints.
    Returns True if handled, False to fall through."""
    if path == '/api/agents/active':
        return _post_agents_active(handler)
    elif path == '/api/agents/manage':
        return _post_agents_manage(handler)
    elif path == '/api/agents/reorder':
        return _post_agents_reorder(handler)
    elif path == '/api/agents/delete-key':
        return _post_agents_delete_key(handler)
    elif path == '/api/agents/probe-key':
        # Sprint 12.8a-Probe: zero-token endpoint auto-detect at agent-add time
        from server.routes.agent_probe import handle_probe_key_post
        return handle_probe_key_post(handler)
    # /api/agent/v1/* routes handled by agents_chat module
    elif path.startswith('/api/agent/v1/'):
        from server.routes import agents_chat
        return agents_chat.handle_post(handler, path)
    return False


# ═══════════════════════════════════════════════════════════════════
# GET endpoint implementations
# ═══════════════════════════════════════════════════════════════════

def _get_agents(handler, query):
    """GET /api/agents — List all agents (with redacted API keys)."""
    try:
        include_disabled = query.get('include_disabled', ['false'])[0].lower() == 'true'

        agent_manager = state.get_agent_manager(state.relay_dir)
        # S4: a key saved before S4 was stored as a switched-off pretend model;
        # move it to the key list once, so it never shows as a model.
        api_key_store.adopt_pretend_models(agent_manager)
        agents = agent_manager.list_agents(redact_keys=True, include_disabled=include_disabled)
        # The person's order (Settings > Model & providers), for every list.
        agents = sort_agents(agents)
        active_id = agent_manager._roster.get('active_agent_id')
        identity_profiles = [
            {
                "id": profile.id,
                "name": profile.name,
                "description": profile.description,
                "scope": profile.scope,
                "source": profile.source,
            }
            for profile in list_identity_profiles()
        ]

        send_json_response(handler, {
            "agents": agents,
            "active_agent_id": active_id,
            "identity_profiles": identity_profiles,
        })
    except Exception as e:
        print(f"Error listing agents: {e}")
        send_json_error(handler, str(e))
    return True


def _get_roster_status(handler):
    """GET /api/roster/status — Full roster status (agents + roles + active)."""
    try:
        agent_manager = state.get_agent_manager(state.relay_dir)
        status = agent_manager.get_full_status()
        send_json_response(handler, status)
    except Exception as e:
        print(f"Error getting roster status: {e}")
        send_json_error(handler, str(e))
    return True


# ═══════════════════════════════════════════════════════════════════
# POST endpoint implementations
# ═══════════════════════════════════════════════════════════════════

def _post_agents_active(handler):
    """POST /api/agents/active — Set active agent."""
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        result = state.set_active_agent_state(
            state.relay_dir,
            state.port,
            data.get('agent_id'),
            require_bridge_running=False,
        )

        if result.get('ok'):
            send_json_response(handler, {
                "status": "success",
                "active_agent_id": result.get('active_agent_id'),
                "applied": result.get('applied', {}),
            })
        else:
            status_code = int(result.get('status_code', 400))
            send_json_response(handler, {"error": result.get('error', 'Failed to set active agent')}, status=status_code)
    except Exception as e:
        print(f"Error setting active agent: {e}")
        send_json_error(handler, str(e))
    return True


def _resolve_saved_key(agent_manager, agent_data):
    """sf-1b / S4: the "use a saved key" choice names the key by its id in the
    key list (``api_key_id``, S4) or by an agent that already holds it
    (``api_key_from_agent``), because saved key VALUES never reach the
    browser. Copy the value server-side; a missing or unknown source leaves
    ``api_key`` empty so add_agent's own required-key check reports it. The
    reference fields are never persisted."""
    key_id = agent_data.pop('api_key_id', None)
    source_id = agent_data.pop('api_key_from_agent', None)
    agent_data.pop('api_key_ref', None)
    if agent_data.get('api_key') or agent_data.get('api_key_pool'):
        return
    if _pool_reference(agent_manager, agent_data, key_id, source_id):
        return
    if key_id:
        raw = api_key_store.raw_for_id(agent_manager, str(key_id))
        if raw:
            agent_data['api_key'] = raw
            _inherit_project(agent_data, api_key_store.project_for_key(agent_manager, str(key_id)))
            return
    if not source_id:
        return
    source = agent_manager.get_agent(source_id)
    if source and source.get('api_key'):
        agent_data['api_key'] = source['api_key']
        _inherit_project(agent_data, source.get('vertex_project') or api_key_store.project_for_key(
            agent_manager, api_key_store.fingerprint(source['api_key'])))


def _pool_reference(agent_manager, agent_data, key_id, source_id):
    """keypool-b1 fold 4: a pool picked from the key list (its id as
    ``api_key_id``), or a model on a pool named by ``api_key_from_agent``,
    gives the new model the POOL -- never the pool's key. True when it did."""
    from server.key_pool_store import find_pool, pool_id_of
    with api_key_store._LOCK:
        roster = api_key_store._fresh(agent_manager)
        if key_id and find_pool(roster, str(key_id)) is not None:
            agent_data['api_key_pool'] = str(key_id)
            return True
        source = next((a for a in roster.get('agents', []) if a.get('id') == source_id), None) \
            if source_id and not key_id else None
        if source is not None and pool_id_of(source):
            agent_data['api_key_pool'] = pool_id_of(source)
            return True
    return False


def _inherit_project(agent_data, saved):
    """argonglobal-b (slice A concern 5): a new Vertex model on a saved key
    takes the Google Cloud project saved with that key, unless the person
    typed one. Any other provider never stores it; a saved value that is not
    a project id is dropped (add_agent checks what is stored)."""
    if agent_data.get('provider') != 'vertex':
        return
    typed = agent_data.get('vertex_project')
    if isinstance(typed, str) and typed.strip():
        return
    from server.engine_rebuild import vertex_url
    try:
        project = vertex_url.clean_project(saved)
    except vertex_url.VertexRouteError:
        project = ''
    if project:
        agent_data['vertex_project'] = project


def _clear_project_on_key_change(agent_manager, agent_id, agent_data):
    """argonglobal-b fix round 2 item 6: the project is saved WITH its key, so
    an update that brings a different key clears the old project unless the
    same update names one -- the rule ``api_key_store.share_key`` keeps. The
    masked placeholder or an empty key is not a key change."""
    new_key = agent_data.get('api_key')
    if not isinstance(new_key, str) or new_key in ('', 'Not set') or 'vertex_project' in agent_data:
        return
    current = agent_manager.get_agent(agent_id) if agent_id else None
    if current and current.get('api_key_pool'):
        return   # keypool-b1: a pool model's key is the pool's; the save rules decide
    if current and current.get('vertex_project') and current.get('api_key') != new_key:
        agent_data['vertex_project'] = ''


def _plan_fact_refusal(agent_manager, action, agent_id, agent_data):
    """modeldefaults-c2 (R4): refuse saving a model the seat's key cannot run (HTTP 409).

    Only runs on add (with required fields present so malformed bodies keep 400)
    and update when the model actually changes. Fails open on fact read errors.
    """
    if not isinstance(agent_data, dict):
        return None
    from server.engine_rebuild import key_plan_facts
    relay_dir = getattr(agent_manager, "relay_dir", None) or state.relay_dir
    if action == "add":
        if not (isinstance(agent_data.get("id"), str) and agent_data["id"].strip()
                and isinstance(agent_data.get("name"), str) and agent_data["name"].strip()
                and isinstance(agent_data.get("model"), str) and agent_data["model"].strip()):
            return None
        provider = agent_data.get("provider")
        model = agent_data["model"].strip()
        pool_id = str(agent_data.get("api_key_pool") or "").strip()
        raw_key = str(agent_data.get("api_key") or "").strip()
        project = str(agent_data.get("vertex_project") or "").strip()
    elif action == "update":
        if "model" not in agent_data or not isinstance(agent_data.get("model"), str):
            return None
        new_model = agent_data["model"].strip()
        current = agent_manager.get_agent(agent_id) if agent_id else None
        if not current or not new_model:
            return None
        if key_plan_facts.normalize_model(new_model) == key_plan_facts.normalize_model(current.get("model") or ""):
            return None
        provider = agent_data.get("provider") or current.get("provider")
        model = new_model
        pool_id = (str(agent_data.get("api_key_pool") or "").strip()
                   if "api_key_pool" in agent_data
                   else str(current.get("api_key_pool") or "").strip())
        cand_key = agent_data.get("api_key")
        if isinstance(cand_key, str) and cand_key.strip() and cand_key.strip() != "Not set" and not cand_key.startswith("***"):
            raw_key = cand_key.strip()
        else:
            raw_key = str(current.get("api_key") or "").strip()
        project = (str(agent_data.get("vertex_project") or "").strip()
                   if "vertex_project" in agent_data
                   else str(current.get("vertex_project") or "").strip())
    else:
        return None

    surface = key_plan_facts.normalize_surface(provider)
    if not surface:
        return None
    if pool_id:
        from server import key_pool_store
        resolved = key_pool_store.load_pool(agent_manager, pool_id)
        if not isinstance(resolved, key_pool_store.ResolvedPool):
            return None
        creds = [(m.api_key, m.vertex_project) for m in resolved.members if m.api_key]
    else:
        creds = [(raw_key, project)] if raw_key and raw_key != "Not set" else []
    if not creds:
        return None
    try:
        fact = key_plan_facts.all_keys_fact(surface, creds, model, relay_dir=relay_dir)
    except Exception:  # noqa: BLE001 -- fail open if facts cannot be read
        return None
    if fact is None:
        return None
    return 409, {"error": key_plan_facts.save_refusal_words(model)}


def _post_agents_manage(handler):
    """POST /api/agents/manage — Add, update, update_role, or delete an agent."""
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        action = data.get('action', 'add')  # add, update, update_role, delete
        agent_data = data.get('agent', {})
        agent_id = data.get('agent_id') or agent_data.get('id')
        role_id = data.get('role_id')
        origin = str(data.get('origin') or 'api').strip().lower() or 'api'

        agent_manager = state.get_agent_manager(state.relay_dir)

        # modelname-b: a typed name past the cap is refused in words, never cut;
        # an update that sends no name (a knob, a switch) never meets it.
        refused = refuse_long_names(agent_data, 'name') if action in ('add', 'update') else None
        if refused:
            send_json_response(handler, refused[1], status=refused[0])
            return True

        deleted_agent = None
        if action == 'add':
            _resolve_saved_key(agent_manager, agent_data)
            plan_refused = _plan_fact_refusal(agent_manager, 'add', agent_id, agent_data)
            if plan_refused:
                send_json_response(handler, plan_refused[1], status=plan_refused[0])
                return True
            success, msg = agent_manager.add_agent(agent_data)
        elif action == 'update':
            # modeldefaults-a: omit blank model so edits without a model keep the saved one.
            if isinstance(agent_data, dict) and 'model' in agent_data and not str(agent_data.get('model') or '').strip():
                agent_data = dict(agent_data)
                agent_data.pop('model', None)
            _clear_project_on_key_change(agent_manager, agent_id, agent_data)
            plan_refused = _plan_fact_refusal(agent_manager, 'update', agent_id, agent_data)
            if plan_refused:
                send_json_response(handler, plan_refused[1], status=plan_refused[0])
                return True
            success, msg = agent_manager.update_agent(agent_id, agent_data)
        elif action == 'update_role':
            # Phase 11.1: Update only the role_id for an agent
            print(f"[DEBUG] update_role: agent_id={agent_id}, role_id={role_id}")
            success, msg = agent_manager.update_agent_role(agent_id, role_id)
            print(f"[DEBUG] update_role result: success={success}, msg={msg}")
        elif action == 'delete':
            # Sprint 12.7 HOTFIX-delete-clear-active 2026-05-22: capture
            # active-status BEFORE the delete so we can mirror agent="" to
            # session_state.json (and broadcast the delta) when the user
            # deleted the currently active agent.  agent_manager.delete_agent
            # now clears _roster['active_agent_id'] to None on its own;
            # this branch handles the session_state.json half via the
            # canonical null-clear path (79e06b3).
            deleted_agent = agent_manager.get_agent(agent_id) if agent_id else None
            active_before = agent_manager.get_active_agent()
            was_active = bool(active_before and active_before.get('id') == agent_id)
            success, msg = agent_manager.delete_agent(agent_id)
            if success and was_active:
                try:
                    state.set_active_agent_state(
                        state.relay_dir,
                        state.port,
                        "",
                        require_bridge_running=False,
                    )
                except Exception as e:
                    print(f"[WARN] delete_agent active-clear mirror failed: {e}")
        else:
            success, msg = False, f"Unknown action: {action}"

        if success:
            if action in ('add', 'update', 'delete'):
                changed = agent_manager.get_agent(agent_id) if agent_id else None
                # modelcache MC-1: a key added, changed or removed re-shapes
                # the saved model lists; the hook never raises.
                try:
                    from server.routes import model_list
                    model_list.after_roster_change(
                        (changed or agent_data or {}).get('provider')
                        if action != 'delete' else None)
                except Exception as e:
                    print(f"[WARN] model list roster hook skipped: {type(e).__name__}")
                # modeldefaults-a: tell every open window the roster changed (best-effort).
                change_word = {'add': 'added', 'update': 'edited', 'delete': 'deleted'}[action]
                seat_id = agent_id or (agent_data or {}).get('id') or ''
                if not seat_id and action == 'add':
                    roster_now = agent_manager.list_agents(include_disabled=True) or []
                    if roster_now:
                        seat_id = roster_now[-1].get('id') or ''
                        changed = roster_now[-1]
                seat_name = (
                    ((deleted_agent or {}).get('name') or seat_id)
                    if action == 'delete'
                    else ((changed or agent_data or {}).get('name') or seat_id)
                )
                broadcast_roster_changed(seat_id, change_word, origin, name=seat_name)
            if action == 'update_role':
                try:
                    from server.engine.stream_broker import StreamBroker

                    broker = StreamBroker.get_instance()
                    broker.broadcast_command_ack(
                        command="agent.role.update",
                        ok=True,
                        source=f"api.agents.manage.{origin}",
                        details={
                            "agent_id": agent_id,
                            "role_id": role_id,
                            "origin": origin,
                        },
                    )
                except Exception:
                    pass

            response_json = json.dumps({"status": "success", "message": msg})
            response_bytes = response_json.encode('utf-8')
            handler.send_response(200)
            handler.send_header('Content-Type', 'application/json')
            handler.send_header('Content-Length', str(len(response_bytes)))
            handler.end_headers()
            handler.wfile.write(response_bytes)
            print(f"[Agent Manage] Response ({len(response_bytes)} bytes): {response_json}")
        else:
            if action == 'update_role':
                try:
                    from server.engine.stream_broker import StreamBroker

                    broker = StreamBroker.get_instance()
                    broker.broadcast_command_ack(
                        command="agent.role.update",
                        ok=False,
                        source=f"api.agents.manage.{origin}",
                        details={
                            "agent_id": agent_id,
                            "role_id": role_id,
                            "origin": origin,
                        },
                        error=msg,
                    )
                except Exception:
                    pass

            response_json = json.dumps({"error": msg})
            response_bytes = response_json.encode('utf-8')
            handler.send_response(400)
            handler.send_header('Content-Type', 'application/json')
            handler.send_header('Content-Length', str(len(response_bytes)))
            handler.end_headers()
            handler.wfile.write(response_bytes)
    except Exception as e:
        print(f"Error managing agent: {e}")
        send_json_error(handler, str(e))
    return True


def _post_agents_reorder(handler):
    """POST /api/agents/reorder -- {"order": [agent ids]}: save the roster's
    order in one write. Answers {"status", "order", "seq"}: the order kept
    (models added or removed elsewhere meanwhile are accounted for) and a
    number that grows with every save, so a window can tell the newest."""
    try:
        data = read_json_body(handler)
        if data is None:
            return True
        ids, reason = clean_order(data.get('order') if isinstance(data, dict) else None)
        if ids is None:
            send_json_error(handler, reason, status=400)
            return True
        origin = str(data.get('origin') or 'api').strip().lower()[:32] or 'api'
        agent_manager = state.get_agent_manager(state.relay_dir)
        ok, result = apply_order(agent_manager, ids)
        if not ok:
            send_json_error(handler, result, status=409)
            return True
        order, seq = result
        broadcast_order(order, seq, origin)
        send_json_response(handler, {"status": "success", "order": order, "seq": seq})
    except Exception as e:
        print(f"Error saving the roster order: {e}")
        send_json_error(handler, "The order could not be saved.")
    return True


def _post_agents_delete_key(handler):
    """POST /api/agents/delete-key — Delete an API key cascade."""
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        key_preview = data.get('key_preview', '')
        if not key_preview:
            send_json_error(handler, "Missing key_preview", status=400)
            return True

        agent_manager = state.get_agent_manager(state.relay_dir)
        success, msg = agent_manager.delete_api_key_cascade(key_preview)
        api_key_store.forget_legacy_preview(agent_manager, key_preview)

        status_code = 200 if success else 404
        send_json_response(handler, {"success": success, "message": msg}, status=status_code)
    except Exception as e:
        print(f"Error deleting API key: {e}")
        send_json_error(handler, str(e))
    return True
