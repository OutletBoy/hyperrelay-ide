"""
Phase 8.3: Tagged Relay Context
================================
Provides structured context for multi-agent relay handoffs.

Key Components:
- HandoffMetadata: WHO triggered the handoff and WHY
- TurnSummary: Summarized history of each agent's turn
- RelayContextBuilder: Builds the "Relay Envelope" for clean context passing
"""

from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any
from datetime import datetime
import re


@dataclass
class HandoffMetadata:
    """
    Tracks the context of WHO triggered the handoff and WHY.
    Created when [!slug] is detected in loop.py.
    """
    source_agent_id: str          # "claude-sonnet"
    source_agent_name: str        # "Claude Sonnet 4.5"
    trigger_message: str          # The full message that contained [!slug]
    trigger_message_id: str       # msg_abc123 (for traceability)
    original_requester: str       # "User" or agent name if chained
    handoff_tag: str              # "[!gem3]" - the exact tag used
    target_slug: str              # "gem3" - extracted slug
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    
    def to_dict(self) -> Dict[str, Any]:
        """Serialize to dict for session storage."""
        return {
            "source_agent_id": self.source_agent_id,
            "source_agent_name": self.source_agent_name,
            "trigger_message": self.trigger_message,
            "trigger_message_id": self.trigger_message_id,
            "original_requester": self.original_requester,
            "handoff_tag": self.handoff_tag,
            "target_slug": self.target_slug,
            "timestamp": self.timestamp,
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "HandoffMetadata":
        """Deserialize from dict."""
        return cls(
            source_agent_id=data.get("source_agent_id", "unknown"),
            source_agent_name=data.get("source_agent_name", "Unknown Agent"),
            trigger_message=data.get("trigger_message", ""),
            trigger_message_id=data.get("trigger_message_id", ""),
            original_requester=data.get("original_requester", "User"),
            handoff_tag=data.get("handoff_tag", ""),
            target_slug=data.get("target_slug", ""),
            timestamp=data.get("timestamp", datetime.now().isoformat()),
        )


@dataclass
class TurnSummary:
    """
    Summarized history of a single agent's turn.
    Each turn is CLEARLY SEPARATED and ATTRIBUTED to its author.
    """
    turn_number: int              # 1, 2, 3...
    agent_id: str                 # "gpt-5.1"
    agent_name: str               # "GPT-5.1"
    action_summary: str           # "Created fun.html with Neon Constellation art"
    tools_used: List[str] = field(default_factory=list)         # ["write_file(fun.html)"]
    tool_results: List[str] = field(default_factory=list)       # ["✅ 17959 bytes written"]
    handoff_target: Optional[str] = None  # "gem3" or None
    message_id: str = ""          # "msg_abc123"
    
    def render(self) -> str:
        """Render this turn as a boxed text block."""
        handoff_str = f"→ {self.handoff_target}" if self.handoff_target else "None"
        
        lines = [
            f"┌─ Turn {self.turn_number} ──────────────────────────────────────────────────────┐",
            f"│ Agent: {self.agent_name}",
            f"│ Action: {self.action_summary[:120]}",
        ]
        
        # BUG-8 EVOLUTION: Show each tool + result pair with enough detail
        # to let the receiving agent understand what succeeded and what failed.
        if self.tools_used:
            for i, tool_name in enumerate(self.tools_used):
                result = self.tool_results[i] if i < len(self.tool_results) else ""
                lines.append(f"│   {tool_name}: {result[:150]}")
        
        lines.append(f"│ Handed off to: {handoff_str}")
        lines.append("└───────────────────────────────────────────────────────────────┘")
        
        return "\n".join(lines)


class RelayContextBuilder:
    """
    Builds the "Relay Envelope" - a structured context for relay handoffs.
    
    Instead of passing raw conversation history, we wrap context in a
    Tagged Envelope with clear sections:
    - YOUR IDENTITY: Who the agent IS
    - HANDOFF CONTEXT: Who summoned them and why
    - RELAY HISTORY: Previous turns (summarized)
    - USER REQUEST: Original user message
    - YOUR TASK: What to do next
    """
    
    # Pattern to extract text content from Content-Part arrays
    THOUGHT_PATTERN = re.compile(r'<thought>.*?</thought>', re.DOTALL)
    
    def __init__(self, max_turns: int = 5, max_message_chars: int = 500):
        """
        Args:
            max_turns: Maximum number of previous turns to include
            max_message_chars: Maximum characters per message summary
        """
        self.max_turns = max_turns
        self.max_message_chars = max_message_chars
    
    def build_envelope(
        self,
        current_agent_id: str,
        current_agent_name: str,
        handoff_meta: HandoffMetadata,
        user_request: str,
        previous_turns: List[TurnSummary],
        active_constraints: List[str] = None,
    ) -> str:
        """
        Build the tagged context envelope for relay.
        
        Args:
            current_agent_id: The ID of the agent receiving the handoff
            current_agent_name: The display name of the receiving agent
            handoff_meta: Metadata about WHO triggered this handoff
            user_request: The original user message that started the chain
            previous_turns: Summarized history of previous agent turns
            
        Returns:
            Formatted envelope string to inject as context
        """
        envelope_parts = []
        
        # === SECTION 1: IDENTITY ASSERTION ===
        envelope_parts.append(self._build_identity_section(
            current_agent_id, 
            current_agent_name,
            handoff_meta.source_agent_name
        ))
        # === SECTION 1.5: ACTIVE CONSTRAINTS ===
        if active_constraints:
            envelope_parts.append(self._build_constraints_section(active_constraints))
        
        # === SECTION 2: HANDOFF CONTEXT ===
        envelope_parts.append(self._build_handoff_section(handoff_meta))
        
        # === SECTION 3: RELAY HISTORY ===
        if previous_turns:
            envelope_parts.append(self._build_history_section(previous_turns))
        
        # === SECTION 4: USER REQUEST ===
        envelope_parts.append(self._build_user_request_section(user_request))
        
        # === SECTION 5: YOUR TASK ===
        envelope_parts.append(self._build_task_section())
        
        return "\n\n".join(envelope_parts)
    
    def _build_constraints_section(self, constraints: List[str]) -> str:
        """Build the active constraints section (Hippocampus/Phase 13.2)."""
        rules = "\n".join([f"{i+1}. {rule}" for i, rule in enumerate(constraints)])
        return f"""═══════════════════════════════════════════════════════════════════
[ACTIVE CONSTRAINTS]
The following rules are MANDATORY and persist across all agents:
{rules}
═══════════════════════════════════════════════════════════════════"""

    def _build_identity_section(
        self, 
        agent_id: str, 
        agent_name: str,
        previous_agent: str
    ) -> str:
        """Build the identity assertion section."""
        return f"""═══════════════════════════════════════════════════════════════════
[YOUR IDENTITY]
═══════════════════════════════════════════════════════════════════
YOU ARE: {agent_name} (ID: {agent_id})
This is YOUR turn in a multi-agent relay.
The previous agent was: {previous_agent}

⚠️ DO NOT identify as {previous_agent}.
Completed actions are logged below. Proceed with new work or re-verify if asked.
═══════════════════════════════════════════════════════════════════"""

    def _build_handoff_section(self, meta: HandoffMetadata) -> str:
        """Build the handoff context section."""
        # Truncate trigger message if too long
        trigger_msg = meta.trigger_message
        if len(trigger_msg) > self.max_message_chars:
            trigger_msg = trigger_msg[:self.max_message_chars] + "..."
        
        # Strip any thought blocks from the trigger message
        trigger_msg = self.THOUGHT_PATTERN.sub('[thought removed]', trigger_msg)
        
        return f"""═══════════════════════════════════════════════════════════════════
[HANDOFF CONTEXT] (Who summoned you and why)
═══════════════════════════════════════════════════════════════════
Handed off by: {meta.source_agent_name}
Handoff tag used: {meta.handoff_tag}
Message ID: {meta.trigger_message_id}

Trigger message:
> {trigger_msg}

Original request from: {meta.original_requester}
═══════════════════════════════════════════════════════════════════"""

    def _build_history_section(self, turns: List[TurnSummary]) -> str:
        """Build the relay history section with boxed turns."""
        # Only include last N turns
        recent_turns = turns[-self.max_turns:] if len(turns) > self.max_turns else turns
        
        turn_blocks = []
        for turn in recent_turns:
            turn_blocks.append(turn.render())
        
        return f"""═══════════════════════════════════════════════════════════════════
[RELAY HISTORY] - Each turn below was made by a DIFFERENT agent
═══════════════════════════════════════════════════════════════════

{chr(10).join(turn_blocks)}

═══════════════════════════════════════════════════════════════════"""

    def _build_user_request_section(self, user_request: str) -> str:
        """Build the user's original request section."""
        # Truncate if too long
        if len(user_request) > self.max_message_chars:
            user_request = user_request[:self.max_message_chars] + "..."
        
        return f"""═══════════════════════════════════════════════════════════════════
[USER'S ORIGINAL REQUEST]
═══════════════════════════════════════════════════════════════════
{user_request}
═══════════════════════════════════════════════════════════════════"""

    def _build_task_section(self) -> str:
        """Build the task instruction section."""
        return """═══════════════════════════════════════════════════════════════════
[YOUR TASK]
═══════════════════════════════════════════════════════════════════
Continue the relay. Add YOUR contribution based on the user's request.

Match your approach to the task type:
• Text/content requests (essays, explanations, paragraphs, stories):
  → Write the content DIRECTLY in your response. No tools needed.
• Code/file requests (fix, edit, create, implement):
  → Use the appropriate tools (read_file, write_file, patch_file, etc.)

When your contribution is complete, hand off to the next agent
using [!slug] format if the relay should continue.

Remember:
- Add your name to any credits/logs
- History shows completed work. Focus on new tasks; verify when requested.
- You may read files to understand current state before acting
═══════════════════════════════════════════════════════════════════"""


def summarize_turn_from_message(
    message: Dict[str, Any],
    turn_number: int,
    agent_roster: Optional[Dict[str, str]] = None
) -> Optional[TurnSummary]:
    """
    Convert a raw chat message into a TurnSummary.
    
    Args:
        message: A message dict from chat history
        turn_number: The turn number to assign
        agent_roster: Optional dict mapping agent_id to agent_name
        
    Returns:
        TurnSummary or None if message is not from an assistant
    """
    role = message.get("role", message.get("sender", ""))
    if role not in ("assistant", "AI"):
        return None
    
    agent_id = message.get("agent_id", "unknown")
    agent_name = message.get("author", agent_roster.get(agent_id, agent_id) if agent_roster else agent_id)
    message_id = message.get("id", "")
    
    # Extract content - handle both string and Content-Part array
    content = message.get("content", message.get("message", ""))
    
    tools_used = []
    tool_results = []
    action_summary = ""
    handoff_target = None
    
    if isinstance(content, list):
        # Content-Part array
        text_parts = []
        for part in content:
            if isinstance(part, dict):
                part_type = part.get("type", "")
                
                if part_type == "text":
                    text_parts.append(part.get("text", "")[:200])
                    
                elif part_type in ("tool_use", "function_call"):
                    # PHASE 8.4: Tool ID Stripping
                    # We intentionally capture ONLY the tool NAME, not the tool_id.
                    # Tool IDs (like "toolu_01H4zs13JLeKa7B6MVsaVM9J") are unique per-call
                    # and must NOT be passed to the next agent, as this could cause:
                    # 1. Identity confusion (agent thinks it made the call)
                    # 2. Tool result association bugs
                    # 3. Duplicate execution attempts
                    tool_name = part.get("name", part.get("tool", "unknown"))
                    # BUG-8 EVOLUTION: Include target filepath for file ops
                    params = part.get("params", part.get("input", {}))
                    target_path = params.get("path", "") if isinstance(params, dict) else ""
                    tool_label = f"{tool_name}({target_path})" if target_path else tool_name
                    tools_used.append(tool_label)  # Name + path, NO ID
                    
                elif part_type == "tool_result":
                    result = part.get("content", "")
                    is_error = part.get("is_error", False)
                    if isinstance(result, str):
                        # BUG-8 EVOLUTION: 150-char truncation so error
                        # messages are readable by the receiving agent
                        if is_error or "Error" in result or "error" in result:
                            tool_results.append("❌ " + result[:150])
                        elif "Successfully" in result or "Staged" in result:
                            tool_results.append("✅ " + result[:150])
                        else:
                            tool_results.append(result[:150])
        
        action_summary = " ".join(text_parts)[:150] if text_parts else "Tool execution"
        
    elif isinstance(content, str):
        action_summary = content[:150]
    
    # Clean summary - remove thought tags
    action_summary = re.sub(r'<thought>.*?</thought>', '', action_summary, flags=re.DOTALL)
    action_summary = action_summary.strip()
    if not action_summary:
        action_summary = f"Used {len(tools_used)} tool(s)" if tools_used else "Response"
    
    # Detect handoff
    handoff_match = re.search(r'\[!(\w+)\]', str(content))
    if handoff_match:
        handoff_target = handoff_match.group(1)
    
    return TurnSummary(
        turn_number=turn_number,
        agent_id=agent_id,
        agent_name=agent_name,
        action_summary=action_summary,
        tools_used=tools_used,
        tool_results=tool_results,
        handoff_target=handoff_target,
        message_id=message_id,
    )


def build_turns_from_chat_history(
    chat_history: List[Dict[str, Any]],
    agent_roster: Optional[Dict[str, str]] = None
) -> List[TurnSummary]:
    """
    Convert full chat history into a list of TurnSummary objects.
    Only includes assistant messages (not user messages).
    
    Args:
        chat_history: List of message dicts from chat file
        agent_roster: Optional mapping of agent_id to agent_name
        
    Returns:
        List of TurnSummary objects
    """
    turns = []
    turn_number = 0
    
    for msg in chat_history:
        summary = summarize_turn_from_message(msg, turn_number + 1, agent_roster)
        if summary:
            turn_number += 1
            summary.turn_number = turn_number
            turns.append(summary)
    
    return turns
