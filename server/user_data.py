"""First run: make the folders and the default files the IDE needs to open.

HyperRelay has to work in a fresh, empty directory -- that is the whole point
of the frozen EXE -- so on every start it checks for ``relay/`` and its
children and writes a default ``config.json`` and ``roster.json`` if they are
not there.  It never overwrites a file that exists.

Lifted out of ``server.py`` on 2026-09-16 (serverbody).  One thing changed
beyond the address: **the directory to provision is now an ARGUMENT.** It used
to read a module global that was ``os.getcwd()`` evaluated at import, which is
how merely reading ``server.py`` created a ``relay/`` folder wherever the
reader happened to be standing.  A caller now has to say where, and can be
read to find out.
"""
import json
import os

# ================================================================
# PHASE 9: First-Run Auto-Provisioning
# ================================================================
def initialize_user_data(user_data_path):
    """
    Creates necessary user data folders and default config files on first run.
    This ensures the EXE works in a fresh directory without bundled user data.
    """
    relay_dir = os.path.join(user_data_path, 'relay')
    
    # Check if this is a first run (no relay folder)
    if not os.path.exists(relay_dir):
        print(f"📦 [Setup] First run detected - creating user data folders...")
        os.makedirs(relay_dir)
        print(f"📦 [Setup] Created: {relay_dir}")
    
    # Create subdirectories
    subdirs = ['chats', 'attachments', 'snapshots']
    for subdir in subdirs:
        subdir_path = os.path.join(relay_dir, subdir)
        if not os.path.exists(subdir_path):
            os.makedirs(subdir_path)
            print(f"📦 [Setup] Created: {subdir_path}")
    
    # Create default config.json if missing
    config_path = os.path.join(relay_dir, 'config.json')
    if not os.path.exists(config_path):
        default_config = {
            "providers": {
                "gemini": {"api_key": "", "model": "gemini-3.5-flash"},
                "claude": {"api_key": "", "model": "claude-sonnet-5"},
                "openai": {"api_key": "", "model": "gpt-4o"},
                "openrouter": {"api_key": "", "model": "anthropic/claude-sonnet-4"}
            },
            "active_provider": "gemini"
        }
        with open(config_path, 'w', encoding='utf-8') as f:
            json.dump(default_config, f, indent=2)
        print(f"📦 [Setup] Generated default: {config_path}")
    
    # Create default roster.json if missing (Phase 7 Agent Manager)
    roster_path = os.path.join(relay_dir, 'roster.json')
    if not os.path.exists(roster_path):
        default_roster = {
            "agents": [
                {
                    "id": "gemini-default",
                    "name": "Gemini",
                    "provider": "google",
                    "model": "gemini-3.5-flash",
                    "api_key": "",
                    "enabled": True
                },
                {
                    "id": "claude-default", 
                    "name": "Claude",
                    "provider": "anthropic",
                    "model": "claude-sonnet-5",
                    "api_key": "",
                    "enabled": True
                },
                {
                    "id": "gpt-default",
                    "name": "GPT-4o",
                    "provider": "openai", 
                    "model": "gpt-4o",
                    "api_key": "",
                    "enabled": True
                }
            ],
            "active_agent_id": "gemini-default",
            "active_role_id": "default"
        }
        with open(roster_path, 'w', encoding='utf-8') as f:
            json.dump(default_roster, f, indent=2)
        print(f"📦 [Setup] Generated default: {roster_path}")
    
    # Create default roles.json if missing
    roles_path = os.path.join(relay_dir, 'roles.json')
    if not os.path.exists(roles_path):
        default_roles = {
            "default": {
                "name": "Default Assistant",
                "description": "General-purpose assistant.",
                "system_instruction": "You are a helpful AI coding assistant.",
                "icon": "fa-user-astronaut",
                "color": "text-purple-400"
            },
            "coder": {
                "name": "Expert Coder",
                "description": "Writes clean, efficient, maintainable code.",
                "system_instruction": "You are an expert programmer. Write clean, efficient, well-documented code.",
                "icon": "fa-code",
                "color": "text-green-400"
            },
            "reviewer": {
                "name": "Code Reviewer",
                "description": "Finds bugs, security issues, and quality problems.",
                "system_instruction": "You are a senior code reviewer. Focus on bugs, security issues, performance problems, and code quality. Be thorough but constructive.",
                "icon": "fa-magnifying-glass",
                "color": "text-orange-400"
            }
        }
        with open(roles_path, 'w', encoding='utf-8') as f:
            json.dump(default_roles, f, indent=2)
        print(f"📦 [Setup] Generated default: {roles_path}")
    
    # Create default chat file
    default_chat = os.path.join(relay_dir, 'chats', 'default.json')
    if not os.path.exists(default_chat):
        with open(default_chat, 'w', encoding='utf-8') as f:
            json.dump([], f)
        print(f"📦 [Setup] Generated default: {default_chat}")
    
    # Create queue files
    for queue_file in ['windsurf_queue.json', 'antigravity_queue.json']:
        queue_path = os.path.join(relay_dir, queue_file)
        if not os.path.exists(queue_path):
            with open(queue_path, 'w', encoding='utf-8') as f:
                json.dump({"commands": []}, f, indent=2)
            print(f"📦 [Setup] Generated default: {queue_path}")
    
    print(f"✅ [Setup] User data initialization complete")
def init_json_file(filepath, default_content):
    if not os.path.exists(filepath):
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(default_content, f, indent=2)
