"""
Phase 7: Multi-Agent Roster & Dynamic Roles Manager

This module manages:
- Agent configurations (roster.json) - API keys, models, providers
- Role definitions (roles.json) - System prompts/personalities
- Active agent/role selection
- Key security (redaction for frontend)
"""

import builtins
import os
import re
import json
import sys
import tempfile
from typing import Dict, List, Tuple, Optional, Any
from datetime import datetime, timezone

from server.agent_roster_order import load_roster, write_roster
from server.api_key_store import roster_write
from server.key_pool_store import fill_pool_keys

# Phase 20: Roles that cannot be modified or deleted (server-enforced)
LOCKED_ROLES = frozenset({"default", "raw_mode"})

# Phase 20: Valid role ID pattern (safe slug)
ROLE_ID_PATTERN = re.compile(r'^[a-z0-9][a-z0-9_-]{0,63}$')

# Phase 20: Limits
# Raised 50_000 -> 500_000 (LA-directed 2026-07-24): a real user role (a full
# system prompt) measured ~200k chars and was blocked at 4x under the old cap.
# The cap stays because it converts an accidental whole-file paste into a clear
# app error instead of an opaque provider error -- it is a sanity rail, not a
# cost control.  Cost visibility ships separately (live token estimate in the
# roles editor); prompt caching makes large roles affordable per-turn.
MAX_SYSTEM_INSTRUCTION_LENGTH = 500_000
MAX_ROLE_AUDIT_ENTRIES = 1000


def _safe_print(*args, **kwargs) -> None:
    try:
        builtins.print(*args, **kwargs)
    except UnicodeEncodeError:
        target = kwargs.get('file') or sys.stdout
        sep = kwargs.get('sep', ' ')
        end = kwargs.get('end', '\n')
        flush = kwargs.get('flush', False)
        text = sep.join(str(arg) for arg in args)
        encoding = getattr(target, 'encoding', None) or 'utf-8'
        safe_text = text.encode(encoding, errors='backslashreplace').decode(encoding, errors='ignore')
        builtins.print(safe_text, end=end, file=target, flush=flush)


print = _safe_print


class AgentManager:
    """
    Manages the Multi-Agent Roster and Dynamic Roles system.
    
    Responsibilities:
    - Load/save roster.json and roles.json
    - Provide active agent/role configuration
    - Handle API key security (redaction)
    - Migrate legacy config.json providers on first run
    - Phase 20: Governed role editing with locked roles, audit trail, prompt CRUD
    """
    
    def __init__(self, relay_dir: str):
        """
        Initialize AgentManager with paths to config files.
        
        Args:
            relay_dir: Path to the relay/ directory
        """
        self.relay_dir = relay_dir
        self.roster_path = os.path.join(relay_dir, 'roster.json')
        self.roles_path = os.path.join(relay_dir, 'roles.json')
        self.config_path = os.path.join(relay_dir, 'config.json')
        self.prompts_dir = os.path.join(relay_dir, 'prompts')
        self.role_audit_path = os.path.join(relay_dir, 'role_audit.log.jsonl')
        
        # In-memory cache
        self._roster: Dict = {}
        self._roles: Dict = {}
        
        # Load configurations
        self._load_roles()
        self._load_roster()
        
        # Check for legacy migration
        self._migrate_legacy_config()

        self._tool_usage_header = "## Tool Usage for File Changes"
        self._tool_usage_block = (
            "\n\n"
            "## Tool Usage for File Changes\n"
            "NEVER output code as text for the user to copy/paste. ALWAYS use tools:\n"
            "- Use `write_file` or `patch_file` to create/modify files\n"
            "- Use `update_artifact` to update task checklists (only for complex multi-step work)\n"
            "- The user expects YOU to make changes, not manual instructions\n"
        )

        self._progress_protocol_header = "## Progress Tracking Protocol"
        self._progress_protocol_block = (
            "\n\n"
            "## Progress Tracking Protocol\n"
            "Progress signaling is recommended for complex, multi-step work.\n\n"
            "⚠️ SIMPLICITY FIRST — SKIP all progress overhead for:\n"
            "- Simple conversational responses or explanations\n"
            "- Content writing (essays, paragraphs, text generation)\n"
            "- Single-tool operations (read one file, write one file)\n"
            "- Tasks with fewer than 5 steps\n"
            "- Quick relay handoffs where you're just completing work\n"
            "For these tasks, JUST DO THE WORK and respond directly.\n\n"
            "For COMPLEX work (5+ steps, multi-file, 10+ tool calls), you SHOULD:\n"
            "1. Call set_task_boundary(mode=\"WORKING\", status=\"<what you completed>\")\n"
            "   - Update progress percentage\n"
            "   - Summarize completed work or the current blocker\n\n"
            "2. For task checklists (use create_artifact with type=\"task\", NOT \"walkthrough\"):\n"
            "   CREATE a task checklist at the START of work when:\n"
            "   - The task has 5+ distinct phases or steps\n"
            "   - Multiple files or systems are involved\n"
            "   - Work is estimated to take > 5 minutes\n"
            "   - User explicitly asks for a plan, checklist, or progress tracking\n\n"
            "   Example: create_artifact(type=\"task\", title=\"<project/feature> - Task Checklist\", content=\"...\")\n"
            "   - Always use a descriptive title (supports multiple task checklists; avoids generic filenames)\n\n"
            "   SKIP checklist creation when:\n"
            "   - It's a quick one-off fix (single file, < 2 minutes)\n"
            "   - Simple questions, explanations, or content writing\n"
            "   - Tasks with fewer than 5 steps\n"
            "   - Simple relay handoffs\n\n"
            "   UPDATE existing checklist: update_artifact(type=\"task\", content=\"...\") marking items [x].\n\n"
            "When in doubt, prefer doing the work over creating tracking overhead.\n"
        )

    def _apply_progress_protocol(self, instruction_text: str, role: Dict) -> str:
        if not instruction_text:
            return instruction_text

        prompt_file = (role.get("prompt_file") or "").strip().lower()
        if prompt_file == "raw.md":
            return instruction_text

        role_name = (role.get("name") or "").strip().lower()
        if role_name.startswith("raw model"):
            return instruction_text

        updated = instruction_text

        # Inject tool-usage directive even if older roles already contain the progress protocol.
        if self._tool_usage_header not in updated:
            updated = updated + self._tool_usage_block

        if self._progress_protocol_header not in updated:
            updated = updated + self._progress_protocol_block

        return updated
    
    def _is_relay_enabled(self) -> bool:
        """Check if relay is enabled in config.json."""
        try:
            if os.path.exists(self.config_path):
                with open(self.config_path, 'r', encoding='utf-8-sig') as f:
                    config = json.load(f)
                return config.get('relay_enabled', False)
        except Exception:
            pass
        return False
    
    def _load_roles(self) -> None:
        """Load roles from roles.json, create default if missing."""
        if os.path.exists(self.roles_path):
            try:
                with open(self.roles_path, 'r', encoding='utf-8-sig') as f:
                    self._roles = json.load(f)
                if isinstance(self._roles, dict) and len(self._roles) == 1 and isinstance(self._roles.get('roles'), list):
                    converted: Dict[str, Dict[str, Any]] = {}
                    for role in self._roles.get('roles', []):
                        if not isinstance(role, dict):
                            continue
                        role_id = role.get('id')
                        if not role_id:
                            continue
                        converted[role_id] = {
                            'name': role.get('name', role_id),
                            'description': role.get('description', ''),
                            'system_instruction': role.get('system_instruction', role.get('instruction', '')),
                            'prompt_file': role.get('prompt_file', ''),
                            'icon': role.get('icon', 'fa-robot'),
                            'color': role.get('color', 'text-gray-400')
                        }

                    if converted:
                        self._roles = converted
                        self._save_roles()
                print(f"✅ [AgentManager] Loaded {len(self._roles)} roles")
            except Exception as e:
                print(f"⚠️ [AgentManager] Error loading roles: {e}")
                self._roles = self._default_roles()
        else:
            self._roles = self._default_roles()
            self._save_roles()
            print("📝 [AgentManager] Created default roles.json")
        
        # Phase 20: Enforce locked status on protected roles after every load
        for role_id in LOCKED_ROLES:
            if role_id in self._roles:
                self._roles[role_id]['locked'] = True
    
    def _load_roster(self) -> None:
        """Load roster.json (create the default if missing) under the key
        store's lock, built whole and assigned once -- agent_roster_order."""
        load_roster(self)

    # Epic B (B2): new record fields with back-compat defaults. Lazy -- applied
    # in-memory on load; disk is rewritten only by normal save events. The
    # record stays FLAT (logical three-concern split; see the B2 plan header).
    _EPIC_B_FIELD_DEFAULTS = (
        ("capability_overrides", dict),  # L1 layer: axis -> user-declared value
        ("detection", dict),             # add-flow metadata (provider probe result)
    )

    def _ensure_epic_b_fields(self, agent: dict) -> dict:
        for field_name, factory in self._EPIC_B_FIELD_DEFAULTS:
            if field_name not in agent or agent[field_name] is None:
                agent[field_name] = factory()
        return agent

    def _default_roles(self) -> Dict:
        """Return default roles configuration."""
        return {
            "default": {
                "name": "Default (No Role)",
                "system_instruction": "",
                "icon": "fa-robot",
                "color": "text-gray-400"
            },
            "architect": {
                "name": "System Architect",
                "system_instruction": "You are a Senior Software Architect. Focus on clean code patterns, scalability, proper file structure, and separation of concerns.",
                "icon": "fa-building",
                "color": "text-blue-400"
            },
            "qa_engineer": {
                "name": "QA Specialist",
                "system_instruction": "You are a QA Engineer. Critically analyze code for edge cases, potential bugs, and suggest robust error handling.",
                "icon": "fa-bug",
                "color": "text-red-400"
            }
        }
    
    def _default_roster(self) -> Dict:
        """Return default roster configuration."""
        return {
            "active_agent_id": None,
            "active_role_id": "default",
            "agents": []
        }
    
    def _migrate_legacy_config(self) -> None:
        """
        Migrate API keys from legacy config.json to roster.json.
        Only runs if roster has no agents but config.json has providers.
        """
        if self._roster.get('agents') and len(self._roster['agents']) > 0:
            return  # Already have agents, skip migration
        
        if not os.path.exists(self.config_path):
            return
        
        try:
            with open(self.config_path, 'r', encoding='utf-8-sig') as f:
                config = json.load(f)
            
            providers = config.get('external_ai', {}).get('providers', {})
            if not providers:
                return
            
            print("🔄 [AgentManager] Migrating legacy providers to roster.json...")
            
            migrated_agents = []
            for provider_key, provider_data in providers.items():
                if provider_data.get('enabled') and provider_data.get('api_key'):
                    # Determine provider type
                    base_url = provider_data.get('base_url', '')
                    if 'anthropic' in base_url:
                        provider_type = 'anthropic'
                    elif 'openai' in base_url:
                        provider_type = 'openai'
                    elif 'generativelanguage.googleapis' in base_url:
                        provider_type = 'google'
                    elif 'deepseek' in base_url:
                        provider_type = 'deepseek'
                    else:
                        provider_type = 'openai'  # Default to OpenAI-compatible
                    
                    agent = {
                        "id": provider_key,
                        "name": provider_data.get('display_name', provider_key),
                        "provider": provider_type,
                        "model": provider_data.get('model', ''),
                        "api_key": provider_data.get('api_key', ''),
                        "identity_profile_id": "shared-default",
                        "base_url": provider_data.get('base_url', ''),
                        "color": provider_data.get('color', 'text-gray-400'),
                        "bg_color": provider_data.get('bg_color', 'bg-gray-500'),
                        "icon": "fa-robot",
                        "enabled": True
                    }
                    migrated_agents.append(agent)
            
            if migrated_agents:
                self._roster['agents'] = migrated_agents
                self._roster['active_agent_id'] = migrated_agents[0]['id']
                self._save_roster()
                print(f"✅ [AgentManager] Migrated {len(migrated_agents)} agents from config.json")
        
        except Exception as e:
            print(f"⚠️ [AgentManager] Migration failed: {e}")
    
    def _save_roster(self) -> None:
        """Save roster.json whole or not at all, never a pool model's key; then
        fill those keys again in memory (keypool-b1 folds 1 and 10)."""
        try:
            write_roster(self)
        except Exception as e:
            print(f"❌ [AgentManager] Failed to save roster: {e}")
        fill_pool_keys(self._roster, self.relay_dir)
    
    def _save_roles(self) -> None:
        """Save roles to roles.json (atomic: tmp + replace)."""
        try:
            dir_name = os.path.dirname(self.roles_path)
            fd, tmp_path = tempfile.mkstemp(dir=dir_name, suffix='.tmp')
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as f:
                    json.dump(self._roles, f, indent=2)
                os.replace(tmp_path, self.roles_path)
            except Exception:
                # Clean up temp file on failure
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
        except Exception as e:
            print(f"❌ [AgentManager] Failed to save roles: {e}")
    
    def reload(self) -> None:
        """Reload both configuration files from disk."""
        self._load_roles()
        self._load_roster()
    
    # ========== AGENT METHODS ==========
    
    def get_agent(self, agent_id: str) -> Optional[Dict]:
        """Get a specific agent by ID."""
        for agent in self._roster.get('agents', []):
            if agent['id'] == agent_id:
                return agent
        return None
    
    def get_agent_by_slug(self, slug: str) -> Optional[Dict]:
        """Get agent by slug (e.g. 'gem3')."""
        for agent in self._roster.get('agents', []):
            if agent.get('slug') == slug:
                return agent
        return None
    
    def get_active_agent(self) -> Optional[Dict]:
        """Get the currently active agent."""
        active_id = self._roster.get('active_agent_id')
        if active_id:
            return self.get_agent(active_id)
        # Fallback to first agent
        agents = self._roster.get('agents', [])
        return agents[0] if agents else None
    
    @roster_write
    def set_active_agent(self, agent_id) -> Tuple[bool, str]:
        """Set the active agent by ID.

        Sprint 12.7 HOTFIX-no-model-server-sync 2026-05-22: empty
        string or None explicitly CLEARS the active agent.  Frontend
        switchTarget posts agent_id="" when user picks the
        "-- No Model Selected --" sentinel; clearing roster.json
        active_agent_id ensures next-boot restoration correctly
        resolves to the sentinel instead of restoring the prior
        real agent.

        Returns:
            (success, message) — rejects summarizer agents with a
            clear error; treats empty/null agent_id as a successful
            clear operation.
        """
        # Empty/None agent_id -> clear active agent (sentinel state)
        if not agent_id or (isinstance(agent_id, str) and not agent_id.strip()):
            self._roster['active_agent_id'] = None
            self._save_roster()
            print(f"✅ [AgentManager] Active agent cleared (no model selected)")
            return True, "cleared"

        agent = self.get_agent(agent_id)
        if not agent:
            return False, f"Agent '{agent_id}' not found"
        if agent.get('is_summarizer'):
            print(f"🚫 [AgentManager] Rejected: cannot set summarizer agent '{agent_id}' as active chat agent")
            return False, "Summarizer agents cannot be used for chat"
        self._roster['active_agent_id'] = agent_id
        self._save_roster()
        print(f"✅ [AgentManager] Active agent set to: {agent_id}")
        return True, "success"
    
    def list_agents(self, redact_keys: bool = True, include_disabled: bool = False) -> List[Dict]:
        """
        List all agents with optional key redaction for frontend.
        
        Args:
            redact_keys: If True, replace API keys with "***" for security
            include_disabled: If True, include disabled agents (for settings UI)
        """
        # LIVE SCAN: Force reload from disk to ensure UI and Bouncer see updates
        self._load_roster()
        
        agents = []
        for agent in self._roster.get('agents', []):
            # Skip disabled agents unless explicitly requested
            if not include_disabled and not agent.get('enabled', True):
                continue
            # Epic B (B2): defensive back-compat default (belt-and-suspenders;
            # _load_roster already applied it on the LIVE SCAN above).
            self._ensure_epic_b_fields(agent)
            agent_copy = agent.copy()
            if redact_keys and agent_copy.get('api_key'):
                key = agent_copy['api_key']
                if len(key) > 8:
                    agent_copy['api_key'] = key[:4] + '***' + key[-4:]
                else:
                    agent_copy['api_key'] = '***'
            agents.append(agent_copy)
        return agents
    
    def _is_name_unique(self, name: str, exclude_id: str = None) -> bool:
        """
        Phase 16: Check if an agent name is unique (case-insensitive).
        
        Args:
            name: The name to check
            exclude_id: Agent ID to exclude from check (for updates)
        
        Returns:
            True if name is unique, False if duplicate exists
        """
        name_lower = name.lower().strip()
        for agent in self._roster.get('agents', []):
            if exclude_id and agent['id'] == exclude_id:
                continue
            if agent['name'].lower().strip() == name_lower:
                return False
        return True
    
    def _validate_parameters(self, params: Dict[str, Any], provider: str, model: str) -> Dict[str, Any]:
        """
        Validate agent parameters based on provider capabilities.
        
        Args:
            params: Raw parameters dict from client
            provider: Provider name
            model: Model identifier
            
        Returns:
            Validated parameters dict
        """
        valid: Dict[str, Any] = {}

        # Universal params
        # Temperature: B3c collapses the "second capability truth". The pre-B3c
        # fixed 2.0 clamp baked a WRONG per-model max into the persisted+wired
        # parameters and drifted from the capability layer's per-model
        # temperature_max. Read the resolved profile instead: clamp to the
        # MODEL's max; a model that ignores temperature (temperature_supported
        # False) DROPS the param entirely -- the honest gate (ADR-026), never a
        # silent clamp to a wrong max. effective_max mirrors the SEALED B3a view
        # (model_router.get_model_config:287) EXACTLY -- temperature_max if
        # temperature_supported else None (ADR-054 pt-5; deepseek-reasoner
        # resolves temperature_max=2.0 floor WITH temperature_supported=False,
        # so the None-signal is temperature_supported, not temperature_max).
        if "temperature" in params:
            try:
                t = float(params["temperature"])
            except (ValueError, TypeError):
                t = None
            if t is not None:
                from server.engine_rebuild.capabilities import resolve
                profile = resolve(model, {"provider": provider, "model": model})
                effective_max = (
                    profile.temperature_max if profile.temperature_supported else None
                )
                if effective_max is not None:
                    valid["temperature"] = max(0.0, min(effective_max, t))
                # else: model ignores temperature -> honest strip (omit from valid)

        if "max_tokens" in params:
            try:
                mt = int(params["max_tokens"])
                # Keep a sane lower bound; provider-specific caps are applied below.
                valid["max_tokens"] = max(1, mt)
            except:
                pass

        if "web_search_allowed_domains" in params:
            raw = params["web_search_allowed_domains"]
            if isinstance(raw, list):
                cleaned = [str(d).strip() for d in raw if str(d).strip()]
                if cleaned:
                    valid["web_search_allowed_domains"] = cleaned[:50]

        if "web_search_blocked_domains" in params:
            raw = params["web_search_blocked_domains"]
            if isinstance(raw, list):
                cleaned = [str(d).strip() for d in raw if str(d).strip()]
                if cleaned:
                    valid["web_search_blocked_domains"] = cleaned[:50]

        # Provider specific
        if provider == "openai":
            if "response_format" in params:
                valid["response_format"] = params["response_format"]

            # TODO: EXTRACT (the provider whitelists of _validate_parameters; file over the sec-9 ceiling)
            if "reasoning_effort" in params:
                val = str(params["reasoning_effort"]).lower().strip()
                # reasonday-d4: every OpenAI reasoning word (gpt-5's minimal
                # was turned into none); the request keeps only the model's own.
                allowed = {"none", "minimal", "low", "medium", "high", "xhigh", "max"}
                valid["reasoning_effort"] = val if val in allowed else "none"

            if "vocal_enabled" in params:
                valid["vocal_enabled"] = bool(params["vocal_enabled"])
            if valid.get("vocal_enabled") and "vocal_voice" in params:
                voice = str(params["vocal_voice"]).lower().strip()
                allowed_voices = {"alloy", "echo", "fable", "onyx", "nova", "shimmer"}
                valid["vocal_voice"] = voice if voice in allowed_voices else "alloy"
        
        elif provider == "anthropic":
            if "thinking" in params:
                valid["thinking"] = params["thinking"]
            if "budget_tokens" in params:
                valid["budget_tokens"] = params["budget_tokens"]

            if "extended_thinking_enabled" in params:
                valid["extended_thinking_enabled"] = bool(params["extended_thinking_enabled"])
            if "reasoning_effort" in params:
                val = str(params["reasoning_effort"]).lower().strip()
                # xhigh: Opus 5.5 / Opus 5 list it (settingslift S5); the
                # request drops it for a model that does not
                # (effort_system.resolve_request_effort).
                allowed = {"low", "medium", "high", "xhigh", "max"}
                valid["reasoning_effort"] = val if val in allowed else "high"
                
        elif provider == "xai":
            # Grok specific
            if "max_turns" in params:
                try:
                    mt = int(params["max_turns"])
                    valid["max_turns"] = max(1, min(10, mt)) # Cap at 10 for safety
                except:
                    pass
            if "reasoning_effort" in params:
                val = str(params["reasoning_effort"]).lower().strip()
                # reasonday-d4: the roster saves the model's own xAI words
                # (medium and xhigh were turned into "regular", which no
                # request reads); the request keeps only the ones its row lists.
                allowed = {"regular", "minimal", "low", "medium", "high", "xhigh", "max"}
                valid["reasoning_effort"] = val if val in allowed else "regular"

        elif provider in ("google", "vertex"):
            # vertex serves the SAME Gemini family (LA live-caught 2026-07-12:
            # a vertex agent's thinking_level was silently dropped here -- the
            # missing vertex arm meant Google-family params never persisted for
            # provider-vertex records; same family-mapping class as known_models
            # vertex->google and the publishers/ chat routing).
            if "thinking_enabled" in params:
                valid["thinking_enabled"] = bool(params["thinking_enabled"])

            if "thinking_level" in params:
                val = str(params["thinking_level"]).lower().strip()
                allowed = {"minimal", "low", "medium", "high"}
                valid["thinking_level"] = val if val in allowed else "high"

            if "thinking_budget" in params:
                try:
                    tb = int(params["thinking_budget"])
                    valid["thinking_budget"] = max(1024, min(32768, tb))
                except:
                    pass

            if "google_image_model" in params:
                val = str(params["google_image_model"]).strip()
                allowed = {"gemini-2.5-flash-image", "gemini-3-pro-image-preview"}
                if val in allowed:
                    valid["google_image_model"] = val
        
        elif provider == "claude_code":
            # T10: Claude Code SDK parameters
            if "claude_code_model" in params:
                val = str(params["claude_code_model"]).strip()
                allowed = {"default", "sonnet", "opus", "haiku"}
                valid["claude_code_model"] = val if val in allowed else "default"

            if "claude_code_effort" in params:
                val = params["claude_code_effort"]
                if val is None:
                    valid["claude_code_effort"] = None
                else:
                    val = str(val).lower().strip()
                    allowed = {"low", "medium", "high", "max"}
                    valid["claude_code_effort"] = val if val in allowed else None

            if "claude_code_thinking" in params:
                valid["claude_code_thinking"] = bool(params["claude_code_thinking"])

            if "claude_code_thinking_budget" in params:
                try:
                    tb = int(params["claude_code_thinking_budget"])
                    valid["claude_code_thinking_budget"] = max(1000, min(100000, tb))
                except (ValueError, TypeError):
                    pass

            if "claude_code_fast_mode" in params:
                valid["claude_code_fast_mode"] = bool(params["claude_code_fast_mode"])

            if "claude_code_max_turns" in params:
                try:
                    mt = int(params["claude_code_max_turns"])
                    valid["claude_code_max_turns"] = max(1, min(50, mt))
                except (ValueError, TypeError):
                    pass

            # Preserve role_selection_mode (set by personality role dropdown, not this form)
            if "role_selection_mode" in params:
                valid["role_selection_mode"] = params["role_selection_mode"]

        elif provider == "deepseek":
            # DeepSeek specific
            # For deepseek-reasoner: logprobs/top_logprobs cause errors, temperature is ignored
            # Strip these params for thinking mode models
            is_reasoner = "reasoner" in model.lower()
            
            # V3 (deepseek-chat) has max_tokens cap of 8192
            # R1 (deepseek-reasoner) supports up to 64000
            if "max_tokens" in valid:
                if is_reasoner:
                    valid["max_tokens"] = min(valid["max_tokens"], 64000)
                else:
                    # V3 cap at 8192
                    if valid["max_tokens"] > 8192:
                        print(f"⚙️ [DeepSeek V3] Capping max_tokens from {valid['max_tokens']} to 8192 (API limit)")
                        valid["max_tokens"] = 8192
            
            if not is_reasoner:
                # Only non-reasoner models support these
                if "top_p" in params:
                    try:
                        tp = float(params["top_p"])
                        valid["top_p"] = max(0.0, min(1.0, tp))
                    except:
                        pass
                if "frequency_penalty" in params:
                    try:
                        fp = float(params["frequency_penalty"])
                        valid["frequency_penalty"] = max(-2.0, min(2.0, fp))
                    except:
                        pass
                if "presence_penalty" in params:
                    try:
                        pp = float(params["presence_penalty"])
                        valid["presence_penalty"] = max(-2.0, min(2.0, pp))
                    except:
                        pass
            # B3c seal-revision (Spec finding): the old is_reasoner
            # `valid.pop("temperature")` was removed -- the capability-gated
            # temperature branch above is now the SOLE authority (ADR-026):
            # deepseek-reasoner resolves temperature_supported=False, so the honest
            # gate already strips it (and strips by ACTUAL capability, not a
            # name-substring, so a temperature-supporting reasoner correctly keeps
            # it). Removing the redundant pop un-masks
            # test_temperature_stripped_when_model_ignores_it.

        from server.agent_parameter_knobs import merge_universal_knobs
        merge_universal_knobs(params, valid)
        return valid
    
    @roster_write
    def add_agent(self, agent_data: Dict) -> Tuple[bool, str]:
        """
        Add a new agent to the roster.
        
        Args:
            agent_data: Dict with id, name, provider, model, api_key, etc.
        
        Returns:
            (success, message)
        """
        from server.engine.identity.profile_binding import apply_agent_identity_profile_defaults

        agent_data = apply_agent_identity_profile_defaults(agent_data)
        # The required fields (a key pool satisfies the key), the B2 capability
        # fields, the Google Cloud project id and the pool choice, checked BEFORE
        # persisting -- in their own module (agent_manager is over the Section 9
        # hard ceiling; keypool-b1 fold 2 moved the required check out too).
        from server.agent_record_validation import checked_record_fields, missing_field, saved_record
        msg = missing_field(agent_data)
        ok, msg = (False, msg) if msg else checked_record_fields(agent_data, self._roster)
        if not ok:
            return False, msg

        # Check for duplicate ID
        if self.get_agent(agent_data['id']):
            return False, f"Agent with ID '{agent_data['id']}' already exists"
        
        # Phase 16: Check for duplicate name
        if not self._is_name_unique(agent_data['name']):
            return False, f"Agent name '{agent_data['name']}' already exists. Please choose a unique name (e.g., {agent_data['name']} - Personal)."
        
        # Phase 32: Validate and set parameters
        parameters = self._validate_parameters(agent_data.get('parameters', {}), agent_data['provider'], agent_data['model'])
        
        # Dynamic Relay Tag System: Auto-generate slug if not provided
        slug = agent_data.get('slug')
        if not slug:
            slug = self.generate_unique_slug(agent_data['name'])
            print(f"🏷️ [AgentManager] Auto-generated slug: '{slug}' for '{agent_data['name']}'")
        else:
            # Validate provided slug
            is_valid, error = self.validate_slug(slug)
            if not is_valid:
                return False, error
            # Check collision
            has_collision, conflicting = self.check_slug_collision(slug, None)
            if has_collision:
                return False, f"Relay Tag '{slug}' is already used by {conflicting}"
        
        agent = saved_record(agent_data, slug, parameters, self._get_default_base_url(agent_data['provider']))
        self._roster['agents'].append(agent)
        self._save_roster()
        return True, f"Agent '{agent['name']}' added successfully"
    
    @roster_write
    def update_agent(self, agent_id: str, updates: Dict) -> Tuple[bool, str]:
        """
        Update an existing agent.
        
        Args:
            agent_id: ID of agent to update
            updates: Dict of fields to update
        
        Returns:
            (success, message)
        """
        from server.engine.identity.profile_binding import normalize_identity_profile_update

        updates = normalize_identity_profile_update(updates)
        for i, agent in enumerate(self._roster.get('agents', [])):
            if agent['id'] == agent_id:
                # Don't allow changing ID
                updates.pop('id', None)
                
                # Phase 16: Check for duplicate name if name is being updated
                if 'name' in updates:
                    new_name = updates['name']
                    if not self._is_name_unique(new_name, exclude_id=agent_id):
                        return False, f"Agent name '{new_name}' already exists. Please choose a unique name (e.g., {new_name} - Custom)."
                
                # Dynamic Relay Tag System: Validate and check collision for slug updates
                if 'slug' in updates:
                    new_slug = updates['slug']
                    # Validate format
                    is_valid, error = self.validate_slug(new_slug)
                    if not is_valid:
                        return False, error
                    # Check collision
                    has_collision, conflicting = self.check_slug_collision(new_slug, agent_id)
                    if has_collision:
                        return False, f"Relay Tag '{new_slug}' is already used by {conflicting}"
                    print(f"✅ [AgentManager] Slug validated: '{new_slug}' for {agent.get('name')}")
                
                # Phase 32: Validate parameters if being updated
                if 'parameters' in updates:
                    provider = updates.get('provider', agent.get('provider'))
                    model = updates.get('model', agent.get('model'))
                    updates['parameters'] = self._validate_parameters(updates['parameters'], provider, model)

                    # Sync root model field for claude_code so the agent card
                    # displays the active alias (opus/sonnet/haiku/default) rather
                    # than a stale hardcoded model ID from agent creation.
                    if provider == 'claude_code':
                        alias = updates['parameters'].get('claude_code_model', 'default')
                        updates['model'] = alias

                # Epic B5-i: same write-time bound on updates carrying the B2
                # capability fields (add + update are BOTH first-writer paths for
                # capability_overrides / detection). Reject before persisting.
                from server.agent_record_validation import checked_record_fields
                ok, msg = checked_record_fields(updates, self._roster, agent)  # + project id, pool choice
                if not ok:
                    return False, msg

                self._roster['agents'][i].update(updates)
                self._save_roster()
                return True, f"Agent '{agent_id}' updated"
        return False, f"Agent '{agent_id}' not found"
    
    @roster_write
    def update_agent_role(self, agent_id: str, role_id: str) -> Tuple[bool, str]:
        """
        Update the role_id for a specific agent.
        
        Phase 15: Handles the '__auto__' sentinel value from the UI.
        When '__auto__' is selected, sets role_selection_mode: 'auto' in
        agent parameters and keeps role_id as 'default'.
        
        Summarizer: Handles the '__summarizer__' sentinel value.
        Only one agent may be the summarizer at a time. When assigned,
        all other agents have is_summarizer cleared.
        
        When a specific role is selected, removes role_selection_mode
        from parameters to disable dynamic selection.
        
        Args:
            agent_id: ID of agent to update
            role_id: New role ID to assign, '__auto__', or '__summarizer__'
        
        Returns:
            (success, message)
        """
        for i, agent in enumerate(self._roster.get('agents', [])):
            if agent['id'] == agent_id:
                # Ensure parameters dict exists
                if 'parameters' not in self._roster['agents'][i]:
                    self._roster['agents'][i]['parameters'] = {}
                
                if role_id == '__auto__':
                    # Phase 15: Enable dynamic role selection
                    self._roster['agents'][i]['role_id'] = 'default'
                    self._roster['agents'][i]['parameters']['role_selection_mode'] = 'auto'
                    self._roster['agents'][i].pop('is_summarizer', None)
                    self._save_roster()
                    return True, f"Agent '{agent_id}' dynamic role selection enabled"
                elif role_id == '__summarizer__':
                    # Single-select enforcement: clear is_summarizer from ALL agents
                    for j, other in enumerate(self._roster.get('agents', [])):
                        self._roster['agents'][j].pop('is_summarizer', None)
                    # Mark this agent as the summarizer
                    self._roster['agents'][i]['is_summarizer'] = True
                    self._roster['agents'][i]['parameters'].pop('role_selection_mode', None)
                    self._save_roster()
                    agent_name = self._roster['agents'][i].get('name', agent_id)
                    print(f"📝 [AgentManager] Summarizer assigned to: {agent_name}")
                    return True, f"Agent '{agent_name}' is now the Summarizer"
                else:
                    # Manual role: set role_id, remove dynamic selection and summarizer flag
                    self._roster['agents'][i]['role_id'] = role_id
                    self._roster['agents'][i]['parameters'].pop('role_selection_mode', None)
                    self._roster['agents'][i].pop('is_summarizer', None)
                    self._save_roster()
                    return True, f"Agent '{agent_id}' role updated to '{role_id}'"
        return False, f"Agent '{agent_id}' not found"
    
    @roster_write
    def delete_agent(self, agent_id: str) -> Tuple[bool, str]:
        """Delete an agent from the roster."""
        agents = self._roster.get('agents', [])
        for i, agent in enumerate(agents):
            if agent['id'] == agent_id:
                del self._roster['agents'][i]
                # Sprint 12.7 HOTFIX-delete-clear-active 2026-05-22: if the
                # deleted agent was active, clear active_agent_id to None
                # (sentinel state) rather than auto-switching to "first
                # available".  Auto-switch was the source of the LA-reported
                # regression where deleting the active model produced UI
                # sentinel + roster.active_agent_id = <stale-deleted-id> on
                # next refresh, which loadAgentsAndRoles then resolved to
                # the first remaining real agent (Gemini 3 Pro fallback).
                # Caller mirrors agent="" to session_state.json via
                # control_plane (matches HOTFIX-no-model-server-sync
                # 79e06b3 null-clear semantics).
                if self._roster.get('active_agent_id') == agent_id:
                    self._roster['active_agent_id'] = None
                self._save_roster()
                return True, f"Agent '{agent_id}' deleted"
        return False, f"Agent '{agent_id}' not found"
    
    def get_summarizer_agent(self) -> Optional[Dict]:
        """
        Get the agent designated as the summarizer.
        
        Returns:
            Agent dict with full (unredacted) data, or None if no summarizer is set.
        """
        self._load_roster()
        for agent in self._roster.get('agents', []):
            if agent.get('is_summarizer') and agent.get('enabled', True):
                return agent
        return None
    
    def list_unique_keys(self) -> List[Dict]:
        """
        List all unique API keys across agents, grouped for the key management UI.
        
        Returns:
            List of dicts with: key_preview, provider, agent_ids, agent_names, agent_models
        """
        self._load_roster()
        key_map: Dict[str, Dict] = {}
        for agent in self._roster.get('agents', []):
            raw_key = agent.get('api_key', '')
            if not raw_key or agent.get('api_key_pool'):  # keypool-b1: the pool's key, not its own
                continue
            if raw_key not in key_map:
                # Redact for display
                if len(raw_key) > 8:
                    preview = raw_key[:4] + '***' + raw_key[-4:]
                else:
                    preview = '***'
                key_map[raw_key] = {
                    'key_preview': preview,
                    'provider': agent.get('provider', 'unknown'),
                    'agent_ids': [],
                    'agent_names': [],
                    'agent_models': [],
                }
            key_map[raw_key]['agent_ids'].append(agent['id'])
            key_map[raw_key]['agent_names'].append(agent.get('name', agent['id']))
            key_map[raw_key]['agent_models'].append(agent.get('model', 'unknown'))
        return list(key_map.values())
    
    @roster_write
    def delete_api_key_cascade(self, key_preview: str) -> Tuple[bool, str]:
        """
        Delete an API key from all agents that use it (cascade delete).
        
        Matches by redacted key preview to avoid sending raw keys over the wire.
        
        Args:
            key_preview: The redacted key preview (e.g., 'sk-1***abcd')
        
        Returns:
            (success, message)
        """
        self._load_roster()
        affected = []
        for i, agent in enumerate(self._roster.get('agents', [])):
            raw_key = agent.get('api_key', '')
            if not raw_key or agent.get('api_key_pool'):  # keypool-b1: the pool's key, not its own
                continue
            # Build the same redacted preview
            if len(raw_key) > 8:
                preview = raw_key[:4] + '***' + raw_key[-4:]
            else:
                preview = '***'
            if preview == key_preview:
                self._roster['agents'][i]['api_key'] = ''
                affected.append(agent.get('name', agent['id']))
        
        if not affected:
            return False, f"No agents found with key '{key_preview}'"
        
        self._save_roster()
        names = ', '.join(affected)
        print(f"🗑️ [AgentManager] API key '{key_preview}' removed from: {names}")
        return True, f"Key removed from {len(affected)} agent(s): {names}"
    
    def _get_default_base_url(self, provider: str) -> str:
        """Get default base URL for a provider."""
        defaults = {
            'openai': 'https://api.openai.com/v1',
            'anthropic': 'https://api.anthropic.com/v1',
            'google': 'https://generativelanguage.googleapis.com/v1beta',
            'deepseek': 'https://api.deepseek.com/v1',
            'claude_code': 'sdk://claude-code',  # T10: sentinel — no HTTP transport
            # B6-a2 local classes: loopback defaults so a local agent added with no
            # base_url never inherits the OpenAI cloud fallback below (the a1-CQ
            # cloud-fallback trap). openai_compat has no sensible default -- the
            # operator's custom base_url is required, so it maps to '' (empty),
            # NOT the cloud fallback.
            'ollama': 'http://localhost:11434',
            'lmstudio': 'http://localhost:1234',
            'openai_compat': '',
        }
        return defaults.get(provider, 'https://api.openai.com/v1')
    
    # ========== ROLE METHODS ==========
    
    def get_role(self, role_id: str) -> Optional[Dict]:
        """Get a specific role by ID."""
        return self._roles.get(role_id)
    
    def get_active_role(self) -> Tuple[str, Dict]:
        """Get the currently active role ID and data."""
        active_id = self._roster.get('active_role_id', 'default')
        role = self._roles.get(active_id, self._roles.get('default', {}))
        return active_id, role
    
    @roster_write
    def set_active_role(self, role_id: str) -> bool:
        """Set the active role by ID."""
        if role_id in self._roles:
            self._roster['active_role_id'] = role_id
            self._save_roster()
            print(f"✅ [AgentManager] Active role set to: {role_id}")
            return True
        return False
    
    def list_roles(self, include_disabled: bool = True) -> List[Dict]:
        """List all available roles with their metadata."""
        roles = []
        for role_id, role_data in self._roles.items():
            is_enabled = role_data.get('enabled', True)
            if not include_disabled and not is_enabled:
                continue
            has_file = bool(role_data.get('prompt_file'))
            has_inline = bool(role_data.get('system_instruction'))
            roles.append({
                "id": role_id,
                "name": role_data.get('name', role_id),
                "description": role_data.get('description', ''),
                "icon": role_data.get('icon', 'fa-robot'),
                "color": role_data.get('color', 'text-gray-400'),
                "has_instruction": has_file or has_inline,
                "prompt_file": role_data.get('prompt_file', ''),
                "locked": role_data.get('locked', False),
                "enabled": is_enabled,
            })
        return roles
    
    def add_role(self, role_id: str, role_data: Dict) -> Tuple[bool, str]:
        """Add a new role with validation."""
        if not role_id or not ROLE_ID_PATTERN.match(role_id):
            return False, f"Invalid role ID '{role_id}'. Must be lowercase alphanumeric with hyphens/underscores, 1-64 chars."
        if role_id in self._roles:
            return False, f"Role '{role_id}' already exists"
        
        instruction = role_data.get('system_instruction', '')
        if len(instruction) > MAX_SYSTEM_INSTRUCTION_LENGTH:
            return False, f"System instruction exceeds {MAX_SYSTEM_INSTRUCTION_LENGTH} character limit"
        
        before = None
        new_role = {
            "name": role_data.get('name', role_id),
            "description": role_data.get('description', ''),
            "system_instruction": instruction,
            "prompt_file": role_data.get('prompt_file', ''),
            "icon": role_data.get('icon', 'fa-robot'),
            "color": role_data.get('color', 'text-gray-400'),
            "locked": False,
            "enabled": role_data.get('enabled', True),
        }
        self._roles[role_id] = new_role
        self._save_roles()
        self._append_role_audit('create', role_id, before=before, after=new_role, actor=role_data.get('_actor', 'user'), reason=role_data.get('_reason', ''))
        return True, f"Role '{role_id}' added"
    
    def update_role(self, role_id: str, updates: Dict) -> Tuple[bool, str]:
        """Update an existing role (locked roles are rejected)."""
        if role_id not in self._roles:
            return False, f"Role '{role_id}' not found"
        if self._roles[role_id].get('locked'):
            return False, f"Role '{role_id}' is locked and cannot be modified"
        
        instruction = updates.get('system_instruction')
        if instruction is not None and len(instruction) > MAX_SYSTEM_INSTRUCTION_LENGTH:
            return False, f"System instruction exceeds {MAX_SYSTEM_INSTRUCTION_LENGTH} character limit"
        
        # Never allow updating the locked field via this method
        updates.pop('locked', None)
        
        before = dict(self._roles[role_id])
        self._roles[role_id].update(updates)
        after = dict(self._roles[role_id])
        self._save_roles()
        self._append_role_audit('update', role_id, before=before, after=after, actor=updates.get('_actor', 'user'), reason=updates.get('_reason', ''))
        return True, f"Role '{role_id}' updated"
    
    @roster_write
    def delete_role(self, role_id: str, actor: str = 'user', reason: str = '') -> Tuple[bool, str]:
        """Delete a role (locked roles are rejected)."""
        if role_id not in self._roles:
            return False, f"Role '{role_id}' not found"
        if self._roles[role_id].get('locked'):
            return False, f"Role '{role_id}' is locked and cannot be deleted"
        
        before = dict(self._roles[role_id])
        del self._roles[role_id]
        # If deleted role was active, switch to default
        if self._roster.get('active_role_id') == role_id:
            self._roster['active_role_id'] = 'default'
            self._save_roster()
        self._save_roles()
        self._append_role_audit('delete', role_id, before=before, after=None, actor=actor, reason=reason)
        # Reset any agents using the deleted role to default
        affected = self.reset_orphaned_role_assignments()
        suffix = ""
        if affected:
            suffix = f" ({len(affected)} model(s) reset to default: {', '.join(affected)})"
        return True, f"Role '{role_id}' deleted{suffix}"

    @roster_write
    def reset_orphaned_role_assignments(self):
        """Reset agents whose role_id no longer exists in the role roster.

        Returns a list of agent display names that were reset to 'default'.
        Called after role deletion AND after roles.json is restored by revert.
        """
        available_roles = set(self._roles.keys())
        affected = []
        agents = self._roster.get('agents', [])
        changed = False
        for agent in agents:
            rid = agent.get('role_id', 'default')
            if rid != 'default' and rid not in available_roles:
                agent['role_id'] = 'default'
                affected.append(agent.get('name') or agent.get('id', 'unknown'))
                changed = True
        if changed:
            self._save_roster()
        return affected

    # ========== PHASE 20: PROMPT CRUD ==========
    
    def _validate_prompt_path(self, filename: str) -> bool:
        """Ensure prompt file path is safe and under relay/prompts/."""
        if not filename:
            return False
        normalized = os.path.normpath(filename)
        if '..' in normalized or os.path.isabs(normalized):
            return False
        full_path = os.path.join(self.prompts_dir, normalized)
        from server.pathguard import is_within
        return is_within(self.prompts_dir, full_path)
    
    def get_role_prompt(self, role_id: str) -> Tuple[bool, str, str]:
        """
        Get prompt content for a role.
        
        Returns:
            (success, content, source) where source is 'file', 'inline', 'empty', or 'not_found'
        """
        if role_id not in self._roles:
            return False, "", "not_found"
        role = self._roles[role_id]
        if role.get('prompt_file'):
            if not self._validate_prompt_path(role['prompt_file']):
                return False, "", "invalid_path"
            prompt_path = os.path.join(self.prompts_dir, role['prompt_file'])
            if os.path.exists(prompt_path):
                try:
                    with open(prompt_path, 'r', encoding='utf-8') as f:
                        return True, f.read(), "file"
                except Exception as e:
                    return False, str(e), "read_error"
        if role.get('system_instruction'):
            return True, role['system_instruction'], "inline"
        return True, "", "empty"
    
    def save_role_prompt(self, role_id: str, content: str, actor: str = 'user') -> Tuple[bool, str]:
        """
        Save prompt content for a role (atomic write).
        
        If role has prompt_file, writes to that file.
        Otherwise, saves as system_instruction in roles.json.
        """
        if role_id not in self._roles:
            return False, f"Role '{role_id}' not found"
        if self._roles[role_id].get('locked'):
            return False, f"Role '{role_id}' is locked and cannot be modified"
        if len(content) > MAX_SYSTEM_INSTRUCTION_LENGTH:
            return False, f"Prompt content exceeds {MAX_SYSTEM_INSTRUCTION_LENGTH} character limit"
        
        role = self._roles[role_id]
        if role.get('prompt_file'):
            if not self._validate_prompt_path(role['prompt_file']):
                return False, "Invalid prompt file path"
            prompt_path = os.path.join(self.prompts_dir, role['prompt_file'])
            try:
                os.makedirs(os.path.dirname(prompt_path), exist_ok=True)
                fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(prompt_path), suffix='.tmp')
                try:
                    with os.fdopen(fd, 'w', encoding='utf-8') as f:
                        f.write(content)
                    os.replace(tmp_path, prompt_path)
                except Exception:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
                    raise
                self._append_role_audit('prompt_update', role_id, before=None, after={"prompt_file": role['prompt_file'], "length": len(content)}, actor=actor)
                return True, f"Prompt file '{role['prompt_file']}' updated"
            except Exception as e:
                return False, f"Failed to write prompt file: {e}"
        else:
            before_instruction = role.get('system_instruction', '')
            role['system_instruction'] = content
            self._save_roles()
            self._append_role_audit('prompt_update', role_id, before={"length": len(before_instruction)}, after={"length": len(content)}, actor=actor)
            return True, "Inline system instruction updated"
    
    # ========== PHASE 20: AUDIT TRAIL ==========
    
    def _append_role_audit(self, action: str, role_id: str, before: Optional[Dict] = None, after: Optional[Dict] = None, actor: str = 'user', reason: str = '') -> None:
        """Append an entry to the role audit log (JSONL, rotation at 1000)."""
        try:
            entry = {
                "ts": datetime.now(timezone.utc).isoformat(),
                "actor": actor,
                "action": action,
                "role_id": role_id,
                "reason": reason,
            }
            if before is not None:
                entry["before"] = {k: v for k, v in before.items() if k not in ('_actor', '_reason')}
            if after is not None:
                entry["after"] = {k: v for k, v in after.items() if k not in ('_actor', '_reason')}
            
            # Read existing entries for rotation check
            entries: List[str] = []
            if os.path.exists(self.role_audit_path):
                try:
                    with open(self.role_audit_path, 'r', encoding='utf-8') as f:
                        for line in f:
                            line = line.strip()
                            if line:
                                entries.append(line)
                except Exception:
                    pass
            
            entries.append(json.dumps(entry, ensure_ascii=False))
            
            # Rotate if over limit
            if len(entries) > MAX_ROLE_AUDIT_ENTRIES:
                entries = entries[-MAX_ROLE_AUDIT_ENTRIES:]
            
            # Write atomically
            fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(self.role_audit_path) or '.', suffix='.tmp')
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as f:
                    for line in entries:
                        f.write(line + '\n')
                os.replace(tmp_path, self.role_audit_path)
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
        except Exception as e:
            print(f"⚠️ [AgentManager] Failed to append role audit: {e}")
    
    def get_role_audit(self, limit: int = 50) -> List[Dict]:
        """Read the role audit log (newest first)."""
        entries = []
        if not os.path.exists(self.role_audit_path):
            return entries
        try:
            with open(self.role_audit_path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            entries.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue
        except Exception as e:
            print(f"⚠️ [AgentManager] Failed to read role audit: {e}")
        entries.reverse()
        return entries[:limit]
    
    # ========== RELAY PROTOCOL (CENTRALIZED - SINGLE SOURCE OF TRUTH) ==========
    # All relay/handoff logic lives here. Other modules call these methods.
    # To change [!slug] format, edit ONLY this section.
    
    # The regex pattern for detecting handoff tags
    # The regex pattern for detecting handoff tags (modified to exclude loop-inducing words)
    RELAY_PATTERN = r'\[!(?!slug\]|agent\]|name\])([a-zA-Z0-9_-]+)\]'
    
    # The format template for handoff tags
    RELAY_FORMAT = "[!{slug}]"
    
    def get_relay_regex(self) -> str:
        """
        Return the regex pattern for handoff detection.
        Used by: server.py, agent_utils.py, index.html (via API)
        """
        return self.RELAY_PATTERN
    
    # [DELETED] get_relay_directory - Legacy method removed in Phase 7.4 Unification
    
    def get_valid_slugs(self) -> list:
        """
        Return list of all valid agent slugs for validation.
        Used by: server.py self-healing validator
        Excludes summarizer agents — they exist solely for checkpoint summarization.
        """
        agents = self._roster.get('agents', [])
        return [a.get('slug', '') for a in agents if a.get('enabled', True) and a.get('slug') and not a.get('is_summarizer')]
    
    def is_valid_slug(self, slug: str) -> bool:
        """
        Check if a slug exists in the active roster.
        Used by: server.py self-healing validator
        """
        return slug.lower() in [s.lower() for s in self.get_valid_slugs()]
    
    def generate_unique_slug(self, name: str, exclude_agent_id: str = None) -> str:
        """
        Generate a unique slug from an agent name.
        
        Rules:
        1. For Claude models: Use the model variant (opus, sonnet, haiku)
        2. For other models: Use first 3 letters + version numbers (gem3, gpt51)
        3. If that's taken, append a number (opus2, gem32, etc.)
        4. Slugs must be lowercase alphanumeric only
        
        Args:
            name: The agent name to generate slug from
            exclude_agent_id: Agent ID to exclude from collision check (for updates)
        
        Examples:
        - 'Claude Opus 4.5' -> 'opus'
        - 'GPT-5.1' -> 'gpt51'
        - 'Gemini 3 Pro' -> 'gem3'
        """
        import re
        
        if not name:
            return ""
        
        # Normalize: lowercase, remove special chars except spaces
        normalized = re.sub(r'[^a-z0-9\s]', '', name.lower())
        words = normalized.split()
        
        if not words:
            return ""
        
        # Extract numbers from original name (preserves decimals like 5.1 -> 51)
        numbers = ''.join(re.findall(r'\d+', name))
        
        # Strategy 1: Claude models - use variant name (opus, sonnet, haiku)
        claude_variants = ['opus', 'sonnet', 'haiku']
        base_slug = None
        for word in words:
            if word in claude_variants:
                base_slug = word
                break
        
        if not base_slug:
            # Strategy 2: First 3 letters + version numbers
            # 'Gemini 3 Pro' -> 'gem3', 'GPT-5.1' -> 'gpt51'
            first_word = words[0][:3] if words else ""
            if numbers:
                base_slug = first_word + numbers
            else:
                # No numbers - use first word truncated to 6 chars
                base_slug = words[0][:6] if words else "agent"
        
        # Get existing slugs (excluding the agent being updated)
        agents = self._roster.get('agents', [])
        existing_slugs = []
        for agent in agents:
            if exclude_agent_id and agent.get('id') == exclude_agent_id:
                continue
            slug = agent.get('slug', '')
            if slug:
                existing_slugs.append(slug.lower())
        
        # Ensure uniqueness
        slug = base_slug
        counter = 2
        while slug in existing_slugs:
            slug = f"{base_slug}{counter}"
            counter += 1
        
        return slug
    
    def validate_slug(self, slug: str) -> tuple:
        """
        Validate a slug format.
        
        Returns:
            (is_valid: bool, error_message: str or None)
        
        Rules:
        - Must be lowercase alphanumeric only (a-z, 0-9)
        - No spaces, hyphens, underscores, or special characters
        - Minimum 2 characters, maximum 20 characters
        """
        import re
        
        if not slug:
            return False, "Slug cannot be empty"
        
        if len(slug) < 2:
            return False, "Slug must be at least 2 characters"
        
        if len(slug) > 20:
            return False, "Slug must be 20 characters or less"
        
        if not re.match(r'^[a-z0-9]+$', slug):
            return False, "Slug must be lowercase alphanumeric only (a-z, 0-9)"
        
        return True, None
    
    def check_slug_collision(self, new_slug: str, agent_id: str) -> tuple:
        """
        Check if a slug would collide with an existing agent.
        
        Args:
            new_slug: The slug to check
            agent_id: The ID of the agent being updated (to allow keeping same slug)
        
        Returns:
            (has_collision: bool, conflicting_agent_name: str or None)
        """
        agents = self._roster.get('agents', [])
        
        for agent in agents:
            if agent.get('id') == agent_id:
                continue  # Skip self
            
            existing_slug = agent.get('slug', '').lower()
            if existing_slug == new_slug.lower():
                return True, agent.get('name', 'Unknown')
        
        return False, None
    
    @roster_write
    def update_agent_slug(self, agent_id: str, new_slug: str) -> tuple:
        """
        Update an agent's relay slug with validation.
        
        Args:
            agent_id: The ID of the agent to update
            new_slug: The new slug to set
        
        Returns:
            (success: bool, message: str)
        """
        # Step 1: Validate format
        is_valid, error = self.validate_slug(new_slug)
        if not is_valid:
            return False, error
        
        # Step 2: Check collision
        has_collision, conflicting = self.check_slug_collision(new_slug, agent_id)
        if has_collision:
            return False, f"Slug '{new_slug}' is already used by {conflicting}"
        
        # Step 3: Find and update agent
        agents = self._roster.get('agents', [])
        for agent in agents:
            if agent.get('id') == agent_id:
                old_slug = agent.get('slug', '')
                agent['slug'] = new_slug
                self._save_roster()
                print(f"✅ [AgentManager] Updated slug: '{old_slug}' -> '{new_slug}' for {agent.get('name')}")
                return True, f"Slug updated to '{new_slug}'"
        
        return False, f"Agent '{agent_id}' not found"
    
    def get_live_expert_directory(self, exclude_slug: str = None) -> str:
        """
        Build the 'Live Expert Directory' (Golden Table Format).
        This is the SINGLE SOURCE OF TRUTH for handoff tags.
        """
        # LIVE SCAN: Force reload from disk to ensure schema is always up-to-date
        self._load_roster()
        
        agents = self._roster.get('agents', [])
        
        # Header
        table_lines = [
            "| Agent Name | SUMMON TAG |",
            "| :--- | :--- |"
        ]
        
        has_entries = False
        
        for agent in agents:
            if not agent.get('enabled', True):
                continue
            # Summarizer agents are excluded — they exist solely for checkpoint summarization
            if agent.get('is_summarizer'):
                continue
            
            # PROMPT 7.3: ROBUST SLUG RETRIEVAL
            # 1. Check top-level (Standard Phase 7 format)
            slug = agent.get('slug')
            # 2. Check parameters (Fallback)
            if not slug:
                slug = agent.get('parameters', {}).get('slug')
            # 3. Sanitize
            if slug:
                slug = str(slug).strip()
                
            if slug and slug != exclude_slug:
                # GOLDEN TABLE FORMAT
                table_lines.append(f"| {agent.get('name', 'Unknown')} | `[!{slug}]` |")
                has_entries = True
        
        if not has_entries:
            return ""
        
        directory_table = "\n".join(table_lines)
        
        return f"""
{'=' * 60}
AUTHORITATIVE ROSTER (LIVE)
{'=' * 60}
{directory_table}

SYSTEM COMMAND: You are prohibited from using model names (e.g. !gpt-4o-mini) for handoffs.
You MUST use the exact string found in the SUMMON TAG column.
{'=' * 60}
"""
    
    def _get_timestamp(self):
        from datetime import datetime
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def get_valid_slugs(self) -> list:
        """Return list of all valid slugs for Bouncer validation.
        Excludes summarizer agents — they exist solely for checkpoint summarization."""
        self._load_roster() # Force Reload
        slugs = []
        for agent in self._roster.get('agents', []):
            if agent.get('enabled', True) and agent.get('slug') and not agent.get('is_summarizer'):
                slugs.append(agent['slug'])
        return slugs
    
    def get_protocol_hammer(self, model_name: str = "") -> str:
        """
        Return strict protocol instructions for lower-tier models.
        Models like Haiku need stronger reminders to follow the relay protocol.
        
        Args:
            model_name: Model name to check if it's a lower-tier model
        
        Returns:
            Strict protocol instructions or empty string for newer models
        """
        # Lower-tier models that need the "protocol hammer"
        lower_tier_models = ['haiku', 'gpt-3.5', 'gpt-4', 'claude-2', 'gemini-1']
        
        is_lower_tier = any(lt in model_name.lower() for lt in lower_tier_models)
        
        if is_lower_tier:
            return """
🔨🔨🔨 MANDATORY PROTOCOL COMPLIANCE 🔨🔨🔨
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Every agentic turn MUST end with EXACTLY ONE of:
1. A FINAL ANSWER (task complete - no more help needed)
2. A valid handoff tag like [!their_slug] (pick the best fit from EXPERT DIRECTORY)

Failing to pass the baton when the task is incomplete
is a CRITICAL SYSTEM FAILURE. You MUST choose one.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"""
        return ""
    
    def get_thinking_dialect(self, model: str = None, provider: str = None) -> str:
        """
        Get the appropriate thinking instruction based on model capabilities.
        
        TOTAL COGNITIVE IGNORANCE PROTOCOL:
        We do NOT mention any tag systems. The AI should have zero awareness
        of internal UI formatting. Simply tell it to reason naturally.
        """
        # PURE IGNORANCE: No mention of tags, bubbles, or formatting systems
        # The AI will use its native 2025 reasoning capabilities naturally
        return """
🧠 REASONING PROTOCOL:
Reason deeply and plan your steps using your native internal reasoning capabilities.
Think through complex problems step-by-step before responding.
Your reasoning process is automatically captured and displayed to the user.
"""
    
    def get_relay_instructions(self, provider: str = None, is_relay_chain: bool = False, model: str = None) -> str:
        """
        Return the complete handoff protocol instructions (RC-2 Telegraphic Format).
        This is the SINGLE SOURCE OF TRUTH for relay instructions.
        
        Args:
            provider: 'openai', 'google', 'anthropic' - affects instruction strength
            is_relay_chain: If True, adds state-aware context that agent is in a relay
            model: Model name for dynamic thinking dialect selection
        
        Used by: llm_bridge.py, loop.py, server.py relay handlers
        """
        # Phase 7.4: Directory removed from here. Injected separately via get_live_expert_directory.
        
        # OpenAI models have strong recency bias - use MUST language
        is_openai = provider and ('openai' in provider.lower() or 'gpt' in provider.lower())
        
        # RC-2: Build dynamic RELAY_READY line
        valid_slugs = self.get_valid_slugs()
        relay_ready = ", ".join([f"[!{s}]" for s in valid_slugs]) if valid_slugs else "[No agents available]"
        
        # State-aware context for relay chains (RC-2: Telegraphic)
        relay_state = ""
        if is_relay_chain:
            relay_state = """
STATUS: RELAY_ACTIVE (You were summoned by another AI agent)
CONTEXT: Your expertise has been invoked. Execute your specialty, then handoff if needed.
"""
        
        # DYNAMIC THINKING DIALECT - based on model capabilities
        native_thinking_rule = self.get_thinking_dialect(model=model, provider=provider)
        
        if is_openai:
            # ================================================================
            # RC-2: TELEGRAPHIC PROTOCOL (Positive Constraints)
            # OpenAI has strong recency bias - the LAST words matter most.
            # ================================================================
            return f"""
{'#' * 60}
PROTOCOL: HANDOFF (Transfer Control)
{'#' * 60}
{relay_state}
{native_thinking_rule}

{'=' * 60}
EXECUTION RULES (Positive Constraints)
{'=' * 60}

TRIGGER: Task Completion OR Expertise Exhaustion.
ACTION: Pick the best agent from EXPERT DIRECTORY above, then append [!their_slug] at the END.
CONSTRAINT: MUTUALLY EXCLUSIVE with tool calls (choose one).
FORMAT: [!<slug_from_directory>] at ABSOLUTE END of response.
WARNING: Never output "[!slug]" literally - replace with an actual slug from the directory!

EXAMPLES:
✓ "Analysis complete. Passing to Gemini.\\n\\n[!gem3]"
✓ "Code ready. Let GPT-5.1 handle it.\\n\\n[!gpt51]"
✗ "I'll use [!gem3] to check this" (tag must be at END)

RELAY_READY: {relay_ready}
{'=' * 60}
"""

        else:
            # Standard instructions for Gemini/Claude (RC-2 Telegraphic)
            return f"""
==================================================
PROTOCOL: HANDOFF (Transfer Control)
==================================================
{relay_state}
{native_thinking_rule}

TRIGGER: Task Completion OR Expertise Exhaustion.
ACTION: Pick the best agent from EXPERT DIRECTORY above, then append [!their_slug] at the END.
CONSTRAINT: MUTUALLY EXCLUSIVE with tool calls (choose one).
WARNING: Never output "[!slug]" literally - replace with an actual slug from the directory!

EXAMPLES:
✓ "I have completed the Python script. Handing off to the Reviewer.\\n[!gpt51]"
✗ "Let me call [!gem3] to help" (tag must be at END of response)

RELAY_READY: {relay_ready}
"""
    
    def build_relay_message(self, target_agent_name: str, history_summary: str, original_context: str, provider: str = None, model_name: str = None, target_slug: str = None) -> str:
        """
        Build the relay handoff message for a target agent.
        This is the SINGLE template for all relay messages.
        
        Args:
            target_agent_name: Name of the agent being summoned
            history_summary: Formatted conversation history
            original_context: Original relay context
            provider: 'openai', 'google', 'anthropic' - affects instruction placement
            model_name: Model name for protocol hammer detection
            target_slug: Slug of target agent (to exclude from directory)
        
        Used by: server.py relay handlers
        """
        # Get provider-aware instructions with relay chain context
        instructions = self.get_relay_instructions(provider=provider, is_relay_chain=True)
        
        # Get Live Expert Directory (excludes current agent to prevent self-handoff)
        live_directory = self.get_live_expert_directory(exclude_slug=target_slug)
        
        # Get Protocol Hammer for lower-tier models
        protocol_hammer = self.get_protocol_hammer(model_name=model_name or "")
        
        # OpenAI models: Put instructions at the BOTTOM (recency bias)
        is_openai = provider and ('openai' in provider.lower() or 'gpt' in provider.lower())
        
        if is_openai:
            # For OpenAI: Content first, CRITICAL instructions at the very end
            return f"""[RELAY HANDOFF TO {target_agent_name.upper()}]

You ({target_agent_name}) have been summoned by another AI agent.

═══════════════════════════════════════════════════════════════
CONVERSATION HISTORY:
═══════════════════════════════════════════════════════════════
{history_summary}

{original_context}

═══════════════════════════════════════════════════════════════
YOUR TASK:
═══════════════════════════════════════════════════════════════
1. Read the conversation above carefully
2. Respond naturally as {target_agent_name}
3. CRITICAL: Review the history. If the requested task is already complete/optimized, STOP.
4. If work remains, use a tag from VALID TAGS below to continue the relay chain

═══════════════════════════════════════════════════════════════
TOOLS (⚠️ CRITICAL):
═══════════════════════════════════════════════════════════════
You MUST use your NATIVE JSON tool calls: read_file, write_file, patch_file, run_command
⛔ DO NOT use XML-style <tool> or <patch> tags - they DO NOT WORK!
✅ Use the native function/tool calling mechanism provided by the API.

{instructions}
{protocol_hammer}

{live_directory}"""
        else:
            # For Gemini/Claude: Standard layout
            return f"""[RELAY HANDOFF TO {target_agent_name.upper()}]

You ({target_agent_name}) have been summoned by another AI agent.

═══════════════════════════════════════════════════════════════
CONVERSATION HISTORY:
═══════════════════════════════════════════════════════════════
{history_summary}

{original_context}

═══════════════════════════════════════════════════════════════
YOUR TASK:
═══════════════════════════════════════════════════════════════
1. Read the conversation above carefully
2. Respond naturally as {target_agent_name}
3. CRITICAL: Review the history. If the requested task is already complete/optimized, STOP.
4. If work remains, use a tag from VALID TAGS below to continue the relay chain

{instructions}

═══════════════════════════════════════════════════════════════
TOOLS (⚠️ CRITICAL):
═══════════════════════════════════════════════════════════════
You MUST use your NATIVE JSON tool calls: read_file, write_file, patch_file, run_command
⛔ DO NOT use XML-style <tool> or <patch> tags - they DO NOT WORK!
✅ Use the native function/tool calling mechanism provided by the API.

{protocol_hammer}
{live_directory}
NOW RESPOND TO THE CONVERSATION!"""
    
    def get_relay_config_for_frontend(self) -> dict:
        """
        Return relay configuration for frontend (index.html).
        Exposed via /api/relay/config endpoint.
        """
        agents = self._roster.get('agents', [])
        slug_map = {}
        for agent in agents:
            if agent.get('enabled', True) and agent.get('slug'):
                slug_map[agent['slug']] = agent['name']
        
        return {
            "pattern": self.RELAY_PATTERN,
            "format": self.RELAY_FORMAT,
            "slugs": slug_map
        }

    # ========== CONFIGURATION METHODS ==========
    
    def _format_available_agents(self, current_agent_id: str = None, relay_enabled: bool = True) -> str:
        """
        Format available agents list for injection into AI prompts.
        Now delegates to centralized get_relay_instructions().
        
        Args:
            current_agent_id: ID of the current agent (to mark as "you")
            relay_enabled: Whether relay system is enabled - if False, don't encourage handoffs
        
        Returns:
            Formatted relay instructions string
        """
        # If relay is disabled, don't include any relay instructions
        if not relay_enabled:
            return ""
        
        # Use centralized relay instructions (Single Source of Truth)
        return self.get_relay_instructions()
    
    def _load_prompt_file(self, filename: str) -> str:
        """
        Load system prompt from external .md file.
        
        Args:
            filename: Name of the file in relay/prompts/ directory
        
        Returns:
            File contents or empty string if not found
        """
        prompts_dir = os.path.join(self.relay_dir, 'prompts')
        filepath = os.path.join(prompts_dir, filename)
        
        if os.path.exists(filepath):
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    content = f.read()
                print(f"📄 [AgentManager] Loaded prompt from: {filename}")
                return content
            except Exception as e:
                print(f"⚠️ [AgentManager] Failed to load {filename}: {e}")
        else:
            print(f"⚠️ [AgentManager] Prompt file not found: {filepath}")
        
        return ''
    
    def _get_role_instruction(self, role: Dict) -> str:
        """
        Get role instruction, preferring external file over inline.
        
        Priority:
        1. prompt_file (if exists) -> read from relay/prompts/{filename}
        2. system_instruction (inline fallback)
        """
        # Check for external prompt file first
        prompt_file = role.get('prompt_file')
        print(f"[DEBUG AgentManager] prompt_file: {prompt_file}")
        if prompt_file:
            content = self._load_prompt_file(prompt_file)
            print(f"[DEBUG AgentManager] _load_prompt_file returned: {len(content) if content else 0} chars")
            if content:
                return self._apply_progress_protocol(content, role)
        
        # Fallback to inline instruction
        inline = role.get('system_instruction', '')
        print(f"[DEBUG AgentManager] Using inline instruction: {len(inline)} chars")
        return self._apply_progress_protocol(inline, role)
    
    def get_active_configuration(self, relay_enabled: bool = None) -> Tuple[Optional[Dict], str]:
        """
        Get the active agent and role instruction for API calls.
        
        Args:
            relay_enabled: Whether relay system is enabled. If None, reads from config.json
        
        Returns:
            (agent_dict, role_instruction_text)
        """
        agent = self.get_active_agent()
        role_id, role = self.get_active_role()
        role_instruction = self._get_role_instruction(role)
        
        # Auto-detect relay_enabled from config if not explicitly provided
        if relay_enabled is None:
            relay_enabled = self._is_relay_enabled()
        
        # Append available agents list so AI knows who it can relay to (only if relay is enabled)
        agent_id = agent.get('id') if agent else None
        agents_list = self._format_available_agents(current_agent_id=agent_id, relay_enabled=relay_enabled)
        if agents_list:
            role_instruction = role_instruction + agents_list
        
        return agent, role_instruction
    
    def get_configuration_for_agent(self, agent_id: str, role_id: str = None, relay_enabled: bool = None) -> Tuple[Optional[Dict], str]:
        """
        Get configuration for a specific agent and role.
        
        Args:
            agent_id: ID of the agent to use
            role_id: Optional role ID (uses active role if None)
            relay_enabled: Whether relay system is enabled. If None, reads from config.json
        
        Returns:
            (agent_dict, role_instruction_text)
        """
        agent = self.get_agent(agent_id)
        if role_id:
            role = self.get_role(role_id) or {}
        else:
            _, role = self.get_active_role()
        role_instruction = self._get_role_instruction(role)
        
        # Auto-detect relay_enabled from config if not explicitly provided
        if relay_enabled is None:
            relay_enabled = self._is_relay_enabled()
        
        # Append available agents list so AI knows who it can relay to (only if relay is enabled)
        agents_list = self._format_available_agents(current_agent_id=agent_id, relay_enabled=relay_enabled)
        if agents_list:
            role_instruction = role_instruction + agents_list
        
        return agent, role_instruction
    
    def get_full_status(self) -> Dict:
        """Get full status for debugging/display."""
        return {
            "active_agent_id": self._roster.get('active_agent_id'),
            "active_role_id": self._roster.get('active_role_id', 'default'),
            "agent_count": len(self._roster.get('agents', [])),
            "role_count": len(self._roles),
            "agents": self.list_agents(redact_keys=True),
            "roles": self.list_roles()
        }


# ========== SINGLETON INSTANCE ==========

_agent_manager_instance: Optional[AgentManager] = None

def get_agent_manager(relay_dir: str = None) -> AgentManager:
    """
    Get or create the singleton AgentManager instance.
    
    Args:
        relay_dir: Path to relay/ directory (required on first call)
    """
    global _agent_manager_instance
    if _agent_manager_instance is None:
        if relay_dir is None:
            raise ValueError("relay_dir required for first AgentManager initialization")
        _agent_manager_instance = AgentManager(relay_dir)
    return _agent_manager_instance
