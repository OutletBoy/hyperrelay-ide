"""
claude_code.py [U+2014] Claude Agent SDK provider adapter for HyperRelay.
==================================================================
T10 Phase 2 [U+2014] created 2026-03-27

Drives claude_agent_sdk.query() and bridges its output to HyperRelay's SSE
event stream via ctx.send_event().  The SDK owns the full tool-execution loop;
HyperRelay's tool executor (tools.py) is intentionally bypassed for this
provider.

Streaming strategy:
  include_partial_messages=True -> SDK yields StreamEvent with raw Anthropic
  SSE chunks.  We harvest text_delta chunks from these for low-latency
  streaming.  AssistantMessage blocks are then used ONLY for ThinkingBlock
  and ToolUseBlock (never TextBlock, which would double-emit).

Session resumption:
  ResultMessage.session_id is surfaced to the frontend via a "session_update"
  event.  On the next turn the frontend passes it back as
  ctx.parameters["claude_code_session_id"] and we resume the SDK session.

Task registry:
  ProviderCallContext has no session.metadata field.  The asyncio.Task is
  stored in the module-level _task_registry dict (keyed by agent_id) [U+2014] an
  in-memory structure that is NEVER JSON-serialised, satisfying the
  "no task objects in JSON-parsable dicts" constraint.

See also:
  docs/implementation-plans/T10-claude-code-provider/README.md
  server/engine/providers/context.py
  server/engine/llm_bridge.py  ->  LLMProvider.CLAUDE_CODE dispatcher
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Dict, List, Union

import claude_agent_sdk as sdk
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    RateLimitEvent,
    ResultMessage,
    StreamEvent,
    TextBlock,
    ThinkingBlock,
    ToolUseBlock,
)

if TYPE_CHECKING:
    from server.engine.llm_bridge import LLMRequest
    from server.engine.providers.context import ProviderCallContext


# [U+2500][U+2500] Task registry (in-memory only, never serialised) [U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500]
# Equivalent role to ctx.session.metadata["claude_sdk_task"].
# ProviderCallContext carries no session reference, so we maintain this dict
# at module scope.  Keyed by agent_id; cleaned up in the finally block.
_task_registry: Dict[str, "asyncio.Task[None]"] = {}

# [U+2500][U+2500] Defaults [U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500]
_DEFAULT_MAX_TURNS = 20
_ALLOWED_TOOLS = [
    "Read", "Edit", "Bash", "Glob", "Grep",
    "WebSearch", "WebFetch",
]


# [U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500]
# Internal helpers
# [U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500]

def _resolve_cwd(ctx: "ProviderCallContext") -> str:
    """Return project root so CLAUDE.md auto-loads inside the SDK session."""
    if ctx.project_root:
        return str(ctx.project_root)
    import os
    return os.getcwd()


def _build_options(
    ctx: "ProviderCallContext",
    resume: str | None,
) -> ClaudeAgentOptions:
    """Construct ClaudeAgentOptions from HyperRelay context."""
    params = ctx.parameters or {}
    max_turns: int = int(params.get("claude_code_max_turns", _DEFAULT_MAX_TURNS))

    # ── Model: prefer the per-agent alias over the raw model field ────────
    # Using CLI aliases ("default", "sonnet", "opus", "haiku") means the CLI
    # binary resolves them to the current model IDs automatically — no
    # hardcoded version strings that go stale when Anthropic releases new models.
    model_alias = params.get("claude_code_model") or ctx.model or None

    # ── Effort: "low" | "medium" | "high" | "max" | None ─────────────────
    effort_val = params.get("claude_code_effort") or None
    if effort_val not in (None, "low", "medium", "high", "max"):
        effort_val = None

    # ── Thinking config ────────────────────────────────────────────────────
    thinking_cfg = None
    if params.get("claude_code_thinking"):
        budget = int(params.get("claude_code_thinking_budget", 10000))
        thinking_cfg = sdk.ThinkingConfigEnabled(budget_tokens=budget)

    # ── Auth: dual-path ────────────────────────────────────────────────────
    #   api_key present → pass as ANTHROPIC_API_KEY (API billing)
    #   api_key empty   → inherit system env → subscription auth (claude login)
    env_override: dict = {}
    if ctx.api_key:
        env_override["ANTHROPIC_API_KEY"] = ctx.api_key

    return ClaudeAgentOptions(
        model=model_alias,
        cwd=_resolve_cwd(ctx),
        permission_mode="acceptEdits",
        allowed_tools=_ALLOWED_TOOLS,
        max_turns=max_turns,
        resume=resume or None,
        include_partial_messages=True,
        effort=effort_val,
        thinking=thinking_cfg,
        env=env_override,
    )


# [U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500]
# SDK generator loop
# [U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500]

async def _run_sdk_generator(
    prompt: str,
    options: ClaudeAgentOptions,
    ctx: "ProviderCallContext",
    accumulated: List[str],
    session_id_out: List[str],
    thought_out: List[str],
) -> None:
    """
    Consume the SDK async generator and bridge events to HyperRelay SSE.

    accumulated   [U+2014] mutable list; text chunks are appended here.
    session_id_out [U+2014] mutable list; populated with the final session_id from
                     ResultMessage so the caller can surface it upstream.
    """
    text_streamed = False  # True once StreamEvent text deltas have been emitted

    async for message in sdk.query(prompt=prompt, options=options):

        # [U+2500][U+2500] StreamEvent: raw Anthropic SSE chunk [U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500]
        if isinstance(message, StreamEvent):
            event = message.event
            etype = event.get("type", "")

            if etype == "content_block_delta":
                delta = event.get("delta", {})
                if delta.get("type") == "text_delta":
                    chunk: str = delta.get("text", "")
                    if chunk:
                        accumulated.append(chunk)
                        ctx.send_event("text_delta", {"chunk": chunk})
                        text_streamed = True

                elif delta.get("type") == "thinking_delta":
                    thought: str = delta.get("thinking", "")
                    if thought:
                        thought_out.append(thought)
                        ctx.send_event("thought_delta", {"chunk": thought})

            elif etype == "content_block_start":
                block = event.get("content_block", {})
                if block.get("type") == "thinking":
                    ctx.send_event("thought_start", {})
                elif block.get("type") == "tool_use":
                    ctx.send_event("tool_start", {
                        "call_id": block.get("id", ""),
                        "name": block.get("name", ""),
                    })

            elif etype == "content_block_stop":
                # We rely on AssistantMessage for final tool_finish [U+2014] skip here
                pass

        # [U+2500][U+2500] AssistantMessage: complete turn with typed content blocks [U+2500][U+2500][U+2500][U+2500][U+2500]
        elif isinstance(message, AssistantMessage):
            if message.error:
                ctx.send_event("status_update", {
                    "status": "error",
                    "message": f"[Claude Code] {message.error}",
                })
                continue

            for block in message.content:
                if isinstance(block, TextBlock):
                    # Skip if already streamed via StreamEvent deltas
                    if not text_streamed:
                        chunk = block.text
                        if chunk:
                            accumulated.append(chunk)
                            ctx.send_event("text_delta", {"chunk": chunk})

                elif isinstance(block, ThinkingBlock):
                    # Full thinking text [U+2014] only emit if not already streamed
                    if not text_streamed and block.thinking:
                        thought_out.append(block.thinking)
                        ctx.send_event("thought_delta", {"chunk": block.thinking})

                elif isinstance(block, ToolUseBlock):
                    ctx.send_event("tool_finish", {
                        "call_id": block.id,
                        "name": block.name,
                    })

            # Reset streamed flag for next assistant turn
            text_streamed = False

        # [U+2500][U+2500] ResultMessage: final summary for this query() call [U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500]
        elif isinstance(message, ResultMessage):
            if message.session_id:
                session_id_out.append(message.session_id)

            if message.is_error and message.result:
                ctx.send_event("status_update", {
                    "status": "error",
                    "message": f"[Claude Code] {message.result}",
                })

            if message.total_cost_usd is not None:
                print(
                    f"[COST] [Claude Code] Cost: ${message.total_cost_usd:.4f}"
                    f" | Turns: {message.num_turns}"
                    f" | Stop: {message.stop_reason}"
                )

        # [U+2500][U+2500] RateLimitEvent [U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500]
        elif isinstance(message, RateLimitEvent):
            ctx.send_event("status_update", {
                "status": "warning",
                "message": "[Claude Code] Rate limited [U+2014] SDK will retry automatically.",
            })


def _build_full_prompt(request: "LLMRequest") -> str:
    """
    Serialize system_prompt + conversation history + current message into a
    single string for the SDK's query() call.

    Other providers receive these as separate structured fields (system, messages
    array).  The Claude Agent SDK only accepts a plain prompt string, so we
    flatten everything here so the agent has full conversational context.

    Format:
        [System instructions]
        <system_prompt>

        [Conversation history]
        User: ...
        Assistant: ...
        ...

        [Current message]
        <request.prompt>
    """
    parts: List[str] = []

    if request.system_prompt and request.system_prompt.strip():
        parts.append(f"[System instructions]\n{request.system_prompt.strip()}")

    history = getattr(request, "messages", []) or []
    if history:
        lines: List[str] = []
        for msg in history:
            role = getattr(msg, "role", "") or ""
            content = getattr(msg, "content", "") or ""
            if not content.strip():
                continue
            if role == "user":
                lines.append(f"User: {content.strip()}")
            elif role in ("assistant", "model"):
                lines.append(f"Assistant: {content.strip()}")
            # skip system role — already covered by system_prompt above
        if lines:
            parts.append("[Conversation history]\n" + "\n\n".join(lines))

    parts.append(f"[Current message]\n{request.prompt}")
    return "\n\n---\n\n".join(parts)


# [U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500]
# Public entry point
# [U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500][U+2500]

async def call_async(
    request: "LLMRequest",
    ctx: "ProviderCallContext",
) -> Union[str, Dict[str, Any]]:
    """
    Claude Agent SDK provider entry point.

    Returns a plain str when no thinking blocks were captured, or a structured
    dict {text, content_parts, finish_reason} when thoughts exist so the loop
    pipeline persists them as {type:'thought'} content parts — making thought
    accordions survive stream completion and pollHistory rebuilds.
    """
    agent_id = ctx.agent_id
    resume_session: str | None = ctx.parameters.get("claude_code_session_id")

    options = _build_options(ctx, resume=resume_session)

    # Build a full prompt that includes the system prompt and conversation
    # history. Other providers receive these as structured fields; the SDK
    # only accepts a plain string, so we flatten everything here.
    full_prompt = _build_full_prompt(request)

    accumulated: List[str] = []
    session_id_out: List[str] = []
    thought_out: List[str] = []

    history_len = len(getattr(request, "messages", []) or [])
    print(
        f"[SDK] [Claude Code] Starting SDK loop"
        f" | agent={agent_id} | model={ctx.model}"
        f" | resume={resume_session or 'new'}"
        f" | history_msgs={history_len}"
        f" | cwd={_resolve_cwd(ctx)}"
    )

    loop = asyncio.get_event_loop()
    task: asyncio.Task[None] = loop.create_task(
        _run_sdk_generator(full_prompt, options, ctx, accumulated, session_id_out, thought_out)
    )

    # Store in module-level registry (not a JSON-parsable dict [U+2014] task objects
    # cannot be serialised).  Equivalent to ctx.session.metadata["claude_sdk_task"].
    _task_registry[agent_id] = task

    try:
        await task

    except asyncio.CancelledError:
        print(f"[WARN] [Claude Code] Task cancelled | agent={agent_id}")
        # Return partial accumulation so the caller can persist what arrived

    except sdk.CLINotFoundError:
        raise RuntimeError(
            "[Claude Code] CLI not installed.\n"
            "Download Claude Code from https://claude.ai/code, then run "
            "'claude login' in your terminal to authenticate."
        )

    except sdk.CLIConnectionError as exc:
        err_str = str(exc).lower()
        if any(kw in err_str for kw in ("auth", "login", "credentials", "401", "403", "unauthorized")):
            raise RuntimeError(
                "[Claude Code] Not authenticated.\n"
                "Run 'claude login' in your terminal, then reload the agent."
            ) from exc
        raise RuntimeError(
            f"[Claude Code] CLI connection error: {exc}\n"
            "If this persists, run 'claude login' to refresh your session."
        ) from exc

    except sdk.ClaudeSDKError as exc:
        raise RuntimeError(f"[Claude Code] SDK error: {exc}") from exc

    finally:
        _task_registry.pop(agent_id, None)

    # Surface session_id to the frontend so it can pass it back next turn
    if session_id_out:
        new_sid = session_id_out[-1]
        ctx.send_event("session_update", {"claude_code_session_id": new_sid})
        print(f"[KEY] [Claude Code] Session ID captured: {new_sid}")

    response = "".join(accumulated)
    print(f"[OK] [Claude Code] Complete | {len(response)} chars | agent={agent_id}")

    # If thoughts were captured, return a structured dict so the loop pipeline
    # persists them as {type:'thought'} content parts.  SequentialRenderer then
    # renders them in both the Virtual DOM Swap and pollHistory — making thought
    # accordions survive stream completion instead of being wiped.
    if thought_out:
        thought_text = "".join(thought_out)
        return {
            "text": response,
            "content_parts": [
                {"type": "thought", "text": thought_text},
                {"type": "text", "text": response},
            ],
            "finish_reason": "end_turn",
        }

    return response
