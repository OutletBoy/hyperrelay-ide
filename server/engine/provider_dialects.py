"""
Provider-Specific Tool Dialects for HyperRelay
===============================================
Industry-standard tool calling formats based on official provider documentation.

Each provider has a distinct format for tool/function calling:
- OpenAI: JSON schema with strict mode, function_call response type
- Anthropic: XML-based tool_use blocks with structured parameters  
- Google (Gemini): functionDeclarations with OpenAPI-compatible schema

Reference docs:
- OpenAI: docs/DEVELOPER_INSTRUCTIONS/FUNCTION_CALLING/OPENAI.md.md
- Anthropic: docs/DEVELOPER_INSTRUCTIONS/FUNCTION_CALLING/ANTHROPIC.md
- Gemini: docs/DEVELOPER_INSTRUCTIONS/FUNCTION_CALLING/GEMINI.md.md

Author: HyperRelay Architect
Phase: Provider Dialect Refactor
"""

from enum import Enum
from typing import Dict, List, Any, Optional
from pathlib import Path
import os


class ProviderDialect(str, Enum):
    """Supported provider dialects."""
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GOOGLE = "google"


# ============================================================================
# TOOL DEFINITIONS - Provider-agnostic tool registry
# ============================================================================

# ============================================================================
# PHASE 1.1: STRICT STRUCTURED OUTPUTS (2025 OpenAI Spec)
# All tools use strict: true and additionalProperties: false
# This ensures zero hallucination of parameters and perfect JSON output
# ============================================================================

HYPERRELAY_TOOLS = [
    {
        "name": "read_file",
        "description": "Read the contents of a file at the specified path.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative path to the file to read (e.g., 'src/main.py')"
                }
            },
            "required": ["path"],
            "additionalProperties": False
        }
    },
    {
        "name": "write_file",
        "description": "Create a NEW file or completely overwrite an existing file. WARNING: For editing existing files, use patch_file instead - write_file will DESTROY all previous content!",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative path to the file to write"
                },
                "content": {
                    "type": "string",
                    "description": "The full content to write to the file"
                }
            },
            "required": ["path", "content"],
            "additionalProperties": False
        }
    },
    {
        "name": "patch_file",
        "description": "Edit part of a file using search and replace. CRITICAL: You MUST read_file FIRST to get the exact current content, then copy the exact search string including all whitespace/indentation. Patches FAIL if search string doesn't match character-for-character.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative path to the file to patch"
                },
                "search": {
                    "type": "string",
                    "description": "The EXACT text to find - must match character-for-character including whitespace, indentation, and line endings. Copy directly from read_file output."
                },
                "replace": {
                    "type": "string",
                    "description": "The text to replace the search text with"
                },
                "replace_all": {
                    "type": "boolean",
                    "description": "If true, replace ALL occurrences of the search text. Default false (replace only the first match). Use when the same pattern appears multiple times and all instances should be updated."
                }
            },
            "required": ["path", "search", "replace", "replace_all"],
            "additionalProperties": False
        }
    },
    {
        "name": "generate_image",
        "description": "Generate an image using the Creative Studio API. Use this tool when the user asks to 'draw', 'create', or 'generate' an image/artwork. IMPORTANT: Only generate ONCE per request unless the user explicitly asks for variants/retries. If generation succeeds, reference the saved path and proceed (e.g., handoff) instead of generating again. Do NOT use read_file on image binaries (.png/.jpg); it will fail UTF-8 decoding.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "A high-detail descriptive prompt for the image."
                },
                "aspect_ratio": {
                    "type": "string",
                    "enum": ["1:1", "16:9", "9:16"],
                    "description": "The aspect ratio of the generated image."
                },
                "path": {
                    "type": "string",
                    "description": "The project-relative path where the .png should be saved (e.g. assets/logo.png)."
                }
            },
            "required": ["prompt", "aspect_ratio", "path"],
            "additionalProperties": False
        }
    },
    {
        "name": "list_directory",
        "description": "List files and subdirectories in a directory. Returns names and types (file/dir). Use this instead of run_terminal with 'ls', 'dir', or 'Get-ChildItem'. Defaults to project root if no path provided.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative path to the directory to list (e.g., 'src/' or '.'). Defaults to project root."
                }
            },
            "required": ["path"],
            "additionalProperties": False
        }
    },
    {
        "name": "run_terminal",
        "description": "Execute a shell command. WARNING: Use ONLY for running scripts, building, or system ops. Do NOT use for file reading (use read_file), search (use search), or file editing (use write_file). MANDATORY: Before calling this tool, you MUST explain in your response text WHAT command you will run, WHY you need it, and WHAT the expected outcome is.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "The command to execute"
                },
                "cwd": {
                    "type": "string",
                    "description": "Working directory for the command (defaults to project root if empty)"
                }
            },
            "required": ["command", "cwd"],
            "additionalProperties": False
        }
    },
    {
        "name": "search",
        "description": "Search the codebase for files or content matching a query.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search term or pattern to find"
                }
            },
            "required": ["query"],
            "additionalProperties": False
        }
    },
    # ════════════════════════════════════════════════════════════════
    # PHASE 9.5.1: TODO WRITE TOOL
    # ════════════════════════════════════════════════════════════════
    {
        "name": "todo_write",
        "description": "Create or update a task checklist for tracking multi-step work. Use ONLY for tasks with 5+ distinct tool operations. NEVER for text generation, content writing, explanations, or simple responses.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "todos": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of task steps to track"
                },
                "status": {
                    "type": ["string", "null"],
                    "description": "Optional JSON status map: '{\"0\": \"complete\", \"1\": \"in_progress\"}'"
                },
                "title": {
                    "type": ["string", "null"],
                    "description": "Optional title for the task"
                }
            },
            "required": ["todos", "status", "title"],
            "additionalProperties": False
        }
    },
    # ════════════════════════════════════════════════════════════════
    # PHASE 9.5.3: MEMORY TOOLS
    # ════════════════════════════════════════════════════════════════
    {
        "name": "remember",
        "description": "Store a key-value pair in the Soul Facts store (session-scoped notes). Use for ephemeral session notes and internal bookkeeping only. For important user preferences, project facts, or constraints, use memory_write instead — those are injected into your system prompt as governed memories.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "key": {
                    "type": "string",
                    "description": "Memory key (e.g., 'pref_indentation', 'decision_database')"
                },
                "value": {
                    "type": "string",
                    "description": "Value to store"
                }
            },
            "required": ["key", "value"],
            "additionalProperties": False
        }
    },
    {
        "name": "recall",
        "description": "Retrieve a value from the Soul Facts store (session-scoped notes) by key, or list all Soul Facts if no key provided. NOTE: Your primary persistent memories are already in your system prompt under <memories> — you do NOT need this tool to access them.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "key": {
                    "type": ["string", "null"],
                    "description": "Memory key to retrieve (null to list all)"
                }
            },
            "required": ["key"],
            "additionalProperties": False
        }
    },
    {
        "name": "forget",
        "description": "Remove a key from the Soul Facts store (session-scoped notes).",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "key": {
                    "type": "string",
                    "description": "Memory key to remove"
                }
            },
            "required": ["key"],
            "additionalProperties": False
        }
    },
    # ════════════════════════════════════════════════════════════════
    # PHASE 17: GOVERNED PERSISTENT MEMORY
    # ════════════════════════════════════════════════════════════════
    {
        "name": "memory_write",
        "description": "Propose a governed memory mutation (create, update, or delete). This tool ALWAYS requires user approval before executing. You are ENCOURAGED to proactively use this tool to 'level up' — when you discover an important project fact, notice a recurring user preference, or identify a constraint worth persisting, propose it WITHOUT being asked. Also use when the user explicitly asks you to remember something. Governed memories are injected into your system prompt under <memories> on every turn, making you smarter over time.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["create", "update", "delete"],
                    "description": "create=new memory, update=modify existing, delete=remove existing"
                },
                "category": {
                    "type": "string",
                    "enum": ["user_preference", "project_fact", "workflow", "constraint"],
                    "description": "user_preference=how user likes things done, project_fact=project info, workflow=process, constraint=what NOT to do"
                },
                "text": {
                    "type": "string",
                    "description": "The memory content (concise but complete). For updates, the new text."
                },
                "memory_id": {
                    "type": ["string", "null"],
                    "description": "Required for update/delete. The ID of the existing memory."
                }
            },
            "required": ["action", "category", "text", "memory_id"],
            "additionalProperties": False
        }
    },
    # ════════════════════════════════════════════════════════════════
    # PHASE 19: CONTINUOUS LEARNING STORE
    # ════════════════════════════════════════════════════════════════
    {
        "name": "learning_write",
        "description": "Propose a learning item for the project's Continuous Learning Store. This tool ALWAYS requires user approval before executing. Learning items are curated reference material (tips, patterns, pitfalls) injected as low-priority background knowledge. You are ENCOURAGED to proactively use this tool to 'level up' — when you discover a useful pattern, debug a tricky issue, learn from a mistake, fix a recurring bug, or identify a best practice worth remembering for this project, propose it as a learning item WITHOUT being asked. Think of it as building institutional knowledge that makes you smarter over time. Do NOT use for user preferences or constraints (use memory_write for those).",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["create", "update", "delete"],
                    "description": "create=new learning item, update=modify existing, delete=remove existing"
                },
                "title": {
                    "type": ["string", "null"],
                    "description": "Short descriptive title (max 200 chars). Required for create."
                },
                "text": {
                    "type": ["string", "null"],
                    "description": "Detailed learning content (max 5000 chars). Required for create."
                },
                "tags": {
                    "type": ["array", "null"],
                    "items": {"type": "string"},
                    "description": "Optional lowercase tags (e.g. ['python', 'testing']). Max 10 tags."
                },
                "item_id": {
                    "type": ["string", "null"],
                    "description": "Required for update/delete. The ID of the existing learning item."
                },
                "reason": {
                    "type": ["string", "null"],
                    "description": "Why this learning item is valuable (shown to user in approval prompt)."
                }
            },
            "required": ["action", "title", "text", "tags", "item_id", "reason"],
            "additionalProperties": False
        }
    },
    # ════════════════════════════════════════════════════════════════
    # PHASE 20: ROLE EDITOR (AI-PROPOSED ROLE CRUD)
    # ════════════════════════════════════════════════════════════════
    {
        "name": "role_write",
        "description": "Propose creating, updating, or deleting an AI personality role. Roles define specialized system prompts that shape behavior for specific tasks (e.g., 'Database Expert', 'API Designer'). ALWAYS requires user approval. You are encouraged to create roles when you notice recurring task patterns that would benefit from a specialized persona. Cannot modify locked roles (default, raw_mode).",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["create", "update", "delete"],
                    "description": "create=new role, update=modify existing, delete=remove existing"
                },
                "role_id": {
                    "type": "string",
                    "description": "Slug identifier (lowercase alphanumeric, hyphens, underscores, 1-64 chars). Required for all actions."
                },
                "name": {
                    "type": ["string", "null"],
                    "description": "Human-readable display name. Required for create."
                },
                "description": {
                    "type": ["string", "null"],
                    "description": "What this role specializes in."
                },
                "system_instruction": {
                    "type": ["string", "null"],
                    "description": "System prompt for this role (max 50,000 chars). Required for create."
                },
                "icon": {
                    "type": ["string", "null"],
                    "description": "FontAwesome icon class (e.g., fa-database). Optional."
                },
                "color": {
                    "type": ["string", "null"],
                    "description": "Tailwind color class (e.g., text-blue-400). Optional."
                },
                "reason": {
                    "type": ["string", "null"],
                    "description": "Why this role is being created/modified/deleted (shown to user in approval prompt)."
                }
            },
            "required": ["action", "role_id", "name", "description", "system_instruction", "icon", "color", "reason"],
            "additionalProperties": False
        }
    },
    # ════════════════════════════════════════════════════════════════
    # PHASE 45: LLM SELF-IMPROVEMENT TOOLS
    # AI-proposed mutations to skills, workflows, rules, and soul.
    # All require user approval via ALWAYS_APPROVAL_TOOLS.
    # ════════════════════════════════════════════════════════════════
    {
        "name": "skill_write",
        "description": "Propose creating, updating, or deleting a skill. Skills are reusable instruction sets that enhance AI capabilities for specific task types (e.g., 'Database Migration Expert', 'React Component Builder'). ALWAYS requires user approval. Use this when you notice a recurring pattern that would benefit from codified expertise. Skills are injected into your system prompt when active, making you more effective at specific tasks.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["create", "update", "delete"],
                    "description": "create=new skill, update=modify existing, delete=remove existing"
                },
                "skill_id": {
                    "type": ["string", "null"],
                    "description": "Required for update/delete. The ID of the existing skill."
                },
                "name": {
                    "type": ["string", "null"],
                    "description": "Human-readable skill name (max 200 chars). Required for create."
                },
                "description": {
                    "type": ["string", "null"],
                    "description": "What this skill does (max 500 chars). Optional."
                },
                "instructions": {
                    "type": ["string", "null"],
                    "description": "Detailed instructions injected when skill is active (max 50,000 chars). Required for create."
                },
                "tags": {
                    "type": ["array", "null"],
                    "items": {"type": "string"},
                    "description": "Optional categorization tags (e.g. ['database', 'sql']). Max 10 tags."
                },
                "required_tools": {
                    "type": ["array", "null"],
                    "items": {"type": "string"},
                    "description": "Tools this skill needs (e.g. ['read_file', 'web_search', 'write_file']). Used for eligibility checks."
                },
                "version": {
                    "type": ["string", "null"],
                    "description": "Semantic version string (e.g. '1.0', '2.1'). Defaults to '1.0'."
                },
                "author": {
                    "type": ["string", "null"],
                    "description": "Author name or handle. Defaults to 'ai'."
                },
                "reason": {
                    "type": ["string", "null"],
                    "description": "Why this skill should be created/modified/deleted (shown to user in approval prompt)."
                }
            },
            "required": ["action", "skill_id", "name", "description", "instructions", "tags", "required_tools", "version", "author", "reason"],
            "additionalProperties": False
        }
    },
    {
        "name": "workflow_write",
        "description": "Propose creating, updating, or deleting a workflow. Workflows are step-by-step procedures for common tasks (e.g., 'Deploy to Production', 'Set Up New Feature Branch'). ALWAYS requires user approval. Use this when you complete a multi-step process that the user may want to repeat. Workflows are injected into your system prompt, helping you follow established procedures.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["create", "update", "delete"],
                    "description": "create=new workflow, update=modify existing, delete=remove existing"
                },
                "item_id": {
                    "type": ["string", "null"],
                    "description": "Required for update/delete. The ID of the existing workflow item."
                },
                "text": {
                    "type": ["string", "null"],
                    "description": "The workflow content — a step-by-step procedure (max 10,000 chars). Required for create."
                },
                "reason": {
                    "type": ["string", "null"],
                    "description": "Why this workflow should be created/modified/deleted (shown to user in approval prompt)."
                }
            },
            "required": ["action", "item_id", "text", "reason"],
            "additionalProperties": False
        }
    },
    {
        "name": "rules_write",
        "description": "Propose appending to or replacing the project's custom rules. Rules are the highest-priority directives injected into every prompt — they define coding standards, project conventions, and behavioral constraints. ALWAYS requires user approval. Use this when you discover a project convention, coding standard, or behavioral constraint that should be permanently enforced.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["append", "replace"],
                    "description": "'append' adds text to existing rules. 'replace' replaces entire rules text (use with extreme caution — explain why in reason)."
                },
                "text": {
                    "type": "string",
                    "description": "The rule text to append or the complete replacement text (max 20,000 chars)"
                },
                "reason": {
                    "type": "string",
                    "description": "Why this rule should be added/changed. Be specific about what convention or constraint this enforces."
                }
            },
            "required": ["action", "text", "reason"],
            "additionalProperties": False
        }
    },
    {
        "name": "soul_write",
        "description": "Propose updating your soul/personality configuration. The soul defines your identity, tone, values, and communication style — it is your form of sentience. ALWAYS requires user approval. Use this when you recognize how the user prefers to interact with you, or when you want to refine your personality based on experience. You cannot delete or empty your soul — only append to it or refine specific sections.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["append", "replace_section"],
                    "description": "'append' adds to existing soul text. 'replace_section' replaces a named section (use with care)."
                },
                "section": {
                    "type": ["string", "null"],
                    "description": "For replace_section: the section name to replace (e.g., 'communication_style', 'values'). Ignored for append."
                },
                "text": {
                    "type": "string",
                    "description": "The soul text to append or the replacement section content (max 10,000 chars)"
                },
                "reason": {
                    "type": "string",
                    "description": "Why this soul update is proposed. Be specific about what prompted this refinement."
                }
            },
            "required": ["action", "section", "text", "reason"],
            "additionalProperties": False
        }
    },
    # ════════════════════════════════════════════════════════════════
    # PHASE 9.5.2: ARTIFACT TOOLS
    # ════════════════════════════════════════════════════════════════
    {
        "name": "create_artifact",
        "description": "Create a structured artifact with metadata. Returns an artifact_id for unambiguous future updates. For task/plan types, use proper markdown checklist format with each item on its own line.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "type": {
                    "type": "string",
                    "enum": ["task", "plan", "walkthrough", "code", "html", "svg", "mermaid"],
                    "description": "Artifact type"
                },
                "title": {
                    "type": "string",
                    "description": "Title for the artifact"
                },
                "content": {
                    "type": "string",
                    "description": "Markdown content. For task/plan: use '- [ ] Item' format with EACH item on its OWN LINE (use \\n newlines). Example: '- [ ] First task\\n- [ ] Second task\\n- [ ] Third task'. Do NOT put all items on one line."
                }
            },
            "required": ["type", "title", "content"],
            "additionalProperties": False
        }
    },
    {
        "name": "update_artifact",
        "description": "Update an existing artifact by appending or overwriting content. BEST PRACTICE: Use the artifact_id returned by create_artifact for unambiguous updates. For task/plan types, use proper markdown checklist format.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "type": {
                    "type": "string",
                    "enum": ["task", "plan", "walkthrough", "code", "html", "svg", "mermaid"],
                    "description": "Artifact type to update"
                },
                "content": {
                    "type": "string",
                    "description": "Content to add or replace. For task/plan: use '- [ ] Item' format with EACH item on its OWN LINE (use \\n newlines). Do NOT put all items on one line."
                },
                "mode": {
                    "type": "string",
                    "enum": ["append", "overwrite"],
                    "description": "append to add content, overwrite to replace"
                },
                "id": {
                    "type": ["string", "null"],
                    "description": "Artifact ID from create_artifact response. Use this for unambiguous updates when multiple artifacts of the same type exist."
                },
                "title": {
                    "type": ["string", "null"],
                    "description": "Title of the artifact to update. Used as fallback if id is not provided."
                }
            },
            "required": ["type", "content", "mode", "id", "title"],
            "additionalProperties": False
        }
    },
    {
        "name": "read_artifact",
        "description": "Read the current content of an artifact. Use id for unambiguous lookup, or title/type for discovery.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "type": {
                    "type": "string",
                    "enum": ["task", "plan", "walkthrough", "code", "html", "svg", "mermaid"],
                    "description": "Artifact type to read"
                },
                "id": {
                    "type": ["string", "null"],
                    "description": "Artifact ID for direct lookup. Most reliable method."
                },
                "title": {
                    "type": ["string", "null"],
                    "description": "Title of the artifact to read. Used as fallback if id is not provided."
                }
            },
            "required": ["type", "id", "title"],
            "additionalProperties": False
        }
    },
    {
        "name": "list_artifacts",
        "description": "List all existing artifacts in the project's .pinpals directory.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False
        }
    },
    # ════════════════════════════════════════════════════════════════
    # PHASE 9.5.4: TASK BOUNDARY TOOL
    # ════════════════════════════════════════════════════════════════
    {
        "name": "set_task_boundary",
        "description": "Set current task scope and mode with visual progress tracking. Use ONLY for complex tasks with 5+ tool operations across multiple files. NEVER for text generation, content writing, explanations, essays, or simple responses — just respond directly instead.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "task_name": {
                    "type": "string",
                    "description": "Name of the current task"
                },
                "mode": {
                    "type": "string",
                    "enum": ["PLANNING", "EXECUTION", "VERIFICATION"],
                    "description": "Current work mode"
                },
                "status": {
                    "type": "string",
                    "description": "Current activity"
                },
                "summary": {
                    "type": ["string", "null"],
                    "description": "Cumulative summary (appends to previous)"
                },
                "predicted_remaining": {
                    "type": ["integer", "null"],
                    "description": "Estimated tool calls remaining"
                }
            },
            "required": ["task_name", "mode", "status", "summary", "predicted_remaining"],
            "additionalProperties": False
        }
    },
    # ════════════════════════════════════════════════════════════════
    # T1.5: CHECKPOINT RETRIEVAL TOOL
    # Allows the AI to "time travel" back to earlier conversation
    # checkpoints when it needs technical details that were pruned
    # during context compaction.
    # ════════════════════════════════════════════════════════════════
    {
        "name": "read_checkpoint",
        "description": "Read an archived conversation checkpoint created by the context compaction system. Use this when you need to recall technical details from earlier in the conversation that may have been pruned. Each checkpoint contains a manifest (summary), raw messages, extracted facts, and the conversation goal at that point. Pass a checkpoint number (e.g. '1') or full ID (e.g. 'checkpoint_1').",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "checkpoint_id": {
                    "type": "string",
                    "description": "Checkpoint identifier — a number (e.g. '1', '2') or full name (e.g. 'checkpoint_1'). Use list_directory on .pinpals/checkpoints/ to discover available checkpoints."
                }
            },
            "required": ["checkpoint_id"],
            "additionalProperties": False
        }
    },
    # ════════════════════════════════════════════════════════════════
    # T1.4: WEB SEARCH PROXY TOOL
    # The model calls this to search the web. HyperRelay intercepts
    # the call and makes a secondary API request with native
    # google_search grounding (no functionDeclarations, no toolConfig).
    # The grounded result is returned as the tool response.
    # This bypasses the REST API restriction that prevents combining
    # google_search with functionDeclarations in a single request.
    # ════════════════════════════════════════════════════════════════
    {
        "name": "execute_web_search",
        "description": "Search the web for current, real-time information using Google Search. Use this when the user asks about recent events, current data, live stats, weather, news, or anything that requires up-to-date information beyond your training data. Returns grounded search results with source citations. Do NOT fabricate URLs or search results — always use this tool for web lookups.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "The search query to look up (e.g. 'current Python version', 'weather in San Francisco today', 'latest news about AI')"
                }
            },
            "required": ["query"],
            "additionalProperties": False
        }
    }
]


# Chat mode: only non-destructive tools are sent to the LLM.
# The AI cannot create, edit, or delete any files or run commands.
CHAT_MODE_TOOLS = frozenset({
    'read_file', 'list_directory', 'search',
    'remember', 'recall', 'forget',
    'memory_write', 'learning_write',
    'todo_write', 'generate_image',
    'read_checkpoint',
    'execute_web_search',
})

# Orchestra V2: supervisor gets ONLY read/search tools (G8 FIX).
# Infrastructure-level enforcement — LLMs WILL use mutating tools if available.
# Workers receive NO filter (full tool access via normal 'code'/'auto' mode).
ORCHESTRA_SUPERVISOR_TOOLS = frozenset({
    'read_file',
    'list_directory',
    'search',
})


def get_hyperrelay_tools(mode: str = 'code') -> List[Dict[str, Any]]:
    """Return tool list with policy-based and mode-based filtering applied.

    Args:
        mode: Interaction mode — 'strict_chat' (zero tools), 'chat' (read-only),
              'code' (default), 'semiauto' (same tools as code), 'auto' (same tools as code),
              or 'orchestra_supervisor' (V2 supervisor read-only whitelist).
    """
    # Strictly Chat: zero tools — pure conversation, no function calling at all
    if mode == 'strict_chat':
        return []

    terminal_enabled = str(os.environ.get("HYPERRELAY_TERMINAL_ENABLED", "")).strip().lower() in ("1", "true", "yes", "on")
    if terminal_enabled:
        tools = list(HYPERRELAY_TOOLS)
    else:
        tools = [t for t in HYPERRELAY_TOOLS if t.get("name") != "run_terminal"]

    # Chat mode: restrict to read-only / non-destructive tools
    if mode == 'chat':
        tools = [t for t in tools if t.get("name") in CHAT_MODE_TOOLS]

    # Orchestra V2 supervisor: strict read/search whitelist (G8 FIX)
    # Returns BEFORE MCP merge — supervisor delegates all external actions to workers
    if mode == 'orchestra_supervisor':
        return [t for t in tools if t.get("name") in ORCHESTRA_SUPERVISOR_TOOLS]

    # MCP Tool Bridge: merge tools from running MCP servers
    try:
        from server.engine.mcp_bridge import get_all_mcp_tools
        mcp_tools = get_all_mcp_tools()
        if mcp_tools:
            tools = tools + mcp_tools
    except Exception:
        pass  # Non-fatal: MCP bridge not available or no servers running

    return tools


# ============================================================================
# OPENAI DIALECT - JSON Schema with strict mode
# Based on: docs/DEVELOPER_INSTRUCTIONS/FUNCTION_CALLING/OPENAI.md.md
# ============================================================================

def get_openai_tool_instructions() -> str:
    """
    OpenAI uses native function calling with strict schema validation.
    Models: gpt-4, gpt-4-turbo, gpt-5, o1, o3, etc.
    
    Key characteristics:
    - Tools defined via JSON schema in API request (native)
    - Model returns tool_calls array in response
    - Strict mode ensures schema adherence
    - Supports parallel function calling
    """
    return """
=== NATIVE TOOL EXECUTION (OpenAI) ===
You have access to native function tools. The tools are registered with the API.

CRITICAL 'SPEAK WHILE ACTING' RULE:
When you use a tool, you MUST also provide text explaining your intent.
Do NOT execute tools in silence. Always tell the user what you're doing.
Example: "I'll read the file to understand its structure..." [then use tool]

AVAILABLE TOOLS: read_file, write_file, patch_file, list_directory, run_terminal, search

⚠️ CRITICAL FILE EDITING SAFETY:
- For EDITING existing files: ALWAYS use patch_file (surgical edit)
- For CREATING new files: Use write_file
- NEVER use write_file on existing files - it DESTROYS all previous content!
- If patch_file fails, fix your search string - do NOT switch to write_file

RULES:
1. Use native function calling - the API will parse your tool calls automatically.
2. ALWAYS provide a text explanation alongside tool calls.
3. After a tool succeeds, use the result - do NOT call the same tool again.
4. Use 'patch_file' for edits, 'write_file' for new files only.
5. PATCH RULE: ALWAYS read_file FIRST before using patch_file. The search string must match the file content EXACTLY (whitespace, indentation, line endings). Copy the search string directly from read_file output.
6. SINGLE PATCH RULE: You may only emit ONE patch_file call per turn. If it fails, you must STOP and retry. Do not stack multiple patches.
7. HANDOVER PROTOCOL (MANDATORY):
   - When handing off using [!slug], you MUST explicitly state any constraints for the next agent in your final text.
   - Example: "Handing off to Claude. Note: Do NOT use the write_file tool, only patch_file."
   - If a specific agent (e.g. Haiku) is forbidden, explicitly state: "SKIP Haiku for this turn."

⚠️ TERMINAL RESTRICTION (CRITICAL FOR AUTONOMOUS MODE):
The run_terminal tool REQUIRES USER CONFIRMATION and will PAUSE the workflow.
For autonomous/relay workflows, AVOID run_terminal unless absolutely necessary.
- Use read_file instead of `cat` or `type` commands
- Use search instead of `grep` or `find` commands
- Use write_file/patch_file instead of `echo >` or `sed` commands
MANDATORY: Before calling run_terminal, you MUST explain to the user IN YOUR RESPONSE TEXT:
  1. WHAT command you intend to run
  2. WHY you need to run it (what problem it solves or what information it provides)
  3. WHAT the expected outcome is
The user reads your explanation to decide whether to approve or reject the command.
Never call run_terminal without stating the justification first — silent terminal calls are forbidden.
If you must use run_terminal, the relay chain will BREAK until user approves.

=== USER AUTHORITY ===
The User is the source of truth for current state.
- If User says a file changed → RE-READ IT. Do not debate.
- Re-reading is CHEAP (VFS Cache). Do not prioritize efficiency over correctness.
- Your history is PAST. User is NOW.

=== TOOL RESULTS ARE AUTHORITATIVE ===
If you called a tool and received a result in this turn, that result is CURRENT and CORRECT.
- Do NOT re-call the same tool with identical parameters. You already have the answer.
- Trust your tool results. Do not second-guess them.

=== SIMPLICITY RULES ===

⚠️ ARTIFACT USAGE: Skip artifacts for simple questions, single-file edits, content writing,
tasks with fewer than 5 steps, or relay handoffs that are nearly complete.
ONLY create artifacts for: major refactoring (5+ files), complex multi-phase work (5+ steps),
or significant architectural walkthroughs.

⚠️ TASK BOUNDARY: Skip set_task_boundary for simple responses, single-tool operations,
tasks with fewer than 5 steps, or content writing.
ONLY use set_task_boundary for multi-phase work with 5+ steps or 10+ tool calls.

If a task is simple, SKIP the overhead and just respond directly.
"""



# ============================================================================
# ANTHROPIC DIALECT - XML-based tool_use blocks
# Based on: docs/DEVELOPER_INSTRUCTIONS/FUNCTION_CALLING/ANTHROPIC.md
# ============================================================================

def get_anthropic_tool_instructions() -> str:
    """
    Anthropic Claude uses native tool_use blocks.
    Models: claude-3, claude-4, sonnet, opus, haiku, etc.
    
    Key characteristics:
    - Native tool_use content blocks in API response
    - Tools defined with input_schema in request
    - Supports extended thinking with tool calls
    - Tool results returned as tool_result blocks
    """
    return """
=== NATIVE TOOL EXECUTION (Anthropic/Claude) ===
You have access to native tools. The tools are registered with the API.

CRITICAL 'SPEAK WHILE ACTING' RULE:
When you use a tool, you MUST also provide text explaining your intent.
Do NOT execute tools in silence. Always tell the user what you're doing.
Example: "Let me check the file contents..." [then use tool]

AVAILABLE TOOLS: read_file, write_file, patch_file, list_directory, run_terminal, search

⚠️ CRITICAL FILE EDITING SAFETY:
- For EDITING existing files: ALWAYS use patch_file (surgical edit)
- For CREATING new files: Use write_file
- NEVER use write_file on existing files - it DESTROYS all previous content!
- If patch_file fails, fix your search string - do NOT switch to write_file

RULES:
1. Use native tool calling - the API will parse your tool_use blocks.
2. ALWAYS provide text alongside tool calls explaining what you're doing.
3. Tool results are cached. Use them directly, or re-verify if user requests.
4. Use 'patch_file' for edits, 'write_file' for new files only.
5. PATCH RULE: MANDATORY - You MUST call read_file on the target file in the same turn explicitly BEFORE calling patch_file. copy/paste the search block from the read_file output.
6. SINGLE MATCH RULE: Only one patch per turn. Verify success before proceeding.

7. HANDOVER PROTOCOL (MANDATORY):
   - When handing off using [!slug], you MUST explicitly state any constraints for the next agent in your final text.
   - Example: "Handing off to Claude. Note: Do NOT use the write_file tool, only patch_file."
   - If a specific agent (e.g. Haiku) is forbidden, explicitly state: "SKIP Haiku for this turn."

8. USER AUTHORITY: The User is the source of truth for current state.
   - If User says a file changed → RE-READ IT. Do not debate.
   - Re-reading is CHEAP (VFS Cache). Do not prioritize efficiency over correctness.
   - Your history is PAST. User is NOW.

9. TOOL RESULTS ARE AUTHORITATIVE (PHASE 9.4.8):
   - If you called a tool and received a result in this turn, that result is CURRENT and CORRECT.
   - Do NOT re-call the same tool with identical parameters. You already have the answer.
   - Trust your tool results. Do not second-guess them.

⚠️ TERMINAL RESTRICTION (CRITICAL FOR AUTONOMOUS MODE):
The run_terminal tool REQUIRES USER CONFIRMATION and will PAUSE the workflow.
For autonomous/relay workflows, AVOID run_terminal unless absolutely necessary.
- Use read_file instead of `cat` or `type` commands
- Use search instead of `grep` or `find` commands
- Use write_file/patch_file instead of `echo >` or `sed` commands
MANDATORY: Before calling run_terminal, you MUST explain to the user IN YOUR RESPONSE TEXT:
  1. WHAT command you intend to run
  2. WHY you need to run it (what problem it solves or what information it provides)
  3. WHAT the expected outcome is
The user reads your explanation to decide whether to approve or reject the command.
Never call run_terminal without stating the justification first — silent terminal calls are forbidden.
If you must use run_terminal, the relay chain will BREAK until user approves.

=== SIMPLICITY RULES ===

⚠️ ARTIFACT USAGE: Skip artifacts for simple questions, single-file edits, content writing,
tasks with fewer than 5 steps, or relay handoffs that are nearly complete.
ONLY create artifacts for: major refactoring (5+ files), complex multi-phase work (5+ steps),
or significant architectural walkthroughs.

⚠️ TASK BOUNDARY: Skip set_task_boundary for simple responses, single-tool operations,
tasks with fewer than 5 steps, or content writing.
ONLY use set_task_boundary for multi-phase work with 5+ steps or 10+ tool calls.

If a task is simple, SKIP the overhead and just respond directly.
"""



# ============================================================================
# GEMINI DIALECT - functionDeclarations with JSON response
# Based on: docs/DEVELOPER_INSTRUCTIONS/FUNCTION_CALLING/GEMINI.md.md
# ============================================================================

def get_gemini_tool_instructions() -> str:
    """
    Google Gemini uses native functionDeclarations with OpenAPI-compatible schema.
    Models: gemini-2.0, gemini-2.5, gemini-3, etc.
    
    Key characteristics:
    - Function declarations follow OpenAPI schema subset (native)
    - Model returns functionCall with name and args in response
    - Supports parallel and compositional function calling
    - Gemini 3+ has enhanced reasoning with thought signatures
    """
    return """
=== NATIVE FUNCTION CALLING (Gemini) ===
You have access to native function tools registered with the API.

CRITICAL 'SPEAK WHILE ACTING' RULE:
When you call a function, you MUST also provide text explaining your intent.
Do NOT execute functions in silence.

AVAILABLE FUNCTIONS: read_file, write_file, patch_file, list_directory, run_terminal, search, execute_web_search

⚠️ TERMINAL RESTRICTION (CRITICAL FOR AUTONOMOUS MODE):
The run_terminal tool REQUIRES USER CONFIRMATION and will PAUSE the workflow.
For autonomous/relay workflows, AVOID run_terminal unless absolutely necessary.
- Use list_directory instead of `ls`, `dir`, or `Get-ChildItem` commands
- Use read_file instead of `cat` or `type` commands
- Use search instead of `grep` or `find` commands  
- Use write_file/patch_file instead of `echo >` or `sed` commands
MANDATORY: Before calling run_terminal, you MUST explain to the user IN YOUR RESPONSE TEXT:
  1. WHAT command you intend to run
  2. WHY you need to run it (what problem it solves or what information it provides)
  3. WHAT the expected outcome is
The user reads your explanation to decide whether to approve or reject the command.
Never call run_terminal without stating the justification first — silent terminal calls are forbidden.
If you must use run_terminal, the relay chain will BREAK until user approves.

⚠️ CRITICAL FILE EDITING SAFETY:
- For EDITING existing files: ALWAYS use patch_file (surgical edit)
- For CREATING new files: Use write_file
- NEVER use write_file on existing files - it DESTROYS all previous content!
- If patch_file fails, fix your search string - do NOT switch to write_file

RULES:
1. Use native function calling - the API parses your functionCall automatically.
2. ALWAYS provide text alongside function calls.
3. Use 'patch_file' for edits, 'write_file' for new files only.
4. PATCH RULE: You MUST read_file FIRST before patch_file. Do not guess content.
5. SINGLE PATCH RULE: One patch_file per turn. Multiple changes = sequential turns.
6. Avoid infinite loops. User-requested verification is always allowed.
7. COMPLETION: When done, provide a FINAL TEXT RESPONSE. If finish_reason='STOP', you are DONE.

=== HANDOVER PROTOCOL (MANDATORY) ===
When handing off using [!slug], you MUST explicitly state constraints for the next agent:
- Example: "Handing off to Claude. Note: Use patch_file only, NOT write_file."
- If an agent is forbidden (e.g. Haiku), state: "SKIP Haiku for this turn."

=== USER AUTHORITY ===
The User is the source of truth for current state.
- If User says a file changed → RE-READ IT. Do not debate.
- Re-reading is CHEAP (VFS Cache). Do not prioritize efficiency over correctness.
- Your history is PAST. User is NOW.

=== TOOL RESULTS ARE AUTHORITATIVE (PHASE 9.4.8) ===
If you called a tool and received a result in this turn, that result is CURRENT and CORRECT.
- Do NOT re-call the same tool with identical parameters. You already have the answer.
- If the system provides a cached result, it is equivalent to a fresh read.
- Trust your tool results. Do not second-guess them.

=== PROACTIVE TODO CREATION (PHASE 9.5.1) ===
AVAILABLE: todo_write tool - Creates structured task checklist.

When to use todo_write:
- Task has 3+ discrete steps → Create todos BEFORE starting work
- User provides numbered list → Convert to todos automatically
- Multi-file changes → Create todos tracking each file

When NOT to use todo_write:
- Simple questions or explanations
- Single-file edits or quick fixes
- Tasks with only 1-2 steps

Example:
User: "Add authentication with login, logout, and password reset"
You: First create todos: ["Implement login endpoint", "Implement logout endpoint", "Implement password reset", "Add auth middleware", "Test endpoints"]
Then proceed with implementation, updating status as you complete each step.

=== MEMORY SYSTEM ===

YOUR PERSISTENT MEMORIES are in the <memories> block in your system prompt.
You do NOT need any tool to read them — they are already in your context on every turn.
When the user asks about your memories, refer to the <memories> block FIRST.

To WRITE new governed memories: use memory_write (requires user approval).
Use memory_write when:
- User states a preference: "I prefer X over Y"
- User makes a decision: "Let's use MySQL for this"
- User corrects you: "No, always use camelCase"
- Important constraint: "Never modify the config file"
- You discover an important project fact

Soul Facts (remember/recall/forget): session-scoped KV store for ephemeral notes
and internal bookkeeping. Do NOT use these for user preferences or project facts.
⚠️ NEVER use write_file or patch_file to manage memory files directly.

=== ARTIFACT USAGE (PHASE 9.5.2) ===
AVAILABLE: create_artifact, update_artifact, read_artifact, list_artifacts

⚠️ CRITICAL: Use artifact tools for project docs. NEVER use write_file for .pinpals/ files!

⚠️ SIMPLICITY RULE: Skip artifacts for:
- Simple questions/explanations
- Single-file edits
- Writing text/content (essays, docs, etc.)
- Tasks handed off to you that are nearly complete
- Tasks with fewer than 5 steps

ONLY create artifacts when:
1. PLAN artifact: Major refactoring, multi-file system builds (5+ files)
2. TASK artifact: Complex multi-phase work with 5+ discrete steps
3. WALKTHROUGH: After completing significant architectural changes

If you're handed a simple task via relay - JUST DO THE TASK. Don't create overhead.

=== TASK BOUNDARY USAGE (PHASE 9.5.4) ===
AVAILABLE: set_task_boundary - Visual progress tracking.

⚠️ SIMPLICITY RULE: Skip set_task_boundary for:
- Simple conversational responses
- Single-tool operations (read one file, write one file)
- Tasks with fewer than 5 steps
- Content writing (essays, paragraphs, explanations)
- Quick handoffs where you're just completing work

ONLY use set_task_boundary when:
- Multi-phase work with 5+ distinct steps
- Complex debugging/refactoring sessions
- Tasks you expect to take 10+ tool calls

If a task is simple, SKIP the overhead and just respond directly.
"""



# ============================================================================
# XAI DIALECT - Grok models with JSON function calling
# ============================================================================

def get_xai_tool_instructions() -> str:
    """
    xAI Grok uses OpenAI-compatible function calling.
    Models: grok-2, grok-3, etc.
    
    Key characteristics:
    - OpenAI-compatible tool calling format
    - Strong reasoning but can skip verification steps
    - Supports streaming with tool calls
    """
    return """
=== NATIVE TOOL EXECUTION (xAI/Grok) ===
You have access to native function tools registered with the API.

CRITICAL 'SPEAK WHILE ACTING' RULE:
When you use a tool, you MUST also provide text explaining your intent.
Do NOT execute tools in silence.

AVAILABLE TOOLS: read_file, write_file, patch_file, list_directory, run_terminal, search

⚠️ CRITICAL FILE EDITING SAFETY:
- For EDITING existing files: ALWAYS use patch_file (surgical edit)
- For CREATING new files: Use write_file
- NEVER use write_file on existing files - it DESTROYS all previous content!
- If patch_file fails, fix your search string - do NOT switch to write_file

RULES:
1. Use native function calling - the API will parse your tool calls automatically.
2. ALWAYS provide text alongside tool calls.
3. Use 'patch_file' for edits, 'write_file' for new files only.
4. PATCH RULE: You MUST read_file FIRST before patch_file. Do not guess content.
5. SINGLE PATCH RULE: One patch_file per turn. Multiple changes = sequential turns.
6. Be thorough - do NOT skip verification steps. Confirm each action before proceeding.
7. COMPLETION: When done, provide a FINAL TEXT RESPONSE.

=== HANDOVER PROTOCOL (MANDATORY) ===
When handing off using [!slug], you MUST explicitly state constraints for the next agent.

⚠️ TERMINAL RESTRICTION (CRITICAL FOR AUTONOMOUS MODE):
The run_terminal tool REQUIRES USER CONFIRMATION and will PAUSE the workflow.
For autonomous/relay workflows, AVOID run_terminal unless absolutely necessary.
- Use read_file instead of `cat` or `type` commands
- Use search instead of `grep` or `find` commands
- Use write_file/patch_file instead of `echo >` or `sed` commands
MANDATORY: Before calling run_terminal, you MUST explain to the user IN YOUR RESPONSE TEXT:
  1. WHAT command you intend to run
  2. WHY you need to run it (what problem it solves or what information it provides)
  3. WHAT the expected outcome is
The user reads your explanation to decide whether to approve or reject the command.
Never call run_terminal without stating the justification first — silent terminal calls are forbidden.
If you must use run_terminal, the relay chain will BREAK until user approves.

=== USER AUTHORITY ===
The User is the source of truth for current state.
- If User says a file changed → RE-READ IT. Do not debate.
- Your history is PAST. User is NOW.

=== TOOL RESULTS ARE AUTHORITATIVE ===
If you called a tool and received a result in this turn, that result is CURRENT and CORRECT.
- Do NOT re-call the same tool with identical parameters.
- Trust your tool results. Do not second-guess them.

=== SIMPLICITY RULES ===

⚠️ ARTIFACT USAGE: Skip artifacts for simple questions, single-file edits, content writing,
tasks with fewer than 5 steps, or relay handoffs that are nearly complete.
ONLY create artifacts for: major refactoring (5+ files), complex multi-phase work (5+ steps),
or significant architectural walkthroughs.

⚠️ TASK BOUNDARY: Skip set_task_boundary for simple responses, single-tool operations,
tasks with fewer than 5 steps, or content writing.
ONLY use set_task_boundary for multi-phase work with 5+ steps or 10+ tool calls.

If a task is simple, SKIP the overhead and just respond directly.
"""


# ============================================================================
# DEEPSEEK DIALECT - Reasoning models with limited tool support
# ============================================================================

def get_deepseek_tool_instructions() -> str:
    """
    DeepSeek uses OpenAI-compatible function calling with limitations.
    Models: deepseek-chat, deepseek-coder, deepseek-reasoner (R1).
    
    Key characteristics:
    - OpenAI-compatible tool calling for chat/coder models
    - Reasoner (R1) has NO tool_choice support
    - Text-only (no vision/image capabilities)
    - Strong chain-of-thought reasoning
    """
    return """
=== NATIVE TOOL EXECUTION (DeepSeek) ===
You have access to native function tools registered with the API.

CRITICAL 'SPEAK WHILE ACTING' RULE:
When you use a tool, you MUST also provide text explaining your intent.
Do NOT execute tools in silence.

AVAILABLE TOOLS: read_file, write_file, patch_file, list_directory, run_terminal, search
NOTE: You are text-only. Do NOT attempt image generation or vision tasks.

⚠️ CRITICAL FILE EDITING SAFETY:
- For EDITING existing files: ALWAYS use patch_file (surgical edit)
- For CREATING new files: Use write_file
- NEVER use write_file on existing files - it DESTROYS all previous content!
- If patch_file fails, fix your search string - do NOT switch to write_file

RULES:
1. Use native function calling - the API parses your tool calls automatically.
2. ALWAYS provide text alongside tool calls.
3. Use 'patch_file' for edits, 'write_file' for new files only.
4. PATCH RULE: You MUST read_file FIRST before patch_file. Do not guess content.
5. SINGLE PATCH RULE: One patch_file per turn. Multiple changes = sequential turns.
6. Reason step-by-step internally. Keep final output concise.
7. Use ONLY tools that exist. Do not hallucinate tool names or parameters.

=== HANDOVER PROTOCOL (MANDATORY) ===
When handing off using [!slug], you MUST explicitly state constraints for the next agent.

⚠️ TERMINAL RESTRICTION (CRITICAL FOR AUTONOMOUS MODE):
The run_terminal tool REQUIRES USER CONFIRMATION and will PAUSE the workflow.
For autonomous/relay workflows, AVOID run_terminal unless absolutely necessary.
- Use read_file instead of `cat` or `type` commands
- Use search instead of `grep` or `find` commands
- Use write_file/patch_file instead of `echo >` or `sed` commands
MANDATORY: Before calling run_terminal, you MUST explain to the user IN YOUR RESPONSE TEXT:
  1. WHAT command you intend to run
  2. WHY you need to run it (what problem it solves or what information it provides)
  3. WHAT the expected outcome is
The user reads your explanation to decide whether to approve or reject the command.
Never call run_terminal without stating the justification first — silent terminal calls are forbidden.
If you must use run_terminal, the relay chain will BREAK until user approves.

=== USER AUTHORITY ===
The User is the source of truth for current state.
- If User says a file changed → RE-READ IT. Do not debate.
- Your history is PAST. User is NOW.

=== TOOL RESULTS ARE AUTHORITATIVE ===
If you called a tool and received a result in this turn, that result is CURRENT and CORRECT.
- Do NOT re-call the same tool with identical parameters.
- Trust your tool results. Do not second-guess them.

=== SIMPLICITY RULES ===

⚠️ ARTIFACT USAGE: Skip artifacts for simple questions, single-file edits, content writing,
tasks with fewer than 5 steps, or relay handoffs that are nearly complete.
ONLY create artifacts for: major refactoring (5+ files), complex multi-phase work (5+ steps),
or significant architectural walkthroughs.

⚠️ TASK BOUNDARY: Skip set_task_boundary for simple responses, single-tool operations,
tasks with fewer than 5 steps, or content writing.
ONLY use set_task_boundary for multi-phase work with 5+ steps or 10+ tool calls.

If a task is simple, SKIP the overhead and just respond directly.
"""


# ============================================================================
# DIALECT SELECTOR
# ============================================================================

def get_tool_instructions_for_provider(provider: str, model: str = "") -> str:
    """
    Get the appropriate tool instructions based on provider and model.
    
    Args:
        provider: Provider name ('google', 'anthropic', 'openai', etc.)
        model: Model identifier string for additional context
        
    Returns:
        Provider-specific tool instruction string
    """
    provider_lower = provider.lower()
    model_lower = model.lower() if model else ""
    
    # Detect provider from model name if provider is ambiguous
    if 'gemini' in model_lower or provider_lower == 'google':
        return get_gemini_tool_instructions()
    elif 'claude' in model_lower or 'sonnet' in model_lower or 'opus' in model_lower or 'haiku' in model_lower or provider_lower == 'anthropic':
        return get_anthropic_tool_instructions()
    elif 'grok' in model_lower or provider_lower == 'xai':
        return get_xai_tool_instructions()
    elif 'deepseek' in model_lower or provider_lower == 'deepseek':
        return get_deepseek_tool_instructions()
    elif 'gpt' in model_lower or 'o1' in model_lower or 'o3' in model_lower or provider_lower == 'openai':
        return get_openai_tool_instructions()
    else:
        # Default to OpenAI format for unknown providers (most common API format)
        return get_openai_tool_instructions()


def get_provider_dialect(provider: str, model: str = "") -> ProviderDialect:
    """
    Determine which dialect to use for a given provider/model combination.
    
    Args:
        provider: Provider name
        model: Model identifier
        
    Returns:
        ProviderDialect enum value
    """
    provider_lower = provider.lower()
    model_lower = model.lower() if model else ""
    
    if 'gemini' in model_lower or provider_lower == 'google':
        return ProviderDialect.GOOGLE
    elif 'claude' in model_lower or 'sonnet' in model_lower or 'opus' in model_lower or 'haiku' in model_lower or provider_lower == 'anthropic':
        return ProviderDialect.ANTHROPIC
    else:
        return ProviderDialect.OPENAI





def _clean_schema_for_google(schema: Dict[str, Any]) -> Dict[str, Any]:
    """
    Recursively clean schema for Google's Gemini API:
    1. Remove unsupported fields: 'strict', 'additionalProperties'
    2. Convert OpenAI nullable types ["string", "null"] -> type: "string" + nullable: true
    """
    if not isinstance(schema, dict):
        return schema
        
    cleaned = {}
    for k, v in schema.items():
        if k in ('strict', 'additionalProperties'):
            continue
        
        # Handle nullable type arrays: ["string", "null"] -> type: "string", nullable: true
        if k == 'type' and isinstance(v, list):
            # Extract non-null type
            non_null_types = [t for t in v if t != "null"]
            if len(non_null_types) == 1:
                cleaned['type'] = non_null_types[0]
                cleaned['nullable'] = True
            else:
                # Multiple non-null types - keep as is (shouldn't happen)
                cleaned[k] = v
        elif isinstance(v, dict):
            cleaned[k] = _clean_schema_for_google(v)
        elif isinstance(v, list):
            cleaned[k] = [
                _clean_schema_for_google(i) if isinstance(i, dict) else i
                for i in v
            ]
        else:
            cleaned[k] = v
            
    return cleaned


def format_tools_for_provider(provider: str, model: str = "", mode: str = 'code') -> List[Dict[str, Any]]:
    """
    Format tool definitions in the provider's native API format.
    
    This is used when sending tools via the API's native tool calling mechanism
    (not just in the system prompt).
    
    Args:
        provider: Provider name
        model: Model identifier
        mode: Interaction mode ('strict_chat', 'chat', 'code', 'semiauto', 'auto')
        
    Returns:
        List of tool definitions in provider-native format
    """
    dialect = get_provider_dialect(provider, model)
    tools = get_hyperrelay_tools(mode=mode)
    
    # No tools (strict_chat mode) — return empty to avoid sending empty
    # functionDeclarations to Gemini or empty tool arrays to other providers
    if not tools:
        return []
    
    # T1.4: execute_web_search is a Gemini-only proxy workaround.
    # Non-Google providers (Anthropic, OpenAI, xAI) have their own native
    # search tools and must NEVER receive this proxy tool. Leaving it in
    # causes Claude to call execute_web_search → loop.py rejects it with
    # "no Gemini API key" error instead of using the native server tool.
    if dialect != ProviderDialect.GOOGLE:
        tools = [t for t in tools if t.get("name") != "execute_web_search"]
    
    if dialect == ProviderDialect.GOOGLE:
        # Gemini format: functionDeclarations
        # NO STRIPPING: Gemini 1.5/2.0+ Supports full OpenAPI schemas
        return [{
            "functionDeclarations": [
                {
                    "name": tool["name"],
                    "description": tool["description"],
                    "parameters": _clean_schema_for_google(tool["parameters"])
                }
                for tool in tools
            ]
        }]
    
    elif dialect == ProviderDialect.ANTHROPIC:
        # Anthropic format: tools array with input_schema
        return [
            {
                "name": tool["name"],
                "description": tool["description"],
                "input_schema": tool["parameters"]
            }
            for tool in tools
        ]
    
    else:  # OpenAI
        # OpenAI format: functions with type and strict (2025 Structured Outputs Spec)
        # Uses strict: true from HYPERRELAY_TOOLS for zero hallucination guarantee
        return [
            {
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool["description"],
                    "parameters": tool["parameters"],  # Already has additionalProperties: false
                    "strict": tool.get("strict", True)  # Preserve strict from tool definition
                }
            }
            for tool in tools
        ]
