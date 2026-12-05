"""Section builders moved out of ``dynamic_registry.py`` (sec-9).

toolsfirst S1: ``dynamic_registry.py`` was past the 700-line soft limit
(714). Its own header names the split line -- section BUILDERS move out, the
DESCRIPTOR TABLE stays -- so the registry keeps the one readable answer to
"what sections exist and in what order". ``section_builders.py`` took the
first two builders (self_improvement, saved_notes); this module takes the
registry's own builders as they move. Each is imported by
``dynamic_registry`` and listed in ``get_default_registry`` exactly as
before; the moves change no prompt byte.

Moved so far:

- ``build_relay_protocol`` (the multi-agent relay section), moved unchanged
  from ``dynamic_registry._build_relay_protocol`` (still importable there by
  that name).
"""
from __future__ import annotations

import json as _json
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # the registry imports this module; types only, no cycle
    from server.engine_rebuild.dynamic_registry import SectionBuildContext

_NON_RELAY_PROVIDERS = frozenset({"claude_code"})


def build_relay_protocol(ctx: "SectionBuildContext") -> str | None:
    """Emit the multi-agent relay handoff protocol with a live agent directory.

    Reads the agent roster from ``relay/roster.json``, filters to enabled
    peer agents (excluding the current agent and non-API providers), and
    builds a concrete directory of available handoff targets with their
    summon tags.  If no peers are available, emits a relay-disabled notice
    instead.

    When the UI relay toggle is OFF (session_context['relay_enabled'] is
    False), the entire section is omitted so the model never learns the
    protocol -- matching the Stable engine's behaviour where handoff
    instructions are simply not injected.  This avoids wasting tokens on
    [!slug] emissions that the server and frontend gates would refuse
    anyway.
    """
    if ctx.session_context.get("relay_enabled", True) is False:
        return None
    if not ctx.relay_dir:
        return None

    roster_path = Path(ctx.relay_dir) / "roster.json"
    try:
        roster_data = _json.loads(roster_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, _json.JSONDecodeError, OSError):
        return None

    agents = roster_data.get("agents", [])
    if not isinstance(agents, list):
        return None

    # Filter to enabled peer agents that are reachable via API
    peers: list[dict] = []
    for agent in agents:
        if not isinstance(agent, dict):
            continue
        if not agent.get("enabled", False):
            continue
        if agent.get("id") == ctx.agent_id:
            continue
        if agent.get("is_summarizer", False):
            continue
        if agent.get("provider", "") in _NON_RELAY_PROVIDERS:
            continue
        slug = agent.get("slug", "")
        name = agent.get("name", "")
        if slug and name:
            peers.append({"name": name, "slug": slug})

    if not peers:
        # No handoff targets available -- inform the model
        return (
            "MULTI-AGENT RELAY: DISABLED (no peer agents available)\n\n"
            "Do not attempt to delegate or hand off to other agents. "
            "Complete your response fully without referencing handoff "
            "mechanisms."
        )

    # Build the agent directory table
    directory_lines = ["AVAILABLE AGENTS (LIVE DIRECTORY)", ""]
    directory_lines.append("| Agent | Summon Tag |")
    directory_lines.append("| :--- | :--- |")
    slug_list: list[str] = []
    for peer in peers:
        directory_lines.append(f"| {peer['name']} | `[!{peer['slug']}]` |")
        slug_list.append(f"[!{peer['slug']}]")

    valid_tags = ", ".join(slug_list)

    # Build the handoff protocol instructions
    protocol_lines = [
        "",
        "MULTI-AGENT HANDOFF PROTOCOL",
        "",
        "When your current task is complete or another agent is better "
        "suited for the next step, you may transfer control by appending "
        "a summon tag from the directory above to the very end of your "
        "response.",
        "",
        "Format: [!<slug>] placed as the absolute final content of "
        "your message. Nothing may follow the tag.",
        "",
        "Constraints:",
        "- Use ONLY slugs from the directory above. Inventing slugs or "
        "using model names will fail silently.",
        "- The summon tag must appear at the END of your response, after "
        "all other content. Placing it mid-response will not trigger "
        "the handoff.",
        "- A handoff and a tool call are mutually exclusive in a single "
        "turn. Choose one or the other.",
        "- Do not hand off unless there is a clear reason (task "
        "completion, expertise mismatch, or explicit user request).",
        "",
        f"Valid tags: {valid_tags}",
    ]

    return "\n".join(directory_lines + protocol_lines)
