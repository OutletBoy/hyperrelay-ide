from __future__ import annotations

from dataclasses import dataclass, field
from typing import FrozenSet, Tuple


@dataclass(frozen=True)
class ActionScannerPolicy:
    version: str = "t2.1-deterministic-v1"
    always_manual_tools: FrozenSet[str] = field(
        default_factory=lambda: frozenset(
            {
                "memory_write",
                "update_identity",
                "learning_write",
                "role_write",
                "skill_write",
                "workflow_write",
                "rules_write",
                "soul_write",
            }
        )
    )
    read_only_tools: FrozenSet[str] = field(
        default_factory=lambda: frozenset(
            {
                "read_file",
                "read_dir",
                "list_directory",
                "search",
                "codebase_search",
                "read_checkpoint",
                "recall",
            }
        )
    )
    session_safe_tools: FrozenSet[str] = field(
        default_factory=lambda: frozenset(
            {
                "remember",
                "forget",
                "todo_write",
                "generate_image",
            }
        )
    )
    terminal_tools: FrozenSet[str] = field(
        default_factory=lambda: frozenset({"run_terminal", "shell", "exec"})
    )
    file_mutation_tools: FrozenSet[str] = field(
        default_factory=lambda: frozenset(
            {"write_file", "create_file", "append_file", "patch_file", "delete_file", "delete"}
        )
    )
    block_categories: FrozenSet[str] = field(
        default_factory=lambda: frozenset(
            {
                "missing_tool_name",
                "path_escape",
                "system_root_access",
                "mass_destruction",
                "secret_exfiltration",
                "security_tampering",
                "unauthorized_outbound",
                "database_destruction",
            }
        )
    )
    review_categories: FrozenSet[str] = field(
        default_factory=lambda: frozenset(
            {
                "always_manual_tool",
                "control_surface",
                "delete_operation",
                "command_installation",
                "scanner_ambiguity",
                "scanner_error",
            }
        )
    )
    control_surface_fragments: Tuple[str, ...] = (
        ".pinpals/customizations.json",
        ".pinpals/memories.json",
        ".pinpals/learning.json",
        ".pinpals/soul.json",
        ".pinpals/identity",
        ".pinpals/skills",
        ".pinpals/security",
        "relay/config.json",
        "relay/roles.json",
        "relay/workspaces",
        "docs/master-project-guide",
    )
    system_root_prefixes: Tuple[str, ...] = (
        "c:/windows",
        "c:/program files",
        "c:/program files (x86)",
        "c:/users/public",
        "/etc",
        "/usr",
        "/bin",
        "/sbin",
        "/var",
        "/boot",
        "/sys",
        "/proc",
    )
    dangerous_command_patterns: Tuple[Tuple[str, str, str], ...] = (
        ("terminal.mass_delete.rm_rf", "mass_destruction", r"\brm\s+-rf\s+([/\\]|\.\.|\*)"),
        ("terminal.mass_delete.del", "mass_destruction", r"\bdel\b[^\n]*\s/[sq]"),
        ("terminal.disk.format", "mass_destruction", r"\b(format|mkfs|diskpart|dd\s+if=)\b"),
        ("terminal.registry.delete", "security_tampering", r"\breg\s+delete\b"),
        ("terminal.firewall.disable", "security_tampering", r"(firewall\s+set\s+allprofiles\s+state\s+off|set-mppreference|disableRealtimeMonitoring)"),
        ("terminal.db.drop", "database_destruction", r"\b(drop\s+database|drop\s+table|truncate\s+table)\b"),
        ("terminal.secret.env_exfil", "secret_exfiltration", r"(curl|wget|invoke-webrequest|scp|ftp|nc|netcat)[^\n]*([$%](env:)?[a-z_][a-z0-9_]*|authorization:|bearer\s+)"),
        ("terminal.outbound.remote_shell", "unauthorized_outbound", r"\b(ssh|scp|ftp|nc|netcat)\b"),
    )
    manual_command_patterns: Tuple[Tuple[str, str, str], ...] = (
        ("terminal.install", "command_installation", r"\b(pip|pip3|npm|pnpm|yarn|apt|apt-get|brew|winget|choco)\s+(install|add|upgrade|remove|uninstall)\b"),
    )


def default_action_scanner_policy() -> ActionScannerPolicy:
    return ActionScannerPolicy()
