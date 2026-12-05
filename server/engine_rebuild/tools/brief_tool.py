"""brief_tool.py -- Provider-agnostic text summarization via run_agent_loop.

Routes summarization through the configured session summarizer model. The
model ID is read from relay/config.json (summarizer.model) at call time so
the tool adapts when the user edits the config between sessions without a
server restart. All registered providers are valid backends -- no provider
is hardcoded.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from server.engine_rebuild.agent_loop import AgentLoopConfig, run_agent_loop
from server.engine_rebuild.assembler import PromptCompilationConfig
from server.engine_rebuild.model_router import get_model_config
from server.engine_rebuild.stream_events import ModelRefusal, TurnComplete
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
from server.engine_rebuild.workload import WorkloadKind

__all__ = ["BriefTool"]


def _load_relay_config() -> dict[str, Any]:
    """Load relay/config.json relative to the project root.

    Extracted as a module-level function so tests can monkeypatch it.
    """
    here = Path(__file__).resolve().parents[3]  # -> project root
    path = here / "relay" / "config.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _build_summarizer_config(
    content: str,
    max_words: int,
    model_id: str,
    ctx: ToolContext,
) -> AgentLoopConfig:
    """Assemble a single-turn AgentLoopConfig targeted at the summarizer model."""
    user_msg = {
        "role": "user",
        "content": [{
            "type": "text",
            "text": (
                f"Condense the following passage into a summary of roughly "
                f"{max_words} words. Return only the summary prose; no preamble, "
                f"no bullet points unless the source is naturally a list.\n\n"
                f"---\n{content}\n---"
            ),
        }],
    }
    model_config = get_model_config(model_id)
    return AgentLoopConfig(
        # CAPA-1: the summarizer DELIBERATELY rides the interaction_mode="code"
        # agentic default (adjudicated correct) -- condensing a passage is
        # background project work, not a conversational turn, so it gets the
        # full agentic persona.  web_search_capable defaults False (the
        # summarizer never searches).  No interaction_mode is threaded here.
        compilation_config=PromptCompilationConfig(
            agent_name="summarizer",
            agent_id="summarizer",
            provider=str(model_config.provider.value),
            model=model_id,
            project_root=ctx.working_dir,
            relay_dir="",
            enabled_tools=(),
            session_context={},
        ),
        model_config=model_config,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
        effort_level=None,
        workload_kind=WorkloadKind.BACKGROUND,
        messages=(user_msg,),
        enabled_tools=(),
        max_turns=1,
    )


class BriefTool(BaseTool):
    """Condense a passage of text into a compact summary via the session summarizer."""

    @property
    def name(self) -> str:
        return "brief"

    def description(self) -> str:
        return (
            "Condense a passage of text into a shorter summary. Summarization "
            "routes through whichever model is configured as the session "
            "summarizer in relay/config.json. Anthropic, OpenAI, Google, "
            "DeepSeek, xAI, and locally hosted models are all valid backends. "
            "Target length is controlled by the max_words parameter."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "The text to summarize."},
                "max_words": {
                    "type": "integer", "minimum": 10, "maximum": 500,
                    "description": "Approximate target length in words. Defaults to 100.",
                },
            },
            "required": ["content"],
        }

    def non_path_class(self) -> str:
        return (
            "content is prose the model is condensing and max_words is a cap"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        content = params.get("content")
        if not isinstance(content, str) or not content.strip():
            return ValidationResult.fail("parameter 'content' must be a non-empty string")
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:
        return True

    async def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        content = params["content"]
        max_words = int(params.get("max_words", 100))

        try:
            cfg = _load_relay_config()
            model_id = cfg.get("summarizer", {}).get("model")
            if not model_id:
                return ToolResult(
                    content=(
                        "The session summarizer model is not configured. Add "
                        "summarizer.model to relay/config.json and try again."
                    ),
                    is_error=True,
                )
            loop_config = _build_summarizer_config(content, max_words, model_id, ctx)

            summary_parts: list[str] = []
            refusal: ModelRefusal | None = None
            async for event in run_agent_loop(loop_config):
                if isinstance(event, ModelRefusal):
                    refusal = event
                elif isinstance(event, TurnComplete):
                    summary_parts.append(event.result.response_text)

            if refusal is not None:
                # refusalnotice RN-1: a background run records the refusal
                # and stops plainly; it never re-sends or picks another model.
                reason = f" (policy area: {refusal.area})" if refusal.area else ""
                return ToolResult(
                    content=(
                        f"The summarizer model ({refusal.model or model_id}) declined "
                        f"this request{reason}. It was not sent again and no other "
                        "model was tried; continue without the summary or condense "
                        "the passage another way."
                    ),
                    is_error=True,
                )
            summary = "\n".join(s for s in summary_parts if s).strip()
            if not summary:
                return ToolResult(
                    content="The summarizer returned an empty response.",
                    is_error=True,
                )
            return self._enforce_result_limit(ToolResult(content=summary))
        except Exception as exc:
            return ToolResult(
                content=(
                    f"The summarization pipeline raised {exc!r}. The brief "
                    "tool is operational; retry with different parameters or "
                    "abort the sub-task."
                ),
                is_error=True,
            )
