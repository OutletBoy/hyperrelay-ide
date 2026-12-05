"""
T7.2 Route Handlers — Skills & MCP

Handles: /api/skills/*, /api/mcp/*
12 GET + 10 POST + 1 DELETE = 23 endpoints
"""

import json
import os
import sys

from urllib.parse import parse_qs, urlparse, unquote

from server.routes.shared_state import state
from server.engine_rebuild.confinement.protected_integrity import write_json_trusted
from server.routes.handler_utils import (
    send_json_response, send_json_error, read_json_body, send_save_error,
)


# ═══════════════════════════════════════════════════════════════════
# GET handlers
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for skills/MCP endpoints.
    Returns True if handled, False to fall through."""
    # Skills
    if path == '/api/skills':
        return _get_skills_list(handler)
    elif path == '/api/skills/scan-settings':
        return _get_scan_settings(handler)
    elif path == '/api/skills/quarantine':
        return _get_quarantine(handler)
    elif path.startswith('/api/skills/registry/browse'):
        return _get_registry_browse(handler, query)
    elif path.startswith('/api/skills/registry/search'):
        return _get_registry_search(handler, query)
    elif path.startswith('/api/skills/registry/preview/'):
        return _get_registry_preview(handler, path)
    elif path == '/api/skills/status':
        return _get_skills_status(handler)
    elif path == '/api/skills/commands':
        return _get_skills_commands(handler)
    elif path.startswith('/api/skills/search'):
        return _get_skills_search(handler, query)
    elif path.startswith('/api/skills/install-options/'):
        return _get_install_options(handler, path)
    # MCP
    elif path == '/api/mcp/registry':
        return _get_mcp_registry(handler, query)
    elif path == '/api/mcp/servers':
        return _get_mcp_servers(handler)
    return False


def _get_skills_list(handler):
    """GET /api/skills — List all loaded skills."""
    try:
        from server.engine_rebuild.skill_loader import load_skills
        project_root = state.get_active_project_root()
        skills = load_skills(str(project_root)) if project_root else []
        send_json_response(handler, {
            "ok": True,
            "skills": [s.to_dict() for s in skills],
            "total": len(skills),
        })
    except Exception as e:
        print(f"❌ [Phase 45] GET /api/skills error: {e}")
        import traceback; traceback.print_exc()
        send_json_error(handler, str(e))
    return True


def _get_scan_settings(handler):
    """GET /api/skills/scan-settings — Scan settings + available providers."""
    try:
        config = state.load_relay_config()
        scan_cfg = config.get("security", {}).get("skill_scanning", {})
        legacy_providers = config.get("external_ai", {}).get("providers", {})
        scan_provider_id = scan_cfg.get("scan_provider_id", "")

        available = []
        seen_ids = set()

        # Legacy providers
        for pid, p in legacy_providers.items():
            if p.get("enabled") and p.get("api_key"):
                available.append({
                    "id": pid, "display_name": p.get("display_name", pid),
                    "model": p.get("model", ""), "provider": pid,
                    "source": "legacy", "has_key": True,
                })
                seen_ids.add(pid)

        # Roster agents
        roster_path = os.path.join(state.relay_dir, 'roster.json')
        roster_agents = []
        if os.path.exists(roster_path):
            try:
                with open(roster_path, 'r', encoding='utf-8-sig') as f:
                    roster_data = json.load(f)
                roster_agents = roster_data.get("agents", [])
            except Exception:
                pass

        for agent in roster_agents:
            aid = agent.get("id", "")
            if (agent.get("enabled", True)
                    and agent.get("api_key")
                    and not agent.get("is_summarizer", False)
                    and aid not in seen_ids):
                available.append({
                    "id": aid, "display_name": agent.get("name", aid),
                    "model": agent.get("model", ""), "provider": agent.get("provider", ""),
                    "source": "roster", "has_key": True,
                })
                seen_ids.add(aid)

        # Resolve active provider
        active_provider = None
        if scan_provider_id:
            for entry in available:
                if entry["id"] == scan_provider_id:
                    active_provider = entry
                    break
        if not active_provider and available:
            active_provider = available[0]

        resp_body = json.dumps({
            "ok": True,
            "settings": {
                "stage3_llm_review_enabled": scan_cfg.get("stage3_llm_review_enabled", True),
                "scan_provider_id": scan_provider_id,
                "auto_scan_on_activate": scan_cfg.get("auto_scan_on_activate", True),
                "block_on_critical": scan_cfg.get("block_on_critical", True),
            },
            "available_providers": available,
            "active_provider": active_provider,
        }).encode('utf-8')
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.send_header('Content-Length', str(len(resp_body)))
        handler.end_headers()
        handler.wfile.write(resp_body)
    except Exception as e:
        resp_body = json.dumps({"ok": False, "error": str(e)}).encode('utf-8')
        handler.send_response(500)
        handler.send_header('Content-type', 'application/json')
        handler.send_header('Content-Length', str(len(resp_body)))
        handler.end_headers()
        handler.wfile.write(resp_body)
    return True


def _get_quarantine(handler):
    """GET /api/skills/quarantine — List quarantined skills."""
    try:
        from server.engine.skill_registry import list_quarantine
        project_root = state.get_active_project_root()
        entries = list_quarantine(str(project_root))
        send_json_response(handler, {
            "ok": True,
            "quarantine": [e.to_dict() for e in entries],
            "total": len(entries),
        })
    except Exception as e:
        print(f"❌ [Phase 45] GET /api/skills/quarantine error: {e}")
        import traceback; traceback.print_exc()
        send_json_error(handler, str(e))
    return True


def _get_registry_browse(handler, query):
    """GET /api/skills/registry/browse — Browse ClawHub registry."""
    try:
        from server.engine.skill_registry import browse_registry
        page = int(query.get('page', ['1'])[0])
        category = query.get('category', ['all'])[0]
        page_size = int(query.get('page_size', ['20'])[0])
        skills, total = browse_registry(page=page, category=category, page_size=page_size)
        send_json_response(handler, {
            "ok": True,
            "skills": [s.to_dict() for s in skills],
            "total": total, "page": page,
        })
    except Exception as e:
        print(f"❌ [Phase 45] GET /api/skills/registry/browse error: {e}")
        send_json_response(handler, {"ok": False, "error": str(e)}, status=502)
    return True


def _get_registry_search(handler, query):
    """GET /api/skills/registry/search — Search ClawHub registry."""
    try:
        from server.engine.skill_registry import search_registry
        q = query.get('q', [''])[0]
        page = int(query.get('page', ['1'])[0])
        page_size = int(query.get('page_size', ['20'])[0])
        skills, total = search_registry(query=q, page=page, page_size=page_size)
        send_json_response(handler, {
            "ok": True,
            "skills": [s.to_dict() for s in skills],
            "total": total, "page": page, "query": q,
        })
    except Exception as e:
        print(f"❌ [Phase 45] GET /api/skills/registry/search error: {e}")
        send_json_response(handler, {"ok": False, "error": str(e)}, status=502)
    return True


def _get_registry_preview(handler, path):
    """GET /api/skills/registry/preview/{id} — Preview a registry skill."""
    try:
        from server.engine.skill_registry import preview_registry_skill
        skill_id = unquote(path.split('/api/skills/registry/preview/')[1].strip('/'))
        if not skill_id:
            send_json_error(handler, "Skill ID required", status=400)
            return True
        preview = preview_registry_skill(skill_id)
        send_json_response(handler, {"ok": True, "skill": preview.to_dict()})
    except Exception as e:
        print(f"❌ [Phase 45] GET /api/skills/registry/preview error: {e}")
        send_json_response(handler, {"ok": False, "error": str(e)}, status=502)
    return True


def _get_skills_status(handler):
    """GET /api/skills/status — Eligibility status for all loaded skills."""
    try:
        from server.engine_rebuild.skill_loader import load_skills, get_skill_frontmatter
        from server.engine.skill_eligibility import (
            check_eligibility, EligibilityRequirements, build_skill_status,
        )
        from server.engine.skill_always_active import should_bypass_eligibility

        project_root = state.get_active_project_root()
        skills = load_skills(str(project_root)) if project_root else []
        statuses = []
        for s in skills:
            fm = get_skill_frontmatter(s.skill_dir) if s.skill_dir else {}
            reqs = EligibilityRequirements.from_metadata(fm)
            always = should_bypass_eligibility(s)
            result = check_eligibility(reqs, always_active=always)
            statuses.append({
                "id": s.id, "name": s.name, "enabled": s.enabled,
                "activation": s.activation, "source": s.source,
                "eligible": result.eligible, "reason": result.reason,
            })
        send_json_response(handler, {"ok": True, "skills": statuses, "total": len(statuses)})
    except Exception as e:
        print(f"❌ [Skill Ecosystem] GET /api/skills/status error: {e}")
        send_json_error(handler, str(e))
    return True


def _get_skills_commands(handler):
    """GET /api/skills/commands — Slash command specs for autocomplete."""
    try:
        from server.engine_rebuild.skill_loader import load_skills
        from server.engine.skill_commands import build_skill_command_specs

        project_root = state.get_active_project_root()
        skills = load_skills(str(project_root)) if project_root else []
        specs = build_skill_command_specs(skills)
        send_json_response(handler, {
            "ok": True,
            "commands": [s.to_dict() for s in specs],
            "total": len(specs),
        })
    except Exception as e:
        print(f"❌ [Skill Ecosystem] GET /api/skills/commands error: {e}")
        send_json_error(handler, str(e))
    return True


def _get_skills_search(handler, query):
    """GET /api/skills/search — Search skills (substring + semantic)."""
    try:
        from server.engine_rebuild.skill_loader import load_skills
        from server.engine.skill_search import search_skills_substring

        q = query.get('q', [''])[0]
        top_k = int(query.get('top_k', ['10'])[0])

        project_root = state.get_active_project_root()
        skills = load_skills(str(project_root)) if project_root else []

        results = []
        if q.strip():
            results = search_skills_substring(q, skills, top_k=top_k)

            # Upgrade: attempt semantic search if an event loop is available
            try:
                import asyncio
                from server.engine.skill_search import search_skills_semantic
                loop = asyncio.get_running_loop()
                semantic_results = loop.run_until_complete(
                    search_skills_semantic(q, skills, embed_fn=None, top_k=top_k)
                )
                if semantic_results:
                    results = semantic_results
            except RuntimeError:
                pass

        send_json_response(handler, {
            "ok": True,
            "results": [
                {"id": s.id, "name": s.name, "description": s.description or "", "score": round(score, 4)}
                for s, score in results
            ],
            "query": q,
        })
    except Exception as e:
        print(f"❌ [Skill Ecosystem] GET /api/skills/search error: {e}")
        send_json_error(handler, str(e))
    return True


def _get_install_options(handler, path):
    """GET /api/skills/install-options/{id} — Install options for a skill."""
    try:
        from server.engine_rebuild.skill_loader import load_skills, get_skill_frontmatter
        from server.engine.skill_metadata import parse_skill_metadata
        from server.engine.skill_installer import (
            get_install_options, filter_install_options_for_platform,
            get_preferred_install, _build_install_command,
        )

        skill_id = unquote(path.split('/api/skills/install-options/')[1].strip('/'))
        if not skill_id:
            send_json_error(handler, "Missing skill_id", status=400)
            return True

        project_root = state.get_active_project_root()
        skills = load_skills(str(project_root)) if project_root else []
        skill = next((s for s in skills if s.id == skill_id), None)
        if not skill:
            send_json_response(handler, {"ok": False, "error": f"Skill '{skill_id}' not found"}, status=404)
            return True

        fm = get_skill_frontmatter(skill.skill_dir) if skill.skill_dir else {}
        sm = parse_skill_metadata(fm)
        all_options = get_install_options(sm)
        platform_options = filter_install_options_for_platform(all_options)
        preferred = get_preferred_install(all_options)

        options_list = []
        for opt in platform_options:
            cmd = _build_install_command(opt)
            options_list.append({
                "kind": opt.kind, "package": opt.package,
                "command": cmd or "",
                "is_preferred": preferred is not None and opt.kind == preferred.kind and opt.package == preferred.package,
            })

        send_json_response(handler, {
            "ok": True, "skill_id": skill_id,
            "options": options_list, "total": len(options_list),
        })
    except Exception as e:
        print(f"❌ [Skill Ecosystem] GET /api/skills/install-options error: {e}")
        send_json_error(handler, str(e))
    return True


def _get_mcp_registry(handler, query):
    """GET /api/mcp/registry — Browse MCP marketplace registry."""
    try:
        from server.engine.mcp_client import load_registry, search_registry as mcp_search

        q = query.get('q', [''])[0]
        category = query.get('category', [None])[0]

        if q:
            entries = mcp_search(q, category=category)
        else:
            entries = load_registry()
            if category:
                entries = [e for e in entries if e.category == category]

        send_json_response(handler, {
            "ok": True,
            "servers": [e.to_dict() for e in entries],
            "total": len(entries),
        })
    except Exception as e:
        print(f"❌ [MCP] GET /api/mcp/registry error: {e}")
        send_json_error(handler, str(e))
    return True


def _get_mcp_servers(handler):
    """GET /api/mcp/servers — List installed MCP servers."""
    try:
        from pathlib import Path as _P
        from server.engine.mcp_client import get_installed_servers, get_all_running_servers

        config_path = _P(state.relay_dir) / "config.json"
        installed = get_installed_servers(config_path)
        running = {s.name: s for s in get_all_running_servers()}

        servers_out = []
        for s in installed:
            if s.name in running:
                rs = running[s.name]
                s.status = rs.status
                s.tools = rs.tools
                s.pid = rs.pid
                s.error = rs.error
            servers_out.append(s.to_dict(mask_env=True))

        send_json_response(handler, {
            "ok": True,
            "servers": servers_out,
            "total": len(servers_out),
        })
    except Exception as e:
        print(f"❌ [MCP] GET /api/mcp/servers error: {e}")
        send_json_error(handler, str(e))
    return True


# ═══════════════════════════════════════════════════════════════════
# POST handlers
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for skills/MCP endpoints.
    Returns True if handled, False to fall through."""
    # Skills
    if path == '/api/skills/injection-mode':
        return _post_injection_mode(handler)
    elif path == '/api/skills/scan-settings':
        return _post_scan_settings(handler)
    elif path == '/api/skills/scan':
        return _post_skills_scan(handler)
    elif path == '/api/skills/registry/download':
        return _post_registry_download(handler)
    elif path == '/api/skills/quarantine/promote':
        return _post_quarantine_promote(handler)
    elif path == '/api/skills/promote-to-file':
        return _post_promote_to_file(handler)
    elif path == '/api/skills/install':
        return _post_skills_install(handler)
    # MCP
    elif path == '/api/mcp/servers':
        return _post_mcp_servers_install(handler)
    elif path.startswith('/api/mcp/servers/') and path.count('/') == 4:
        return _post_mcp_server_action(handler, path)
    elif path == '/api/mcp/env':
        return _post_mcp_env(handler)
    return False


def _post_injection_mode(handler):
    """POST /api/skills/injection-mode — Set skill injection mode."""
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        skill_id = data.get("skill_id", "").strip()
        mode = data.get("mode", "").strip()

        if not skill_id or not mode:
            send_json_error(handler, "skill_id and mode are required", status=400)
            return True

        from server.engine_rebuild.skill_loader import set_skill_injection_mode, VALID_INJECTION_MODES
        if mode not in VALID_INJECTION_MODES:
            send_json_error(handler,
                f"Invalid mode. Must be one of: {', '.join(sorted(VALID_INJECTION_MODES))}",
                status=400)
            return True

        project_root = state.get_active_project_root()
        success = set_skill_injection_mode(str(project_root), skill_id, mode)
        send_json_response(handler, {"ok": success, "skill_id": skill_id, "mode": mode},
                           status=200 if success else 500)
    except Exception as e:
        print(f"❌ [T1.5] POST /api/skills/injection-mode error: {e}")
        send_json_error(handler, str(e))
    return True


def _post_scan_settings(handler):
    """POST /api/skills/scan-settings — Save scan settings to config.json."""
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        config = state.load_relay_config()
        if "security" not in config:
            config["security"] = {}
        if "skill_scanning" not in config["security"]:
            config["security"]["skill_scanning"] = {}

        scan_cfg = config["security"]["skill_scanning"]

        if "stage3_llm_review_enabled" in data:
            scan_cfg["stage3_llm_review_enabled"] = bool(data["stage3_llm_review_enabled"])
        if "scan_provider_id" in data:
            scan_cfg["scan_provider_id"] = str(data["scan_provider_id"]).strip()
        if "auto_scan_on_activate" in data:
            scan_cfg["auto_scan_on_activate"] = bool(data["auto_scan_on_activate"])
        if "block_on_critical" in data:
            scan_cfg["block_on_critical"] = bool(data["block_on_critical"])

        config_path = os.path.join(state.relay_dir, 'config.json')
        write_json_trusted(config_path, config, indent=2)  # pathfloors item 13

        resp_body = json.dumps({"ok": True, "settings": scan_cfg}).encode('utf-8')
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.send_header('Content-Length', str(len(resp_body)))
        handler.end_headers()
        handler.wfile.write(resp_body)
    except Exception as e:
        print(f"❌ POST /api/skills/scan-settings error: {e}")
        send_save_error(handler, e)
    return True


def _post_skills_scan(handler):
    """POST /api/skills/scan — Trigger a scan on a skill."""
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        skill_id = data.get('skill_id', '').strip()
        raw_instructions = data.get('raw_instructions', '').strip()

        if not skill_id and not raw_instructions:
            send_json_error(handler, "skill_id or raw_instructions is required", status=400)
            return True

        from server.engine_rebuild.skill_loader import load_skills
        from server.engine.skill_scanner import scan_skill_with_cache
        from server.engine.llm_oneshot import create_scan_review_fn
        from server.engine.skill_registry import _fs_safe_id

        project_root = str(state.get_active_project_root())

        config = state.load_relay_config()
        scan_cfg = config.get("security", {}).get("skill_scanning", {})
        llm_enabled = scan_cfg.get("stage3_llm_review_enabled", True)
        llm_review_fn = create_scan_review_fn(config) if llm_enabled else None
        skip_stage3 = not llm_enabled
        print(f"🔍 [Scan] LLM enabled={llm_enabled}, skip_stage3={skip_stage3}, review_fn={'SET' if llm_review_fn else 'NONE'}")

        # Path A: Raw instructions (pre-download store scan)
        if raw_instructions:
            scan_label = skill_id or "store-preview"
            from server.engine_rebuild.skill_loader import parse_skill_md
            meta, instructions = parse_skill_md(raw_instructions)
            if not instructions:
                instructions = raw_instructions
            verdict = scan_skill_with_cache(
                project_root=project_root,
                skill_id=f"__preview__{scan_label}",
                instructions=instructions,
                declared_tools=meta.get("required_tools", []),
                declared_permissions=meta.get("permissions", {}),
                force_rescan=True,
                llm_review_fn=llm_review_fn,
                skip_stage3=skip_stage3,
            )
        else:
            # Path B: Look up by skill_id
            all_skills = load_skills(project_root)
            target = next((s for s in all_skills if s.id == skill_id), None)

            if target is None:
                from server.engine.skill_registry import _quarantine_dir
                from server.engine_rebuild.skill_loader import parse_skill_md as _parse_skill_md
                fs_id = _fs_safe_id(skill_id)
                q_dir = _quarantine_dir(project_root) / fs_id
                skill_md = q_dir / "SKILL.md"
                if skill_md.is_file():
                    content = skill_md.read_text(encoding="utf-8")
                    meta, instructions = _parse_skill_md(content)
                    verdict = scan_skill_with_cache(
                        project_root=project_root,
                        skill_id=fs_id,
                        instructions=instructions,
                        declared_tools=meta.get("required_tools", []),
                        declared_permissions=meta.get("permissions", {}),
                        force_rescan=data.get("force", False),
                        llm_review_fn=llm_review_fn,
                        skip_stage3=skip_stage3,
                    )
                else:
                    send_json_response(handler, {"ok": False, "error": f"Skill '{skill_id}' not found"}, status=404)
                    return True
            else:
                verdict = scan_skill_with_cache(
                    project_root=project_root,
                    skill_id=skill_id,
                    instructions=target.instructions,
                    declared_tools=target.required_tools,
                    declared_permissions=target.permissions.to_dict() if target.permissions else {},
                    force_rescan=data.get("force", False),
                    llm_review_fn=llm_review_fn,
                    skip_stage3=skip_stage3,
                )

        resp_body = json.dumps({"ok": True, "verdict": verdict.to_dict()}).encode('utf-8')
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.send_header('Content-Length', str(len(resp_body)))
        handler.end_headers()
        handler.wfile.write(resp_body)
    except Exception as e:
        print(f"❌ [Phase 45] POST /api/skills/scan error: {e}")
        import traceback; traceback.print_exc()
        send_json_error(handler, str(e))
    return True


def _post_registry_download(handler):
    """POST /api/skills/registry/download — Download skill to quarantine."""
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        skill_id = data.get('skill_id', '').strip()
        if not skill_id:
            send_json_error(handler, "skill_id is required", status=400)
            return True

        from server.engine.skill_registry import download_registry_skill
        project_root = state.get_active_project_root()
        entry = download_registry_skill(str(project_root), skill_id)

        resp_body = json.dumps({"ok": True, "quarantine_entry": entry.to_dict()}).encode('utf-8')
        handler.send_response(200)
        handler.send_header('Content-type', 'application/json')
        handler.send_header('Content-Length', str(len(resp_body)))
        handler.end_headers()
        handler.wfile.write(resp_body)
    except Exception as e:
        print(f"❌ [Phase 45] POST /api/skills/registry/download error: {e}")
        send_json_error(handler, str(e))
    return True


def _post_quarantine_promote(handler):
    """POST /api/skills/quarantine/promote — Promote quarantined skill."""
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        skill_id = data.get('skill_id', '').strip()
        acknowledge_warnings = data.get('acknowledge_warnings', False)
        if not skill_id:
            send_json_error(handler, "skill_id is required", status=400)
            return True

        from server.engine.skill_registry import promote_from_quarantine
        from server.engine.llm_oneshot import create_scan_review_fn

        config = state.load_relay_config()
        scan_cfg = config.get("security", {}).get("skill_scanning", {})
        llm_enabled = scan_cfg.get("stage3_llm_review_enabled", True)
        llm_review_fn = create_scan_review_fn(config) if llm_enabled else None

        project_root = state.get_active_project_root()
        success, message = promote_from_quarantine(
            str(project_root), skill_id, acknowledge_warnings,
            llm_review_fn=llm_review_fn,
            skip_stage3=not llm_enabled,
        )

        resp_body = json.dumps({"ok": success, "message": message}).encode('utf-8')
        handler.send_response(200 if success else 400)
        handler.send_header('Content-type', 'application/json')
        handler.send_header('Content-Length', str(len(resp_body)))
        handler.end_headers()
        handler.wfile.write(resp_body)
    except Exception as e:
        print(f"❌ [Phase 45] POST /api/skills/quarantine/promote error: {e}")
        send_json_error(handler, str(e))
    return True


def _post_promote_to_file(handler):
    """POST /api/skills/promote-to-file — Convert inline to file-based."""
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        skill_id = data.get('skill_id', '').strip()
        if not skill_id:
            send_json_error(handler, "skill_id is required", status=400)
            return True

        from server.engine.skill_registry import promote_inline_to_file
        project_root = state.get_active_project_root()
        success, message = promote_inline_to_file(str(project_root), skill_id)

        send_json_response(handler, {"ok": success, "message": message},
                           status=200 if success else 400)
    except Exception as e:
        print(f"❌ [Phase 45] POST /api/skills/promote-to-file error: {e}")
        send_json_error(handler, str(e))
    return True


def _post_skills_install(handler):
    """POST /api/skills/install — Install a skill dependency."""
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        skill_id = data.get('skill_id', '')
        install_kind = data.get('install_kind', '')

        from server.engine.skill_installer import (
            get_install_options, get_preferred_install,
            filter_install_options_for_platform,
            install_skill_dependency,
        )
        from server.engine_rebuild.skill_loader import load_skills, get_skill_frontmatter
        from server.engine.skill_metadata import parse_skill_metadata
        from server.engine.storage_paths import pinpals_dir
        from pathlib import Path as _P

        project_root = state.get_active_project_root()
        skills = load_skills(str(project_root)) if project_root else []
        skill = next((s for s in skills if s.id == skill_id), None)
        if not skill:
            send_json_response(handler, {"ok": False, "error": f"Skill '{skill_id}' not found"}, status=404)
            return True

        fm = get_skill_frontmatter(skill.skill_dir) if skill.skill_dir else {}
        sm = parse_skill_metadata(fm)
        all_options = get_install_options(sm)
        platform_options = filter_install_options_for_platform(all_options)

        if install_kind:
            spec = next((o for o in platform_options if o.kind == install_kind), None)
        else:
            spec = get_preferred_install(all_options)

        if not spec:
            send_json_error(handler, "No install option available for this platform", status=400)
            return True

        audit_path = _P(pinpals_dir(str(project_root))) if project_root else None
        import asyncio
        result = asyncio.get_event_loop().run_until_complete(
            install_skill_dependency(spec, approved=True, audit_dir=audit_path)
        )
        send_json_response(handler, {
            "ok": result.success,
            "command": result.command,
            "message": result.message,
            "warnings": result.warnings,
            "duration_ms": result.duration_ms,
        }, status=200 if result.success else 500)
    except Exception as e:
        print(f"❌ [Skill Ecosystem] POST /api/skills/install error: {e}")
        send_json_error(handler, str(e))
    return True


def _post_mcp_servers_install(handler):
    """POST /api/mcp/servers — Install a new MCP server from registry."""
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        server_id = data.get('id', '').strip()
        user_env = data.get('env', {})

        from pathlib import Path as _P
        from server.engine.mcp_client import (
            load_registry, InstalledMcpServer,
            add_server_to_config, start_server as mcp_start,
        )

        registry = load_registry()
        entry = next((e for e in registry if e.id == server_id), None)
        if not entry:
            send_json_response(handler, {"ok": False, "error": f"MCP server '{server_id}' not in registry"}, status=404)
            return True

        env = dict(entry.default_env)
        env.update(user_env)

        server = InstalledMcpServer(
            name=entry.name,
            command=entry.install_command,
            args=list(entry.default_args),
            env=env,
            auto_start=data.get('auto_start', False),
        )

        config_path = _P(state.relay_dir) / "config.json"
        added = add_server_to_config(config_path, server)
        if not added:
            send_json_response(handler, {"ok": False, "error": f"MCP server '{entry.name}' already installed"}, status=409)
            return True

        result = mcp_start(server)
        send_json_response(handler, {"ok": True, "server": result.to_dict(mask_env=True)})
    except Exception as e:
        print(f"❌ [MCP] POST /api/mcp/servers error: {e}")
        send_json_error(handler, str(e))
    return True


def _post_mcp_server_action(handler, path):
    """POST /api/mcp/servers/{name} — Lifecycle actions (start/stop/restart/uninstall)."""
    try:
        content_length = int(handler.headers.get('Content-Length', 0))
        data = {}
        if content_length > 0:
            post_data = handler.rfile.read(content_length)
            data = json.loads(post_data.decode('utf-8'))

        from pathlib import Path as _P
        from server.engine.mcp_client import (
            uninstall_server, start_server as mcp_start_server,
            stop_server as mcp_stop_server, restart_server as mcp_restart_server,
            get_installed_servers,
        )

        config_path = _P(state.relay_dir) / "config.json"
        server_name = unquote(path.split('/api/mcp/servers/')[1].strip('/'))
        action = data.get('action', 'uninstall')

        if action == 'uninstall':
            removed = uninstall_server(config_path, server_name)
            send_json_response(handler, {
                "ok": removed,
                "error": None if removed else f"MCP server '{server_name}' not found",
            }, status=200 if removed else 404)

        elif action == 'stop':
            stopped = mcp_stop_server(server_name)
            send_json_response(handler, {
                "ok": stopped,
                "error": None if stopped else f"MCP server '{server_name}' not running",
            }, status=200 if stopped else 404)

        elif action in ('start', 'restart'):
            installed = get_installed_servers(config_path)
            server_obj = next((s for s in installed if s.name == server_name), None)
            if not server_obj:
                send_json_response(handler, {
                    "ok": False, "error": f"MCP server '{server_name}' not found in config",
                }, status=404)
                return True
            result = mcp_restart_server(server_obj) if action == 'restart' else mcp_start_server(server_obj)
            send_json_response(handler, {
                "ok": result.status == 'running',
                "server": result.to_dict(mask_env=True),
                "error": result.error,
            })

        else:
            send_json_response(handler, {"ok": False, "error": f"Unknown action: {action}"}, status=400)
    except Exception as e:
        print(f"❌ [MCP] POST /api/mcp/servers/<name> error: {e}")
        send_json_error(handler, str(e))
    return True


def _post_mcp_env(handler):
    """POST /api/mcp/env — Update MCP server env vars."""
    try:
        data = read_json_body(handler)
        if data is None:
            return True

        server_name = data.get('server_name', '').strip()
        env_updates = data.get('env', {})

        if not server_name:
            send_json_error(handler, "server_name is required", status=400)
            return True
        if not isinstance(env_updates, dict):
            send_json_error(handler, "env must be an object", status=400)
            return True

        from pathlib import Path as _P
        config_path = _P(state.relay_dir) / "config.json"
        with open(config_path, 'r', encoding='utf-8-sig') as f:
            config = json.load(f)

        mcp_servers = config.get('mcp_servers', {})
        if server_name not in mcp_servers:
            send_json_response(handler, {"ok": False, "error": f"MCP server '{server_name}' not found"}, status=404)
            return True

        # Update env vars (merge, don't replace)
        server_cfg = mcp_servers[server_name]
        current_env = server_cfg.get('env', {})
        for k, v in env_updates.items():
            current_env[str(k)] = str(v)
        server_cfg['env'] = current_env
        mcp_servers[server_name] = server_cfg
        config['mcp_servers'] = mcp_servers

        # Atomic write, as a trusted save (permsafe-B round 2, CQ 5): a save
        # during a long run survives it, and a save over a running command's
        # change is refused rather than carrying that change into the baseline.
        write_json_trusted(str(config_path), config, atomic=True,  # pathfloors item 13
                           tmp=str(config_path) + '.tmp', indent=2, ensure_ascii=False)

        print(f"💾 [MCP] Updated env vars for '{server_name}': {list(env_updates.keys())}")
        send_json_response(handler, {"ok": True, "server_name": server_name, "updated_keys": list(env_updates.keys())})
    except Exception as e:
        print(f"❌ [MCP] POST /api/mcp/env error: {e}")
        send_save_error(handler, e)
    return True


# ═══════════════════════════════════════════════════════════════════
# DELETE handler
# ═══════════════════════════════════════════════════════════════════

def handle_delete(handler, path):
    """Handle DELETE requests for skills endpoints.
    Returns True if handled, False to fall through."""
    if path.startswith('/api/skills/quarantine/'):
        return _delete_quarantine_skill(handler, path)
    return False


def _delete_quarantine_skill(handler, path):
    """DELETE /api/skills/quarantine/{id} — Delete quarantined skill."""
    skill_id = path.split('/api/skills/quarantine/')[1].strip('/')
    if not skill_id:
        send_json_error(handler, "Skill ID required", status=400)
        return True
    try:
        from server.engine.skill_registry import reject_from_quarantine
        project_root = state.get_active_project_root()
        success, message = reject_from_quarantine(str(project_root), skill_id)
        send_json_response(handler, {"ok": success, "message": message},
                           status=200 if success else 404)
    except Exception as e:
        print(f"❌ [Phase 45] DELETE /api/skills/quarantine error: {e}")
        send_json_error(handler, str(e))
    return True
