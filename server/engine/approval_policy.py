"""
Approval Policy
===============
Derives per-request tool-approval behaviour from the active interaction mode.

Consumed by:
  - tool_gate.py  — decides auto-approve vs manual gate vs terminal block
  - llm_bridge.py — filters which tools are included in the LLM prompt

Public API:
    ApprovalPolicy       — dataclass describing the full approval contract
    build_approval_policy(interaction_mode, overtime_auto_approve) -> ApprovalPolicy
    is_terminal_tool(tool_name) -> bool
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Set


# ── Soft tools allowed in Chat mode ─────────────────────────────────────────
# Everything else is stripped from the prompt when mode == 'chat'.
SOFT_TOOLS: Set[str] = {
    "web_search",
    "web_fetch",
    "search",
    "fetch_webpage",
    "image_generation",
    "generate_image",
    "dall_e",
}

# ── Terminal / shell tools that require manual approval in Semi-Auto mode ────
TERMINAL_TOOLS: Set[str] = {
    "bash",
    "terminal",
    "execute",
    "execute_command",
    "run_command",
    "shell_exec",
    "shell",
    "run",
}


@dataclass
class ApprovalPolicy:
    """
    Full approval contract for a single request.

    Fields
    ------
    block_all_tools : bool
        True for strict_chat — no tools are sent to the LLM at all.
    allowed_tools : Optional[Set[str]]
        Non-None for chat mode — only these tool names reach the LLM.
        None means all tools are allowed.
    auto_approve_all : bool
        True for auto / heartbeat / overtime-with-toggle-on.
        tool_gate skips the manual approval wait.
    terminal_requires_approval : bool
        True for semiauto — terminal tools bypass auto-approve and fall
        through to the manual gate even when other tools are auto-approved.
    mode : str
        Raw interaction_mode string (for logging / debugging).
    """
    block_all_tools: bool = False
    allowed_tools: Optional[Set[str]] = None
    auto_approve_all: bool = False
    terminal_requires_approval: bool = False
    mode: str = "code"


def build_approval_policy(
    interaction_mode: str,
    overtime_auto_approve: bool = False,
) -> ApprovalPolicy:
    """
    Derive an ApprovalPolicy from the active interaction mode.

    Args:
        interaction_mode:      The mode string sent by the frontend.
        overtime_auto_approve: Over Time panel toggle — only consulted when
                               interaction_mode == 'orchestra'.

    Returns:
        ApprovalPolicy describing the full approval contract for this request.
    """
    mode = (interaction_mode or "code").strip().lower()

    if mode == "strict_chat":
        return ApprovalPolicy(
            block_all_tools=True,
            mode=mode,
        )

    if mode == "chat":
        return ApprovalPolicy(
            allowed_tools=SOFT_TOOLS,
            mode=mode,
        )

    if mode == "code":
        # All tools, every call requires manual approval.
        return ApprovalPolicy(mode=mode)

    if mode == "heartbeat":
        return ApprovalPolicy(auto_approve_all=True, mode=mode)

    if mode == "semiauto":
        return ApprovalPolicy(
            auto_approve_all=True,
            terminal_requires_approval=True,
            mode=mode,
        )

    if mode == "auto":
        return ApprovalPolicy(auto_approve_all=True, mode=mode)

    if mode == "orchestra":
        # Over Time mode: user decides via side-panel toggle.
        return ApprovalPolicy(
            auto_approve_all=bool(overtime_auto_approve),
            mode=mode,
        )

    # Unknown / future modes — default to safe manual approval.
    return ApprovalPolicy(mode=mode)


def is_terminal_tool(tool_name: str) -> bool:
    """
    Return True if tool_name is a terminal/shell execution tool.

    Used by tool_gate in semiauto mode to force manual approval
    even when auto_approve_all is True.
    """
    if not tool_name:
        return False
    name = tool_name.strip().lower()
    if name in TERMINAL_TOOLS:
        return True
    # Catch variants like 'bash_exec', 'run_shell', 'terminal_exec'
    return any(t in name for t in ("bash", "shell", "terminal", "execute", "run_cmd"))
